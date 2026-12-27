"""Integration tests for REST API (/api/v1/*) and offline web dashboard routes."""

from __future__ import annotations

from datetime import timedelta
import threading
import time
from unittest.mock import MagicMock

import pytest

from app import create_app
from app.config import TestingConfig
from app.services.notifiers import BaseNotifier, DeliveryResult
from app.utils.time_utils import to_iso_utc, utc_now


@pytest.fixture()
def client():
    app = create_app(TestingConfig)
    with app.test_client() as test_client:
        yield test_client, app
    app.extensions["db_manager"].dispose()


def _headers(api_key: str = TestingConfig.INGEST_API_KEY) -> dict[str, str]:
    return {"X-API-Key": api_key}


def _admin_headers(api_key: str = TestingConfig.ADMIN_API_KEY) -> dict[str, str]:
    return {"X-Admin-Key": api_key}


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

    assert test_client.post(
        "/api/v1/readings", headers=_headers("clé"), json={"device_id": "d1", "mq2": 50}
    ).status_code == 401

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

    assert test_client.post(
        "/api/v1/readings", headers=_headers(), json={"device_id": "d1", "mq2": 10**400}
    ).status_code == 400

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

    # Thresholds GET & admin-protected PUT validation
    thr_resp = test_client.get("/api/v1/thresholds")
    assert thr_resp.status_code == 200
    codes = [t["sensor_code"] for t in thr_resp.get_json()["thresholds"]]
    assert {"mq2", "mq9", "mq135", "pm25"}.issubset(set(codes))

    unauth_put = test_client.put(
        "/api/v1/thresholds/pm25",
        json={"warning_threshold": 40.0, "danger_threshold": 80.0},
    )
    assert unauth_put.status_code == 401

    wrong_auth_put = test_client.put(
        "/api/v1/thresholds/pm25",
        headers=_admin_headers("wrong-admin"),
        json={"warning_threshold": 40.0, "danger_threshold": 80.0},
    )
    assert wrong_auth_put.status_code == 401

    bad_put = test_client.put(
        "/api/v1/thresholds/mq2",
        headers=_admin_headers(),
        json={"warning_threshold": 500, "danger_threshold": 300},
    )
    assert bad_put.status_code == 400

    good_put = test_client.put(
        "/api/v1/thresholds/pm25",
        headers=_admin_headers(),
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

    assert test_client.post("/api/v1/alerts/test").status_code == 401

    test_alert_resp = test_client.post("/api/v1/alerts/test", headers=_admin_headers())
    assert test_alert_resp.status_code == 200
    assert test_alert_resp.get_json()["results"][0]["ok"] is True

    # Health & Web UI & Offline Plotly JS
    health_resp = test_client.get("/api/v1/health")
    assert health_resp.status_code == 200
    assert "recent_deliveries" in health_resp.get_json()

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


def test_offline_device_reports_stale_not_safe(client):
    test_client, _ = client
    stale_ts = to_iso_utc(utc_now() - timedelta(seconds=60))

    resp = test_client.post(
        "/api/v1/readings",
        headers=_headers(),
        json={
            "device_id": "esp32-offline",
            "recorded_at": stale_ts,
            "readings": {"mq2": 50.0, "mq9": 5.0, "mq135": 450.0},
        },
    )
    assert resp.status_code == 201

    latest = test_client.get("/api/v1/latest?device_id=esp32-offline").get_json()
    assert latest["online"] is False
    assert latest["latest"]["mq2"]["status"] == "STALE"
    assert latest["latest"]["mq2"]["stale"] is True
    assert latest["safety_verdict"] == "MẤT TÍN HIỆU"

    # Active DANGER stays surfaced even if device went offline
    danger_ts = to_iso_utc(utc_now() - timedelta(seconds=45))
    test_client.post(
        "/api/v1/readings",
        headers=_headers(),
        json={
            "device_id": "esp32-offline",
            "recorded_at": danger_ts,
            "readings": {"mq2": 360.0},
        },
    )
    latest_danger = test_client.get("/api/v1/latest?device_id=esp32-offline").get_json()
    assert latest_danger["online"] is False
    assert latest_danger["latest"]["mq2"]["stale"] is True
    assert latest_danger["safety_verdict"] == "NGUY HIỂM"


def test_report_incidents_filtered_by_time_range_and_csv_streaming(client):
    test_client, _ = client
    now = utc_now()
    day1_base = now - timedelta(days=3)
    day2_base = now - timedelta(minutes=30)

    # Day 1: safe -> resolved / brief mq2 incident
    test_client.post(
        "/api/v1/readings",
        headers=_headers(),
        json={"device_id": "esp32-r", "recorded_at": to_iso_utc(day1_base), "mq2": 340.0},
    )
    test_client.post(
        "/api/v1/readings",
        headers=_headers(),
        json={
            "device_id": "esp32-r",
            "recorded_at": to_iso_utc(day1_base + timedelta(seconds=10)),
            "mq2": 60.0,
        },
    )
    test_client.post(
        "/api/v1/readings",
        headers=_headers(),
        json={
            "device_id": "esp32-r",
            "recorded_at": to_iso_utc(day1_base + timedelta(seconds=20)),
            "mq2": 55.0,
        },
    )

    # Day 2 (current): active mq9 danger incident
    test_client.post(
        "/api/v1/readings",
        headers=_headers(),
        json={"device_id": "esp32-r", "recorded_at": to_iso_utc(day2_base), "mq9": 65.0},
    )

    day1_start = to_iso_utc(day1_base - timedelta(minutes=5))
    day1_end = to_iso_utc(day1_base + timedelta(minutes=5))
    inc_day1 = test_client.get(
        f"/api/v1/incidents?start={day1_start}&end={day1_end}"
    ).get_json()
    assert inc_day1["count"] >= 1
    assert all(i["sensor_code"] == "mq2" for i in inc_day1["incidents"])

    pdf_day1 = test_client.get(
        f"/api/v1/reports/export?format=pdf&range=custom&start={day1_start}&end={day1_end}"
    )
    assert pdf_day1.status_code == 200
    assert pdf_day1.data.startswith(b"%PDF-")

    csv_all = test_client.get("/api/v1/reports/export?format=csv&range=7d")
    assert csv_all.status_code == 200
    assert csv_all.data.startswith(b"\xef\xbb\xbf")
    csv_lines = csv_all.data.decode("utf-8-sig").strip().splitlines()
    assert len(csv_lines) == 5  # header + 4 rows


def _send_batch(client, at, **readings):
    response = client.post(
        "/api/v1/readings",
        headers=_headers(),
        json={"device_id": "lab", "recorded_at": to_iso_utc(at), "readings": readings},
    )
    assert response.status_code == 201
    return response.get_json()


def test_late_readings_stay_in_history_without_resolving_newer_incident(client):
    http, _ = client
    t = utc_now() - timedelta(minutes=1)
    _send_batch(http, t, mq2=350)
    _send_batch(http, t - timedelta(seconds=18), mq2=60)
    _send_batch(http, t - timedelta(seconds=17), mq2=50)
    incidents = http.get("/api/v1/incidents").get_json()["incidents"]
    assert [(i["status"], i["ended_at_utc"]) for i in incidents] == [("OPEN", None)]
    assert http.get("/api/v1/readings").get_json()["count"] == 3
    _send_batch(http, t + timedelta(seconds=1), mq2=50)
    assert http.get("/api/v1/incidents?status=open").get_json()["count"] == 1
    _send_batch(http, t + timedelta(seconds=2), mq2=60)
    assert http.get("/api/v1/incidents?status=resolved").get_json()["count"] == 1


def test_ordering_is_per_sensor_and_replaying_a_sample_cannot_advance_recovery(client):
    http, _ = client
    t = utc_now() - timedelta(minutes=1)
    _send_batch(http, t, mq2=350, mq9=5)
    _send_batch(http, t + timedelta(seconds=10), mq2=50)
    batch = _send_batch(http, t + timedelta(seconds=5), mq2=360, mq9=60)
    assert {e["sensor"] for e in batch["events"]} == {"mq9"}
    _send_batch(http, t + timedelta(seconds=10), mq2=50)
    assert http.get("/api/v1/incidents?status=open&sensor=mq2").get_json()["count"] == 1
    _send_batch(http, t + timedelta(seconds=11), mq2=55)
    assert http.get("/api/v1/incidents?status=open&sensor=mq2").get_json()["count"] == 0


@pytest.mark.parametrize(
    "endpoint",
    ["latest", "reports/export?format=csv", "reports/export?format=png", "reports/export?format=pdf"],
)
def test_unknown_device_never_falls_back_to_all_devices(client, endpoint):
    http, _ = client
    _send_batch(http, utc_now(), mq2=390)
    sep = "&" if "?" in endpoint else "?"
    resp = http.get(f"/api/v1/{endpoint}{sep}device_id=missing", buffered=True)
    assert resp.status_code == 404
    assert resp.is_json and resp.get_json()["error"]


def test_partial_signal_loss_does_not_mask_danger_or_report_safe(client):
    http, _ = client
    t = utc_now()
    _send_batch(http, t - timedelta(seconds=90), mq2=45, mq9=6, mq135=480)
    _send_batch(http, t - timedelta(seconds=3), mq135=480)
    data = http.get("/api/v1/latest").get_json()
    assert data["online"] and data["latest"]["mq9"]["stale"]
    assert data["safety_verdict"] == "MẤT TÍN HIỆU"
    _send_batch(http, t - timedelta(seconds=2), mq135=1050)
    assert http.get("/api/v1/latest").get_json()["safety_verdict"] == "NGUY HIỂM"
    _send_batch(http, t - timedelta(seconds=1), mq135=480)
    _send_batch(http, t, mq135=480, mq2=40, mq9=7)
    assert http.get("/api/v1/latest").get_json()["safety_verdict"] == "AN TOÀN"


@pytest.mark.parametrize("succeeds", [True, False])
def test_async_incident_only_lists_confirmed_channels(client, succeeds):
    http, app = client
    gate = threading.Event()

    class ControlledNotifier(BaseNotifier):
        channel_name = "telegram"

        def is_configured(self):
            return True

        def send(self, title, body, severity="DANGER"):
            gate.wait(5)
            return DeliveryResult("telegram", ok=succeeds, status_code=200 if succeeds else 503)

    app.config["NOTIFY_ASYNC"] = True
    dispatcher = app.extensions["dispatcher"]
    dispatcher.notifiers = [ControlledNotifier()]

    def channels():
        return http.get("/api/v1/incidents").get_json()["incidents"][0]["notified_channels"]

    try:
        _send_batch(http, utc_now(), mq2=325)
        pending = channels()
    finally:
        gate.set()
    deadline = time.monotonic() + 3
    while dispatcher.recent_deliveries()[0]["status"] == "PENDING" and time.monotonic() < deadline:
        time.sleep(0.01)
    assert dispatcher.recent_deliveries()[0]["status"] == ("SENT" if succeeds else "FAILED")
    assert channels() == ("telegram" if succeeds else "")
    assert pending == ""


def test_missing_admin_configuration_denies_writes(client, monkeypatch):
    from app.config import BaseConfig
    import runpy

    http, app = client
    monkeypatch.delenv("ADMIN_API_KEY", raising=False)
    monkeypatch.setattr("dotenv.load_dotenv", lambda *args, **kwargs: False)
    defaults = runpy.run_path(str(BaseConfig.BASE_DIR / "app" / "config.py"))["BaseConfig"]
    app.config["ADMIN_API_KEY"] = defaults.ADMIN_API_KEY
    response = http.put(
        "/api/v1/thresholds/mq2",
        headers=_admin_headers(defaults.ADMIN_API_KEY or "sample"),
        json={"enabled": False},
    )
    assert response.status_code == 401
    assert http.get("/api/v1/thresholds").get_json()["thresholds"][0]["enabled"]
