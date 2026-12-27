"""Shared domain enums and canonical sensor ordering constants."""

from __future__ import annotations

from enum import StrEnum


class AlertSeverity(StrEnum):
    """Severity levels for threshold alerts, rapid spikes, and test messages."""

    INFO = "INFO"
    WARNING = "WARNING"
    SPIKE = "SPIKE"
    DANGER = "DANGER"


class IncidentStatus(StrEnum):
    """Lifecycle states of a tracked alert episode."""

    OPEN = "OPEN"
    RESOLVED = "RESOLVED"


class SensorStatus(StrEnum):
    """Live per-channel KPI evaluation statuses."""

    SAFE = "SAFE"
    WARNING = "WARNING"
    DANGER = "DANGER"
    STALE = "STALE"
    NO_DATA = "NO_DATA"


class DeliveryStatus(StrEnum):
    """Outbound notification delivery lifecycle states."""

    PENDING = "PENDING"
    SENT = "SENT"
    FAILED = "FAILED"


SEVERITY_RANK: dict[str, int] = {
    AlertSeverity.INFO: 0,
    AlertSeverity.WARNING: 1,
    AlertSeverity.SPIKE: 2,
    AlertSeverity.DANGER: 3,
}


def severity_rank(severity: str) -> int:
    """Return numeric escalation priority for a severity string (unknown defaults to 0)."""
    return SEVERITY_RANK.get(str(severity).strip().upper(), 0)


CANONICAL_SENSOR_ORDER: dict[str, int] = {
    "mq2": 0,
    "mq9": 1,
    "mq135": 2,
    "pm25": 3,
}


def sensor_sort_key(code: str) -> tuple[int, str]:
    """Deterministic display ordering key prioritizing wired hardware channels."""
    normalized = code.strip().lower()
    return (CANONICAL_SENSOR_ORDER.get(normalized, 99), normalized)
