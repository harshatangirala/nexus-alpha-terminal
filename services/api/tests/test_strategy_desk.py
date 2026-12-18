"""Strategy desk: fees, point-in-time indicators, signals, exits, replay, allocator, live alerts, economy, API."""
from __future__ import annotations

import ast
import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pytest

from nexus import fees_in
from nexus.contracts import Candle
from nexus.economy import insight_lines
from nexus.sessions import IST
from nexus.strategies import allocator
from nexus.strategies.frame import Frame
from nexus.strategies.library import BY_ID, LIBRARY, orb
from nexus.strategies.sim import Position, check_bar, replay_event, summarize_trades


# ------------------------------------------------------------------ helpers
def intraday_frame(days: int = 3, seed: int = 0, key: str = "X", vol: float = 1000.0) -> Frame:
    rng = np.random.default_rng(seed)
    t, o, h, l, c, v = [], [], [], [], [], []
    px = 100.0
    start = datetime(2026, 11, 23, 9, 15, tzinfo=IST)
    for d in range(days):
        day0 = start + timedelta(days=d)
        for b in range(75):
            ts = day0 + timedelta(minutes=5 * b)
            op = px
            px = px * (1 + rng.normal(0, 0.002))
            hi, lo = max(op, px) * 1.001, min(op, px) * 0.999
            t.append(int(ts.timestamp())); o.append(op); h.append(hi); l.append(lo); c.append(px); v.append(vol * (1 + rng.random()))
    return Frame(key, t, o, h, l, c, v, True, symbol=key)


def daily_frame(n: int = 400, drift: float = 0.0005, seed: int = 1, key: str = "D") -> Frame:
    rng = np.random.default_rng(seed)
    r = drift + rng.normal(0, 0.012, n)
    c = 100 * np.exp(np.cumsum(r))
    o = np.r_[c[0], c[:-1]] * (1 + rng.normal(0, 0.002, n))
    h, l = np.maximum(o, c) * 1.006, np.minimum(o, c) * 0.994
    t = [int(datetime(2024, 1, 1, tzinfo=timezone.utc).timestamp()) + 86400 * i for i in range(n)]
    return Frame(key, t, o, h, l, c, rng.uniform(1e5, 2e5, n), False, symbol=key, sector="Tech")


# --------------------------------------------------------------------- fees
def test_fee_schedule_matches_the_research_package():
    rt = lambda px, q, seg: fees_in.fees("buy", q, px, seg) + fees_in.fees("sell", q, px, seg)  # noqa: E731
    assert rt(1000.0, 100, "delivery") == pytest.approx(237.23, abs=0.01)
    assert rt(26000.0, 65, "futures") == pytest.approx(1003.18, abs=0.01)
    assert rt(150.0, 65, "options") == pytest.approx(70.38, abs=0.01)
    assert rt(1000.0, 1000, "intraday") == pytest.approx(402.02, abs=0.01)


# --------------------------------------------------------- point in time
@pytest.mark.parametrize("name", ["sma:20", "ema:20", "rsi:14", "atr:14", "hhv:50", "llv:20", "vavg:20", "std:20", "bbw:20", "vwap", "slotmed:5", "prevclose"])
def test_indicators_never_use_future_bars(name):
    fr = intraday_frame(days=6)
    a = fr.ind(name).copy()
    cut = 300
    g = Frame("X", fr.t, fr.o, fr.h * np.r_[np.ones(cut), np.full(len(fr) - cut, 3.0)], fr.l, fr.c * np.r_[np.ones(cut), np.full(len(fr) - cut, 2.0)],
              fr.v * np.r_[np.ones(cut), np.full(len(fr) - cut, 9.0)], True)
    np.testing.assert_allclose(a[:cut], g.ind(name)[:cut], equal_nan=True)


def test_hhv_excludes_the_current_bar():
    fr = daily_frame(100)
    i = 60
    assert fr.ind("hhv:20")[i] == pytest.approx(fr.h[i - 20:i].max())


