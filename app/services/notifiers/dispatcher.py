"""Thread-safe notification dispatcher with escalation-aware cooldown and delivery tracking."""

from __future__ import annotations

import logging
import threading
from collections import deque
from collections.abc import Callable
from datetime import datetime
from itertools import islice

from app.constants import DeliveryStatus, severity_rank
from app.services.notifiers.base import BaseNotifier, DeliveryResult
from app.utils.time_utils import to_iso_utc, to_local_str, utc_now

logger = logging.getLogger(__name__)


class NotificationDispatcher:
    """Coordinates configured notifiers with severity-aware cooldown and delivery state tracking."""

    def __init__(
        self,
        notifiers: list[BaseNotifier],
        async_default: bool = True,
    ) -> None:
        self.notifiers = list(notifiers)
        self.async_default = async_default
        self._lock = threading.Lock()
        self._last_sent: dict[tuple[str, str], tuple[datetime, int]] = {}
        self._delivery_log: deque[dict] = deque(maxlen=100)

    def configured_channels(self) -> list[str]:
        """Return channel names that currently have valid configuration."""
        return [n.channel_name for n in self.notifiers if n.is_configured()]

    def channel_status(self) -> dict[str, bool]:
        """Return mapping of each notifier channel to its configured boolean."""
        return {n.channel_name: n.is_configured() for n in self.notifiers}

    def recent_deliveries(self, limit: int = 20) -> list[dict]:
        """Return newest-first copies of recent dispatch/delivery status records."""
        if limit <= 0:
            return []
        with self._lock:
            return [dict(entry) for entry in islice(reversed(self._delivery_log), limit)]

    def _deliver_all(
        self,
        targets: list[BaseNotifier],
        title: str,
        body: str,
        severity: str,
        pending_records: dict[str, dict] | None = None,
        device_uid: str = "",
        sensor_code: str = "",
        queued_at_utc: str | None = None,
        on_sent: Callable[[str], None] | None = None,
    ) -> list[DeliveryResult]:
        """Deliver alert synchronously across target notifiers and record final delivery state."""
        results: list[DeliveryResult] = []
        for notifier in targets:
            try:
                result = notifier.send(title=title, body=body, severity=severity)
            except Exception as exc:  # pragma: no cover - defensive guard
                # Notifier exceptions can include the provider URL and credentials.
                logger.error("Notifier %s failed (%s)", notifier.channel_name, type(exc).__name__)
                result = DeliveryResult(
                    channel=notifier.channel_name,
                    ok=False,
                    error="Notification failed",
                )
            results.append(result)

            final_status = (
                result.status.value
                if result.status is not None
                else (DeliveryStatus.SENT.value if result.ok else DeliveryStatus.FAILED.value)
            )
            if result.ok and final_status == DeliveryStatus.SENT and on_sent is not None:
                try:
                    on_sent(result.channel)
                except Exception:
                    logger.exception("Could not record delivery for %s", result.channel)
            finished_utc = to_iso_utc(utc_now())

            with self._lock:
                if pending_records is not None and notifier.channel_name in pending_records:
                    rec = pending_records[notifier.channel_name]
                    rec["status"] = final_status
                    rec["status_code"] = result.status_code
                    rec["error"] = result.error
                    rec["finished_at_utc"] = finished_utc
                else:
                    self._delivery_log.append(
                        {
                            "device_uid": device_uid,
                            "sensor_code": sensor_code,
                            "channel": notifier.channel_name,
                            "severity": str(severity),
                            "status": final_status,
                            "queued_at_utc": queued_at_utc or finished_utc,
                            "finished_at_utc": finished_utc,
                            "status_code": result.status_code,
                            "error": result.error,
                        }
                    )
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
        on_sent: Callable[[str], None] | None = None,
    ) -> tuple[list[str], list[DeliveryResult]]:
        """Return queued channels in async mode. Only on_sent confirms delivery."""
        configured = [n for n in self.notifiers if n.is_configured()]
        if not configured:
            return [], []

        key = (device_uid, sensor_code)
        new_rank = severity_rank(severity)
        use_async = self.async_default if async_mode is None else async_mode
        queued_utc = to_iso_utc(now_utc)
        pending_records: dict[str, dict] = {}

        with self._lock:
            last_entry = self._last_sent.get(key)
            if last_entry is not None and cooldown_seconds > 0:
                last_dt, last_rank = last_entry
                elapsed = (now_utc - last_dt).total_seconds()
                if elapsed < cooldown_seconds and new_rank <= last_rank:
                    return [], []
            self._last_sent[key] = (now_utc, new_rank)

            if use_async:
                for notifier in configured:
                    rec = {
                        "device_uid": device_uid,
                        "sensor_code": sensor_code,
                        "channel": notifier.channel_name,
                        "severity": str(severity),
                        "status": DeliveryStatus.PENDING.value,
                        "queued_at_utc": queued_utc,
                        "finished_at_utc": None,
                        "status_code": None,
                        "error": None,
                    }
                    self._delivery_log.append(rec)
                    pending_records[notifier.channel_name] = rec

        plain_title = str(title)
        plain_body = str(body)
        plain_severity = str(severity)

        if use_async:
            thread = threading.Thread(
                target=self._deliver_all,
                args=(
                    configured,
                    plain_title,
                    plain_body,
                    plain_severity,
                    pending_records,
                    device_uid,
                    sensor_code,
                    queued_utc,
                    on_sent,
                ),
                daemon=True,
                name=f"notify-{sensor_code}",
            )
            thread.start()
            return [n.channel_name for n in configured], []

        results = self._deliver_all(
            configured,
            plain_title,
            plain_body,
            plain_severity,
            device_uid=device_uid,
            sensor_code=sensor_code,
            queued_at_utc=queued_utc,
            on_sent=on_sent,
        )
        succeeded = [r.channel for r in results if r.ok]
        return succeeded, results

    def send_test(self) -> list[DeliveryResult]:
        """Synchronously send a Vietnamese test notification, bypassing cooldown."""
        configured = [n for n in self.notifiers if n.is_configured()]
        if not configured:
            return []
        now = utc_now()
        timestamp_str = to_local_str(now) or ""
        title = "Kiểm tra cảnh báo hệ thống IoT"
        body = (
            "Đây là thông báo thử nghiệm từ hệ thống Giám sát Chất lượng Không khí & Khí Gas.\n"
            f"Thời gian (UTC+7): {timestamp_str}"
        )
        return self._deliver_all(
            configured,
            title,
            body,
            "INFO",
            device_uid="manual-test",
            sensor_code="all",
            queued_at_utc=to_iso_utc(now),
        )
