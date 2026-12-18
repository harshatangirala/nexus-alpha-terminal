"""Master AI v2 (2026-12-16): licences and the cost / P&L governor, passive execution, reinforcement learning (trade gate
and exit policy), the relative-value agents (calendar spread, put-call-futures parity, residual reversal), and the fund
paths that use them (shadow book, daily budget, resting orders, limit targets, basket stops, RL exits)."""
from __future__ import annotations

import asyncio
import math
import sys
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).parent))                          # share the v1 fixtures (fake board, proposals)

from nexus.masterai import cio, rl
from nexus.masterai import execution as X
from nexus.masterai import governor as G
from nexus.masterai import quantlib as Q
from nexus.masterai.agents import SIDE_KEYS, CalSpread, LegSpec, ParityArb, Proposal
from nexus.masterai.costs import breakdown
from nexus.masterai.lab import _episodes, _resid_rev_backtest
from nexus.strategies import sim as S
from nexus.strategies.frame import Frame
from nexus.tangirala.derivs import expiry_ts
from test_masterai import _fund, _identity, _licence, _prop, _scanctx, _trade_through  # noqa: E402

TUE_1010 = datetime(2026, 12, 15, 4, 40, tzinfo=timezone.utc).timestamp()      # Tue 10:10 IST
DAY_ONE_LAB = {"VWAP_REV": {"verdict": "NOT WORKING", "avg_r": -0.567, "t": -33.4},
               "BREAKOUT_52W": {"verdict": "PROMISING", "avg_r": 0.065, "t": 1.9},
               "MOM_12_1": {"verdict": "UNPROVEN", "avg_r": 0.248, "t": 1.2},
               "LOW_VOL": {"verdict": "NOT WORKING", "avg_r": -0.015, "t": -0.4},
               "SECTOR_ROT": {"verdict": "PROMISING", "avg_r": 0.66, "t": 2.4},
               "X_WORKS": {"verdict": "WORKING", "avg_r": 0.2, "t": 4.0},
               "FUT_OI": {"verdict": "NO BACKTEST", "n": 0}}


# ====================================================================== governor: licences
def test_initial_licences_follow_the_backtest_evidence():
    lic = {a: G.initial_licence(a, DAY_ONE_LAB.get(a))[0] for a in
           ("VWAP_REV", "BREAKOUT_52W", "MOM_12_1", "LOW_VOL", "SECTOR_ROT", "X_WORKS", "FUT_OI", "CARRY_ARB", "PARITY_ARB",
            "COLAB_NN", "CAL_SPREAD")}
    # 2026-12-17 review: probation capital needs a clustered backtest t >= 2.0; PROMISING at t 1.9 and UNPROVEN at t 1.2
    # are indistinguishable from luck and start in shadow
    assert lic == {"VWAP_REV": "SHADOW", "BREAKOUT_52W": "SHADOW", "MOM_12_1": "SHADOW", "LOW_VOL": "SHADOW",
                   "SECTOR_ROT": "PROBATION", "X_WORKS": "LIVE", "FUT_OI": "SHADOW", "CARRY_ARB": "PROBATION",
                   "PARITY_ARB": "PROBATION", "COLAB_NN": "PROBATION", "CAL_SPREAD": "SHADOW"}
    g = G.Governor()
    new = g.ensure(["VWAP_REV", "X_WORKS"], DAY_ONE_LAB, 1.0)
    assert [x[:2] for x in new] == [("VWAP_REV", "SHADOW"), ("X_WORKS", "LIVE")]
    assert g.ensure(["VWAP_REV"], DAY_ONE_LAB, 2.0) == []               # an existing licence is never overwritten
    assert g.licence("UNKNOWN") == "SHADOW"


def test_licence_review_promotes_and_demotes_on_the_posterior():
    good = [1.0, -0.4, 0.6] * 10                                         # mean +0.4R
    # always-valid promotion (2026-12-17 review): 30 trades at +0.4R are not yet enough; 60 are
    assert G.review("A", G.SHADOW, [], good, {"t": 0.0}) is None
    assert G.review("A", G.SHADOW, [], good * 2, {"t": 0.0})[0] == G.PROBATION
    assert G.review("A", G.SHADOW, [], good * 2, {"t": -33.4})[0] == G.PROBATION
    assert G.review("A", G.SHADOW, [], good[:10], {}) is None
    assert G.review("A", G.PROBATION, good[:24], [], {}) is None         # 24 < 25 probation trades
    assert G.review("A", G.PROBATION, good * 2, [], {}) is None          # LIVE needs the stricter family budget
    assert G.review("A", G.PROBATION, good * 3, [], {})[0] == G.LIVE
    assert G.review("A", G.PROBATION, [-1.0, 0.2, -0.6] * 4, [], {})[0] == G.SHADOW
    assert G.review("A", G.LIVE, [-0.5] * 20, [], {})[0] == G.SHADOW     # 10R drawdown
    assert G.review("A", G.BENCHED, [-1.0] * 50, [], {}) is None         # the owner's decision stands
    g = G.Governor()
    assert g.set_licence("A", G.PROBATION, "x", 1.0) and not g.set_licence("A", G.PROBATION, "y", 2.0)
    g.set_licence("A", G.LIVE, "z", 3.0)
    assert g.lic["A"]["history"][-1] == {"lic": G.PROBATION, "since": 1.0, "until": 3.0, "why": "x"}
    with pytest.raises(ValueError):
        g.set_licence("A", "GOD", "", 4.0)


