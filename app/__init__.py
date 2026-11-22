"""Flask application factory wiring database, services, notifiers, and blueprints."""

from __future__ import annotations

import threading

from flask import Flask

from app.api import api_bp
from app.config import DevelopmentConfig
from app.db import DatabaseManager
from app.services.chart_service import ChartService
from app.services.notifiers import (
    NotificationDispatcher,
    TelegramNotifier,
)
from app.services.report_service import ReportService
from app.web import web_bp


def create_app(config_class: type = DevelopmentConfig) -> Flask:
    """Create and configure the Flask IoT Gas Monitoring application."""
    app = Flask(__name__, static_folder=None)
    app.config.from_object(config_class)

    db_manager = DatabaseManager(app.config["DATABASE_URL"])
    db_manager.init_db(seed=True)

    tz_offset = app.config.get("TIMEZONE_OFFSET_HOURS", 7)
    notifiers = [
        TelegramNotifier(
            bot_token=app.config.get("TELEGRAM_BOT_TOKEN", ""),
            chat_id=app.config.get("TELEGRAM_CHAT_ID", ""),
        ),
    ]
    dispatcher = NotificationDispatcher(
        notifiers=notifiers,
        async_default=bool(app.config.get("NOTIFY_ASYNC", True)),
    )

    app.extensions["db_manager"] = db_manager
    app.extensions["dispatcher"] = dispatcher
    app.extensions["safe_counts"] = {}
    app.extensions["state_lock"] = threading.Lock()
    app.extensions["chart_service"] = ChartService(timezone_offset_hours=tz_offset)
    app.extensions["report_service"] = ReportService(timezone_offset_hours=tz_offset)

    app.register_blueprint(api_bp)
    app.register_blueprint(web_bp)

    @app.teardown_appcontext
    def _cleanup_session(_exception=None) -> None:
        db_manager.remove_session()

    return app
