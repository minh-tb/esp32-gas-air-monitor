"""Application configuration classes loaded from environment variables."""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


def _parse_bool(raw: str | None, default: bool) -> bool:
    """Parse boolean environment strings safely."""
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _resolve_database_url(raw_url: str) -> str:
    """Resolve relative SQLite paths relative to the project root and ensure parent folder exists."""
    prefix = "sqlite:///"
    if raw_url.startswith(prefix):
        db_part = raw_url[len(prefix) :]
        if db_part == ":memory:":
            return raw_url
        db_path = Path(db_part)
        if not db_path.is_absolute():
            db_path = (BASE_DIR / db_path).resolve()
        db_path.parent.mkdir(parents=True, exist_ok=True)
        return f"sqlite:///{db_path.as_posix()}"
    return raw_url


class BaseConfig:
    """Default configuration shared across environments."""

    BASE_DIR = BASE_DIR
    SECRET_KEY = os.getenv("SECRET_KEY", "iot-gas-monitor-secret")
    FLASK_HOST = os.getenv("FLASK_HOST", "0.0.0.0")
    FLASK_PORT = int(os.getenv("FLASK_PORT", "5000"))
    FLASK_DEBUG = _parse_bool(os.getenv("FLASK_DEBUG"), False)

    DATABASE_URL = _resolve_database_url(
        os.getenv("DATABASE_URL", "sqlite:///data/gas_monitor.db")
    )
    INGEST_API_KEY = os.getenv("INGEST_API_KEY", "dev-esp32-secret-key")
    ADMIN_API_KEY = os.getenv("ADMIN_API_KEY", "").strip()

    TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "").strip()

    NOTIFY_ASYNC = _parse_bool(os.getenv("NOTIFY_ASYNC"), True)
    TIMEZONE_OFFSET_HOURS = int(os.getenv("TIMEZONE_OFFSET_HOURS", "7"))
    DEVICE_ONLINE_TIMEOUT_SECONDS = int(
        os.getenv("DEVICE_ONLINE_TIMEOUT_SECONDS", "10")
    )
    TESTING = False


class DevelopmentConfig(BaseConfig):
    """Local development and hotspot demo configuration."""

    NOTIFY_ASYNC = _parse_bool(os.getenv("NOTIFY_ASYNC"), True)


class TestingConfig(BaseConfig):
    """Isolated in-memory SQLite configuration for pytest."""

    TESTING = True
    DATABASE_URL = "sqlite:///:memory:"
    NOTIFY_ASYNC = False
    INGEST_API_KEY = "test-api-key"
    ADMIN_API_KEY = "test-admin-key"
    TELEGRAM_BOT_TOKEN = ""
    TELEGRAM_CHAT_ID = ""