# ====================================================================== governor: the gate
def _kw(**over):
    base = dict(agent="ORB", lic=G.LIVE, structure="EQ_MIS", sym="AAA", edge_r=0.10, cost=40.0, risk_inr=1000.0,
                notional=200_000.0, minute=10 * 60, nav=5_000_000.0, day_pnl_frac=0.0, agent_day_r=0.0)
    return {**base, **over}


def test_gate_costs_hurdle_and_budgets():
    g = G.Governor()
    v = g.gate(**_kw())
    assert v.ok and v.cost_r == pytest.approx(0.04) and v.edge_net == pytest.approx(0.06) and v.hurdle == pytest.approx(0.05)
    v = g.gate(**_kw(cost=200.0))                                       # costs 20% of the risk: the stop is too tight
    assert not v.ok and "costs" in v.why
    g.record("ORB", "EQ_MIS", 200_000.0, False)
    v = g.gate(**_kw(agent="GAP_GO"))                                   # the hurdle rises with each trade taken today
    assert not v.ok and v.hurdle == pytest.approx(0.07) and "hurdle" in v.why
    assert g.gate(**_kw(agent="GAP_GO", edge_r=0.2)).ok
    g.update_cfg({"max_intraday_day": 1})
    v = g.gate(**_kw(agent="GAP_GO", edge_r=0.5))
    assert not v.ok and "intraday budget" in v.why
    assert g.gate(**_kw(agent="GAP_GO", edge_r=0.5, structure="EQ_CNC", minute=15 * 60 + 20)).ok
    g.update_cfg({"max_trades_day": 1})
    v = g.gate(**_kw(agent="GAP_GO", edge_r=0.5, structure="EQ_CNC"))
    assert not v.ok and "daily budget of 1" in v.why
    g.release("ORB", "EQ_MIS", 200_000.0, False)                         # a passive order that never filled gives it back
    assert g.used["trades"] == 0 and g.used["intraday"] == 0 and g.used["turnover"] == 0.0
    assert g.used["rejects"]["cost"] == 1 and g.used["rejects"]["budget"] == 2


def test_gate_timing_cooldown_agent_stop_turnover_and_throttle():
    g = G.Governor()
    assert "first 15 minutes" in g.gate(**_kw(minute=9 * 60 + 20)).why
    assert "too late" in g.gate(**_kw(minute=14 * 60 + 50)).why
    g.record_stop("AAA")
    assert "cooling off" in g.gate(**_kw()).why
    assert g.gate(**_kw(sym="BBB")).ok
    assert "done for the day" in g.gate(**_kw(sym="BBB", agent_day_r=-1.6)).why
    assert "turnover cap" in g.gate(**_kw(sym="BBB", notional=6_000_000.0)).why
    v = g.gate(**_kw(sym="BBB", day_pnl_frac=-0.008, edge_r=0.5))         # defensive: LIVE at half size, higher hurdle
    assert v.ok and v.size_mult == 0.5 and v.mode == "defensive" and v.hurdle == pytest.approx(0.10)
    assert "defensive" in g.gate(**_kw(sym="BBB", lic=G.PROBATION, day_pnl_frac=-0.008, edge_r=0.5)).why
    assert "only arbitrage" in g.gate(**_kw(sym="BBB", day_pnl_frac=-0.013, edge_r=0.5)).why
    arb = g.gate(**_kw(agent="CARRY_ARB", structure="CARRY", sym="BBB", lic=G.PROBATION, day_pnl_frac=-0.013, edge_r=0.3,
                       cost=900.0, notional=9_000_000.0))
    assert arb.ok and arb.edge_net == pytest.approx(0.3)                 # arbitrage: edge stated after costs, no turnover


def test_gate_shadow_and_basket_members():
    g = G.Governor()
    v = g.gate(**_kw(lic=G.SHADOW, edge_r=-0.4))                         # shadow skips the hurdle (it measures the raw signal)
    assert v.ok and v.mode == "shadow"
    assert not g.gate(**_kw(lic=G.SHADOW, cost=300.0)).ok                # but not the cost check
    for _ in range(3):
        g.record("ORB", "EQ_MIS", 1e5, True)
    assert "shadow trades today" in g.gate(**_kw(lic=G.SHADOW)).why
    assert g.used["trades"] == 0                                         # shadow trades never use the fund's budget
    kw = _kw(agent="MOM_12_1", structure="EQ_CNC", lic=G.PROBATION, edge_r=0.3, basket=True)
    assert g.gate(**kw).ok
    g.record("MOM_12_1", "EQ_CNC", 1e5, False, basket=True)
    g.update_cfg({"max_agent_probation": 1})
    assert g.gate(**kw).ok and "member of a basket" in g.gate(**kw).why  # later members of today's basket
    g.record("MOM_12_1", "EQ_CNC", 1e5, False, basket=True)
    assert g.used["trades"] == 1 and g.used["by_agent"]["MOM_12_1"] == 1 and g.used["turnover"] == pytest.approx(2e5)
    with pytest.raises(ValueError):
        g.update_cfg({"max_trades_day": 99})
    with pytest.raises(ValueError):
        g.update_cfg({"bogus": 1})


