"""Review 2026-12-17, part 2: losing-side kill rule, session-clustered records, RL family hurdle, exposure, impact."""
from __future__ import annotations

import math
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from nexus.masterai import evidence as E
from nexus.masterai import governor as G


def test_a_licensed_agent_with_a_proven_negative_mean_is_retired_by_the_always_valid_kill():
    rng = np.random.default_rng(3)
    rs = list(rng.normal(-0.6, 1.0, 120))
    res = G.review("X", G.LIVE, rs, [], {})
    assert res is not None and res[0] == G.SHADOW
    res = G.review("X", G.PROBATION, rs, [], {}, basis="record")
    assert res[0] == G.SHADOW and "always-valid losing bar" in res[1]


def test_the_kill_rule_false_alarm_rate_is_at_most_its_level_when_checked_after_every_trade():
    alpha, kills = G.FAMILY_ALPHA_LIVE / G.N_AGENTS, 0
    for seed in range(300):
        rs = np.random.default_rng(seed).normal(0.0, 1.0, 400)
        kills += any(E.always_valid_fail(rs[:k], alpha)["fail"] for k in range(5, 401, 5))
    assert kills / 300 <= alpha + 0.01


def test_trades_clustered_on_a_few_days_cannot_be_promoted_on_their_trade_count():
    day = [1.05, -0.55] * 15                         # 30 sessions: day mean 0.25R, day sd 0.8R
    rs, ss = [], []
    for i, d in enumerate(day):
        for j in range(10):                          # ten trades a day, all riding the same day's move
            rs.append(d + 0.01 * (j - 4.5))
            ss.append(f"2026-01-{i + 1:02d}")
    assert G.review("X", G.SHADOW, [], rs, {"t": 0.0})[0] == G.PROBATION                  # per trade: looks proven
    assert G.review("X", G.SHADOW, [], rs, {"t": 0.0}, shadow_sessions=ss) is None        # per session: it is not
    ev = E.record_pass(rs, ss, G.FAMILY_ALPHA_PROBATION / G.N_AGENTS, min_mean=G.PROMOTE_MEAN)
    assert ev["sessions"] == 30 and ev["need_s"] > ev["sum_s"]


def test_independent_trades_one_per_session_promote_with_or_without_session_labels():
    rng = np.random.default_rng(11)
    rs = list(rng.normal(0.45, 1.0, 120))
    ss = [f"d{i}" for i in range(120)]
    a = G.review("X", G.SHADOW, [], rs, {"t": 0.0})
    b = G.review("X", G.SHADOW, [], rs, {"t": 0.0}, shadow_sessions=ss)
    assert a is not None and b is not None and a[0] == b[0] == G.PROBATION


def test_session_record_clips_each_trade_before_summing_and_needs_one_label_per_trade():
    assert E.session_record([9.0, 1.0, -7.0], ["a", "a", "b"]) == [6.0, -3.0]
    with pytest.raises(ValueError):
        E.session_record([1.0, 2.0], ["a"])


def test_rl_learners_need_the_family_hurdle_when_every_agent_is_tested():
    from nexus.masterai import rl
    ok = {"kept_r": 0.2, "base_r": 0.05, "t_vs_all": 2.5, "kept_share": 0.5}
    assert rl.gate_validated(ok) and not rl.gate_validated(ok, n_family=23)
    assert rl.gate_validated({**ok, "t_vs_all": 3.2}, n_family=23)
    assert rl.family_t(rl.ADOPT_T, 1) == rl.ADOPT_T
    assert rl.family_t(rl.ADOPT_T, 23) == pytest.approx(E.hlz_hurdle(23)) and E.hlz_hurdle(23) > 3.0


def test_synthetic_shift_keeps_put_call_parity():
    from nexus.masterai import quantlib as Q
    for f0, k in ((26000.0, 25500.0), (26000.0, 26000.0), (26000.0, 26600.0)):
        dc, dp = Q.synthetic_shift(f0, f0 - 7.5, k, 0.04, 0.06, 0.12)
        assert dc - dp == pytest.approx(math.exp(-0.06 * 0.04) * -7.5, abs=1e-9)
        assert dc <= 0 and dp >= 0
    assert Q.synthetic_shift(100.0, 101.0, 90.0, 0.0, 0.05, None) == (1.0, -0.0)


