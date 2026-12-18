"""Runtime configuration.

Secrets are wrapped in :class:`Secret` so they never appear in ``repr``/logs.
Values come from the process environment, falling back to the project's ignored
``.env`` file. The backend refuses to bind to a non-loopback address in Stage 1.
"""
from __future__ import annotations

import ipaddress
import os
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Mapping

from dotenv import dotenv_values

PROJECT_ROOT = Path(__file__).resolve().parents[3]


class Mode(str, Enum):
    DEMO = "DEMO"                      # deterministic simulated data, no network calls to brokers
    LIVE_READ_ONLY = "LIVE_READ_ONLY"  # Dhan read-only endpoints only; never orders


class Secret:
    """Opaque holder for a credential. ``str()``/``repr()`` never reveal the value."""

    __slots__ = ("_v",)

    def __init__(self, value: str | None) -> None:
        self._v = (value or "").strip()

    def reveal(self) -> str:
        return self._v

    def rotate(self, value: str) -> bool:
        """Swap the value in place, so every holder of this object (REST client, feeds) sees the new
        credential on its next use. Returns True when the value changed."""
        value = (value or "").strip()
        changed = value != self._v
        self._v = value
        return changed

    def __bool__(self) -> bool:
        return bool(self._v)

    def __repr__(self) -> str:
        return "Secret(***)" if self._v else "Secret(<unset>)"

    __str__ = __repr__


@dataclass(frozen=True)
class Settings:
    mode: Mode
    host: str
    port: int
    data_dir: Path
    web_dist: Path
    dhan_client_id: Secret
    dhan_access_token: Secret
    dhan_stream: bool
    quote_poll_s: float
    stale_after_s: float
    news_retention_days: int
    dev_origins: tuple[str, ...]
    options_rate: float = 0.06
    cache_dir: Path | None = None
    dhan_us_stream: bool = False          # US Global Stocks feed needs its own entitlement: explicit opt-in
    fred_api_key: Secret = Secret(None)
    anthropic_api_key: Secret = Secret(None)   # optional AI analyst (opt-in, read-only tools)
    ai_model: str = "claude-opus-5-5"
    notify_env: tuple[tuple[str, str], ...] = ()   # NEXUS_SMTP_* / NEXUS_TELEGRAM_* (values are secrets)
    dhan_pin: Secret = Secret(None)              # optional: with DHAN_TOTP_SECRET, lets the backend mint a new token
    dhan_totp_secret: Secret = Secret(None)      # base32 TOTP seed from Dhan Web "Setup TOTP"
    env_file: Path | None = None                 # where credentials live; rotated tokens are written back here
    archive_enabled: bool = False                # Alpha X market archive (raw research layer), LIVE mode only
    archive_dir: Path | None = None
    archive_depth20: tuple[str, ...] = ()        # symbols kept on the 20-level feed for research
    archive_depth200: tuple[str, ...] = ()       # at most one symbol (one socket per instrument)
    archive_options: tuple[str, ...] = ()        # option-chain underlyings snapshotted every minute in session
    archive_min_free_gb: float = 3.0

    @property
    def masters_dir(self) -> Path:
        return self.cache_dir or (self.data_dir / "cache")

    @property
    def dhan_configured(self) -> bool:
        return bool(self.dhan_client_id) and bool(self.dhan_access_token)

    @property
    def secrets(self) -> list[str]:
        """Values that must be scrubbed from any log line."""
        notify = [v for k, v in self.notify_env if k in ("NEXUS_SMTP_PASSWORD", "NEXUS_TELEGRAM_BOT_TOKEN", "NEXUS_WHATSAPP_PHONE", "NEXUS_WHATSAPP_APIKEY") and v]
        return [s.reveal() for s in (self.dhan_access_token, self.dhan_client_id, self.fred_api_key, self.anthropic_api_key,
                                     self.dhan_pin, self.dhan_totp_secret) if s] + notify

    @property
    def allowed_origins(self) -> set[str]:
        own = {f"http://{h}:{self.port}" for h in ("127.0.0.1", "localhost")}
        return own | set(self.dev_origins)

    @property
    def allowed_hosts(self) -> set[str]:
        return {f"{h}:{self.port}" for h in ("127.0.0.1", "localhost")} | {"testserver"}


def _is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _bool(v: str | None, default: bool) -> bool:
    if v is None or v == "":
        return default
    return v.strip().lower() in {"1", "true", "yes", "on"}


