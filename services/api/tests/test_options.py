import asyncio
import json
import math
from datetime import date, datetime, timedelta, timezone

import httpx
import pytest

from nexus.catalog import InstrumentCatalog
from nexus.config import Secret, load_settings
from nexus.contracts import OptionRow, OptionSide, StrategyIn, StrategyLeg
from nexus.demo import _z
from nexus.dhan.parse import parse_expiry_list, parse_option_chain
from nexus.dhan.ratelimit import DhanRateLimits, OptionChainGate
from nexus.dhan.rest import DhanRest
from nexus.options import (INDEX_UNDERLYINGS, analyze_strategy, bs_greeks, bs_price, demo_rows, demo_strikes,
                           fallback_expiries, implied_vol, max_pain, pcr)
from nexus.providers import DemoProvider, DhanLiveProvider

from .conftest import FIXED, NO_ENV

NIFTY = "dhan:IDX_I:13"


def test_black_scholes_reference_values_and_parity():
    assert bs_price(100, 100, 1, 0.05, 0, 0.2, "C") == pytest.approx(10.4506, abs=1e-4)
    assert bs_price(100, 100, 1, 0.05, 0, 0.2, "P") == pytest.approx(5.5735, abs=1e-4)
    for k in (80, 100, 125):
        c, p = bs_price(105, k, 0.3, 0.06, 0.012, 0.25, "C"), bs_price(105, k, 0.3, 0.06, 0.012, 0.25, "P")
        assert c - p == pytest.approx(105 * math.exp(-0.012 * 0.3) - k * math.exp(-0.06 * 0.3), abs=1e-9)
    assert bs_price(100, 90, 0, 0.05, 0, 0.2, "C") == 10 and bs_price(100, 90, 0.5, 0.05, 0, 0, "P") == 0


@pytest.mark.parametrize("kind", ["C", "P"])
@pytest.mark.parametrize("k", [90.0, 100.0, 112.0])
def test_greeks_match_finite_differences(kind, k):
    s, t, r, q, v = 100.0, 0.25, 0.06, 0.012, 0.22
    g = bs_greeks(s, k, t, r, q, v, kind)
    p = lambda **kw: bs_price(kw.get("s", s), k, kw.get("t", t), r, q, kw.get("v", v), kind)  # noqa: E731
    h = 1e-3
    assert g.delta == pytest.approx((p(s=s + h) - p(s=s - h)) / (2 * h), rel=1e-5, abs=1e-7)
    assert g.gamma == pytest.approx((p(s=s + h) - 2 * p() + p(s=s - h)) / h ** 2, rel=1e-3, abs=1e-6)
    assert g.vega == pytest.approx((p(v=v + 1e-4) - p(v=v - 1e-4)) / 2e-4 / 100, rel=1e-5)
    assert g.theta == pytest.approx((p(t=t - 1e-5) - p(t=t + 1e-5)) / 2e-5 / 365, rel=1e-4, abs=1e-8)


def test_implied_vol_roundtrip_and_bounds():
    for kind in ("C", "P"):
        for k in (85, 100, 118):
            price = bs_price(100, k, 0.1, 0.06, 0.01, 0.31, kind)
            assert implied_vol(price, 100, k, 0.1, 0.06, 0.01, kind) == pytest.approx(0.31, abs=1e-6)
    assert implied_vol(9.0, 100, 90, 0.1, 0.0, 0.0, "C") is None     # below intrinsic -> no IV, no extrapolation
    assert implied_vol(101.0, 100, 90, 0.1, 0.0, 0.0, "C") is None   # above the spot bound
    assert implied_vol(5.0, 100, 100, 0.0, 0.0, 0.0, "C") is None    # expired


def strategy(legs, spot=100.0, lot=1):
    expiry = (FIXED + timedelta(days=30)).date().isoformat()
    req = StrategyIn(underlying_key=NIFTY, expiry=expiry, spot=spot, lot_size=lot, legs=[StrategyLeg(**lg) for lg in legs])
    return analyze_strategy(req, FIXED, rate=0.06, div_yield=0.0)


def test_long_call_payoff():
    out = strategy([{"kind": "C", "strike": 100, "lots": 1, "premium": 5, "iv": 0.2}])
    assert out.profit_unbounded and not out.loss_unbounded and out.max_loss == -5
    assert out.breakevens == [pytest.approx(105, abs=0.03)] and out.net_premium == 5


