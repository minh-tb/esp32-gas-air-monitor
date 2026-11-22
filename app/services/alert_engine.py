"""Alert evaluation state machine with hysteresis, spike detection, and notifications."""

from __future__ import annotations

import threading
from datetime import datetime

from sqlalchemy import select

from app.models import AlertIncident, Device, SensorReading, SensorType
from app.repositories import AlertRepository, ReadingRepository
from app.services.notifiers import NotificationDispatcher
from app.utils.time_utils import to_local_str


class AlertEngine:
    """Evaluates incoming sensor readings against threshold and spike rules."""

    HYSTERESIS_FACTOR = 0.90
    HYSTERESIS_REQUIRED_COUNT = 2
    SPIKE_WINDOW_SECONDS = 15.0

    def __init__(
        self,
        alert_repo: AlertRepository,
        reading_repo: ReadingRepository,
        dispatcher: NotificationDispatcher,
        safe_counts: dict[tuple[int, int], int] | None = None,
        state_lock: threading.Lock | None = None,
    ) -> None:
        self.alert_repo = alert_repo
        self.reading_repo = reading_repo
        self.dispatcher = dispatcher
        self._safe_counts = safe_counts if safe_counts is not None else {}
        self._state_lock = state_lock if state_lock is not None else threading.Lock()

    def _set_safe_count(self, key: tuple[int, int], value: int) -> int:
        with self._state_lock:
            self._safe_counts[key] = value
            return value

    def _increment_safe_count(self, key: tuple[int, int]) -> int:
        with self._state_lock:
            new_val = self._safe_counts.get(key, 0) + 1
            self._safe_counts[key] = new_val
            return new_val

    def _resolve_open_spikes(self, device_id: int, sensor_type_id: int, ended_at: datetime) -> None:
        """Close any open SPIKE incidents for this device and sensor when air stabilizes."""
        open_spikes = list(
            self.alert_repo.session.scalars(
                select(AlertIncident).where(
                    AlertIncident.device_id == device_id,
                    AlertIncident.sensor_type_id == sensor_type_id,
                    AlertIncident.status == "OPEN",
                    AlertIncident.severity == "SPIKE",
                )
            )
        )
        for spike_inc in open_spikes:
            spike_inc.status = "RESOLVED"
            spike_inc.ended_at = ended_at

    def _format_alert_copy(
        self,
        device: Device,
        sensor_type: SensorType,
        value: float,
        threshold: float,
        severity: str,
        recorded_at: datetime,
        extra_note: str = "",
    ) -> tuple[str, str]:
        """Build localized Vietnamese alert title and message body."""
        local_time = to_local_str(recorded_at) or ""
        if severity == "SPIKE":
            title = f"Cảnh báo tăng đột biến: {sensor_type.display_name}"
        elif severity == "DANGER":
            title = f"Cảnh báo NGUY HIỂM: {sensor_type.display_name}"
        else:
            title = f"Cảnh báo mức cao: {sensor_type.display_name}"

        lines = [
            f"Thiết bị: {device.name} ({device.device_uid}) - {device.location}",
            f"Giá trị đo: {value:.1f} {sensor_type.unit} (Ngưỡng: {threshold:.1f} {sensor_type.unit})",
            f"Thời điểm (UTC+7): {local_time}",
        ]
        if extra_note:
            lines.append(extra_note)
        return title, "\n".join(lines)

    def evaluate(
        self,
        device: Device,
        sensor_type: SensorType,
        value: float,
        recorded_at: datetime,
        notify: bool = True,
        async_mode: bool | None = None,
        prev_reading: SensorReading | None = None,
    ) -> list[dict]:
        """Evaluate threshold transitions, hysteresis close, and rapid spikes."""
        events: list[dict] = []
        rule = self.alert_repo.get_rule_by_sensor_id(sensor_type.id)
        key = (device.id, sensor_type.id)

        if rule is None or not rule.enabled:
            self._set_safe_count(key, 0)
            return events

        # 1. Threshold severity evaluation
        severity: str | None = None
        threshold_val = 0.0
        if value >= rule.danger_threshold:
            severity = "DANGER"
            threshold_val = rule.danger_threshold
        elif value >= rule.warning_threshold:
            severity = "WARNING"
            threshold_val = rule.warning_threshold

        open_inc = self.alert_repo.get_open_incident(device.id, sensor_type.id)

        if severity is not None:
            self._set_safe_count(key, 0)
            if open_inc is not None:
                if value > open_inc.peak_value:
                    open_inc.peak_value = value
                if open_inc.severity == "WARNING" and severity == "DANGER":
                    open_inc.severity = "DANGER"
                    open_inc.threshold_at_trigger = rule.danger_threshold
                    title, body = self._format_alert_copy(
                        device, sensor_type, value, rule.danger_threshold, "DANGER", recorded_at
                    )
                    open_inc.message = (
                        f"{sensor_type.display_name} tăng lên mức NGUY HIỂM ({value:.1f} {sensor_type.unit})"
                    )
                    if notify:
                        channels, _ = self.dispatcher.dispatch(
                            device_uid=device.device_uid,
                            sensor_code=sensor_type.code,
                            title=title,
                            body=body,
                            severity="DANGER",
                            now_utc=recorded_at,
                            cooldown_seconds=rule.cooldown_seconds,
                            async_mode=async_mode,
                        )
                        if channels:
                            existing = {
                                c for c in open_inc.notified_channels.split(",") if c
                            }
                            existing.update(channels)
                            open_inc.notified_channels = ",".join(sorted(existing))
                    events.append(
                        {
                            "action": "escalated",
                            "incident_id": open_inc.id,
                            "sensor": sensor_type.code,
                            "severity": "DANGER",
                            "value": value,
                        }
                    )
                else:
                    events.append(
                        {
                            "action": "updated",
                            "incident_id": open_inc.id,
                            "sensor": sensor_type.code,
                            "severity": open_inc.severity,
                            "value": value,
                        }
                    )
            else:
                notified_str = ""
                if severity == "DANGER" and notify:
                    title, body = self._format_alert_copy(
                        device, sensor_type, value, threshold_val, "DANGER", recorded_at
                    )
                    channels, _ = self.dispatcher.dispatch(
                        device_uid=device.device_uid,
                        sensor_code=sensor_type.code,
                        title=title,
                        body=body,
                        severity="DANGER",
                        now_utc=recorded_at,
                        cooldown_seconds=rule.cooldown_seconds,
                        async_mode=async_mode,
                    )
                    notified_str = ",".join(channels)

                level_label = "NGUY HIỂM" if severity == "DANGER" else "CẢNH BÁO"
                msg = (
                    f"{sensor_type.display_name} vượt ngưỡng {level_label}: "
                    f"{value:.1f} {sensor_type.unit} (>= {threshold_val:.1f})"
                )
                incident = self.alert_repo.create_incident(
                    device_id=device.id,
                    sensor_type_id=sensor_type.id,
                    severity=severity,
                    started_at=recorded_at,
                    peak_value=value,
                    threshold_at_trigger=threshold_val,
                    status="OPEN",
                    notified_channels=notified_str,
                    message=msg,
                )
                events.append(
                    {
                        "action": "opened",
                        "incident_id": incident.id,
                        "sensor": sensor_type.code,
                        "severity": severity,
                        "value": value,
                    }
                )
        else:
            # Below warning threshold -> check hysteresis band (< 90% of warning)
            safe_cutoff = rule.warning_threshold * self.HYSTERESIS_FACTOR
            if value < safe_cutoff:
                safe_streak = self._increment_safe_count(key)
                if safe_streak >= self.HYSTERESIS_REQUIRED_COUNT:
                    if open_inc is not None:
                        open_inc.status = "RESOLVED"
                        open_inc.ended_at = recorded_at
                        events.append(
                            {
                                "action": "resolved",
                                "incident_id": open_inc.id,
                                "sensor": sensor_type.code,
                                "severity": open_inc.severity,
                                "value": value,
                            }
                        )
                    self._resolve_open_spikes(device.id, sensor_type.id, recorded_at)
                    self._set_safe_count(key, 0)
            else:
                self._set_safe_count(key, 0)

        # 2. Rapid spike check relative to previous reading within 15 seconds
        prior = (
            prev_reading
            if prev_reading is not None
            else self.reading_repo.get_previous_reading(
                device.id, sensor_type.id, before_utc=recorded_at
            )
        )
        if prior is not None:
            elapsed = (recorded_at - prior.recorded_at).total_seconds()
            delta = value - prior.value
            if 0.0 <= elapsed <= self.SPIKE_WINDOW_SECONDS and delta >= rule.spike_delta_threshold:
                spike_status = "RESOLVED" if value < rule.warning_threshold else "OPEN"
                spike_ended = recorded_at if spike_status == "RESOLVED" else None
                notified_str = ""
                if notify and value >= rule.warning_threshold:
                    note = f"Tăng +{delta:.1f} {sensor_type.unit} trong {elapsed:.0f}s."
                    title, body = self._format_alert_copy(
                        device,
                        sensor_type,
                        value,
                        rule.spike_delta_threshold,
                        "SPIKE",
                        recorded_at,
                        extra_note=note,
                    )
                    channels, _ = self.dispatcher.dispatch(
                        device_uid=device.device_uid,
                        sensor_code=sensor_type.code,
                        title=title,
                        body=body,
                        severity="SPIKE",
                        now_utc=recorded_at,
                        cooldown_seconds=rule.cooldown_seconds,
                        async_mode=async_mode,
                    )
                    notified_str = ",".join(channels)

                spike_msg = (
                    f"{sensor_type.display_name} tăng đột biến +{delta:.1f} "
                    f"{sensor_type.unit} trong {elapsed:.0f}s (tới {value:.1f} {sensor_type.unit})"
                )
                spike_inc = self.alert_repo.create_incident(
                    device_id=device.id,
                    sensor_type_id=sensor_type.id,
                    severity="SPIKE",
                    started_at=recorded_at,
                    ended_at=spike_ended,
                    peak_value=value,
                    threshold_at_trigger=rule.spike_delta_threshold,
                    status=spike_status,
                    notified_channels=notified_str,
                    message=spike_msg,
                )
                events.append(
                    {
                        "action": "spike",
                        "incident_id": spike_inc.id,
                        "sensor": sensor_type.code,
                        "severity": "SPIKE",
                        "value": value,
                        "delta": round(delta, 2),
                    }
                )

        return events