def test_round_trip_cost_and_passive_saving():
    inst = {"key": "k", "sym": "AAA", "kind": "EQ", "product": "MIS"}
    taker = G.round_trip_cost([(inst, "buy", 1000, 500.0)], stop_share=0.0)
    passive = G.round_trip_cost([(inst, "buy", 1000, 500.0)], stop_share=0.0, passive_entry=True)
    charges = breakdown("buy", 1000, 500.0, "intraday")["total"] + breakdown("sell", 1000, 500.0, "intraday")["total"]
    assert taker["charges"] == pytest.approx(charges, abs=0.01) == passive["charges"]
    assert taker["slippage"] - passive["slippage"] == pytest.approx(1000 * 500.0 * 3 / 1e4)    # the entry slippage saved
    stop = G.round_trip_cost([(inst, "buy", 1000, 500.0)], stop_share=1.0)
    assert stop["slippage"] - taker["slippage"] == pytest.approx(1000 * 500.0 * 5 / 1e4)        # stops pay the extra 5 bp


# ====================================================================== execution
def test_passive_limits_trade_through_and_shortfall():
    assert X.passive_limit(500.0, "buy") == 499.95 and X.passive_limit(500.02, "buy") == 499.95
    assert X.passive_limit(500.0, "sell") == 500.05 and X.passive_limit(499.98, "sell") == 500.05
    assert not X.traded_through(499.95, "buy", [499.95], [], None)       # a touch is not a fill (no queue priority)
    assert X.traded_through(499.95, "buy", [499.90], [], None)
    assert X.traded_through(500.05, "sell", [], [500.00], 500.10) and not X.traded_through(500.05, "sell", [], [500.05], None)
    assert X.shortfall_bps("buy", 100.0, 100.1) == pytest.approx(10.0)
    assert X.shortfall_bps("sell", 100.0, 100.1) == pytest.approx(-10.0)
    assert X.liquidity_cap(500.0, intraday=True, bar_vols=[10_000] * 5) == 1000
    assert X.liquidity_cap(500.0, intraday=True, bar_vols=[10_000, 0]) is None
    assert X.liquidity_cap(500.0, intraday=False, adv_value=1e8) == 4000
    wo = X.WorkingOrder(1, "ORB", "AAA", "live", "buy", 10, 10, 499.95, 500.0, 0.0, 150.0, 10.0, None, {}, 0.5, {})
    assert wo.chase_ok(502.0) and not wo.chase_ok(503.0)                 # 0.25R of a Rs 10 risk = Rs 2.5 a share
    rows = [{"kind": "entry passive", "status": "filled", "fill_px": 99.95, "decision_px": 100.0, "qty": 10, "is_bps": -5.0},
            {"kind": "entry escalated", "status": "filled", "fill_px": 100.1, "decision_px": 100.0, "qty": 10, "is_bps": 10.0},
            {"kind": "entry passive", "status": "missed", "fill_px": None, "decision_px": 100.0, "qty": 10, "is_bps": 40.0},
            {"kind": "exit target limit", "status": "filled", "fill_px": 110.0, "decision_px": 110.0, "qty": 10, "is_bps": 0.0}]
    s = X.summarize_orders(rows)
    assert s["fills"] == 3 and s["maker_share"] == pytest.approx(2 / 3) and s["missed"] == 1 and s["missed_move_bps"] == 40.0
    assert s["kinds"]["entry passive"]["avg_is_bps"] == -5.0 and s["passive_filled"] == 1 and s["escalated"] == 1
    assert s["passive_tried"] == 3                                       # the missed order is counted once


# ====================================================================== reinforcement learning
def test_lints_recovers_a_planted_reward_and_gates_by_context():
    rng = np.random.default_rng(3)
    m = rl.LinTS()
    assert not m.ready
    for _ in range(3000):
        x = rl.context({"mkt_up": float(rng.integers(0, 2)), "vix": rng.uniform(10, 25)}, 1 if rng.random() < 0.5 else -1, None)
        m.update(x, 0.4 * x[1] - 0.3 * x[2] + rng.normal(0, 1))          # an uptrend helps, a high VIX hurts
    c = m.coef()
    assert c["trend"] == pytest.approx(0.4, abs=0.1) and c["vix"] == pytest.approx(-0.3, abs=0.08)
    good, bad = rl.context({"mkt_up": 1.0, "vix": 11}, 1, None), rl.context({"mkt_up": 0.0, "vix": 24}, 1, None)
    assert m.mean_sd(good)[0] > 0 > m.mean_sd(bad)[0] and m.ready
    assert np.mean([m.sample(bad, rng) < 0 for _ in range(300)]) > 0.95
    fresh = rl.LinTS()                                                   # the prior: no edge, so draws go both ways
    draws = [fresh.sample(good, rng) for _ in range(300)]
    assert 0.3 < np.mean(np.array(draws) > 0) < 0.7


