"""Read-only allowlist, error mapping, retries, parsing and rate limiting - no network."""
import asyncio
import json
from datetime import datetime, timezone

import httpx
import pytest

from nexus.catalog import InstrumentCatalog
from nexus.config import Secret, load_settings
from nexus.contracts import CapabilityState, DataStatus
from nexus.dhan.endpoints import ReadOnlyViolation, classify
from nexus.dhan.parse import parse_candles, parse_movers, parse_news, parse_quotes
from nexus.dhan.ratelimit import DailyCounter, DhanRateLimits, QuotaExceeded, SlidingWindowLimiter
from nexus.dhan.rest import DhanAuthError, DhanRateLimited, DhanRest, DhanUnavailable, error_from_response
from nexus.providers import DhanLiveProvider

from .conftest import FIXED, NO_ENV

NOW = datetime(2026, 11, 13, 10, 30, tzinfo=timezone.utc)
# Payloads below are the documented samples from docs/reference/dhan-api-docs.md.
QUOTE_SAMPLE = {"data": {"NSE_EQ": {"14366": {
    "average_price": 12.95, "last_price": 12.97, "last_quantity": 500, "last_trade_time": "13/11/2026 15:29:59",
    "net_change": 0.09, "volume": 312450000, "oi": 0,
    "ohlc": {"open": 12.88, "high": 13.05, "low": 12.84, "close": 12.88}}}}, "status": "success"}
NEWS_SAMPLE = {"data": {"latestNews": [{"newsObject": {"overallSentiment": "NEUTRAL", "title": "<headline>",
                                                       "text": "<summary>"}, "category": "COMPANIES",
                                        "publishDate": "2026-11-13 10:42:00", "nseScripCode": 14366,
                                        "displaySymbol": "IDEA"}]}}


@pytest.mark.parametrize("method, path", [
    ("POST", "/orders"), ("PUT", "/orders/112111182198"), ("DELETE", "/orders/112111182198"),
    ("POST", "/orders/slicing"), ("POST", "/super/orders"), ("DELETE", "/super/orders/1/TARGET_LEG"),
    ("POST", "/alerts/orders"), ("POST", "/alerts/multi/orders"), ("DELETE", "/positions"),
    ("POST", "/positions/convert"), ("POST", "/killswitch?killSwitchStatus=ACTIVATE"), ("POST", "/pnlExit"),
    ("DELETE", "/pnlExit"), ("GET", "/edis/tpin"), ("POST", "/edis/bulkform"), ("GET", "/RenewToken"),
    ("POST", "/ip/setIP"), ("PUT", "/ip/modifyIP"), ("POST", "/globalstocks/orders"), ("POST", "/forever/orders"),
    ("POST", "/margincalculator"),
])
def test_state_changing_endpoints_are_refused(method, path):
    with pytest.raises(ReadOnlyViolation):
        classify(method, path)


@pytest.mark.parametrize("method, path, cat", [
    ("POST", "/marketfeed/quote", "quote"), ("GET", "/profile", "non_trading"), ("POST", "/charts/intraday", "data"),
    ("POST", "/data/newsheadline", "data"), ("POST", "/optionchain", "option_chain"),
    ("GET", "/trades/2026-11-01/2026-11-13/0", "non_trading"), ("GET", "/orders/112111182198", "non_trading"),
    ("GET", "/ledger?from-date=2026-11-01&to-date=2026-11-13", "non_trading"),
])
def test_read_only_endpoints_are_allowed(method, path, cat):
    assert classify(method, path).category == cat


class Recorder:
    def __init__(self, responses):
        self.responses, self.requests = list(responses), []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        status, body, headers = self.responses.pop(0)
        return httpx.Response(status, json=body, headers=headers or {})


def make_rest(responses, **kw):
    rec = Recorder(responses)
    rest = DhanRest(Secret("1100000001"), Secret("tok-secret"), transport=httpx.MockTransport(rec),
                    limits=DhanRateLimits(), sleep=lambda s: asyncio.sleep(0), **kw)
    return rest, rec


def test_violation_raised_before_any_io():
    rest, rec = make_rest([])
    with pytest.raises(ReadOnlyViolation):
        asyncio.run(rest.call("POST", "/orders", {"quantity": 1}))
    assert rec.requests == []


