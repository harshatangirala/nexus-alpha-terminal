"""Tests for the 2026-12-17 review fixes (docs/REVIEW_2026-12-17.md). Never touch data/masterai*.db or Drive."""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).parent))                          # share the v1 fixtures (fake board, proposals)

from nexus.masterai import governor as G
from nexus.strategies import sim as S


def _rec(entry_t: int, r: float, net: float = 100.0) -> S.TradeRec:
    return S.TradeRec("K", "SYM", 1, entry_t, entry_t + 3600, 100.0, 101.0, 10, 1.0, net, r, 0.0, "", "time")


# ====================================================================== lab verdicts: clustered by session
def test_lab_verdict_does_not_count_same_day_trades_as_independent():
    """30 sessions x 40 trades that share each session's outcome: per trade it looks like strong evidence, per
    session it is 30 coin flips with a small tilt. The verdict must follow the sessions."""
    rng = np.random.default_rng(11)
    z = rng.normal(0.0, 1.0, 30)
    day_r = 0.12 + (z - z.mean()) / z.std(ddof=1)           # sample mean exactly +0.12R, sd 1R across sessions
    trades = [_rec(1_790_000_000 + d * 86400, float(day_r[d] + rng.normal(0, 0.05)), net=float(day_r[d]))
              for d in range(30) for _ in range(40)]
    s = S.summarize_trades(trades, 18, 1e6)
    assert s["t_naive"] > 3.0 * s["t"]
    assert s["groups"] == 30 and s["t_basis"].startswith("clustered")
    assert s["verdict"] != "WORKING"
    naive = S.summarize_trades(trades, 18, 1e6, cluster=False)
    assert naive["t"] == naive["t_naive"]


def test_lab_hurdle_is_at_least_harvey_liu_zhu():
    s = S.summarize_trades([_rec(1_790_000_000 + i * 86400, 0.1) for i in range(30)], 1, 1e6)
    assert s["hurdle_t"] == 3.0 and s["n_trials"] == 1


# ====================================================================== licences: evidence bar and always-valid review
def _no_edge_path(rng, n=250, p_win=0.40, b=1.5):
    return list(np.where(rng.random(n) < p_win, b, -1.0) + rng.normal(0, 0.15, n))


def test_no_edge_agents_are_rarely_promoted_when_reviewed_every_session():
    """The old rule promoted 65% of no-edge shadow agents and 40% of no-edge probation agents within 250 trades
    (simulated, docs/REVIEW_2026-12-17.md). The new one stays inside its per-agent budget."""
    rng = np.random.default_rng(21)
    paths, up_s, up_p = 150, 0, 0
    for _ in range(paths):
        rs = _no_edge_path(rng)
        for k in range(2, 251, 2):
            res = G.review("X", G.SHADOW, [], rs[:k], {"verdict": "UNPROVEN", "t": 0.0, "avg_r": 0.01})
            if res and res[0] == G.PROBATION:
                up_s += 1
                break
        rs = _no_edge_path(rng)
        for k in range(2, 251, 2):
            res = G.review("X", G.PROBATION, rs[:k], [], {}, basis="record")
            if res:
                up_p += res[0] == G.LIVE
                break
    assert up_s / paths <= G.FAMILY_ALPHA_PROBATION / G.N_AGENTS + 0.02
    assert up_p / paths <= G.FAMILY_ALPHA_LIVE / G.N_AGENTS + 0.02


def test_a_real_edge_still_gets_promoted():
    rng = np.random.default_rng(22)
    hits = 0
    for _ in range(40):
        rs = list(np.where(rng.random(300) < 0.55, 1.5, -1.0))          # +0.375R a trade
        if any((G.review("X", G.SHADOW, [], rs[:k], {"t": 0.0}) or ("",))[0] == G.PROBATION for k in range(30, 301, 5)):
            hits += 1
    assert hits >= 36


