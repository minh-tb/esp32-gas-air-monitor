"""Web dashboard routes and offline Plotly JS serving."""

from __future__ import annotations

import plotly.offline
from flask import Blueprint, Response, render_template

web_bp = Blueprint(
    "web",
    __name__,
    template_folder="templates",
    static_folder="static",
    static_url_path="/static",
)

_PLOTLY_JS_CACHE: str | None = None


def _get_plotly_bundle() -> str:
    global _PLOTLY_JS_CACHE
    if _PLOTLY_JS_CACHE is None:
        _PLOTLY_JS_CACHE = plotly.offline.get_plotlyjs()
    return _PLOTLY_JS_CACHE


@web_bp.route("/", methods=["GET"])
def index():
    """Render the dark Vietnamese IoT monitoring dashboard."""
    return render_template("index.html")


@web_bp.route("/vendor/plotly.min.js", methods=["GET"])
def vendor_plotly_js():
    """Serve Plotly JS locally from the Python package for 100% offline hotspot demos."""
    return Response(
        _get_plotly_bundle(),
        mimetype="application/javascript; charset=utf-8",
        headers={"Cache-Control": "public, max-age=86400"},
    )
