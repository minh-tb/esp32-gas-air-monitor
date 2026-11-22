"""REST API Blueprint (/api/v1/*) for ESP32 ingestion, analytics, thresholds, and reports."""

from __future__ import annotations

from dataclasses import asdict

from flask import Blueprint, Response, current_app, jsonify, request

from app.api.auth import require_api_key
from app.repositories import AlertRepository, DeviceRepository, ReadingRepository
from app.services.alert_engine import AlertEngine
from app.services.analytics_service import AnalyticsService
from app.services.telemetry_service import TelemetryService, ValidationError
from app.utils.time_utils import to_iso_utc, to_local_str, utc_now

api_bp = Blueprint("api", __name__, url_prefix="/api/v1")

_CANONICAL_ORDER = {"mq2": 0, "mq9": 1, "mq135": 2, "pm25": 3}


def _sensor_sort_key(code: str) -> tuple[int, str]:
    return (_CANONICAL_ORDER.get(code, 99), code)


def _get_repos():
    db_manager = current_app.extensions["db_manager"]
    session = db_manager.get_session()
    return (
        session,
        DeviceRepository(session),
        ReadingRepository(session),
        AlertRepository(session),
    )


def _build_services():
    session, device_repo, reading_repo, alert_repo = _get_repos()
    ext = current_app.extensions
    tz_offset = current_app.config.get("TIMEZONE_OFFSET_HOURS", 7)

    alert_engine = AlertEngine(
        alert_repo=alert_repo,
        reading_repo=reading_repo,
        dispatcher=ext["dispatcher"],
        safe_counts=ext["safe_counts"],
        state_lock=ext["state_lock"],
    )
    telemetry_svc = TelemetryService(
        device_repo=device_repo,
        reading_repo=reading_repo,
        alert_repo=alert_repo,
        alert_engine=alert_engine,
    )
    analytics_svc = AnalyticsService(
        reading_repo=reading_repo,
        alert_repo=alert_repo,
        device_repo=device_repo,
        timezone_offset_hours=tz_offset,
    )
    return {
        "session": session,
        "device_repo": device_repo,
        "reading_repo": reading_repo,
        "alert_repo": alert_repo,
        "telemetry": telemetry_svc,
        "analytics": analytics_svc,
        "chart": ext["chart_service"],
        "report": ext["report_service"],
        "dispatcher": ext["dispatcher"],
        "tz_offset": tz_offset,
    }


def _serialize_incident(inc, tz_offset: int) -> dict:
    end_ref = inc.ended_at or utc_now()
    duration_sec = max(0, int((end_ref - inc.started_at).total_seconds()))
    return {
        "id": inc.id,
        "device_uid": inc.device.device_uid if inc.device else "",
        "device_name": inc.device.name if inc.device else "",
        "sensor_code": inc.sensor_type.code if inc.sensor_type else "",
        "sensor_name": inc.sensor_type.display_name if inc.sensor_type else "",
        "unit": inc.sensor_type.unit if inc.sensor_type else "",
        "severity": inc.severity,
        "status": inc.status,
        "started_at_utc": to_iso_utc(inc.started_at),
        "started_at_local": to_local_str(inc.started_at, offset_hours=tz_offset),
        "ended_at_utc": to_iso_utc(inc.ended_at),
        "ended_at_local": to_local_str(inc.ended_at, offset_hours=tz_offset),
        "duration_seconds": duration_sec,
        "peak_value": round(inc.peak_value, 2),
        "threshold_at_trigger": round(inc.threshold_at_trigger, 2),
        "notified_channels": inc.notified_channels,
        "message": inc.message,
    }


def _serialize_rule(rule) -> dict:
    st = rule.sensor_type
    return {
        "sensor_code": st.code,
        "display_name": st.display_name,
        "unit": st.unit,
        "color": st.color,
        "axis_group": st.axis_group,
        "warning_threshold": rule.warning_threshold,
        "danger_threshold": rule.danger_threshold,
        "spike_delta_threshold": rule.spike_delta_threshold,
        "cooldown_seconds": rule.cooldown_seconds,
        "enabled": rule.enabled,
        "updated_at_utc": to_iso_utc(rule.updated_at),
    }


