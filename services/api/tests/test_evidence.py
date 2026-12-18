"""Evidence statistics (nexus/masterai/evidence.py): each formula against a known answer or a simulation."""
from __future__ import annotations

import math

import numpy as np
import pytest

from nexus.masterai import evidence as E


def test_clustered_t_matches_naive_for_singleton_clusters():
    rng = np.random.default_rng(1)
    x = rng.normal(0.1, 1.0, 400)
    c = E.clustered_t(x, range(400))
    # CR1 with one observation per cluster equals the naive t up to the (G/(G-1)) and ddof factors
    assert c["groups"] == 400
    assert c["t"] == pytest.approx(c["t_naive"], rel=0.01)


def test_clustered_t_deflates_correlated_same_day_trades():
    """100 days x 20 trades sharing the day's shock: the per-trade t overstates the evidence about sqrt(20)-fold."""
    rng = np.random.default_rng(2)
    day_shock = rng.normal(0.05, 1.0, 100)
    x = np.repeat(day_shock, 20) + rng.normal(0, 0.05, 2000)
    days = np.repeat(np.arange(100), 20)
    c = E.clustered_t(x, days)
    assert c["groups"] == 100
    assert abs(c["t"]) < abs(c["t_naive"]) / 3
    daily = E.clustered_t(day_shock, range(100))
    assert c["t"] == pytest.approx(daily["t"], rel=0.1)


def test_clustered_t_accepts_tuple_labels():
    c = E.clustered_t([1.0, 2.0, 3.0, 4.0], [(2026, 1), (2026, 1), (2026, 2), (2026, 2)])
    assert c["groups"] == 2


def test_newey_west_reduces_t_for_overlapping_returns():
    rng = np.random.default_rng(3)
    e = rng.normal(0.02, 1.0, 3000)
    over = np.convolve(e, np.ones(10), "valid")          # 10-day overlapping sums: strongly autocorrelated
    nw0, nw10 = E.newey_west_t(over, 0), E.newey_west_t(over, 10)
    assert abs(nw10["t"]) < abs(nw0["t"]) / 2


def test_psr_and_dsr_known_values():
    # PSR with sr = sr_ref is exactly one half
    assert E.psr(0.1, 250, 0.0, 3.0, 0.1) == pytest.approx(0.5)
    # normal returns, SR 0.1 per period over 250 periods: z = 0.1 * sqrt(249) / sqrt(1 + 0.5 * 0.01)
    z = 0.1 * math.sqrt(249) / math.sqrt(1 + 0.5 * 0.01)
    assert E.psr(0.1, 250, 0.0, 3.0) == pytest.approx(E._N.cdf(z), rel=1e-9)
    # the luck benchmark grows with the number of trials
    v = 1 / 249
    assert 0 < E.expected_max_sr(10, v) < E.expected_max_sr(100, v) < E.expected_max_sr(1000, v)
    assert E.expected_max_sr(1, v) == 0.0


def test_dsr_kills_the_best_of_many_noise_strategies():
    """Pick the best of 200 pure-noise strategies: its PSR looks convincing, its DSR (200 trials) does not."""
    rng = np.random.default_rng(4)
    psrs, dsrs = [], []
    for _ in range(20):
        M = rng.normal(0, 0.01, (500, 200))
        best = M[:, int(np.argmax(M.mean(0) / M.std(0)))]
        d = E.deflated_sharpe(best, n_trials=200)
        psrs.append(d["psr"])
        dsrs.append(d["dsr"])
    assert np.mean(np.array(psrs) > 0.95) >= 0.9          # the naive PSR is fooled almost every time
    assert np.mean(np.array(dsrs) > 0.95) <= 0.1          # the deflated one rarely is
    assert 0.3 < float(np.mean(dsrs)) < 0.7               # theory: the luckiest of N sits near its own benchmark


def test_dsr_keeps_a_real_edge():
    rng = np.random.default_rng(5)
    x = rng.normal(0.25, 1.0, 1000)                       # per-period SR 0.25: real
    assert E.deflated_sharpe(x, n_trials=200)["dsr"] > 0.99


def test_pbo_high_for_noise_low_for_a_planted_signal():
    rng = np.random.default_rng(6)
    noise = rng.normal(0, 1, (480, 30))
    assert E.pbo_cscv(noise, s=12)["pbo"] > 0.3
    planted = noise.copy()
    planted[:, 7] += 0.4                                    # one variant with a persistent edge
    assert E.pbo_cscv(planted, s=12)["pbo"] < 0.05
    assert E.pbo_cscv(noise[:10], s=12) is None             # too few periods for 12 blocks


def test_hlz_hurdle():
    assert E.hlz_hurdle(1) == 3.0                           # HLZ floor
    assert E.hlz_hurdle(1000) > 3.0                         # Bonferroni takes over
    assert E.hlz_hurdle(1000) == pytest.approx(E._N.inv_cdf(1 - 0.05 / 2000))


def test_auc_ci_hanley_mcneil():
    ci = E.auc_ci(0.52, 2000, 2000)
    # textbook value: SE ~ 0.0091 for AUC 0.52 with 2,000 of each class
    assert ci["se"] == pytest.approx(0.0091, abs=0.0004)
    assert ci["lo"] < 0.505 < ci["hi"]
    small = E.auc_ci(0.52, 100, 100)
    assert small["lo"] < 0.5 < small["hi"]                  # 0.52 on 200 rows is indistinguishable from a coin
    assert E.auc_ci(1.0, 10, 10) is None


def test_beta_alpha_recovers_planted_values():
    rng = np.random.default_rng(7)
    m = rng.normal(0.0004, 0.01, 2000)
    y = 0.0002 + 0.8 * m + rng.normal(0, 0.004, 2000)
    ba = E.beta_alpha(y, m, lags=5)
    assert ba["beta"] == pytest.approx(0.8, abs=0.03)
    assert ba["alpha"] == pytest.approx(0.0002, abs=0.0001)
    assert ba["alpha_t"] > 1.5


@pytest.mark.parametrize("p_win,b", [(0.40, 1.5), (0.60, 2 / 3)])
def test_always_valid_promotion_controls_false_promotions(p_win, b):
    """A no-edge agent checked after EVERY trade for 300 trades is promoted at most ~alpha of the time."""
    rng = np.random.default_rng(8)
    alpha, paths, hits = 0.05, 400, 0
    for _ in range(paths):
        rs = np.where(rng.random(300) < p_win, b, -1.0) + rng.normal(0, 0.15, 300)
        for k in range(2, 301):
            if E.always_valid_pass(rs[:k], alpha)["pass"]:
                hits += 1
                break
    assert hits / paths <= alpha + 0.02


def test_always_valid_promotion_has_power_for_a_real_edge():
    rng = np.random.default_rng(9)
    found = 0
    for _ in range(100):
        rs = np.where(rng.random(400) < 0.55, 1.5, -1.0)     # +0.375R a trade
        if any(E.always_valid_pass(rs[:k], 0.05)["pass"] for k in range(20, 401, 10)):
            found += 1
    assert found >= 90


def test_promotion_boundary_shape():
    b = [E.promotion_boundary(n, 0.01, 1.0) for n in (10, 30, 100, 300, 1000)]
    assert all(x < y for x, y in zip(b, b[1:]))             # the required sum grows ...
    assert all(x / n > y / m for (x, n), (y, m) in zip(zip(b, (10, 30, 100, 300, 1000)), zip(b[1:], (30, 100, 300, 1000))))
    assert E.promotion_boundary(0, 0.01, 1.0) == math.inf
