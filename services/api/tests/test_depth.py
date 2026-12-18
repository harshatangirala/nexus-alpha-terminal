import asyncio
import json
from datetime import timedelta

import pytest
from websockets.asyncio.server import serve

from nexus.catalog import InstrumentCatalog
from nexus.config import Secret, load_settings
from nexus.demo import DemoMarket, _z
from nexus.depth import DepthService
from nexus.dhan.codec import decode_depth, encode_depth
from nexus.dhan.feed import DhanDepthFeed
from nexus.microstructure import book_metrics, demo_book, slippage, walk

from .conftest import FIXED, NO_ENV

REL = "dhan:NSE_EQ:2885"
BIDS = [(100.0, 10, 1), (99.9, 20, 2), (99.8, 25, 3)]
ASKS = [(100.1, 30, 3), (100.2, 40, 4), (100.3, 50, 5)]


def test_depth_codec_roundtrip_stacked_20_level():
    msg = (encode_depth("bid", "NSE_EQ", 2885, BIDS) + encode_depth("ask", "NSE_EQ", 2885, ASKS)
           + encode_depth("bid", "NSE_FNO", 42528, [(140.1, 750, 3)]))
    assert len(encode_depth("bid", "NSE_EQ", 1, BIDS)) == 332                  # 12 + 20 x 16, as documented
    b, a, b2 = decode_depth(msg, 20)
    assert (b.kind, b.segment, b.security_id) == ("depth_bid", "NSE_EQ", 2885)
    assert b.fields["levels"] == BIDS                                         # zero-qty padding rows dropped
    assert a.kind == "depth_ask" and a.fields["levels"] == ASKS
    assert b2.segment == "NSE_FNO" and b2.fields["levels"] == [(140.1, 750, 3)]


def test_depth_codec_200_rows_truncation_and_disconnect():
    levels = [(1000.0 - i * 0.05, 100 + i, 1) for i in range(200)]
    (pkt,) = decode_depth(encode_depth("ask", "NSE_EQ", 1333, levels, depth=200), 200)
    assert len(pkt.fields["levels"]) == 200 and pkt.fields["levels"][-1][1] == 299
    full = encode_depth("bid", "NSE_EQ", 1, BIDS)
    *_, last = decode_depth(full + full[:20], 20)
    assert last.kind == "truncated"
    (d,) = decode_depth(encode_depth("bid", "NSE_EQ", 0, [], reason=807), 20)
    assert d.kind == "disconnect" and d.fields["reason"] == 807


def test_depth_feed_request_formats_and_caps():
    f20 = DhanDepthFeed(Secret("c"), Secret("t"), lambda p: None, depth=20)
    msgs = [json.loads(m) for m in f20._messages([("NSE_EQ", str(i)) for i in range(60)], "depth", True)]
    assert [m["InstrumentCount"] for m in msgs] == [50, 10] and msgs[0]["RequestCode"] == 23
    assert json.loads(f20._messages([("NSE_EQ", "1")], "depth", False)[0])["RequestCode"] == 25
    assert f20._full_url().startswith("wss://depth-api-feed.dhan.co/twentydepth?token=")
    f200 = DhanDepthFeed(Secret("c"), Secret("t"), lambda p: None, depth=200)
    assert json.loads(f200._messages([("NSE_EQ", "1333")], "depth", True)[0]) == \
        {"RequestCode": 23, "ExchangeSegment": "NSE_EQ", "SecurityId": "1333"}
    asyncio.run(f200.subscribe([("NSE_EQ", "1333")], "depth"))
    with pytest.raises(ValueError):
        asyncio.run(f200.subscribe([("NSE_EQ", "2885")], "depth"))          # 1 instrument per 200-level socket
    with pytest.raises(ValueError):
        DhanDepthFeed(Secret("c"), Secret("t"), lambda p: None, depth=5)