def test_parity_lock_is_priced_on_one_snapshot_so_an_index_move_cannot_create_one():
    from datetime import datetime, timezone

    from test_masterai_v2 import _parity_ctx

    from nexus.masterai.agents import ParityArb
    now = datetime(2026, 12, 15, 4, 35, tzinfo=timezone.utc).timestamp()

    def ctx(call_mid, move):
        c = _parity_ctx(now, call_mid, spot_now=26000.0 * (1 + move))
        c.unds["NIFTY"]["futs"][0]["last"] = 26100.0 * (1 + move)      # the future moved with the index
        return c

    for move in (-0.00029, 0.0, 0.00029):                               # inside the 3 bp freshness guard
        assert ParityArb().scan(ctx(328.0, move)) == []                 # the old code traded this at -2.9 bp
    nets = {m: ParityArb().scan(ctx(350.0, m))[0] for m in (-0.00029, 0.0, 0.00029)}
    assert len({round(p.plan["net_lot"], 6) for p in nets.values()}) == 1
    p = nets[-0.00029]
    legs = {lg.inst["kind"]: lg for lg in p.legs}
    assert legs["FUT"].ref == pytest.approx(26100.0 * (1 - 0.00029))   # the future fills at its live print
    dc, dp = p.plan["remark"]
    assert dc < 0 < dp and legs["CE"].ref == pytest.approx(349.5 + dc, abs=0.011)     # call re-marked down with the index


def test_an_option_leg_opens_only_on_a_market_quote_never_on_a_model_value(tmp_path):
    from datetime import datetime, timezone

    from test_masterai import _fund
    wall = [datetime(2026, 12, 15, 4, 40, tzinfo=timezone.utc).timestamp()]
    fund, _s, _n, _f = _fund(tmp_path, wall)
    inst = {"key": "dhan:NSE_FNO:9001", "sym": "NIFTY 26000 CE", "kind": "CE", "product": "OPT", "und": "NIFTY",
            "expiry": "2026-12-22", "strike": 26000.0, "index": True, "spot_key": "dhan:IDX_I:13", "lot": 75}
    side = [120.0, 0, 13.0, 1e5, 0, 1000, 119.5, 120.5, None, None, None, None, 9001, 120.0, 75, 75]
    fund.optdesk.chains[("NIFTY", "2026-12-22")] = {"ts": wall[0] - 10, "rows": [[26000.0, side, side]]}
    assert not fund._stale(inst, wall[0])                                  # fresh chain quote
    fund.optdesk.chains[("NIFTY", "2026-12-22")]["ts"] = wall[0] - 400
    assert fund._quote(inst, wall[0])[3] == "model" and fund._stale(inst, wall[0])   # Black-Scholes value: no entry
    fund.optdesk.chains.clear()
    fund.leg_iv.clear()
    assert fund._stale(inst, wall[0])                                      # nothing at all
    fund.opt_quotes[inst["key"]] = (121.0, wall[0] - 5)
    assert not fund._stale(inst, wall[0])                                  # its own stream tick


def test_square_root_impact_law_and_days_to_liquidate():
    from nexus.masterai import execution as X
    assert X.impact_bps(1e6, 1e8, 0.02) == pytest.approx(20.0)            # 1% of ADV at 2% daily vol: 0.02 * 0.1
    assert X.impact_bps(4e6, 1e8, 0.02) == pytest.approx(40.0)            # 4x the size, 2x the impact
    assert X.impact_bps(1e6, None, 0.02) is None and X.impact_bps(1e6, 1e8, None) is None
    assert X.days_to_liquidate(2e7, 1e8) == pytest.approx(1.0) and X.days_to_liquidate(1.0, 0) is None