def test_probation_agents_without_backtest_evidence_go_back_to_shadow():
    """Today's PROBATION agents BREAKOUT_52W (t 1.0), MOM_12_1 (UNPROVEN) etc. had no evidence beyond luck."""
    weak = {"verdict": "PROMISING", "avg_r": 0.065, "t": 1.03}
    res = G.review("BREAKOUT_52W", G.PROBATION, [0.3, -0.2], [], weak)
    assert res and res[0] == G.SHADOW and "probation bar" in res[1]
    assert G.review("SECTOR_ROT", G.PROBATION, [], [], {"verdict": "PROMISING", "avg_r": 0.6, "t": 2.4}) is None
    assert G.review("CARRY_ARB", G.PROBATION, [], [], {"verdict": "NO BACKTEST", "n": 0}) is None     # arbitrage exempt
    assert G.initial_licence("BREAKOUT_52W", weak)[0] == G.SHADOW
    assert G.initial_licence("SECTOR_ROT", {"verdict": "PROMISING", "avg_r": 0.6, "t": 2.4})[0] == G.PROBATION


def test_an_agent_promoted_on_its_record_does_not_bounce_back_on_a_weak_backtest():
    weak = {"verdict": "PROMISING", "avg_r": 0.065, "t": 1.03}
    assert G.review("BREAKOUT_52W", G.PROBATION, [], [], weak, basis="record") is None
    assert G.review("BREAKOUT_52W", G.PROBATION, [], [], weak, basis="owner") is None
    assert G.review("BREAKOUT_52W", G.PROBATION, [], [], weak, basis="lab")[0] == G.SHADOW
    g = G.Governor()
    g.ensure(["BREAKOUT_52W", "CARRY_ARB"], {"BREAKOUT_52W": {"verdict": "PROMISING", "avg_r": 0.6, "t": 2.5}}, 1.0)
    assert g.lic["BREAKOUT_52W"]["basis"] == "lab" and g.lic["CARRY_ARB"]["basis"] == "rule"
    # licences stored before the review carry no basis: inferred from the reason
    assert G.licence_basis({"lic": "PROBATION", "why": "backtest PROMISING (avg +0.07R): small size"}) == "lab"
    assert G.licence_basis({"lic": "PROBATION", "why": "set by the owner"}) == "owner"
    assert G.licence_basis({"lic": "PROBATION", "why": "shadow record 40 trades ...: promoted to probation"}) == "record"
    assert G.licence_basis({"lic": "PROBATION", "why": "arbitrage: the profit after every charge is computed at entry"}) == "rule"


# ====================================================================== CIO: expected R is the evidence, not the claim
def test_evidence_edge_shrinks_the_lab_toward_zero():
    from nexus.masterai import cio
    # BREAKOUT_52W as re-scored on 2026-12-17: 378 trades over 227 sessions at +0.049R excess
    ev = cio.evidence_edge({"n": 378, "groups": 227, "avg_r": 0.049, "sd_r": 1.1}, [])
    assert ev["lab_n"] == cio.LAB_CAP and ev["mean"] == pytest.approx(30 * 0.049 / 40)
    ev2 = cio.evidence_edge({"n": 39, "groups": 11, "avg_r": 0.66}, [0.5] * 20)     # SECTOR_ROT: 11 rebalance dates
    assert ev2["lab_n"] == 11 and ev2["mean"] == pytest.approx((11 * 0.66 + 10.0) / 41)
    assert cio.evidence_edge(None, [])["mean"] == 0.0
    assert cio.evidence_edge({}, [9.0] * 5)["mean"] == pytest.approx(5 * 5.0 / 15)     # R clipped at +5


def test_a_confident_claim_without_evidence_does_not_clear_the_hurdle(tmp_path):
    """ZYDUSLIFE on 2026-12-17: BREAKOUT_52W claimed +0.35R (its own 2.6:1 payoff), the lab said +0.06R."""
    import asyncio
    from datetime import datetime, timezone
    from types import SimpleNamespace

    from test_masterai import _fund, _licence, _prop

    wall = [datetime(2026, 12, 15, 4, 40, tzinfo=timezone.utc).timestamp()]      # Tue 10:10 IST
    fund, _s, _n, _f = _fund(tmp_path, wall)
    _licence(fund, evidence=0.05)
    asyncio.run(fund._consider([_prop(stop=490.0, target=540.0)], SimpleNamespace(now=wall[0])))      # claims 4:1
    d = fund.decisions[-1]
    assert d["edge_claim"] > 0.3
    assert d["edge_r"] < 0.05 and d["edge_basis"].startswith("evidence")
    assert d["status"] == "rejected" and "hurdle" in d["why"]
    _licence(fund, evidence=0.6)
    fund.decisions.clear()
    asyncio.run(fund._consider([_prop(stop=490.0, target=540.0)], SimpleNamespace(now=wall[0])))
    assert fund.decisions[-1]["status"] == "working"                                 # real evidence still trades