def test_quote_call_sends_auth_headers_and_parses():
    rest, rec = make_rest([(200, QUOTE_SAMPLE, None)])
    payload = asyncio.run(rest.market_quote("quote", {"NSE_EQ": [14366]}))
    req = rec.requests[0]
    assert req.headers["access-token"] == "tok-secret" and req.headers["client-id"] == "1100000001"
    assert json.loads(req.content) == {"NSE_EQ": [14366]}
    cat = InstrumentCatalog.curated()
    (q,) = parse_quotes(payload, cat, NOW, {"IN": False})
    assert q.key == "dhan:NSE_EQ:14366" and q.last == 12.97 and q.prev_close == 12.88
    assert q.change == pytest.approx(0.09) and q.change_pct == pytest.approx(0.09 / 12.88 * 100)
    assert q.prov.status is DataStatus.CLOSED
    assert q.prov.exchange_ts == datetime(2026, 11, 13, 9, 59, 59, tzinfo=timezone.utc)


def test_auth_error_is_not_retried():
    rest, rec = make_rest([(401, {"errorType": "Invalid_Authentication", "errorCode": "DH-901",
                                  "errorMessage": "Client ID or user generated access token is invalid or expired."}, None)])
    with pytest.raises(DhanAuthError):
        asyncio.run(rest.profile())
    assert len(rec.requests) == 1


def test_rate_limit_retry_then_success():
    rest, rec = make_rest([(429, {"data": {"805": "Too many requests."}}, {"Retry-After": "0.01"}),
                           (200, {"dhanClientId": "x"}, None)])
    assert asyncio.run(rest.profile()) == {"dhanClientId": "x"}
    assert len(rec.requests) == 2


def test_server_errors_retry_with_bound():
    rest, rec = make_rest([(500, {"errorCode": "DH-908", "errorMessage": "x"}, None)] * 3, max_retries=2)
    with pytest.raises(DhanUnavailable):
        asyncio.run(rest.profile())
    assert len(rec.requests) == 3


def test_error_mapping_and_message_redaction():
    err = error_from_response(429, {"data": {"805": "Too many requests"}})
    assert isinstance(err, DhanRateLimited) and err.code == "805"
    err = error_from_response(400, {"errorCode": "DH-905", "errorMessage": "bad token=abc.def.ghi"})
    assert "abc.def.ghi" not in str(err)
    assert error_from_response(200, {"data": {"NSE_EQ": {}}}) is None


def test_parse_candles_daily_dates_and_malformed_bars():
    daily = parse_candles({"open": [12.7, 1], "high": [12.92, 0.5], "low": [12.62, 0.4], "close": [12.81, 1],
                           "volume": [288140000, 1], "timestamp": [1794249000, 1794335400]}, daily=True)
    assert len(daily) == 1                                   # second bar has high < open -> dropped
    assert datetime.fromtimestamp(daily[0].t, timezone.utc).isoformat() == "2026-11-10T00:00:00+00:00"
    intra = parse_candles({"open": [12.88], "high": [12.95], "low": [12.86], "close": [12.93],
                           "volume": [1], "timestamp": [1794541500]}, daily=False)
    assert intra[0].t == 1794541500                          # 09:15 IST stays a real UTC epoch


def test_parse_news_and_movers():
    (n,) = parse_news(NEWS_SAMPLE, InstrumentCatalog.curated(), NOW)
    assert n.sentiment == "neutral" and n.instrument_keys == ["dhan:NSE_EQ:14366"]
    assert n.published_at == datetime(2026, 11, 13, 5, 12, tzinfo=timezone.utc) and not n.simulated
    (m,) = parse_movers({"data": [{"securityId": "2885", "exchangeSegment": "NSE_EQ", "tradingSymbol": "RELIANCE",
                                   "displayName": "Reliance Industries", "ltp": 1452.6, "changePercent": 2.72,
                                   "volume": 12456780}]}, InstrumentCatalog.curated(), NOW, DataStatus.LIVE)
    assert m.key == "dhan:NSE_EQ:2885" and m.change_pct == 2.72


def test_sliding_window_limiter_with_fake_clock():
    t = [0.0]

    async def fake_sleep(s):
        t[0] += s

    lim = SlidingWindowLimiter(2, 1.0, clock=lambda: t[0], sleep=fake_sleep)

    async def run():
        stamps = []
        for _ in range(5):
            await lim.acquire()
            stamps.append(round(t[0], 2))
        return stamps

    assert asyncio.run(run()) == [0.0, 0.0, 1.0, 1.0, 2.0]


def test_daily_counter_resets_on_ist_day():
    now = [datetime(2026, 12, 2, 18, 0, tzinfo=timezone.utc)]   # 23:30 IST
    c = DailyCounter(2, now=lambda: now[0])
    c.take(); c.take()
    with pytest.raises(QuotaExceeded):
        c.take()
    now[0] = datetime(2026, 12, 2, 18, 31, tzinfo=timezone.utc)   # 00:01 IST next day
    c.take()
    assert c.count == 1


