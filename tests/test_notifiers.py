"""Tests for TelegramNotifier, cooldown logic, and daemon threads."""

from __future__ import annotations

import threading
import time
from datetime import timedelta
from unittest.mock import MagicMock, patch

import requests

from app.services.notifiers import (
    BaseNotifier,
    DeliveryResult,
    NotificationDispatcher,
    TelegramNotifier,
)
from app.utils.time_utils import utc_now


def test_telegram_notifier_payload_and_error_handling(caplog):
    notifier = TelegramNotifier(bot_token="123:ABC", chat_id="-100999", timeout=2.0)
    assert notifier.is_configured() is True

    mock_resp = MagicMock(status_code=200, text='{"ok": true}')
    mock_resp.json.return_value = {"ok": True}
    with patch("app.services.notifiers.telegram.requests.post", return_value=mock_resp) as post:
        res = notifier.send("Cảnh báo <Khí>", "Thiết bị esp32_01 vượt ngưỡng", "DANGER")
        assert res.ok is True
        assert res.channel == "telegram"
        assert post.call_count == 1
        sent_json = post.call_args.kwargs["json"]
        assert sent_json["chat_id"] == "-100999"
        assert "&lt;Khí&gt;" in sent_json["text"]

    # A transport-level success alone does not confirm delivery.
    mock_resp.json.return_value = {"ok": False, "description": notifier.chat_id}
    mock_resp.text = str(mock_resp.json.return_value)
    with patch("app.services.notifiers.telegram.requests.post", return_value=mock_resp):
        rejected = notifier.send("Test", "Body")
        assert not rejected.ok
        assert notifier.chat_id not in (rejected.error or "")

    with patch(
        "app.services.notifiers.telegram.requests.post",
        side_effect=requests.Timeout(f"timed out at /bot{notifier.bot_token}/sendMessage"),
    ):
        res = notifier.send("Test", "Body", "DANGER")
        assert res.ok is False
        assert "timed out" in (res.error or "")
        assert notifier.bot_token not in (res.error or "")
        assert notifier.bot_token not in caplog.text


def test_dispatcher_cooldown_and_sync_test():
    tg = MagicMock(spec=BaseNotifier)
    tg.channel_name = "telegram"
    tg.is_configured.return_value = True
    tg.send.return_value = DeliveryResult(channel="telegram", ok=True, status_code=200)

    dispatcher = NotificationDispatcher([tg], async_default=False)
    t0 = utc_now()

    channels1, res1 = dispatcher.dispatch(
        "esp32-1", "mq2", "Alert", "320 ppm", "DANGER", t0, cooldown_seconds=120
    )
    assert channels1 == ["telegram"]
    assert len(res1) == 1 and res1[0].ok is True

    # Within cooldown -> suppressed
    channels2, res2 = dispatcher.dispatch(
        "esp32-1",
        "mq2",
        "Alert",
        "330 ppm",
        "DANGER",
        t0 + timedelta(seconds=60),
        cooldown_seconds=120,
    )
    assert channels2 == [] and res2 == []
    assert tg.send.call_count == 1

    # Different sensor -> independent cooldown
    channels3, _ = dispatcher.dispatch(
        "esp32-1",
        "mq9",
        "Alert",
        "60 ppm",
        "DANGER",
        t0 + timedelta(seconds=60),
        cooldown_seconds=120,
    )
    assert channels3 == ["telegram"]

    # After cooldown expires -> allowed
    channels4, _ = dispatcher.dispatch(
        "esp32-1",
        "mq2",
        "Alert",
        "340 ppm",
        "DANGER",
        t0 + timedelta(seconds=125),
        cooldown_seconds=120,
    )
    assert channels4 == ["telegram"]

    # Manual send_test bypasses cooldown and runs synchronously
    test_results = dispatcher.send_test()
    assert len(test_results) == 1 and test_results[0].ok is True


