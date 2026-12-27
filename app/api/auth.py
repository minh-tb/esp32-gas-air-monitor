"""API and administrator key authentication decorators."""

from __future__ import annotations

import hmac
from functools import wraps

from flask import current_app, jsonify, request


def _extract_admin_token() -> str:
    """Read admin credential from X-Admin-Key or Bearer Authorization header."""
    direct = request.headers.get("X-Admin-Key", "").strip()
    if direct:
        return direct
    auth_header = request.headers.get("Authorization", "").strip()
    if auth_header.lower().startswith("bearer "):
        return auth_header[7:].strip()
    return ""


def _require_configured_key(config_key: str, extractor, error_message: str):
    """Build a constant-time HMAC comparison decorator for a configured secret."""

    def decorator(view_func):
        @wraps(view_func)
        def wrapped(*args, **kwargs):
            expected = current_app.config.get(config_key, "")
            provided = extractor()
            if not expected or not provided or not hmac.compare_digest(
                provided.encode("utf-8"), expected.encode("utf-8")
            ):
                return jsonify({"error": error_message}), 401
            return view_func(*args, **kwargs)

        return wrapped

    return decorator


require_api_key = _require_configured_key(
    config_key="INGEST_API_KEY",
    extractor=lambda: request.headers.get("X-API-Key", ""),
    error_message="X-API-Key không hợp lệ hoặc bị thiếu.",
)

require_admin_key = _require_configured_key(
    config_key="ADMIN_API_KEY",
    extractor=_extract_admin_token,
    error_message="X-Admin-Key không hợp lệ hoặc bị thiếu.",
)
