"""Tear-sheet metrics (perf.py), kill-side statistics (evidence.py) and OHLC volatility estimators (volest.py)."""
from __future__ import annotations

import math

import numpy as np
import pytest

from nexus.masterai import evidence as E
from nexus.masterai import perf as P
from nexus.masterai import volest as V


# ------------------------------------------------------------------ perf
def test_sharpe_sortino_omega_on_known_series():
    r = np.array([0.01, -0.01] * 50)
    assert P.sharpe(r) == pytest.approx(0.0)
    assert P.omega(r) == pytest.approx(1.0)
    r2 = np.array([0.02, -0.01, 0.02, -0.01] * 25)
    mu, sd = r2.mean(), r2.std(ddof=1)
    assert P.sharpe(r2) == pytest.approx(mu / sd * math.sqrt(252))
    dd = math.sqrt(np.mean(np.minimum(r2, 0) ** 2))
    assert P.sortino(r2) == pytest.approx(mu / dd * math.sqrt(252))
    assert P.omega(r2) == pytest.approx(0.02 * 50 / (0.01 * 50))


def test_drawdown_recovery_and_ulcer():
    eq = np.array([100, 110, 99, 88, 95, 111, 105])
    d = P.drawdowns(eq)
    assert d["max_dd"] == pytest.approx(0.2) and d["peak_i"] == 1 and d["trough_i"] == 3
    assert d["recovery_i"] == 5 and d["recovery_periods"] == 2
    assert d["longest_underwater"] == 3
    assert d["underwater_now"] == pytest.approx(1 - 105 / 111)


def test_cornish_fisher_equals_normal_without_skew_or_fat_tails_and_exceeds_it_with_a_left_tail():
    rng = np.random.default_rng(0)
    n = rng.normal(0, 0.01, 200000)
    cf = P.cornish_fisher_var(n)
    assert cf["var"] == pytest.approx(cf["var_normal"], rel=0.03)
    crash = np.where(rng.uniform(size=200000) < 0.02, -0.06, rng.normal(0.001, 0.008, 200000))
    cf2 = P.cornish_fisher_var(crash)
    assert cf2["skew"] < 0 and cf2["var"] > cf2["var_normal"]


def test_min_track_record_matches_the_closed_form_for_normal_returns():
    rng = np.random.default_rng(1)
    r = rng.normal(0.001, 0.01, 100000)
    sr = r.mean() / r.std(ddof=1)
    z = 1.6448536269514722
    assert P.min_track_record(r) == pytest.approx(1 + (1 + sr * sr / 2) * (z / sr) ** 2, rel=0.02)
    assert P.min_track_record(-np.abs(r)) is None


def test_min_backtest_length_grows_with_trials():
    one, many = P.min_backtest_length(2, 1.0), P.min_backtest_length(1000, 1.0)
    assert 0 < one < many and many == pytest.approx(E.expected_max_sr(1000, 1.0) ** 2)


def test_sign_flip_pvalue_is_uniform_ish_on_noise_and_small_on_drift():
    rng = np.random.default_rng(2)
    ps = [P.sign_flip_pvalue(rng.normal(0, 1, 250), n_perm=999, seed=i) for i in range(200)]
    assert 0.03 <= np.mean(np.array(ps) < 0.05) <= 0.09
    assert P.sign_flip_pvalue(rng.normal(0.3, 1, 250), n_perm=999) < 0.01


def test_information_ratio_treynor_and_tearsheet():
    rng = np.random.default_rng(3)
    m = rng.normal(0.0004, 0.01, 1000)
    r = 0.0002 + 0.8 * m + rng.normal(0, 0.005, 1000)
    t = P.tearsheet(r, bench=m, n_trials=10)
    assert t["beta"] == pytest.approx(0.8, abs=0.05)
    assert t["n"] == 1000 and t["max_dd"] > 0 and t["var99_cf"]["var"] > 0
    assert P.treynor(rng.normal(0, 0.01, 500), m[:500]) is None          # beta ~ 0: undefined, not a big number
    assert P.information_ratio(r, m)["tracking_error"] > 0


