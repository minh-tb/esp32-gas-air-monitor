"""Telemetry ingestion, live KPI snapshot, raw history, and health endpoints."""

from __future__ import annotations

from flask import current_app, jsonify, request

from app.api.auth import require_api_key
from app.api.common import api_bp, build_services, serialize_incident
from app.constants import SensorStatus, sensor_sort_key
from app.services.telemetry_service import ValidationError
from app.utils.time_utils import to_iso_utc, to_local_str, utc_now


@api_bp.route("/readings", methods=["POST"])
@require_api_key
def ingest_readings():
    """Ingest a batch of sensor readings from an ESP32 node or simulator."""
    payload = request.get_json(silent=True)
    if payload is None:
        return jsonify({"error": "Body phải là JSON hợp lệ."}), 400

    svc = build_services()
    async_mode = bool(current_app.config.get("NOTIFY_ASYNC", True))
    try:
        result = svc["telemetry"].ingest(
            payload, notify=True, async_notify=async_mode
        )
    except ValidationError as exc:
        return jsonify({"error": str(exc)}), 400

    return (
        jsonify(
            {
                "status": "ok",
                "device_id": result.device_uid,
                "recorded_at_utc": to_iso_utc(result.recorded_at),
                "inserted": result.inserted_count,
                "auto_registered_sensors": result.auto_registered_sensors,
                "events": result.events,
            }
        ),
        201,
    )


@api_bp.route("/readings", methods=["GET"])
def list_readings():
    """Query stored historical readings with optional device, sensor, and time filters."""
    svc = build_services()
    device_uid = request.args.get("device_id", "").strip()
    sensor_code = request.args.get("sensor", "").strip() or None
    range_key = request.args.get("range", "24h")
    start_str = request.args.get("start")
    end_str = request.args.get("end")

    try:
        limit = max(1, min(5000, int(request.args.get("limit", "500"))))
    except ValueError:
        return jsonify({"error": "Tham số 'limit' không hợp lệ."}), 400

    try:
        if start_str and end_str:
            start_utc, end_utc, _ = svc["analytics"].resolve_time_range(
                "custom", start_str, end_str
            )
        else:
            start_utc, end_utc, _ = svc["analytics"].resolve_time_range(range_key)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    device_id = None
    if device_uid and device_uid.lower() != "all":
        dev = svc["device_repo"].get_by_uid(device_uid)
        if dev is None:
            return jsonify({"count": 0, "readings": []})
        device_id = dev.id

    rows = svc["reading_repo"].get_range(
        start_utc,
        end_utc,
        device_id=device_id,
        sensor_code=sensor_code,
        limit=limit,
        descending=True,
    )
    tz_offset = svc["tz_offset"]
    serialized = [
        {
            "id": r.id,
            "device_id": r.device.device_uid if r.device else "",
            "sensor": r.sensor_type.code if r.sensor_type else "",
            "value": round(r.value, 2),
            "unit": r.sensor_type.unit if r.sensor_type else "",
            "voltage": round(r.raw_voltage, 3) if r.raw_voltage is not None else None,
            "recorded_at_utc": to_iso_utc(r.recorded_at),
            "recorded_at_local": to_local_str(r.recorded_at, offset_hours=tz_offset),
        }
        for r in rows
    ]
    return jsonify({"count": len(serialized), "readings": serialized})


