"""Repository for IoT Device CRUD and heartbeat queries."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from app.models import Device
from app.utils.time_utils import utc_now


class DeviceRepository:
    """Data access layer for registered ESP32 devices."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def get_by_uid(self, device_uid: str) -> Device | None:
        """Fetch a device by its unique identifier string."""
        return self.session.scalar(
            select(Device).where(Device.device_uid == device_uid)
        )

    def get_or_create(
        self,
        device_uid: str,
        name: str | None = None,
        location: str | None = None,
        seen_at: datetime | None = None,
    ) -> Device:
        """Fetch or create a device record and update its last_seen_at heartbeat."""
        timestamp = seen_at or utc_now()
        device = self.get_by_uid(device_uid)
        if device is None:
            device = Device(
                device_uid=device_uid,
                name=name or f"Trạm {device_uid}",
                location=location or "Phòng thí nghiệm",
                last_seen_at=timestamp,
                created_at=timestamp,
            )
            self.session.add(device)
            self.session.flush()
            return device

        if name:
            device.name = name
        if location:
            device.location = location
        if device.last_seen_at is None or timestamp > device.last_seen_at:
            device.last_seen_at = timestamp
        self.session.flush()
        return device

    def get_latest_active(self) -> Device | None:
        """Return the most recently active device (or first registered if never seen)."""
        device = self.session.scalar(
            select(Device).order_by(desc(Device.last_seen_at), Device.id.asc()).limit(1)
        )
        return device

    def list_all(self) -> list[Device]:
        """Return all registered devices ordered by recent activity."""
        return list(
            self.session.scalars(
                select(Device).order_by(desc(Device.last_seen_at), Device.id.asc())
            )
        )
