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


def test_sql_aggregates_keyset_streaming_and_incident_time_filter(db_session):
    from app.services.report_service import ReportService

    device_repo = DeviceRepository(db_session)
    reading_repo = ReadingRepository(db_session)
    alert_repo = AlertRepository(db_session)

    base = utc_now() - timedelta(hours=2)
    device = device_repo.get_or_create("esp32-keyset", seen_at=base)
    mq2 = reading_repo.get_sensor_type("mq2")

    # 5 readings where 3 share identical timestamp to stress keyset tie-breaker
    rows = [
        SensorReading(device_id=device.id, sensor_type_id=mq2.id, value=10.0, recorded_at=base),
        SensorReading(device_id=device.id, sensor_type_id=mq2.id, value=20.0, recorded_at=base + timedelta(seconds=1)),
        SensorReading(device_id=device.id, sensor_type_id=mq2.id, value=30.0, recorded_at=base + timedelta(seconds=1)),
        SensorReading(device_id=device.id, sensor_type_id=mq2.id, value=40.0, recorded_at=base + timedelta(seconds=1)),
        SensorReading(device_id=device.id, sensor_type_id=mq2.id, value=50.0, recorded_at=base + timedelta(seconds=2)),
    ]
    reading_repo.add_batch(rows)

    inc_old = alert_repo.create_incident(
        device_id=device.id,
        sensor_type_id=mq2.id,
        severity="WARNING",
        started_at=base - timedelta(days=2),
        ended_at=base - timedelta(days=2, minutes=-5),
        peak_value=180.0,
        threshold_at_trigger=150.0,
        status="RESOLVED",
        message="Old episode",
    )
    inc_cur = alert_repo.create_incident(
        device_id=device.id,
        sensor_type_id=mq2.id,
        severity="DANGER",
        started_at=base + timedelta(seconds=1),
        peak_value=320.0,
        threshold_at_trigger=300.0,
        status="OPEN",
        message="Current episode",
    )
    db_session.commit()

    stats = reading_repo.get_sql_summary_stats(
        base - timedelta(seconds=1), base + timedelta(seconds=5), device_id=device.id
    )
    assert stats[mq2.id]["count"] == 5
    assert stats[mq2.id]["min"] == 10.0
    assert stats[mq2.id]["max"] == 50.0
    assert stats[mq2.id]["avg"] == 30.0

    points = reading_repo.get_range_points(
        base - timedelta(seconds=1), base + timedelta(seconds=5), device_id=device.id
    )
    assert [p.value for p in points[mq2.id]] == [10.0, 20.0, 30.0, 40.0, 50.0]

    batches = list(
        reading_repo.iter_range(
            base - timedelta(seconds=1),
            base + timedelta(seconds=5),
            device_id=device.id,
            batch_size=2,
        )
    )
    assert [len(b) for b in batches] == [2, 2, 1]
    streamed_vals = [r.value for b in batches for r in b]
    assert streamed_vals == [10.0, 20.0, 30.0, 40.0, 50.0]

    csv_bytes = b"".join(ReportService().stream_csv(batches))
    assert csv_bytes.startswith(b"\xef\xbb\xbf")
    assert len(csv_bytes.decode("utf-8-sig").strip().splitlines()) == 6

    cur_incs = alert_repo.list_incidents(
        device_id=device.id, start_utc=base, end_utc=base + timedelta(minutes=5)
    )
    assert [i.id for i in cur_incs] == [inc_cur.id]
    assert inc_old.id not in [i.id for i in cur_incs]
