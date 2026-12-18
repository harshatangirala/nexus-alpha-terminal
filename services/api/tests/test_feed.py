"""Binary decoders (fixtures built from the documented layouts) and the reconnecting feed client."""
import asyncio
import json

import pytest
from websockets.asyncio.server import serve

from nexus.config import Secret
from nexus.dhan.codec import decode_global, decode_india, encode_global, encode_india
from nexus.dhan.feed import DhanIndiaFeed, subscription_messages


def test_india_packet_sizes_match_docs():
    assert len(encode_india("ticker", "NSE_EQ", 2885, ltp=1.0, ltt=1)) == 16
    assert len(encode_india("quote", "NSE_EQ", 2885, ltp=1.0, ltt=1)) == 50
    assert len(encode_india("oi", "NSE_FNO", 1, oi=5)) == 12
    assert len(encode_india("prev_close", "NSE_EQ", 1, prev_close=1.0)) == 16
    assert len(encode_india("full", "NSE_FNO", 1, ltp=1.0, ltt=1)) == 162
    assert len(encode_india("disconnect", "NSE_EQ", 0, reason=807)) == 10


def test_india_roundtrip_concatenated_message():
    depth = [(100 + i, 200 + i, 3, 4, 99.5 - i, 100.5 + i) for i in range(5)]
    msg = (encode_india("ticker", "NSE_EQ", 2885, ltp=1452.6, ltt=1794541500)
           + encode_india("quote", "IDX_I", 13, ltp=26150.4, ltq=75, ltt=1794541501, volume=123456789,
                          total_buy_qty=10, total_sell_qty=20, open=26000.0, close=25980.0, high=26200.0, low=25950.0)
           + encode_india("full", "NSE_FNO", 42528, ltp=140.2, ltt=1794541502, oi=6234500, depth=depth))
    t, q, f = decode_india(msg)
    assert (t.kind, t.segment, t.security_id, t.fields["ltt"]) == ("ticker", "NSE_EQ", 2885, 1794541500)
    assert t.fields["ltp"] == pytest.approx(1452.6, rel=1e-6)
    assert (q.kind, q.segment, q.fields["ltq"], q.fields["volume"]) == ("quote", "IDX_I", 75, 123456789)
    assert q.fields["close"] == pytest.approx(25980.0)
    assert f.kind == "full" and f.fields["oi"] == 6234500 and f.fields["depth"][4]["ask"] == pytest.approx(104.5)


def test_india_truncated_unknown_and_disconnect():
    good = encode_india("ticker", "NSE_EQ", 1, ltp=1.0, ltt=1)
    *_, last = decode_india(good + good[:10])
    assert last.kind == "truncated"
    unknown = bytes([99]) + (12).to_bytes(2, "little") + bytes([1]) + (7).to_bytes(4, "little") + b"\0" * 4
    kinds = [p.kind for p in decode_india(unknown + good)]
    assert kinds == ["unknown", "ticker"]                       # skipped by its declared length
    (d,) = decode_india(encode_india("disconnect", "NSE_EQ", 0, reason=807))
    assert d.kind == "disconnect" and d.fields["reason"] == 807


def test_global_roundtrip_and_guards():
    msg = (encode_global("trade", 10008660, ltp=21.39, volume=33064007, ltt=1466625591, lut=1782158394)
           + encode_global("prev_close", 10008660, prev_close=21.36)
           + encode_global("circuit", 10008660, upper=27.77, lower=14.95)
           + encode_global("week52", 10008660, high=58.15, low=10.30)
           + encode_global("ohlc", 10008660, open=21.0, close=21.39, high=21.5, low=20.9)
           + encode_global("market_status", 0, market_type="REG", status=1))
    pk = decode_global(msg)
    assert [p.kind for p in pk] == ["trade", "prev_close", "circuit", "week52", "ohlc", "market_status"]
    assert pk[0].segment == "INX_EQ" and pk[0].fields["volume"] == 33064007
    assert pk[2].fields["upper"] == pytest.approx(27.77, rel=1e-6)
    assert pk[4].fields["close"] == pytest.approx(21.39, rel=1e-6)
    zero = bytes([14]) + (1).to_bytes(4, "little") * 2 + bytes([0, 99])      # MsgLength 0 + unknown code
    assert [p.kind for p in decode_global(zero)] == ["unknown"]               # no infinite loop
    (e,) = decode_global(encode_global("error", 0, reason=807))
    assert e.kind == "error" and e.fields["reason"] == 807


def test_subscription_batches_of_100():
    msgs = [json.loads(m) for m in subscription_messages([("NSE_EQ", str(i)) for i in range(250)], 17)]
    assert [m["InstrumentCount"] for m in msgs] == [100, 100, 50]
    assert msgs[0]["RequestCode"] == 17 and msgs[0]["InstrumentList"][0] == {"ExchangeSegment": "NSE_EQ", "SecurityId": "0"}


def test_feed_resubscribes_after_reconnect_and_stops_on_auth_disconnect():
    received: list[list[dict]] = []
    packets = []

    async def handler(ws):
        msgs = []
        try:
            while True:
                msgs.append(json.loads(await asyncio.wait_for(ws.recv(), timeout=0.3)))
        except asyncio.TimeoutError:
            pass
        received.append(msgs)
        if len(received) == 1:
            await ws.send(encode_india("ticker", "NSE_EQ", 2885, ltp=1400.5, ltt=1))
            await asyncio.sleep(0.05)
            await ws.close()                                     # forces a reconnect
        else:
            await ws.send(encode_india("disconnect", "NSE_EQ", 0, reason=807))
            await asyncio.sleep(0.2)

    async def scenario():
        async with serve(handler, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            feed = DhanIndiaFeed(Secret("1100000001"), Secret("tok-secret-value"), packets.extend,
                                 url=f"ws://127.0.0.1:{port}", sleep=lambda s: asyncio.sleep(0.01))
            await feed.subscribe([("NSE_EQ", str(i)) for i in range(250)], "quote")
            await asyncio.wait_for(feed.run(asyncio.Event()), timeout=10)
            return feed

    feed = asyncio.run(scenario())
    assert len(received) == 2
    for msgs in received:                                      # full resubscription on every connect
        assert [m["InstrumentCount"] for m in msgs] == [100, 100, 50] and {m["RequestCode"] for m in msgs} == {17}
    assert any(p.kind == "ticker" and p.security_id == 2885 for p in packets)
    assert feed.state == "stopped" and "807" in feed.stopped_reason and feed.connects == 2


def test_feed_errors_never_contain_the_token():
    class Boom:
        def __init__(self, url, **kw):
            raise OSError(f"handshake failed for {url}")

    async def scenario():
        stop = asyncio.Event()
        feed = DhanIndiaFeed(Secret("1100000001"), Secret("tok-secret-value"), lambda p: None, connect=Boom,
                             sleep=lambda s: (stop.set(), asyncio.sleep(0))[1])
        await asyncio.wait_for(feed.run(stop), timeout=5)
        return feed

    feed = asyncio.run(scenario())
    assert feed.last_error and "tok-secret-value" not in feed.last_error and "1100000001" not in feed.last_error