@api_bp.route("/readings", methods=["POST"])
@require_api_key
def ingest_readings():
    """Ingest a batch of sensor readings from an ESP32 node or simulator."""
    payload = request.get_json(silent=True)
    if payload is None:
        return jsonify({"error": "Body phải là JSON hợp lệ."}), 400

    svc = _build_services()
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
    svc = _build_services()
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
    """Return latest KPI readings, device online status, open alerts, and live Plotly JSON."""
    svc = _build_services()
    tz_offset = svc["tz_offset"]
    requested_uid = request.args.get("device_id", "").strip()
    try:
        limit = max(10, min(300, int(request.args.get("limit", "60"))))
    except ValueError:
        limit = 60

    all_devices = svc["device_repo"].list_all()
    target_device = None
    if requested_uid and requested_uid.lower() != "all":
        target_device = svc["device_repo"].get_by_uid(requested_uid)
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

    open_incidents = (
        svc["alert_repo"].list_incidents(
            status="open", device_id=target_device.id if target_device else None, limit=20
        )
    )
    verdict = svc["analytics"].compute_safety_verdict(
        latest_map, rules_by_code, open_incidents
    )

    latest_kpis: dict[str, dict] = {}
    for code in sorted(sensors_by_code.keys(), key=_sensor_sort_key):
        meta = sensors_by_code[code]
        rule = rules_by_code.get(code)
        reading = latest_map.get(code)
        level = "NO_DATA"
        if reading is not None:
            level = "SAFE"
            if rule and rule.enabled:
                if reading.value >= rule.danger_threshold:
                    level = "DANGER"
                elif reading.value >= rule.warning_threshold:
                    level = "WARNING"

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
            "warning_threshold": rule.warning_threshold if rule else None,
            "danger_threshold": rule.danger_threshold if rule else None,
        }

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
            "sensor_order": sorted(sensors_by_code.keys(), key=_sensor_sort_key),
            "latest": latest_kpis,
            "open_incidents": [
                _serialize_incident(inc, tz_offset) for inc in open_incidents
            ],
            "live_figure": live_figure,
        }
    )


@api_bp.route("/analytics", methods=["GET"])
def get_analytics():
    """Return historical analytics stats, correlation, anomalies, and Plotly specs."""
    svc = _build_services()
    range_key = request.args.get("range", "24h")
    start_str = request.args.get("start")
    end_str = request.args.get("end")
    raw_device = request.args.get("device_id", "").strip()
    device_uid = None if (not raw_device or raw_device.lower() == "all") else raw_device

    try:
        start_utc, end_utc, resolved_key = svc["analytics"].resolve_time_range(
            range_key, start_str, end_str
        )
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    analytics_data = svc["analytics"].compute_analytics(
        start_utc, end_utc, device_uid=device_uid, range_key=resolved_key
    )
    analytics_data["historical_figure"] = svc["chart"].build_historical_figure(
        analytics_data, resolved_key
    )
    analytics_data["bucket_figure"] = svc["chart"].build_bucket_bar_figure(
        analytics_data
    )
    analytics_data["correlation_figure"] = svc["chart"].build_correlation_heatmap(
        analytics_data
    )
    return jsonify(analytics_data)


@api_bp.route("/thresholds", methods=["GET"])
def list_thresholds():
    """Return all configurable AlertRule definitions."""
    svc = _build_services()
    rules = sorted(
        svc["alert_repo"].list_rules(),
        key=lambda r: _sensor_sort_key(r.sensor_type.code),
    )
    return jsonify({"thresholds": [_serialize_rule(r) for r in rules]})


@api_bp.route("/thresholds/<sensor_code>", methods=["PUT"])
def update_threshold(sensor_code: str):
    """Update warning, danger, spike delta, cooldown, and enabled state for a sensor."""
    svc = _build_services()
    rule = svc["alert_repo"].get_rule_by_sensor_code(sensor_code)
    if rule is None:
        return jsonify({"error": f"Không tìm thấy cảm biến '{sensor_code}'."}), 404

    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"error": "Body phải là JSON hợp lệ."}), 400

    try:
        warning = float(payload.get("warning_threshold", rule.warning_threshold))
        danger = float(payload.get("danger_threshold", rule.danger_threshold))
        spike = float(payload.get("spike_delta_threshold", rule.spike_delta_threshold))
        cooldown = int(payload.get("cooldown_seconds", rule.cooldown_seconds))
    except (TypeError, ValueError):
        return jsonify({"error": "Các ngưỡng phải là giá trị số hợp lệ."}), 400

    enabled = payload.get("enabled", rule.enabled)
    if not isinstance(enabled, bool):
        return jsonify({"error": "Trường 'enabled' phải là boolean."}), 400

    if warning <= 0 or danger <= warning:
        return (
            jsonify(
                {"error": "Ngưỡng cảnh báo phải > 0 và nhỏ hơn ngưỡng nguy hiểm."}
            ),
            400,
        )
    if spike <= 0:
        return jsonify({"error": "Ngưỡng tăng đột biến phải > 0."}), 400
    if cooldown < 0:
        return jsonify({"error": "Thời gian chờ (cooldown) phải >= 0 giây."}), 400

    updated = svc["alert_repo"].update_rule(
        sensor_code,
        warning_threshold=warning,
        danger_threshold=danger,
        spike_delta_threshold=spike,
        cooldown_seconds=cooldown,
        enabled=enabled,
    )
    svc["session"].commit()
    return jsonify({"status": "ok", "threshold": _serialize_rule(updated)})


