"""CIO desk (#/cio): idea triage, decision attribution and counterfactual replay, signal decay, thesis book, overlap
allocator, hedge lab, data lineage recall, stop lab, executable SVI surface and package pricer; the fund hooks and the
gateway routes. Research/paper only: the package must not reach a broker, an HTTP client or an AI client."""
from __future__ import annotations

import ast
import asyncio
import math
import time
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from fastapi.testclient import TestClient

from nexus.app import create_app
from nexus.cio import attrib as A
from nexus.cio import hedgelab as H
from nexus.cio import lineage as L
from nexus.cio import overlap as O
from nexus.cio import stoplab as SL
from nexus.cio import surface as SV
from nexus.cio import thesis as TH
from nexus.cio.desk import CioDesk, clean, merge5
from nexus.cio.store import CioStore
from nexus.cio.triage import IDEAS, VERDICTS, triage_view
from nexus.masterai.costs import breakdown, fill_price, slip_bps
from nexus.options import bs_price

from .conftest import make_settings
from .test_masterai import _fund, _licence, _prop, _trade_through

CIO_DIR = Path(__file__).resolve().parents[1] / "nexus" / "cio"
DAY = 86400
IST_S = 19800


def ist(y, mo, d, hh, mm) -> float:
    """Epoch seconds of an IST wall time."""
    return datetime(y, mo, d, hh, mm, tzinfo=timezone.utc).timestamp() - IST_S


def utc_day(y, mo, d) -> float:
    return datetime(y, mo, d, tzinfo=timezone.utc).timestamp()


