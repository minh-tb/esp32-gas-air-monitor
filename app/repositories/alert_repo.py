"""Repository for AlertRule configuration and AlertIncident tracking."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime

from sqlalchemy import desc, or_, select
from sqlalchemy.orm import Session, joinedload

from app.constants import AlertSeverity, IncidentStatus
from app.models import AlertIncident, AlertRule, SensorType
from app.utils.time_utils import utc_now


class AlertRepository:
    """Data access layer for alert threshold rules and triggered incidents."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def list_rules(self) -> list[AlertRule]:
        """List all alert rules joined with sensor metadata."""
        return list(
            self.session.scalars(
                select(AlertRule)
                .options(joinedload(AlertRule.sensor_type))
                .order_by(AlertRule.sensor_type_id.asc())
            )
        )

    def get_rule_by_sensor_code(self, code: str) -> AlertRule | None:
        """Return the AlertRule associated with a given sensor code."""
        return self.session.scalar(
            select(AlertRule)
            .options(joinedload(AlertRule.sensor_type))
            .join(AlertRule.sensor_type)
            .where(SensorType.code == code.strip().lower())
        )

    def get_rule_by_sensor_id(self, sensor_type_id: int) -> AlertRule | None:
        """Return the AlertRule for a SensorType primary key."""
        return self.session.scalar(
            select(AlertRule)
            .options(joinedload(AlertRule.sensor_type))
            .where(AlertRule.sensor_type_id == sensor_type_id)
        )

    def ensure_default_rule(
        self, sensor_type: SensorType, enabled: bool = False
    ) -> AlertRule:
        """Create a disabled fallback rule for dynamically registered sensors."""
        existing = self.get_rule_by_sensor_id(sensor_type.id)
        if existing is not None:
            return existing
        rule = AlertRule(
            sensor_type_id=sensor_type.id,
            warning_threshold=50.0,
            danger_threshold=100.0,
            spike_delta_threshold=20.0,
            cooldown_seconds=120,
            enabled=enabled,
            updated_at=utc_now(),
        )
        self.session.add(rule)
        self.session.flush()
        return rule

    def update_rule(self, code: str, **fields) -> AlertRule | None:
        """Update configurable rule attributes for a sensor code."""
        rule = self.get_rule_by_sensor_code(code)
        if rule is None:
            return None
        allowed = {
            "warning_threshold",
            "danger_threshold",
            "spike_delta_threshold",
            "cooldown_seconds",
            "enabled",
        }
        for key, value in fields.items():
            if key in allowed and value is not None:
                setattr(rule, key, value)
        rule.updated_at = utc_now()
        self.session.flush()
        return rule

    def get_open_incident(
        self, device_id: int, sensor_type_id: int
    ) -> AlertIncident | None:
        """Return the active OPEN threshold incident (non-SPIKE) for a device and sensor."""
        return self.session.scalar(
            select(AlertIncident)
            .where(
                AlertIncident.device_id == device_id,
                AlertIncident.sensor_type_id == sensor_type_id,
                AlertIncident.status == IncidentStatus.OPEN.value,
                AlertIncident.severity.in_(
                    [AlertSeverity.WARNING.value, AlertSeverity.DANGER.value]
                ),
            )
            .order_by(desc(AlertIncident.started_at), desc(AlertIncident.id))
            .limit(1)
        )

    def create_incident(
        self,
        device_id: int,
        sensor_type_id: int,
        severity: str,
        started_at: datetime,
        peak_value: float,
        threshold_at_trigger: float,
        status: str = "OPEN",
        ended_at: datetime | None = None,
        notified_channels: str = "",
        message: str = "",
    ) -> AlertIncident:
        """Create and flush a new AlertIncident."""
        incident = AlertIncident(
            device_id=device_id,
            sensor_type_id=sensor_type_id,
            severity=severity,
            status=status,
            started_at=started_at,
            ended_at=ended_at,
            peak_value=peak_value,
            threshold_at_trigger=threshold_at_trigger,
            notified_channels=notified_channels,
            message=message,
        )
        self.session.add(incident)
        self.session.flush()
        return incident

    def delivery_recorder(self, incident_id: int) -> Callable[[str], None]:
        """Capture only the database bind and ID for a post-commit delivery."""
        engine = self.session.get_bind()

        def record(channel: str) -> None:
            # The request-scoped session may already be closed on the worker.
            with Session(engine) as session, session.begin():
                incident = session.get(AlertIncident, incident_id)
                if incident is not None:
                    channels = set(filter(None, incident.notified_channels.split(",")))
                    channels.add(channel)
                    incident.notified_channels = ",".join(sorted(channels))

        return record

    def list_incidents(
        self,
        status: str = "all",
        sensor_code: str | None = None,
        device_id: int | None = None,
        start_utc: datetime | None = None,
        end_utc: datetime | None = None,
        limit: int = 100,
    ) -> list[AlertIncident]:
        """List incidents with optional status, sensor, device, and time-range overlap filters."""
        stmt = select(AlertIncident).options(
            joinedload(AlertIncident.device),
            joinedload(AlertIncident.sensor_type),
        )
        normalized_status = status.strip().lower()
        if normalized_status == "open":
            stmt = stmt.where(AlertIncident.status == IncidentStatus.OPEN.value)
        elif normalized_status == "resolved":
            stmt = stmt.where(AlertIncident.status == IncidentStatus.RESOLVED.value)

        if device_id is not None:
            stmt = stmt.where(AlertIncident.device_id == device_id)
        if sensor_code:
            stmt = stmt.join(AlertIncident.sensor_type).where(
                SensorType.code == sensor_code.strip().lower()
            )
        if end_utc is not None:
            stmt = stmt.where(AlertIncident.started_at <= end_utc)
        if start_utc is not None:
            stmt = stmt.where(
                or_(AlertIncident.ended_at.is_(None), AlertIncident.ended_at >= start_utc)
            )

        stmt = stmt.order_by(desc(AlertIncident.started_at), desc(AlertIncident.id)).limit(
            limit
        )
        return list(self.session.scalars(stmt))
