"""Portfolio accounting, risk, quant lab and backtests (hand-checked numbers where possible)."""
import math
from datetime import date
from decimal import Decimal

import numpy as np
import pytest

from nexus.backtest import run, signals, simulate
from nexus.portfolio import PortfolioError, Txn, fifo, parse_funds, parse_holdings, twr, xirr
from nexus.quant import quant_report
from nexus.risk import Z, portfolio_risk, var_es

REL, TCS, INFY = "dhan:NSE_EQ:2885", "dhan:NSE_EQ:11536", "dhan:NSE_EQ:1594"
FIXED_NOW = __import__("datetime").datetime(2026, 12, 3, tzinfo=__import__("datetime").timezone.utc)


def t(i, d, kind, qty, price, fees="0", key="K", cur="INR"):
    return Txn(id=i, date=d, key=key, kind=kind, qty=Decimal(qty), price=Decimal(price), fees=Decimal(fees), currency=cur)


def test_fifo_realised_cost_and_oversell():
    p = fifo([t(1, "2025-01-01", "BUY", "10", "100", "10"), t(2, "2025-02-01", "BUY", "10", "120"),
              t(3, "2025-03-01", "SELL", "15", "130", "5"), t(4, "2025-04-01", "DIVIDEND", "0", "50", "1")])["K"]
    assert p["qty"] == 5 and p["cost"] == Decimal("600") and p["avg_cost"] == Decimal("120")
    assert p["realised"] == Decimal("335") and p["dividends"] == Decimal("49")     # 1945 - (10*101 + 5*120)
    with pytest.raises(PortfolioError):
        fifo([t(1, "2025-01-01", "BUY", "1", "10"), t(2, "2025-01-02", "SELL", "2", "10")])


def test_xirr_and_twr():
    assert xirr([(date(2025, 1, 1), -1000.0), (date(2026, 1, 1), 1100.0)]) == pytest.approx(0.10, abs=1e-6)
    assert xirr([(date(2025, 1, 1), 1000.0)]) is None
    closes = {"K": (["2025-01-01", "2025-01-02", "2025-01-03"], [100.0, 110.0, 121.0])}
    txns = [t(1, "2025-01-01", "BUY", "10", "100"), t(2, "2025-01-02", "BUY", "10", "110")]
    assert twr(txns, closes, {"INR": 1.0}, "2025-01-03") == pytest.approx(0.21)


def test_broker_parsers_tolerate_documented_shapes():
    h = parse_holdings([{"exchange": "NSE", "tradingSymbol": "HDFC", "securityId": "1333", "totalQty": 10, "availableQty": 9, "avgCostPrice": 2655.0}])
    assert h[0]["qty"] == 10 and h[0]["avg_cost"] == 2655.0 and h[0]["security_id"] == "1333"
    assert parse_funds({"availabelBalance": 98440.0, "sodLimit": 113642})["available"] == 98440.0   # docs' spelling


def test_broker_with_empty_demat_still_shows_funds_and_positions():
    import asyncio as aio

    from nexus.catalog import InstrumentCatalog
    from nexus.dhan.rest import DhanError, error_from_response
    from nexus.portfolio import broker_snapshot

    err = error_from_response(500, {"errorCode": "DH-1111", "errorMessage": "No holdings available"})
    assert type(err) is DhanError and not err.retryable                 # observed live: a 5xx that means "empty"

    class Rest:
        async def call(self, method, path):
            if path == "/holdings":
                raise err
            return [] if path == "/positions" else {"availabelBalance": 1234.5, "sodLimit": 1234.5}

    async def quotes(keys):
        return {}

    snap = aio.run(broker_snapshot(Rest(), True, False, InstrumentCatalog.curated(), quotes, FIXED_NOW))
    assert snap["status"] == "LIVE" and snap["holdings"] == [] and snap["funds"]["available"] == 1234.5
    assert "no holdings" in snap["note"]


def test_var_es_and_portfolio_risk():
    pnl = np.arange(-10, 90, dtype=float)                  # 100 outcomes
    v95, e95 = var_es(pnl, 95)
    assert v95 == pytest.approx(-np.percentile(pnl, 5)) and e95 >= v95
    rng = np.random.default_rng(1)
    dates = [f"2025-{1 + i // 28:02d}-{1 + i % 28:02d}" for i in range(200)]
    a = 100 * np.cumprod(1 + rng.normal(0, 0.01, 200))
    b = 50 * np.cumprod(1 + rng.normal(0, 0.02, 200))
    res = portfolio_risk({"A": 1000.0, "B": 500.0}, {"A": (dates, list(a)), "B": (dates, list(b))}, (dates, list(a)),
                         {"A": {"sector": "IT"}, "B": {"currency": "USD"}})
    r = np.column_stack([a[1:] / a[:-1] - 1, b[1:] / b[:-1] - 1])
    v = np.array([1000.0, 500.0])
    assert res["param_var_95"] == pytest.approx(Z[95] * math.sqrt(v @ np.cov(r, rowvar=False) @ v))
    assert sum(c["risk_share"] for c in res["contributions"]) == pytest.approx(1.0)
    assert res["beta"] is not None and res["max_drawdown_pct"] <= 0
    assert next(s for s in res["scenarios"] if s["name"].startswith("INR"))["pnl"] == pytest.approx(25.0)


