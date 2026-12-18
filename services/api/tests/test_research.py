import asyncio
import json
import math

import httpx
import pytest

from nexus.catalog import InstrumentCatalog
from nexus.config import Secret, load_settings
from nexus.contracts import Candle
from nexus.dhan.parse import parse_company, parse_technical
from nexus.dhan.ratelimit import DhanRateLimits
from nexus.dhan.rest import DhanRest
from nexus.providers import DhanLiveProvider
from nexus.research import period_return, realized_vol, screen_row, technical_snapshot

from .conftest import FIXED, NO_ENV

REL = "dhan:NSE_EQ:2885"


def candles(closes):
    return [Candle(t=86400 * i, o=c, h=c * 1.01, l=c * 0.99, c=c, v=1000) for i, c in enumerate(closes)]


def test_realized_vol_and_returns():
    closes = [100 * math.exp(0.01 * ((-1) ** i)) for i in range(30)]        # alternating +/-1% log moves
    rets = [math.log(closes[i] / closes[i - 1]) for i in range(10, 30)]
    mean = sum(rets) / 20
    expect = math.sqrt(sum((r - mean) ** 2 for r in rets) / 19) * math.sqrt(252)
    assert realized_vol(closes, 20) == pytest.approx(expect)
    assert realized_vol(closes[:10], 20) is None
    assert period_return([100, 110, 121], 2) == pytest.approx(21.0) and period_return([1], 5) is None


def test_technical_snapshot_states_on_uptrend():
    snap = technical_snapshot(candles([100 + i for i in range(260)]))
    v = snap["values"]
    assert snap["bars"] == 260 and v["sma_200"] is not None and v["close"] == 359
    assert v["rsi_14"] == 100.0 and v["dist_52w_high_pct"] == pytest.approx((359 / (359 * 1.01) - 1) * 100)
    assert "above 200-day SMA" in snap["states"] and "50-day SMA above 200-day SMA" in snap["states"]
    assert "RSI(14) at or above 70" in snap["states"]
    short = technical_snapshot(candles([100, 101, 102]))
    assert short["values"]["sma_20"] is None and short["values"]["rsi_14"] is None     # never fabricated
    assert screen_row(candles([100 + i for i in range(260)]))["above_sma_50"] is True


def test_parse_technical_and_company_payloads():
    observed = {"securityId": "2885", "timeframe": "D", "data": {"RSI": {"value": 62.453743, "action": "Neutral"}}}
    assert parse_technical(observed) == {"RSI": {"value": 62.453743, "action": "Neutral"}}
    documented = {"securityId": "14366", "data": {"CO": {"MARKET_CAP": "140520.6", "INDUSTRY": "Telecom - Cellular & Fixed line services",
                                                         "EPS": "-2.61", "FIFTY_TWO_WEEK_HIGH": "15.79"}}}
    co = parse_company(documented)["CO"]
    assert co["MARKET_CAP"] == 140520.6 and co["EPS"] == -2.61 and co["INDUSTRY"].startswith("Telecom")


def test_research_endpoints_demo(demo_client):
    t = demo_client.get("/api/v1/research/technicals", params={"key": REL}).json()
    assert t["local"]["bars"] >= 200 and t["provider"] is None and "LIVE mode" in t["provider_note"]
    assert t["basis"]["prov"]["status"] == "SIMULATED"
    co = demo_client.get("/api/v1/research/company", params={"key": REL}).json()
    assert co["available"] and co["prov"]["status"] == "SIMULATED" and "not company data" in co["prov"]["note"]
    shp = co["sections"]["SHP"]
    assert shp["PROMOTER_HOLDING"] + shp["FII_HOLDING"] + shp["DII_HOLDING"] + shp["PUBLIC_HOLDING"] == pytest.approx(100, abs=0.05)
    idx = demo_client.get("/api/v1/research/company", params={"key": "dhan:IDX_I:13"}).json()
    assert idx["available"] is False and idx["prov"]["status"] == "UNAVAILABLE"
    sc = demo_client.get("/api/v1/screener").json()
    assert sc["coverage"] == {"members": 50, "complete": 50} and {"rsi_14", "vol_20d"} <= set(sc["fields"])
    us = demo_client.get("/api/v1/screener", params={"universe": "US_CURATED"}).json()
    assert us["coverage"]["members"] == 10
    assert demo_client.get("/api/v1/screener", params={"universe": "ALL"}).status_code == 422


def test_screener_live_without_credentials_reports_zero_coverage(live_client_unconfigured):
    sc = live_client_unconfigured.get("/api/v1/screener").json()
    assert sc["coverage"]["complete"] == 0 and all(r["rsi_14"] is None and r["last"] is None for r in sc["rows"])


def test_live_technical_request_and_capability():
    seen = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(json.loads(req.content))
        return httpx.Response(200, json={"securityId": "2885", "timeframe": "D", "data": {"RSI": {"value": 61.2, "action": "Neutral"}}})

    settings = load_settings(environ={"NEXUS_MODE": "LIVE_READ_ONLY", "DHAN_CLIENT_ID": "1", "DHAN_ACCESS_TOKEN": "t",
                                      "NEXUS_DHAN_STREAM": "0"}, env_file=NO_ENV)
    rest = DhanRest(Secret("1"), Secret("t"), transport=httpx.MockTransport(handler), limits=DhanRateLimits(),
                    sleep=lambda s: asyncio.sleep(0))
    prov = DhanLiveProvider(settings, InstrumentCatalog.curated(), lambda: FIXED, rest=rest)
    vals, note = asyncio.run(prov.technical(REL))
    assert vals == {"RSI": {"value": 61.2, "action": "Neutral"}} and "daily" in note
    assert seen[0]["timeframe"] == "D" and seen[0]["instrument"] == "EQUITY" and "RSI_14" in seen[0]["indicators"]
    assert {c.id: c.state.value for c in prov.capabilities()}["technical"] == "verified"
    us_vals, us_note = asyncio.run(prov.technical("dhan:INX_EQ:10000025"))
    assert us_vals is None and "NSE equities and indices" in us_note and len(seen) == 1
