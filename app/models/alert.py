"""Alert rules and historical incident ORM models."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base
from app.utils.time_utils import utc_now

if TYPE_CHECKING:
    from app.models.device import Device
    from app.models.sensor import SensorType


class AlertRule(Base):
    """Per-sensor threshold and anti-spam notification configuration."""

    __tablename__ = "alert_rules"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    sensor_type_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("sensor_types.id", ondelete="CASCADE"), unique=True, nullable=False
    )
    warning_threshold: Mapped[float] = mapped_column(Float, nullable=False)
    danger_threshold: Mapped[float] = mapped_column(Float, nullable=False)
    spike_delta_threshold: Mapped[float] = mapped_column(Float, nullable=False)
    cooldown_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=120)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utc_now, onupdate=utc_now
    )

    sensor_type: Mapped[SensorType] = relationship(back_populates="alert_rule")


class AlertIncident(Base):
    """Tracked alert episode with start/end timestamps, peak value, and channels."""

    __tablename__ = "alert_incidents"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    device_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("devices.id", ondelete="CASCADE"), nullable=False
    )
    sensor_type_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("sensor_types.id", ondelete="CASCADE"), nullable=False
    )
    severity: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(16), index=True, nullable=False, default="OPEN")
    started_at: Mapped[datetime] = mapped_column(DateTime, index=True, nullable=False)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    peak_value: Mapped[float] = mapped_column(Float, nullable=False)
    threshold_at_trigger: Mapped[float] = mapped_column(Float, nullable=False)
    notified_channels: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    message: Mapped[str] = mapped_column(String(500), nullable=False, default="")

    device: Mapped[Device] = relationship(back_populates="incidents")
    sensor_type: Mapped[SensorType] = relationship(back_populates="incidents")
