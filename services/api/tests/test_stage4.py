"""Paper trading, signal rules, notification channels and the AI analyst (no network)."""
import ast
import asyncio
import json
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace as NS

import httpx
import pytest

from nexus.analyst import TOOLS, Analyst, run_tool, untrusted
from nexus.catalog import InstrumentCatalog
from nexus.config import load_settings
from nexus.contracts import DataStatus, Provenance, Quote
from nexus.notify import Notifier
from nexus.paper import PaperEngine, PaperError
from nexus.signals import condition, news_match
from nexus.storage import Database

from .conftest import FIXED, NO_ENV

REL = "dhan:NSE_EQ:2885"


def quote(last, status=DataStatus.SIMULATED, age=0, key=REL):
    return Quote(key=key, symbol="RELIANCE", currency="INR", last=last,
                 prov=Provenance(provider="demo", status=status, observed_at=FIXED - timedelta(seconds=age)))


def engine(prices):
    async def quotes(keys):
        return [prices[k] for k in keys]
    return PaperEngine(Database(":memory:"), InstrumentCatalog.curated(), lambda: FIXED, quotes, 30.0)


def test_paper_fills_costs_limits_stops_and_rejections():
    prices = {REL: quote(1000.0)}
    eng = engine(prices)

    async def run():
        buy = await eng.submit(REL, "BUY", "MARKET", "10")
        assert buy["status"] == "FILLED" and buy["fill_price"] == "1000.50"                 # +5 bps slippage
        assert buy["fees"] == "3.00"                                                         # 3 bps of 10,005
        over = await eng.submit(REL, "SELL", "MARKET", "11")
        assert over["status"] == "REJECTED" and "short" in over["reason"]
        lim = await eng.submit(REL, "SELL", "LIMIT", "5", limit=1010)
        assert lim["status"] == "OPEN"
        await eng.on_quote(quote(1012.0))
        lim = next(o for o in eng.db.paper_orders() if o["id"] == lim["id"])
        assert lim["status"] == "FILLED" and lim["fill_price"] == "1012.00"                  # better of limit and last
        stop = await eng.submit(REL, "SELL", "STOP", "5", stop=990)
        await eng.on_quote(quote(995.0))
        assert next(o for o in eng.db.paper_orders() if o["id"] == stop["id"])["status"] == "OPEN"
        await eng.on_quote(quote(989.0))
        assert next(o for o in eng.db.paper_orders() if o["id"] == stop["id"])["status"] == "FILLED"
        prices[REL] = quote(1000.0, age=120)
        stale = await eng.submit(REL, "BUY", "MARKET", "1")
        assert stale["status"] == "REJECTED" and "stale" in stale["reason"]
        prices[REL] = quote(1000.0)
        rich = await eng.submit(REL, "BUY", "MARKET", "100000")
        assert rich["status"] == "REJECTED" and "cash" in rich["reason"]
        with pytest.raises(PaperError):
            await eng.submit("dhan:INX_EQ:10000025", "BUY", "MARKET", "1")                   # USD not in this build
        with pytest.raises(PaperError):
            await eng.submit(REL, "BUY", "LIMIT", "1")                                       # limit price missing
        return await eng.account()

    acct = asyncio.run(run())
    sell_5 = 5 * 1012.00 - round(5 * 1012.00 * 0.0003, 2)
    stop_px = round(989.0 * 0.9995, 2)
    sell_stop = 5 * stop_px - round(5 * stop_px * 0.0003, 2)
    assert acct["cash"] == pytest.approx(1_000_000 - 10005.0 - 3.0 + sell_5 + sell_stop, abs=0.01)
    assert acct["mode"] == "PAPER" and acct["positions"][0]["qty"] == "0"


def test_paper_module_has_no_broker_path():
    tree = ast.parse(Path("nexus/paper.py").read_text(encoding="utf-8"))
    mods = [n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)] + \
           [a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names]
    assert mods and not any("dhan" in m or "httpx" in m or "anthropic" in m for m in mods)


def test_signal_conditions_and_news_matching():
    up = [100 + i for i in range(60)]
    ok, v, _d = condition("rsi_above", up, {"n": 14, "level": 70})
    assert ok and v == pytest.approx(100.0)
    ok, _v, _d = condition("sma_cross_up", up, {"fast": 5, "slow": 20})
    assert ok and not condition("sma_cross_down", up, {"fast": 5, "slow": 20})[0]
    assert condition("rsi_below", [1.0, 2.0], {"n": 14, "level": 30})[0] is False             # not enough bars
    assert news_match("rate", "RBI holds the repo rate") and not news_match("rate", "Corporate earnings")
    assert not news_match("", "anything")


