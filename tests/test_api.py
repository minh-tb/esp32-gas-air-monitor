"""Integration tests for REST API (/api/v1/*) and offline web dashboard routes."""

from __future__ import annotations

import threading
import time
from unittest.mock import MagicMock

import pytest

from app import create_app
from app.config import TestingConfig
from app.services.notifiers import BaseNotifier, DeliveryResult


@pytest.fixture()
def client():
    app = create_app(TestingConfig)
    with app.test_client() as test_client:
        yield test_client, app
    app.extensions["db_manager"].dispose()


def _headers(api_key: str = TestingConfig.INGEST_API_KEY) -> dict[str, str]:
    return {"X-API-Key": api_key}


def test_ingest_auth_validation_and_flat_plus_structured_payloads(client):
    test_client, _ = client

    # Missing or bad API key -> 401
    assert test_client.post("/api/v1/readings", json={"device_id": "d1", "mq2": 50}).status_code == 401
    assert (
        test_client.post(
            "/api/v1/readings",
            headers=_headers("wrong-key"),
            json={"device_id": "d1", "mq2": 50},
        ).status_code
        == 401
    )

    # Invalid payloads -> 400
    assert test_client.post("/api/v1/readings", headers=_headers(), json={}).status_code == 400
    assert (
        test_client.post(
            "/api/v1/readings",
            headers=_headers(),
            json={"device_id": "esp32-1", "readings": {"mq2": -10}},
        ).status_code
        == 400
    )

    # Structured payload including optional pm25 -> 201
    resp = test_client.post(
        "/api/v1/readings",
        headers=_headers(),
        json={
            "device_id": "esp32-01",
            "location": "Phòng Lab",
            "readings": {
                "mq2": {"value": 115.4, "voltage": 1.08},
                "mq9": {"value": 12.1, "voltage": 0.78},
                "mq135": {"value": 540.0, "voltage": 1.42},
                "pm25": {"value": 24.5, "voltage": 0.65},
            },
        },
    )
    assert resp.status_code == 201
    body = resp.get_json()
    assert body["inserted"] == 4

    # Flat payload fallback -> 201
    resp2 = test_client.post(
        "/api/v1/readings",
        headers=_headers(),
        json={"device_id": "esp32-01", "mq2": 325.0, "mq9": 15.0, "mq135": 580.0},
    )
    assert resp2.status_code == 201
    assert any(e["severity"] == "DANGER" for e in resp2.get_json()["events"])