def test_orb_signal_on_a_constructed_breakout():
    fr = intraday_frame(days=2, seed=3)
    ds = int(np.where(fr.day == fr.day[-1])[0][0])
    i = ds + 3
    c = fr.c.copy(); h = fr.h.copy(); l = fr.l.copy(); v = fr.v.copy()
    hi, lo = 101.0, 100.0
    for k in range(ds, ds + 3):
        h[k], l[k], c[k] = hi, lo, 100.5
    c[i - 1] = 100.5
    c[i], h[i], l[i], v[i] = 101.6, 101.7, 100.9, v[ds:i].mean() * 3
    g = Frame("X", fr.t, fr.o, h, l, c, v, True)
    e = orb(g, i, {})
    assert e is not None and e.side == 1
    assert e.stop == pytest.approx(100.5) and e.target == pytest.approx(101.6 + 2 * (101.6 - 100.5))


# ------------------------------------------------------------------ exits
def test_exit_rules_are_conservative():
    p = Position(1, 100.0, 98.0, 104.0, None, None, None, 10, 2.0)
    assert check_bar(p, 100.5, 104.5, 97.5, first_bar=False) == (98.0, "stop")          # both touched: stop first
    assert check_bar(p, 97.0, 99.0, 96.0, first_bar=False) == (97.0, "stop (gap)")     # gap through the stop
    assert check_bar(p, 101.0, 104.2, 100.0, first_bar=False) == (104.0, "target")
    s = Position(-1, 100.0, 102.0, 96.0, None, None, None, 10, 2.0)
    assert check_bar(s, 100.0, 102.5, 95.0, first_bar=True) == (102.0, "stop")


def test_replay_applies_costs_and_never_trades_on_the_signal_bar():
    spec = BY_ID["TREND_PULLBACK"]
    fr = daily_frame(600, drift=0.001, seed=7)
    trades = replay_event(spec, {"D": fr}, lambda d: {"market_up": True, "label": "up"})
    assert trades, "an uptrend should produce pullback entries"
    for tr in trades:
        k = int(np.where(fr.t == tr.entry_t)[0][0])
        assert tr.entry_px == pytest.approx(fr.o[k] * (1 + fees_in.SLIPPAGE_BPS["delivery"] / 1e4))
        assert tr.fees > 0
    s = summarize_trades(trades, len(LIBRARY), 1_000_000)
    assert s["n"] == len(trades) and "verdict" in s


# --------------------------------------------------------------- allocator
def test_allocator_funds_evidence_and_suspends_losers():
    good = list(np.random.default_rng(0).normal(0.4, 1.0, 80))
    bad = list(np.random.default_rng(1).normal(-0.5, 1.0, 60))
    out = allocator.decide({"G": {"rs": good, "pnls": [1.0] * 80}, "B": {"rs": bad, "pnls": [-1.0] * 60},
                            "N": {"rs": []}}, "up-lowvol", {"max_multiplier": 2.0}, today=1000, seed=3)
    assert out["G"]["status"] == "ACTIVE" and out["G"]["p_positive"] > 0.95 and out["G"]["multiplier"] > 1.0
    assert out["B"]["status"] == "SUSPENDED" and out["B"]["multiplier"] == 0.0
    assert out["N"]["status"] == "ACTIVE" and allocator.MIN_MULT <= out["N"]["multiplier"] <= 2.0   # new: explored at a small size
    rev = allocator.decide({"B": {"rs": bad, "status": "SUSPENDED", "shadow_rs": list(np.random.default_rng(2).normal(0.6, 1.0, 40))}},
                           "up-lowvol", {}, today=1001, seed=4)
    assert rev["B"]["status"] == "ACTIVE" and "revived" in rev["B"]["note"]


def test_allocator_pauses_on_drawdown():
    out = allocator.decide({"D": {"rs": [0.1] * 10, "pnls": [-30_000.0] * 4}}, "x", {"capital_per_strategy": 1_000_000, "max_drawdown_pct": 8},
                           today=500, seed=0)
    assert out["D"]["status"] == "PAUSED" and out["D"]["paused_until"] == 500 + allocator.PAUSE_DAYS


