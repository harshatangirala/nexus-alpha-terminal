"""Logging with credential redaction applied to the fully formatted line (incl. tracebacks)."""
from __future__ import annotations

import logging
import re
from typing import Iterable

_JWT = re.compile(r"eyJ[A-Za-z0-9_-]{6,}\.[A-Za-z0-9_-]{6,}\.[A-Za-z0-9_-]{6,}")
_KV = re.compile(
    r"(?i)\b(token|access[-_]?token|secret|app_secret|partner_secret|api[-_]?key|password|totp)"
    r"(\"?\s*[=:]\s*\"?)([^&\s,'\"}]+)"
)


def redact(text: str, secrets: Iterable[str] = ()) -> str:
    for s in secrets:
        if s and len(s) >= 4:
            text = text.replace(s, "***")
    text = _JWT.sub("***JWT***", text)
    return _KV.sub(lambda m: f"{m.group(1)}{m.group(2)}***", text)


_FORMATTERS: list["RedactingFormatter"] = []


class RedactingFormatter(logging.Formatter):
    def __init__(self, fmt: str, secrets: Iterable[str]) -> None:
        super().__init__(fmt)
        self._secrets = [s for s in secrets if s]
        _FORMATTERS.append(self)

    def format(self, record: logging.LogRecord) -> str:
        return redact(super().format(record), self._secrets)


def add_secret(value: str) -> None:
    """Register a credential minted at runtime (e.g. a renewed token) for redaction in every log line."""
    if value:
        for f in _FORMATTERS:
            if value not in f._secrets:
                f._secrets.append(value)


def configure_logging(secrets: Iterable[str], level: int = logging.INFO) -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(RedactingFormatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s", secrets))
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level)
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access", "httpx", "websockets"):
        lg = logging.getLogger(name)
        lg.handlers[:] = []
        lg.propagate = True
    # httpx logs full request URLs at INFO; keep it at WARNING.
    logging.getLogger("httpx").setLevel(logging.WARNING)
