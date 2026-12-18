"""Optional outbound notification channels for alert events: email (SMTP), Telegram and WhatsApp.

WhatsApp goes through CallMeBot, a free third-party relay for personal use: it sees your phone number and the
alert text, and delivery is not guaranteed.

Both are OFF unless the owner configures credentials in ``.env`` AND switches the channel on in the app.
Credentials never appear in API responses or logs (errors are redacted). Messages carry only the alert
text, symbol and time - never account data. Notifications are informational; nothing here can trade.
"""
from __future__ import annotations

import asyncio
import os
import smtplib
from email.message import EmailMessage
from typing import Callable

import httpx

from .logsetup import redact
from .storage import Database

SMTP_KEYS = ("NEXUS_SMTP_HOST", "NEXUS_SMTP_PORT", "NEXUS_SMTP_USER", "NEXUS_SMTP_PASSWORD", "NEXUS_SMTP_FROM", "NEXUS_SMTP_TO")
TG_KEYS = ("NEXUS_TELEGRAM_BOT_TOKEN", "NEXUS_TELEGRAM_CHAT_ID")
WA_KEYS = ("NEXUS_WHATSAPP_PHONE", "NEXUS_WHATSAPP_APIKEY")
CHANNELS = ("email", "telegram", "whatsapp")


class Notifier:
    def __init__(self, db: Database, env: dict[str, str] | None = None, *,
                 transport: httpx.AsyncBaseTransport | None = None, smtp_factory: Callable[..., smtplib.SMTP] = smtplib.SMTP) -> None:
        self.db = db
        e = dict(os.environ if env is None else env)
        self._smtp = {k: (e.get(k) or "").strip() for k in SMTP_KEYS}
        self._tg = {k: (e.get(k) or "").strip() for k in TG_KEYS}
        self._wa = {k: (e.get(k) or "").strip() for k in WA_KEYS}
        self._transport, self._smtp_factory = transport, smtp_factory
        self.sent = dict.fromkeys(CHANNELS, 0)
        self.last_error: str | None = None

    @property
    def configured(self) -> dict[str, bool]:
        return {"email": all(self._smtp[k] for k in ("NEXUS_SMTP_HOST", "NEXUS_SMTP_FROM", "NEXUS_SMTP_TO")),
                "telegram": all(self._tg.values()), "whatsapp": all(self._wa.values())}

    @property
    def enabled(self) -> dict[str, bool]:
        on = self.db.kv_get("notify.enabled", {}) or {}
        return {ch: bool(on.get(ch)) and ok for ch, ok in self.configured.items()}

    def configure(self, email: bool | None = None, telegram: bool | None = None, whatsapp: bool | None = None) -> dict:
        on = dict(self.db.kv_get("notify.enabled", {}) or {})
        for ch, v in (("email", email), ("telegram", telegram), ("whatsapp", whatsapp)):
            if v is not None:
                if v and not self.configured[ch]:
                    raise ValueError(f"{ch} is not configured in .env")
                on[ch] = bool(v)
        self.db.kv_set("notify.enabled", on)
        return self.status()

    def status(self) -> dict:
        return {"configured": self.configured, "enabled": self.enabled, "sent": dict(self.sent), "last_error": self.last_error}

    def _secrets(self) -> list[str]:
        phone = self._wa["NEXUS_WHATSAPP_PHONE"]
        return [v for v in (self._smtp["NEXUS_SMTP_PASSWORD"], self._tg["NEXUS_TELEGRAM_BOT_TOKEN"],
                            self._wa["NEXUS_WHATSAPP_APIKEY"], phone, phone.lstrip("+")) if v]

    @staticmethod
    def text(event: dict) -> str:
        tag = "[SIMULATED] " if event.get("simulated") else ""
        return f"{tag}NEXUS alert - {event.get('symbol')}: {event.get('message')} ({event.get('fired_at', '')[:19]} UTC)"

    async def __call__(self, event: dict) -> None:
        en = self.enabled
        msg = self.text(event)
        if en["telegram"]:
            await self._telegram(msg)
        if en["whatsapp"]:
            await self._whatsapp(msg)
        if en["email"]:
            await asyncio.to_thread(self._email, msg)

    async def system(self, message: str) -> None:
        """A terminal housekeeping message (e.g. token renewed) on every switched-on channel."""
        en, msg = self.enabled, f"NEXUS - {message}"
        if en["telegram"]:
            await self._telegram(msg)
        if en["whatsapp"]:
            await self._whatsapp(msg)
        if en["email"]:
            await asyncio.to_thread(self._email, msg)

    async def test(self) -> dict:
        """Send a test message on every switched-on channel."""
        self.last_error = None
        before = dict(self.sent)
        await self({"symbol": "TEST", "message": "test message from your terminal", "simulated": False, "fired_at": ""})
        return {**self.status(), "delivered": [c for c in CHANNELS if self.sent[c] > before[c]]}

    async def _whatsapp(self, msg: str) -> bool:
        params = {"phone": self._wa["NEXUS_WHATSAPP_PHONE"], "text": msg, "apikey": self._wa["NEXUS_WHATSAPP_APIKEY"]}
        try:
            async with httpx.AsyncClient(transport=self._transport, timeout=30) as c:
                r = await c.get("https://api.callmebot.com/whatsapp.php", params=params)
            r.raise_for_status()
            if "error" in r.text.lower() or "invalid" in r.text.lower():     # CallMeBot can answer 200 on failure
                raise RuntimeError("CallMeBot did not accept the message (check phone and apikey)")
            self.sent["whatsapp"] += 1
            return True
        except Exception as exc:
            self.last_error = redact(f"whatsapp: {type(exc).__name__}: {exc}", self._secrets())[:240]
            return False

    async def _telegram(self, msg: str) -> bool:
        url = f"https://api.telegram.org/bot{self._tg['NEXUS_TELEGRAM_BOT_TOKEN']}/sendMessage"
        try:
            async with httpx.AsyncClient(transport=self._transport, timeout=10) as c:
                r = await c.post(url, json={"chat_id": self._tg["NEXUS_TELEGRAM_CHAT_ID"], "text": msg, "disable_web_page_preview": True})
            r.raise_for_status()
            self.sent["telegram"] += 1
            return True
        except Exception as exc:
            self.last_error = redact(f"telegram: {type(exc).__name__}: {exc}", self._secrets())[:240]
            return False

    def _email(self, msg: str) -> bool:
        m = EmailMessage()
        m["Subject"], m["From"], m["To"] = msg[:120], self._smtp["NEXUS_SMTP_FROM"], self._smtp["NEXUS_SMTP_TO"]
        m.set_content(msg + "\n\nSent by your local NEXUS TERMINAL. Informational only - nothing was traded.")
        try:
            with self._smtp_factory(self._smtp["NEXUS_SMTP_HOST"], int(self._smtp["NEXUS_SMTP_PORT"] or 587), timeout=15) as s:
                s.starttls()
                if self._smtp["NEXUS_SMTP_USER"]:
                    s.login(self._smtp["NEXUS_SMTP_USER"], self._smtp["NEXUS_SMTP_PASSWORD"])
                s.send_message(m)
            self.sent["email"] += 1
            return True
        except Exception as exc:
            self.last_error = redact(f"email: {type(exc).__name__}: {exc}", self._secrets())[:240]
            return False
