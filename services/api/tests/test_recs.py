"""Agentic recommendations: barrier/sizing/option formulas, calibration on planted data, the agents on a synthetic
live snapshot, the track record, and the gateway routes. Research/paper only: the package must not reach a broker."""
from __future__ import annotations

import ast
import asyncio
import json
import math
from pathlib import Path
from types import SimpleNamespace as NS

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from nexus.app import create_app
from nexus.flow.ops_bt import bs
from nexus.recs import agents as A
from nexus.recs import quant as Q
from nexus.recs.desk import RecsDesk, TrackRecord, after_sessions, clean, coerce_settings, ist_day

from .conftest import make_settings

RECS_DIR = Path(__file__).resolve().parents[1] / "nexus" / "recs"
DAY = 86400
T0 = 1_600_000_000 // DAY * DAY


# ====================================================================== safety
def test_recs_package_has_no_broker_network_or_ai_imports():
    banned = ("nexus.dhan", "dhanhq", "httpx", "requests", "websockets", "anthropic", "urllib.request", "socket",
              "nexus.masterai.llm", "nexus.masterai.fund", "nexus.paper")
    for py in RECS_DIR.glob("*.py"):
        tree = ast.parse(py.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            names = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                names = [("nexus." + mod) if node.level == 2 else ("nexus.recs." + mod) if node.level == 1 else mod]
                names += [f"{names[0]}.{a.name}" for a in node.names]
            for n in names:
                assert not any(n == b or n.startswith(b + ".") for b in banned), f"{py.name} imports {n}"
        src = py.read_text(encoding="utf-8").lower()
        assert "place_order" not in src and "/orders" not in src


# ====================================================================== barrier maths
def test_p_up_first_driftless_is_log_distance_ratio():
    p = Q.p_up_first(100, 110, 90, 0.02)
    assert p == pytest.approx(math.log(100 / 90) / math.log(110 / 90), abs=1e-12)
    assert Q.p_up_first(100, 100, 90, 0.02) is None            # not strictly between the barriers
    assert Q.p_up_first(100, 110, 90, 0.0) is None


def test_p_up_first_drift_moves_odds_and_matches_scale_function():
    s, up, dn, sig = 100.0, 105.0, 95.0, 0.01
    p0 = Q.p_up_first(s, up, dn, sig)
    assert Q.p_up_first(s, up, dn, sig, 0.001) > p0 > Q.p_up_first(s, up, dn, sig, -0.001)
    mu = 0.0005
    a, b, k = math.log(s / dn), math.log(up / s), 2 * mu / sig ** 2
    assert Q.p_up_first(s, up, dn, sig, mu) == pytest.approx((1 - math.exp(k * a)) / (math.exp(-k * b) - math.exp(k * a)), rel=1e-12)
    # Monte Carlo on log price with a fine step agrees within sampling + discretisation error
    rng = np.random.default_rng(1)
    n, dt = 4000, 0.05
    x = np.zeros(n)
    done = np.zeros(n, bool)
    win = np.zeros(n, bool)
    for _ in range(40000):
        x[~done] += mu * dt + sig * math.sqrt(dt) * rng.standard_normal((~done).sum())
        hu, hd = (x >= b) & ~done, (x <= -a) & ~done
        win |= hu
        done |= hu | hd
        if done.all():
            break
    assert done.mean() > 0.99
    assert win.mean() == pytest.approx(Q.p_up_first(s, up, dn, sig, mu), abs=0.03)


def test_p_touch_reflection_principle():
    assert Q.p_touch(100, 110, 0.01, 100) == pytest.approx(2 * (1 - Q.ncdf(math.log(1.1) / 0.1)), rel=1e-12)
    assert Q.p_touch(100, 110, 0.01, 100) == pytest.approx(0.3406, abs=5e-4)
    assert Q.p_touch(100, 100.0001, 0.01, 10) == pytest.approx(1.0, abs=1e-3)


def test_wilson_interval_and_r_maths():
    p, lo, hi = Q.wilson(50, 100)
    assert p == 0.5 and lo == pytest.approx(0.4038, abs=1e-4) and hi == pytest.approx(0.5962, abs=1e-4)
    assert Q.wilson(0, 0) == (None, None, None)
    _, lo0, _ = Q.wilson(0, 20)
    assert lo0 == 0.0
    assert Q.expected_r(0.5, 2.0) == pytest.approx(0.5)
    assert Q.kelly(0.5, 2.0) == pytest.approx(0.25)
    assert Q.kelly(0.2, 1.0) == 0.0


def test_size_position_risk_cap_and_lots():
    x = Q.size_position(1_000_000, 1.0, 100, 95, 100.0)
    assert x["qty"] == 2000 and x["risk"] == pytest.approx(10_000) and not x["capped"]
    y = Q.size_position(1_000_000, 1.0, 100, 95, 15.0)
    assert y["qty"] == 1500 and y["capped"]
    z = Q.size_position(1_000_000, 1.0, 100, 95, 15.0, lot=250, margin_rate=0.2)
    assert z["lots"] == 8 and z["qty"] == 2000 and z["capital_used"] == pytest.approx(2000 * 100 * 0.2)
    big = Q.size_position(1_000_000, 1.0, 1000, 950, 100.0, lot=500)
    assert big["lots"] == 0 and big["qty"] == 0                  # one lot risks 25,000 > 10,000
    assert Q.size_position(1_000_000, 1.0, 100, 100, 15.0)["qty"] == 0


# ====================================================================== option structures
IC = [{"right": "CE", "strike": 110, "side": -1, "units": 1}, {"right": "CE", "strike": 120, "side": 1, "units": 1},
      {"right": "PE", "strike": 90, "side": -1, "units": 1}, {"right": "PE", "strike": 80, "side": 1, "units": 1}]


def test_iron_condor_profit_loss_breakevens():
    mp, ml = Q.max_profit_loss(IC, 4.0, 100)
    assert mp == pytest.approx(4.0) and ml == pytest.approx(6.0)
    assert Q.breakevens(IC, 4.0, 100) == pytest.approx([86.0, 114.0], abs=0.02)
    assert float(Q.pnl_at_expiry(IC, 4.0, 100)) == pytest.approx(4.0)
    assert float(Q.pnl_at_expiry(IC, 4.0, 130)) == pytest.approx(-6.0)


def test_spreads_and_unbounded_legs():
    bull_put = [{"right": "PE", "strike": 95, "side": -1, "units": 1}, {"right": "PE", "strike": 90, "side": 1, "units": 1}]
    mp, ml = Q.max_profit_loss(bull_put, 2.0, 100)
    assert (mp, ml) == (pytest.approx(2.0), pytest.approx(3.0))
    assert Q.breakevens(bull_put, 2.0, 100) == pytest.approx([93.0], abs=0.02)
    naked_call = [{"right": "CE", "strike": 110, "side": -1, "units": 1}]
    mp, ml = Q.max_profit_loss(naked_call, 3.0, 100)
    assert mp == pytest.approx(3.0) and ml is None
    long_call = [{"right": "CE", "strike": 100, "side": 1, "units": 1}]
    mp, ml = Q.max_profit_loss(long_call, -5.0, 100)
    assert mp is None and ml == pytest.approx(5.0)


def test_pop_lognormal_matches_closed_form_and_is_fair():
    fut = [{"right": "FUT", "strike": 100.0, "side": 1, "units": 1}]
    pop, ev = Q.pop_lognormal(fut, 0.0, 100.0, 0.2, 1.0)
    assert pop == pytest.approx(Q.ncdf(-0.1), abs=2e-3)          # P(S_T > S_0) with -sigma^2/2 drift
    assert ev == pytest.approx(0.0, abs=0.02)                     # driftless martingale
    # a short strangle priced at Black-Scholes (r=0) has ~zero risk-neutral expected value
    legs = [{"right": "CE", "strike": 110, "side": -1, "units": 1}, {"right": "PE", "strike": 90, "side": -1, "units": 1}]
    prem = bs("C", 100, 110, 0.1, 0.25, r=0.0) + bs("P", 100, 90, 0.1, 0.25, r=0.0)
    pop, ev = Q.pop_lognormal(legs, prem, 100.0, 0.25, 0.1)
    assert ev == pytest.approx(0.0, abs=0.02) and 0.6 < pop < 0.95


def test_pop_empirical_and_hday_returns():
    legs = [{"right": "FUT", "strike": 100.0, "side": 1, "units": 1}]
    r = np.array([-0.1, -0.05, 0.02, 0.05, 0.1] * 10)
    pop, ev, n = Q.pop_empirical(legs, 0.0, 100.0, r)
    assert n == 50 and pop == pytest.approx(0.6)
    assert ev == pytest.approx(float(np.mean(100 * np.exp(r) - 100)))
    assert Q.pop_empirical(legs, 0.0, 100.0, r[:10])[0] is None
    c = 100 * np.exp(np.cumsum(np.full(200, 0.01)))
    h = Q.hday_log_returns(c, 5)
    assert len(h) == 195 and abs(h.mean()) < 1e-12               # de-meaned: the trend is removed


def test_var_es_hist_normal_sample():
    x = np.random.default_rng(0).standard_normal(200_000)
    var, es = Q.var_es_hist(x, 0.99)
    assert var == pytest.approx(2.326, abs=0.03) and es == pytest.approx(2.665, abs=0.04)
    assert Q.var_es_hist(x[:10]) == (None, None)


# ====================================================================== synthetic market
def _history(n_stocks=60, T=900, seed=3):
    """Half the stocks drift up, half down (persistent), so momentum sorts them; NIFTY is their average."""
    rng = np.random.default_rng(seed)
    t = (T0 + np.arange(T) * DAY).astype(float)
    hist, drift = {}, {}
    for j in range(n_stocks):
        mu = 0.0015 if j % 2 == 0 else -0.0015
        lr = mu + 0.015 * rng.standard_normal(T)
        c = 100 * np.exp(np.cumsum(lr))
        o = c * np.exp(0.002 * rng.standard_normal(T))
        h = np.maximum(o, c) * (1 + np.abs(0.006 * rng.standard_normal(T)))
        lo = np.minimum(o, c) * (1 - np.abs(0.006 * rng.standard_normal(T)))
        v = np.full(T, 5e7)
        hist[f"S{j:02d}"] = np.column_stack([t, o, h, lo, c, v])
        drift[f"S{j:02d}"] = mu
    nc = np.mean([a[:, 4] for a in hist.values()], axis=0)
    hist["NIFTY"] = np.column_stack([t, nc, nc * 1.004, nc * 0.996, nc, np.zeros(T)])
    vix = 14 + np.sin(np.arange(T) / 30)
    hist["INDIAVIX"] = np.column_stack([t, vix, vix, vix, vix, np.zeros(T)])
    return hist, drift


def test_calibrate_finds_planted_momentum_edge():
    hist, drift = _history()
    syms = [s for s in hist if s.startswith("S")]
    cal = A.calibrate(hist, syms, "NIFTY", 2.0, 3.0, 10, 0.0)
    assert cal["ok"]
    lg = cal["long"]
    assert sum(d["n"] for d in lg["deciles"]) == lg["base"]["n"]
    for d in lg["deciles"]:
        assert d["lo"] <= d["win"] <= d["hi"] and d["profit_lo"] <= d["profit"] <= d["profit_hi"]
        assert d["win"] + d["loss"] + d["time"] == pytest.approx(1.0)
    assert lg["deciles"][9]["win"] > lg["deciles"][0]["win"] + 0.1      # up-drifting names dominate the top decile
    assert lg["deciles"][9]["avg_r"] > 0 > lg["deciles"][0]["avg_r"]
    assert cal["short"]["deciles"][0]["win"] > cal["short"]["deciles"][9]["win"]
    assert A.calibrate(hist, syms[:10], "NIFTY", 2.0, 3.0, 10, 0.0)["ok"] is False


def test_calibrate_cost_lowers_r():
    hist, _ = _history(seed=5)
    syms = [s for s in hist if s.startswith("S")]
    a = A.calibrate(hist, syms, "NIFTY", 2.0, 3.0, 10, 0.0)
    b = A.calibrate(hist, syms, "NIFTY", 2.0, 3.0, 10, 1.0)
    assert b["long"]["base"]["avg_r"] < a["long"]["base"]["avg_r"]


def test_stock_factors_and_rsi():
    hist, drift = _history()
    stocks = {s: {"last": None, "name": s, "industry": "X" if i % 3 else "Y", "bucket": "LARGE", "fno": True, "chg": 0.5, "rvol": 1.0}
              for i, s in enumerate(hist) if s.startswith("S")}
    fac = A.stock_factors(hist, stocks)
    assert len(fac) == 60 and fac["decile"].between(1, 10).all()
    up = fac.loc[[s for s, m in drift.items() if m > 0], "score_daily"].mean()
    dn = fac.loc[[s for s, m in drift.items() if m < 0], "score_daily"].mean()
    assert up > dn
    c = hist["S00"][:, 4]
    assert fac.at["S00", "mom_3m"] == pytest.approx(c[-1] / c[-63] - 1)
    assert A.rsi14(np.arange(1, 100, dtype=float)) == 100.0
    assert 0 < A.rsi14(100 + np.sin(np.arange(200) / 3)) < 100


# ====================================================================== live snapshot + desk
def _chain(spot: float, iv: float, dte: float, step: float, lot: int):
    t = dte / 365
    rows = []
    for k in np.arange(spot - 20 * step, spot + 20 * step + 1e-9, step):
        side = {}
        for right in ("CE", "PE"):
            px = bs("C" if right == "CE" else "P", spot, k, t, iv / 100, r=0.0)
            d1 = (math.log(spot / k) + 0.5 * (iv / 100) ** 2 * t) / (iv / 100 * math.sqrt(t))
            delta = Q.ncdf(d1) if right == "CE" else Q.ncdf(d1) - 1
            if px < 0.05:
                side[right] = None
                continue
            v = [0.0] * 16
            v[A.SIDE["ltp"]], v[A.SIDE["iv"]], v[A.SIDE["oi"]], v[A.SIDE["delta"]] = px, iv, 1e5, delta
            v[A.SIDE["bid"]], v[A.SIDE["ask"]] = px * 0.99, px * 1.01
            side[right] = v
        rows.append([float(k), side["CE"], side["PE"]])
    em = spot * iv / 100 * math.sqrt(t)
    return {"sum": {"spot": spot, "dte": dte, "atm_iv": iv, "pcr": 1.1, "max_pain": spot, "em": em, "res": spot + 5 * step, "sup": spot - 5 * step},
            "rows": rows}


class _Row(NS):
    pass


def _desk(tmp_path, hist):
    stocks_meta, rows, by_key = {}, [], {}
    for i, s in enumerate(sorted(x for x in hist if x.startswith("S"))):
        key = f"dhan:NSE_EQ:{1000 + i}"
        stocks_meta[s] = NS(key=key, sym=s, name=f"{s} Ltd", industry="Tech" if i % 2 else "Banks", bucket="LARGE")
        last = float(hist[s][-1, 4]) * 1.002
        r = _Row(key=key, sym=s, kind="S", last=last, hi=last * 1.01, lo=last * 0.99, fm=None,
                 d={"chg": 0.2, "rvol": 1.2, "rsi": 55, "r15": 0.1, "val": 50.0})
        rows.append(r)
        by_key[key] = r
    nl = float(hist["NIFTY"][-1, 4])
    for key, sym, last in (("dhan:IDX_I:13", "NIFTY 50", nl), ("dhan:IDX_I:21", "INDIA VIX", 14.0)):
        r = _Row(key=key, sym=sym, kind="I", last=last, hi=last, lo=last, fm=None, d={"chg": 0.3})
        rows.append(r)
        by_key[key] = r
    fut = _Row(key="dhan:NSE_FNO:9", sym="NIFTY DEC", kind="F", last=nl * 1.003, hi=None, lo=None,
               fm={"und": "NIFTY", "spot": "dhan:IDX_I:13", "exp": "2030-12-24", "ser": 1, "lot": 75, "uk": "I", "inst": "FUTIDX"},
               d={"chg": 0.3, "basp": 0.3, "dte": 8, "bu": 1, "oic": 2.0})
    s0 = "S00"
    sf = _Row(key="dhan:NSE_FNO:10", sym=f"{s0} DEC", kind="F", last=float(hist[s0][-1, 4]) * 1.004, hi=None, lo=None,
              fm={"und": s0, "spot": stocks_meta[s0].key, "exp": "2030-12-24", "ser": 1, "lot": 50, "uk": "S", "inst": "FUTSTK"},
              d={"chg": 0.4, "basp": 0.2, "dte": 8, "bu": 1, "oic": 3.0})
    rows += [fut, sf]
    by_key[fut.key], by_key[sf.key] = fut, sf
    derivs = {"NIFTY": NS(sym="NIFTY", kind="I", spot_key="dhan:IDX_I:13", lot=75),
              s0: NS(sym=s0, kind="S", spot_key=stocks_meta[s0].key, lot=50)}
    board = NS(rows=rows, by_key=by_key, futs=[fut, sf], derivs=derivs, state="live", _tparts=lambda now: (100.0, True, 0.5),
               universe=NS(stocks=stocks_meta, indices=[NS(id="nifty-50", key="dhan:IDX_I:13", name="NIFTY 50"),
                                                        NS(id="india-vix", key="dhan:IDX_I:21", name="INDIA VIX")]))
    step = round(nl * 0.005, 2)
    ch = _chain(round(nl / step) * step, 14.0, 8.0, step, 75)
    od = NS(order=[derivs["NIFTY"]], chains={("NIFTY", "2030-12-24"): {"ts": 1e12, **ch}}, front=lambda u: "2030-12-24")
    keyed = {stocks_meta[s].key: a for s, a in hist.items() if s in stocks_meta}
    keyed["dhan:IDX_I:13"], keyed["dhan:IDX_I:21"] = hist["NIFTY"], hist["INDIAVIX"]
    master = NS(hist=NS(daily=keyed), betas={s: 1.1 for s in stocks_meta}, vol={}, regime={"label": "up-lowvol"}, signals=None,
                book=NS(nav=lambda: 5e6), risk_snap={}, positions_view=lambda: {"trades": []}, _live_regime=lambda: {"label": "up-lowvol"})
    now = float(hist["NIFTY"][-1, 0]) + 1.5 * DAY + 5 * 3600     # the session after the last stored bar
    return RecsDesk(board=board, optdesk=od, master=master, flow=None, data_dir=tmp_path, wall=lambda: now, isolated=True)


def test_desk_end_to_end_on_synthetic_snapshot(tmp_path):
    hist, drift = _history(n_stocks=60, T=900)
    desk = _desk(tmp_path, hist)
    snap = desk.snapshot()
    assert len(snap["stocks"]) == 60 and "NIFTY" in snap["futs"] and "NIFTY" in snap["chains"]
    out = desk.compute(snap, desk.settings)
    json.dumps(out, allow_nan=False)                                  # strict JSON: no NaN anywhere
    assert out["failed"] == [], desk.errors
    assert out["data"]["history"]["symbols"] == 62
    assert out["market"]["stance"] in ("risk-on", "neutral", "risk-off")
    buys = out["stocks"]["buy"]
    assert buys and all(drift[x["sym"]] > 0 for x in buys[:5])       # planted up-trenders rank first
    b = buys[0]
    assert b["stop"] < b["entry"] < b["target"] and b["qty"] > 0
    assert b["risk_inr"] <= desk.settings["capital"] * desk.settings["risk_pct"] / 100 + 1
    assert out["calibration"]["ok"], out["calibration"]
    assert b["p_lo"] <= b["p_success"] <= b["p_hi"]
    for x in out["stocks"]["sell"]:
        assert x["target"] < x["entry"] < x["stop"]
    opt = out["options"]
    assert opt["iv"] and opt["iv"][0]["und"] == "NIFTY"
    for idea in opt["ideas"]:
        assert idea["margin"] > 0 and idea["legs"]
        if idea["max_loss"] is not None and idea["max_profit"] is not None:
            assert idea["max_loss"] > 0 and idea["max_profit"] > 0
        if idea["ev_hist"] is not None:                               # EV is reported net of the round-trip fees
            assert idea["ev_hist"] == pytest.approx(idea["ev_hist_gross"] - idea["fees_round_trip"], abs=1.01)
            assert idea["positive_ev"] == (idea["ev_hist"] > 0)
    for x in opt["sell"]:
        assert x["fees_round_trip"] > 0
    assert opt["sell"] and all(0.08 <= abs(x["delta"]) <= 0.30 for x in opt["sell"])
    assert any(x["und"] == "NIFTY" for x in out["indices"])
    assert out["risk"]["rules"] and out["risk"]["basket"]["n"] > 0
    assert out["cio"]["room"] and len(out["cio"]["room"]) == 6
    for t in out["cio"]["top"]:
        assert t["exp_r"] > 0                                         # the CIO never lists a negative-expectancy idea
    inds = [t["industry"] for t in out["cio"]["top"] if t["kind"] == "stock"]
    assert all(inds.count(i) <= 2 for i in inds)                      # at most two headline ideas per sector
    ideas = desk.ideas_for_track(out, snap, desk.settings)
    for x in ideas:                                                   # every tracked idea carries its cost basis
        if x["kind"] == "option":
            assert x["payload"]["fees"] > 0
        else:
            risk = abs(x["entry"] - x["stop"])
            assert x["payload"]["cost_r"] == pytest.approx(desk.settings["cost_pct"] / 100 * x["entry"] / risk, rel=1e-3)
    assert desk.track.add(ideas, snap["ts"]) == len(ideas)
    assert desk.track.add(ideas, snap["ts"]) == 0                     # no duplicates the same day


def test_cio_gives_each_asset_class_its_own_slots():
    mk = lambda kind, i, r: {"kind": kind, "label": f"{kind}{i}", "exp_r": r}
    # options' replay R is larger than stock R: a single sort would fill the list with options
    cands = [mk("option", i, 0.5 - i / 100) for i in range(10)] + [mk("stock", i, 0.08 - i / 1000) for i in range(10)] \
        + [mk("future", i, 0.05) for i in range(2)]
    top = A.pick_top(cands)
    kinds = [t["kind"] for t in top]
    assert len(top) == 12 and kinds.count("future") == 2              # only two futures exist
    assert kinds.count("stock") == 6 and kinds.count("option") == 4   # the spare future slot goes to the best leftover idea
    assert kinds == sorted(kinds, key=["stock", "future", "option"].index)  # class blocks in a fixed order
    assert [t["label"] for t in top if t["kind"] == "stock"] == [f"stock{i}" for i in range(6)]
    assert all(t["basis"] for t in top)
    assert A.pick_top([]) == []
    assert [t["kind"] for t in A.pick_top([mk("stock", 0, 0.1)])] == ["stock"]


def test_desk_cycle_waits_for_board_and_runs(tmp_path):
    hist, _ = _history(n_stocks=50, T=700)
    desk = _desk(tmp_path, hist)
    asyncio.run(desk.cycle_once())
    assert desk.state == "ready" and desk.view()["disclaimer"] and desk.cycle["n"] == 1
    assert desk.track.view()["open"] >= 0
    empty = RecsDesk(board=NS(rows=[]), optdesk=None, master=None, flow=None, data_dir=tmp_path, isolated=True)
    asyncio.run(empty.cycle_once())
    assert empty.state.startswith("waiting")


def test_desk_recomputes_as_soon_as_the_board_is_seeded(tmp_path):
    """After hours the loop sleeps 15 min; a cycle run on a still-seeding board must not keep stale entries that long."""
    hist, _ = _history(n_stocks=50, T=700)
    desk = _desk(tmp_path, hist)
    desk.board.state = "seeding"
    desk.board._tparts = lambda now: (100.0, False, 0.5)           # market closed

    async def go():
        stop = asyncio.Event()
        task = asyncio.create_task(desk.run(stop, first_delay=0.0))
        for _ in range(200):
            await asyncio.sleep(0.05)
            if desk.cycle["n"] >= 1:
                break
        assert desk.cycle["n"] == 1
        desk.board.state = "live"                                  # seeding finishes
        for _ in range(100):
            await asyncio.sleep(0.05)
            if desk.cycle["n"] >= 2:
                break
        n = desk.cycle["n"]
        stop.set()
        await asyncio.wait_for(task, 5)
        return n

    assert asyncio.run(go()) == 2


# ====================================================================== track record
def test_track_record_marks_target_stop_and_expiry():
    tr = TrackRecord(":memory:")
    now = 1_797_400_000.0
    day = ist_day(now)
    ideas = [
        {"kind": "stock", "sym": "AAA", "side": "BUY", "entry": 100.0, "stop": 96.0, "target": 106.0, "horizon": 10,
         "expires": after_sessions(day, 10), "p": 0.55, "p_base": 0.5, "exp_r": 0.1, "mark_key": "k:a", "payload": {"cost_r": 0.1}},
        {"kind": "stock", "sym": "BBB", "side": "BUY", "entry": 100.0, "stop": 96.0, "target": 106.0, "horizon": 10,
         "expires": after_sessions(day, 10), "p": 0.55, "p_base": 0.5, "exp_r": 0.1, "mark_key": "k:b"},
        {"kind": "future", "sym": "CCC", "side": "SHORT", "entry": 200.0, "stop": 210.0, "target": 185.0, "horizon": 10,
         "expires": now + 3600, "p": 0.5, "p_base": 0.5, "exp_r": 0.05, "mark_key": "k:c"},
        {"kind": "option", "sym": "NIFTY", "side": "iron_condor", "entry": 100.0, "expires": now + 7200, "p": 0.7, "p_base": 0.65,
         "exp_r": 0.05, "mark_key": "k:n", "payload": {"legs": IC, "prem": 4.0, "lot": 10, "max_loss": 60.0, "fees": 5.0}},
    ]
    assert tr.add(ideas, now) == 4
    # entry day: only last prices count (a day high of 107 seen before entry must not close AAA)
    assert tr.update({"k:a": (101.0, 107.0, 99.0)}, now) == 0
    nxt = now + DAY
    # next day: AAA's range touches both barriers -> stop (conservative); BBB reaches its target; CCC expired at 195
    closed = tr.update({"k:a": (101.0, 107.0, 95.0), "k:b": (103.0, 106.5, 101.0), "k:c": (195.0, 196.0, 194.0), "k:n": (112.0, 0, 0)}, nxt)
    assert closed == 4
    v = tr.view()
    st = {r["sym"]: r for r in v["rows"]}
    # R is after costs: AAA carries its own cost (0.1 R); BBB/CCC have no payload, so the default 0.25% round trip applies
    c_b, c_c = 0.0025 * 100 / 4, 0.0025 * 200 / 10
    assert st["AAA"]["status"] == "stop" and st["AAA"]["r"] == pytest.approx(-1.1)
    assert st["BBB"]["status"] == "target" and st["BBB"]["r"] == pytest.approx(1.5 - c_b)
    assert st["CCC"]["status"] == "expired" and st["CCC"]["r"] == pytest.approx(0.5 - c_c)
    # spot 112: credit 4 less 2 on the 110 call = 2/unit x lot 10 = 20, less 5 of fees
    assert st["NIFTY"]["status"] == "win" and st["NIFTY"]["r"] == pytest.approx(15 / 60)
    assert v["stats"]["all"]["n"] == 4 and v["stats"]["all"]["wins"] == 3 and v["open"] == 0
    assert v["curve"][-1][1] == pytest.approx(-1.1 + 1.5 - c_b + 0.5 - c_c + 15 / 60, abs=1e-3)


def test_settings_coercion_and_json_cleaning():
    s = coerce_settings({"capital": 5, "risk_pct": 99, "profile": "yolo", "horizon": 7.6, "bogus": 1, "stop_atr": float("nan")})
    assert s["capital"] == 10_000 and s["risk_pct"] == 5.0 and s["profile"] == A.DEFAULTS["profile"]
    assert s["horizon"] == 8 and isinstance(s["horizon"], int) and s["stop_atr"] == A.DEFAULTS["stop_atr"] and "bogus" not in s
    c = clean({"a": float("nan"), "b": np.float32(1.5), "c": [np.int64(2), np.bool_(True), np.inf], 3: pd.NA if False else None})
    assert c == {"a": None, "b": 1.5, "c": [2, True, None], "3": None}
    assert after_sessions("2026-12-18", 1) > after_sessions("2026-12-18", 0)     # Friday + 1 session = Monday


# ====================================================================== gateway routes
@pytest.fixture
def recs_client(clock, tmp_path):
    app = create_app(make_settings(NEXUS_DATA_DIR=str(tmp_path)), clock=clock, db_path=":memory:", load_masters=False,
                     run_background=False, serve_web=False)
    with TestClient(app) as c:
        c.headers.update({"X-Nexus-Client": "web"})
        yield c


def test_recs_routes(recs_client):
    c = recs_client
    st = c.get("/api/v1/recs/state").json()
    assert st["state"] == "starting" and "Not investment advice" in st["disclaimer"]
    assert st["settings"]["capital"] == A.DEFAULTS["capital"]
    r = c.post("/api/v1/recs/settings", json={"capital": 2_000_000, "profile": "conservative"})
    assert r.status_code == 200 and r.json()["settings"]["profile"] == "conservative"
    assert c.post("/api/v1/recs/settings", json={"profile": "yolo"}).status_code == 422
    assert c.post("/api/v1/recs/settings", json={"risk_pct": 50}).status_code == 422
    assert c.post("/api/v1/recs/refresh").json()["ok"]
    tr = c.get("/api/v1/recs/track").json()
    assert tr["stats"]["all"]["n"] == 0 and tr["rows"] == []
    assert c.post("/api/v1/recs/refresh", headers={"X-Nexus-Client": ""}).status_code == 403


def test_model_votes_need_fresh_skilled_sources(tmp_path):
    hist, _ = _history(n_stocks=40, T=400)
    desk = _desk(tmp_path, hist)
    now = desk.wall()
    syms = [f"S{i:02d}" for i in range(40)]
    docs = {"good": {"created": now - 3600, "metrics": {"oos_auc": 0.56}, "scores": [{"sym": s, "score": float(i)} for i, s in enumerate(syms)]},
            "weak": {"created": now - 3600, "metrics": {"oos_auc": 0.50}, "scores": [{"sym": s, "score": -float(i)} for i, s in enumerate(syms)]},
            "old": {"created": now - 30 * DAY, "metrics": {}, "scores": [{"sym": s, "score": 1.0} for s in syms]}}
    desk.flow = NS(published_scores=lambda: docs)
    scores, info = desk._model_scores({"signals": {"signals": [{"sym": s, "p_up": 0.5} for s in syms], "age_days": 1.0, "oos_auc": 0.505}})
    used = {x["name"]: x["used"] for x in info}
    assert used == {"Colab model (COLAB_NN)": False, "Workflow: good": True, "Workflow: weak": False, "Workflow: old": False}
    assert scores["S39"] > 0 > scores["S00"]                         # only the skilled source votes