@api_bp.route("/latest", methods=["GET"])
def get_latest():
    """Return latest KPI readings, device online/stale status, open alerts, and live Plotly JSON."""
    svc = build_services()
    tz_offset = svc["tz_offset"]
    requested_uid = request.args.get("device_id", "").strip()
    try:
        limit = max(10, min(300, int(request.args.get("limit", "60"))))
    except ValueError:
        limit = 60

    all_devices = svc["device_repo"].list_all()
    if requested_uid and requested_uid.lower() != "all":
        target_device = svc["device_repo"].get_by_uid(requested_uid)
        if target_device is None:
            return jsonify({"error": "Không tìm thấy thiết bị."}), 404
    else:
        target_device = svc["device_repo"].get_latest_active()

    timeout_sec = current_app.config.get("DEVICE_ONLINE_TIMEOUT_SECONDS", 10)
    now = utc_now()
    online = False
    if target_device and target_device.last_seen_at:
        online = (now - target_device.last_seen_at).total_seconds() <= timeout_sec

    latest_map = (
        svc["reading_repo"].get_latest_per_sensor(target_device.id)
        if target_device is not None
        else {}
    )
    sensors = svc["reading_repo"].list_sensor_types()
    sensors_by_code = {s.code: s for s in sensors}
    rules = svc["alert_repo"].list_rules()
    rules_by_code = {r.sensor_type.code: r for r in rules}

    open_incidents = svc["alert_repo"].list_incidents(
        status="open", device_id=target_device.id if target_device else None, limit=20
    )

    latest_kpis: dict[str, dict] = {}
    stale_codes: set[str] = set()
    for code in sorted(sensors_by_code.keys(), key=sensor_sort_key):
        meta = sensors_by_code[code]
        rule = rules_by_code.get(code)
        reading = latest_map.get(code)
        is_stale = False
        level = SensorStatus.NO_DATA.value
        if reading is not None:
            age_sec = (now - reading.recorded_at).total_seconds()
            is_stale = (not online) or (age_sec > timeout_sec)
            if is_stale:
                stale_codes.add(code)
                level = SensorStatus.STALE.value
            else:
                level = SensorStatus.SAFE.value
                if rule and rule.enabled:
                    if reading.value >= rule.danger_threshold:
                        level = SensorStatus.DANGER.value
                    elif reading.value >= rule.warning_threshold:
                        level = SensorStatus.WARNING.value

        latest_kpis[code] = {
            "code": code,
            "display_name": meta.display_name,
            "unit": meta.unit,
            "color": meta.color,
            "axis_group": meta.axis_group,
            "value": round(reading.value, 2) if reading is not None else None,
            "voltage": (
                round(reading.raw_voltage, 3)
                if (reading is not None and reading.raw_voltage is not None)
                else None
            ),
            "recorded_at_local": (
                to_local_str(reading.recorded_at, offset_hours=tz_offset)
                if reading is not None
                else None
            ),
            "status": level,
            "stale": is_stale,
            "warning_threshold": rule.warning_threshold if rule else None,
            "danger_threshold": rule.danger_threshold if rule else None,
        }

    verdict = svc["analytics"].compute_safety_verdict(
        latest_map,
        rules_by_code,
        open_incidents,
        is_online=online if target_device is not None else None,
        stale_codes=stale_codes,
    )

    window = (
        svc["reading_repo"].get_recent_window(target_device.id, limit_timestamps=limit)
        if target_device is not None
        else []
    )
    live_figure = svc["chart"].build_live_figure(window, sensors_by_code, rules_by_code)

    return jsonify(
        {
            "device": (
                {
                    "device_uid": target_device.device_uid,
                    "name": target_device.name,
                    "location": target_device.location,
                    "last_seen_local": to_local_str(
                        target_device.last_seen_at, offset_hours=tz_offset
                    ),
                }
                if target_device
                else None
            ),
            "devices": [
                {
                    "device_uid": d.device_uid,
                    "name": d.name,
                    "location": d.location,
                    "last_seen_local": to_local_str(
                        d.last_seen_at, offset_hours=tz_offset
                    ),
                }
                for d in all_devices
            ],
            "online": online,
            "safety_verdict": verdict,
            "sensor_order": sorted(sensors_by_code.keys(), key=sensor_sort_key),
            "latest": latest_kpis,
            "open_incidents": [
                serialize_incident(inc, tz_offset) for inc in open_incidents
            ],
            "live_figure": live_figure,
        }
    )


@api_bp.route("/health", methods=["GET"])
def health_check():
    """Return DB connectivity, reading count, notifier status, and recent deliveries."""
    svc = build_services()
    total_readings = svc["reading_repo"].count_total()
    device_count = len(svc["device_repo"].list_all())
    return jsonify(
        {
            "status": "ok",
            "database": "ok",
            "total_readings": total_readings,
            "device_count": device_count,
            "notifiers": svc["dispatcher"].channel_status(),
            "recent_deliveries": svc["dispatcher"].recent_deliveries(limit=20),
        }
    )
