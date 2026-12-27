"""Telemetry ingestion service validating, persisting, and evaluating readings."""

from __future__ import annotations

import math
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime

from app.models import SensorReading
from app.repositories import AlertRepository, DeviceRepository, ReadingRepository
from app.services.alert_engine import AlertEngine
from app.utils.time_utils import parse_iso_utc, utc_now

_METADATA_KEYS = {
    "device_id",
    "device_uid",
    "device_name",
    "name",
    "location",
    "recorded_at",
    "timestamp",
}

_SENSOR_CODE_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")


class ValidationError(ValueError):
    """Raised when an incoming telemetry payload fails schema or value validation."""


@dataclass(frozen=True)
class IngestResult:
    """Summary returned after persisting a telemetry payload."""

    device_uid: str
    recorded_at: datetime
    inserted_count: int
    auto_registered_sensors: list[str] = field(default_factory=list)
    events: list[dict] = field(default_factory=list)


def _validate_number(raw: object, field_name: str) -> float:
    """Validate that raw is a finite, non-negative real number (excluding booleans)."""
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        raise ValidationError(f"Trường '{field_name}' phải là số hợp lệ.")
    try:
        val = float(raw)
    except OverflowError as exc:
        raise ValidationError(f"Trường '{field_name}' vượt miền giá trị.") from exc
    if not math.isfinite(val) or val < 0.0:
        raise ValidationError(f"Trường '{field_name}' phải là số không âm hữu hạn.")
    return val


class TelemetryService:
    """Handles validation, dynamic sensor registration, storage, and alert evaluation."""

    def __init__(
        self,
        device_repo: DeviceRepository,
        reading_repo: ReadingRepository,
        alert_repo: AlertRepository,
        alert_engine: AlertEngine,
    ) -> None:
        self.device_repo = device_repo
        self.reading_repo = reading_repo
        self.alert_repo = alert_repo
        self.alert_engine = alert_engine

    def _extract_readings(self, payload: dict) -> dict[str, tuple[float, float | None]]:
        """Parse both structured (`readings` dict) and flat telemetry payloads."""
        parsed: dict[str, tuple[float, float | None]] = {}

        if "readings" in payload:
            raw_readings = payload["readings"]
            if not isinstance(raw_readings, dict) or not raw_readings:
                raise ValidationError("Trường 'readings' phải là object không rỗng.")
            items = raw_readings.items()
        else:
            items = [
                (k, v) for k, v in payload.items() if k not in _METADATA_KEYS
            ]
            if not items:
                raise ValidationError("Payload không chứa dữ liệu cảm biến nào.")

        for raw_code, entry in items:
            code = str(raw_code).strip().lower()
            if not _SENSOR_CODE_RE.match(code):
                raise ValidationError(f"Mã cảm biến không hợp lệ: '{raw_code}'.")

            if isinstance(entry, dict):
                if "value" not in entry:
                    raise ValidationError(f"Thiếu 'value' cho cảm biến '{code}'.")
                val = _validate_number(entry["value"], f"{code}.value")
                raw_volt = entry.get("voltage", entry.get("raw_voltage"))
                volt = (
                    _validate_number(raw_volt, f"{code}.voltage")
                    if raw_volt is not None
                    else None
                )
            else:
                val = _validate_number(entry, code)
                volt = None

            parsed[code] = (val, volt)

        return parsed

    def ingest(
        self,
        payload: dict,
        recorded_at: datetime | None = None,
        notify: bool = True,
        async_notify: bool | None = None,
    ) -> IngestResult:
        """Validate, persist, and evaluate one ESP32 telemetry batch."""
        if not isinstance(payload, dict):
            raise ValidationError("Payload JSON phải là một object.")

        device_uid = str(
            payload.get("device_id") or payload.get("device_uid") or ""
        ).strip()
        if not device_uid or len(device_uid) > 64:
            raise ValidationError("Thiếu hoặc sai định dạng 'device_id'.")

        location = payload.get("location")
        device_name = payload.get("device_name") or payload.get("name")
        parsed_readings = self._extract_readings(payload)

        ts = recorded_at
        if ts is None:
            raw_ts = payload.get("recorded_at") or payload.get("timestamp")
            if isinstance(raw_ts, str) and raw_ts.strip():
                try:
                    ts = parse_iso_utc(raw_ts)
                except ValueError as exc:
                    raise ValidationError(f"Sai định dạng thời gian: {raw_ts}") from exc
            else:
                ts = utc_now()

        device = self.device_repo.get_or_create(
            device_uid=device_uid,
            name=str(device_name).strip() if device_name else None,
            location=str(location).strip() if location else None,
            seen_at=ts,
        )

        auto_registered: list[str] = []
        reading_rows: list[SensorReading] = []
        eval_queue: list[tuple] = []

        for code, (val, volt) in parsed_readings.items():
            sensor_type, created = self.reading_repo.get_or_create_sensor_type(code)
            if created:
                self.alert_repo.ensure_default_rule(sensor_type, enabled=False)
                auto_registered.append(sensor_type.code)

            prev_reading = self.reading_repo.get_previous_reading(device.id, sensor_type.id)
            if prev_reading is not None and ts == prev_reading.recorded_at:
                # A retry of the latest sample cannot count twice toward recovery.
                continue
            reading_rows.append(
                SensorReading(
                    device_id=device.id,
                    sensor_type_id=sensor_type.id,
                    value=val,
                    raw_voltage=volt,
                    recorded_at=ts,
                )
            )
            # Keep backfilled history, but advance live state in event-time order
            # independently for each device and sensor.
            if prev_reading is None or ts > prev_reading.recorded_at:
                eval_queue.append((sensor_type, val, prev_reading))

        self.reading_repo.add_batch(reading_rows)

        all_events: list[dict] = []
        notifications: list[Callable[[], object]] = []
        for sensor_type, val, prev_reading in eval_queue:
            events = self.alert_engine.evaluate(
                device=device,
                sensor_type=sensor_type,
                value=val,
                recorded_at=ts,
                notifications=notifications if notify else None,
                async_mode=async_notify,
                prev_reading=prev_reading,
            )
            all_events.extend(events)

        self.reading_repo.session.commit()
        # Workers can now look up a committed incident in their own session.
        for dispatch in notifications:
            dispatch()

        return IngestResult(
            device_uid=device.device_uid,
            recorded_at=ts,
            inserted_count=len(reading_rows),
            auto_registered_sensors=auto_registered,
            events=all_events,
        )
