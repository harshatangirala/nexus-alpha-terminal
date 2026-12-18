import logging
from datetime import datetime, timezone

import pytest

from nexus.config import Secret, load_settings
from nexus.logsetup import RedactingFormatter, redact
from nexus.sessions import session_info

from .conftest import NO_ENV

UTC = timezone.utc


@pytest.mark.parametrize("when, market, state", [
    (datetime(2026, 12, 2, 4, 0, tzinfo=UTC), "IN", "OPEN"),          # 09:30 IST Wed
    (datetime(2026, 12, 2, 3, 35, tzinfo=UTC), "IN", "PRE_OPEN"),     # 09:05 IST
    (datetime(2026, 12, 2, 10, 5, tzinfo=UTC), "IN", "POST_CLOSE"),   # 15:35 IST
    (datetime(2026, 12, 5, 5, 0, tzinfo=UTC), "IN", "CLOSED"),        # Saturday
    (datetime(2026, 3, 9, 13, 30, tzinfo=UTC), "US", "OPEN"),         # 09:30 EDT (after DST start)
    (datetime(2026, 3, 6, 13, 30, tzinfo=UTC), "US", "PRE_MARKET"),   # 08:30 EST (before DST)
    (datetime(2026, 3, 6, 14, 30, tzinfo=UTC), "US", "OPEN"),         # 09:30 EST
    (datetime(2026, 3, 6, 21, 30, tzinfo=UTC), "US", "AFTER_HOURS"),  # 16:30 EST
])
def test_session_states_are_dst_aware(when, market, state):
    info = session_info(market, when)
    assert info.state == state
    assert info.is_open == (state == "OPEN")
    assert info.holiday_calendar_loaded is False and "holiday" in info.note


def test_next_change():
    info = session_info("IN", datetime(2026, 12, 2, 3, 50, tzinfo=UTC))   # 09:20 IST
    assert info.next_change.startswith("2026-12-02T15:30")
    info = session_info("IN", datetime(2026, 12, 4, 11, 0, tzinfo=UTC))   # Fri 16:30 IST
    assert info.next_change.startswith("2026-12-07T09:00")                # Monday pre-open


def test_secret_never_reveals_in_repr():
    s = Secret("eyJabc.def.ghi")
    assert "eyJ" not in repr(s) and "eyJ" not in str(s) and s.reveal() == "eyJabc.def.ghi"
    assert not Secret("") and repr(Secret(None)) == "Secret(<unset>)"


def test_settings_from_env_file(tmp_path):
    env = tmp_path / ".env"
    env.write_text("NEXUS_MODE=LIVE_READ_ONLY\nDHAN_CLIENT_ID=1100000001\nDHAN_ACCESS_TOKEN=tok-123456789\n")
    s = load_settings(environ={}, env_file=env)
    assert s.mode.value == "LIVE_READ_ONLY" and s.dhan_configured
    assert "tok-123456789" not in repr(s)
    assert set(s.secrets) == {"tok-123456789", "1100000001"}


def test_settings_reject_remote_bind_and_bad_mode():
    with pytest.raises(ValueError, match="loopback"):
        load_settings(environ={"NEXUS_HOST": "0.0.0.0"}, env_file=NO_ENV)
    with pytest.raises(ValueError, match="NEXUS_MODE"):
        load_settings(environ={"NEXUS_MODE": "LIVE_TRADING"}, env_file=NO_ENV)


def test_redaction_patterns():
    jwt = ".".join(["eyJ0eXAiOiJKV1QiLCJhbGc", "eyJpc3MiOiJkaGFuIiwiZXhw", "c2lnbmF0dXJlLXZhbHVl"])  # fake
    text = f"wss://x?version=2&token={jwt}&clientId=1100000001 app_secret=abc123 plain-secret-value"
    out = redact(text, ["plain-secret-value", "1100000001"])
    assert jwt not in out and "abc123" not in out and "plain-secret-value" not in out and "1100000001" not in out


def test_formatter_redacts_tracebacks():
    fmt = RedactingFormatter("%(message)s", ["sup3r-secret-token"])
    try:
        raise RuntimeError("connect failed for token=sup3r-secret-token")
    except RuntimeError:
        rec = logging.LogRecord("t", logging.ERROR, __file__, 1, "boom", None, exc_info=__import__("sys").exc_info())
    assert "sup3r-secret-token" not in fmt.format(rec)
