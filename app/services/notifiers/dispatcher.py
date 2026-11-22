"""Thread-safe notification dispatcher with per-sensor cooldown and daemon fan-out."""

from __future__ import annotations

import logging
import threading
from datetime import datetime

from app.services.notifiers.base import BaseNotifier, DeliveryResult
from app.utils.time_utils import to_local_str, utc_now

logger = logging.getLogger(__name__)


class NotificationDispatcher:
    """Coordinates configured notifiers, enforcing cooldown and optional async threads."""

    def __init__(
        self,
        notifiers: list[BaseNotifier],
        async_default: bool = True,
    ) -> None:
        self.notifiers = list(notifiers)
        self.async_default = async_default
        self._lock = threading.Lock()
        self._last_sent: dict[tuple[str, str], datetime] = {}

    def configured_channels(self) -> list[str]:
        """Return channel names that currently have valid configuration."""
        return [n.channel_name for n in self.notifiers if n.is_configured()]

    def channel_status(self) -> dict[str, bool]:
        """Return mapping of each notifier channel to its configured boolean."""
        return {n.channel_name: n.is_configured() for n in self.notifiers}

    def _deliver_all(
        self,
        targets: list[BaseNotifier],
        title: str,
        body: str,
        severity: str,
    ) -> list[DeliveryResult]:
        """Deliver alert synchronously across target notifiers (safe for daemon threads)."""
        results: list[DeliveryResult] = []
        for notifier in targets:
            try:
                result = notifier.send(title=title, body=body, severity=severity)
            except Exception as exc:  # pragma: no cover - defensive guard
                logger.exception("Unexpected notifier error (%s): %s", notifier.channel_name, exc)
                result = DeliveryResult(
                    channel=notifier.channel_name,
                    ok=False,
                    error=str(exc),
                )
            results.append(result)
        return results

    def dispatch(
        self,
        device_uid: str,
        sensor_code: str,
        title: str,
        body: str,
        severity: str,
        now_utc: datetime,
        cooldown_seconds: int,
        async_mode: bool | None = None,
    ) -> tuple[list[str], list[DeliveryResult]]:
        """Dispatch alert if cooldown allows; optionally run delivery in a daemon thread."""
        configured = [n for n in self.notifiers if n.is_configured()]
        if not configured:
            return [], []

        key = (device_uid, sensor_code)
        with self._lock:
            last_dt = self._last_sent.get(key)
            if last_dt is not None and cooldown_seconds > 0:
                elapsed = (now_utc - last_dt).total_seconds()
                if elapsed < cooldown_seconds:
                    return [], []
            self._last_sent[key] = now_utc

        use_async = self.async_default if async_mode is None else async_mode
        plain_title = str(title)
        plain_body = str(body)
        plain_severity = str(severity)

        if use_async:
            thread = threading.Thread(
                target=self._deliver_all,
                args=(configured, plain_title, plain_body, plain_severity),
                daemon=True,
                name=f"notify-{sensor_code}",
            )
            thread.start()
            return [n.channel_name for n in configured], []

        results = self._deliver_all(configured, plain_title, plain_body, plain_severity)
        succeeded = [r.channel for r in results if r.ok]
        return succeeded, results

    def send_test(self) -> list[DeliveryResult]:
        """Synchronously send a Vietnamese test notification, bypassing cooldown."""
        configured = [n for n in self.notifiers if n.is_configured()]
        if not configured:
            return []
        timestamp_str = to_local_str(utc_now()) or ""
        title = "Kiểm tra cảnh báo hệ thống IoT"
        body = (
            "Đây là thông báo thử nghiệm từ hệ thống Giám sát Chất lượng Không khí & Khí Gas.\n"
            f"Thời gian (UTC+7): {timestamp_str}"
        )
        return self._deliver_all(configured, title, body, "INFO")
