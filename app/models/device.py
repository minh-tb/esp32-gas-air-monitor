"""Device ORM model representing an ESP32 telemetry node."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import DateTime, Integer, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base
from app.utils.time_utils import utc_now

if TYPE_CHECKING:
    from app.models.alert import AlertIncident
    from app.models.sensor import SensorReading


class Device(Base):
    """Registered IoT sensor node (e.g. an ESP32 board)."""

    __tablename__ = "devices"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    device_uid: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False, default="Trạm ESP32 #1")
    location: Mapped[str] = mapped_column(
        String(120), nullable=False, default="Phòng thí nghiệm"
    )
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now)

    readings: Mapped[list[SensorReading]] = relationship(
        back_populates="device", cascade="all, delete-orphan"
    )
    incidents: Mapped[list[AlertIncident]] = relationship(
        back_populates="device", cascade="all, delete-orphan"
    )