def test_bull_call_spread_is_bounded():
    out = strategy([{"kind": "C", "strike": 100, "lots": 1, "premium": 5},
                    {"kind": "C", "strike": 110, "lots": -1, "premium": 2}], lot=65)
    assert (out.max_profit, out.max_loss) == (7 * 65, -3 * 65)
    assert out.breakevens == [pytest.approx(103, abs=0.03)] and not out.profit_unbounded


def test_short_straddle_has_unbounded_loss_and_two_breakevens():
    out = strategy([{"kind": "C", "strike": 100, "lots": -1, "premium": 5},
                    {"kind": "P", "strike": 100, "lots": -1, "premium": 5}])
    assert out.loss_unbounded and out.max_profit == 10 and out.max_loss is None
    assert out.breakevens == [pytest.approx(90, abs=0.03), pytest.approx(110, abs=0.03)]
    i = min(range(len(out.grid)), key=lambda j: abs(out.grid[j] - 100))
    assert out.now_pnl[i] < out.expiry_pnl[i]                 # time value still owed before expiry


def side(oi, vol=0):
    return OptionSide(oi=oi, volume=vol)


def test_pcr_and_max_pain():
    rows = [OptionRow(strike=90, call=side(0, 10), put=side(300, 30)), OptionRow(strike=100, call=side(100, 20), put=side(100, 20)),
            OptionRow(strike=110, call=side(300, 30), put=side(0, 5))]
    p_oi, p_vol, c_tot, p_tot = pcr(rows)
    assert p_oi == 1.0 and p_vol == pytest.approx(55 / 60) and (c_tot, p_tot) == (400, 400)
    assert max_pain(rows) == 100
    assert max_pain([OptionRow(strike=100, call=side(None), put=side(None))]) is None


def test_fallback_calendar_matches_nse_rules():
    nifty = fallback_expiries(INDEX_UNDERLYINGS[NIFTY], FIXED)          # FIXED = Wed 2026-12-02
    assert nifty[0] == date(2026, 12, 8) and all(d.weekday() == 1 for d in nifty)
    assert date(2026, 12, 29) in nifty                                  # last Tuesday of December
    bank = fallback_expiries(INDEX_UNDERLYINGS["dhan:IDX_I:25"], FIXED)   # monthly only
    assert bank == [date(2026, 12, 29), date(2027, 1, 26), date(2027, 2, 23)]


def test_demo_chain_shape():
    spec = INDEX_UNDERLYINGS[NIFTY]
    strikes = demo_strikes(spec, 26010.0, 30)
    rows = demo_rows(spec, date(2026, 12, 8), 26010.0, 12.0, FIXED, strikes, 65, 0, _z)
    assert rows == demo_rows(spec, date(2026, 12, 8), 26010.0, 12.0, FIXED, strikes, 65, 0, _z)   # deterministic
    for r in rows:
        for s in (r.call, r.put):
            assert s.bid <= s.last <= s.ask and s.oi % 65 == 0 and s.last >= 0.05
    by_k = {r.strike: r for r in rows}
    assert by_k[25500].put.provider.iv > by_k[26000].put.provider.iv     # put skew
    above = sum(r.call.oi for r in rows if r.strike > 26010)
    below = sum(r.call.oi for r in rows if r.strike < 26010)
    assert above > below                                                   # call writing above spot
    assert sum(r.put.oi for r in rows if r.strike < 26010) > sum(r.put.oi for r in rows if r.strike > 26010)


def test_option_gate_spacing_and_unique_cap():
    t = [0.0]

    async def sleep(s):
        t[0] += s

    gate = OptionChainGate(per_key_s=3.2, max_unique=2, window_s=8.0, clock=lambda: t[0], sleep=sleep)

    async def run():
        stamps = []
        for key in [("A", "e1"), ("A", "e2"), ("A", "e1"), ("B", "e1"), ("C", "e1")]:
            await gate.acquire(key)
            stamps.append(round(t[0], 2))
        return stamps

    # A/e2 is a different key -> no wait; A/e1 repeats -> 3.2 s; B ok. C is a 3rd distinct underlying while A and B
    # are both inside the 8 s window; A's latest request (t=3.2) only leaves the window at 11.2.
    assert asyncio.run(run()) == [0.0, 0.0, 3.2, 3.2, 11.2]