def test_dispatcher_async_daemon_thread_does_not_block_caller():
    finished = threading.Event()

    class SlowNotifier(BaseNotifier):
        channel_name = "telegram"

        def is_configured(self) -> bool:
            return True

        def send(self, title: str, body: str, severity: str = "DANGER") -> DeliveryResult:
            time.sleep(0.35)
            finished.set()
            return DeliveryResult(channel="telegram", ok=True, status_code=200)

    dispatcher = NotificationDispatcher([SlowNotifier()], async_default=True)
    start = time.monotonic()
    channels, results = dispatcher.dispatch(
        "esp32-1",
        "mq2",
        "Danger",
        "MQ-2 high",
        "DANGER",
        utc_now(),
        cooldown_seconds=120,
    )
    elapsed = time.monotonic() - start

    assert channels == ["telegram"]
    assert results == []
    assert elapsed < 0.2
    assert finished.wait(timeout=2.0) is True


def test_dispatcher_allows_severity_escalation_bypass_and_tracks_delivery_states():
    tg = MagicMock(spec=BaseNotifier)
    tg.channel_name = "telegram"
    tg.is_configured.return_value = True
    tg.send.return_value = DeliveryResult(channel="telegram", ok=True, status_code=200)

    dispatcher = NotificationDispatcher([tg], async_default=False)
    t0 = utc_now()

    # Exact reproduction of SPIKE (198 ppm) -> DANGER (312 ppm) 3 seconds later
    ch1, _ = dispatcher.dispatch(
        "esp32-01", "mq2", "Spike", "198 ppm", "SPIKE", t0, cooldown_seconds=120
    )
    assert ch1 == ["telegram"]

    # Escalation to DANGER MUST bypass active SPIKE cooldown
    ch2, _ = dispatcher.dispatch(
        "esp32-01",
        "mq2",
        "Danger",
        "312 ppm",
        "DANGER",
        t0 + timedelta(seconds=3),
        cooldown_seconds=120,
    )
    assert ch2 == ["telegram"]
    assert tg.send.call_count == 2

    # Repeated equal or lower severity within cooldown remains suppressed
    ch3, _ = dispatcher.dispatch(
        "esp32-01",
        "mq2",
        "Danger",
        "388 ppm",
        "DANGER",
        t0 + timedelta(seconds=6),
        cooldown_seconds=120,
    )
    ch4, _ = dispatcher.dispatch(
        "esp32-01",
        "mq2",
        "Spike",
        "198 ppm",
        "SPIKE",
        t0 + timedelta(seconds=7),
        cooldown_seconds=120,
    )
    assert ch3 == [] and ch4 == []
    assert tg.send.call_count == 2

    # Verify async delivery state transitions PENDING -> SENT and PENDING -> FAILED
    gate = threading.Event()
    done_ok = threading.Event()

    class GatedNotifier(BaseNotifier):
        channel_name = "telegram"

        def __init__(self, should_succeed: bool) -> None:
            self.should_succeed = should_succeed

        def is_configured(self) -> bool:
            return True

        def send(self, title: str, body: str, severity: str = "DANGER") -> DeliveryResult:
            gate.wait(timeout=2.0)
            res = DeliveryResult(
                channel="telegram",
                ok=self.should_succeed,
                status_code=200 if self.should_succeed else 502,
                error=None if self.should_succeed else "502 Bad Gateway",
            )
            done_ok.set()
            return res

    async_disp = NotificationDispatcher([GatedNotifier(True)], async_default=True)
    async_disp.dispatch("d1", "mq2", "Alert", "Body", "DANGER", t0, cooldown_seconds=0)
    pending_entries = async_disp.recent_deliveries(limit=1)
    assert len(pending_entries) == 1
    assert pending_entries[0]["status"] == "PENDING"
    gate.set()
    assert done_ok.wait(timeout=2.0) is True
    # Wait briefly for worker thread to write final state under lock
    deadline = time.monotonic() + 1.0
    while async_disp.recent_deliveries(limit=1)[0]["status"] == "PENDING" and time.monotonic() < deadline:
        time.sleep(0.01)
    sent_entry = async_disp.recent_deliveries(limit=1)[0]
    assert sent_entry["status"] == "SENT"
    assert sent_entry["status_code"] == 200
    assert sent_entry["finished_at_utc"] is not None

    fail_disp = NotificationDispatcher([GatedNotifier(False)], async_default=False)
    fail_disp.dispatch("d2", "mq9", "Alert", "Body", "DANGER", t0, cooldown_seconds=0)
    failed_entry = fail_disp.recent_deliveries(limit=1)[0]
    assert failed_entry["status"] == "FAILED"
    assert failed_entry["error"] == "502 Bad Gateway"
