"""Tests for SQLAlchemy models, WAL database manager, seeding, and repositories."""

from __future__ import annotations

from datetime import timedelta

from app.db import seed_defaults
from app.models import SensorReading
from app.repositories import AlertRepository, DeviceRepository, ReadingRepository
from app.utils.time_utils import utc_now


def test_seed_defaults_includes_three_mq_and_pm25_idempotently(db_session):
    reading_repo = ReadingRepository(db_session)
    alert_repo = AlertRepository(db_session)

    sensors = {s.code: s for s in reading_repo.list_sensor_types()}
    assert set(sensors.keys()) == {"mq2", "mq9", "mq135", "pm25"}
    assert sensors["pm25"].unit == "µg/m³"
    assert sensors["pm25"].color == "#ab47bc"
    assert sensors["mq2"].r0_calibrated == 1.06

    # Re-seeding must not duplicate rows
    seed_defaults(db_session)
    db_session.commit()
    assert len(reading_repo.list_sensor_types()) == 4

    rules = {r.sensor_type.code: r for r in alert_repo.list_rules()}
    assert rules["mq2"].danger_threshold == 300.0
    assert rules["mq9"].danger_threshold == 50.0
    assert rules["mq135"].danger_threshold == 1000.0
    assert rules["pm25"].warning_threshold == 35.0
    assert rules["pm25"].danger_threshold == 75.0


def test_device_reading_and_incident_repositories(db_session):
    device_repo = DeviceRepository(db_session)
    reading_repo = ReadingRepository(db_session)
    alert_repo = AlertRepository(db_session)

    t0 = utc_now() - timedelta(minutes=10)
    t1 = t0 + timedelta(seconds=2)

    device = device_repo.get_or_create("esp32-gas-01", location="Phòng Lab", seen_at=t0)
    assert device.id is not None
    mq2 = reading_repo.get_sensor_type("mq2")
    assert mq2 is not None

    reading_repo.add_batch(
        [
            SensorReading(
                device_id=device.id,
                sensor_type_id=mq2.id,
                value=120.0,
                raw_voltage=1.10,
                recorded_at=t0,
            ),
            SensorReading(
                device_id=device.id,
                sensor_type_id=mq2.id,
                value=340.0,
                raw_voltage=2.35,
                recorded_at=t1,
            ),
        ]
    )

    latest = reading_repo.get_latest_per_sensor(device.id)
    assert latest["mq2"].value == 340.0

    prev = reading_repo.get_previous_reading(device.id, mq2.id, before_utc=t1)
    assert prev is not None and prev.value == 120.0

    incident = alert_repo.create_incident(
        device_id=device.id,
        sensor_type_id=mq2.id,
        severity="DANGER",
        started_at=t1,
        peak_value=340.0,
        threshold_at_trigger=300.0,
        message="Vượt ngưỡng nguy hiểm",
    )
    assert alert_repo.get_open_incident(device.id, mq2.id).id == incident.id

    incident.status = "RESOLVED"
    incident.ended_at = t1 + timedelta(seconds=20)
    db_session.flush()

    assert alert_repo.get_open_incident(device.id, mq2.id) is None
    assert len(alert_repo.list_incidents(status="resolved")) == 1