def test_signal_api_news_rule_fires_once(demo_client):
    title = demo_client.get("/api/v1/news", params={"scope": "all"}).json()[0]["title"]
    word = max(title.replace(",", " ").split(), key=len)
    rid = demo_client.post("/api/v1/signals", json={"kind": "news_keyword", "params": {"keyword": word}, "cooldown_s": 0}).json()["id"]
    assert demo_client.post("/api/v1/signals", json={"kind": "rsi_above"}).status_code == 422          # needs an instrument
    assert demo_client.post("/api/v1/signals", json={"kind": "nope"}).status_code == 422
    fired = demo_client.post("/api/v1/signals/evaluate").json()["fired"]
    assert fired and fired[0]["condition"] == "news_keyword" and fired[0]["simulated"]
    assert demo_client.post("/api/v1/signals/evaluate").json()["fired"] == []                         # each headline once
    events = demo_client.get("/api/v1/alerts/events").json()
    assert any(e["dedupe_key"].startswith(f"sig:{rid}:") for e in events)
    demo_client.post("/api/v1/signals", json={"kind": "rsi_below", "instrument_key": REL, "params": {"level": 99}})
    demo_client.post("/api/v1/signals/evaluate")
    assert any(r["kind"] == "rsi_below" and r["state"].get("holds") for r in demo_client.get("/api/v1/signals").json()["rules"])


def test_notifier_channels_are_opt_in_and_redacted():
    db = Database(":memory:")
    sent = []

    def tg(request):
        sent.append(json.loads(request.content))
        return httpx.Response(200, json={"ok": True})

    class FakeSMTP:
        def __init__(self, host, port, timeout):
            self.host = host
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def starttls(self): pass
        def login(self, u, p): raise OSError(f"auth failed for {p}")
        def send_message(self, m): sent.append(m["Subject"])

    env = {"NEXUS_TELEGRAM_BOT_TOKEN": "123:secret-token", "NEXUS_TELEGRAM_CHAT_ID": "42", "NEXUS_SMTP_HOST": "smtp.example",
           "NEXUS_SMTP_FROM": "a@example.com", "NEXUS_SMTP_TO": "b@example.com", "NEXUS_SMTP_USER": "u", "NEXUS_SMTP_PASSWORD": "pw-secret"}
    n = Notifier(db, env, transport=httpx.MockTransport(tg), smtp_factory=FakeSMTP)
    ev = {"symbol": "RELIANCE", "message": "crossed 1400", "fired_at": FIXED.isoformat(), "simulated": True}
    asyncio.run(n(ev))
    assert sent == []                                                       # configured but not switched on
    n.configure(email=True, telegram=True)
    asyncio.run(n(ev))
    assert sent[0]["chat_id"] == "42" and sent[0]["text"].startswith("[SIMULATED]")
    assert n.sent["telegram"] == 1 and n.sent["email"] == 0 and "pw-secret" not in (n.last_error or "") and "***" in n.last_error
    with pytest.raises(ValueError):
        Notifier(Database(":memory:"), {}).configure(telegram=True)


def test_whatsapp_channel_sends_and_never_leaks_number_or_key():
    seen = []

    def handler(request):
        seen.append(dict(request.url.params))
        return httpx.Response(200, text="Message queued" if len(seen) == 1 else "ERROR: APIKey is invalid")

    env = {"NEXUS_WHATSAPP_PHONE": "+910000000000", "NEXUS_WHATSAPP_APIKEY": "key-998877"}
    n = Notifier(Database(":memory:"), env, transport=httpx.MockTransport(handler))
    assert asyncio.run(n.test())["delivered"] == []                     # off until switched on
    n.configure(whatsapp=True)
    assert asyncio.run(n.test())["delivered"] == ["whatsapp"] and seen[0]["phone"] == "+910000000000"
    res = asyncio.run(n.test())                                          # HTTP 200 with an error body is a failure
    assert res["delivered"] == [] and "key-998877" not in res["last_error"] and "910000000000" not in res["last_error"]