def test_fills_and_cost_estimates_pay_the_larger_of_schedule_and_impact():
    from nexus.masterai.costs import fill_price
    assert fill_price(1000.0, "buy", "CNC") == pytest.approx(1000.3)                 # 3 bp schedule
    assert fill_price(1000.0, "buy", "CNC", impact_bps=20.0) == pytest.approx(1002.0)
    assert fill_price(1000.0, "sell", "CNC", impact_bps=1.0) == pytest.approx(999.7)  # impact below schedule: schedule
    inst = {"product": "CNC", "kind": "EQ"}
    base = G.round_trip_cost([(inst, "buy", 100, 1000.0)], stop_share=0.0)
    big = G.round_trip_cost([(inst, "buy", 100, 1000.0)], stop_share=0.0, impact=[20.0])
    assert base["impact_extra"] == 0.0 and big["impact_extra"] == pytest.approx(1e5 * (40 - 6) / 1e4)
    assert big["total"] - base["total"] == pytest.approx(big["impact_extra"], abs=0.02)
    passive = G.round_trip_cost([(inst, "buy", 100, 1000.0)], stop_share=0.0, passive_entry=True, impact=[20.0])
    assert passive["impact_extra"] == pytest.approx(1e5 * (40 - 3) / 1e4)        # a resting fill still pays impact


def test_fund_impact_uses_the_stocks_own_volume_and_volatility_and_skips_index_legs(tmp_path):
    from datetime import datetime, timezone

    from test_masterai import _fund
    wall = [datetime(2026, 12, 15, 4, 40, tzinfo=timezone.utc).timestamp()]
    fund, _s, _n, _f = _fund(tmp_path, wall)
    n = 80
    c = 500.0 * np.exp(np.cumsum(np.where(np.arange(n) % 2 == 0, 0.01, -0.01)))
    fund.hist.daily["dhan:NSE_EQ:1"] = np.column_stack([np.arange(n) * 86400.0, c, c, c, c, np.full(n, 1e5)])
    eq = {"key": "dhan:NSE_EQ:1", "kind": "EQ", "product": "CNC", "und": "AAA", "index": False}
    adv, sig = fund._liq_stats(eq)
    assert adv == pytest.approx(float(np.mean(c[-20:] * 1e5))) and sig == pytest.approx(0.01, rel=0.02)
    assert fund._impact_bps(eq, 0.01 * adv) == pytest.approx(1e4 * sig * 0.1)
    fut = {"key": "dhan:NSE_FNO:77", "kind": "FUT", "product": "FUT", "und": "AAA", "index": False, "spot_key": "dhan:NSE_EQ:1"}
    assert fund._impact_bps(fut, 0.01 * adv) == pytest.approx(1e4 * sig * 0.1)       # cash volume as the proxy
    idx = {"key": "dhan:NSE_FNO:500", "kind": "FUT", "product": "FUT", "und": "NIFTY", "index": True}
    assert fund._impact_bps(idx, 1e7) is None


def test_ou_fit_recovers_the_half_life_and_rejects_a_random_walk():
    from nexus.masterai import quantlib as Q
    rng = np.random.default_rng(7)
    kappa, mu, n = 0.1, 2.0, 4000
    b = math.exp(-kappa)
    x = np.empty(n)
    x[0] = mu
    for t in range(1, n):
        x[t] = mu + b * (x[t - 1] - mu) + rng.normal(0, 0.1)
    f = Q.ou_fit(x)
    assert f["half_life"] == pytest.approx(math.log(2) / kappa, rel=0.2) and f["mu"] == pytest.approx(mu, abs=0.1)
    rw = np.cumsum(rng.normal(0, 1, 4000))
    g = Q.ou_fit(rw)
    assert g is None or g["half_life"] > 100                                   # no usable mean reversion


def test_kalman_beta_tracks_a_drifting_hedge_ratio_better_than_a_static_one_out_of_sample():
    from nexus.masterai import quantlib as Q
    rng = np.random.default_rng(8)
    n = 1500
    beta = np.linspace(0.5, 1.5, n)
    x = rng.normal(0, 0.01, n)
    y = beta * x + rng.normal(0, 0.003, n)
    k = Q.kalman_beta(y, x, q=1e-5, r=0.003 ** 2)
    assert k["last"] == pytest.approx(1.5, abs=0.15)
    half = n // 2
    b_static = float(np.dot(x[:half], y[:half]) / np.dot(x[:half], x[:half]))
    err_k = y[half:] - k["beta"][half - 1:-1] * x[half:]                         # yesterday's filtered beta: no look-ahead
    err_s = y[half:] - b_static * x[half:]
    assert err_k.var() < 0.8 * err_s.var()