def test_gate_validation_and_fit_on_lab_rows_and_trades():
    rng = np.random.default_rng(4)
    rows = []
    for i in range(400):
        up = float(rng.integers(0, 2))
        rows.append({"t": i, "side": 1, "features": {"mkt_up": up}, "r": (0.6 if up else -0.6) + rng.normal(0, 1), "intraday": False})
    v = rl.validate_gate(rows)
    assert v["n_test"] == 120 and v["kept_r"] > v["base_r"] and v["t_vs_all"] > 2 and 0.3 < v["kept_share"] < 0.7
    assert rl.validate_gate(rows[:50]) is None
    m = rl.fit_gate(rows, [{"opened": 1e9, "side": 1, "features": {"mkt_up": 1.0}, "p": {"cost_r": 0.1}, "r": 1.0}])
    assert m.n == pytest.approx(min(len(rows), rl.LAB_MAX) * rl.LAB_W + 1.0) and m.coef()["trend"] > 0


def _paths(rng, n, planted):
    eps = []
    for i in range(n):
        us = np.cumsum(rng.normal(0.05, 0.35, int(rng.integers(6, 14))))
        if planted:                                                      # runs past +1R are given back by the agent's exit
            final = -0.2 if us.max() >= 1.0 else us[-1] + rng.normal(0.0, 0.35)
        else:
            final = us[-1] + rng.normal(0.05, 0.35)                      # a martingale with drift: holding is never worse
        eps.append(rl.Episode(i, us, float(final)))
    return eps


def test_exit_policy_adopted_on_planted_structure_and_not_on_noise():
    rng = np.random.default_rng(7)
    res = rl.train_validate(_paths(rng, 1200, True))
    assert res["adopted"] and res["delta"] >= rl.ADOPT_DELTA and res["t"] >= rl.ADOPT_T and res["policy"]
    hi = rl.state_of(1.5, 0.5, 0.0)                                     # +1.5R, half the typical length, at the high
    assert hi in res["policy"] and rl.should_exit(res["policy"], 1.5, 0.5 * res["length"], res["length"], 1.5)
    assert not rl.should_exit(res["policy"], -0.5, 0.5 * res["length"], res["length"], 0.0)
    noise = rl.train_validate(_paths(rng, 1200, False))
    assert not noise["adopted"] and noise["policy"] == [] and "not adopted" in noise["why"]
    assert not rl.train_validate(_paths(rng, 50, True))["adopted"]       # too few trades: no claim at all
    assert rl.evaluate(np.zeros(rl.N_STATES, bool), [rl.Episode(0, np.array([]), 0.7)], 5.0)[0] == 0.7


def test_lab_episodes_rebuild_the_net_r_path_of_a_replayed_trade():
    n = 12
    t = (1_700_000_000 + 300 * np.arange(n)).astype(np.int64)
    c = np.array([100, 100.5, 101, 101.2, 100.8, 101.5, 102, 101.7, 102.4, 103, 102.8, 103.5])
    fr = Frame("K", t, c, c + 0.3, c - 0.3, c, np.full(n, 1e5), True, "AAA", "Tech")
    side, qty, e, j = 1, 400, 1, 7
    entry = S.fill_px(c[e], side, True, "intraday")
    risk_ps = 1.0
    xp = S.fill_px(c[j], side, False, "intraday")
    fees = S.trade_costs(side, qty, entry, xp, "intraday")
    net = (xp - entry) * qty - fees
    tr = S.TradeRec("K", "AAA", side, int(t[e]), int(t[j]), entry, xp, qty, fees, net, net / (risk_ps * qty), 0.0, "", "time")
    ep = _episodes([tr], {"K": fr}, "intraday")[0]
    assert len(ep.us) == j - e and ep.final == pytest.approx(tr.r)
    k = 3
    xk = S.fill_px(c[e + k], side, False, "intraday")
    want = ((xk - entry) * qty - S.trade_costs(side, qty, entry, xk, "intraday")) / (risk_ps * qty)
    assert ep.us[k] == pytest.approx(want)


# ====================================================================== relative-value agents
def _fut(key, sym, exp, last, now, lot=75):
    ets = expiry_ts(exp)
    return {"key": key, "sym": sym, "exp": exp, "exp_ts": ets, "lot": lot, "last": last, "ts": now, "oi": None, "poi": None,
            "d": {}, "hi": None, "lo": None, "dte_days": (ets - now) / 86400}