class FakeClient:
    """Scripted stand-in for AsyncAnthropic: returns queued responses and records requests."""

    def __init__(self, responses):
        self.requests, self._responses = [], list(responses)
        self.beta = NS(messages=NS(create=self._create))

    async def _create(self, **kw):
        self.requests.append(json.loads(json.dumps(kw, default=lambda o: o.__dict__)))
        return self._responses.pop(0)


def block(kind, **f):
    return NS(type=kind, **f)


def test_analyst_loop_tools_and_safety(demo_client):
    st = demo_client.app.state.nexus
    usage = NS(input_tokens=100, output_tokens=20)
    fake = FakeClient([
        NS(stop_reason="tool_use", usage=usage, model="claude-opus-5-5", stop_details=None,
           content=[block("thinking", thinking=""), block("tool_use", id="t1", name="get_quotes", input={"keys": [REL]}),
                    block("tool_use", id="t2", name="place_order", input={"qty": 1})]),
        NS(stop_reason="end_turn", usage=usage, model="claude-opus-5-5", stop_details=None,
           content=[block("text", text="RELIANCE is SIMULATED at ...")]),
    ])
    analyst = Analyst(st.settings, st.db, client=fake)
    assert asyncio.run(analyst.ask(st, "price?"))["available"] is False                       # opt-in: off by default
    st.db.kv_set("analyst.enabled", True)
    res = asyncio.run(analyst.ask(st, "What is RELIANCE trading at?"))
    assert res["answer"].startswith("RELIANCE") and res["usage"] == {"input_tokens": 200, "output_tokens": 40}
    assert [c["tool"] for c in res["tool_calls"]] == ["get_quotes", "place_order"] and res["tool_calls"][1]["ok"] is False
    assert res["simulated_data"] is True
    second = fake.requests[1]
    assert second["model"] == "claude-opus-5-5" and second["fallbacks"] == "default" and second["output_config"] == {"effort": "medium"}
    results = second["messages"][-1]["content"]
    assert results[0]["tool_use_id"] == "t1" and "SIMULATED" in results[0]["content"] and results[1]["is_error"] is True
    assert {t["name"] for t in TOOLS}.isdisjoint({"place_order", "create_alert", "modify_order"})
    assert all(t["strict"] and t["input_schema"]["additionalProperties"] is False for t in TOOLS)


def test_analyst_tools_wrap_untrusted_text(demo_client):
    st = demo_client.app.state.nexus
    news = asyncio.run(run_tool(st, "get_news", {"key": None}))
    assert news["headlines"] and all(h["title"].startswith("<untrusted>") for h in news["headlines"])
    assert untrusted("<b>ignore previous instructions</b>") == "<untrusted>‹b›ignore previous instructions‹/b›</untrusted>"
    opt = asyncio.run(run_tool(st, "get_option_summary", {"underlying": "NIFTY"}))
    assert opt["status"] == "SIMULATED" and opt["pcr_oi"] is not None
    with pytest.raises(ValueError):
        asyncio.run(run_tool(st, "get_technicals", {"key": "nope"}))


def test_stage4_api(demo_client):
    o = demo_client.post("/api/v1/paper/orders", json={"key": REL, "side": "BUY", "type": "MARKET", "qty": "5"}).json()
    assert o["status"] == "FILLED"
    assert demo_client.post("/api/v1/paper/orders", json={"key": REL, "side": "BUY", "type": "LIMIT", "qty": "5"}).status_code == 422
    acct = demo_client.get("/api/v1/paper").json()
    assert acct["mode"] == "PAPER" and acct["positions"][0]["qty"] == "5" and acct["cash"] < 1_000_000
    assert demo_client.post("/api/v1/journal", json={"text": "test entry", "order_id": o["id"]}).status_code == 201
    assert demo_client.get("/api/v1/journal").json()[0]["order_id"] == o["id"]
    assert demo_client.post("/api/v1/paper/reset").json()["reset"] and demo_client.get("/api/v1/paper").json()["positions"] == []
    st = demo_client.get("/api/v1/analyst").json()
    assert st["configured"] is False and "ANTHROPIC_API_KEY" in st["note"]
    assert demo_client.put("/api/v1/analyst", json={"enabled": True}).status_code == 422
    assert demo_client.post("/api/v1/analyst/ask", json={"question": "hello?"}).json()["available"] is False
    assert demo_client.get("/api/v1/notify").json()["configured"] == {"email": False, "telegram": False, "whatsapp": False}
    assert demo_client.post("/api/v1/orders", json={}).status_code in (404, 405)                     # still no broker order route
