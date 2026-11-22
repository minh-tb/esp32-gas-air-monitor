"""Telegram Bot API notifier implementation."""

from __future__ import annotations

import html
import logging

import requests

from app.services.notifiers.base import BaseNotifier, DeliveryResult

logger = logging.getLogger(__name__)


class TelegramNotifier(BaseNotifier):
    """Sends alert messages to a Telegram chat via Bot HTTP API."""

    channel_name = "telegram"

    def __init__(
        self,
        bot_token: str,
        chat_id: str,
        timeout: float = 3.0,
    ) -> None:
        self.bot_token = (bot_token or "").strip()
        self.chat_id = (chat_id or "").strip()
        self.timeout = timeout

    def is_configured(self) -> bool:
        """Return True when both bot token and chat ID are provided."""
        return bool(self.bot_token and self.chat_id)

    def send(self, title: str, body: str, severity: str = "DANGER") -> DeliveryResult:
        """Send an HTML-escaped alert to Telegram."""
        if not self.is_configured():
            return DeliveryResult(
                channel=self.channel_name,
                ok=False,
                error="Telegram chưa được cấu hình",
            )

        icon = "🚨" if severity.upper() in {"DANGER", "SPIKE"} else (
            "⚠️" if severity.upper() == "WARNING" else "🔔"
        )
        safe_title = html.escape(title)
        safe_body = html.escape(body)
        text = f"{icon} <b>{safe_title}</b>\n{safe_body}"
        url = f"https://api.telegram.org/bot{self.bot_token}/sendMessage"
        payload = {
            "chat_id": self.chat_id,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }

        try:
            resp = requests.post(url, json=payload, timeout=self.timeout)
            ok = 200 <= resp.status_code < 300
            return DeliveryResult(
                channel=self.channel_name,
                ok=ok,
                status_code=resp.status_code,
                error=None if ok else resp.text[:300],
            )
        except requests.RequestException as exc:
            logger.warning("Telegram delivery failed: %s", exc)
            return DeliveryResult(
                channel=self.channel_name,
                ok=False,
                error=str(exc),
            )