# ------------------------------------------------------------------ kill side
def test_always_valid_fail_rarely_kills_a_breakeven_agent_and_quickly_kills_a_loser():
    rng = np.random.default_rng(4)
    alpha = 0.05 / 23
    killed = 0
    for _ in range(400):
        rs = rng.normal(0.0, 1.0, 300)
        if any(E.always_valid_fail(rs[:n], alpha)["fail"] for n in range(20, 301, 10)):
            killed += 1
    assert killed / 400 <= alpha + 0.01
    loser = [next((n for n in range(5, 301) if E.always_valid_fail(rng.normal(-0.4, 1.0, 300)[:n], alpha)["fail"]), None)
             for _ in range(50)]
    assert sum(x is not None for x in loser) >= 48 and np.median([x for x in loser if x]) < 200


def test_cusum_alarms_after_a_break_not_before():
    rng = np.random.default_rng(5)
    rs = np.r_[rng.normal(0.4, 1.0, 100), rng.normal(-0.6, 1.0, 100)]
    c = E.cusum_down(rs, mu0=0.4, sd=1.0)
    assert c["alarm"] and c["alarm_at"] >= 95
    assert not E.cusum_down(rng.normal(0.4, 1.0, 100), mu0=0.4, sd=1.0)["alarm"]


def test_session_sums_group_same_day_trades():
    assert E.session_sums([1.0, -0.5, 2.0, None, 0.5], ["d1", "d1", "d2", "d2", "d3"]) == [0.5, 2.0, 0.5]


# ------------------------------------------------------------------ volatility estimators
def _bars(n=400, sig=0.02, gap=0.0, steps=200, seed=6):
    """Daily OHLC from a driftless random walk sampled ``steps`` times a day, with an overnight gap of sd ``gap``."""
    rng = np.random.default_rng(seed)
    o, h, l, c = (np.empty(n) for _ in range(4))
    prev = 100.0
    for d in range(n):
        op = prev * math.exp(rng.normal(0, gap)) if gap else prev
        path = op * np.exp(np.cumsum(rng.normal(0, sig / math.sqrt(steps), steps)))
        o[d], h[d], l[d], c[d] = op, max(op, path.max()), min(op, path.min()), path[-1]
        prev = c[d]
    return o, h, l, c


def test_range_estimators_recover_the_intraday_sigma_and_beat_close_to_close():
    est = {"pk": [], "gk": [], "rs": [], "yz": [], "cc": []}
    for s in range(30):
        o, h, l, c = _bars(n=60, seed=10 + s)
        est["pk"].append(V.parkinson(h, l))
        est["gk"].append(V.garman_klass(o, h, l, c))
        est["rs"].append(V.rogers_satchell(o, h, l, c))
        est["yz"].append(V.yang_zhang(o, h, l, c))
        est["cc"].append(V.close_to_close(c))
    for k in ("pk", "gk", "rs", "yz", "cc"):
        assert np.mean(est[k]) == pytest.approx(0.02, rel=0.12), k        # discrete sampling biases ranges a little low
    assert np.std(est["gk"]) < np.std(est["cc"]) and np.std(est["pk"]) < np.std(est["cc"])


def test_yang_zhang_sees_overnight_gaps_that_range_estimators_miss():
    o, h, l, c = _bars(n=400, sig=0.015, gap=0.01, seed=7)
    true = math.sqrt(0.015 ** 2 + 0.01 ** 2)
    assert V.yang_zhang(o, h, l, c) == pytest.approx(true, rel=0.1)
    assert V.garman_klass(o, h, l, c) < 0.8 * true


def test_har_rv_forecasts_persistent_volatility_better_than_a_constant():
    rng = np.random.default_rng(8)
    lv = np.zeros(1500)
    for t in range(1, 1500):
        lv[t] = 0.98 * lv[t - 1] + rng.normal(0, 0.15)
    sig = 0.015 * np.exp(lv)
    rv = (sig * rng.standard_normal(1500)) ** 2 * 0.3 + 0.7 * sig ** 2      # a noisy but informative proxy
    har = V.har_rv(rv[:1000])
    assert har["r2"] > 0.3 and har["vol_next"] > 0
    b0, bd, bw, bm = har["b"]
    err_h, err_c = [], []
    for t in range(1000, 1499):                                            # out of sample, coefficients frozen
        f = b0 + bd * rv[t] + bw * rv[t - 4:t + 1].mean() + bm * rv[t - 21:t + 1].mean()
        err_h.append((math.log(max(f, 1e-12)) - math.log(sig[t + 1] ** 2)) ** 2)
        err_c.append((math.log(rv[:1000].mean()) - math.log(sig[t + 1] ** 2)) ** 2)
    assert np.mean(err_h) < 0.5 * np.mean(err_c)
    assert V.har_rv(rv[:50]) is None
