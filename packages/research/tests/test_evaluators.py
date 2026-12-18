import math

import numpy as np
import pandas as pd
import pytest
from scipy import stats as sst
from sklearn.metrics import f1_score, r2_score, roc_auc_score

from nexus_research.evaluators import metrics as M
from nexus_research.evaluators import splits as S
from nexus_research.evaluators import stats as T


# ----------------------------------------------------------------------------- splits
def test_walk_forward_folds_never_leak():
    folds = S.walk_forward(1000, first_test=400, test_len=100, horizon=20, embargo=5)
    assert len(folds) == 6
    for f in folds:
        f.check_no_overlap(horizon=20, embargo=5)
        assert f.train.max() == f.test.min() - 20 - 5 - 1
        assert not set(f.train) & set(f.test)


def test_rolling_walk_forward_window_length():
    folds = S.walk_forward(600, first_test=300, test_len=100, horizon=10, expanding=False, train_len=200)
    assert all(len(f.train) == 200 for f in folds)


def test_cpcv_combinations_paths_and_purging():
    res = S.cpcv(600, n_groups=6, n_test_groups=2, horizon=10, embargo=5)
    assert len(res) == math.comb(6, 2)
    for _, f in res:
        f.check_no_overlap(horizon=10, embargo=5)
    paths = S.cpcv_paths(6, 2)
    assert len(paths) == 5 and all(len(p) == 6 for p in paths)
    for g in range(6):                                 # each group tested once per path, in distinct combinations
        assert len({p[g][1] for p in paths}) == 5


def test_leakage_check_catches_a_bad_fold():
    bad = S.Fold(np.arange(0, 95), np.arange(100, 150))
    with pytest.raises(AssertionError):
        bad.check_no_overlap(horizon=10)


# ----------------------------------------------------------------------------- multiple testing
def test_holm_and_bh_against_hand_values_and_scipy():
    p = [0.01, 0.04, 0.03, 0.005]
    assert np.allclose(T.holm(p), [0.03, 0.06, 0.06, 0.02])
    assert np.allclose(T.benjamini_hochberg(p), [0.02, 0.04, 0.04, 0.02])
    rng = np.random.default_rng(1)
    q = rng.uniform(size=40) ** 2
    assert np.allclose(T.benjamini_hochberg(q), sst.false_discovery_control(q, method="bh"))


# ----------------------------------------------------------------------------- bootstrap
def test_block_bootstrap_identical_models_and_shift():
    rng = np.random.default_rng(0)
    loss = rng.normal(1, 0.3, 3000)
    blocks = np.repeat(np.arange(30), 100)
    r = T.paired_block_bootstrap_mean(loss, loss, blocks, n_boot=2000, seed=1)
    assert r.estimate == 0 and r.p_two_sided == 1.0
    r2 = T.paired_block_bootstrap_mean(loss + 0.05, loss, blocks, n_boot=2000, seed=1)
    assert abs(r2.estimate - 0.05) < 1e-12 and r2.p_two_sided < 0.01
    r3 = T.paired_block_bootstrap_mean(loss + 0.05, loss, blocks, n_boot=2000, seed=1)
    assert r3 == r2                                   # deterministic given the seed


def test_general_bootstrap_auc_difference():
    rng = np.random.default_rng(2)
    y = rng.integers(0, 2, 2000)
    good = y + rng.normal(0, 1, 2000)
    noise = rng.normal(0, 1, 2000)
    blocks = np.repeat(np.arange(40), 50)
    r = T.paired_block_bootstrap(M.auc, y, good, noise, blocks, n_boot=300, seed=3)
    assert r.estimate > 0.15 and r.lo > 0 and r.p_two_sided < 0.01


def test_tost():
    assert T.tost(0.0, 0.001, 0.01) < 1e-6
    assert T.tost(0.02, 0.001, 0.01) > 0.99


