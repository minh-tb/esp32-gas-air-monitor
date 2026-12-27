"""Downloadable PDF, PNG, and batched-streaming CSV report endpoints."""

from __future__ import annotations

from flask import Response, jsonify, request, stream_with_context

from app.api.common import api_bp, build_services, serialize_incident
from app.utils.time_utils import to_local_str, utc_now


@api_bp.route("/reports/export", methods=["GET"])
def export_report():
    """Stream downloadable matplotlib PDF, PNG, or keyset-batched UTF-8 BOM CSV reports."""
    svc = build_services()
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
        if dev is None:
            return jsonify({"error": "Không tìm thấy thiết bị."}), 404
        device_id = dev.id
        device_info = {
            "device_uid": dev.device_uid,
            "name": dev.name,
            "location": dev.location,
        }

    if fmt == "csv":
        batches = svc["reading_repo"].iter_range(
            start_utc, end_utc, device_id=device_id, batch_size=2000
        )
        return Response(
            stream_with_context(svc["report"].stream_csv(batches)),
            mimetype="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    analytics_data = svc["analytics"].compute_analytics(
        start_utc, end_utc, device_uid=device_uid, range_key=resolved_key
    )
    incidents = [
        serialize_incident(inc, svc["tz_offset"])
        for inc in svc["alert_repo"].list_incidents(
            device_id=device_id,
            start_utc=start_utc,
            end_utc=end_utc,
            limit=15,
        )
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
