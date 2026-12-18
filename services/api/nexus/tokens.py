"""Automatic Dhan access-token upkeep (owner-authorised 2026-12-03: "api keys and secrets should be
automatically updated from the backend without my intervention").

Dhan access tokens live 24 hours. Two documented ways to get a new one without the owner:

1. ``GET https://api.dhan.co/v2/RenewToken`` - swaps a still-valid token for a fresh 24-hour one.
   Run before expiry, this keeps the terminal authenticated indefinitely while it is running.
2. ``POST https://auth.dhan.co/app/generateAccessToken`` with client id + PIN + current TOTP - mints a
   token even after the old one expired (e.g. the PC was off for a day). Needs ``DHAN_PIN`` and
   ``DHAN_TOTP_SECRET`` in ``.env`` (one-time "Setup TOTP" on Dhan Web); without them only (1) runs.

Also: when the owner edits ``.env`` by hand, the new values are picked up within a minute - no restart.

Safety: these are the only two auth calls made and neither touches orders. They are kept out of the
read-only market-data client (``dhan/endpoints.py``) on purpose. Credential values are never logged,
never returned by the API and never stored anywhere except the git-ignored ``.env`` they came from.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import logging
import os
import re
import struct
import time as _time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Awaitable, Callable

import httpx
from dotenv import dotenv_values

from .config import Secret, Settings
from .logsetup import add_secret

log = logging.getLogger(__name__)
RENEW_URL = "https://api.dhan.co/v2/RenewToken"
GENERATE_URL = "https://auth.dhan.co/app/generateAccessToken"
# .env keys whose values are re-read when the file changes (value objects are rotated in place)
RELOADABLE = {"DHAN_ACCESS_TOKEN": "dhan_access_token", "DHAN_CLIENT_ID": "dhan_client_id",
              "FRED_API_KEY": "fred_api_key", "ANTHROPIC_API_KEY": "anthropic_api_key",
              "DHAN_PIN": "dhan_pin", "DHAN_TOTP_SECRET": "dhan_totp_secret"}


_JWT_RE = re.compile(r"eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+")


def _shape(v: object) -> object:
    """Structure of a response with every value hidden (safe to log)."""
    if isinstance(v, dict):
        return {k: _shape(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_shape(v[0])] if v else []
    return type(v).__name__


def token_expiry(token: str) -> datetime | None:
    """``exp`` claim of a JWT, read locally (no network)."""
    import json
    try:
        part = token.split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
        return datetime.fromtimestamp(int(claims["exp"]), timezone.utc)
    except Exception:
        return None


def totp(secret_b32: str, at: float | None = None, step: int = 30, digits: int = 6) -> str:
    """RFC 6238 TOTP (HMAC-SHA1), as produced by authenticator apps."""
    s = re.sub(r"\s+", "", secret_b32).upper()
    key = base64.b32decode(s + "=" * (-len(s) % 8))
    counter = int((at if at is not None else _time.time()) // step)
    digest = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    off = digest[-1] & 0x0F
    code = (struct.unpack(">I", digest[off:off + 4])[0] & 0x7FFFFFFF) % (10 ** digits)
    return str(code).zfill(digits)


def write_env_values(path: Path, values: dict[str, str]) -> None:
    """Replace (or append) ``KEY=value`` lines atomically, keeping every other line as it was."""
    text = path.read_text(encoding="utf-8") if path.is_file() else ""
    nl = "\r\n" if "\r\n" in text else "\n"
    lines = text.splitlines()
    for key, val in values.items():
        pat = re.compile(rf"^\s*(export\s+)?{re.escape(key)}\s*=")
        for i, line in enumerate(lines):
            if pat.match(line):
                lines[i] = f"{key}={val}"
                break
        else:
            lines.append(f"{key}={val}")
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(nl.join(lines) + nl, encoding="utf-8")
    os.replace(tmp, path)


class TokenManager:
    RENEW_WITHIN = timedelta(hours=6)     # renew once less than this is left (a renewed token has ~24 h)
    CHECK_EVERY_S = 60.0

    def __init__(self, settings: Settings, clock: Callable[[], datetime],
                 on_rotated: Callable[[str], Awaitable[None]], *, auth_failed: Callable[[], bool] = lambda: False,
                 transport: httpx.AsyncBaseTransport | None = None, on_event: Callable[[str, str], None] | None = None) -> None:
        self.settings, self.clock, self.on_rotated = settings, clock, on_rotated
        self.auth_failed = auth_failed
        self.on_event = on_event or (lambda kind, msg: None)
        self._http = httpx.AsyncClient(timeout=15.0, transport=transport, headers={"Accept": "application/json"})
        self._env_mtime = self._mtime()
        self._lock = asyncio.Lock()
        self._fail_until = 0.0
        self.renewals = 0
        self.reloads = 0
        self.last_method: str | None = None
        self.last_success: datetime | None = None
        self.last_attempt: datetime | None = None
        self.last_error: str | None = None

    async def aclose(self) -> None:
        await self._http.aclose()

    # ------------------------------------------------------------ status
    def expires_at(self) -> datetime | None:
        tok = self.settings.dhan_access_token.reveal()
        return token_expiry(tok) if tok else None

    @property
    def can_generate(self) -> bool:
        s = self.settings
        return bool(s.dhan_client_id and s.dhan_pin and s.dhan_totp_secret)

    def status(self) -> dict:
        exp = self.expires_at()
        now = self.clock()
        return {"auto_renew": True, "expires_at": exp.isoformat() if exp else None,
                "hours_left": round((exp - now).total_seconds() / 3600, 2) if exp else None,
                "renews_when_hours_left": self.RENEW_WITHIN.total_seconds() / 3600,
                "can_generate_after_expiry": self.can_generate,
                "renewals": self.renewals, "env_reloads": self.reloads, "last_method": self.last_method,
                "last_success": self.last_success.isoformat() if self.last_success else None,
                "last_attempt": self.last_attempt.isoformat() if self.last_attempt else None,
                "last_error": self.last_error}

    # ----------------------------------------------------------- .env watch
    def _mtime(self) -> float | None:
        p = self.settings.env_file
        try:
            return p.stat().st_mtime if p and p.is_file() else None
        except OSError:
            return None

    async def reload_env(self) -> bool:
        """Pick up credentials the owner changed in .env by hand. Returns True if the Dhan token changed."""
        m = self._mtime()
        if m is None or m == self._env_mtime:
            return False
        self._env_mtime = m
        try:
            vals = {k: (v or "") for k, v in dotenv_values(self.settings.env_file).items()}
        except Exception as exc:
            self.last_error = f".env unreadable: {type(exc).__name__}"
            return False
        token_changed = False
        for env_key, attr in RELOADABLE.items():
            if env_key not in vals:
                continue
            secret: Secret = getattr(self.settings, attr)
            if secret.rotate(vals[env_key]):
                add_secret(vals[env_key].strip())
                self.reloads += 1
                log.info("credential %s reloaded from .env (value not logged)", env_key)
                token_changed |= attr in ("dhan_access_token", "dhan_client_id")
        if token_changed:
            self.last_method, self.last_success, self.last_error = "edited .env", self.clock(), None
            await self.on_rotated("edited .env")
        return token_changed

    # -------------------------------------------------------------- upkeep
    async def check(self, force: bool = False) -> dict:
        async with self._lock:
            await self.reload_env()
            if not self.settings.dhan_client_id:
                return self.status()
            exp, now = self.expires_at(), self.clock()
            valid = exp is not None and exp > now + timedelta(minutes=1) and not self.auth_failed()
            due = force or not valid or (exp - now) < self.RENEW_WITHIN
            if not due or (not force and _time.monotonic() < self._fail_until):
                return self.status()
            self.last_attempt = now
            token, method = None, None
            if valid:
                token, method = await self._renew(), "renewed"
            if token is None and self.can_generate:
                token, method = await self._generate(), "generated with TOTP"
            if token is None and not valid and not self.can_generate:
                self.last_error = ("Dhan no longer accepts the token and no PIN + TOTP key is saved, so a new one "
                                   "cannot be made automatically - paste a new token (top bar → Dhan)")
            if token:
                await self._apply(token, method or "renewed")
                self._fail_until = 0.0
            else:
                self._fail_until = _time.monotonic() + 300     # back off 5 minutes between failed attempts
                left = (exp - now) if exp else timedelta(0)
                self.on_event("token_failed", f"Dhan token could not be renewed automatically ({self.last_error}); "
                              + (f"{left.total_seconds() / 3600:.1f} h left" if left > timedelta(0) else "token expired"))
            return self.status()

    def _accept(self, body: object, raw: str = "") -> str | None:
        """Find the new token. Dhan invalidates the old token the moment it renews, so a token that is in
        the response must never be dropped: look for the documented ``accessToken`` field first, then any
        JWT anywhere in the body (nested ``data``, other key names, plain text)."""
        now = self.clock()
        candidates: list[str] = []

        def walk(v: object) -> None:
            if isinstance(v, dict):
                for k in ("accessToken", "access_token", "token"):
                    if isinstance(v.get(k), str):
                        candidates.append(v[k])
                for x in v.values():
                    walk(x)
            elif isinstance(v, list):
                for x in v:
                    walk(x)
            elif isinstance(v, str) and v.count(".") == 2 and v.startswith("eyJ"):
                candidates.append(v)
        walk(body)
        candidates += _JWT_RE.findall(raw or "")
        for tok in candidates:
            tok = tok.strip()
            exp = token_expiry(tok)
            if exp is not None and exp > now:
                return tok
        msg = None
        if isinstance(body, dict):
            msg = body.get("errorMessage") or body.get("remarks") or body.get("message")
        self.last_error = (f"no usable token in response{': ' + str(msg)[:120] if msg else ''} "
                           f"(response keys: {_shape(body)})")[:300]
        return None

    async def _renew(self) -> str | None:
        try:
            r = await self._http.get(RENEW_URL, headers={"access-token": self.settings.dhan_access_token.reveal(),
                                                         "dhanClientId": self.settings.dhan_client_id.reveal()})
        except httpx.HTTPError as exc:
            self.last_error = f"RenewToken network error: {type(exc).__name__}"
            return None
        try:
            body = r.json()
        except ValueError:
            body = None
        if r.status_code >= 400:
            msg = (body or {}).get("errorMessage") or (body or {}).get("message") if isinstance(body, dict) else None
            self.last_error = f"RenewToken HTTP {r.status_code}{': ' + str(msg)[:120] if msg else ''}"
            return None
        return self._accept(body, r.text + " " + " ".join(r.headers.values()))

    async def _generate(self) -> str | None:
        # avoid a code that is about to roll over while in flight
        if 30 - (_time.time() % 30) < 3:
            await asyncio.sleep(3.2)
        try:
            code = totp(self.settings.dhan_totp_secret.reveal())
        except Exception:
            self.last_error = "DHAN_TOTP_SECRET is not a valid base32 TOTP seed"
            return None
        params = {"dhanClientId": self.settings.dhan_client_id.reveal(), "pin": self.settings.dhan_pin.reveal(), "totp": code}
        try:
            r = await self._http.post(GENERATE_URL, params=params)
        except httpx.HTTPError as exc:   # message could echo the URL (PIN/TOTP): report the type only
            self.last_error = f"generateAccessToken network error: {type(exc).__name__}"
            return None
        try:
            body = r.json()
        except ValueError:
            body = None
        if r.status_code >= 400:
            self.last_error = f"generateAccessToken HTTP {r.status_code}"
            return None
        return self._accept(body, r.text + " " + " ".join(r.headers.values()))

    async def set_manual(self, token: str | None, pin: str | None = None, totp_secret: str | None = None) -> dict:
        """Owner pasted credentials in the app. The token is verified with Dhan (/profile) before it is
        saved; PIN + TOTP seed are checked for shape and saved so later renewals need nobody."""
        async with self._lock:
            token = (token or "").strip()
            saves: dict[str, str] = {}
            if pin or totp_secret:
                pin, totp_secret = (pin or "").strip(), re.sub(r"\s+", "", totp_secret or "").upper()
                if not re.fullmatch(r"\d{4,8}", pin):
                    raise ValueError("PIN must be 4-8 digits")
                try:
                    totp(totp_secret)
                except Exception:
                    raise ValueError("TOTP key must be the base32 text shown under the QR code on Dhan Web")
                saves.update(DHAN_PIN=pin, DHAN_TOTP_SECRET=totp_secret)
            if token:
                exp = token_expiry(token)
                if exp is None or exp <= self.clock():
                    raise ValueError("that is not a valid, unexpired Dhan access token")
                try:
                    r = await self._http.get("https://api.dhan.co/v2/profile",
                                             headers={"access-token": token, "client-id": self.settings.dhan_client_id.reveal()})
                except httpx.HTTPError as exc:
                    raise ValueError(f"could not reach Dhan to verify the token ({type(exc).__name__})")
                if r.status_code >= 400:
                    raise ValueError("Dhan rejected that token (check it is for the same client id)")
                saves["DHAN_ACCESS_TOKEN"] = token
            if not saves:
                raise ValueError("nothing to save")
            for v in saves.values():
                add_secret(v)
            if self.settings.env_file is not None:
                write_env_values(self.settings.env_file, saves)
                self._env_mtime = self._mtime()
            if "DHAN_PIN" in saves:
                self.settings.dhan_pin.rotate(saves["DHAN_PIN"])
                self.settings.dhan_totp_secret.rotate(saves["DHAN_TOTP_SECRET"])
            if token:
                self.settings.dhan_access_token.rotate(token)
                self.last_method, self.last_success, self.last_error = "pasted in the app", self.clock(), None
                self._fail_until = 0.0
                await self.on_rotated("pasted in the app")
            elif self.auth_failed() or (self.expires_at() or self.clock()) <= self.clock():
                self._fail_until = 0.0
        if not token and "DHAN_PIN" in saves:
            await self.check(force=self.auth_failed())
        return self.status()

    async def _apply(self, token: str, method: str) -> None:
        add_secret(token)
        path = self.settings.env_file
        if path is not None:
            try:
                write_env_values(path, {"DHAN_ACCESS_TOKEN": token})
                self._env_mtime = self._mtime()
            except OSError as exc:
                log.error("renewed token could not be written to .env (%s); it is active in memory only", type(exc).__name__)
        self.settings.dhan_access_token.rotate(token)
        self.renewals += 1
        self.last_method, self.last_success, self.last_error = method, self.clock(), None
        exp = self.expires_at()
        log.info("Dhan access token %s automatically; valid until %s", method, exp.isoformat() if exp else "?")
        self.on_event("token_rotated", f"Dhan access token {method} automatically; valid until "
                      f"{exp.astimezone(timezone(timedelta(hours=5, minutes=30))).strftime('%d %b %H:%M IST') if exp else '?'}")
        await self.on_rotated(method)

    async def run(self, stop: asyncio.Event) -> None:
        await asyncio.sleep(3)
        while not stop.is_set():
            try:
                await self.check()
            except Exception:
                log.exception("token upkeep failed")
            try:
                await asyncio.wait_for(stop.wait(), timeout=self.CHECK_EVERY_S)
            except asyncio.TimeoutError:
                pass
