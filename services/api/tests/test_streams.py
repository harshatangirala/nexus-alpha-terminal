"""US Global Stocks feed, closing auction (CAS) feed/service and the shared WebSocket budget."""
import asyncio
import json
from datetime import datetime, timezone

import pytest
from websockets.asyncio.server import serve

from nexus.cas import STEP_S, STEPS, CasService
from nexus.catalog import InstrumentCatalog
from nexus.config import Secret, load_settings
from nexus.contracts import CapabilityState, DataStatus
from nexus.demo import DemoMarket
from nexus.depth import DepthService
from nexus.dhan.budget import SocketBudget
from nexus.dhan.codec import decode_cas, decode_global, encode_cas, encode_cas_index, encode_global, encode_india
from nexus.dhan.feed import DhanCasFeed, DhanGlobalFeed
from nexus.providers import DhanLiveProvider

from .conftest import FIXED, NO_ENV

AAPL = "dhan:INX_EQ:10000025"
REL = "dhan:NSE_EQ:2885"


def live_settings(**extra):
    env = {"NEXUS_MODE": "LIVE_READ_ONLY", "DHAN_CLIENT_ID": "1100000001", "DHAN_ACCESS_TOKEN": "tok-secret",
           "NEXUS_DHAN_STREAM": "0", **extra}
    return load_settings(environ=env, env_file=NO_ENV)


async def collect(ws, timeout=0.3):
    msgs = []
    try:
        while True:
            msgs.append(json.loads(await asyncio.wait_for(ws.recv(), timeout=timeout)))
    except asyncio.TimeoutError:
        return msgs


