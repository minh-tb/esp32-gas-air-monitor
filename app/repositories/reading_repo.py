"""Repository for SensorType metadata and SensorReading time-series queries."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import and_, desc, func, or_, select
from sqlalchemy.orm import Session, joinedload

from app.models import SensorReading, SensorType


@dataclass(frozen=True, slots=True)
class ReadingPoint:
    """Lightweight value+timestamp tuple avoiding full ORM hydration in analytics."""

    value: float
    recorded_at: datetime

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
        before_utc: datetime | None = None,
    ) -> SensorReading | None:
        """Get a channel's newest reading, optionally strictly before a cutoff."""
        stmt = select(SensorReading).where(
            SensorReading.device_id == device_id,
            SensorReading.sensor_type_id == sensor_type_id,
        )
        if before_utc is not None:
            stmt = stmt.where(SensorReading.recorded_at < before_utc)
        return self.session.scalar(
            stmt.order_by(desc(SensorReading.recorded_at), desc(SensorReading.id)).limit(1)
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

    def get_sql_summary_stats(
        self,
        start_utc: datetime,
        end_utc: datetime,
        device_id: int | None = None,
    ) -> dict[int, dict[str, float | int]]:
        """Compute count, min, max, and average per sensor channel directly in SQL."""
        stmt = (
            select(
                SensorReading.sensor_type_id,
                func.count(SensorReading.id),
                func.min(SensorReading.value),
                func.max(SensorReading.value),
                func.avg(SensorReading.value),
            )
            .where(
                SensorReading.recorded_at >= start_utc,
                SensorReading.recorded_at <= end_utc,
            )
            .group_by(SensorReading.sensor_type_id)
        )
        if device_id is not None:
            stmt = stmt.where(SensorReading.device_id == device_id)

        rows = self.session.execute(stmt).all()
        return {
            int(sensor_type_id): {
                "count": int(cnt),
                "min": float(min_val),
                "max": float(max_val),
                "avg": float(avg_val),
            }
            for sensor_type_id, cnt, min_val, max_val, avg_val in rows
            if cnt
        }

    def get_range_points(
        self,
        start_utc: datetime,
        end_utc: datetime,
        device_id: int | None = None,
    ) -> dict[int, list[ReadingPoint]]:
        """Fetch sorted lightweight (value, recorded_at) series keyed by sensor_type_id."""
        stmt = select(
            SensorReading.sensor_type_id,
            SensorReading.value,
            SensorReading.recorded_at,
        ).where(
            SensorReading.recorded_at >= start_utc,
            SensorReading.recorded_at <= end_utc,
        )
        if device_id is not None:
            stmt = stmt.where(SensorReading.device_id == device_id)
        stmt = stmt.order_by(SensorReading.recorded_at.asc(), SensorReading.id.asc())

        grouped: dict[int, list[ReadingPoint]] = defaultdict(list)
        for sensor_type_id, value, recorded_at in self.session.execute(stmt):
            grouped[int(sensor_type_id)].append(ReadingPoint(float(value), recorded_at))
        return grouped

    def iter_range(
        self,
        start_utc: datetime,
        end_utc: datetime,
        device_id: int | None = None,
        sensor_code: str | None = None,
        batch_size: int = 2000,
    ) -> Iterator[list[SensorReading]]:
        """Stream ordered SensorReading batches via keyset pagination without row caps."""
        last_ts: datetime | None = None
        last_id: int = 0
        normalized_sensor = sensor_code.lower() if sensor_code else None

        while True:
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
            if normalized_sensor is not None:
                stmt = stmt.join(SensorReading.sensor_type).where(
                    SensorType.code == normalized_sensor
                )
            if last_ts is not None:
                stmt = stmt.where(
                    or_(
                        SensorReading.recorded_at > last_ts,
                        and_(SensorReading.recorded_at == last_ts, SensorReading.id > last_id),
                    )
                )
            stmt = stmt.order_by(SensorReading.recorded_at.asc(), SensorReading.id.asc()).limit(
                batch_size
            )
            batch = list(self.session.scalars(stmt))
            if not batch:
                break
            yield batch
            if len(batch) < batch_size:
                break
            last_row = batch[-1]
            last_ts = last_row.recorded_at
            last_id = last_row.id

    def count_total(self) -> int:
        """Return total number of stored readings."""
        return int(self.session.scalar(select(func.count(SensorReading.id))) or 0)
