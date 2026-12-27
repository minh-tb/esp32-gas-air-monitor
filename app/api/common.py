"""Shared REST API blueprint, service wiring, and response serializers."""

from __future__ import annotations

from flask import Blueprint, current_app

from app.repositories import AlertRepository, DeviceRepository, ReadingRepository
from app.services.alert_engine import AlertEngine
from app.services.analytics_service import AnalyticsService
from app.services.telemetry_service import TelemetryService
from app.utils.time_utils import to_iso_utc, to_local_str, utc_now

api_bp = Blueprint("api", __name__, url_prefix="/api/v1")


def get_repos():
    """Return thread-scoped SQLAlchemy session and data repositories."""
    db_manager = current_app.extensions["db_manager"]
    session = db_manager.get_session()
    return (
        session,
        DeviceRepository(session),
        ReadingRepository(session),
        AlertRepository(session),
    )


def build_services() -> dict:
    """Assemble per-request repositories and domain services."""
    session, device_repo, reading_repo, alert_repo = get_repos()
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


def serialize_incident(inc, tz_offset: int) -> dict:
    """Serialize an AlertIncident ORM row to API JSON."""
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


def serialize_rule(rule) -> dict:
    """Serialize an AlertRule + SensorType pair to API JSON."""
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