def test_calendar_spread_trades_only_a_mispricing_beyond_carry_and_costs():
    now = datetime(2026, 12, 15, 4, 35, tzinfo=timezone.utc).timestamp()
    mk = lambda f2: {"NIFTY": {"sym": "NIFTY", "kind": "I", "spot_key": "dhan:IDX_I:13", "lot": 75, "exch": "NSE", "expiries": [],  # noqa: E731
                               "futs": [_fut("dhan:NSE_FNO:1", "NIFTY DEC FUT", "2026-12-29", 26000.0, now),
                                        _fut("dhan:NSE_FNO:2", "NIFTY JAN FUT", "2027-01-26", f2, now)]}}
    t1, t2 = (expiry_ts("2026-12-29") - now) / (365 * 86400), (expiry_ts("2027-01-26") - now) / (365 * 86400)
    fair2 = 26000.0 * math.exp(0.06 * (t2 - t1))
    assert Q.calendar_mispricing(26000.0, fair2, 0.06, 0.0, t1, t2)["m"] == pytest.approx(0.0, abs=1e-9)
    assert CalSpread().scan(_scanctx(now, mk(fair2 + 5.0), {}, {})) == []              # inside carry band + charges
    props = CalSpread().scan(_scanctx(now, mk(fair2 + 80.0), {}, {}))
    assert len(props) == 1
    p = props[0]
    assert p.direction == -1 and {(lg.inst["key"], lg.side) for lg in p.legs} == {("dhan:NSE_FNO:2", "sell"), ("dhan:NSE_FNO:1", "buy")}
    assert p.plan["m_in"] == pytest.approx(80.0, abs=0.01) and p.unit_risk > 80 * 75
    view = {"sym": "NIFTY", "plan": dict(p.plan), "legs": []}
    assert CalSpread().manage(view, _scanctx(now, mk(fair2 + 10.0), {}, {})) == "spread back to fair carry"
    assert CalSpread().manage(view, _scanctx(now, mk(fair2 + 170.0), {}, {})).startswith("stop")
    assert CalSpread().manage(view, _scanctx(now, mk(fair2 + 60.0), {}, {})) is None


def _side(px, sid):
    d = {"ltp": px, "chg": 0, "iv": 12.0, "oi": 1e5, "oic": 0, "vol": 1000, "bid": round(px - 0.5, 2), "ask": round(px + 0.5, 2),
         "delta": None, "gamma": None, "theta": None, "vega": None, "sid": sid, "pc": px, "bq": 75, "aq": 75}
    return [d[k] for k in SIDE_KEYS]


def _parity_ctx(now, call_mid, chain_age=5.0, spot_now=26000.0):
    exp = "2026-12-29"
    F, K, r = 26100.0, 26000.0, 0.06
    T = (expiry_ts(exp) - now) / (365 * 86400)
    rows = []
    for k in (25900.0, 26000.0, 26100.0):
        p_mid = 200.0 + (26000.0 - k) * 0.5
        c_mid = p_mid + (F - k) * math.exp(-r * T)                       # parity-consistent quotes
        if k == K and call_mid is not None:
            c_mid = call_mid
        rows.append([k, _side(round(c_mid, 2), f"{int(k)}C"), _side(round(p_mid, 2), f"{int(k)}P")])
    u = {"sym": "NIFTY", "kind": "I", "spot_key": "dhan:IDX_I:13", "lot": 75, "exch": "NSE", "expiries": [exp],
         "futs": [_fut("dhan:NSE_FNO:1", "NIFTY DEC FUT", exp, F, now)]}
    chains = {("NIFTY", exp): {"ts": now - chain_age, "sum": {"spot": 26000.0}, "rows": rows}}
    return _scanctx(now, {"NIFTY": u}, chains, {}, idx={"dhan:IDX_I:13": {"last": spot_now, "ts": now}})


def test_parity_arb_finds_a_conversion_only_on_fresh_synchronous_quotes():
    now = datetime(2026, 12, 15, 4, 35, tzinfo=timezone.utc).timestamp()
    assert ParityArb().scan(_parity_ctx(now, None)) == []               # quotes obey parity: nothing to lock
    # a call 30 points rich locks ~27 points (Rs 2,000 a lot) but the four fills' charges and closing slippage leave
    # less than the Rs 587 minimum (futures STT alone is ~Rs 980 a lot): no trade
    assert ParityArb().scan(_parity_ctx(now, 330.0)) == []
    props = ParityArb().scan(_parity_ctx(now, 360.0))                    # 60 points rich
    assert len(props) == 1
    p = props[0]
    assert p.plan["kind"] == "conversion" and p.direction == 1 and p.structure == "PARITY"
    sides = {lg.inst["kind"]: (lg.side, lg.ref) for lg in p.legs}
    assert sides["FUT"][0] == "buy" and sides["PE"][0] == "buy" and sides["CE"] == ("sell", 359.5)     # crossed at the bid
    assert p.plan["net_lot"] > 587 and p.plan["arb_edge_r"] == pytest.approx(p.plan["net_lot"] / p.unit_risk, abs=1e-3)
    assert ParityArb().scan(_parity_ctx(now, 360.0, chain_age=40.0)) == []          # snapshot too old
    assert ParityArb().scan(_parity_ctx(now, 360.0, spot_now=26020.0)) == []        # the index moved since the snapshot
    conv, rev = Q.parity_locks(10.0, 10.0, 5.0, 5.0, 100.0, 105.0, 105.0, 0.0, 0.1)
    assert conv == pytest.approx(0.0) and rev == pytest.approx(0.0)


