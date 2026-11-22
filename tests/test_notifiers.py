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


def test_telegram_notifier_payload_and_error_handling():
    notifier = TelegramNotifier(bot_token="123:ABC", chat_id="-100999", timeout=2.0)
    assert notifier.is_configured() is True

    mock_resp = MagicMock(status_code=200, text='{"ok": true}')
    with patch("app.services.notifiers.telegram.requests.post", return_value=mock_resp) as post:
        res = notifier.send("Cảnh báo <Khí>", "Thiết bị esp32_01 vượt ngưỡng", "DANGER")
        assert res.ok is True
        assert res.channel == "telegram"
        assert post.call_count == 1
        sent_json = post.call_args.kwargs["json"]
        assert sent_json["chat_id"] == "-100999"
        assert "&lt;Khí&gt;" in sent_json["text"]

    with patch(
        "app.services.notifiers.telegram.requests.post",
        side_effect=requests.Timeout("timed out"),
    ):
        res = notifier.send("Test", "Body", "DANGER")
        assert res.ok is False
        assert "timed out" in (res.error or "")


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
