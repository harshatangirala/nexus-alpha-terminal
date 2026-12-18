"""Automatic Dhan token upkeep: renewal, TOTP generation, .env write-back and hot reload."""
from __future__ import annotations

import asyncio
import base64
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest

from nexus.config import load_settings
from nexus.tokens import TokenManager, token_expiry, totp, write_env_values

NOW = datetime(2026, 12, 3, 8, 0, tzinfo=timezone.utc)


def jwt(exp: datetime) -> str:
    enc = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).rstrip(b"=").decode()  # noqa: E731
    return f"{enc({'alg': 'HS512'})}.{enc({'iss': 'dhan', 'exp': int(exp.timestamp())})}.c2lnbmF0dXJlLXRlc3Q"


def make(tmp_path: Path, token: str, extra: str = "", handler=None):
    env = tmp_path / ".env"
    env.write_text(f"# comment kept\nNEXUS_MODE=LIVE_READ_ONLY\nDHAN_CLIENT_ID=1000000001\nDHAN_ACCESS_TOKEN={token}\n{extra}", encoding="utf-8")
    s = load_settings(environ={}, env_file=env)
    rotated: list[str] = []
    events: list[tuple[str, str]] = []

    async def on_rot(method: str) -> None:
        rotated.append(method)
    tm = TokenManager(s, lambda: NOW, on_rot, transport=httpx.MockTransport(handler) if handler else None,
                      on_event=lambda k, m: events.append((k, m)))
    return s, tm, env, rotated, events


def test_totp_matches_rfc6238_vectors():
    seed = base64.b32encode(b"12345678901234567890").decode()
    assert totp(seed, at=59) == "287082"
    assert totp(seed, at=1111111109) == "081804"
    assert totp(seed.lower(), at=59) == "287082"          # case/spacing tolerant


def test_write_env_values_replaces_in_place_and_keeps_comments(tmp_path):
    p = tmp_path / ".env"
    p.write_text("# keep me\nA=1\nDHAN_ACCESS_TOKEN=old\nB=2\n", encoding="utf-8")
    write_env_values(p, {"DHAN_ACCESS_TOKEN": "new", "C": "3"})
    assert p.read_text(encoding="utf-8").splitlines() == ["# keep me", "A=1", "DHAN_ACCESS_TOKEN=new", "B=2", "C=3"]
    assert not (tmp_path / ".env.tmp").exists()


def test_renews_when_few_hours_left_and_writes_env(tmp_path):
    old, new = jwt(NOW + timedelta(hours=2)), jwt(NOW + timedelta(hours=24))
    seen = {}

    def handler(req: httpx.Request) -> httpx.Response:
        seen["url"], seen["auth"] = str(req.url), req.headers.get("access-token") == old
        return httpx.Response(200, json={"dhanClientId": "1000000001", "accessToken": new, "expiryTime": "x"})
    s, tm, env, rotated, events = make(tmp_path, old, handler=handler)
    asyncio.run(tm.check())
    assert seen["url"].endswith("/v2/RenewToken") and seen["auth"]
    assert s.dhan_access_token.reveal() == new
    assert f"DHAN_ACCESS_TOKEN={new}" in env.read_text(encoding="utf-8")
    assert "# comment kept" in env.read_text(encoding="utf-8")
    assert rotated == ["renewed"] and events[0][0] == "token_rotated"
    assert new not in json.dumps(tm.status())                 # status never carries the value


def test_does_not_renew_a_fresh_token(tmp_path):
    calls = []
    s, tm, env, rotated, _ = make(tmp_path, jwt(NOW + timedelta(hours=20)), handler=lambda r: calls.append(r) or httpx.Response(500))
    asyncio.run(tm.check())
    assert calls == [] and rotated == []


@pytest.mark.parametrize("body", [
    {"data": {"accessToken": "NEW"}},                # nested
    {"status": "success", "token": "NEW"},           # other key name
    {"message": "renewed NEW"},                      # embedded in text
])
def test_never_drops_a_token_in_an_unexpected_shape(tmp_path, body):
    # Live 2026-12-03: Dhan invalidated the old token on renewal and the reply was not parsed -> token lost.
    new = jwt(NOW + timedelta(hours=24))
    raw = json.loads(json.dumps(body).replace("NEW", new))
    s, tm, *_ = make(tmp_path, jwt(NOW + timedelta(hours=1)), handler=lambda r: httpx.Response(200, json=raw))
    asyncio.run(tm.check())
    assert s.dhan_access_token.reveal() == new