def test_quant_finds_the_cointegrated_pair_after_fdr():
    rng = np.random.default_rng(7)
    n = 400
    dates = [str(i).zfill(4) for i in range(n)]
    x = np.cumsum(rng.normal(0, 0.01, n)) + 4
    y = 0.8 * x + 0.5 + rng.normal(0, 0.004, n)             # cointegrated with x
    z = np.cumsum(rng.normal(0, 0.01, n)) + 3               # independent walk
    res = quant_report({"X": (dates, list(np.exp(x))), "Y": (dates, list(np.exp(y))), "Z": (dates, list(np.exp(z)))},
                       {"X": "X", "Y": "Y", "Z": "Z"})
    top = res["pairs"][0]
    assert {top["a"], top["b"]} == {"X", "Y"} and top["significant"] and top["hedge_ratio"] == pytest.approx(1.25, rel=0.05)
    assert sum(p["explained"] for p in res["pca"]) <= 1.0 + 1e-9 and "betas" not in res
    assert all(p["p_adj"] >= p["p"] for p in res["pairs"])


def _bars(n, seed=3):
    rng = np.random.default_rng(seed)
    c = 100 * np.cumprod(1 + rng.normal(0.0004, 0.012, n))
    o = c * (1 + rng.normal(0, 0.003, n))
    return o, np.maximum(o, c) * 1.004, np.minimum(o, c) * 0.996, c


def test_backtest_has_no_lookahead_and_charges_costs():
    o, h, lo, c = _bars(600)
    dates = [f"d{i:04d}" for i in range(600)]
    base = run(dates, o, h, lo, c, "sma_cross", {"fast": 10, "slow": 50})
    k = 400
    c2, o2 = c.copy(), o.copy()
    c2[k + 1:] *= 1.5                                       # change the future only
    o2[k + 1:] *= 1.5
    moved = run(dates, o2, h, lo, c2, "sma_cross", {"fast": 10, "slow": 50})
    assert [e["value"] for e in base["equity"][:k + 1]] == pytest.approx([e["value"] for e in moved["equity"][:k + 1]])
    sig = signals("sma_cross", o, h, lo, c, {"fast": 10, "slow": 50})
    r, held = simulate(o, c, sig, 0.0)
    assert held[0] == 0 and np.array_equal(held[1:], sig[:-1])                       # trades at the next open
    cheap = run(dates, o, h, lo, c, "sma_cross", {"fast": 10, "slow": 50}, 0, 0)["metrics"]["total_return"]
    dear = run(dates, o, h, lo, c, "sma_cross", {"fast": 10, "slow": 50}, 50, 50)["metrics"]["total_return"]
    assert dear < cheap
    bh = run(dates, o, h, lo, c, "buy_hold", cost_bps=0, slippage_bps=0)
    assert bh["equity"][-1]["value"] == pytest.approx((c[1] / o[1]) * (c[-1] / c[1]))
    wf = run(dates, o, h, lo, c, "breakout", walk_forward=True)["walk_forward"]
    assert wf["folds"] and len(wf["equity"]) == 600 - 252


def test_stage3_api(demo_client):
    pid = demo_client.post("/api/v1/portfolios", json={"name": "Core"}).json()["id"]
    assert demo_client.post("/api/v1/portfolios", json={"name": "Core"}).status_code == 409
    base = f"/api/v1/portfolios/{pid}/transactions"
    for key, qty, px in ((REL, "10", "1300"), (TCS, "5", "3000"), ("dhan:INX_EQ:10000025", "3", "200")):
        assert demo_client.post(base, json={"date": "2026-06-01", "key": key, "kind": "BUY", "qty": qty, "price": px, "fees": "20"}).status_code == 201
    assert demo_client.post(base, json={"date": "2026-07-01", "key": REL, "kind": "SELL", "qty": "11", "price": "1400"}).status_code == 422
    sell = demo_client.post(base, json={"date": "2026-07-01", "key": REL, "kind": "SELL", "qty": "4", "price": "1400"}).json()["id"]
    first_buy = demo_client.get(f"/api/v1/portfolios/{pid}").json()["transactions"][0]["id"]
    assert demo_client.delete(f"{base}/{first_buy}").status_code == 409              # would orphan the sale
    s = demo_client.get(f"/api/v1/portfolios/{pid}").json()
    rel = next(p for p in s["positions"] if p["key"] == REL)
    assert rel["qty"] == "6" and Decimal(rel["realised"]) == Decimal("4") * Decimal("1400") - Decimal("4") * (Decimal("13020") / 10)
    assert s["fx"]["USDINR"] and s["value_base"] > 0 and s["xirr"] is not None and s["twr"] is not None
    assert demo_client.delete(f"{base}/{sell}").json()["deleted"]
    risk = demo_client.get(f"/api/v1/portfolios/{pid}/risk").json()
    assert risk["available"] and risk["hist_var_99"] >= risk["hist_var_95"] > 0 and risk["data"]["status"] == "SIMULATED"
    q = demo_client.get("/api/v1/quant", params={"keys": f"{REL},{TCS},{INFY}", "bench": "dhan:IDX_I:13"}).json()
    assert q["available"] and len(q["pairs"]) == 3 and q["benchmark"] == "NIFTY"
    bt = demo_client.post("/api/v1/backtest", json={"key": REL, "strategy": "rsi_reversion", "walk_forward": True}).json()
    assert bt["available"] and bt["metrics"]["max_drawdown"] <= 0 and "walk_forward" in bt and bt["data"]["status"] == "SIMULATED"
    br = demo_client.get("/api/v1/broker").json()
    assert br["status"] == "SIMULATED" and br["holdings"] and br["holdings"][0]["value"] > 0