def load_settings(environ: Mapping[str, str] | None = None, env_file: Path | None = None) -> Settings:
    env: dict[str, str] = {}
    path = env_file or Path(os.environ.get("NEXUS_ENV_FILE", str(PROJECT_ROOT / ".env")))
    if path.is_file():
        env.update({k: v for k, v in dotenv_values(path).items() if v is not None})
    env.update(dict(os.environ if environ is None else environ))

    raw_mode = (env.get("NEXUS_MODE") or "DEMO").strip().upper()
    try:
        mode = Mode(raw_mode)
    except ValueError as exc:
        raise ValueError(f"NEXUS_MODE must be one of {[m.value for m in Mode]}, got {raw_mode!r}") from exc

    host = (env.get("NEXUS_HOST") or "127.0.0.1").strip()
    if not _is_loopback(host):
        raise ValueError("Stage 1 binds to loopback only (NEXUS_HOST must be 127.0.0.1/localhost).")

    data_dir = Path(env.get("NEXUS_DATA_DIR") or (PROJECT_ROOT / "data"))
    dev_origins = tuple(o.strip() for o in (env.get("NEXUS_DEV_ORIGINS") or
                        "http://127.0.0.1:5173,http://localhost:5173").split(",") if o.strip())
    return Settings(
        mode=mode,
        host=host,
        port=int(env.get("NEXUS_PORT") or 8730),
        data_dir=data_dir,
        web_dist=PROJECT_ROOT / "apps" / "web" / "dist",
        dhan_client_id=Secret(env.get("DHAN_CLIENT_ID")),
        dhan_access_token=Secret(env.get("DHAN_ACCESS_TOKEN")),
        dhan_stream=_bool(env.get("NEXUS_DHAN_STREAM"), True),
        quote_poll_s=max(1.2, float(env.get("NEXUS_QUOTE_POLL_S") or 2.0)),
        stale_after_s=float(env.get("NEXUS_STALE_AFTER_S") or 30.0),
        news_retention_days=int(env.get("NEXUS_NEWS_RETENTION_DAYS") or 30),
        dev_origins=dev_origins,
        options_rate=float(env.get("NEXUS_OPTIONS_RATE") or 0.06),
        cache_dir=Path(env["NEXUS_CACHE_DIR"]) if env.get("NEXUS_CACHE_DIR") else None,
        dhan_us_stream=_bool(env.get("NEXUS_DHAN_US_STREAM"), False),
        fred_api_key=Secret(env.get("FRED_API_KEY")),
        anthropic_api_key=Secret(env.get("ANTHROPIC_API_KEY")),
        ai_model=(env.get("NEXUS_AI_MODEL") or "claude-opus-5-5").strip(),
        notify_env=tuple((k, (env.get(k) or "").strip()) for k in (
            "NEXUS_SMTP_HOST", "NEXUS_SMTP_PORT", "NEXUS_SMTP_USER", "NEXUS_SMTP_PASSWORD", "NEXUS_SMTP_FROM", "NEXUS_SMTP_TO",
            "NEXUS_TELEGRAM_BOT_TOKEN", "NEXUS_TELEGRAM_CHAT_ID", "NEXUS_WHATSAPP_PHONE", "NEXUS_WHATSAPP_APIKEY")),
        dhan_pin=Secret(env.get("DHAN_PIN")),
        dhan_totp_secret=Secret(env.get("DHAN_TOTP_SECRET")),
        env_file=path,
        archive_enabled=_bool(env.get("NEXUS_ARCHIVE"), mode is Mode.LIVE_READ_ONLY),
        archive_dir=Path(env["NEXUS_ARCHIVE_DIR"]) if env.get("NEXUS_ARCHIVE_DIR") else data_dir / "archive",
        archive_depth20=_csv(env.get("NEXUS_ARCHIVE_DEPTH20"), "RELIANCE,HDFCBANK,ICICIBANK,INFY,TCS"),
        archive_depth200=_csv(env.get("NEXUS_ARCHIVE_DEPTH200"), "RELIANCE")[:1],
        archive_options=_csv(env.get("NEXUS_ARCHIVE_OPTIONS"), "dhan:IDX_I:13,dhan:IDX_I:25"),
        archive_min_free_gb=float(env.get("NEXUS_ARCHIVE_MIN_FREE_GB") or 3.0),
    )


def _csv(v: str | None, default: str) -> tuple[str, ...]:
    return tuple(x.strip() for x in (v if v is not None else default).split(",") if x.strip())