def live_provider(responses):
    settings = load_settings(environ={"NEXUS_MODE": "LIVE_READ_ONLY", "DHAN_CLIENT_ID": "1100000001",
                                      "DHAN_ACCESS_TOKEN": "tok-secret", "NEXUS_DHAN_STREAM": "0"}, env_file=NO_ENV)
    rest, rec = make_rest(responses)
    return DhanLiveProvider(settings, InstrumentCatalog.curated(), lambda: FIXED, rest=rest), rec


def test_live_provider_quotes_mark_capability_verified():
    sample = {"data": {"NSE_EQ": {"2885": {"last_price": 1400.0, "ohlc": {"open": 1390, "high": 1405, "low": 1385,
                                                                          "close": 1380}, "volume": 10}}}}
    prov, rec = live_provider([(200, sample, None)])
    (q,) = asyncio.run(prov.quotes(["dhan:NSE_EQ:2885"]))
    assert q.last == 1400.0 and q.prov.status is DataStatus.LIVE   # FIXED is inside the IN session
    assert {c.id: c.state for c in prov.capabilities()}["quotes"] is CapabilityState.VERIFIED


def test_live_quotes_split_into_paced_requests_of_at_most_1000():
    t = [0.0]

    async def fake_sleep(s):                    # virtual time: the limiter's waits advance the clock
        t[0] += s

    bodies = []

    def handler(request):
        bodies.append(json.loads(request.content))
        if len(bodies) == 2:                    # second batch rejected (non-retryable): only its keys degrade
            return httpx.Response(400, json={"errorCode": "DH-905", "errorMessage": "bad input"})
        one = {"data": {"NSE_EQ": {"2885": {"last_price": 1400.0, "volume": 10,
                                            "ohlc": {"open": 1390, "high": 1405, "low": 1385, "close": 1380}}}}}
        return httpx.Response(200, json=one if len(bodies) == 1 else {"data": {}})

    settings = load_settings(environ={"NEXUS_MODE": "LIVE_READ_ONLY", "DHAN_CLIENT_ID": "1100000001",
                                      "DHAN_ACCESS_TOKEN": "tok-secret", "NEXUS_DHAN_STREAM": "0"}, env_file=NO_ENV)
    rest = DhanRest(Secret("1100000001"), Secret("tok-secret"), transport=httpx.MockTransport(handler),
                    limits=DhanRateLimits(clock=lambda: t[0], sleep=fake_sleep), sleep=fake_sleep)
    prov = DhanLiveProvider(settings, InstrumentCatalog.curated(), lambda: FIXED, rest=rest)
    keys = ["dhan:NSE_EQ:2885"] + [f"dhan:NSE_EQ:{900000 + i}" for i in range(1499)] + [f"dhan:BSE_EQ:{i}" for i in range(1, 1001)]
    out = {q.key: q for q in asyncio.run(prov.quotes(keys))}
    sizes = [sum(len(v) for v in b.values()) for b in bodies]
    assert sizes == [1000, 1000, 500] and t[0] >= 2 * 1.1 - 1e-9          # 2,500 instruments -> 3 paced requests
    assert out["dhan:NSE_EQ:2885"].last == 1400.0                              # batch 1 succeeded
    second = [k for seg, ids in bodies[1].items() for k in (f"dhan:{seg}:{i}" for i in ids)]
    assert all(out[k].prov.status is DataStatus.UNAVAILABLE for k in second)   # batch 2 failed, honestly marked


def test_after_close_quote_takes_prev_close_from_the_previous_daily_bar():
    # Shape observed live on 2026-12-03 at 02:07 IST: ohlc.close == last_price and net_change == 0.
    from nexus.sessions import IST
    after_close = {"data": {"NSE_EQ": {"2885": {"last_price": 100.0, "net_change": 0, "volume": 5,
                                                "last_trade_time": "02/12/2026 18:26:38",
                                                "ohlc": {"open": 96, "high": 101, "low": 95, "close": 100.0}}}}}
    (q,) = parse_quotes(after_close, InstrumentCatalog.curated(), NOW, {"IN": False})
    assert q.prev_close is None and q.change_pct is None                     # never today's close as "previous"
    days = [datetime(2026, 11, 30, tzinfo=IST), datetime(2026, 12, 1, tzinfo=IST), datetime(2026, 12, 2, tzinfo=IST)]
    hist = {"open": [90, 94, 96], "high": [91, 96, 101], "low": [89, 93, 95], "close": [90.0, 95.0, 100.0],
            "volume": [1, 1, 1], "timestamp": [int(d.timestamp()) for d in days]}
    prov, rec = live_provider([(200, after_close, None)] + [(200, hist, None)] * 3)
    (q,) = asyncio.run(prov.quotes(["dhan:NSE_EQ:2885"]))
    assert q.prev_close == 95.0 and q.change_pct == pytest.approx(100 / 95 * 100 - 100)


