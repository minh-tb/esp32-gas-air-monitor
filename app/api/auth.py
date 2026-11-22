"""API key authentication decorator for ESP32 telemetry ingestion."""

from __future__ import annotations

import hmac
from functools import wraps

from flask import current_app, jsonify, request


def require_api_key(view_func):
    """Validate X-API-Key header against configured INGEST_API_KEY."""

    @wraps(view_func)
    def wrapped(*args, **kwargs):
        expected = current_app.config.get("INGEST_API_KEY", "")
        provided = request.headers.get("X-API-Key", "")
        if not expected or not provided or not hmac.compare_digest(provided, expected):
            return jsonify({"error": "X-API-Key không hợp lệ hoặc bị thiếu."}), 401
        return view_func(*args, **kwargs)

    return wrapped
