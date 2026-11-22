"""Tests for AnalyticsService stats, P95, correlation, Z-score anomalies, and edge cases."""

from __future__ import annotations

from datetime import timedelta

from app.models import SensorReading
from app.repositories import AlertRepository, DeviceRepository, ReadingRepository
from app.services.analytics_service import AnalyticsService
from app.utils.time_utils import utc_now


def _make_service(db_session):
    return (
        AnalyticsService(
            ReadingRepository(db_session),
            AlertRepository(db_session),
            DeviceRepository(db_session),
        ),
        DeviceRepository(db_session),
        ReadingRepository(db_session),
    )


def test_analytics_empty_db_and_single_constant_reading(db_session):
    analytics, device_repo, reading_repo = _make_service(db_session)
    now = utc_now()

    empty = analytics.compute_analytics(now - timedelta(hours=1), now, range_key="1h")
    assert empty["has_data"] is False
    assert empty["safety_verdict"] == "CHƯA CÓ DỮ LIỆU"
    assert empty["correlation"] is None

    # Single reading -> std == 0, no ZeroDivisionError
    dev = device_repo.get_or_create("esp32-01", seen_at=now)
    mq2 = reading_repo.get_sensor_type("mq2")
    reading_repo.add_batch(
        [SensorReading(device_id=dev.id, sensor_type_id=mq2.id, value=55.0, recorded_at=now)]
    )
    db_session.commit()

    single = analytics.compute_analytics(now - timedelta(hours=1), now + timedelta(seconds=1))
    assert single["has_data"] is True
    assert single["safety_verdict"] == "AN TOÀN"
    assert single["summary_stats"]["mq2"]["std"] == 0.0
    assert single["summary_stats"]["mq2"]["p95"] == 55.0
    assert single["anomalies"]["mq2"] == []
    assert single["correlation"] is None


def test_analytics_stats_p95_correlation_and_zscore_anomalies(db_session):
    analytics, device_repo, reading_repo = _make_service(db_session)
    base = utc_now() - timedelta(minutes=30)
    dev = device_repo.get_or_create("esp32-01", seen_at=base)
    mq2 = reading_repo.get_sensor_type("mq2")
    mq9 = reading_repo.get_sensor_type("mq9")

    # 20 samples linearly correlated between mq2 and mq9, plus 1 strong outlier at index 19
    batch = []
    for i in range(20):
        ts = base + timedelta(minutes=i)
        v_mq2 = 50.0 + i * 2.0 if i < 19 else 500.0
        v_mq9 = 5.0 + i * 0.5 if i < 19 else 45.0
        batch.append(
            SensorReading(device_id=dev.id, sensor_type_id=mq2.id, value=v_mq2, recorded_at=ts)
        )
        batch.append(
            SensorReading(device_id=dev.id, sensor_type_id=mq9.id, value=v_mq9, recorded_at=ts)
        )
    reading_repo.add_batch(batch)
    db_session.commit()

    res = analytics.compute_analytics(base - timedelta(minutes=1), base + timedelta(minutes=25))
    assert res["has_data"] is True
    assert res["safety_verdict"] == "NGUY HIỂM"  # mq2=500 >= 300 danger

    stats2 = res["summary_stats"]["mq2"]
    assert stats2["min"] == 50.0
    assert stats2["max"] == 500.0
    assert stats2["breach_count"] == 1
    assert stats2["p95"] > 100.0

    # Outlier at 500.0 must be flagged as Z-score anomaly
    assert len(res["anomalies"]["mq2"]) == 1
    assert res["anomalies"]["mq2"][0]["value"] == 500.0
    assert res["anomalies"]["mq2"][0]["z_score"] >= 3.0

    # Strong positive Pearson correlation between mq2 and mq9
    corr = res["correlation"]
    assert corr is not None
    assert corr["sensors"] == ["mq2", "mq9"]
    assert corr["matrix"][0][1] > 0.95


def test_analytics_downsampling_preserves_peaks_and_anomalies(db_session):
    analytics, device_repo, reading_repo = _make_service(db_session)
    base = utc_now() - timedelta(hours=12)
    dev = device_repo.get_or_create("esp32-01", seen_at=base)
    mq2 = reading_repo.get_sensor_type("mq2")

    batch = []
    for i in range(650):
        ts = base + timedelta(seconds=i * 60)
        val = 420.0 if i == 333 else 60.0 + (i % 5)
        batch.append(
            SensorReading(device_id=dev.id, sensor_type_id=mq2.id, value=val, recorded_at=ts)
        )
    reading_repo.add_batch(batch)
    db_session.commit()

    res = analytics.compute_analytics(base - timedelta(minutes=1), base + timedelta(hours=13))
    sampled_vals = res["series"]["mq2"]["values"]
    assert len(sampled_vals) <= 500
    assert 420.0 in sampled_vals