# ====================================================================== residual reversal
def test_residual_scores_find_the_planted_losers_and_winners():
    rng = np.random.default_rng(9)
    n, k = 66, 12
    rm = rng.normal(0, 0.01, n - 1)
    m = 100 * np.exp(np.concatenate([[0], np.cumsum(rm)]))
    R = rm[:, None] * rng.uniform(0.8, 1.2, k) + rng.normal(0, 0.008, (n - 1, k))
    R[-5:, 0] -= 0.02                                                    # two residual losers, two winners
    R[-5:, 2] -= 0.018
    R[-5:, 1] += 0.02
    R[-5:, 3] += 0.018
    C = 50 * np.exp(np.vstack([np.zeros(k), np.cumsum(R, 0)]))
    C[30, 5] = C[29, 5] * 0.5                                            # a split inside the window
    res5, sd5 = Q.resid_matrix(C, m)
    assert math.isnan(res5[5]) and np.isfinite(res5[[0, 1, 2, 3]]).all()
    names = [f"S{i}" for i in range(k)]
    z = Q.resid_scores(names, ["Tech"] * 6 + ["Bank"] * 6, res5, sd5)
    assert "S5" not in z and z["S0"] < -1.5 and z["S1"] > 1.5
    pick = Q.pick_basket(z, {s: 5e5 for s in z})
    assert pick is not None and set(pick[0]) == {"S0", "S2"} and set(pick[1]) == {"S1", "S3"} and pick[2] == 0.0
    assert Q.pick_basket(z, {"S0": 5e5, "S1": 5e5}) is None              # needs two on each side
    lopsided = Q.pick_basket(z, {"S0": 9e5, "S2": 9e5, "S1": 1e5, "S3": 1e5})
    assert lopsided is None                                              # long and short notionals too far apart


def _resid_world(phi, n=420, k=40, seed=11):
    rng = np.random.default_rng(seed)
    t = (datetime(2024, 1, 1, tzinfo=timezone.utc).timestamp() + 86400 * np.arange(n)).astype(np.int64)
    mlog = np.cumsum(rng.normal(0, 0.01, n))
    frames, meta = {}, {}
    for j in range(k):
        x = np.zeros(n)
        for i in range(1, n):                                           # the stock's residual price level
            x[i] = phi * x[i - 1] + rng.normal(0, 0.02)
        c = 100 * np.exp(mlog + x)
        ind = "Tech" if j < k // 2 else "Bank"
        frames[f"K{j}"] = Frame(f"K{j}", t, c, c * 1.01, c * 0.99, c, np.full(n, 1e6), False, f"S{j}", ind)
        meta[f"K{j}"] = (f"S{j}", ind)
    nm = 100 * np.exp(mlog)
    return frames, Frame("N", t, nm, nm, nm, nm, np.full(n, 1e6), False, "NIFTY", ""), meta


def test_resid_rev_replay_earns_on_planted_reversal_and_not_on_a_random_walk():
    trades = _resid_rev_backtest(*_resid_world(0.9))                    # residuals revert ~40% within five sessions
    assert len(trades) > 30 and all(tr.key == "BASKET" for tr in trades)
    assert np.mean([tr.r for tr in trades]) > 0.5
    assert all(tr.exit_t > tr.entry_t for tr in trades)
    walk = _resid_rev_backtest(*_resid_world(1.0))                      # no reversal: costs make it a loser on average
    assert len(walk) > 30 and np.mean([tr.r for tr in walk]) < 0.25


# ====================================================================== the fund with the governor
def test_shadow_agent_trades_only_the_shadow_book(tmp_path):
    wall = [TUE_1010]
    fund, s, _n, _f = _fund(tmp_path, wall)
    assert fund.gov.licence("ORB") == "SHADOW"                           # no backtest evidence: shadow first
    nav0, cash0 = fund.book.nav(), fund.book.cash
    asyncio.run(fund._consider([_prop()], SimpleNamespace(now=wall[0])))
    d = fund.decisions[-1]
    assert d["book"] == "shadow" and d["status"] == "working", d
    _trade_through(fund, s, wall, 499.90)
    assert d["status"] == "filled" and not fund.book.trades and len(fund.shadow.trades) == 1
    assert fund.book.cash == cash0 and fund.book.nav() == nav0 and fund.book.fills(10) == []
    t = next(iter(fund.shadow.trades.values()))
    assert t.risk_inr <= G.PROBATION_RISK * nav0 + 1e-6 and t.explore
    assert fund.gov.used["trades"] == 0 and fund.gov.used["shadow_by_agent"]["ORB"] == 1
    s.last, s.ts = 489.0, wall[0] + 30
    wall[0] += 30
    fund._mark(wall[0])
    asyncio.run(fund._exits(wall[0], 10 * 60 + 12))
    assert fund.shadow.closed_trades()[0]["exit_reason"] == "stop" and fund.book.closed_trades() == []
    assert "AAA" not in fund.gov.used["stopped"]                         # a shadow stop does not cool the live book
    _identity(fund.shadow)
    _identity(fund.book)
    sv = fund.shadow_view()
    assert sv["by_agent"][0]["agent"] == "ORB" and sv["by_agent"][0]["n"] == 1