# ====================================================================== restarts: halts and budgets are idempotent
def _restart(tmp_path, wall, fund):
    """A second process over the same (temporary) database files, as the Watchdog's restart would do."""
    from test_masterai import _fund
    fund.book.con.close()
    fund.shadow.con.close()
    again, *_ = _fund(tmp_path, wall)
    return again


def test_halts_survive_a_restart_on_the_same_day(tmp_path):
    import asyncio
    from datetime import datetime, timezone

    from test_masterai import _fund

    wall = [datetime(2026, 12, 15, 4, 40, tzinfo=timezone.utc).timestamp()]      # Tue 10:10 IST
    fund, *_ = _fund(tmp_path, wall)
    fund._new_day("2026-12-15", wall[0])

    async def hit():
        fund._check_halts(fund.day_start_nav * (1 - 0.03), 10 * 60 + 10)          # a 3% day loss: daily stop
    asyncio.run(hit())
    assert fund.halt["day_loss"] == "2026-12-15" and fund.trading_allowed()[0] is False
    fund2 = _restart(tmp_path, wall, fund)
    fund2._new_day("2026-12-15", wall[0])                                         # the first tick after the restart
    assert fund2.halt["day_loss"] == "2026-12-15"
    assert fund2.trading_allowed() == (False, "daily loss stop hit")
    fund2._new_day("2026-12-16", wall[0] + 86400)                                 # the next day it clears
    assert fund2.halt["day_loss"] is None
    fund2.halt["drawdown"] = True
    fund2._save_halt()
    fund3 = _restart(tmp_path, wall, fund2)
    assert fund3.trading_allowed() == (False, "drawdown halt")                    # until the owner resumes
    asyncio.run(fund3.control("resume", {}))
    assert fund3.trading_allowed()[0] is True
    assert _restart(tmp_path, wall, fund3).trading_allowed()[0] is True


def test_a_restart_gives_back_the_budget_of_resting_orders_and_only_theirs(tmp_path):
    import asyncio
    from datetime import datetime, timezone
    from types import SimpleNamespace

    from test_masterai import _fund, _licence, _prop, _trade_through

    wall = [datetime(2026, 12, 15, 4, 40, tzinfo=timezone.utc).timestamp()]      # Tue 10:10 IST
    fund, s, *_ = _fund(tmp_path, wall)
    fund._new_day("2026-12-15", wall[0])
    _licence(fund)
    asyncio.run(fund._consider([_prop()], SimpleNamespace(now=wall[0])))
    assert len(fund.working) == 1 and fund.gov.used["trades"] == 1
    _trade_through(fund, s, wall, 499.90)                                         # this one fills: its budget is spent
    assert not fund.working and fund.book.trades
    tid = next(iter(fund.book.trades))
    asyncio.run(fund.control("close_trade", {"id": tid}))                         # frees the single stock's 25% room
    _licence(fund, agent="VWAP_REV")
    asyncio.run(fund._consider([_prop(agent="VWAP_REV")], SimpleNamespace(now=wall[0])))
    assert len(fund.working) == 1 and fund.gov.used["trades"] == 2
    fund2 = _restart(tmp_path, wall, fund)                                         # the resting VWAP_REV order dies
    assert fund2.gov.used["trades"] == 1 and fund2.gov.used["by_agent"].get("VWAP_REV", 0) == 0
    assert fund2.gov.used["by_agent"]["ORB"] == 1
    assert [o["status"] for o in fund2.book.orders() if o["agent"] == "VWAP_REV"] == ["cancelled"]
    fund3 = _restart(tmp_path, wall, fund2)                                        # a second restart changes nothing
    assert fund3.gov.used["trades"] == 1


