"""Master AI paper fund: formulas (Hull), charges, ledger identities, sizing and risk guards, agents, the end-to-end loop."""
from __future__ import annotations

import ast
import asyncio
import json
import math
from datetime import date, datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from nexus import fees_in
from nexus.masterai import cio, ml, quantlib as Q, risk as R
from nexus.masterai.agents import (ColabModel, LegSpec, PairsFut, Proposal, ScanCtx, VrpCondor, opt_inst, opt_ref, read_signals,
                                   build_agents)
from nexus.masterai.book import Book
from nexus.masterai.costs import breakdown, fill_price, future_margin, short_option_margin
from nexus.masterai.history import HistoryStore
from nexus.masterai.llm import parse_directive
from nexus.masterai.rag import build_index
from nexus.tangirala.board import Row
from nexus.tangirala.derivs import FutContract, Underlying, expiry_ts

PKG = Path(__file__).resolve().parents[1] / "nexus" / "masterai"


# ------------------------------------------------------------------ isolation
def test_masterai_cannot_reach_a_broker():
    """No module in the fund imports the Dhan client, the dhanhq SDK or an HTTP library."""
    banned = ("nexus.dhan", "dhanhq", "httpx", "requests", "urllib", "aiohttp", "websockets")
    for f in PKG.glob("*.py"):
        tree = ast.parse(f.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                names = [("nexus." + mod.lstrip(".")) if node.level else mod]
                if node.level == 2 and mod.startswith("dhan"):
                    names.append("nexus.dhan")
            else:
                continue
            for n in names:
                assert not any(n == b or n.startswith(b + ".") for b in banned), f"{f.name} imports {n}"
        assert "place_order" not in f.read_text(encoding="utf-8")


# ------------------------------------------------------------------ charges and fills
@pytest.mark.parametrize("seg", ["delivery", "intraday", "futures", "options"])
@pytest.mark.parametrize("side", ["buy", "sell"])
@pytest.mark.parametrize("qty,px", [(1, 2500.0), (75, 123.45), (550, 1834.2), (1800, 4.05), (10, 99999.0)])
def test_breakdown_total_matches_fees_in(seg, side, qty, px):
    b = breakdown(side, qty, px, seg)
    assert b["total"] == pytest.approx(fees_in.fees(side, qty, px, seg), abs=0.011)
    parts = sum(b[k] for k in ("brokerage", "stt", "stamp", "exchange", "sebi", "ipft", "dp", "gst"))
    assert parts == pytest.approx(b["total"], abs=0.011)


def test_options_charges_like_a_contract_note():
    b = breakdown("sell", 75, 100.0, "options")              # 1 NIFTY lot sold at Rs 100 premium
    assert b["brokerage"] == 20.0 and b["stt"] == round(7500 * 0.0015) and b["stamp"] == 0.0
    assert b["gst"] == pytest.approx(round((20 + b["exchange"] + b["sebi"] + b["ipft"]) * 0.18, 2))


def test_fill_price_never_better_than_reference():
    for prod in ("MIS", "CNC", "FUT", "OPT"):
        assert fill_price(100.0, "buy", prod) >= 100.0
        assert fill_price(100.0, "sell", prod) <= 100.0
    assert fill_price(100.0, "buy", "OPT", bid=99.5, ask=100.5) == 100.5
    assert fill_price(100.0, "sell", "OPT", bid=99.5, ask=100.5) == 99.5
    assert fill_price(100.0, "buy", "OPT", bid=99.5, ask=140.0) > 100.0       # insane ask ignored
    assert fill_price(0.1, "sell", "OPT") >= 0.05


def test_margins():
    assert future_margin(1_000_000, True) == pytest.approx(120_000)
    assert future_margin(1_000_000, False, atr_pct=2.0) == pytest.approx(180_000)
    assert future_margin(1_000_000, False, atr_pct=8.0) == pytest.approx(320_000)
    m_atm = short_option_margin("CE", 25000, 25000, 75, True)
    m_otm = short_option_margin("CE", 25000, 26000, 75, True)
    assert m_otm < m_atm and m_otm >= 75 * (0.5 * 0.12 * 25000 + 0.02 * 25000) - 1e-6


# ------------------------------------------------------------------ quant library (Hull)
def test_cost_of_carry():
    assert Q.fair_futures(100, 0.05, 0.0, 1.0) == pytest.approx(100 * math.exp(0.05))
    assert Q.implied_carry(Q.fair_futures(100, 0.07, 0.01, 0.25), 100, 0.25) == pytest.approx(0.06)
    assert Q.implied_carry(0, 100, 1) is None


def test_min_variance_hedge_recovers_ratio():
    rng = np.random.default_rng(0)
    df = rng.normal(0, 0.01, 2000)
    ds = 0.8 * df + rng.normal(0, 0.004, 2000)
    h = Q.min_variance_hedge(ds, df)
    assert h["h"] == pytest.approx(0.8, abs=0.02)
    assert 0.0 < h["effectiveness"] < 1.0 and h["effectiveness"] == pytest.approx(h["rho"] ** 2)


def test_beta_hedge_hull_example():
    # Hull 3.5 style: portfolio 5,050,000, beta 1.5, index futures 1,010 x 250 -> 30 contracts to short
    assert Q.beta_hedge_contracts(1.5, 5_050_000, 1010, 250) == pytest.approx(30.0)
    assert Q.beta_hedge_contracts(1.5, 5_050_000, 1010, 250, target_beta=0.75) == pytest.approx(15.0)
    assert Q.hedge_contracts(0.78, 2_000_000, 42_000) == pytest.approx(37.142857, rel=1e-6)


def test_beta_ols_and_blume():
    rng = np.random.default_rng(1)
    rm = rng.normal(0, 0.01, 500)
    ri = 1.3 * rm + rng.normal(0, 0.005, 500)
    b, a, r2 = Q.beta_ols(ri, rm)
    assert b == pytest.approx(1.3, abs=0.06) and 0 < r2 < 1
    assert Q.blume(1.3) == pytest.approx(0.67 * 1.3 + 0.33)


def test_ewma_matches_recursion():
    u = np.array([0.01, -0.02, 0.015, 0.0, -0.01] * 10)
    s2 = float(np.mean(u[:20] ** 2))
    for x in u[20:]:
        s2 = 0.94 * s2 + 0.06 * x * x
    assert Q.ewma_variance(u) == pytest.approx(s2)
    c = Q.ewma_cov(np.c_[u, 2 * u])
    assert c[1, 1] == pytest.approx(4 * c[0, 0]) and c[0, 1] == pytest.approx(2 * c[0, 0])


def test_garch_fit_and_term_structure():
    rng = np.random.default_rng(3)
    w, a, b = 2e-6, 0.08, 0.90
    n, v = 2500, 2e-6 / (1 - 0.98)
    u = np.empty(n)
    for i in range(n):
        u[i] = rng.normal() * math.sqrt(v)
        v = w + a * u[i] ** 2 + b * v
    fit = Q.garch11_fit(u)
    assert fit["alpha"] == pytest.approx(a, abs=0.04) and fit["beta"] == pytest.approx(b, abs=0.05)
    assert fit["persistence"] < 1
    short, long_ = Q.garch_term_vol(fit, 0.01), Q.garch_term_vol(fit, 10_000)
    assert short == pytest.approx(math.sqrt(fit["v_next"] * 252), rel=1e-3)
    assert long_ == pytest.approx(math.sqrt(fit["vl"] * 252), rel=0.02)


def test_var_es_historical_and_normal():
    pnl = np.arange(-250, 250, dtype=float)              # 500 scenarios; losses 250..1
    var, es = Q.var_es_hist(pnl, 0.99)
    assert var == 246.0 and es == pytest.approx(np.mean([250, 249, 248, 247, 246]))
    v, e = Q.var_es_normal(1000.0, 0.99)
    assert v == pytest.approx(2326.35, abs=0.1) and e == pytest.approx(2665.2, abs=0.5)


def test_kupiec():
    assert not Q.kupiec_pof(5, 500, 0.99)["reject"]
    assert Q.kupiec_pof(15, 500, 0.99)["reject"]
    assert Q.kupiec_pof(0, 500, 0.99)["lr"] > 0


def test_kelly_and_expected_r():
    assert Q.kelly(0.6, 1.0) == pytest.approx(0.2)
    assert Q.kelly(0.4, 2.0) == pytest.approx(0.1)
    assert Q.expected_r(0.5, 1.0) == 0.0 and Q.expected_r(0.3, 2.0) == pytest.approx(-0.1)


def test_engle_granger_finds_cointegration():
    rng = np.random.default_rng(5)
    x = np.cumsum(rng.normal(0, 0.01, 400)) + 5
    e = np.zeros(400)
    for i in range(1, 400):
        e[i] = 0.8 * e[i - 1] + rng.normal(0, 0.005)
    y = 0.2 + 1.5 * x + e
    eg = Q.engle_granger(y, x)
    assert eg["b"] == pytest.approx(1.5, abs=0.05) and eg["adf_p"] < 0.01
    assert eg["half_life"] == pytest.approx(-math.log(2) / math.log(0.8), rel=0.4)
    walk = np.cumsum(rng.normal(0, 0.01, 400))
    assert Q.engle_granger(walk + 5, x)["adf_p"] > 0.05


def test_iron_condor_payoff_and_max_loss():
    legs = [{"right": "CE", "strike": 105, "side": -1, "units": 1}, {"right": "PE", "strike": 95, "side": -1, "units": 1},
            {"right": "CE", "strike": 110, "side": 1, "units": 1}, {"right": "PE", "strike": 90, "side": 1, "units": 1}]
    assert Q.payoff_at_expiry(legs, 100) == 0
    assert Q.payoff_at_expiry(legs, 120) == -5 and Q.payoff_at_expiry(legs, 80) == -5
    assert Q.structure_max_loss(legs, 1.5) == pytest.approx(3.5)
    assert Q.structure_max_loss([{"right": "CE", "strike": 100, "side": -1, "units": 1}], 2.0) is None


def test_prob_between_sums_to_one():
    p_in = Q.prob_between(100, 90, 110, 0.1, 0.2)
    p_lo = 1 - Q.prob_between(100, 90, 1e9, 0.1, 0.2)
    p_hi = Q.prob_between(100, 110, 1e9, 0.1, 0.2)
    assert p_in + p_lo + p_hi == pytest.approx(1.0, abs=1e-9)


# ------------------------------------------------------------------ ledger
EQ = {"key": "dhan:NSE_EQ:1", "sym": "AAA", "kind": "EQ", "product": "CNC", "lot": 1, "und": "AAA", "index": False, "spot_key": "dhan:NSE_EQ:1"}
MIS = {**EQ, "product": "MIS"}
FUT = {"key": "dhan:NSE_FNO:9", "sym": "AAA DEC FUT", "kind": "FUT", "product": "FUT", "lot": 500, "und": "AAA",
       "expiry": "2026-12-29", "index": False, "spot_key": "dhan:NSE_EQ:1"}
CE = {"key": "dhan:NSE_FNO:77", "sym": "NIFTY 22DEC 26000 CE", "kind": "CE", "product": "OPT", "lot": 75, "und": "NIFTY",
      "expiry": "2026-12-22", "strike": 26000.0, "index": True, "spot_key": "dhan:IDX_I:13"}


def _identity(b: Book) -> None:
    assert b.nav() == pytest.approx(b.corpus + b.gross_pnl() - b.charges_total)
    gross = sum(lg.realized + lg.unrealized() for t in b.trades.values() for lg in t.legs.values())
    gross += sum((r["gross"] or 0) for r in b.closed_trades())
    assert b.nav() == pytest.approx(b.corpus + gross - b.charges_total, abs=0.05)


def test_book_cnc_round_trip(tmp_path):
    b = Book(tmp_path / "m.db", clock=lambda: 1000.0)
    t = b.new_trade("X", "AAA", "EQ_CNC", 1)
    b.fill(t, EQ, "buy", 100, 500.0, 500.0)
    assert b.cash == pytest.approx(5_000_000 - 50_000 - t.charges())
    _identity(b)
    t.legs[EQ["key"]].mark = 510.0
    assert b.nav() == pytest.approx(5_000_000 + 1000 - t.charges())
    b.fill(t, EQ, "sell", 100, 510.0, 510.0)
    assert t.gross() == pytest.approx(1000.0) and t.net() == pytest.approx(1000.0 - t.charges())
    b.finish(t, "target")
    _identity(b)
    assert b.nav() == pytest.approx(5_000_000 + 1000 - b.charges_total)


def test_book_futures_short_and_partial_cover(tmp_path):
    b = Book(tmp_path / "m.db", clock=lambda: 1000.0)
    t = b.new_trade("X", "AAA", "FUT", -1)
    b.fill(t, FUT, "sell", 1000, 200.0, 200.0)
    assert b.cash == pytest.approx(5_000_000 - t.charges())           # no cash moves on a futures entry
    lg = t.legs[FUT["key"]]
    lg.mark = 190.0
    assert lg.unrealized() == pytest.approx(10_000)
    b.fill(t, FUT, "buy", 500, 190.0, 190.0)
    assert lg.qty == -500 and lg.realized == pytest.approx(5000) and lg.avg == 200.0
    _identity(b)
    b.fill(t, FUT, "buy", 800, 185.0, 185.0)                           # cover and flip long 300
    assert lg.qty == 300 and lg.avg == 185.0 and lg.realized == pytest.approx(5000 + 7500)
    _identity(b)


def test_book_short_option_credit_and_buyback(tmp_path):
    b = Book(tmp_path / "m.db", clock=lambda: 1000.0)
    t = b.new_trade("VRP", "NIFTY", "SHORT_CALL", -1)
    b.fill(t, CE, "sell", 75, 100.0, 100.0)
    lg = t.legs[CE["key"]]
    assert b.cash == pytest.approx(5_000_000 + 7500 - t.charges())
    assert lg.value() == pytest.approx(-7500)                           # a liability at its mark
    _identity(b)
    lg.mark = 40.0
    assert b.nav() == pytest.approx(5_000_000 + 4500 - t.charges())
    b.fill(t, CE, "buy", 75, 40.0, 40.0)
    assert lg.realized == pytest.approx(4500) and lg.qty == 0
    b.finish(t, "take profit")
    _identity(b)


def test_book_persists_and_reloads(tmp_path):
    b = Book(tmp_path / "m.db", clock=lambda: 1000.0)
    t = b.new_trade("X", "AAA", "EQ_MIS", 1, thesis="t", plan={"stop": 90})
    b.fill(t, MIS, "buy", 10, 100.0, 100.0)
    b2 = Book(tmp_path / "m.db", clock=lambda: 1000.0)
    assert b2.cash == pytest.approx(b.cash) and b2.charges_total == pytest.approx(b.charges_total)
    t2 = b2.trades[t.id]
    assert t2.plan == {"stop": 90} and t2.legs[MIS["key"]].qty == 10
    assert b2.nav() == pytest.approx(b.nav())
    assert len(b2.fills(10)) == 1 and b2.fills(10)[0]["chg"]["total"] == pytest.approx(t.charges())


def test_finish_requires_flat(tmp_path):
    b = Book(tmp_path / "m.db", clock=lambda: 1000.0)
    t = b.new_trade("X", "AAA", "EQ_MIS", 1)
    b.fill(t, MIS, "buy", 10, 100.0, 100.0)
    with pytest.raises(ValueError):
        b.finish(t, "x")
    with pytest.raises(ValueError):
        b.fill(t, MIS, "sell", 0, 100.0, 100.0)


# ------------------------------------------------------------------ CIO
def test_cio_rejects_negative_edge_after_exploration():
    s = cio.size(5_000_000, 0.3, 1.0, 1000.0, 1.0, 1.0, live_n=30, max_n=100)
    assert s["n"] == 0 and "negative expected value" in s["reason"]
    e = cio.size(5_000_000, 0.3, 1.0, 1000.0, 1.0, 1.0, live_n=3, max_n=100)
    assert e["explore"] and e["n"] == 5                                 # 0.1% of NAV / 1000 per unit


def test_cio_probation_caps_unproven_agents():
    # positive claimed edge, no live record: exploration size, not Kelly
    e = cio.size(5_000_000, 0.7, 2.0, 1000.0, 2.0, 1.0, live_n=0, max_n=10**6)
    assert e["explore"] and e["risk_frac"] == pytest.approx(cio.EXPLORE_RISK) and e["n"] == 5
    # strong backtest prior: the larger probation size, still well under the Kelly cap
    s = cio.size(5_000_000, 0.7, 2.0, 1000.0, 2.0, 1.0, live_n=10, max_n=10**6, p_edge=0.95)
    assert s["explore"] and s["risk_frac"] == pytest.approx(cio.PROBATION_RISK) and s["n"] == 12
    # drawdown scaling still applies on probation
    h = cio.size(5_000_000, 0.7, 2.0, 1000.0, 2.0, 0.5, live_n=10, max_n=10**6, p_edge=0.95)
    assert h["risk_frac"] == pytest.approx(cio.PROBATION_RISK * 0.5)
    # graduated: full quarter-Kelly up to the cap
    g = cio.size(5_000_000, 0.7, 2.0, 1000.0, 2.0, 1.0, live_n=cio.EXPLORE_N, max_n=10**6)
    assert not g["explore"] and g["risk_frac"] == cio.MAX_RISK


def test_cio_quarter_kelly_and_cap():
    s = cio.size(5_000_000, 0.55, 1.5, 1000.0, 1.0, 1.0, live_n=50, max_n=10**6)
    k = Q.kelly(0.55, 1.5)
    assert s["risk_frac"] == pytest.approx(min(cio.MAX_RISK, 0.25 * k))
    assert s["n"] == int(5_000_000 * s["risk_frac"] / 1000)
    big = cio.size(5_000_000, 0.9, 3.0, 1000.0, 2.0, 1.0, live_n=50, max_n=10**6)
    assert big["risk_frac"] == cio.MAX_RISK
    lot = cio.size(5_000_000, 0.55, 1.5, 1_000_000.0, 1.0, 1.0, live_n=50, max_n=10)
    assert lot["n"] == 0 and "more than" in lot["reason"]
    assert cio.drawdown_scale(90, 100) == 0.5 and cio.drawdown_scale(99, 100) == 1.0 and cio.drawdown_scale(80, 100) == 0.25


def test_cio_posterior_caps_backtest_weight():
    lab = {"n": 1000, "win_rate": 0.7, "rs": [0.5] * 1000}
    p = cio.agent_posterior([], lab)
    assert p["lab_weight"] == pytest.approx(0.03)
    assert p["p_post"] == pytest.approx((1 + 21) / (2 + 30))
    live = [{"net": -1, "r": -1.0}] * 40
    assert cio.agent_posterior(live, lab)["p_post"] < 0.35
    assert cio.blend_p(0.8, 0.5, None) == pytest.approx(0.65)


# ------------------------------------------------------------------ meta-label model
def test_auc_matches_bruteforce():
    rng = np.random.default_rng(2)
    y = (rng.random(200) < 0.4).astype(float)
    s = rng.random(200) + 0.3 * y
    pos, neg = s[y == 1], s[y == 0]
    brute = np.mean([(p > n) + 0.5 * (p == n) for p in pos for n in neg])
    assert ml.auc(y, s) == pytest.approx(brute)


def test_meta_label_learns_signal_and_gates_on_skill():
    rng = np.random.default_rng(4)
    rows = []
    for i in range(1500):
        up = rng.random() < 0.5
        win = rng.random() < (0.62 if up else 0.38)
        rows.append({"t": i, "family": "momentum", "side": 1, "features": {"mkt_up": 1.0 if up else 0.0}, "win": win})
    card = ml.train(rows)
    assert card["enabled"] and card["auc"] > 0.55 and card["coef"]["mkt_up"] > 0.3
    assert ml.score(card, "momentum", 1, {"mkt_up": 1.0}, None, None) > ml.score(card, "momentum", 1, {"mkt_up": 0.0}, None, None)
    noise = [{"t": i, "family": "trend", "side": 1, "features": {}, "win": bool(rng.random() < 0.5)} for i in range(600)]
    c2 = ml.train(noise)
    assert not c2["enabled"] and ml.score(c2, "trend", 1, {}, None, None) is None
    assert not ml.train(noise[:50])["enabled"]


# ------------------------------------------------------------------ retrieval, LLM directive
def test_rag_finds_relevant_cards_and_journal():
    idx = build_index([a.meta() for a in build_agents()],
                      [{"agent": "VRP_CONDOR", "sym": "NIFTY", "tags": "condor stop", "text": "condor stopped out on a gap down", "outcome": -9000}])
    top = idx.search("delta hedging rebalancing band")[0]
    assert top["title"] == "Delta hedging"
    j = idx.search("condor gap", kind="journal")
    assert j and j[0]["agent"] == "VRP_CONDOR"
    assert idx.search("garch volatility forecast")[0]["kind"] in ("card", "agent")


def test_llm_directive_only_reduces_risk():
    ids = {"ORB", "VRP_CONDOR"}
    d = parse_directive('memo\n```json\n{"risk_multiplier": 3, "pause_agents": ["ORB", "rm -rf"], "reason": "x"}\n```', ids)
    assert d["risk_multiplier"] == 1.0 and d["pause_agents"] == ["ORB"] and d["parsed"]
    assert parse_directive('```json\n{"risk_multiplier": 0.1}\n```', ids)["risk_multiplier"] == 0.25
    assert parse_directive("no json here", ids)["parsed"] is False


# ------------------------------------------------------------------ risk
def _legs_for_risk():
    exp_ts = 1_800_000_000.0 + 7 * 86400
    call = {"inst": {**CE, "exp_ts": exp_ts}, "qty": -75, "mark": 100.0, "iv": 0.15}
    fut = {"inst": {**FUT, "und": "NIFTY", "index": True}, "qty": 75, "mark": 26000.0, "basis_ratio": 1.0}
    return call, fut


def test_scenario_and_greeks():
    call, fut = _legs_for_risk()
    now = 1_800_000_000.0
    spots = {"NIFTY": 26000.0}
    q_of = lambda x: 0.0  # noqa: E731
    assert R.scenario_pnl([fut], spots, {"NIFTY": 0.01}, 0.0, now, 0.06, q_of) == pytest.approx(75 * 260)
    assert R.scenario_pnl([call], spots, {"NIFTY": 0.03}, 0.0, now, 0.06, q_of) < 0           # short call loses on a rally
    assert R.scenario_pnl([call], spots, {}, 0.5, now, 0.06, q_of) < 0                        # and on a vol spike
    g = R.greeks([call, fut], spots, now, 0.06, q_of)["NIFTY"]
    assert g["vega_inr"] < 0 and g["theta_inr"] > 0 and g["gamma_inr"] < 0
    assert -75 < g["delta_units"] < 75


def test_portfolio_var_methods_agree_roughly():
    rng = np.random.default_rng(9)
    closes = {"NIFTY": 20000 * np.exp(np.cumsum(rng.normal(0, 0.01, 600)))}
    _call, fut = _legs_for_risk()
    v = R.portfolio_var([fut], {"NIFTY": 26000.0}, closes, None, 1_800_000_000.0, 0.06, lambda x: 0.0, 5_000_000)
    h, n = v["hist"]["var99"], v["normal"]["var99"]
    assert 0.5 * n < h < 1.8 * n and v["mc"]["var99"] == pytest.approx(n, rel=0.25)


def test_var_backtest_counts_breaches():
    days = [(f"d{i}", 100.0, 120.0, -150.0 if i % 10 == 0 else 10.0, 1e6) for i in range(100)]
    res = R.var_backtest(days)
    assert res["exceptions"] == 10 and res["reject"]


# ------------------------------------------------------------------ agents
def test_signal_file_is_validated(tmp_path):
    p = tmp_path / "s.json"
    p.write_text(json.dumps({"generated_at": "2026-12-15T10:00:00+00:00", "model": "m", "horizon_days": 99,
                             "oos": {"auc": 0.55, "n": 1000},
                             "signals": [{"sym": "RELIANCE", "p_up": 0.6}, {"sym": "__import__('os')", "p_up": 0.9},
                                         {"sym": "TCS", "p_up": 1.7}]}), encoding="utf-8")
    s = read_signals(p, datetime(2026, 12, 16, tzinfo=timezone.utc).timestamp())
    assert [x["sym"] for x in s["signals"]] == ["RELIANCE"] and s["horizon_days"] == 20 and s["oos_auc"] == 0.55
    p.write_text("not json", encoding="utf-8")
    assert read_signals(p, 0) is None



def test_signal_file_drops_illiquid_names(tmp_path):
    p = tmp_path / "s.json"
    p.write_text(json.dumps({"generated_at": "2026-12-15T10:00:00+00:00", "model": "m", "oos": {"auc": 0.55, "n": 10},
                             "signals": [{"sym": "RELIANCE", "p_up": 0.6, "liquid": True, "fno": True},
                                         {"sym": "TINYCO", "p_up": 0.9, "liquid": False},
                                         {"sym": "TCS", "p_up": 0.58}]}), encoding="utf-8")
    s = read_signals(p, datetime(2026, 12, 16, tzinfo=timezone.utc).timestamp())
    assert [x["sym"] for x in s["signals"]] == ["RELIANCE", "TCS"]


def test_colab_agent_ranks_only_tradeable_names():
    """The long-data model scores ~925 stocks; ctx.stocks holds only F&O names. Eleven higher-ranked non-F&O names must
    not crowd out the F&O one (the old code took the top 10 first and then dropped them all)."""
    now = datetime(2026, 12, 16, 4, 35, tzinfo=timezone.utc).timestamp()
    rel = {"key": "dhan:NSE_EQ:2885", "sym": "RELIANCE", "last": 1280.0, "ctx": {"atr_pct": 1.5}}
    ctx = _scanctx(now, {}, {}, {}, stocks={rel["key"]: rel})
    ctx.signals = {"age_days": 1.4, "oos_auc": 0.56, "oos_n": 50000, "payoff": 1.1, "horizon_days": 5, "model": "m",
                   "signals": [{"sym": f"SMALL{i}", "p_up": 0.80 - i / 100, "exp_ret": None} for i in range(11)]
                              + [{"sym": "RELIANCE", "p_up": 0.60, "exp_ret": 0.004}]}
    props = ColabModel().scan(ctx)
    assert [p.sym for p in props] == ["RELIANCE"] and props[0].p_raw == 0.60

def test_opt_ref_prefers_trades_and_sane_quotes():
    assert opt_ref({"ltp": 10.0, "vol": 5, "bid": 9.9, "ask": 10.1}) == (10.0, 9.9, 10.1)
    assert opt_ref({"ltp": 10.0, "vol": 0, "bid": 9.0, "ask": 11.0}) == (10.0, 9.0, 11.0)
    assert opt_ref({"ltp": 10.0, "vol": 0, "bid": 1.0, "ask": 11.0}) == (None, None, None)
    u = {"sym": "NIFTY", "exch": "NSE", "lot": 75, "kind": "I", "spot_key": "dhan:IDX_I:13"}
    i = opt_inst(u, "2026-12-22", 26000.0, "CE", "4567")
    assert i["key"] == "dhan:NSE_FNO:4567" and i["sym"] == "NIFTY 22DEC 26000 CE" and i["index"]


def test_pairs_z_score():
    pr = {"a": 0.1, "b": 1.2, "mu": 0.0, "sd": 0.02}
    py = math.exp(0.1 + 1.2 * math.log(100) + 0.04)
    assert PairsFut.z(pr, py, 100) == pytest.approx(2.0)


def _chain(spot: float, iv: float, now: float, exp: str):
    T = (expiry_ts(exp) - now) / (365 * 86400)
    rows = []
    for k in np.arange(spot - 2000, spot + 2001, 50):
        sides = []
        for kind in ("C", "P"):
            px = Q.bs_price(spot, k, T, 0.06, 0.0, iv, kind)
            if px < 0.5:
                sides.append(None)
                continue
            d = {"ltp": round(px, 2), "chg": 0, "iv": iv * 100, "oi": 1000, "oic": 0, "vol": 100, "bid": round(px - 0.2, 2),
                 "ask": round(px + 0.2, 2), "delta": None, "gamma": None, "theta": None, "vega": None,
                 "sid": f"{int(k)}{kind}", "pc": px, "bq": 75, "aq": 75}
            sides.append([d[x] for x in ("ltp", "chg", "iv", "oi", "oic", "vol", "bid", "ask", "delta", "gamma", "theta", "vega", "sid", "pc", "bq", "aq")])
        rows.append([float(k), sides[0], sides[1]])
    return {"ts": now, "sum": {"spot": spot, "atm_iv": iv * 100}, "rows": rows}


def _scanctx(now, unds, chains, vol, idx=None, stocks=None):
    return ScanCtx(now=now, minute=10 * 60 + 5, today=0, today_t=0, session=True, stocks=stocks or {}, unds=unds,
                   idx=idx or {}, chains=chains, hist=HistoryStore(Path("."), None), vol=vol, regime={"market_up": True},
                   r=0.06, held={}, traded_today=set(), month_start=False, signals=None, params={"q_index": 0.0})


def test_vrp_condor_needs_rich_iv_and_builds_defined_risk():
    now = datetime(2026, 12, 15, 4, 35, tzinfo=timezone.utc).timestamp()            # Tue 10:05 IST
    exp = "2026-12-22"
    u = {"sym": "NIFTY", "kind": "I", "spot_key": "dhan:IDX_I:13", "lot": 75, "exch": "NSE", "futs": [], "expiries": [exp]}
    fit = {"alpha": 0.08, "beta": 0.9, "vl": (0.12 ** 2) / 252, "v_next": (0.11 ** 2) / 252}
    idx = {"dhan:IDX_I:13": {"last": 26000.0, "ts": now}}
    ctx = _scanctx(now, {"NIFTY": u}, {("NIFTY", exp): _chain(26000, 0.16, now, exp)}, {"NIFTY": {"garch": fit}}, idx)
    props = VrpCondor().scan(ctx)
    assert len(props) == 1
    p = props[0]
    ks = {(lg.inst["kind"], lg.side): lg.inst["strike"] for lg in p.legs}
    assert ks[("PE", "buy")] < ks[("PE", "sell")] < 26000 < ks[("CE", "sell")] < ks[("CE", "buy")]
    assert p.plan["credit"] > 0 and p.unit_risk == pytest.approx((p.plan["width"] - p.plan["credit"]) * 75)
    assert 0.3 < p.p_raw < 0.95
    cheap = _scanctx(now, {"NIFTY": u}, {("NIFTY", exp): _chain(26000, 0.10, now, exp)}, {"NIFTY": {"garch": fit}}, idx)
    assert VrpCondor().scan(cheap) == []


# ------------------------------------------------------------------ the fund loop end to end (fake market)
class FakeHub:
    def __init__(self):
        self.sys = {}

    def set_system_keys(self, owner, keys):
        self.sys[owner] = set(keys)


def _fund(tmp_path, wall):
    from nexus.masterai.fund import MasterFund
    rows = {}
    s = Row(0, "dhan:NSE_EQ:1", "AAA", "S")
    s.last, s.op, s.hi, s.lo, s.pc, s.ts = 500.0, 495.0, 505.0, 494.0, 495.0, wall[0]
    s.ctx = {"atr_pct": 2.0, "r20d": 3.0, "rsi_d": 55.0}
    n = Row(1, "dhan:IDX_I:13", "NIFTY 50", "I")
    n.last, n.ts, n.pc = 26000.0, wall[0], 25900.0
    f = Row(2, "dhan:NSE_FNO:500", "NIFTY DEC", "F")
    f.last, f.ts = 26100.0, wall[0]
    for r in (s, n, f):
        rows[r.key] = r
    nifty = Underlying("NIFTY", "I", "Nifty 50", "dhan:IDX_I:13", 13, "IDX_I", "NSE", lot=75,
                       opt_expiries=["2026-12-22"], futs=[FutContract("dhan:NSE_FNO:500", "2026-12-29", 75, "FUTIDX", 1)])
    aaa = Underlying("AAA", "S", "AAA", "dhan:NSE_EQ:1", 1, "NSE_FNO", "NSE", lot=500, futs=[])
    board = SimpleNamespace(rows=list(rows.values()), by_key=rows, derivs={"NIFTY": nifty, "AAA": aaa}, state="live",
                            universe=SimpleNamespace(stocks={"dhan:NSE_EQ:1": SimpleNamespace(industry="Tech")}))
    optdesk = SimpleNamespace(chains={}, expiries=lambda u: u.opt_expiries, front=lambda u: u.opt_expiries[0])
    fund = MasterFund(board=board, optdesk=optdesk, hub=FakeHub(), data_dir=tmp_path, rate=0.06, wall=lambda: wall[0])
    fund.day = "2026-12-15"
    return fund, s, n, f


def _prop(agent="ORB", ref=500.0, stop=490.0, target=520.0, inst=None, structure="EQ_MIS"):
    inst = inst or {"key": "dhan:NSE_EQ:1", "sym": "AAA", "kind": "EQ", "product": "MIS", "lot": 1, "und": "AAA", "index": False,
                    "spot_key": "dhan:NSE_EQ:1"}
    return Proposal(agent, "AAA", structure, 1, [LegSpec(inst, "buy", 1, ref, src="live")], ref - stop, (target - ref) / (ref - stop),
                    "test", {"stop": stop, "target": target, "eod": structure == "EQ_MIS"}, features={"atr_pct": 2.0})


def _licence(fund, agent="ORB", lic="LIVE", evidence=0.5):
    """Licence an agent for a test AND give it the evidence a licence implies (since the 2026-12-17 review the CIO's
    expected R is the measured record, not the proposal's own payoff claim): a lab record of ``evidence`` R a trade
    over 150 independent sessions."""
    from nexus.masterai import cio
    fund.gov.set_licence(agent, lic, "test", 0.0)
    if evidence is not None:
        lab = {"n": 300, "groups": 150, "avg_r": evidence, "sd_r": 1.0, "win_rate": 0.55, "verdict": "WORKING", "t": 4.0,
               "rs": []}
        fund.post[agent] = cio.agent_posterior([], lab, None)


def _trade_through(fund, s, wall, px, minute=10 * 60 + 11):
    """The stock prints at px; the engine works its resting orders."""
    wall[0] += 10
    s.last, s.ts = px, wall[0]
    asyncio.run(fund._work_orders(wall[0], minute))


def test_fund_opens_sizes_and_stops_out(tmp_path):
    wall = [datetime(2026, 12, 15, 4, 40, tzinfo=timezone.utc).timestamp()]      # Tue 10:10 IST
    fund, s, _n, _f = _fund(tmp_path, wall)
    _licence(fund)
    ctx = SimpleNamespace(now=wall[0])
    asyncio.run(fund._consider([_prop()], ctx))
    d = fund.decisions[-1]
    assert d["status"] == "working" and d["book"] == "live" and d["lic"] == "LIVE", d
    assert not fund.book.trades and len(fund.working) == 1            # a passive limit rests one tick inside the last
    _trade_through(fund, s, wall, 499.90)                              # touches 499.95 and one tick beyond: filled
    assert d["status"] == "filled", d
    t = next(iter(fund.book.trades.values()))
    lg = t.legs["dhan:NSE_EQ:1"]
    assert lg.qty == d["n"] and lg.avg == pytest.approx(499.95)       # bought at the limit: no spread, no slippage
    assert t.risk_inr == pytest.approx(d["n"] * 10.0)
    assert t.risk_inr <= fund.book.corpus * cio.MAX_RISK + 1e-6
    o = fund.book.orders()[0]
    assert o["kind"] == "entry passive" and o["status"] == "filled" and o["is_bps"] < 0    # filled better than decided
    _identity(fund.book)
    s.last = 489.0
    s.ts = wall[0] = wall[0] + 30
    fund._mark(wall[0])
    asyncio.run(fund._exits(wall[0], 10 * 60 + 11))
    assert not fund.book.trades
    closed = fund.book.closed_trades()[0]
    assert closed["exit_reason"] == "stop" and closed["net"] < 0 and closed["charges"] > 0
    assert fund.book.journal()[0]["agent"] == "ORB"
    _identity(fund.book)
    assert fund.book.nav() == pytest.approx(fund.book.corpus + closed["gross"] - closed["charges"])


def test_fund_risk_checks_block_oversized_and_stale(tmp_path):
    wall = [datetime(2026, 12, 15, 4, 40, tzinfo=timezone.utc).timestamp()]
    fund, s, _n, _f = _fund(tmp_path, wall)
    ok, why = fund._risk_check(_prop(), 10**6, fund.book.nav())
    assert not ok and "margin" in why
    s.ts = wall[0] - 600
    asyncio.run(fund._consider([_prop()], SimpleNamespace(now=wall[0])))
    assert fund.decisions[-1]["status"] == "rejected" and "stale" in fund.decisions[-1]["why"]
    fund.settings["trading"] = False
    assert fund.trading_allowed() == (False, "trading paused by the owner")


def test_fund_intraday_square_off_and_daily_loss_stop(tmp_path):
    wall = [datetime(2026, 12, 15, 4, 40, tzinfo=timezone.utc).timestamp()]
    fund, s, _n, _f = _fund(tmp_path, wall)
    _licence(fund)
    asyncio.run(fund._consider([_prop()], SimpleNamespace(now=wall[0])))
    _trade_through(fund, s, wall, 499.80)
    assert fund.book.trades
    asyncio.run(fund._exits(wall[0], 15 * 60 + 15))
    assert not fund.book.trades and fund.book.closed_trades()[0]["exit_reason"].startswith("intraday square-off")

    async def go():
        fund.day_start_nav = fund.book.nav()
        fund._check_halts(fund.day_start_nav * 0.97, 11 * 60)
        await asyncio.sleep(0)
    asyncio.run(go())
    assert fund.trading_allowed()[0] is False and fund.halt["day_loss"]


def test_fund_beta_hedge_with_index_futures(tmp_path):
    wall = [datetime(2026, 12, 15, 4, 40, tzinfo=timezone.utc).timestamp()]
    fund, s, _n, f = _fund(tmp_path, wall)
    t = fund.book.new_trade("MOM_12_1", "AAA", "EQ_CNC", 1)
    cnc = {"key": "dhan:NSE_EQ:1", "sym": "AAA", "kind": "EQ", "product": "CNC", "lot": 1, "und": "AAA", "index": False,
           "spot_key": "dhan:NSE_EQ:1"}
    fund.book.fill(t, cnc, "buy", 4000, 500.0, 500.0)                 # Rs 20 lakh long, 40% of NAV
    fund.betas = {"AAA": 1.2}
    t.legs[cnc["key"]].mark = 500.0
    asyncio.run(fund._hedge(wall[0], 10 * 60 + 10))
    h = fund._hedge_trade("BETA_HEDGE", "NIFTY")
    assert h is not None
    lots = -h.legs["dhan:NSE_FNO:500"].qty // 75
    assert lots == round(1.2 * 2_000_000 / (26100 * 75))              # Hull 3.5: N = beta * V / (F * lot)
    _identity(fund.book)



def _eq(product: str, sid: int, sym: str) -> dict:
    return {"key": f"dhan:NSE_EQ:{sid}", "sym": sym, "kind": "EQ", "product": product, "lot": 1, "und": sym, "index": False,
            "spot_key": f"dhan:NSE_EQ:{sid}"}


def test_beta_hedge_ignores_the_intraday_book(tmp_path):
    """2026-12-16: hedging MIS positions churned 10 NIFTY futures trades in 85 minutes. Intraday legs are excluded."""
    wall = [datetime(2026, 12, 15, 4, 40, tzinfo=timezone.utc).timestamp()]
    fund, s, _n, f = _fund(tmp_path, wall)
    t = fund.book.new_trade("ORB", "AAA", "EQ_MIS", 1)
    mis = _eq("MIS", 1, "AAA")
    fund.book.fill(t, mis, "buy", 4000, 500.0, 500.0)                 # Rs 20 lakh intraday long, 40% of NAV
    fund.betas = {"AAA": 1.2}
    t.legs[mis["key"]].mark = 500.0
    asyncio.run(fund._hedge(wall[0], 10 * 60 + 10))
    assert fund._hedge_trade("BETA_HEDGE", "NIFTY") is None


def test_beta_hedge_waits_between_adjustments(tmp_path):
    wall = [datetime(2026, 12, 15, 4, 40, tzinfo=timezone.utc).timestamp()]
    fund, s, _n, f = _fund(tmp_path, wall)
    fund.betas = {"AAA": 1.0, "BBB": 1.0}
    a = fund.book.new_trade("MOM_12_1", "AAA", "EQ_CNC", 1)
    ia = _eq("CNC", 1, "AAA")
    fund.book.fill(a, ia, "buy", 4000, 500.0, 500.0)                  # Rs 20 lakh overnight long
    a.legs[ia["key"]].mark = 500.0
    asyncio.run(fund._hedge(wall[0], 10 * 60 + 10))
    h = fund._hedge_trade("BETA_HEDGE", "NIFTY")
    first = h.legs["dhan:NSE_FNO:500"].qty
    assert first < 0
    b = fund.book.new_trade("MOM_12_1", "BBB", "EQ_CNC", 1)            # +Rs 16 lakh: residual between 1 and 2 bands
    ib = _eq("CNC", 2, "BBB")
    fund.book.fill(b, ib, "buy", 3200, 500.0, 500.0)
    b.legs[ib["key"]].mark = 500.0
    f.ts = wall[0] + 5 * 60                                            # keep the futures quote fresh (< STALE_S)
    asyncio.run(fund._hedge(wall[0] + 5 * 60, 10 * 60 + 15))            # 5 minutes later: held back
    assert fund._hedge_trade("BETA_HEDGE", "NIFTY").legs["dhan:NSE_FNO:500"].qty == first
    f.ts = wall[0] + 21 * 60
    asyncio.run(fund._hedge(wall[0] + 21 * 60, 10 * 60 + 31))           # after the 20-minute gap: adjusts
    assert fund._hedge_trade("BETA_HEDGE", "NIFTY").legs["dhan:NSE_FNO:500"].qty < first
    _identity(fund.book)

def test_export_colab_writes_npz_meta_and_trainer(tmp_path):
    wall = [datetime(2026, 12, 15, 12, 0, tzinfo=timezone.utc).timestamp()]
    fund, _s, _n, _f = _fund(tmp_path / "data", wall)
    assert fund.export_colab()["ok"] is False                           # no Drive configured: refuses, writes nothing
    drive = tmp_path / "drive" / "nexus_masterai"
    drive.parent.mkdir(parents=True)
    fund.drive = drive
    bars = np.array([[86400.0 * i, 10, 11, 9, 10 + i, 1000] for i in range(5)])
    fund.hist.daily = {"dhan:NSE_EQ:1": bars, "dhan:IDX_I:13": bars * 2}
    res = fund.export_colab()
    assert res["ok"] and res["series"] == 2
    got = HistoryStore._load(drive / "data" / "daily.npz")             # the trainer's loader uses the same format
    assert set(got) == {"AAA", "NIFTY"} and np.allclose(got["AAA"], bars)
    meta = json.loads((drive / "data" / "meta.json").read_text(encoding="utf-8"))
    assert meta["AAA"]["kind"] == "S" and meta["AAA"]["industry"] == "Tech" and meta["NIFTY"]["kind"] == "I"
    assert (drive / "signals").is_dir() and (drive / "MASTER_AI_Colab.py").exists() and res["trainer"]


def test_kv_store_accepts_numpy_scalars(tmp_path):
    from nexus.masterai.book import Book
    b = Book(tmp_path / "m.db")
    rows = [{"win": np.float64(3.0) > 0, "side": np.int64(-1), "x": np.float32(0.5), "arr": np.arange(3)}]
    b.kv_set("lab_ml_rows", rows)                                       # np.bool_ / np.int64 broke the lab job once
    got = b.kv_get("lab_ml_rows")
    assert got == [{"win": True, "side": -1, "x": 0.5, "arr": [0, 1, 2]}]


def test_lab_pairs_backtest_trades_a_planted_pair_with_746_sessions():
    """Regression: with ~746 cached sessions the formation slice used to start at -4 and be empty (0 pairs ever)."""
    from nexus.masterai.lab import _pairs_backtest
    from nexus.strategies.frame import Frame
    rng = np.random.default_rng(11)
    n = 746
    t = (datetime(2023, 12, 12, tzinfo=timezone.utc).timestamp() + 86400 * np.arange(n)).astype(np.int64)
    lx = np.log(1000) + np.cumsum(rng.normal(0, 0.015, n))
    e = np.zeros(n)
    for i in range(1, n):                                               # OU spread, half-life ~5 sessions
        e[i] = 0.87 * e[i - 1] + rng.normal(0, 0.012)
    ly = 0.3 + 1.0 * lx + e                                             # cointegrated with x
    mk = lambda k, l: Frame(k, t, np.exp(l), np.exp(l) * 1.01, np.exp(l) * 0.99, np.exp(l), np.full(n, 1e6), False, k, "Banks")  # noqa: E731
    daily = {"Y": mk("Y", ly), "X": mk("X", lx)}
    trades = _pairs_backtest(daily, {"Y": ("Y", "Banks"), "X": ("X", "Banks")}, {"Y", "X"})
    assert len(trades) >= 3
    assert all(tr.key == "Y|X" for tr in trades) and {tr.side for tr in trades} <= {1, -1}


# ------------------------------------------------------------------ HTTP API
def test_master_api_reads_and_owner_controls(demo_client):
    st = demo_client.get("/api/v1/tt/master/state").json()
    assert st["pnl"]["nav"] == pytest.approx(5_000_000) and st["agents_n"] == 23
    assert st["governor"]["max_trades"] == 8 and st["shadow"]["open"] == 0
    for path in ("equity", "agents", "positions", "blotter", "decisions", "risk", "lab", "models", "research?q=delta", "events",
                 "governor", "execution", "rl", "shadow"):
        assert demo_client.get(f"/api/v1/tt/master/{path}").status_code == 200, path
    gv = demo_client.get("/api/v1/tt/master/governor").json()
    assert len(gv["agents"]) == 23 and {a["lic"] for a in gv["agents"]} <= {"LIVE", "PROBATION", "SHADOW", "BENCHED"}
    r = demo_client.post("/api/v1/tt/master/control", json={"action": "licence", "body": {"id": "ORB", "licence": "benched"}})
    assert r.json()["ok"] and r.json()["licence"]["lic"] == "BENCHED"
    r = demo_client.post("/api/v1/tt/master/control", json={"action": "governor", "body": {"settings": {"max_trades_day": 99}}})
    assert r.json()["ok"] is False                                      # outside the bounds: refused
    r = demo_client.post("/api/v1/tt/master/control", json={"action": "governor", "body": {"settings": {"max_trades_day": 6}}})
    assert r.json()["ok"] and r.json()["cfg"]["max_trades_day"] == 6
    r = demo_client.post("/api/v1/tt/master/control", json={"action": "pause", "body": {}})
    assert r.status_code == 200 and r.json()["ok"] and r.json()["settings"]["trading"] is False
    r = demo_client.post("/api/v1/tt/master/control", json={"action": "settings", "body": {"beta_band": 0.2, "hedge_beta": "off"}})
    assert r.json()["settings"]["beta_band"] == 0.2 and r.json()["settings"]["hedge_beta"] == "off"
    assert demo_client.post("/api/v1/tt/master/control", json={"action": "reset", "body": {}}).json()["ok"] is False
    assert demo_client.post("/api/v1/tt/master/control", json={"action": "buy_now", "body": {}}).status_code == 422
    assert demo_client.post("/api/v1/tt/master/control", json={"action": "resume"},
                            headers={"X-Nexus-Client": ""}).status_code == 403     # CSRF guard


def test_history_catches_a_daily_bar_published_late(tmp_path):
    """Dhan had not published Tuesday's daily candle at 00:20 IST Wednesday; the probe must pick it up later."""
    day = lambda y, m, d: datetime(y, m, d, tzinfo=timezone.utc).timestamp()   # noqa: E731  bar t = UTC midnight
    mon, tue = day(2026, 12, 14), day(2026, 12, 15)
    bar = lambda t, c: (t, c, c, c, c, 1.0)                                    # noqa: E731
    published = {"tue": False}
    calls: list[str] = []

    async def fetch(key, daily, days):
        calls.append(key)
        return [bar(mon, 100.0)] + ([bar(tue, 101.0)] if published["tue"] else [])
    wall = [datetime(2026, 12, 16, 2, 30, tzinfo=timezone.utc).timestamp()]  # Wed 08:00 IST
    h = HistoryStore(tmp_path, fetch, lambda: wall[0])
    h.daily = {"N": np.array([bar(mon, 100.0)], float), "A": np.array([bar(mon, 50.0)], float)}
    stop = asyncio.Event()
    assert asyncio.run(h.refresh_daily_if_behind(["N", "A"], "N", stop)) is None and calls == ["N"]   # not yet: one probe
    published["tue"] = True
    calls.clear()
    assert asyncio.run(h.refresh_daily_if_behind(["N", "A"], "N", stop)) == "2026-12-15"
    assert sorted(calls) == ["A", "N"] and h.daily["A"][-1, 0] == tue and h.asof["daily"] == "2026-12-16"
    calls.clear()
    assert asyncio.run(h.refresh_daily_if_behind(["N", "A"], "N", stop)) is None and calls == []      # up to date: free


def test_history_catches_stock_bars_published_after_the_index(tmp_path):
    """2026-12-18: the 06:32 fetch got NIFTY's 17 Dec candle but no stock's; the NIFTY probe said "current" all day.
    Laggards are probed one request at a time (never the long-suspended one) and refetched once Dhan has the bar."""
    from nexus.masterai import history as HS
    day = lambda y, m, d: datetime(y, m, d, tzinfo=timezone.utc).timestamp()   # noqa: E731
    old, mon, tue = day(2026, 11, 2), day(2026, 12, 14), day(2026, 12, 15)
    bar = lambda t, c: (t, c, c, c, c, 1.0)                                    # noqa: E731
    published = {"tue": False}
    calls: list[str] = []

    async def fetch(key, daily, days):
        calls.append(key)
        if key == "S":                                                         # suspended since November
            return [bar(old, 9.0)]
        if key == "B" and published.get("fail_b"):
            raise RuntimeError("DH-904")
        return [bar(mon, 50.0)] + ([bar(tue, 51.0)] if published["tue"] else [])
    wall = [datetime(2026, 12, 16, 2, 30, tzinfo=timezone.utc).timestamp()]  # Wed 08:00 IST: Tuesday is the last session
    h = HistoryStore(tmp_path, fetch, lambda: wall[0])
    h.daily = {"N": np.array([bar(mon, 100.0), bar(tue, 101.0)], float), "A": np.array([bar(mon, 50.0)], float),
               "B": np.array([bar(mon, 60.0)], float), "S": np.array([bar(old, 9.0)], float)}
    keys, stop = ["A", "B", "N", "S"], asyncio.Event()
    assert h.laggards(keys, "N") == {"A": mon, "B": mon, "S": old}
    assert asyncio.run(h.refresh_daily_if_behind(keys, "N", stop)) is None and calls == ["A"]   # one probe, not S
    published.update(tue=True, fail_b=True)
    calls.clear()
    assert asyncio.run(h.refresh_daily_if_behind(keys, "N", stop)) == "2026-12-15"
    assert sorted(calls) == ["A", "B", "S"] and h.daily["A"][-1, 0] == tue and h.asof["daily"] == "2026-12-16"
    assert h.daily["B"][-1, 0] == mon and "DH-904" in h.state["last_error"]                   # failed: old copy kept
    assert HistoryStore._load(tmp_path / "daily_2026-12-16.npz")["A"][-1, 0] == tue
    published["fail_b"] = False
    calls.clear()
    assert asyncio.run(h.refresh_daily_if_behind(keys, "N", stop)) == "2026-12-15"          # B is the commonest laggard now
    assert calls[0] == "B" and h.daily["B"][-1, 0] == tue and h.laggards(keys, "N") == {"S": old}
    calls.clear()
    for _ in range(HS.LAG_TRIES + 3):                                         # only S is left: bounded probes, no refetch
        assert asyncio.run(h.refresh_daily_if_behind(keys, "N", stop)) is None
    assert calls == ["S"] * (HS.LAG_TRIES - 3)                                # 3 of the date's tries were used above
    h.daily["N"] = np.vstack([h.daily["N"], [day(2026, 12, 16), 102.0, 102.0, 102.0, 102.0, 1.0]])
    calls.clear()
    asyncio.run(h.refresh_daily_if_behind(keys, "N", stop))                    # a new probe-key date: tries reset
    assert calls and calls[0] in ("A", "B") and h._lag["tries"] == 1


def test_models_view_reads_colab_signals_outside_market_hours(tmp_path):
    wall = [datetime(2026, 12, 15, 19, 40, tzinfo=timezone.utc).timestamp()]     # 01:10 IST, market closed
    fund, *_ = _fund(tmp_path / "data", wall)
    fund.drive = tmp_path / "drive"
    (fund.drive / "signals").mkdir(parents=True)
    (fund.drive / "signals" / "signals_latest.json").write_text(json.dumps({
        "generated_at": "2026-12-14T10:00:00Z", "model": "LightGBM+temporal CNN", "horizon_days": 5,
        "oos": {"auc": 0.4946, "n": 88118, "payoff": 1.3}, "signals": [{"sym": "AAA", "p_up": 0.52, "exp_ret": 0.004}]}),
        encoding="utf-8")
    sg = fund.models_view()["colab"]["signals"]
    assert sg["n"] == 1 and sg["oos_auc"] == pytest.approx(0.4946) and sg["age_days"] == pytest.approx(33 / 24 + 40 / 1440)


def test_long_export_writes_all_board_stocks_and_reports_errors(tmp_path):
    wall = [datetime(2026, 12, 15, 20, 0, tzinfo=timezone.utc).timestamp()]
    fund, *_ = _fund(tmp_path / "data", wall)
    fund.board.universe.stocks = {
        "dhan:NSE_EQ:1": SimpleNamespace(sym="AAA", industry="Tech", bucket="LARGE"),        # F&O (in board.derivs)
        "dhan:NSE_EQ:2": SimpleNamespace(sym="BBB", industry="Banks", bucket="MICRO"),       # cash-only stock
        "dhan:NSE_EQ:3": SimpleNamespace(sym="CCC", industry="Banks", bucket="SMALL")}       # Dhan fails for it
    asked: list[tuple] = []

    async def fetch(key, daily, days):
        asked.append((key, daily, days))
        if key == "dhan:NSE_EQ:3":
            raise RuntimeError("DH-907")
        return [(datetime(2010, 1, 4, tzinfo=timezone.utc).timestamp() + 86400 * i, 10, 11, 9, 10, 100) for i in range(3)]
    fund.hist.fetch = fetch
    assert fund.start_long_export()["ok"] is False                     # no Drive yet
    fund.drive = tmp_path / "drive" / "nexus_masterai"
    fund.drive.parent.mkdir(parents=True)

    async def run():
        assert fund.start_long_export()["ok"]
        assert fund.start_long_export()["ok"] is False                 # one at a time
        await fund.long_task
    asyncio.run(run())
    st = fund.long_state
    assert st["state"] == "done" and st["total"] == 5 and st["done"] == 5 and st["errors"] == 1 and st["stocks"] == 2
    assert all(d and days == (date(2026, 12, 16) - date(2010, 1, 1)).days for _, d, days in asked)    # daily, since 2010
    got = HistoryStore._load(fund.drive / "data" / "daily_long.npz")
    assert set(got) == {"NIFTY", "INDIAVIX", "AAA", "BBB"}
    meta = json.loads((fund.drive / "data" / "meta_long.json").read_text(encoding="utf-8"))
    assert meta["AAA"]["fno"] is True and meta["BBB"]["fno"] is False and meta["BBB"]["bucket"] == "MICRO"
    assert meta["AAA"]["first"] == "2010-01-04" and (fund.drive / "MASTER_AI_Colab.py").exists()
    assert fund.book.kv_get("long_export")["state"] == "done"
