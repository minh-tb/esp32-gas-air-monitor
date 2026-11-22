"""Repository for SensorType metadata and SensorReading time-series queries."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import desc, func, select
from sqlalchemy.orm import Session, joinedload

from app.models import SensorReading, SensorType

_DYNAMIC_COLOR_PALETTE = (
    "#ec407a",
    "#26a69a",
    "#ff7043",
    "#7e57c2",
    "#29b6f6",
    "#9ccc65",
)

_KNOWN_DYNAMIC_DEFAULTS: dict[str, tuple[str, str, str, str]] = {
    "temperature": ("Nhiệt độ (DHT)", "°C", "left", "#ff7043"),
    "humidity": ("Độ ẩm (DHT)", "%RH", "left", "#26a69a"),
}


class ReadingRepository:
    """Data access layer for sensor channels and time-series measurements."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def get_sensor_type(self, code: str) -> SensorType | None:
        """Fetch a SensorType by normalized lowercase code."""
        return self.session.scalar(
            select(SensorType).where(SensorType.code == code.lower())
        )

    def list_sensor_types(self) -> list[SensorType]:
        """List all registered sensor types ordered by primary key."""
        return list(self.session.scalars(select(SensorType).order_by(SensorType.id.asc())))

    def get_or_create_sensor_type(
        self,
        code: str,
        display_name: str | None = None,
        unit: str | None = None,
        axis_group: str | None = None,
        color: str | None = None,
    ) -> tuple[SensorType, bool]:
        """Fetch an existing SensorType or register a dynamic one for future hardware."""
        normalized = code.strip().lower()
        existing = self.get_sensor_type(normalized)
        if existing is not None:
            return existing, False

        preset = _KNOWN_DYNAMIC_DEFAULTS.get(normalized)
        if preset is not None:
            default_name, default_unit, default_axis, default_color = preset
        else:
            existing_count = self.session.scalar(select(func.count(SensorType.id))) or 0
            default_name = normalized.upper()
            default_unit = "unit"
            default_axis = "left"
            default_color = _DYNAMIC_COLOR_PALETTE[
                existing_count % len(_DYNAMIC_COLOR_PALETTE)
            ]

        sensor = SensorType(
            code=normalized,
            display_name=display_name or default_name,
            unit=unit or default_unit,
            axis_group=axis_group or default_axis,
            color=color or default_color,
            r0_calibrated=None,
        )
        self.session.add(sensor)
        self.session.flush()
        return sensor, True

    def add_batch(self, readings: list[SensorReading]) -> list[SensorReading]:
        """Persist a batch of SensorReading instances."""
        self.session.add_all(readings)
        self.session.flush()
        return readings

    def get_previous_reading(
        self,
        device_id: int,
        sensor_type_id: int,
        before_utc: datetime,
    ) -> SensorReading | None:
        """Return the latest reading strictly before a timestamp for spike comparison."""
        return self.session.scalar(
            select(SensorReading)
            .where(
                SensorReading.device_id == device_id,
                SensorReading.sensor_type_id == sensor_type_id,
                SensorReading.recorded_at < before_utc,
            )
            .order_by(desc(SensorReading.recorded_at), desc(SensorReading.id))
            .limit(1)
        )

    def get_latest_per_sensor(
        self, device_id: int | None = None
    ) -> dict[str, SensorReading]:
        """Return the newest reading keyed by sensor code."""
        sensors = self.list_sensor_types()
        latest: dict[str, SensorReading] = {}
        for sensor in sensors:
            stmt = (
                select(SensorReading)
                .options(
                    joinedload(SensorReading.sensor_type),
                    joinedload(SensorReading.device),
                )
                .where(SensorReading.sensor_type_id == sensor.id)
            )
            if device_id is not None:
                stmt = stmt.where(SensorReading.device_id == device_id)
            row = self.session.scalar(
                stmt.order_by(desc(SensorReading.recorded_at), desc(SensorReading.id)).limit(1)
            )
            if row is not None:
                latest[sensor.code] = row
        return latest

    def get_recent_window(
        self,
        device_id: int | None = None,
        limit_timestamps: int = 60,
    ) -> list[SensorReading]:
        """Return chronologically ordered readings across the latest N distinct timestamps."""
        ts_stmt = select(SensorReading.recorded_at).distinct()
        if device_id is not None:
            ts_stmt = ts_stmt.where(SensorReading.device_id == device_id)
        ts_rows = list(
            self.session.scalars(
                ts_stmt.order_by(desc(SensorReading.recorded_at)).limit(limit_timestamps)
            )
        )
        if not ts_rows:
            return []

        oldest_ts = min(ts_rows)
        stmt = (
            select(SensorReading)
            .options(
                joinedload(SensorReading.sensor_type),
                joinedload(SensorReading.device),
            )
            .where(SensorReading.recorded_at >= oldest_ts)
        )
        if device_id is not None:
            stmt = stmt.where(SensorReading.device_id == device_id)
        stmt = stmt.order_by(SensorReading.recorded_at.asc(), SensorReading.id.asc())
        return list(self.session.scalars(stmt))

    def get_range(
        self,
        start_utc: datetime,
        end_utc: datetime,
        device_id: int | None = None,
        sensor_code: str | None = None,
        limit: int | None = None,
        descending: bool = False,
    ) -> list[SensorReading]:
        """Query readings within [start_utc, end_utc] with optional filters."""
        stmt = (
            select(SensorReading)
            .options(
                joinedload(SensorReading.sensor_type),
                joinedload(SensorReading.device),
            )
            .where(
                SensorReading.recorded_at >= start_utc,
                SensorReading.recorded_at <= end_utc,
            )
        )
        if device_id is not None:
            stmt = stmt.where(SensorReading.device_id == device_id)
        if sensor_code is not None:
            stmt = stmt.join(SensorReading.sensor_type).where(
                SensorType.code == sensor_code.lower()
            )
        if descending:
            stmt = stmt.order_by(desc(SensorReading.recorded_at), desc(SensorReading.id))
        else:
            stmt = stmt.order_by(SensorReading.recorded_at.asc(), SensorReading.id.asc())
        if limit is not None:
            stmt = stmt.limit(limit)
        return list(self.session.scalars(stmt))

    def count_total(self) -> int:
        """Return total number of stored readings."""
        return int(self.session.scalar(select(func.count(SensorReading.id))) or 0)