@api_bp.route("/incidents", methods=["GET"])
def list_incidents():
    """Return open/resolved/all alert incidents with durations."""
    svc = _build_services()
    tz_offset = svc["tz_offset"]
    status = request.args.get("status", "all")
    sensor_code = request.args.get("sensor", "").strip() or None
    raw_device = request.args.get("device_id", "").strip()

    try:
        limit = max(1, min(500, int(request.args.get("limit", "100"))))
    except ValueError:
        limit = 100

    device_id = None
    if raw_device and raw_device.lower() != "all":
        dev = svc["device_repo"].get_by_uid(raw_device)
        if dev is None:
            return jsonify({"count": 0, "incidents": []})
        device_id = dev.id

    incidents = svc["alert_repo"].list_incidents(
        status=status, sensor_code=sensor_code, device_id=device_id, limit=limit
    )
    return jsonify(
        {
            "count": len(incidents),
            "incidents": [_serialize_incident(inc, tz_offset) for inc in incidents],
        }
    )


@api_bp.route("/alerts/test", methods=["POST"])
def send_test_alert():
    """Synchronously send a Vietnamese test notification to configured channels."""
    svc = _build_services()
    dispatcher = svc["dispatcher"]
    results = dispatcher.send_test()
    return jsonify(
        {
            "configured_channels": dispatcher.configured_channels(),
            "channel_status": dispatcher.channel_status(),
            "results": [asdict(r) for r in results],
        }
    )


@api_bp.route("/reports/export", methods=["GET"])
def export_report():
    """Stream downloadable matplotlib PDF, PNG, or UTF-8 BOM CSV reports."""
    svc = _build_services()
    fmt = request.args.get("format", "pdf").strip().lower()
    if fmt not in {"pdf", "png", "csv"}:
        return jsonify({"error": "Định dạng phải là 'pdf', 'png', hoặc 'csv'."}), 400

    range_key = request.args.get("range", "24h")
    start_str = request.args.get("start")
    end_str = request.args.get("end")
    raw_device = request.args.get("device_id", "").strip()
    device_uid = None if (not raw_device or raw_device.lower() == "all") else raw_device

    try:
        start_utc, end_utc, resolved_key = svc["analytics"].resolve_time_range(
            range_key, start_str, end_str
        )
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    stamp = to_local_str(utc_now(), "%Y%m%d_%H%M%S", svc["tz_offset"]) or "report"
    filename = f"bao_cao_khi_gas_{stamp}.{fmt}"

    device_id = None
    device_info = {"device_uid": "ALL", "name": "Tất cả thiết bị", "location": "Toàn hệ thống"}
    if device_uid:
        dev = svc["device_repo"].get_by_uid(device_uid)
        if dev is not None:
            device_id = dev.id
            device_info = {
                "device_uid": dev.device_uid,
                "name": dev.name,
                "location": dev.location,
            }
        else:
            device_info["device_uid"] = device_uid

    if fmt == "csv":
        readings = svc["reading_repo"].get_range(
            start_utc, end_utc, device_id=device_id, limit=20000
        )
        content = svc["report"].generate_csv(readings)
        return Response(
            content,
            mimetype="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    analytics_data = svc["analytics"].compute_analytics(
        start_utc, end_utc, device_uid=device_uid, range_key=resolved_key
    )
    incidents = [
        _serialize_incident(inc, svc["tz_offset"])
        for inc in svc["alert_repo"].list_incidents(device_id=device_id, limit=15)
    ]
    range_label = analytics_data["range_label"]

    if fmt == "pdf":
        content = svc["report"].generate_pdf(
            analytics_data, incidents, device_info, range_label
        )
        mimetype = "application/pdf"
    else:
        content = svc["report"].generate_png(
            analytics_data, incidents, device_info, range_label
        )
        mimetype = "image/png"

    return Response(
        content,
        mimetype=mimetype,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@api_bp.route("/health", methods=["GET"])
def health_check():
    """Return DB connectivity, total readings, and configured notifier channels."""
    svc = _build_services()
    total_readings = svc["reading_repo"].count_total()
    device_count = len(svc["device_repo"].list_all())
    return jsonify(
        {
            "status": "ok",
            "database": "ok",
            "total_readings": total_readings,
            "device_count": device_count,
            "notifiers": svc["dispatcher"].channel_status(),
        }
    )
