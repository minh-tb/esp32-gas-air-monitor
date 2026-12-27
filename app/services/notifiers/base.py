"""Abstract notifier base class and delivery result schema."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass

from app.constants import DeliveryStatus


@dataclass(frozen=True)
class DeliveryResult:
    """Outcome of a single external notification attempt."""

    channel: str
    ok: bool
    status_code: int | None = None
    error: str | None = None
    status: DeliveryStatus | None = None

    def __post_init__(self) -> None:
        if self.status is None:
            resolved = DeliveryStatus.SENT if self.ok else DeliveryStatus.FAILED
            object.__setattr__(self, "status", resolved)


class BaseNotifier(ABC):
    """Strategy interface for external alert channels (Telegram, etc.)."""

    channel_name: str

    @abstractmethod
    def is_configured(self) -> bool:
        """Return True if credentials/URLs are set for this channel."""

    @abstractmethod
    def send(self, title: str, body: str, severity: str = "DANGER") -> DeliveryResult:
        """Deliver an alert message synchronously and never raise unhandled errors."""