def test_latest_analytics_thresholds_incidents_and_exports(client):
    test_client, app = client

    # Populate sample readings (including danger breach on mq2)
    for idx, mq2_val in enumerate([80.0, 95.0, 350.0]):
        test_client.post(
            "/api/v1/readings",
            headers=_headers(),
            json={
                "device_id": "esp32-01",
                "readings": {
                    "mq2": {"value": mq2_val, "voltage": 1.2 + idx * 0.2},
                    "mq9": {"value": 14.0 + idx, "voltage": 0.8},
                    "mq135": {"value": 510.0 + idx * 15, "voltage": 1.4},
                },
            },
        )

    latest_resp = test_client.get("/api/v1/latest")
    assert latest_resp.status_code == 200
    latest_data = latest_resp.get_json()
    assert latest_data["online"] is True
    assert latest_data["safety_verdict"] == "NGUY HIỂM"
    assert latest_data["live_figure"]["layout"]["uirevision"] == "live-monitor-v1"
    assert latest_data["latest"]["mq2"]["value"] == 350.0

    # Thresholds GET & PUT validation
    thr_resp = test_client.get("/api/v1/thresholds")
    assert thr_resp.status_code == 200
    codes = [t["sensor_code"] for t in thr_resp.get_json()["thresholds"]]
    assert {"mq2", "mq9", "mq135", "pm25"}.issubset(set(codes))

    bad_put = test_client.put(
        "/api/v1/thresholds/mq2",
        json={"warning_threshold": 500, "danger_threshold": 300},
    )
    assert bad_put.status_code == 400

    good_put = test_client.put(
        "/api/v1/thresholds/pm25",
        json={"warning_threshold": 40.0, "danger_threshold": 80.0, "enabled": True},
    )
    assert good_put.status_code == 200
    assert good_put.get_json()["threshold"]["warning_threshold"] == 40.0

    # Incidents endpoint
    inc_resp = test_client.get("/api/v1/incidents?status=open")
    assert inc_resp.status_code == 200
    assert inc_resp.get_json()["count"] >= 1

    # Analytics endpoint
    ana_resp = test_client.get("/api/v1/analytics?range=1h")
    assert ana_resp.status_code == 200
    ana_data = ana_resp.get_json()
    assert ana_data["has_data"] is True
    assert ana_data["historical_figure"]["layout"]["uirevision"] == "history-1h"

    # Exports: PDF, PNG, CSV
    pdf_resp = test_client.get("/api/v1/reports/export?format=pdf&range=1h")
    assert pdf_resp.status_code == 200
    assert pdf_resp.mimetype == "application/pdf"
    assert pdf_resp.data.startswith(b"%PDF-")

    png_resp = test_client.get("/api/v1/reports/export?format=png&range=1h")
    assert png_resp.status_code == 200
    assert png_resp.mimetype == "image/png"
    assert png_resp.data.startswith(b"\x89PNG")

    csv_resp = test_client.get("/api/v1/reports/export?format=csv&range=1h")
    assert csv_resp.status_code == 200
    assert csv_resp.data.startswith(b"\xef\xbb\xbf")

    # Test alert endpoint (synchronous mocked notifier)
    fake_tg = MagicMock(spec=BaseNotifier)
    fake_tg.channel_name = "telegram"
    fake_tg.is_configured.return_value = True
    fake_tg.send.return_value = DeliveryResult(channel="telegram", ok=True, status_code=200)
    app.extensions["dispatcher"].notifiers = [fake_tg]

    test_alert_resp = test_client.post("/api/v1/alerts/test")
    assert test_alert_resp.status_code == 200
    assert test_alert_resp.get_json()["results"][0]["ok"] is True

    # Health & Web UI & Offline Plotly JS
    assert test_client.get("/api/v1/health").status_code == 200

    html_resp = test_client.get("/")
    assert html_resp.status_code == 200
    html_text = html_resp.get_data(as_text=True)
    assert "/vendor/plotly.min.js" in html_text
    assert "https://cdn" not in html_text.lower()

    js_resp = test_client.get("/vendor/plotly.min.js")
    assert js_resp.status_code == 200
    assert "javascript" in js_resp.mimetype
    assert len(js_resp.data) > 100_000

    css_resp = test_client.get("/static/css/style.css")
    assert css_resp.status_code == 200
    assert ".kpi-grid" in css_resp.get_data(as_text=True)

    dash_js_resp = test_client.get("/static/js/dashboard.js")
    assert dash_js_resp.status_code == 200
    dash_js_text = dash_js_resp.get_data(as_text=True)
    assert "Plotly.react" in dash_js_text
    assert "function switchTab" in dash_js_text


def test_post_readings_async_notifier_does_not_stall_http(client):
    test_client, app = client
    finished = threading.Event()

    class SlowNotifier(BaseNotifier):
        channel_name = "telegram"

        def is_configured(self) -> bool:
            return True

        def send(self, title: str, body: str, severity: str = "DANGER") -> DeliveryResult:
            time.sleep(0.35)
            finished.set()
            return DeliveryResult(channel="telegram", ok=True, status_code=200)

    app.config["NOTIFY_ASYNC"] = True
    app.extensions["dispatcher"].notifiers = [SlowNotifier()]
    app.extensions["dispatcher"].async_default = True

    start = time.monotonic()
    resp = test_client.post(
        "/api/v1/readings",
        headers=_headers(),
        json={"device_id": "esp32-fast", "mq2": 360.0},
    )
    elapsed = time.monotonic() - start

    assert resp.status_code == 201
    assert elapsed < 0.25
    assert finished.wait(timeout=2.0) is True

