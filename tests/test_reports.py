"""Tests for Plotly uirevision specs and matplotlib DejaVu Sans PDF/PNG/CSV exports."""

from __future__ import annotations

import warnings
from datetime import timedelta

from app.models import SensorReading
from app.repositories import AlertRepository, DeviceRepository, ReadingRepository
from app.services.analytics_service import AnalyticsService
from app.services.chart_service import ChartService
from app.services.report_service import ReportService
from app.utils.time_utils import utc_now


def test_plotly_charts_contain_uirevision_and_handle_empty_and_populated(db_session):
    device_repo = DeviceRepository(db_session)
    reading_repo = ReadingRepository(db_session)
    alert_repo = AlertRepository(db_session)
    analytics_svc = AnalyticsService(reading_repo, alert_repo, device_repo)
    chart_svc = ChartService()

    now = utc_now()
    sensors = {s.code: s for s in reading_repo.list_sensor_types()}
    rules = {r.sensor_type.code: r for r in alert_repo.list_rules()}

    # Empty state
    live_empty = chart_svc.build_live_figure([], sensors, rules)
    assert live_empty["layout"]["uirevision"] == "live-monitor-v1"

    empty_analytics = analytics_svc.compute_analytics(now - timedelta(hours=1), now, range_key="1h")
    hist_empty = chart_svc.build_historical_figure(empty_analytics, "1h")
    assert hist_empty["layout"]["uirevision"] == "history-1h"

    # Populated state including pm25
    dev = device_repo.get_or_create("esp32-01", seen_at=now)
    batch = []
    for i in range(12):
        ts = now - timedelta(minutes=12 - i)
        for code, val in [("mq2", 90 + i * 5), ("mq9", 10 + i), ("mq135", 500 + i * 10), ("pm25", 20 + i)]:
            st = sensors[code]
            batch.append(SensorReading(device_id=dev.id, sensor_type_id=st.id, value=float(val), recorded_at=ts))
    reading_repo.add_batch(batch)
    db_session.commit()

    window = reading_repo.get_recent_window(dev.id, limit_timestamps=30)
    live_fig = chart_svc.build_live_figure(window, sensors, rules)
    assert live_fig["layout"]["uirevision"] == "live-monitor-v1"
    assert len(live_fig["data"]) == 4

    pop_analytics = analytics_svc.compute_analytics(now - timedelta(hours=1), now + timedelta(seconds=1), range_key="1h")
    assert chart_svc.build_historical_figure(pop_analytics, "1h")["layout"]["uirevision"] == "history-1h"
    assert chart_svc.build_bucket_bar_figure(pop_analytics)["layout"]["uirevision"] == "bucket-bars-v1"
    assert chart_svc.build_correlation_heatmap(pop_analytics)["layout"]["uirevision"] == "corr-heatmap-v1"


def test_matplotlib_pdf_png_dejavu_sans_vietnamese_and_csv_bom(db_session):
    device_repo = DeviceRepository(db_session)
    reading_repo = ReadingRepository(db_session)
    alert_repo = AlertRepository(db_session)
    analytics_svc = AnalyticsService(reading_repo, alert_repo, device_repo)
    report_svc = ReportService()

    now = utc_now()
    # Empty reports must generate valid PDF/PNG/CSV without crashing
    empty_analytics = analytics_svc.compute_analytics(now - timedelta(hours=1), now)
    empty_pdf = report_svc.generate_pdf(empty_analytics, [], {"device_uid": "ALL"}, "1 giờ")
    empty_png = report_svc.generate_png(empty_analytics, [], {"device_uid": "ALL"}, "1 giờ")
    assert empty_pdf.startswith(b"%PDF-")
    assert empty_png.startswith(b"\x89PNG")

    # Populated reports with Vietnamese & µg/m³ must emit zero missing-glyph warnings
    sensors = {s.code: s for s in reading_repo.list_sensor_types()}
    dev = device_repo.get_or_create("esp32-01", name="Trạm Phòng Thí Nghiệm", location="Tầng 3", seen_at=now)
    batch = []
    for i in range(15):
        ts = now - timedelta(minutes=15 - i)
        for code, val in [("mq2", 100.0 + i * 2), ("mq9", 12.0 + i), ("mq135", 520.0 + i * 5), ("pm25", 28.0 + i)]:
            batch.append(
                SensorReading(
                    device_id=dev.id,
                    sensor_type_id=sensors[code].id,
                    value=val,
                    raw_voltage=1.15,
                    recorded_at=ts,
                )
            )
    reading_repo.add_batch(batch)
    db_session.commit()

    analytics = analytics_svc.compute_analytics(now - timedelta(hours=1), now + timedelta(seconds=1))
    incidents = [
        {
            "started_at_local": "2026-11-22 15:00:00",
            "sensor_code": "pm25",
            "severity": "WARNING",
            "status": "OPEN",
            "peak_value": 42.0,
            "notified_channels": "telegram",
            "message": "Bụi mịn PM2.5 vượt ngưỡng (µg/m³)",
        }
    ]
    device_info = {"device_uid": dev.device_uid, "name": dev.name, "location": dev.location}

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        pdf_bytes = report_svc.generate_pdf(analytics, incidents, device_info, "1 giờ gần nhất")
        png_bytes = report_svc.generate_png(analytics, incidents, device_info, "1 giờ gần nhất")

    glyph_warnings = [
        str(w.message) for w in caught if "missing from font" in str(w.message).lower()
    ]
    assert glyph_warnings == [], f"Missing glyph warnings: {glyph_warnings}"
    assert pdf_bytes.startswith(b"%PDF-") and len(pdf_bytes) > 5000
    assert png_bytes.startswith(b"\x89PNG") and len(png_bytes) > 5000

    rows = reading_repo.get_range(now - timedelta(hours=1), now + timedelta(seconds=1))
    csv_bytes = report_svc.generate_csv(rows)
    assert csv_bytes.startswith(b"\xef\xbb\xbf")  # UTF-8 BOM
    decoded = csv_bytes.decode("utf-8-sig")
    assert "thoi_gian_local,thiet_bi,ma_cam_bien" in decoded
    assert "µg/m³" in decoded