def test_variance_strip_recovers_black_scholes_variance():
    from nexus.masterai import quantlib as Q
    from nexus.options import bs_price
    F, T, r, sig = 100.0, 0.1, 0.06, 0.2
    ks = np.arange(40.0, 181.0, 1.0)
    s0 = F * math.exp(-r * T)                                                   # spot with q = 0 so the forward is F
    c = [bs_price(s0, k, T, r, 0.0, sig, "C") for k in ks]
    p = [bs_price(s0, k, T, r, 0.0, sig, "P") for k in ks]
    v = Q.variance_strip(ks, c, p, F, T, r)
    assert v == pytest.approx(sig * sig, rel=0.02)
    assert Q.variance_strip(ks[:3], c[:3], p[:3], F, T, r) is None


def test_correlation_eigen_measures_how_much_the_book_moves_as_one():
    from nexus.masterai import risk as R
    rng = np.random.default_rng(9)
    m = rng.normal(0, 0.01, 500)
    one = m[:, None] * 1.0 + rng.normal(0, 0.003, (500, 10))
    ind = rng.normal(0, 0.01, (500, 10))
    a, b = R.correlation_eigen(one), R.correlation_eigen(ind)
    assert a["absorption"] > 0.85 and a["effective_bets"] < 2.5
    assert b["absorption"] < 0.2 and b["effective_bets"] > 8.5
    assert R.correlation_eigen(np.zeros((5, 3))) is None


def _ledger():
    from nexus.masterai.book import Book
    bk = Book(":memory:", corpus=5_000_000.0, clock=lambda: 1_790_000_000.0)
    fut = {"key": "dhan:NSE_FNO:1", "sym": "AAA FUT", "kind": "FUT", "product": "FUT", "und": "AAA"}
    eq = {"key": "dhan:NSE_EQ:2", "sym": "BBB", "kind": "EQ", "product": "CNC", "und": "BBB"}
    opt = {"key": "dhan:NSE_FNO:3", "sym": "NIFTY CE", "kind": "CE", "product": "OPT", "und": "NIFTY"}
    t1 = bk.new_trade("A", "AAA", "FUT", 1)
    bk.fill(t1, fut, "buy", 500, 1000.0, 1000.0)
    bk.fill(t1, fut, "sell", 200, 1012.5, 1012.5)                    # partial close
    bk.fill(t1, fut, "sell", 500, 995.0, 995.0)                      # flips through zero to short 200
    t2 = bk.new_trade("B", "BBB", "EQ_CNC", 1)
    bk.fill(t2, eq, "buy", 100, 250.0, 250.0)
    t3 = bk.new_trade("C", "NIFTY", "STRADDLE", -1)
    bk.fill(t3, opt, "sell", 75, 120.0, 120.0)
    bk.fill(t3, opt, "buy", 75, 90.5, 90.5)
    return bk


def test_the_ledger_replays_to_the_book_exactly():
    from nexus.masterai import reconcile as RC
    bk = _ledger()
    rec = RC.reconcile(bk.all_fills(), bk.leg_rows(), bk.cash, bk.charges_total, bk.corpus)
    assert rec["ok"], rec
    assert rec["n_fills"] == 6 and abs(rec["cash_diff"]) < 0.05 and rec["n_breaks"] == 0 and len(rec["head"]) == 64


def test_a_tampered_fill_breaks_the_reconciliation_and_every_later_hash():
    from nexus.masterai import reconcile as RC
    bk = _ledger()
    before = RC.chain(bk.all_fills())
    bk.con.execute("UPDATE fills SET price = 1020.0 WHERE id = 2")      # rewrite history: a better exit
    bk.con.commit()
    fills = bk.all_fills()
    rec = RC.reconcile(fills, bk.leg_rows(), bk.cash, bk.charges_total, bk.corpus)
    assert not rec["ok"] and (rec["n_breaks"] > 0 or abs(rec["cash_diff"]) > 1.0)
    assert rec["head"] != before
    assert RC.chain(fills[:1]) == RC.chain(_ledger().all_fills()[:1])  # links before the change are unchanged
    assert RC.chain(list(reversed(fills))) != RC.chain(fills)          # order matters
