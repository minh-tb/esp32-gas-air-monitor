"""SQLAlchemy 2.x database engine manager, WAL configuration, and default seeding."""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import create_engine, event, select, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, scoped_session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.models import AlertRule, Base, SensorType
from app.utils.time_utils import utc_now


@dataclass(frozen=True)
class DefaultSensorSpec:
    """Default configuration for pre-seeded hardware sensors."""

    code: str
    display_name: str
    unit: str
    axis_group: str
    color: str
    r0_calibrated: float | None
    warning_threshold: float
    danger_threshold: float
    spike_delta_threshold: float
    cooldown_seconds: int = 120


DEFAULT_SENSOR_SPECS: tuple[DefaultSensorSpec, ...] = (
    DefaultSensorSpec(
        code="mq2",
        display_name="MQ-2 (Khí Gas / LPG)",
        unit="ppm",
        axis_group="left",
        color="#00e676",
        r0_calibrated=1.06,
        warning_threshold=150.0,
        danger_threshold=300.0,
        spike_delta_threshold=80.0,
    ),
    DefaultSensorSpec(
        code="mq9",
        display_name="MQ-9 (Khí độc CO)",
        unit="ppm",
        axis_group="left",
        color="#ffab00",
        r0_calibrated=1.08,
        warning_threshold=25.0,
        danger_threshold=50.0,
        spike_delta_threshold=15.0,
    ),
    DefaultSensorSpec(
        code="mq135",
        display_name="MQ-135 (Không khí / CO₂)",
        unit="ppm",
        axis_group="right",
        color="#00b0ff",
        r0_calibrated=3.81,
        warning_threshold=700.0,
        danger_threshold=1000.0,
        spike_delta_threshold=200.0,
    ),
    DefaultSensorSpec(
        code="pm25",
        display_name="GP2Y1010 (Bụi mịn PM2.5)",
        unit="µg/m³",
        axis_group="left",
        color="#ab47bc",
        r0_calibrated=None,
        warning_threshold=35.0,
        danger_threshold=75.0,
        spike_delta_threshold=25.0,
    ),
)


class DatabaseManager:
    """Manages SQLAlchemy engine, SQLite WAL pragmas, and scoped sessions."""

    def __init__(self, database_url: str) -> None:
        self.database_url = database_url
        self.is_sqlite = database_url.startswith("sqlite")
        self.is_memory = database_url == "sqlite:///:memory:"
        self.engine = self._build_engine()
        self.session_factory = sessionmaker(
            bind=self.engine,
            autoflush=False,
            expire_on_commit=False,
        )
        self.scoped = scoped_session(self.session_factory)

    def _build_engine(self) -> Engine:
        kwargs: dict = {"future": True}
        if self.is_sqlite:
            kwargs["connect_args"] = {"check_same_thread": False}
            if self.is_memory:
                kwargs["poolclass"] = StaticPool

        engine = create_engine(self.database_url, **kwargs)

        if self.is_sqlite:
            is_memory = self.is_memory

            @event.listens_for(engine, "connect")
            def _set_sqlite_pragmas(dbapi_connection, _connection_record) -> None:
                cursor = dbapi_connection.cursor()
                cursor.execute("PRAGMA foreign_keys=ON;")
                cursor.execute("PRAGMA busy_timeout=5000;")
                if not is_memory:
                    cursor.execute("PRAGMA journal_mode=WAL;")
                cursor.close()

        return engine

    def init_db(self, seed: bool = True) -> None:
        """Create missing tables/indexes and optionally seed default sensors and alert rules."""
        Base.metadata.create_all(self.engine)
        with self.engine.begin() as conn:
            conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_readings_device_time "
                    "ON sensor_readings (device_id, recorded_at)"
                )
            )
        if seed:
            session = self.get_session()
            try:
                seed_defaults(session)
                session.commit()
            except Exception:
                session.rollback()
                raise
            finally:
                self.remove_session()

    def get_session(self) -> Session:
        """Return the current thread-scoped SQLAlchemy session."""
        return self.scoped()

    def remove_session(self) -> None:
        """Remove and close the current thread-scoped session."""
        self.scoped.remove()

    def dispose(self) -> None:
        """Clean up scoped sessions and dispose the underlying engine pool."""
        self.scoped.remove()
        self.engine.dispose()


def seed_defaults(session: Session) -> None:
    """Idempotently seed core gas/particulate SensorType and AlertRule rows."""
    now = utc_now()
    for spec in DEFAULT_SENSOR_SPECS:
        sensor = session.scalar(select(SensorType).where(SensorType.code == spec.code))
        if sensor is None:
            sensor = SensorType(
                code=spec.code,
                display_name=spec.display_name,
                unit=spec.unit,
                axis_group=spec.axis_group,
                color=spec.color,
                r0_calibrated=spec.r0_calibrated,
            )
            session.add(sensor)
            session.flush()

        rule = session.scalar(
            select(AlertRule).where(AlertRule.sensor_type_id == sensor.id)
        )
        if rule is None:
            session.add(
                AlertRule(
                    sensor_type_id=sensor.id,
                    warning_threshold=spec.warning_threshold,
                    danger_threshold=spec.danger_threshold,
                    spike_delta_threshold=spec.spike_delta_threshold,
                    cooldown_seconds=spec.cooldown_seconds,
                    enabled=True,
                    updated_at=now,
                )
            )
