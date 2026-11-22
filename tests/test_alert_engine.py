"""Tests for AlertEngine hysteresis/spikes and TelemetryService ingestion validation."""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import MagicMock

import pytest

from app.repositories import AlertRepository, DeviceRepository, ReadingRepository
from app.services.alert_engine import AlertEngine
from app.services.notifiers import BaseNotifier, DeliveryResult, NotificationDispatcher
from app.services.telemetry_service import TelemetryService, ValidationError
from app.utils.time_utils import utc_now


def _build_services(db_session, notifier=None):
    device_repo = DeviceRepository(db_session)
    reading_repo = ReadingRepository(db_session)
    alert_repo = AlertRepository(db_session)
    notifiers = [notifier] if notifier is not None else []
    dispatcher = NotificationDispatcher(notifiers, async_default=False)
    engine = AlertEngine(alert_repo, reading_repo, dispatcher)
    telemetry = TelemetryService(device_repo, reading_repo, alert_repo, engine)
    return telemetry, alert_repo, reading_repo


def test_warning_escalation_and_two_step_hysteresis_resolve(db_session):
    tg = MagicMock(spec=BaseNotifier)
    tg.channel_name = "telegram"
    tg.is_configured.return_value = True
    tg.send.return_value = DeliveryResult(channel="telegram", ok=True, status_code=200)

    telemetry, alert_repo, _ = _build_services(db_session, notifier=tg)
    t0 = utc_now() - timedelta(minutes=5)

    # 1. Cross WARNING (mq2 warning = 150, danger = 300) -> opens WARNING, no external notify
    res1 = telemetry.ingest(
        {"device_id": "esp32-01", "readings": {"mq2": {"value": 180.0, "voltage": 1.3}}},
        recorded_at=t0,
    )
    assert res1.events[0]["action"] == "opened"
    assert res1.events[0]["severity"] == "WARNING"
    assert tg.send.call_count == 0

    # 2. Escalate to DANGER -> upgrades incident, updates peak, dispatches notification
    res2 = telemetry.ingest(
        {"device_id": "esp32-01", "readings": {"mq2": {"value": 340.0, "voltage": 2.2}}},
        recorded_at=t0 + timedelta(seconds=20),
    )
    assert any(e["action"] == "escalated" for e in res2.events)
    assert tg.send.call_count == 1

    inc = alert_repo.list_incidents(status="open")[0]
    assert inc.severity == "DANGER"
    assert inc.peak_value == 340.0
    assert inc.notified_channels == "telegram"

    # 3. Dip to 140 (<150 warning, but >= 135 = 90% of 150) -> stays OPEN
    telemetry.ingest(
        {"device_id": "esp32-01", "readings": {"mq2": 140.0}},
        recorded_at=t0 + timedelta(seconds=40),
    )
    assert len(alert_repo.list_incidents(status="open")) == 1

    # 4. First reading below 90% (110 < 135) -> still OPEN (need 2 consecutive)
    telemetry.ingest(
        {"device_id": "esp32-01", "readings": {"mq2": 110.0}},
        recorded_at=t0 + timedelta(seconds=60),
    )
    assert len(alert_repo.list_incidents(status="open")) == 1

    # 5. Second consecutive reading below 90% (105 < 135) -> RESOLVED
    res5 = telemetry.ingest(
        {"device_id": "esp32-01", "readings": {"mq2": 105.0}},
        recorded_at=t0 + timedelta(seconds=80),
    )
    assert any(e["action"] == "resolved" for e in res5.events)
    assert len(alert_repo.list_incidents(status="open")) == 0
    resolved = alert_repo.list_incidents(status="resolved")[0]
    assert resolved.ended_at == t0 + timedelta(seconds=80)


def test_spike_detection_and_notify_false_for_seeding(db_session):
    tg = MagicMock(spec=BaseNotifier)
    tg.channel_name = "telegram"
    tg.is_configured.return_value = True
    tg.send.return_value = DeliveryResult(channel="telegram", ok=True, status_code=200)

    telemetry, alert_repo, _ = _build_services(db_session, notifier=tg)
    t0 = utc_now() - timedelta(minutes=2)

    telemetry.ingest(
        {"device_id": "esp32-01", "mq9": 5.0},
        recorded_at=t0,
        notify=False,
    )
    # Jump +25 ppm in 4s (mq9 warning=25, spike=15) with notify=False
    res = telemetry.ingest(
        {"device_id": "esp32-01", "mq9": 30.0},
        recorded_at=t0 + timedelta(seconds=4),
        notify=False,
    )
    severities = {e["severity"] for e in res.events}
    assert {"WARNING", "SPIKE"}.issubset(severities)
    assert tg.send.call_count == 0
    assert len(alert_repo.list_incidents()) == 2


def test_dynamic_sensor_registration_and_validation_errors(db_session):
    telemetry, alert_repo, reading_repo = _build_services(db_session)

    res = telemetry.ingest(
        {
            "device_id": "esp32-02",
            "location": "Kho",
            "readings": {
                "mq2": {"value": 80.0, "voltage": 0.9},
                "pm25": {"value": 18.5, "voltage": 0.4},
                "temperature": {"value": 29.4},
            },
        }
    )
    assert res.inserted_count == 3
    assert res.auto_registered_sensors == ["temperature"]

    temp_sensor = reading_repo.get_sensor_type("temperature")
    assert temp_sensor is not None and temp_sensor.unit == "°C"
    temp_rule = alert_repo.get_rule_by_sensor_code("temperature")
    assert temp_rule is not None and temp_rule.enabled is False

    for bad_payload in [
        {},
        {"device_id": "esp32-01"},
        {"device_id": "esp32-01", "readings": {}},
        {"device_id": "esp32-01", "readings": {"mq2": -5}},
        {"device_id": "esp32-01", "readings": {"mq2": float("nan")}},
        {"device_id": "esp32-01", "readings": {"mq2": True}},
        {"device_id": "", "mq2": 10},
    ]:
        with pytest.raises(ValidationError):
            telemetry.ingest(bad_payload)