# ----------------------------------------------------------------------------- Sharpe inference
def test_psr_and_expected_max_sharpe():
    rng = np.random.default_rng(3)
    r = rng.normal(0.001, 0.01, 2000)                 # per-period SR ~ 0.1
    assert T.probabilistic_sharpe_ratio(r, 0.0) > 0.99
    assert abs(T.probabilistic_sharpe_ratio(r, T.sharpe(r)) - 0.5) < 1e-9
    sims = np.random.default_rng(4).normal(size=(20000, 100)).max(1).mean()
    assert abs(T.expected_max_sharpe(100, 1.0) - sims) < 0.05     # False Strategy Theorem approximation
    assert T.expected_max_sharpe(1, 1.0) == 0.0
    assert T.deflated_sharpe_ratio(r, 500, 0.002) < T.probabilistic_sharpe_ratio(r, 0.0)


def test_pbo_noise_vs_real_edge():
    rng = np.random.default_rng(5)
    noise = rng.normal(0, 0.01, (1200, 20))
    p_noise = T.pbo_cscv(noise, n_splits=10)["pbo"]
    assert 0.2 < p_noise < 0.8
    edge = noise.copy()
    edge[:, 7] += 0.004                                # one genuinely better configuration
    res = T.pbo_cscv(edge, n_splits=10)
    assert res["pbo"] < 0.05 and res["n_combinations"] == math.comb(10, 5)


def test_newey_west():
    rng = np.random.default_rng(6)
    t0, p0 = T.newey_west_tstat(rng.normal(0, 1, 2000))
    t1, p1 = T.newey_west_tstat(rng.normal(0.2, 1, 2000))
    assert abs(t0) < 3.5 and t1 > 5 and p1 < 1e-6


# ----------------------------------------------------------------------------- metrics
def test_metrics_against_sklearn():
    rng = np.random.default_rng(7)
    y = rng.integers(0, 2, 500)
    s = y * 0.5 + rng.normal(0, 1, 500)
    assert abs(M.auc(y, s) - roc_auc_score(y, s)) < 1e-12
    yc, yh = rng.integers(0, 3, 500), rng.integers(0, 3, 500)
    assert abs(M.macro_f1(yc, yh, [0, 1, 2]) - f1_score(yc, yh, average="macro")) < 1e-12
    a, b = rng.normal(size=300), rng.normal(size=300)
    assert abs(M.r2(a, b) - r2_score(a, b)) < 1e-12


def test_calibration_and_volatility_losses():
    rng = np.random.default_rng(8)
    p = rng.uniform(size=50000)
    y = rng.uniform(size=50000) < p
    assert M.ece(y, p) < 0.01
    assert M.brier_skill(y, p, y.mean()) > 0.3
    v = rng.uniform(0.5, 2, 100)
    assert M.qlike(v, v) == pytest.approx(0.0)
    assert M.qlike(v, v * 1.5) > 0


def test_shuffled_null_keeps_class_shares():
    rng = np.random.default_rng(9)
    y = rng.integers(0, 3, 1200)
    months = np.repeat(np.arange(12), 100)
    null_mean, null_sd = M.shuffled_null_macro_f1(y, y, months, [0, 1, 2], n_perm=50)
    assert 0.2 < null_mean < 0.45 and null_sd > 0
    assert M.macro_f1(y, y, [0, 1, 2]) - null_mean > 0.5


def test_cross_sectional_ic_and_portfolio_stats():
    df = pd.DataFrame({"d": np.repeat([1, 2, 3], 10), "s": np.tile(np.arange(10), 3), "y": np.tile(np.arange(10), 3)})
    assert np.allclose(M.cross_sectional_ic(df, "d", "s", "y").values, 1.0)
    r = np.array([0.1, -0.5, 0.2])
    assert M.max_drawdown(r) == pytest.approx(-0.5)
    w = pd.DataFrame({"a": [0.5, 0.5, 0.0], "b": [0.5, 0.0, 1.0]})
    assert M.turnover(w).tolist() == [0.5, 0.25, 0.75]
