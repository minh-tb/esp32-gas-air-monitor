"""Historical analytics endpoint."""

from __future__ import annotations

from flask import jsonify, request

from app.api.common import api_bp, build_services


@api_bp.route("/analytics", methods=["GET"])
def get_analytics():
    """Return historical analytics stats, correlation, anomalies, and Plotly specs."""
    svc = build_services()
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
