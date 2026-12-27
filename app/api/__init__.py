"""API blueprint registration and exports."""

from app.api import alerts_routes, analytics_routes, reports_routes, telemetry_routes  # noqa: F401
from app.api.common import api_bp

__all__ = ["api_bp"]
