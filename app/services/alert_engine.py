"""Alert evaluation state machine with hysteresis, spike detection, and notifications."""

from __future__ import annotations

import threading
from collections.abc import Callable
from datetime import datetime
from functools import partial

from sqlalchemy import select

from app.constants import AlertSeverity, IncidentStatus
from app.models import AlertIncident, AlertRule, Device, SensorReading, SensorType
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
                    AlertIncident.status == IncidentStatus.OPEN.value,
                    AlertIncident.severity == AlertSeverity.SPIKE.value,
                )
            )
        )
        for spike_inc in open_spikes:
            spike_inc.status = IncidentStatus.RESOLVED.value
            spike_inc.ended_at = ended_at

    def _format_alert_copy(
        self,
        device: Device,
        sensor_type: SensorType,
        value: float,
        threshold: float,
        severity: AlertSeverity | str,
        recorded_at: datetime,
        extra_note: str = "",
    ) -> tuple[str, str]:
        """Build localized Vietnamese alert title and message body."""
        local_time = to_local_str(recorded_at) or ""
        sev_upper = str(severity).upper()
        if sev_upper == AlertSeverity.SPIKE:
            title = f"Cảnh báo tăng đột biến: {sensor_type.display_name}"
        elif sev_upper == AlertSeverity.DANGER:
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

    @staticmethod
    def _classify_threshold(value: float, rule: AlertRule) -> tuple[AlertSeverity | None, float]:
        """Classify a reading against configured danger and warning thresholds."""
        if value >= rule.danger_threshold:
            return AlertSeverity.DANGER, rule.danger_threshold
        if value >= rule.warning_threshold:
            return AlertSeverity.WARNING, rule.warning_threshold
        return None, 0.0

    def _handle_threshold_breach(
        self,
        device: Device,
        sensor_type: SensorType,
        rule: AlertRule,
        value: float,
        recorded_at: datetime,
        severity: AlertSeverity,
        threshold_val: float,
        open_inc: AlertIncident | None,
    ) -> dict:
        """Open a new threshold incident or escalate/update an active episode."""
        self._set_safe_count((device.id, sensor_type.id), 0)

        if open_inc is not None:
            if value > open_inc.peak_value:
                open_inc.peak_value = value
            if open_inc.severity == AlertSeverity.WARNING and severity == AlertSeverity.DANGER:
                open_inc.severity = AlertSeverity.DANGER.value
                open_inc.threshold_at_trigger = rule.danger_threshold
                open_inc.message = (
                    f"{sensor_type.display_name} tăng lên mức NGUY HIỂM "
                    f"({value:.1f} {sensor_type.unit})"
                )
                return {
                    "action": "escalated",
                    "incident_id": open_inc.id,
                    "sensor": sensor_type.code,
                    "severity": AlertSeverity.DANGER.value,
                    "value": value,
                }

            return {
                "action": "updated",
                "incident_id": open_inc.id,
                "sensor": sensor_type.code,
                "severity": open_inc.severity,
                "value": value,
            }

        level_label = "NGUY HIỂM" if severity == AlertSeverity.DANGER else "CẢNH BÁO"
        msg = (
            f"{sensor_type.display_name} vượt ngưỡng {level_label}: "
            f"{value:.1f} {sensor_type.unit} (>= {threshold_val:.1f})"
        )
        incident = self.alert_repo.create_incident(
            device_id=device.id,
            sensor_type_id=sensor_type.id,
            severity=severity.value,
            started_at=recorded_at,
            peak_value=value,
            threshold_at_trigger=threshold_val,
            status=IncidentStatus.OPEN.value,
            message=msg,
        )
        return {
            "action": "opened",
            "incident_id": incident.id,
            "sensor": sensor_type.code,
            "severity": severity.value,
            "value": value,
        }

    def _handle_hysteresis_recovery(
        self,
        device: Device,
        sensor_type: SensorType,
        rule: AlertRule,
        value: float,
        recorded_at: datetime,
        open_inc: AlertIncident | None,
    ) -> dict | None:
        """Resolve open alerts once readings remain below 90% warning for two straight samples."""
        key = (device.id, sensor_type.id)
        safe_cutoff = rule.warning_threshold * self.HYSTERESIS_FACTOR
        if value >= safe_cutoff:
            self._set_safe_count(key, 0)
            return None

        safe_streak = self._increment_safe_count(key)
        if safe_streak < self.HYSTERESIS_REQUIRED_COUNT:
            return None

        event: dict | None = None
        if open_inc is not None:
            open_inc.status = IncidentStatus.RESOLVED.value
            open_inc.ended_at = recorded_at
            event = {
                "action": "resolved",
                "incident_id": open_inc.id,
                "sensor": sensor_type.code,
                "severity": open_inc.severity,
                "value": value,
            }
        self._resolve_open_spikes(device.id, sensor_type.id, recorded_at)
        self._set_safe_count(key, 0)
        return event

    def _evaluate_spike(
        self,
        device: Device,
        sensor_type: SensorType,
        rule: AlertRule,
        value: float,
        recorded_at: datetime,
        prev_reading: SensorReading | None,
    ) -> dict | None:
        """Detect rapid positive concentration jumps within SPIKE_WINDOW_SECONDS."""
        prior = (
            prev_reading
            if prev_reading is not None
            else self.reading_repo.get_previous_reading(
                device.id, sensor_type.id, before_utc=recorded_at
            )
        )
        if prior is None:
            return None

        elapsed = (recorded_at - prior.recorded_at).total_seconds()
        delta = value - prior.value
        if not (0.0 <= elapsed <= self.SPIKE_WINDOW_SECONDS and delta >= rule.spike_delta_threshold):
            return None

        above_warning = value >= rule.warning_threshold
        spike_status = IncidentStatus.OPEN.value if above_warning else IncidentStatus.RESOLVED.value
        spike_ended = None if above_warning else recorded_at
        spike_msg = (
            f"{sensor_type.display_name} tăng đột biến +{delta:.1f} "
            f"{sensor_type.unit} trong {elapsed:.0f}s (tới {value:.1f} {sensor_type.unit})"
        )
        spike_inc = self.alert_repo.create_incident(
            device_id=device.id,
            sensor_type_id=sensor_type.id,
            severity=AlertSeverity.SPIKE.value,
            started_at=recorded_at,
            ended_at=spike_ended,
            peak_value=value,
            threshold_at_trigger=rule.spike_delta_threshold,
            status=spike_status,
            message=spike_msg,
        )
        return {
            "action": "spike",
            "incident_id": spike_inc.id,
            "sensor": sensor_type.code,
            "severity": AlertSeverity.SPIKE.value,
            "value": value,
            "delta": round(delta, 2),
        }

    def evaluate(
        self,
        device: Device,
        sensor_type: SensorType,
        value: float,
        recorded_at: datetime,
        notifications: list[Callable[[], object]] | None = None,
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

        severity, threshold_val = self._classify_threshold(value, rule)
        open_inc = self.alert_repo.get_open_incident(device.id, sensor_type.id)

        if severity is not None:
            events.append(
                self._handle_threshold_breach(
                    device, sensor_type, rule, value, recorded_at,
                    severity, threshold_val, open_inc,
                )
            )
        else:
            resolved_event = self._handle_hysteresis_recovery(
                device, sensor_type, rule, value, recorded_at, open_inc
            )
            if resolved_event is not None:
                events.append(resolved_event)

        spike_event = self._evaluate_spike(
            device, sensor_type, rule, value, recorded_at, prev_reading
        )
        if spike_event is not None:
            events.append(spike_event)

        if notifications is not None:
            for event in events:
                action = event["action"]
                note = ""
                if action in {"opened", "escalated"} and event["severity"] == AlertSeverity.DANGER:
                    threshold = rule.danger_threshold
                elif action == "spike" and value >= rule.warning_threshold:
                    threshold = rule.spike_delta_threshold
                    if prev_reading is not None:
                        elapsed = (recorded_at - prev_reading.recorded_at).total_seconds()
                        note = f"Tăng +{event['delta']:.1f} {sensor_type.unit} trong {elapsed:.0f}s."
                else:
                    continue
                title, body = self._format_alert_copy(
                    device, sensor_type, value, threshold, event["severity"], recorded_at, note
                )
                # No ORM objects or request context are passed to the background worker.
                notifications.append(partial(
                    self.dispatcher.dispatch,
                    device_uid=device.device_uid,
                    sensor_code=sensor_type.code,
                    title=title,
                    body=body,
                    severity=event["severity"],
                    now_utc=recorded_at,
                    cooldown_seconds=rule.cooldown_seconds,
                    async_mode=async_mode,
                    on_sent=self.alert_repo.delivery_recorder(event["incident_id"]),
                ))

        return events
