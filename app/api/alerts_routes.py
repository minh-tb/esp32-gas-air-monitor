"""Alert rule configuration, incident history, and admin test alert endpoints."""

from __future__ import annotations

from dataclasses import asdict

from flask import jsonify, request

from app.api.auth import require_admin_key
from app.api.common import api_bp, build_services, serialize_incident, serialize_rule
from app.constants import sensor_sort_key
from app.utils.time_utils import parse_iso_utc


@api_bp.route("/thresholds", methods=["GET"])
def list_thresholds():
    """Return all configurable AlertRule definitions."""
    svc = build_services()
    rules = sorted(
        svc["alert_repo"].list_rules(),
        key=lambda r: sensor_sort_key(r.sensor_type.code),
    )
    return jsonify({"thresholds": [serialize_rule(r) for r in rules]})


@api_bp.route("/thresholds/<sensor_code>", methods=["PUT"])
@require_admin_key
def update_threshold(sensor_code: str):
    """Update warning, danger, spike delta, cooldown, and enabled state for a sensor."""
    svc = build_services()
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
    return jsonify({"status": "ok", "threshold": serialize_rule(updated)})


@api_bp.route("/incidents", methods=["GET"])
def list_incidents():
    """Return open/resolved/all alert incidents with optional time-range filtering."""
    svc = build_services()
    tz_offset = svc["tz_offset"]
    status = request.args.get("status", "all")
    sensor_code = request.args.get("sensor", "").strip() or None
    raw_device = request.args.get("device_id", "").strip()
    start_str = request.args.get("start")
    end_str = request.args.get("end")

    start_utc = None
    end_utc = None
    try:
        if start_str:
            start_utc = parse_iso_utc(start_str)
        if end_str:
            end_utc = parse_iso_utc(end_str)
    except ValueError as exc:
        return jsonify({"error": f"Sai định dạng thời gian: {exc}"}), 400

    if start_utc and end_utc and start_utc > end_utc:
        return jsonify({"error": "Thời gian bắt đầu phải nhỏ hơn thời gian kết thúc."}), 400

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
        status=status,
        sensor_code=sensor_code,
        device_id=device_id,
        start_utc=start_utc,
        end_utc=end_utc,
        limit=limit,
    )
    return jsonify(
        {
            "count": len(incidents),
            "incidents": [serialize_incident(inc, tz_offset) for inc in incidents],
        }
    )


@api_bp.route("/alerts/test", methods=["POST"])
@require_admin_key
def send_test_alert():
    """Synchronously send a Vietnamese test notification to configured channels."""
    svc = build_services()
    dispatcher = svc["dispatcher"]
    results = dispatcher.send_test()
    return jsonify(
        {
            "configured_channels": dispatcher.configured_channels(),
            "channel_status": dispatcher.channel_status(),
            "results": [asdict(r) for r in results],
        }
    )