DOC_CHAIN = {"data": {"last_price": 25812.4, "oc": {"25800.000000": {
    "ce": {"average_price": 138.6, "greeks": {"delta": 0.52, "theta": -14.8, "gamma": 0.0011, "vega": 12.6},
           "implied_volatility": 13.7, "last_price": 140.2, "oi": 6234500, "previous_close_price": 151.3,
           "previous_oi": 5987000, "previous_volume": 98234500, "security_id": 42528, "top_ask_price": 140.3,
           "top_ask_quantity": 750, "top_bid_price": 140.1, "top_bid_quantity": 1125, "volume": 112345000},
    "pe": {"average_price": 126.4, "greeks": {"delta": -0.48, "theta": -12.9, "gamma": 0.0011, "vega": 12.6},
           "implied_volatility": 13.9, "last_price": 124.8, "oi": 5876250, "previous_close_price": 118.2,
           "previous_oi": 5612000, "previous_volume": 87456000, "security_id": 42529, "top_ask_price": 124.9,
           "top_ask_quantity": 600, "top_bid_price": 124.7, "top_bid_quantity": 900, "volume": 104567000}}}},
    "status": "success"}


def test_parse_documented_option_chain_sample():
    spot, (row,) = parse_option_chain(DOC_CHAIN)
    assert spot == 25812.4 and row.strike == 25800
    assert row.call.provider.iv == pytest.approx(0.137) and row.call.provider.delta == 0.52
    assert row.call.oi_change == 6234500 - 5987000 and row.call.security_id == "42528"
    assert (row.put.bid, row.put.ask, row.put.bid_qty) == (124.7, 124.9, 900)
    assert parse_expiry_list({"data": ["2026-11-24", "2026-11-17", "bad"], "status": "success"}) == ["2026-11-17", "2026-11-24"]


def test_live_option_chain_uses_documented_payload():
    seen = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append((req.url.path, json.loads(req.content)))
        if req.url.path.endswith("/expirylist"):
            return httpx.Response(200, json={"data": ["2026-12-08", "2026-12-15"], "status": "success"})
        return httpx.Response(200, json=DOC_CHAIN)

    settings = load_settings(environ={"NEXUS_MODE": "LIVE_READ_ONLY", "DHAN_CLIENT_ID": "1100000001",
                                      "DHAN_ACCESS_TOKEN": "tok-secret", "NEXUS_DHAN_STREAM": "0"}, env_file=NO_ENV)
    rest = DhanRest(Secret("1100000001"), Secret("tok-secret"), transport=httpx.MockTransport(handler),
                    limits=DhanRateLimits(), sleep=lambda s: asyncio.sleep(0))
    prov = DhanLiveProvider(settings, InstrumentCatalog.curated(), lambda: FIXED, rest=rest)
    chain = asyncio.run(prov.option_chain(NIFTY, "2026-12-08", 5))
    assert seen[0] == ("/v2/optionchain", {"UnderlyingScrip": 13, "UnderlyingSeg": "IDX_I", "Expiry": "2026-12-08"})
    assert chain.spot == 25812.4 and chain.atm_strike == 25800 and chain.expiries == ["2026-12-08", "2026-12-15"]
    assert chain.rows[0].call.model.iv is not None and chain.prov.provider == "dhan"
    assert chain.assumptions.lot_size == 65 and "verify" in chain.assumptions.lot_size_source   # no master loaded


def test_demo_provider_chain_and_api(demo_client):
    und = demo_client.get("/api/v1/options/underlyings").json()
    assert [u["symbol"] for u in und] == ["NIFTY", "BANKNIFTY", "FINNIFTY", "SENSEX"]
    exps = demo_client.get("/api/v1/options/expiries", params={"key": NIFTY}).json()["expiries"]
    assert exps[0] == "2026-12-08"
    chain = demo_client.get("/api/v1/options/chain", params={"key": NIFTY, "expiry": exps[0], "strikes": 10}).json()
    assert len(chain["rows"]) == 21 and chain["prov"]["status"] == "SIMULATED" and chain["pcr_oi"] > 0
    assert chain["atm_strike"] == min((r["strike"] for r in chain["rows"]), key=lambda k: abs(k - chain["spot"]))
    assert demo_client.get("/api/v1/options/chain", params={"key": NIFTY, "expiry": "2030-01-01"}).status_code == 422
    assert demo_client.get("/api/v1/options/expiries", params={"key": "dhan:NSE_EQ:2885"}).status_code == 404
    body = {"underlying_key": NIFTY, "expiry": exps[0], "spot": chain["spot"], "lot_size": 65,
            "legs": [{"kind": "C", "strike": chain["atm_strike"], "lots": 1, "premium": 100.0, "iv": 0.13}]}
    out = demo_client.post("/api/v1/options/strategy", json=body).json()
    assert out["profit_unbounded"] and out["max_loss"] == -6500.0 and len(out["grid"]) == len(out["now_pnl"])