# ====================================================================== safety
def test_cio_package_has_no_broker_network_or_ai_imports():
    banned = ("nexus.dhan", "dhanhq", "httpx", "requests", "websockets", "anthropic", "urllib.request", "socket", "aiohttp",
              "nexus.masterai.llm", "nexus.masterai.fund", "nexus.paper")
    files = list(CIO_DIR.glob("*.py"))
    assert len(files) >= 10
    for py in files:
        tree = ast.parse(py.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            names = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                names = [("nexus." + mod) if node.level == 2 else ("nexus.cio." + mod) if node.level == 1 else mod]
                names += [f"{names[0]}.{a.name}" for a in node.names]
            for n in names:
                assert not any(n == b or n.startswith(b + ".") for b in banned), f"{py.name} imports {n}"
        src = py.read_text(encoding="utf-8").lower()
        assert "place_order" not in src and "/orders" not in src


# ====================================================================== triage
def test_triage_covers_all_48_ideas_once_with_reasons():
    nums = [i[0] for i in IDEAS]
    assert sorted(nums) == list(range(1, 49))
    v = triage_view()
    assert v["total"] == 48 and sum(v["counts"].values()) == 48
    assert set(v["counts"]) <= set(VERDICTS)
    for row in v["rows"]:
        assert row["verdict"] in VERDICTS and len(row["reason"]) > 20, row
        if row["verdict"] in ("BUILT_NOW", "ALREADY_BUILT"):
            assert row["where"], row
    built = {r["n"] for r in v["rows"] if r["verdict"] == "BUILT_NOW"}
    assert {3, 23, 28, 40, 42, 43, 46, 47, 48} <= built


# ====================================================================== decision categories and opportunities
@pytest.mark.parametrize("status,why,cat", [
    ("filled", "trade #12 (marketable order)", "filled"),
    ("working", "passive buy limit", "working"),
    ("missed", "timed out and the price ran away", "missed passive order"),
    ("rejected", "agent already has 5 open trades", "agent at capacity"),
    ("rejected", "fund already has 40 open trades", "risk: max open trades"),
    ("rejected", "round-trip costs are 31% of the risk (limit 15%)", "cost gate"),
    ("rejected", "overlap allocator: same bet as A, C", "overlap allocator"),
    ("rejected", "RL gate: in this context the learned net R is -0.20", "RL gate"),
    ("rejected", "benched by the owner", "benched by the owner"),
    ("rejected", "something new", "other"),
])
def test_category(status, why, cat):
    assert A.category(status, why) == cat


def test_opportunities_collapse_repeats_and_prefer_the_fill():
    base = {"day": "2026-12-15", "agent": "ORB", "sym": "AAA", "structure": "EQ_MIS", "dir": 1, "book": "live"}
    ds = [{**base, "did": "1", "ts": 1.0, "status": "rejected", "why": "x", "cat": "cost gate"},
          {**base, "did": "2", "ts": 2.0, "status": "rejected", "why": "x", "cat": "cost gate"},
          {**base, "did": "3", "ts": 3.0, "status": "filled", "why": "trade #4", "cat": "filled"},
          {**base, "did": "4", "ts": 1.5, "sym": "BBB", "status": "rejected", "why": "x", "cat": "agent at capacity"}]
    ops = A.opportunities(ds)
    assert len(ops) == 2
    aaa = next(o for o in ops if o["sym"] == "AAA")
    assert aaa["did"] == "3" and aaa["outcome"] == "filled" and aaa["repeats"] == 3
    assert aaa["cats_seen"] == {"cost gate": 2, "filled": 1}
    assert A.representative([ds[1], ds[0]])["did"] == "1"
    assert A.group_key(ds[0]) == A.group_key(ds[2])


# ====================================================================== path replay
def _bars5(start: float, rows: list[tuple]) -> np.ndarray:
    return np.asarray([[start + 300 * i, *r, 1000.0] for i, r in enumerate(rows)], float)


TS = ist(2026, 12, 15, 10, 0)


def test_walk_intraday_target_needs_a_trade_through_and_stop_is_checked_first():
    b = _bars5(TS, [(100, 101, 99.5, 100.5), (100.5, 104, 100, 103), (103, 104.5, 102, 104)])
    res = A.walk_intraday(b, TS, 1, 98.0, 104.0, None)
    assert res["state"] == "final" and res["why"] == "target" and res["px"] == 104.0 and res["t"] == TS + 600
    b = _bars5(TS, [(100, 101, 99.5, 100.5), (100.5, 106, 97.0, 103)])      # both touched: the stop counts first
    assert A.walk_intraday(b, TS, 1, 98.0, 104.0, None)["why"] == "stop"


def test_walk_intraday_gap_time_eod_and_running():
    b = _bars5(TS, [(100, 101, 99.5, 100.5), (97.0, 98.5, 96.5, 98)])
    res = A.walk_intraday(b, TS, 1, 98.0, None, None)
    assert res["why"] == "stop (gap)" and res["px"] == 97.0 and res["stop"]
    b = _bars5(TS, [(100, 101, 99.5, 100.5), (100.5, 101, 100, 100.8), (100.8, 101, 100, 100.9)])
    res = A.walk_intraday(b, TS, 1, 95.0, None, TS + 600)
    assert res["why"] == "time" and res["px"] == 100.8
    n = (15 * 60 + 15 - 10 * 60) // 5                            # 10:00 .. 15:10 bars
    b = _bars5(TS, [(100, 100.5, 99.8, 100.2)] * n)
    res = A.walk_intraday(b, TS, 1, 95.0, 110.0, None)
    assert res["state"] == "final" and res["why"].startswith("intraday square-off")
    res = A.walk_intraday(b[:10], TS, 1, 95.0, 110.0, None)
    assert res["state"] == "running"
    assert A.walk_intraday(None, TS, 1, 95.0, None, None)["state"] == "na"


def _daily(day0: float, rows: list[tuple]) -> np.ndarray:
    return np.asarray([[day0 + DAY * i, *r, 1e5] for i, r in enumerate(rows)], float)


D0 = utc_day(2026, 12, 15)
TS_EOD = ist(2026, 12, 15, 15, 20)


def test_walk_generic_swing_trail_gap_and_session_limit():
    d = _daily(D0, [(100, 101, 99, 100), (100, 110, 100, 110), (110, 120, 110, 120), (119, 119.5, 113, 115)])
    res = A.walk_generic_swing(d, TS_EOD, 1, 95.0, None, 10, 5.0)
    assert res["why"] == "stop" and res["px"] == pytest.approx(114.0) and res["sessions"] == 3     # trail 120 x 0.95
    d = _daily(D0, [(100, 101, 99, 100), (94, 96, 93, 95)])
    res = A.walk_generic_swing(d, TS_EOD, 1, 95.0, 110.0, 10, None)
    assert res["why"] == "stop (gap)" and res["px"] == 94.0
    d = _daily(D0, [(100, 101, 99, 100)] + [(100, 101, 99, 100.5)] * 3)
    res = A.walk_generic_swing(d, TS_EOD, 1, 95.0, 110.0, 3, None)
    assert res["why"] == "time" and res["sessions"] == 3 and res["px"] == 100.5
    res = A.walk_generic_swing(d[:2], TS_EOD, 1, 95.0, 110.0, 3, None)
    assert res["state"] == "running" and res["sessions"] == 1
    s = A.walk_generic_swing(_daily(D0, [(100, 101, 99, 100), (100, 100, 89, 90)]), TS_EOD, -1, 105.0, 90.0, 5, None)
    assert s["why"] == "target" and s["px"] == 90.0                 # short: target below


def test_walk_library_swing_uses_the_library_exit_rules():
    d = _daily(D0, [(100, 101, 99, 100), (100, 102, 99.5, 101), (101, 102, 100, 101.5), (101.5, 103, 101, 102)])
    res = A.walk_library_swing(d, TS_EOD, 1, 100.0, {"stop": 95.0, "target": None, "max_bars": 3})
    assert res["state"] == "final" and res["why"] == "time" and res["px"] == 102.0 and res["sessions"] == 3
    res = A.walk_library_swing(d, TS_EOD, 1, 100.0, {"stop": 99.8, "max_bars": 10})
    assert res["why"] == "stop" and res["stop"] and res["px"] == 99.8


def _dec(structure="EQ_CNC", side="buy", product="CNC", kind="EQ", ref=100.0, n=10, plan=None, agent="X", unit_risk=5.0,
         spot=None, ts=TS_EOD):
    return {"ts": ts, "structure": structure, "agent": agent, "n": n, "day": "2026-12-15",
            "snap": {"legs": [{"side": side, "product": product, "kind": kind, "ref": ref, "bid": None, "ask": None, "units": 1,
                               "spot_key": "k", "spot": spot if spot is not None else ref}],
                     "unit_risk": unit_risk, "plan": plan or {"stop": 95.0, "target": 110.0, "max_sessions": 5}}}


def test_counterfactual_r_is_net_of_charges_at_three_entry_prices():
    d = _daily(D0, [(100, 101, 99, 100), (101, 111, 100.5, 108)])
    st, cf = A.counterfactual(_dec(), None, d, nav=5e6, library=set())
    assert st == "final" and cf["exit"] == "target" and cf["exit_px"] == 110.0      # a resting target fills at its limit
    base = fill_price(100.0, "buy", "CNC")
    worst = base * (1 + 2 * slip_bps("CNC") / 1e4)
    for key, e in (("r_best", 100.0), ("r", base), ("r_worst", worst)):
        ch = breakdown("buy", 10, e, "delivery")["total"] + breakdown("sell", 10, 110.0, "delivery")["total"]
        assert cf[key] == pytest.approx(((110.0 - e) * 10 - ch) / 50.0, abs=1e-4), key
    assert cf["r_best"] > cf["r"] > cf["r_worst"]
    assert cf["sized"] and cf["n"] == 10


def test_counterfactual_unsized_futures_and_options():
    d = _daily(D0, [(100, 101, 99, 100), (100, 100.5, 94, 95)])
    st, cf = A.counterfactual(_dec(n=0), None, d, nav=5e6, library=set())
    assert st == "final" and not cf["sized"] and cf["n"] == int(A.NOMINAL_RISK * 5e6 // 5.0)
    assert cf["exit"] == "stop" and cf["r"] < -1.0                   # a stop costs a bit more than 1R after slippage
    fut = _dec(structure="FUT", product="FUT", kind="FUT", ref=101.0, spot=100.0, plan={"stop": 96.0, "target": 111.1})
    d = _daily(D0, [(100, 101, 99, 100), (101, 110.5, 100, 108)])  # underlying high 110.5 x 1.01 = 111.6 > target
    st, cf = A.counterfactual(fut, None, d, nav=5e6, library=set())
    assert st == "final" and cf["ratio"] == pytest.approx(1.01) and cf["exit_px"] == pytest.approx(111.1)
    assert "underlying" in cf["method"]
    opt = _dec(structure="STRADDLE", product="OPT", kind="CE")
    assert A.counterfactual(opt, None, d, nav=5e6, library=set())[0] == "na"
    nofut = _dec(structure="FUT", product="FUT", kind="FUT", spot=None)
    nofut["snap"]["legs"][0]["spot"] = None
    assert A.counterfactual(nofut, None, d, nav=5e6, library=set())[0] == "na"


def test_counterfactual_intraday_on_5_minute_bars():
    dec = _dec(structure="EQ_MIS", product="MIS", plan={"stop": 98.0, "target": 104.0, "eod": True}, unit_risk=2.0, ts=TS)
    b = _bars5(TS, [(100, 101, 99.5, 100.5), (100.5, 104.5, 100, 104)])
    st, cf = A.counterfactual(dec, b, None, nav=5e6, library=set())
    assert st == "final" and cf["exit"] == "target" and cf["method"].startswith("5-minute")


# ====================================================================== summaries
def test_summarize_cf_verdicts_need_sessions_and_t():
    rng = np.random.default_rng(1)
    opps = []
    for i in range(8):
        for _ in range(3):
            opps.append({"outcome": "cost gate", "day": f"d{i}", "agent": "ORB", "cf_state": "final",
                         "cf": {"r": float(-0.6 + rng.normal(0, 0.1)), "r_best": -0.5, "r_worst": -0.7}})
    for i in range(3):
        opps.append({"outcome": "hurdle", "day": f"d{i}", "agent": "VWAP", "cf_state": "final", "cf": {"r": 2.0}})
    opps.append({"outcome": "hurdle", "day": "d9", "agent": "VWAP", "cf_state": "running", "cf": {}})
    opps.append({"outcome": "timing", "day": "d9", "agent": "VWAP", "cf_state": "na", "cf": {}})
    s = A.summarize_cf(opps)
    g = {x["cat"]: x for x in s["by_gate"]}
    assert g["cost gate"]["verdict"].startswith("saved money") and g["cost gate"]["sessions"] == 8 and g["cost gate"]["t"] < -2
    assert g["hurdle"]["verdict"] == "too few sessions" and g["hurdle"]["running"] == 1
    assert g["hurdle"]["t"] is None                                   # 3 sessions: no t shown (it would read 0 or huge)
    assert g["timing"]["n"] == 0 and g["timing"]["na"] == 1
    assert {a["agent"] for a in s["by_agent"]} == {"ORB", "VWAP"}


def test_calibration_matches_replay_to_the_real_trade():
    opps = [{"outcome": "filled", "cf_state": "final", "why": "trade #7 (marketable order)", "book": "live", "cf": {"r": 1.2}},
            {"outcome": "filled", "cf_state": "final", "why": "shadow trade #3: passive", "book": "shadow", "cf": {"r": -1.0}}]
    c = A.calibration(opps, {("live", 7): 1.0, ("shadow", 3): -0.9})
    assert c["n"] == 2 and c["mean_diff_r"] == pytest.approx(0.05) and c["mae_r"] == pytest.approx(0.15)


def test_decompose_identity_signal_plus_execution_plus_charges():
    trade = {"risk_inr": 1000.0}
    fills = [{"side": "buy", "qty": 10, "price": 101.0, "ref": 100.0, "charges": 5.0},
             {"side": "sell", "qty": 10, "price": 109.0, "ref": 110.0, "charges": 6.0}]
    d = A.decompose(trade, fills)
    assert d["signal_r"] == pytest.approx(0.1) and d["exec_r"] == pytest.approx(-0.02) and d["charges_r"] == pytest.approx(-0.011)
    assert d["net_r"] == pytest.approx(d["signal_r"] + d["exec_r"] + d["charges_r"])
    assert A.decompose({"risk_inr": 0}, fills) is None


def test_markouts_signed_in_bp_and_r():
    b = _bars5(TS, [(100, 101, 99.5, 100.5)] + [(100.5, 101, 100, 101.0)] * 6)
    d = _daily(D0, [(100, 102, 99, 101), (101, 103, 100, 102), (102, 103, 101, 102.5), (102, 104, 101, 103)])
    mk = A.markouts(1, 100.0, TS, 2.0, b, d)
    assert mk["5m"]["bps"] == pytest.approx(50.0) and mk["30m"]["bps"] == pytest.approx(100.0)
    assert mk["close"]["r"] == pytest.approx(0.5) and mk["1d"]["bps"] == pytest.approx(200.0) and mk["3d"]["bps"] == pytest.approx(300.0)
    short = A.markouts(-1, 100.0, TS, 2.0, b, d)
    assert short["1d"]["bps"] == pytest.approx(-200.0)


def test_summarize_decay_groups_by_agent_and_book():
    rows = [{"agent": "ORB", "book": "live", "day": f"d{i}", "signal_r": 0.2, "exec_r": -0.05, "charges_r": -0.1, "net_r": 0.05,
             "forecast": 0.15, "mk": {"5m": {"r": 0.1, "bps": 5.0}}} for i in range(4)]
    out = A.summarize_decay(rows, {"agents": {"ORB": {"avg_r": 0.25, "n": 300}}})
    o = out[0]
    assert o["n"] == 4 and o["net_r"] == pytest.approx(0.05) and o["forecast_bias"] == pytest.approx(-0.10)
    assert o["lab_gap"] == pytest.approx(-0.20) and o["markouts"]["5m"]["n"] == 4
    assert o["sessions"] == 4 and o["t"] is None                       # below 5 sessions the t is withheld
    rows += [{**rows[0], "day": "d9", "net_r": 0.15}]
    assert A.summarize_decay(rows)[0]["t"] == pytest.approx(A.clustered_t([x["net_r"] for x in rows],
                                                                           [x["day"] for x in rows])["t"], abs=0.01)
    assert A.shown_t({"t": 0.0, "groups": 1}) is None and A.shown_t(None) is None


# ====================================================================== thesis book
def _closes_trend(n=80, up=True):
    return np.asarray([100 + (i if up else -i) * 0.5 for i in range(n)], float)


def test_invalidation_rules():
    c = _closes_trend()
    assert TH.rule_trend(c, 70, "")[0] == "ok"
    c2 = np.r_[c, [c[-1] * 0.85]]
    assert TH.rule_trend(c2, 70, "")[0] == "broken"
    hist = np.r_[np.full(200, 100.0), np.linspace(100, 120, 60)]
    entry = len(hist) - 10
    assert TH.rule_breakout(hist, entry, "52-week high 115.00")[0] == "ok"
    fail = np.r_[hist, [95.0]]
    assert TH.rule_breakout(fail, entry, "")[0] == "broken"
    mr = np.r_[np.linspace(80, 120, 220), [118, 116, 114, 113, 112]]
    assert TH.rule_rsi2(mr, 220, "")[0] == "ok"
    assert TH.rule_rsi2(np.r_[mr, [125.0]], 220, "")[0] == "done"


def _trade(mark=94.0, avg=100.0, qty=100, plan=None, agent="TREND_PULLBACK", structure="EQ_CNC", risk=500.0):
    return {"id": 1, "book": "live", "agent": agent, "sym": "AAA", "structure": structure, "side": 1, "opened": TS_EOD,
            "thesis": "pullback", "plan": plan or {"stop": 95.0, "target": 110.0, "max_bars": 15, "bars_held": 3}, "p": {},
            "features": {"vix": 13.0}, "risk_inr": risk, "net": (mark - avg) * qty, "p_win": 0.5,
            "legs": [{"key": "k", "kind": "EQ", "product": "CNC", "und": "AAA", "qty": qty, "avg": avg, "mark": mark}]}


def _card(t, **kw):
    args = dict(mark_nifty=101.0, nifty_entry=100.0, beta=1.2, closes=None, entry_idx=None, exits=[], lineage=None,
                regime_now={"label": "up-lowvol"}, today=0, sessions_since=3)
    args.update(kw)
    return TH.card(t, **args)


def test_thesis_card_levels_split_and_status():
    c = _card(_trade())
    assert c["status"] == "BROKEN" and c["to_stop_r"] == pytest.approx(-0.2)
    assert c["split"]["market"] == pytest.approx(100 * 100 * 1.2 * 0.01) and c["split"]["residual"] == pytest.approx(-600 - 120)
    ok = _card(_trade(mark=104.0))
    assert ok["status"] == "INTACT" and ok["to_target_r"] == pytest.approx(1.2) and ok["progress"] == pytest.approx(0.4)
    near = _card(_trade(mark=96.0))
    assert near["status"] == "WATCH" and any("from the stop" in r for r in near["reasons"])
    exp = _card(_trade(mark=101.0, plan={"stop": 95.0, "target": 110.0, "max_bars": 5, "bars_held": 5}))
    assert exp["status"] == "EXPIRED"
    arb = _card(_trade(structure="CARRY", agent="CARRY_ARB"))
    assert "does not apply" in arb["split"]["why"]
    lin = _card(_trade(mark=104.0), lineage={"status": "ADJUSTED", "summary": "factor 0.5", "flags": []})
    assert lin["status"] == "WATCH" and "adjusted" in lin["reasons"][-1]


def test_leg_exit_stress_costs_more_and_book_view_orders_by_attention():
    leg = {"qty": 1000, "mark": 500.0, "product": "CNC", "kind": "EQ"}
    e = TH.leg_exit(leg, adv=2e7, sigma=0.02, crowd=3, quote=None)
    assert e["cost_stress"] > e["cost_now"] > 0 and e["days_stress"] > e["days"] > 0
    opt = TH.leg_exit({"qty": -65, "mark": 100.0, "product": "OPT", "kind": "PE"}, None, None, 1, {"bid": 99.0, "ask": 101.0})
    assert opt["spread_inr"] == pytest.approx(65.0) and opt["cost_stress"] > opt["cost_now"]
    cards = [_card(_trade(mark=104.0), exits=[e]), _card(_trade(mark=94.0), exits=[e])]
    cards[1]["id"] = 2
    bv = TH.book_view(cards)
    assert cards[0]["id"] == 2 and bv["counts"]["BROKEN"] == 1 and bv["exit_stress"] > bv["exit_now"]


# ====================================================================== overlap allocator
@pytest.fixture(scope="module")
def market():
    rng = np.random.default_rng(7)
    n = 300
    m = rng.normal(0, 0.012, n)
    t0 = utc_day(2025, 6, 2)

    def mk(ret):
        c = 100 * np.cumprod(1 + ret)
        return np.column_stack([t0 + DAY * np.arange(n), c, c * 1.01, c * 0.99, c, np.full(n, 1e6)])

    daily = {"NIFTY": mk(m)}
    for nm in "ABC":
        daily[nm] = mk(m + rng.normal(0, 0.003, n))
    for nm in "DEFG":
        daily[nm] = mk(rng.normal(0, 0.01, n))
    return daily


def test_book_risk_contributions_sum_to_book_volatility(market):
    R, kept, mret = O.aligned_returns(market, ["A", "C", "D", "E"], market["NIFTY"])
    br = O.book_risk(np.full(4, 5e5), R, kept, mret)
    assert sum(r["rc_inr"] for r in br["rows"]) == pytest.approx(br["sigma"], rel=1e-3)
    assert br["clusters"][0]["members"] == ["A", "C"] and 1 < br["eff_bets"] < 4
    assert {r["und"]: r["beta"] for r in br["rows"]}["A"] > 0.8


def test_allocator_verdicts(market):
    ref = market["NIFTY"]
    book = {"A": 5e5, "C": 5e5, "D": 5e5, "E": 5e5}
    v = O.judge(book_w=book, cand="B", cand_inr=5e5, structure="EQ_CNC", daily=market, ref=ref, nav=1e9)
    assert v["action"] == "veto" and "same bet" in v["why"] and v["rho"] >= O.RHO_SAME
    assert O.judge(book_w=book, cand="B", cand_inr=-5e5, structure="EQ_CNC", daily=market, ref=ref, nav=1e9)["action"] == "add"
    small = {"D": 1e5, "E": 1e5, "F": 1e5, "G": 1e5}
    v = O.judge(book_w=small, cand="A", cand_inr=4e6, structure="EQ_CNC", daily=market, ref=ref, nav=5e6)
    assert v["action"] == "veto" and "net beta" in v["why"]
    v = O.judge(book_w={"D": 1e5, "E": 1e5, "F": 1e5}, cand="G", cand_inr=2e6, structure="EQ_CNC", daily=market, ref=ref, nav=1e9)
    assert v["action"] == "trim" and 0 < v["scale"] < 1
    v = O.judge(book_w={"A": 5e5}, cand="B", cand_inr=5e5, structure="EQ_CNC", daily=market, ref=ref, nav=1e9)
    assert v["action"] == "add" and "too small" in v["why"]           # risk shares need a book of 4+ names
    assert O.judge(book_w=book, cand="B", cand_inr=5e5, structure="CARRY", daily=market, ref=ref, nav=1e9)["action"] == "add"
    assert O.judge(book_w=book, cand="ZZZ", cand_inr=5e5, structure="EQ_CNC", daily=market, ref=ref, nav=1e9)["action"] == "n/a"


# ====================================================================== hedge lab
def _book_one(qty=1000, spot=3000.0, beta=1.0):
    legs = [{"inst": {"und": "AAA", "kind": "EQ", "index": False}, "qty": qty, "mark": spot}]
    return {"legs": legs, "spots": {"AAA": spot}, "betas": {"AAA": beta}, "index_unds": set(), "returns": None,
            "ret_scale": qty * spot}


def _nifty_chain(spot, now, iv=0.12, days=7.0, lot=75):
    T = days / 365
    rows = []
    for k in np.arange(spot - 2000, spot + 2001, 100.0):
        c, p = bs_price(spot, k, T, 0.06, 0.012, iv, "C"), bs_price(spot, k, T, 0.06, 0.012, iv, "P")
        rows.append((float(k), {"bid": round(c * 0.98, 2), "ask": round(c * 1.02 + 0.1, 2), "ltp": c, "iv": iv * 100, "vol": 10},
                     {"bid": round(p * 0.98, 2), "ask": round(p * 1.02 + 0.1, 2), "ltp": p, "iv": iv * 100, "vol": 10}))
    return {"rows": rows, "exp": "2026-12-22", "exp_ts": now + days * DAY, "now": now, "lot": lot}


def test_beta_delta_and_futures_lot_rounding():
    now = time.time()
    b = _book_one(beta=1.2)
    assert H.beta_delta(b["legs"], b["spots"], b["betas"], now, 0.06, lambda x: 0.01) == pytest.approx(1.2 * 3e6)
    mk = {"NIFTY": {"spot": 25000.0, "lot": 75, "fut": {"price": 25000.0, "lot": 75, "expiry": "x", "key": "k"}}}
    hs = H.build_hedges(3e6, mk, None, 3e6, 0.06, 0.012)
    fut = next(h for h in hs if h["id"] == "nifty_fut")
    assert fut["legs"][0]["qty"] == -150                               # 1.6 lots rounds to 2
    tiny = next(h for h in H.build_hedges(4e5, mk, None, 4e5, 0.06, 0.012) if h["id"] == "nifty_fut")
    assert tiny["legs"][0]["qty"] == -75 and "over-hedges" in tiny["notes"][0]


def test_replay_futures_hedge_pays_variation_margin():
    now = time.time()
    b = _book_one()
    mk = {"NIFTY": {"spot": 25000.0, "lot": 75, "fut": {"price": 25000.0, "lot": 75, "expiry": "x", "key": "k"}}}
    h = next(x for x in H.build_hedges(3e6, mk, None, 3e6, 0.06, 0.012) if x["id"] == "nifty_fut")
    gap = dict((s, st) for s, _l, st in H.SCENARIOS)["gap"]
    res = H.replay(b, h, gap, mk, now, 0.06, 0.012, lambda x: 0.01, 14.0)
    ch_in = breakdown("sell", 150, 25000.0, "futures")["total"]
    assert res["book"] == pytest.approx(-90000.0)
    assert res["steps"][0]["cash"] == pytest.approx(150 * 25000 * 0.03 - ch_in, abs=1.0)    # the hedge's VM arrives
    assert res["hedge"] > 0 and res["net"] > res["book"]


def test_hedge_lab_compares_option_and_futures_hedges():
    now = time.time()
    b = _book_one()
    mk = {"NIFTY": {"spot": 25000.0, "lot": 75, "fut": {"price": 25050.0, "lot": 75, "expiry": "x", "key": "k"},
                    "chain": _nifty_chain(25000.0, now)}}
    out = H.lab(b, mk, now, 0.06, 0.012, lambda x: 0.01, 14.0)
    ids = [h["id"] for h in out["hedges"]]
    assert ids == ["none", "nifty_fut", "atm", "otm", "spread", "collar"]
    rows = {h["id"]: h for h in out["hedges"]}
    assert rows["none"]["scen"]["crash"]["book"] < 0
    assert rows["atm"]["scen"]["gap"]["hedge"] > 0 and rows["atm"]["rally_cost"] < 0 and rows["atm"]["theta_day"] < 0
    assert rows["atm"]["worst"] > rows["none"]["worst"]
    assert rows["nifty_fut"]["cash_need"] > 0 and rows["atm"]["upfront"]["premium"] > 0
    assert rows["collar"]["upfront"]["premium"] < rows["atm"]["upfront"]["premium"]      # the sold call pays for part
    assert len(out["scenarios"]) == 7 and out["assumptions"]


# ====================================================================== lineage
def _hist(n=40, f=1.0):
    t0 = utc_day(2026, 10, 1)
    return np.asarray([[t0 + DAY * i, 100 * f + i, 101 * f + i, 99 * f + i, 100.5 * f + i, 1e5] for i in range(n)], float)


def test_lineage_fingerprint_and_recall_states():
    a = _hist()
    eday = int(a[-1, 0] // DAY) + 1
    fp = L.fingerprint(a, eday)
    assert len(fp["bars"]) == L.N_BARS and fp["fp"] == L.fingerprint(a.copy(), eday)["fp"]
    assert L.compare(fp["bars"], a)["status"] == "OK"
    b = a.copy()
    b[-3, 4] *= 1.01
    c = L.compare(fp["bars"], b)
    assert c["status"] == "CORRECTED" and c["max_rel"] == pytest.approx(0.01, abs=1e-4)
    adj = _hist(f=0.5)
    adj[:, 1:5] = a[:, 1:5] * 0.5
    c = L.compare(fp["bars"], adj)
    assert c["status"] == "ADJUSTED" and c["factor"] == pytest.approx(0.5)
    assert L.compare(fp["bars"], a[:5])["status"] == "MISSING"


def test_stale_flags_use_the_market_calendar():
    a = _hist()
    nifty = _hist(n=42)
    eday = int(nifty[-1, 0] // DAY) + 1
    assert "stale input" in L.stale_flags(a, nifty, eday)[0]
    assert L.stale_flags(nifty, nifty, eday) == []
    assert L.stale_flags(None, nifty, eday)


# ====================================================================== stop lab
def test_confirmed_pivot_is_only_known_three_sessions_later():
    x = np.array([5, 4, 3, 2, 1, 2, 3, 4, 5, 6, 7.0])
    k = SL.confirmed_pivots(x, 3, True)
    assert np.isnan(k[:7]).all() and (k[7:] == 1.0).all()


def test_stop_lab_on_a_synthetic_history():
    rng = np.random.default_rng(3)
    n = 700
    c = 500 * np.cumprod(1 + rng.normal(0.0004, 0.015, n))
    o = np.r_[c[0], c[:-1]] * (1 + rng.normal(0, 0.003, n))
    h = np.maximum(o, c) * (1 + np.abs(rng.normal(0, 0.006, n)))
    lo = np.minimum(o, c) * (1 - np.abs(rng.normal(0, 0.006, n)))
    d = np.column_stack([utc_day(2023, 1, 2) + DAY * np.arange(n), o, h, lo, c, np.full(n, 1e5)])
    res = SL.stop_lab(d, hold=20)
    assert len(res["today"]) == 11 and len(res["rows"]) == 11
    for r in res["rows"]:
        if r.get("n_eff"):
            assert r["p_target"] + r["p_stop"] + r["p_time"] == pytest.approx(1.0, abs=0.002)
            assert r["ci"][0] < r["mean_r"] < r["ci"][1] and r["n_eff"] == pytest.approx(r["n"] / 20, abs=0.1)
    atr2 = next(t for t in res["today"] if t["name"] == "2 x ATR")
    assert atr2["dist_atr"] == pytest.approx(2.0) and atr2["qty"] == int(10_000 // (res["close"] - atr2["stop"]))
    assert "not a forecast" in res["note"]
    assert "error" in SL.stop_lab(d[:50])


# ====================================================================== executable surface and pricer
S0, R0, T30 = 25000.0, 0.06, 30 / 365
SVI_TRUE = dict(a=0.0012, b=0.012, rho=-0.5, m=0.01, s=0.06)


def _svi_chain(par=SVI_TRUE, T=T30, scale=1.0):
    F = S0 * math.exp(R0 * T)
    rows = []
    for K in np.arange(22000, 28100, 100.0):
        iv = math.sqrt(SV.svi_w(math.log(K / F), **par) / T) * scale
        c, p = bs_price(S0, K, T, R0, 0.0, iv, "C"), bs_price(S0, K, T, R0, 0.0, iv, "P")

        def q(x):
            return {"bid": round(max(x * 0.99 - 0.05, 0.0), 2), "ask": round(x * 1.01 + 0.05, 2), "ltp": round(x, 2),
                    "iv": iv * 100, "vol": 100, "oi": 1000, "bq": 650, "aq": 650}
        rows.append((float(K), q(c), q(p)))
    return rows, F


def test_svi_fit_recovers_a_planted_smile_and_the_forward():
    rows, F = _svi_chain()
    fit = SV.slice_fit(rows, S0, T30, R0)
    assert fit["fsrc"] == "put-call parity" and fit["F"] == pytest.approx(F, rel=1e-5)
    assert fit["butterfly_ok"] and fit["inside_share"] >= 0.95
    assert fit["atm_iv"] == pytest.approx(math.sqrt(SV.svi_w(0.0, **SVI_TRUE) / T30), abs=1e-3)
    for p in fit["points"]:
        assert p["iv_fit"] == pytest.approx(math.sqrt(SV.svi_w(p["k"], **SVI_TRUE) / T30), abs=2e-3)


def test_butterfly_and_calendar_checks_flag_arbitrage():
    bad = dict(a=-0.0410, b=0.1331, rho=0.3060, m=0.3586, s=0.4153)      # Gatheral-Jacquier's arbitrageable slice
    assert np.nanmin(SV.butterfly_g(bad, np.linspace(-1.5, 1.5, 61))) < 0
    assert np.nanmin(SV.butterfly_g(SVI_TRUE, np.linspace(-0.3, 0.3, 61))) > 0
    near = SV.slice_fit(_svi_chain()[0], S0, T30, R0)
    far = SV.slice_fit(_svi_chain(T=60 / 365, scale=0.6)[0], S0, 60 / 365, R0)   # less total variance further out
    near["exp"], far["exp"] = "near", "far"
    cal = SV.calendar_check([far, near])
    assert cal and cal[0]["near"] == "near" and not cal[0]["ok"]


def test_package_pricer_pays_the_spread_and_charges():
    rows, _F = _svi_chain()
    fit = SV.slice_fit(rows, S0, T30, R0)
    legs = [{"right": "PE", "strike": 25000, "side": "buy", "lots": 1}, {"right": "PE", "strike": 24500, "side": "sell", "lots": 1}]
    pk = SV.price_package(legs, rows, S0, T30, R0, 65, fit)
    l0, l1 = pk["legs"]
    assert l0["exec"] == l0["ask"] and l1["exec"] == l1["bid"] and l0["fits_top"]
    assert pk["net_exec"] == pytest.approx(65 * (l0["ask"] - l1["bid"]))
    assert pk["net_exec"] > pk["net_mid"] and pk["spread_cost"] == pytest.approx(pk["net_exec"] - pk["net_mid"])
    assert pk["charges"] > 0 and pk["sign"] == "debit"
    assert pk["edge_after_costs"] == pytest.approx(pk["net_model"] - pk["net_exec"] - pk["charges"])
    assert pk["edge_after_costs"] < 0                                  # crossing the spread on a fair quote loses
    nofit = SV.price_package(legs, rows, S0, T30, R0, 65, None)
    assert nofit["net_model"] is None and nofit["edge_after_costs"] is None
    miss = SV.price_package([{"right": "CE", "strike": 99999, "side": "buy", "lots": 1}], rows, S0, T30, R0, 65, fit)
    assert miss["legs"][0]["error"] and miss["edge_after_costs"] is None


# ====================================================================== store and helpers
def test_store_status_update_resets_the_counterfactual(tmp_path):
    st = CioStore(tmp_path / "cio.db")
    row = {"did": "a", "ts": 10.0, "day": "2026-12-15", "agent": "ORB", "sym": "AAA", "structure": "EQ_MIS", "dir": 1,
           "book": "live", "status": "working", "why": "passive", "cat": "working", "snap": {"legs": []}, "alloc": {"action": "add"}}
    st.upsert_decisions([row])
    st.set_cf([("a", {"r": 0.5}, "final", 11.0)])
    assert st.decisions(states=("final",))[0]["cf"] == {"r": 0.5}
    st.upsert_decisions([{**row, "status": "filled", "why": "trade #1", "cat": "filled", "alloc": None}])
    got = st.decisions()[0]
    assert got["status"] == "filled" and got["cf_state"] is None and got["alloc"] == {"action": "add"} and got["snap"] == {"legs": []}
    assert len(st.decisions(states=(None,))) == 1 and st.decision_count() == 1
    st.put_lineage({"book": "live", "trade_id": 1, "ts": 1.0, "sym": "AAA", "bars": [["2026-12-14", 1, 2, 0.5, 1.5, 10]],
                    "status": "OK", "flags": []})
    st.update_lineage_check("live", 1, "CORRECTED", {"summary": "x"}, 2.0)
    lin = st.lineage("live", [1])[0]
    assert lin["status"] == "CORRECTED" and lin["diff"] == {"summary": "x"} and lin["bars"][0][0] == "2026-12-14"


def test_clean_and_merge5():
    out = clean({"a": np.float64(1.5), "b": float("nan"), "c": [np.int64(2), (1, 2)], "d": np.array([1.0, np.inf]), "e": True})
    assert out == {"a": 1.5, "b": None, "c": [2, [1, 2]], "d": [1.0, None], "e": True}
    h = np.asarray([[0, 1, 1, 1, 1, 1], [300, 2, 2, 2, 2, 2]], float)
    m = merge5(h, [[300, 3, 3, 3, 3, 3], [600, 4, 4, 4, 4, 4]])
    assert m[:, 0].tolist() == [0, 300, 600] and m[1, 4] == 3


# ====================================================================== the fund hooks
def _desk_fund(tmp_path):
    wall = [datetime(2026, 12, 15, 4, 40, tzinfo=timezone.utc).timestamp()]      # Tue 10:10 IST
    fund, s, n, f = _fund(tmp_path, wall)
    desk = CioDesk(fund, tmp_path, isolated=True, wall=lambda: wall[0])
    fund.ciodesk = desk
    _licence(fund)
    return fund, desk, s, wall


def test_daily_with_live_uses_the_live_close_even_without_the_session_open(tmp_path):
    """After a restart a re-seeded row can lack its open (2026-12-18): the rules must still read today's live close."""
    from collections import deque
    fund, desk, s, wall = _desk_fund(tmp_path)
    d = lambda dd: datetime(2026, 12, dd, tzinfo=timezone.utc).timestamp()     # noqa: E731
    fund.hist.daily[s.key] = np.array([[d(11), 480, 490, 470, 485, 1e5], [d(14), 485, 492, 480, 490, 1e5]], float)
    a = desk.daily_with_live(s.key)                                             # full row: o/h/l/c from the quote
    assert a[-1].tolist() == [d(15), 495.0, 505.0, 494.0, 500.0, 0.0] and len(a) == 3
    s.op = s.hi = s.lo = None
    open_t = datetime(2026, 12, 15, 3, 45, tzinfo=timezone.utc).timestamp()     # 09:15 IST
    s.b5 = deque([[open_t - 86400, 470.0, 471, 469, 470, 1], [open_t, 497.0, 499, 496, 498, 1]])
    a = desk.daily_with_live(s.key)                                             # open from today's first 5-minute bar
    assert a[-1, :5].tolist() == [d(15), 497.0, 500.0, 497.0, 500.0]
    s.b5 = deque()
    assert desk.daily_with_live(s.key)[-1, 1:5].tolist() == [500.0] * 4          # nothing else known: the last price
    fund.hist.daily[s.key] = np.vstack([fund.hist.daily[s.key], [d(15), 494, 506, 493, 501, 2e5]])
    assert desk.daily_with_live(s.key)[-1].tolist() == [d(15), 494, 506, 493, 501, 2e5]   # published candle kept
    s.op, s.hi, s.lo = 495.0, 505.0, 494.0
    assert desk.daily_with_live(s.key)[-1, 4] == 500.0                           # a full live quote wins in session


def test_locked_arbitrage_is_left_out_of_directional_risk(tmp_path):
    """A conversion (long call, short put, short future, one strike and expiry) has zero net delta by construction.
    With the chain's spot-implied vols (7% call, 17% put at one strike, MIDCPNIFTY 2026-12-18) the legs' deltas leave a
    phantom net delta; the desk's allocator inputs and hedge lab leave the package out and list it instead."""
    from nexus.masterai.agents import fut_inst, opt_inst
    fund, desk, s, wall = _desk_fund(tmp_path)
    u = {"sym": "NIFTY", "exch": "NSE", "lot": 75, "kind": "I", "spot_key": "dhan:IDX_I:13"}
    ce, pe = opt_inst(u, "2026-12-29", 25800, "CE", "901"), opt_inst(u, "2026-12-29", 25800, "PE", "902")
    fu = fut_inst(u, {"key": "dhan:NSE_FNO:500", "sym": "NIFTY DEC FUT", "lot": 75, "exp": "2026-12-29"})
    t = fund.book.new_trade("PARITY_ARB", "NIFTY", "PARITY", 1)
    fund.book.fill(t, ce, "buy", 75, 300.0, 300.0)
    fund.book.fill(t, pe, "sell", 75, 60.0, 60.0)
    fund.book.fill(t, fu, "sell", 75, 26100.0, 26100.0)
    fund.leg_iv.update({ce["key"]: 0.0735, pe["key"]: 0.166})
    phantom = fund.exposure()["by_und_net"]["NIFTY"]
    assert abs(phantom) > 0.05 * 75 * 26000                          # the artefact: more than 5% of the notional
    assert "NIFTY" not in fund.exposure(exclude=("PARITY",))["by_und_net"]
    assert fund.exposure()["by_und_net"]["NIFTY"] == pytest.approx(phantom)   # the fund's default view is unchanged
    bi = desk._book_inputs(wall[0])
    assert "dhan:IDX_I:13" not in bi["w"] and bi["locked"] == [{"trade_id": t.id, "agent": "PARITY_ARB", "sym": "NIFTY",
                                                                 "structure": "PARITY"}]
    eq = {"key": "dhan:NSE_EQ:1", "sym": "AAA", "kind": "EQ", "product": "CNC", "lot": 1, "und": "AAA", "index": False,
          "spot_key": "dhan:NSE_EQ:1"}
    fund.book.fill(fund.book.new_trade("BREAKOUT_52W", "AAA", "EQ_CNC", 1), eq, "buy", 10, 500.0, 500.0)
    s.last = None                                                     # the stock's row is not seeded yet (a restart)
    hv = asyncio.run(desk.hedge())
    assert hv["empty"] and hv["locked"][0]["structure"] == "PARITY" and "zero delta" in hv["locked_note"]
    assert hv["no_spot"] == ["AAA"]                                   # listed, never silently dropped


def test_every_decision_reaches_the_desk_with_its_snapshot_and_fill_lineage(tmp_path):
    fund, desk, s, wall = _desk_fund(tmp_path)
    asyncio.run(fund._consider([_prop()], SimpleNamespace(now=wall[0])))
    d = fund.decisions[-1]
    assert d["status"] == "working" and d["did"] in desk._dq
    q = desk._dq[d["did"]]
    assert q["snap"]["legs"][0]["ref"] == 500.0 and q["snap"]["unit_risk"] == 10.0 and q["snap"]["plan"]["stop"] == 490.0
    assert q["alloc"]["mode"] == "shadow" and not q["alloc"]["enforced"]
    assert "_snap" not in fund.decisions_view()["decisions"][0]
    _trade_through(fund, s, wall, 499.90)
    assert d["status"] == "filled" and desk._dq[d["did"]]["status"] == "filled" and desk._dq[d["did"]]["cat"] == "filled"
    assert len(desk._lq) == 1 and desk._lq[0]["ctx"]["nifty"] == 26000.0 and desk._lq[0]["status"] == "NONE"
    asyncio.run(desk.flush())
    rows = desk.store.decisions()
    assert len(rows) == 1 and rows[0]["status"] == "filled" and rows[0]["ts_done"] is not None
    assert desk.store.lineage()[0]["trade_id"] == next(iter(fund.book.trades))


def test_allocator_shadow_records_enforce_applies(tmp_path):
    fund, desk, _s, wall = _desk_fund(tmp_path)
    verdict = {}
    desk.allocate = lambda p, sz, nav, book: dict(verdict)
    verdict.update({"action": "trim", "scale": 0.5, "why": "t", "mode": "shadow", "enforced": False})
    asyncio.run(fund._consider([_prop()], SimpleNamespace(now=wall[0])))
    n_full = fund.decisions[-1]["n"]
    assert fund.decisions[-1]["alloc"]["action"] == "trim" and n_full >= 2
    fund.working.clear()
    fund.traded_today.clear()
    fund.gov = type(fund.gov)(cfg=fund.gov.cfg)
    _licence(fund)
    verdict.update({"enforced": True, "mode": "enforce"})
    asyncio.run(fund._consider([_prop()], SimpleNamespace(now=wall[0] + 1)))
    assert fund.decisions[-1]["n"] == max(1, int(n_full * 0.5)) and fund.decisions[-1]["capped"] == "overlap"
    fund.working.clear()
    fund.traded_today.clear()
    verdict.update({"action": "veto", "why": "same bet as BBB"})
    asyncio.run(fund._consider([_prop()], SimpleNamespace(now=wall[0] + 2)))
    d = fund.decisions[-1]
    assert d["status"] == "rejected" and d["why"] == "overlap allocator: same bet as BBB"
    assert A.category(d["status"], d["why"]) == "overlap allocator" and fund.gov.used["rejects"].get("overlap") == 1


def test_allocator_errors_never_reach_the_fund(tmp_path):
    fund, desk, _s, wall = _desk_fund(tmp_path)

    def boom(*a, **k):
        raise RuntimeError("bad")
    desk.allocate = boom
    desk.on_decision = boom
    asyncio.run(fund._consider([_prop()], SimpleNamespace(now=wall[0])))
    assert fund.decisions[-1]["status"] == "working" and "alloc" not in fund.decisions[-1]


def test_allocator_mode_is_an_owner_setting(tmp_path):
    fund, desk, _s, _wall = _desk_fund(tmp_path)
    assert desk.mode == "shadow"
    assert asyncio.run(fund.control("settings", {"overlap_allocator": "enforce"}))["ok"]
    assert desk.mode == "enforce" and fund.settings["overlap_allocator"] == "enforce"
    assert not asyncio.run(fund.control("settings", {"overlap_allocator": "always"}))["ok"]
    assert asyncio.run(fund.control("settings", {"overlap_allocator": "off"}))["ok"]
    assert desk.allocate(_prop(), {"n": 3}, 5e6, "live") is None


def test_real_allocator_judges_a_single_stock_proposal(tmp_path):
    fund, desk, _s, _wall = _desk_fund(tmp_path)
    v = desk.allocate(_prop(), {"n": 3}, 5e6, "live")
    assert v["action"] == "n/a" and v["mode"] == "shadow"               # no history in the isolated store
    carry = _prop(structure="CARRY")
    assert desk.allocate(carry, {"n": 1}, 5e6, "live")["action"] == "add"


def test_counterfactual_cycle_replays_complete_sessions_once_per_opportunity(tmp_path):
    fund, desk, s, wall = _desk_fund(tmp_path)
    k = "dhan:NSE_EQ:1"
    day = utc_day(2026, 12, 15)
    fund.hist.daily[k] = np.asarray([[day - DAY * i, 500, 505, 495, 500, 1e5] for i in range(5, 0, -1)], float)
    snap = {"legs": [{"key": k, "kind": "EQ", "product": "MIS", "und": "AAA", "spot_key": k, "side": "buy", "units": 1,
                      "ref": 500.0, "bid": None, "ask": None, "spot": 500.0}], "plan": {"stop": 490.0, "target": 520.0, "eod": True},
            "unit_risk": 10.0}
    t0 = ist(2026, 12, 15, 10, 0)
    for i in range(3):
        desk.on_decision({"did": f"x{i}", "ts": t0 + i, "agent": "ORB", "sym": "AAA", "structure": "EQ_MIS", "dir": 1,
                          "book": "live", "lic": "LIVE", "status": "rejected", "why": "round-trip costs are 40% of the risk",
                          "n": 4, "_snap": snap})
    s.b5.clear()
    for i in range(64):                                                  # 10:00 .. 15:15 IST, drifting up through 520
        px = 500 + i * 0.4
        s.b5.append([t0 + 300 * i, px, px + 0.3, px - 0.3, px + 0.2, 100.0])
    wall[0] = ist(2026, 12, 15, 15, 45)
    n = asyncio.run(desk.cf_cycle())
    assert n == 3
    rows = {r["did"]: r for r in desk.store.decisions()}
    rep = rows["x0"]
    assert rep["cf_state"] == "final" and rep["cf"]["exit"].startswith("target") and rep["cf"]["repeats"] == 3
    assert rows["x1"]["cf_state"] == "dup" and rows["x2"]["cf"] == {"rep": "x0"}
    assert asyncio.run(desk.cf_cycle()) == 0                             # nothing left to replay
    att = asyncio.run(desk.attribution(30))
    assert att["opportunities"] == 1 and att["by_gate"][0]["cat"] == "cost gate" and att["recent"][0]["repeats"] == 3


def test_recall_cycle_flags_a_corrected_entry_bar(tmp_path):
    fund, desk, s, wall = _desk_fund(tmp_path)
    k = "dhan:NSE_EQ:1"
    day = utc_day(2026, 12, 15)
    fund.hist.daily[k] = np.asarray([[day - DAY * i, 500, 505, 495, 500 + i, 1e5] for i in range(35, 0, -1)], float)
    fund.hist.daily["dhan:IDX_I:13"] = fund.hist.daily[k].copy()
    asyncio.run(fund._consider([_prop()], SimpleNamespace(now=wall[0])))
    _trade_through(fund, s, wall, 499.90)
    asyncio.run(desk.flush())
    lin = desk.store.lineage()[0]
    assert lin["status"] == "OK" and len(lin["bars"]) == L.N_BARS and lin["flags"] == []
    fixed = fund.hist.daily[k].copy()
    fixed[-2, 4] *= 1.03
    fund.hist.daily = {**fund.hist.daily, k: fixed}
    assert asyncio.run(desk.recall_cycle()) == 1
    assert desk.store.lineage()[0]["status"] == "CORRECTED"
    ev = desk.store.recall_events()
    assert ev[0]["kind"] == "CORRECTED" and any(e["kind"] == "recall" for e in fund.book.events())
    view = asyncio.run(desk.thesis())
    assert view["cards"][0]["lineage"]["status"] == "CORRECTED" and view["cards"][0]["status"] in ("WATCH", "BROKEN")


# ====================================================================== gateway routes
@pytest.fixture
def cio_client(clock, tmp_path):
    app = create_app(make_settings(NEXUS_DATA_DIR=str(tmp_path)), clock=clock, db_path=":memory:", load_masters=False,
                     run_background=False, serve_web=False)
    with TestClient(app) as c:
        c.headers.update({"X-Nexus-Client": "web"})
        yield c


def test_cio_routes(cio_client):
    c = cio_client
    tri = c.get("/api/v1/cio/triage").json()
    assert tri["total"] == 48
    st = c.get("/api/v1/cio/state").json()
    assert st["mode"] == "shadow" and st["decisions_stored"] == 0
    th = c.get("/api/v1/cio/thesis").json()
    assert th["cards"] == [] and th["book"]["counts"]["INTACT"] == 0
    assert c.get("/api/v1/cio/attribution").json()["opportunities"] == 0
    assert c.get("/api/v1/cio/decay").json()["trades"] == 0
    assert c.get("/api/v1/cio/recall").json()["rows"] == []
    assert c.get("/api/v1/cio/allocation").json()["mode"] == "shadow"
    assert c.get("/api/v1/cio/hedge").json().get("empty")
    assert c.get("/api/v1/cio/price", params={"sym": "NIFTY", "legs": "XX:1:buy:1"}).status_code == 422
    assert c.get("/api/v1/cio/price", params={"sym": "NIFTY", "legs": "CE:25000:hold:1"}).status_code == 422
    assert c.get("/api/v1/cio/stops", params={"sym": "NOPE"}).json()["error"]
    assert c.get("/api/v1/cio/stops", params={"sym": "X", "condition": "bad"}).status_code == 422