def test_live_provider_stops_calling_after_auth_failure():
    prov, rec = live_provider([(401, {"errorCode": "DH-901", "errorMessage": "expired"}, None)])
    (q,) = asyncio.run(prov.quotes(["dhan:NSE_EQ:2885"]))
    assert q.prov.status is DataStatus.UNAVAILABLE and prov.auth_failed
    (q2,) = asyncio.run(prov.quotes(["dhan:NSE_EQ:2885"]))
    assert len(rec.requests) == 1 and "re-authenticate" in (q2.prov.note or "")
    assert {c.id: c.state for c in prov.capabilities()}["quotes"] is CapabilityState.UNAUTHORIZED


def test_live_provider_never_invents_uncovered_data():
    prov, rec = live_provider([])
    (us,) = asyncio.run(prov.quotes(["dhan:INX_EQ:10000025"]))
    assert us.prov.status is DataStatus.UNAVAILABLE and us.last is None
    assert all(m.value is None and m.prov.status is DataStatus.UNAVAILABLE for m in asyncio.run(prov.macro()))
    assert rec.requests == []


def test_quotes_serve_cache_and_refresh_behind_in_one_batched_call():
    """Panels get a cached quote at once (true observed_at kept); one background call refreshes every
    recently requested key; brand-new keys piggy-back stale ones on the same request."""
    bodies = []
    lim_t = [0.0]

    async def fake_sleep(s):
        lim_t[0] += s
        await asyncio.sleep(0)

    def handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content)
        bodies.append(body)
        data = {seg: {str(i): {"last_price": 100.0 + len(bodies), "net_change": 1.0, "volume": 5,
                               "ohlc": {"open": 99, "high": 102, "low": 98, "close": 99}} for i in ids} for seg, ids in body.items()}
        return httpx.Response(200, json={"data": data, "status": "success"})

    settings = load_settings(environ={"NEXUS_MODE": "LIVE_READ_ONLY", "DHAN_CLIENT_ID": "1100000001",
                                      "DHAN_ACCESS_TOKEN": "tok-secret", "NEXUS_DHAN_STREAM": "0"}, env_file=NO_ENV)
    rest = DhanRest(Secret("1100000001"), Secret("tok-secret"), transport=httpx.MockTransport(handler),
                    limits=DhanRateLimits(clock=lambda: lim_t[0], sleep=fake_sleep), sleep=fake_sleep)
    prov = DhanLiveProvider(settings, InstrumentCatalog.curated(), lambda: FIXED, rest=rest)
    A, B = "dhan:NSE_EQ:2885", "dhan:NSE_EQ:11536"

    def age(secs: float) -> None:                          # make every cached quote older (no clock patching)
        prov._quote_cache = {k: (t - secs, q) for k, (t, q) in prov._quote_cache.items()}

    async def run():
        (q1,) = await prov.quotes([A])
        assert len(bodies) == 1 and q1.last == 101.0
        age(prov._quote_ttl() + 5)                         # stale but servable
        (q2,) = await prov.quotes([A])
        assert q2.last == 101.0 and len(bodies) == 1       # answered from cache, no wait
        await prov._refresh_task                           # background refresh runs
        assert len(bodies) == 2 and (await prov.quotes([A]))[0].last == 102.0
        age(prov._quote_ttl() + 5)
        await prov.quotes([B])                             # new key blocks; stale A rides along
        assert len(bodies) == 3 and sorted(bodies[-1]["NSE_EQ"]) == [2885, 11536]
        age(prov.QUOTE_SERVE_MAX_S + 1)                    # too old to serve: fetched before answering
        (q4,) = await prov.quotes([A])
        assert len(bodies) == 4 and q4.last == 104.0
    asyncio.run(run())


def test_invalid_token_message_is_an_auth_error():
    # Live 2026-12-03: an invalidated token is answered with 400 DH-906 "Invalid Token" (errorType Order_Error)
    err = error_from_response(400, {"errorType": "Order_Error", "errorCode": "DH-906", "errorMessage": "Invalid Token"})
    assert isinstance(err, DhanAuthError)