# ---------------------------------------------------------- engine safety
def test_desk_modules_cannot_reach_the_broker():
    root = Path(__file__).resolve().parents[1] / "nexus"
    for f in [*sorted((root / "strategies").glob("*.py")), root / "live_alerts.py", root / "economy.py", root / "fees_in.py"]:
        tree = ast.parse(f.read_text(encoding="utf-8"))
        mods = {n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)} | \
               {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
        assert not any("dhan" in m for m in mods), f"{f.name} imports a broker module"


def test_market_on_open_orders_wait_for_the_next_session():
    from nexus.strategies.engine import StrategyEngine
    r = {"status": "PENDING", "signal_ts": "2026-12-01T10:05:00+00:00", "mark_ts": None}
    assert not StrategyEngine._decided_before(r, datetime(2026, 12, 1).date())
    assert StrategyEngine._decided_before(r, datetime(2026, 12, 2).date())
    x = {"status": "EXIT_PENDING", "signal_ts": "2026-11-20T10:05:00+00:00", "mark_ts": "2026-12-01T10:05:00+00:00"}
    assert not StrategyEngine._decided_before(x, datetime(2026, 12, 1).date())


def test_engine_trades_on_demo_data_and_board_reports(demo_client):
    st = demo_client.app.state.nexus
    eng = st.strategies

    async def go():
        await eng.tick()
        return eng.board()
    b = demo_client.portal.call(go)
    assert {"strategies", "positions", "buckets", "regime", "limits"} <= set(b)
    assert len(b["strategies"]) == len(LIBRARY)
    for p in b["positions"]:
        assert p["qty"] > 0 and p["status"] in ("OPEN", "PENDING", "EXIT_PENDING")


def test_limits_are_clamped_and_audited(demo_client):
    r = demo_client.put("/api/v1/strategies/limits", json={"max_multiplier": 2.5, "daily_loss_stop_pct": 1.0})
    assert r.status_code == 200 and r.json()["max_multiplier"] == 2.5
    assert demo_client.put("/api/v1/strategies/limits", json={"max_multiplier": 50}).status_code == 422


# --------------------------------------------------------------- alerts
def test_volume_spike_alert_is_recorded_once(demo_client):
    st = demo_client.app.state.nexus
    fr = intraday_frame(days=7, seed=5, key=st.strategies.universe[0])
    v = fr.v.copy()
    v[-1] = np.nanmedian(v) * 12
    c = fr.c.copy()
    c[-1] = c[-2] * 1.01
    g = Frame(fr.key, fr.t, fr.o, np.maximum(fr.h, c), fr.l, c, v, True, symbol="TEST")
    t = datetime.fromtimestamp(int(g.t[-1]) + 300, timezone.utc).astimezone(IST)
    n1 = st.live_alerts.scan_intraday({g.key: g}, t)
    n2 = st.live_alerts.scan_intraday({g.key: g}, t)
    feed = demo_client.get("/api/v1/live-alerts").json()["alerts"]
    assert n1 >= 1 and n2 == 0
    spike = [a for a in feed if a["category"] == "volume_spike"]
    assert spike and "Market regime" in spike[0]["note"] and "Invalidated by" in spike[0]["note"]


# --------------------------------------------------------------- economy
def test_economy_rules_are_explicit():
    assert insight_lines("INDCPIALLMINMEI", 7.1, None, 6.0, None, [])[0]["tone"] == "negative"
    assert insight_lines("INDCPIALLMINMEI", 3.2, None, 4.0, None, [])[0]["tone"] == "positive"
    assert insight_lines("DCOILBRENTEU", 88.0, 80.0, None, None, [])[0]["tone"] == "negative"
    assert insight_lines("DGS10", 4.0, 4.4, None, None, [])[0]["tone"] == "positive"
    assert insight_lines("T10Y2Y", -0.3, None, None, None, [])[0]["tone"] == "negative"


def test_new_endpoints_respond(demo_client):
    for path in ("/api/v1/strategies", "/api/v1/ticker", "/api/v1/economy", "/api/v1/lab", "/api/v1/live-alerts", "/api/v1/strategies/ORB"):
        assert demo_client.get(path).status_code == 200, path
    assert demo_client.get("/api/v1/strategies/NOPE").status_code == 404
    tick = demo_client.get("/api/v1/ticker").json()
    assert any(x["group"] == "INDIA" for x in tick) and any(x["group"] == "GLOBAL" for x in tick)


def test_history_export_is_live_only(demo_client):
    r = demo_client.get("/api/v1/export/candles", params={"key": "dhan:NSE_EQ:2885", "interval": "D", "start": "2020-01-01", "end": "2020-02-01"})
    assert r.status_code == 409


def test_vol_cockpit_on_demo(demo_client):
    d = demo_client.get("/api/v1/options/vol", params={"key": "dhan:IDX_I:13"}).json()
    assert d["term"] and d["har_vol"] is not None and len(d["gate"]) == 4
    assert any(g["ok"] is None for g in d["gate"])          # unbuilt conditions are shown as unknown, never as passed


def test_swing_replay_is_judged_above_the_market():
    """A long-only book in a rising market must not look skilful just because the market rose (placebo check)."""
    from nexus.strategies.sim import replay_event, summarize_trades
    spec = BY_ID["TREND_PULLBACK"]
    fr = daily_frame(700, drift=0.0012, seed=11)          # strong drift, no stock-specific signal
    idx = daily_frame(700, drift=0.0012, seed=11, key="IDX")
    close = {int(d): float(c) for d, c in zip(idx.day, idx.c)}
    days = sorted(close)
    import bisect
    def mkt(a, b):
        da = bisect.bisect_right(days, (a + 19800) // 86400 + 719163) - 1
        db = bisect.bisect_right(days, (b + 19800) // 86400 + 719163) - 1
        return close[days[db]] / close[days[da]] - 1
    trades = replay_event(spec, {"D": fr}, lambda d: {"market_up": True}, mkt_ret=mkt)
    assert trades and all(t.xr is not None for t in trades)
    raw, exc = summarize_trades(trades, 13, 1e6), summarize_trades(trades, 13, 1e6, excess=True)
    assert exc["avg_r"] < raw["avg_r"]                      # the market's drift is taken out
    assert exc["measure"].startswith("excess")


def test_analyst_tools_cover_the_desk(demo_client):
    from nexus.analyst import TOOL_NAMES, run_tool
    st = demo_client.app.state.nexus
    assert {"get_strategy_desk", "get_live_alerts", "get_economy"} <= TOOL_NAMES

    async def go():
        return (await run_tool(st, "get_strategy_desk", {}), await run_tool(st, "get_live_alerts", {"category": None, "symbol": None}),
                await run_tool(st, "get_economy", {}))
    desk, alerts, eco = demo_client.portal.call(go)
    assert desk["status"] == "SIMULATED" and len(desk["strategies"]) == len(LIBRARY)
    assert "alerts" in alerts and eco["cards"]


def test_stale_macro_cards_do_not_drive_the_stance(demo_client):
    import asyncio as _a
    st = demo_client.app.state.nexus
    eco = st.economy
    orig = eco.macro.raw

    async def old_raw(sid, start=None, vintage=None):
        return [("2024-01-01", 5.0), ("2024-02-01", 9.0)]          # two-year-old readings
    eco.macro.raw = old_raw
    try:
        card = demo_client.portal.call(lambda: eco._card("INDCPIALLMINMEI", "India CPI", "India", "level"))
    finally:
        eco.macro.raw = orig
    assert card["stale"] and card["lines"][0]["text"].startswith("Stale")
    assert all(ln["tone"] == "neutral" for ln in card["lines"])


def test_apply_history_suspends_but_never_promotes(demo_client):
    eng = demo_client.app.state.nexus.strategies
    out = eng.apply_history({"RSI2_MR": {"action": "SUSPEND", "evidence": "5439 trades, t -9.2"},
                             "ORB": {"action": "CANDIDATE", "evidence": "x"}, "NOPE": {"action": "SUSPEND"}}, "test")
    assert out["suspended"] == ["RSI2_MR"] and out["candidates"] == ["ORB"]
    assert eng.status_of("RSI2_MR")["status"] == "SUSPENDED" and eng.status_of("ORB").get("status", "ACTIVE") == "ACTIVE"


def test_swing_signals_skip_possible_splits():
    fr = daily_frame(400, drift=0.0008, seed=2)
    c = fr.c.copy(); o, h, l = fr.o.copy(), fr.h.copy(), fr.l.copy()
    for a in (c, o, h, l):
        a[350:] *= 0.5                                         # a 1:2 split at bar 350
    g = Frame("S", fr.t, o, h, l, c, fr.v, False)
    assert g.split_jumps()[350] and g.recent_split(360, 210) and not g.recent_split(340, 210)
    from nexus.strategies.sim import replay_event
    trades = replay_event(BY_ID["RSI2_MR"], {"S": g}, lambda d: {"market_up": True})
    sig_bars = [int(np.where(g.t == tr.entry_t)[0][0]) - 1 for tr in trades]
    assert not any(350 <= b < 350 + 210 for b in sig_bars)