# ====================================================================== replay vs live: the same trade costs the same
@pytest.mark.parametrize("product,segment,qty,entry,exit_", [("MIS", "intraday", 200, 500.0, 507.5), ("CNC", "delivery", 55, 1329.7, 1290.0),
                                                            ("FUT", "futures", 4700, 156.0, 155.1)])
def test_replay_and_live_charge_the_same_round_trip(product, segment, qty, entry, exit_):
    """The lab (strategies/sim.py) and the live book (masterai/costs.py) must price one trade identically, up to the live
    book's tick rounding of fill prices. Same fee schedule (fees_in), same slippage schedule."""
    from nexus.masterai import costs as C
    from nexus.masterai import governor as Gv

    rep_in = S.fill_px(entry, 1, opening=True, segment=segment)
    rep_out = S.fill_px(exit_, 1, opening=False, segment=segment)
    rep_fees = S.trade_costs(1, qty, rep_in, rep_out, segment)
    live_in = C.fill_price(entry, "buy", product)
    live_out = C.fill_price(exit_, "sell", product)
    live_fees = C.breakdown("buy", qty, live_in, segment)["total"] + C.breakdown("sell", qty, live_out, segment)["total"]
    assert abs(live_in - rep_in) <= 0.05 + 1e-9 and abs(live_out - rep_out) <= 0.05 + 1e-9      # one tick at most
    assert live_fees == pytest.approx(rep_fees, abs=2.0)                                          # rupee rounding only
    rep_net = (rep_out - rep_in) * qty - rep_fees
    live_net = (live_out - live_in) * qty - live_fees
    assert abs(live_net - rep_net) <= 0.05 * qty * 2 + 2.0
    # the governor's ex-ante estimate (taker in, taker out, no stop) is the same schedule priced at the reference
    inst = {"product": product}
    est = Gv.round_trip_cost([(inst, "buy", qty, entry)], stop_share=0.0)
    slip_live = (live_in - entry) * qty + (exit_ - live_out) * qty
    assert est["charges"] == pytest.approx(live_fees, rel=0.03, abs=3.0)
    assert est["slippage"] == pytest.approx(slip_live, rel=0.35, abs=0.05 * qty * 2)              # same bps, tick-rounded


def test_passive_entries_make_live_cheaper_than_the_replay_assumed():
    """Known, deliberate difference: the lab charges taker slippage on every entry; a filled passive limit pays none.
    The lab is therefore conservative by SLIPPAGE_BPS on passive entries (it is not optimistic)."""
    from nexus.masterai import governor as Gv
    inst = {"product": "CNC"}
    taker = Gv.round_trip_cost([(inst, "buy", 100, 1000.0)], passive_entry=False)
    maker = Gv.round_trip_cost([(inst, "buy", 100, 1000.0)], passive_entry=True)
    assert taker["slippage"] - maker["slippage"] == pytest.approx(100 * 1000.0 * 3.0 / 1e4)


def test_lab_option_fee_formula_is_within_15pct_of_the_contract_note():
    """The lab's condor fee formula (8 orders x Rs 20 + GST, STT 0.15% of premium) vs the itemised live charges:
    documented approximation, about 7% light (it omits exchange charges, stamp and GST on them)."""
    from nexus.masterai.costs import breakdown
    lot = 75
    entry = [("sell", 60.0), ("sell", 55.0), ("buy", 25.0), ("buy", 22.0)]
    exit_ = [("buy", 30.0), ("buy", 20.0), ("sell", 8.0), ("sell", 5.0)]
    live = sum(breakdown(s, lot, px, "options")["total"] for s, px in entry + exit_)
    credit = 60 + 55 - 25 - 22 - 4 * 0.5
    lab = 8 * 20 * 1.18 + 0.0015 * (credit + 4 * 0.5) * lot
    assert 0.85 * live <= lab <= live


# ====================================================================== hedger triggers (beta band, gap, staleness)
def _overnight(fund, sym, sid, qty, px=500.0, beta=1.0):
    from test_masterai import _eq
    t = fund.book.new_trade("MOM_12_1", sym, "EQ_CNC", 1)
    inst = _eq("CNC", sid, sym)
    fund.book.fill(t, inst, "buy", qty, px, px)
    t.legs[inst["key"]].mark = px
    fund.betas[sym] = beta
    return t, inst


