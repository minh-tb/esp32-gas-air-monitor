"""Sensor metadata and time-series reading ORM models."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import DateTime, Float, ForeignKey, Index, Integer, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base

if TYPE_CHECKING:
    from app.models.alert import AlertIncident, AlertRule
    from app.models.device import Device


class SensorType(Base):
    """Catalog entry describing a physical or virtual sensor channel."""

    __tablename__ = "sensor_types"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(32), unique=True, index=True, nullable=False)
    display_name: Mapped[str] = mapped_column(String(120), nullable=False)
    unit: Mapped[str] = mapped_column(String(24), nullable=False, default="ppm")
    axis_group: Mapped[str] = mapped_column(String(16), nullable=False, default="left")
    color: Mapped[str] = mapped_column(String(16), nullable=False, default="#00e676")
    r0_calibrated: Mapped[float | None] = mapped_column(Float, nullable=True)

    readings: Mapped[list[SensorReading]] = relationship(
        back_populates="sensor_type", cascade="all, delete-orphan"
    )
    alert_rule: Mapped[AlertRule | None] = relationship(
        back_populates="sensor_type", uselist=False, cascade="all, delete-orphan"
    )
    incidents: Mapped[list[AlertIncident]] = relationship(
        back_populates="sensor_type", cascade="all, delete-orphan"
    )


class SensorReading(Base):
    """Single timestamped measurement emitted by a device for a sensor channel."""

    __tablename__ = "sensor_readings"
    __table_args__ = (
        Index(
            "ix_readings_device_sensor_time",
            "device_id",
            "sensor_type_id",
            "recorded_at",
        ),
        Index(
            "ix_readings_device_time",
            "device_id",
            "recorded_at",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    device_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("devices.id", ondelete="CASCADE"), nullable=False
    )
    sensor_type_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("sensor_types.id", ondelete="CASCADE"), nullable=False
    )
    value: Mapped[float] = mapped_column(Float, nullable=False)
    raw_voltage: Mapped[float | None] = mapped_column(Float, nullable=True)
    recorded_at: Mapped[datetime] = mapped_column(DateTime, index=True, nullable=False)

    device: Mapped[Device] = relationship(back_populates="readings")
    sensor_type: Mapped[SensorType] = relationship(back_populates="readings")
