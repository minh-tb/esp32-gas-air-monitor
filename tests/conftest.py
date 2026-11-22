"""Shared pytest fixtures for IoT Gas Monitor."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.config import TestingConfig
from app.db import DatabaseManager


@pytest.fixture()
def db_manager():
    """Provide a clean in-memory SQLite DatabaseManager seeded with default sensors."""
    manager = DatabaseManager(TestingConfig.DATABASE_URL)
    manager.init_db(seed=True)
    yield manager
    manager.dispose()


@pytest.fixture()
def db_session(db_manager):
    """Provide a scoped SQLAlchemy session bound to the in-memory test database."""
    session = db_manager.get_session()
    yield session
    db_manager.remove_session()