def test_token_in_response_header_is_used(tmp_path):
    new = jwt(NOW + timedelta(hours=24))
    s, tm, *_ = make(tmp_path, jwt(NOW + timedelta(hours=1)),
                     handler=lambda r: httpx.Response(200, json={"status": "success"}, headers={"access-token": new}))
    asyncio.run(tm.check())
    assert s.dhan_access_token.reveal() == new


def test_failure_keeps_token_reports_shape_only_and_backs_off(tmp_path):
    old = jwt(NOW + timedelta(hours=1))
    calls = []

    def handler(req):
        calls.append(req)
        return httpx.Response(200, json={"status": "weird", "secretish": "abc123"})
    s, tm, env, rotated, events = make(tmp_path, old, handler=handler)
    asyncio.run(tm.check())
    assert s.dhan_access_token.reveal() == old and rotated == []
    assert "abc123" not in (tm.last_error or "") and "secretish" in (tm.last_error or "")
    assert events and events[0][0] == "token_failed"
    asyncio.run(tm.check())
    assert len(calls) == 1                                    # backed off, not hammering Dhan


def test_expired_token_generates_with_totp(tmp_path):
    seed = base64.b32encode(b"12345678901234567890").decode()
    new = jwt(NOW + timedelta(hours=24))
    seen = {}

    def handler(req: httpx.Request) -> httpx.Response:
        seen["path"] = req.url.path
        seen["q"] = dict(req.url.params)
        return httpx.Response(200, json={"accessToken": new})
    s, tm, env, rotated, _ = make(tmp_path, jwt(NOW - timedelta(hours=1)), f"DHAN_PIN=123456\nDHAN_TOTP_SECRET={seed}\n", handler)
    asyncio.run(tm.check())
    assert seen["path"] == "/app/generateAccessToken"
    assert seen["q"]["pin"] == "123456" and len(seen["q"]["totp"]) == 6 and seen["q"]["dhanClientId"] == "1000000001"
    assert s.dhan_access_token.reveal() == new and rotated == ["generated with TOTP"]


def test_hand_edited_env_is_picked_up_without_restart(tmp_path):
    old, new = jwt(NOW + timedelta(hours=20)), jwt(NOW + timedelta(hours=23))
    s, tm, env, rotated, _ = make(tmp_path, old)
    import os
    write_env_values(env, {"DHAN_ACCESS_TOKEN": new, "FRED_API_KEY": "fredkey"})
    st = env.stat()
    os.utime(env, (st.st_atime, st.st_mtime + 5))
    asyncio.run(tm.check())
    assert s.dhan_access_token.reveal() == new and s.fred_api_key.reveal() == "fredkey"
    assert rotated == ["edited .env"]


def test_set_manual_validates_and_saves(tmp_path):
    new = jwt(NOW + timedelta(hours=24))
    ok = {"v": True}
    s, tm, env, rotated, _ = make(tmp_path, jwt(NOW - timedelta(hours=1)),
                                  handler=lambda r: httpx.Response(200 if ok["v"] else 401, json={"dhanClientId": "1"}))
    with pytest.raises(ValueError):
        asyncio.run(tm.set_manual("not-a-token"))
    with pytest.raises(ValueError):
        asyncio.run(tm.set_manual(None, pin="12", totp_secret="AAAA"))
    ok["v"] = False
    with pytest.raises(ValueError):
        asyncio.run(tm.set_manual(new))
    ok["v"] = True
    seed = base64.b32encode(b"12345678901234567890").decode()
    asyncio.run(tm.set_manual(new, pin="123456", totp_secret=seed))
    text = env.read_text(encoding="utf-8")
    assert f"DHAN_ACCESS_TOKEN={new}" in text and "DHAN_PIN=123456" in text and f"DHAN_TOTP_SECRET={seed}" in text
    assert s.dhan_access_token.reveal() == new and tm.can_generate and rotated == ["pasted in the app"]


def test_token_expiry_reads_exp_claim():
    exp = NOW + timedelta(hours=3)
    assert token_expiry(jwt(exp)) == exp.replace(microsecond=0)
    assert token_expiry("garbage") is None