def test_daily_budget_and_rising_hurdle_in_the_fund(tmp_path):
    wall = [TUE_1010]
    fund, s, _n, _f = _fund(tmp_path, wall)
    fund.gov.update_cfg({"max_trades_day": 2})
    agents = ("ORB", "VWAP_REV", "GAP_GO")
    for a in agents:
        _licence(fund, a)
    for a in agents:
        asyncio.run(fund._consider([_prop(agent=a)], SimpleNamespace(now=wall[0])))
    ds = list(fund.decisions)[-3:]
    assert [d["status"] for d in ds] == ["working", "working", "rejected"], ds
    assert "daily budget of 2" in ds[2]["why"]
    assert ds[1]["hurdle"] == pytest.approx(ds[0]["hurdle"] + G.DEFAULTS["hurdle_step"])
    assert all(d["cost_r"] is not None and d["cost_r"] < G.DEFAULTS["max_cost_r"] for d in ds)
    gv = fund.governor_view()
    assert gv["summary"]["trades"] == 2 and gv["decisions_today"]["rejected"] == 1


def test_passive_order_missed_when_price_runs_gives_back_the_budget(tmp_path):
    wall = [TUE_1010]
    fund, s, _n, _f = _fund(tmp_path, wall)
    _licence(fund)
    asyncio.run(fund._consider([_prop()], SimpleNamespace(now=wall[0])))
    d = fund.decisions[-1]
    assert fund.gov.used["trades"] == 1
    wall[0] += X.PASSIVE_S["intraday"] + 5
    s.last, s.ts = 504.0, wall[0]                                        # ran 0.4R away: not chased
    asyncio.run(fund._work_orders(wall[0], 10 * 60 + 13))
    assert d["status"] == "missed" and not fund.working and not fund.book.trades
    assert fund.gov.used["trades"] == 0 and fund.gov.used["turnover"] == 0.0
    o = fund.book.orders()[0]
    assert o["status"] == "missed" and o["is_bps"] == pytest.approx(80.0)
    ex = fund.execution_view()
    assert ex["all"]["missed"] == 1 and ex["all"]["missed_move_bps"] == pytest.approx(80.0)


def test_passive_order_escalates_when_price_stays_close(tmp_path):
    wall = [TUE_1010]
    fund, s, _n, _f = _fund(tmp_path, wall)
    _licence(fund)
    asyncio.run(fund._consider([_prop()], SimpleNamespace(now=wall[0])))
    d = fund.decisions[-1]
    wall[0] += X.PASSIVE_S["intraday"] + 5
    s.last, s.ts = 500.5, wall[0]
    asyncio.run(fund._work_orders(wall[0], 10 * 60 + 13))
    assert d["status"] == "filled" and "crossed the spread" in d["why"]
    t = next(iter(fund.book.trades.values()))
    assert t.legs["dhan:NSE_EQ:1"].avg >= 500.5                          # paid the slippage of a marketable order
    assert fund.book.orders()[0]["kind"] == "entry escalated"
    _identity(fund.book)


def test_profit_target_rests_as_a_limit_and_fills_at_the_target(tmp_path):
    wall = [TUE_1010]
    fund, s, _n, _f = _fund(tmp_path, wall)
    _licence(fund)
    asyncio.run(fund._consider([_prop()], SimpleNamespace(now=wall[0])))
    _trade_through(fund, s, wall, 499.90)
    for px, open_after in ((520.0, True), (520.05, False)):              # a touch does not fill; a tick through does
        wall[0] += 30
        s.last, s.ts = px, wall[0]
        fund._mark(wall[0])
        asyncio.run(fund._exits(wall[0], 10 * 60 + 20))
        assert bool(fund.book.trades) is open_after
    closed = fund.book.closed_trades()[0]
    assert closed["exit_reason"] == "target" and fund.book.fills(1)[0]["price"] == 520.0
    assert fund.book.orders()[0]["kind"] == "exit target limit"
    _identity(fund.book)