def _beta_hedge_lots(fund):
    h = fund._hedge_trade("BETA_HEDGE", "NIFTY")
    return 0 if h is None else sum(lg.qty for lg in h.open_legs()) // 75


def test_beta_hedge_stays_out_inside_the_band(tmp_path):
    from datetime import datetime, timezone
    from test_masterai import _fund
    wall = [datetime(2026, 12, 15, 4, 40, tzinfo=timezone.utc).timestamp()]
    fund, _s, _n, _f = _fund(tmp_path, wall)
    fund.betas = {}
    _overnight(fund, "AAA", 1, 2800)                                   # Rs 14 lakh x beta 1 = 28% of NAV < 30% band
    asyncio.run(fund._hedge(wall[0], 10 * 60 + 10))
    assert _beta_hedge_lots(fund) == 0


def test_beta_hedge_does_not_trade_on_a_stale_futures_quote(tmp_path):
    from datetime import datetime, timezone
    from test_masterai import _fund
    wall = [datetime(2026, 12, 15, 4, 40, tzinfo=timezone.utc).timestamp()]
    fund, _s, _n, f = _fund(tmp_path, wall)
    fund.betas = {}
    _overnight(fund, "AAA", 1, 4000, beta=1.2)                          # 48% of NAV: would hedge on a fresh quote
    f.ts = wall[0] - 3600                                              # futures quote an hour old
    asyncio.run(fund._hedge(wall[0], 10 * 60 + 10))
    assert _beta_hedge_lots(fund) == 0


def test_beta_hedge_overrides_the_gap_beyond_twice_the_band_and_unwinds_when_flat(tmp_path):
    from datetime import datetime, timezone
    from test_masterai import _fund, _identity
    wall = [datetime(2026, 12, 15, 4, 40, tzinfo=timezone.utc).timestamp()]
    fund, _s, _n, f = _fund(tmp_path, wall)
    fund.betas = {}
    a, ia = _overnight(fund, "AAA", 1, 4000)                            # Rs 20 lakh
    asyncio.run(fund._hedge(wall[0], 10 * 60 + 10))
    first = _beta_hedge_lots(fund)
    assert first == -round(2_000_000 / (26100 * 75))
    b, ib = _overnight(fund, "BBB", 2, 7000)                            # +Rs 35 lakh: residual 70% of NAV > 2 bands
    f.ts = wall[0] + 5 * 60
    asyncio.run(fund._hedge(wall[0] + 5 * 60, 10 * 60 + 15))            # inside the 20-minute gap, but far out of band
    assert _beta_hedge_lots(fund) == -round(5_500_000 / (26100 * 75))
    for t, inst in ((a, ia), (b, ib)):                                  # the equity book closes
        fund.book.fill(t, inst, "sell", t.legs[inst["key"]].qty, 500.0, 500.0)
        fund.book.finish(t, "test")
    f.ts = wall[0] + 30 * 60
    asyncio.run(fund._hedge(wall[0] + 30 * 60, 10 * 60 + 40))
    assert _beta_hedge_lots(fund) == 0 and fund._hedge_trade("BETA_HEDGE", "NIFTY") is None
    _identity(fund.book)


# ====================================================================== isolation of the new research modules
@pytest.mark.parametrize("rel", ["nexus/strategies/factory.py", "nexus/masterai/evidence.py", "nexus/masterai/construct.py"])
def test_new_review_modules_cannot_reach_a_broker_network_or_ai_client(rel):
    import ast
    banned = ("nexus.dhan", "dhanhq", "httpx", "requests", "urllib", "aiohttp", "websockets", "anthropic", "openai",
              "socket", "nexus.analyst", "nexus.providers")
    f = Path(__file__).parents[1] / rel
    src = f.read_text(encoding="utf-8")
    for node in ast.walk(ast.parse(src)):
        if isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            base = "nexus.strategies" if "strategies" in rel else "nexus.masterai"
            names = [(base.rsplit(".", node.level - 1)[0] + "." + mod if node.level else mod).rstrip(".")]
        else:
            continue
        for n in names:
            assert not any(n == b or n.startswith(b + ".") for b in banned), f"{rel} imports {n}"
    assert "place_order" not in src