def test_200_level_feed_against_local_server():
    got, seen = [], []

    async def handler(ws):
        seen.append(json.loads(await ws.recv()))
        await ws.send(encode_depth("bid", "NSE_EQ", 1333, BIDS, depth=200) + encode_depth("ask", "NSE_EQ", 1333, ASKS, depth=200))
        await ws.send(encode_depth("bid", "NSE_EQ", 0, [], reason=807))
        await asyncio.sleep(0.2)

    async def scenario():
        async with serve(handler, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            feed = DhanDepthFeed(Secret("c"), Secret("t"), got.extend, depth=200, url=f"ws://127.0.0.1:{port}",
                                 sleep=lambda s: asyncio.sleep(0.01))
            await feed.subscribe([("NSE_EQ", "1333")], "depth")
            await asyncio.wait_for(feed.run(asyncio.Event()), timeout=10)
            return feed

    feed = asyncio.run(scenario())
    assert seen == [{"RequestCode": 23, "ExchangeSegment": "NSE_EQ", "SecurityId": "1333"}]
    assert [p.kind for p in got][:2] == ["depth_bid", "depth_ask"] and feed.state == "stopped"


def test_book_metrics_hand_computed():
    m = book_metrics(BIDS, ASKS)
    assert m["spread"] == pytest.approx(0.1) and m["mid"] == pytest.approx(100.05)
    assert m["microprice"] == pytest.approx((100.1 * 10 + 100.0 * 30) / 40)   # leans to the thin (bid) side
    assert m["imbalance"]["1"] == pytest.approx(-0.5)
    assert m["imbalance"]["all"] == pytest.approx((55 - 120) / 175)
    assert m["spread_bps"] == pytest.approx(0.1 / 100.05 * 1e4)
    assert book_metrics([], ASKS)["mid"] is None


def test_walk_and_slippage():
    w = walk(ASKS, 35)
    assert w["vwap"] == pytest.approx((30 * 100.1 + 5 * 100.2) / 35) and w["levels_used"] == 2 and w["unfilled"] == 0
    s = slippage(BIDS, ASKS, "buy", 35)
    assert s["slippage_bps"] == pytest.approx((w["vwap"] - 100.05) / 100.05 * 1e4)
    sell = slippage(BIDS, ASKS, "sell", 15)
    assert sell["slippage_bps"] > 0 and sell["vwap"] == pytest.approx((10 * 100 + 5 * 99.9) / 15)
    big = slippage(BIDS, ASKS, "buy", 1000)
    assert big["unfilled"] == 1000 - 120 and big["filled"] == 120
    with pytest.raises(ValueError):
        slippage(BIDS, ASKS, "buy", 0)


def test_demo_book_shape():
    bids, asks = demo_book(1363.43, 0.1, 20, 3000, _z, REL, 1)
    assert bids == demo_book(1363.43, 0.1, 20, 3000, _z, REL, 1)[0]
    assert bids[0][0] <= 1363.43 < asks[0][0] and len(bids) == len(asks) == 20
    assert [p for p, *_ in bids] == sorted((p for p, *_ in bids), reverse=True)
    assert [p for p, *_ in asks] == sorted(p for p, *_ in asks)
    assert round(asks[0][0] - bids[0][0], 4) in (0.1, 0.2)


class FakeFeed:
    created: list["FakeFeed"] = []

    def __init__(self, cid, tok, on_packets, depth):
        self.depth, self.on, self.subs = depth, on_packets, {}
        FakeFeed.created.append(self)

    async def run(self, stop):
        await stop.wait()

    def subscriptions(self):
        return dict(self.subs)

    async def subscribe(self, items, mode):
        if self.depth == 200 and len(set(self.subs) | set(items)) > 1:
            raise ValueError("cap")
        self.subs.update({i: mode for i in items})

    async def unsubscribe(self, items):
        for i in items:
            self.subs.pop(i, None)

    def status(self):
        return {"subs": len(self.subs)}


def test_live_depth_service_interest_and_packets():
    FakeFeed.created = []
    settings = load_settings(environ={"NEXUS_MODE": "LIVE_READ_ONLY", "DHAN_CLIENT_ID": "1", "DHAN_ACCESS_TOKEN": "t"}, env_file=NO_ENV)
    now = [FIXED]
    svc = DepthService(InstrumentCatalog.curated(), lambda: now[0], settings=settings, feed_factory=FakeFeed)

    async def scenario():
        first = svc.snapshot(REL, 20)
        assert first.prov.status.value == "UNAVAILABLE" and "waiting" in first.prov.note
        svc.snapshot("dhan:NSE_EQ:1333", 200)
        await svc.maintain()
        f20 = next(f for f in FakeFeed.created if f.depth == 20)
        assert set(f20.subs) == {("NSE_EQ", "2885")} and list(svc.feeds200) == ["dhan:NSE_EQ:1333"]
        f20.on(decode_depth(encode_depth("bid", "NSE_EQ", 2885, BIDS) + encode_depth("ask", "NSE_EQ", 2885, ASKS), 20))
        snap = svc.snapshot(REL, 20)
        assert snap.prov.status.value == "LIVE" and snap.metrics["best_bid"] == 100.0 and len(snap.asks) == 3
        now[0] = FIXED + timedelta(seconds=30)
        assert svc.snapshot(REL, 20).prov.status.value == "STALE"
        assert sorted(svc.budget.held()) == ["depth-20", "depth-200:dhan:NSE_EQ:1333"]
        svc.interest.clear()                                               # nobody watching any more
        await svc.maintain()
        assert svc.feed20 is None and svc.feeds200 == {} and svc.budget.held() == []   # sockets given back
        await svc.stop()

    asyncio.run(scenario())


def test_depth_api_demo(demo_client):
    snap = demo_client.get("/api/v1/depth", params={"key": REL, "depth": 20}).json()
    assert snap["prov"]["status"] == "SIMULATED" and len(snap["bids"]) == 20 and snap["metrics"]["spread"] > 0
    deep = demo_client.get("/api/v1/depth", params={"key": REL, "depth": 200}).json()
    assert len(deep["asks"]) == 200
    idx = demo_client.get("/api/v1/depth", params={"key": "dhan:IDX_I:13", "depth": 20}).json()
    assert idx["prov"]["status"] == "UNAVAILABLE" and idx["bids"] == []
    s = demo_client.get("/api/v1/depth/slippage", params={"key": REL, "side": "buy", "qty": 5000}).json()
    assert s["available"] and s["filled"] == 5000 and s["slippage_bps"] > 0
    assert demo_client.get("/api/v1/depth", params={"key": REL, "depth": 50}).status_code == 422