def test_rl_exit_policy_closes_a_trade_early_only_when_adopted(tmp_path):
    wall = [TUE_1010]
    fund, s, _n, _f = _fund(tmp_path, wall)
    _licence(fund)
    asyncio.run(fund._consider([_prop()], SimpleNamespace(now=wall[0])))
    _trade_through(fund, s, wall, 499.90)
    fund.lab = {"exit_policies": {"ORB": {"adopted": False, "policy": list(range(rl.N_STATES)), "length": 6.0}}}
    wall[0] += 310
    s.last, s.ts = 501.0, wall[0]
    fund._mark(wall[0])
    asyncio.run(fund._exits(wall[0], 10 * 60 + 16))
    assert fund.book.trades                                              # not adopted: the agent's own rules only
    fund.lab["exit_policies"]["ORB"]["adopted"] = True
    wall[0] += 310
    s.ts = wall[0]
    fund._mark(wall[0])
    asyncio.run(fund._exits(wall[0], 10 * 60 + 21))
    assert not fund.book.trades and fund.book.closed_trades()[0]["exit_reason"].startswith("RL exit policy")


def test_basket_stop_in_r_closes_every_leg(tmp_path):
    wall = [TUE_1010]
    fund, s, _n, f = _fund(tmp_path, wall)
    _licence(fund, "RESID_REV")
    inst = {"key": "dhan:NSE_FNO:500", "sym": "NIFTY DEC FUT", "kind": "FUT", "product": "FUT", "lot": 75, "und": "NIFTY",
            "expiry": "2026-12-29", "index": True, "spot_key": "dhan:IDX_I:13"}
    p = Proposal("RESID_REV", "RESID_REV", "BASKET", 1, [LegSpec(inst, "buy", 75, 26100.0, src="live")], 0.015 * 26100 * 75,
                 1.0, "test basket", {"stop_r": -1.0}, p_raw=0.7, max_n=1)
    asyncio.run(fund._consider([p], SimpleNamespace(now=wall[0])))
    d = fund.decisions[-1]
    assert d["status"] == "filled", d                                    # multi-leg structures cross at once (no legging)
    wall[0] += 30
    f.last, f.ts = 25650.0, wall[0]
    fund._mark(wall[0])
    asyncio.run(fund._exits(wall[0], 10 * 60 + 12))
    closed = fund.book.closed_trades()[0]
    assert closed["exit_reason"] == "stop: loss reached 1R" and closed["r"] <= -1.0
    _identity(fund.book)


def test_rl_gate_acts_only_when_validated_out_of_sample(tmp_path):
    ok = {"base_r": -0.1, "kept_r": 0.2, "kept_share": 0.5, "t_vs_all": 2.5}
    assert rl.gate_validated(ok)
    assert not rl.gate_validated({**ok, "t_vs_all": 1.9})
    assert not rl.gate_validated({**ok, "kept_share": 0.05})          # a gate that keeps almost nothing is not evidence
    assert not rl.gate_validated({**ok, "kept_r": -0.2})
    assert not rl.gate_validated(None) and not rl.gate_validated({**ok, "kept_r": None})
    wall = [TUE_1010]
    fund, *_ = _fund(tmp_path, wall)
    m = rl.LinTS()
    for _ in range(50):
        m.update(rl.context({"mkt_up": 1.0}, 1, None), -1.0)
    fund.rl_gate["ORB"] = m
    p = _prop()
    fund.rl_report = {"gates": {"ORB": {"acting": False}}}
    assert fund._rl_gate(p, 611, 0.05) is None                         # ready but not validated: learning only
    fund.rl_report = {"gates": {"ORB": {"acting": True}}}
    g = fund._rl_gate(p, 611, 0.05)
    assert g is not None and g["mean"] < 0


def test_restart_keeps_a_zero_day_start_and_does_not_rerun_the_close(tmp_path):
    wall = [TUE_1010]
    fund, *_ = _fund(tmp_path, wall)
    fund.book.kv_set("day_start_charges", 0.0)
    fund.book.kv_set("charges_total", 1234.0)                           # charges paid since the day began
    fund.book.kv_set("post_day", "2026-12-15")
    again, *_ = _fund(tmp_path, wall)                                  # same data directory: a gateway restart
    assert again.book.charges_total == 1234.0
    assert again.day_start_charges == 0.0 and again.sched["post"] == "2026-12-15"
    assert again._pnl()["day_charges"] == 1234.0


def test_agents_and_governor_views_carry_licences(tmp_path):
    wall = [TUE_1010]
    fund, *_ = _fund(tmp_path, wall)
    av = fund.agents_view()["agents"]
    assert len(av) == 23 and all(a["licence"]["lic"] in G.LICENCES for a in av)
    ids = {a["id"] for a in av}
    assert {"CAL_SPREAD", "PARITY_ARB", "RESID_REV"} <= ids
    gv = fund.governor_view()
    row = next(r for r in gv["agents"] if r["id"] == "PARITY_ARB")
    assert row["lic"] == "PROBATION" and row["need"] == G.LIVE_N
    assert fund.rl_view()["ctx_names"] == list(rl.CTX_NAMES)
    assert cio.EXPLORE_N == 25                                           # LIVE sizing treats the record as past exploration