# ------------------------------------------------------------------ US feed
def test_global_feed_subscribes_trade_and_ohlc_and_stops_on_807():
    seen, packets, urls = [], [], []

    async def handler(ws):
        urls.append(ws.request.path)
        seen.extend(await collect(ws))
        await ws.send(encode_global("trade", 10000025, ltp=231.5, volume=1200, ltt=1)
                      + encode_global("prev_close", 10000025, prev_close=230.0))
        await asyncio.sleep(0.05)
        await ws.send(encode_global("error", 0, reason=807))
        await asyncio.sleep(0.2)

    async def scenario():
        async with serve(handler, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            feed = DhanGlobalFeed(Secret("1100000001"), Secret("tok-secret-value"), packets.extend,
                                  url=f"ws://127.0.0.1:{port}/", sleep=lambda s: asyncio.sleep(0.01))
            await feed.subscribe([("INX_EQ", str(10000000 + i)) for i in range(150)], "quote")
            await asyncio.wait_for(feed.run(asyncio.Event()), timeout=10)
            return feed

    feed = asyncio.run(scenario())
    assert {m["requestCode"] for m in seen} == {15, 17}                        # Trade and OHLC, separately
    assert sorted(m["instrumentCount"] for m in seen) == [50, 50, 100, 100]    # <= 100 per request
    assert seen[0]["instrumentList"][0] == {"exchangeSegment": "INX_EQ", "securityId": "10000000"}
    assert "version=2" in urls[0] and "authType=2" in urls[0]
    assert [p.kind for p in packets] == ["trade", "prev_close", "error"]
    assert feed.state == "stopped" and "807" in feed.stopped_reason
    with pytest.raises(ValueError):                                            # 2 subscriptions each: 2,500 max
        asyncio.run(DhanGlobalFeed(Secret("1"), Secret("t"), print).subscribe([("INX_EQ", str(i)) for i in range(2501)]))


def test_us_packets_become_quotes_and_errors_are_reported():
    prov = DhanLiveProvider(live_settings(NEXUS_DHAN_US_STREAM="1"), InstrumentCatalog.curated(), lambda: FIXED)
    prov.us_feed = DhanGlobalFeed(Secret("1"), Secret("t"), print)              # constructed, not started
    pushed = []
    prov.on_stream_quote = pushed.append
    prov._on_us_packets(decode_global(encode_global("prev_close", 10000025, prev_close=200.0)
                                      + encode_global("trade", 10000025, ltp=210.0, volume=5000, ltt=1)
                                      + encode_global("week52", 0, high=0.0, low=0.0)))   # zero-filled: ignored
    (q,) = asyncio.run(prov.quotes([AAPL]))
    assert q.currency == "USD" and q.last == 210.0 and q.change_pct == pytest.approx(5.0)
    assert q.prov.status is DataStatus.CLOSED                                   # FIXED is 01:00 ET
    assert pushed and {c.id: c.state for c in prov.capabilities()}["us_stream"] is CapabilityState.VERIFIED
    prov._on_us_packets(decode_global(encode_global("error", 0, reason=806)))
    assert {c.id: c.state for c in prov.capabilities()}["us_stream"] is CapabilityState.UNAUTHORIZED
    assert not prov.auth_failed                                                  # 806 = not entitled, token still fine


def test_us_quotes_say_why_when_the_feed_is_off():
    prov = DhanLiveProvider(live_settings(), InstrumentCatalog.curated(), lambda: FIXED)
    (q,) = asyncio.run(prov.quotes([AAPL]))
    assert q.prov.status is DataStatus.UNAVAILABLE and "NEXUS_DHAN_US_STREAM" in q.prov.note
    assert {c.id: c.state for c in prov.capabilities()}["us_stream"] is CapabilityState.DOCUMENTED


# ---------------------------------------------------------------------- CAS
def test_cas_codec_roundtrip_index_and_disconnect():
    depth = [(100 + i, 90 + i, 3, 2, 1399.5 - i * 0.5, 1400.5 + i * 0.5) for i in range(5)]
    msg = (encode_cas("NSE_EQ", 2885, iep=1400.0, buy_qty=52000, sell_qty=48000, imbalance=4000, ref_price=1398.6,
                      depth=depth)
           + encode_cas_index("NIFTY 50", 26112.35) + encode_india("disconnect", "NSE_EQ", 0, reason=808))
    assert len(msg) == 128 + 33 + 10
    cas, idx, disc = decode_cas(msg)
    assert (cas.kind, cas.segment, cas.security_id) == ("cas", "NSE_EQ", 2885)
    assert cas.fields["iep"] == pytest.approx(1400.0) and cas.fields["imbalance"] == 4000
    assert cas.fields["ref_price"] == pytest.approx(1398.6, rel=1e-6) and cas.fields["depth"][4]["ask"] == pytest.approx(1402.5)
    assert idx.kind == "cas_index" and idx.fields["index"] == "NIFTY 50" and idx.fields["indicative_close"] == 26112.35
    assert disc.kind == "disconnect" and disc.fields["reason"] == 808
    neg = decode_cas(encode_cas("NSE_EQ", 1, iep=10.0, buy_qty=1, sell_qty=9, imbalance=-8, ref_price=10.0))
    assert neg[0].fields["imbalance"] == -8 and decode_cas(msg[:100])[0].kind == "truncated"


def test_cas_demo_auction_converges_to_the_replayed_close():
    cat = InstrumentCatalog.curated()
    market = DemoMarket(cat)
    last_step = FIXED.replace(second=0).timestamp()
    last_step = last_step - last_step % (STEPS * STEP_S) + (STEPS - 1) * STEP_S         # step 59 of the loop
    t_end = datetime.fromtimestamp(last_step, timezone.utc)
    svc = CasService(cat, lambda: t_end, demo=market)
    snap = svc.snapshot(REL)
    today, _m, _f = market.sim_position("IN", t_end)
    d = market._prev_day(today)                                           # last completed simulated session
    close = float(market.path(cat.get(REL), d).c[-1])
    assert snap["available"] and snap["prov"]["status"] == "SIMULATED" and d.isoformat() in snap["prov"]["note"]
    assert snap["iep"] == pytest.approx(close, abs=0.05) and len(snap["history"]) == STEPS
    assert close == pytest.approx(market.quote(REL, t_end).prev_close, rel=1e-6)   # consistent with change %
    assert snap["matched_qty"] == min(snap["buy_qty"], snap["sell_qty"]) and len(snap["depth"]) == 5
    assert {i["name"] for i in snap["indices"]} == {"NIFTY 50", "NIFTY BANK"}
    mid = CasService(cat, lambda: datetime.fromtimestamp(last_step - 30 * STEP_S, timezone.utc), demo=market).snapshot(REL)
    assert len(mid["history"]) == STEPS - 30 and mid["deviation_pct"] is not None
    assert svc.snapshot("dhan:IDX_I:13")["available"] is False                      # NSE equities only


def test_cas_live_feed_subscribes_and_fills_the_service():
    seen, marks = [], []

    async def handler(ws):
        seen.extend(await collect(ws))
        await ws.send(encode_cas("NSE_EQ", 2885, iep=1401.0, buy_qty=10, sell_qty=7, imbalance=3, ref_price=1400.0)
                      + encode_cas_index("NIFTY 50", 26000.0))
        await asyncio.sleep(0.3)

    async def scenario():
        async with serve(handler, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            budget = SocketBudget()
            factory = lambda c, t, on: DhanCasFeed(c, t, on, url=f"ws://127.0.0.1:{port}", sleep=lambda s: asyncio.sleep(5))  # noqa: E731
            svc = CasService(InstrumentCatalog.curated(), lambda: FIXED, settings=live_settings(), budget=budget,
                             feed_factory=factory, on_capability=lambda *a: marks.append(a[:2]),
                             last_price=lambda k: 25900.0)
            assert svc.snapshot(REL)["available"] is False
            await svc.maintain()
            assert budget.held() == ["cas-feed"]
            await asyncio.sleep(0.6)
            snap = svc.snapshot(REL)
            svc.interest.clear()
            await svc.maintain()                                                    # no interest -> socket returned
            await svc.stop()
            return snap, budget

    snap, budget = asyncio.run(scenario())
    assert seen and seen[0]["RequestCode"] == 23 and seen[0]["InstrumentList"] == [{"ExchangeSegment": "NSE_EQ", "SecurityId": "2885"}]
    assert snap["available"] and snap["iep"] == pytest.approx(1401.0) and snap["imbalance_side"] == "buy"
    assert snap["indices"][0]["vs_last_pct"] == pytest.approx((26000 / 25900 - 1) * 100)
    assert ("cas", True) in marks and budget.held() == []


# ------------------------------------------------------------ socket budget
def test_socket_budget_is_shared_and_refusals_are_reported():
    b = SocketBudget(5)
    assert all(b.acquire(n) for n in ("india-feed", "us-feed", "cas-feed", "depth-20"))
    assert b.acquire("depth-200:a") and not b.acquire("depth-200:b") and b.status()["refused"] == {"depth-200:b": 1}
    b.release("cas-feed")
    assert b.acquire("depth-200:b") and b.status()["free"] == 0

    class FakeFeed:
        def __init__(self, *a, **k):
            self._subs = {}

        def subscriptions(self):
            return dict(self._subs)

        async def subscribe(self, items, mode):
            self._subs.update({i: mode for i in items})

        async def run(self, stop):
            await stop.wait()

    async def scenario():
        full = SocketBudget(1)
        full.acquire("india-feed")
        svc = DepthService(InstrumentCatalog.curated(), lambda: FIXED, settings=live_settings(), budget=full,
                           feed_factory=FakeFeed)
        svc.snapshot(REL, 20)
        await svc.maintain()
        note = svc.snapshot(REL, 20).prov.note
        full.release("india-feed")
        await svc.maintain()
        held = full.held()
        svc.interest.clear()
        await svc.maintain()
        await svc.stop()
        return note, held, full.held()

    note, held, after = asyncio.run(scenario())
    assert "No free WebSocket slot" in note and held == ["depth-20"] and after == []


def test_cas_api_demo(demo_client):
    body = demo_client.get("/api/v1/cas", params={"key": REL}).json()
    assert body["available"] and body["prov"]["status"] == "SIMULATED" and body["symbol"] == "RELIANCE"
    assert demo_client.get("/api/v1/cas", params={"key": "dhan:NSE_EQ:999999999"}).status_code == 404
    health = demo_client.get("/api/v1/providers/health").json()
    assert health["sockets"]["limit"] == 5 and "cas" in health
