"""Portfolio construction (nexus/masterai/construct.py): covariance shrinkage, risk-parity baselines, the constrained
long/short optimiser and portfolio Kelly."""
from __future__ import annotations

import numpy as np
import pytest

from nexus.masterai import construct as K


def _factor_cov(n=30, seed=0):
    rng = np.random.default_rng(seed)
    b = rng.uniform(0.6, 1.4, n)
    s = rng.uniform(0.01, 0.025, n)
    return 0.012 ** 2 * np.outer(b, b) + np.diag(s ** 2), b


def test_ledoit_wolf_beats_the_sample_covariance_when_assets_rival_observations():
    C, _b = _factor_cov(60)
    rng = np.random.default_rng(1)
    L = np.linalg.cholesky(C)
    err_s, err_lw = [], []
    for _ in range(20):
        X = rng.standard_normal((70, 60)) @ L.T                         # 70 days, 60 stocks
        S = np.cov(X, rowvar=False, bias=True)
        lw, k = K.ledoit_wolf(X)
        assert 0.0 <= k <= 1.0
        assert np.linalg.eigvalsh(lw).min() > 0                          # well conditioned
        err_s.append(np.linalg.norm(S - C))
        err_lw.append(np.linalg.norm(lw - C))
    assert np.mean(err_lw) < np.mean(err_s)


def test_ledoit_wolf_shrinks_hard_when_truth_is_the_identity_and_little_with_much_data():
    rng = np.random.default_rng(2)
    _lw, k_id = K.ledoit_wolf(rng.standard_normal((50, 40)))
    C, _b = _factor_cov(10)
    X = rng.standard_normal((20000, 10)) @ np.linalg.cholesky(C).T
    _lw2, k_big = K.ledoit_wolf(X)
    assert k_id > 0.5 and k_big < 0.05


def test_erc_equalises_risk_contributions():
    C, _b = _factor_cov(25)
    w = K.erc_weights(C)
    rc = K.risk_contributions(w, C)
    assert w.sum() == pytest.approx(1.0) and (w > 0).all()
    assert rc.max() - rc.min() < 1e-6


def test_hrp_splits_two_identical_blocks_evenly_and_stays_long_only():
    blk = 0.0004 * (0.7 * np.ones((5, 5)) + 0.3 * np.eye(5))
    C = np.block([[blk, np.zeros((5, 5))], [np.zeros((5, 5)), blk]])
    w = K.hrp_weights(C)
    assert w.sum() == pytest.approx(1.0) and (w > 0).all()
    assert w[:5].sum() == pytest.approx(0.5, abs=1e-9)
    C2, _b = _factor_cov(30)
    assert (K.hrp_weights(C2) > 0).all()


def test_long_short_respects_every_constraint():
    rng = np.random.default_rng(3)
    C, b = _factor_cov(40)
    alpha = rng.normal(0, 0.0005, 40)
    shortable = rng.uniform(size=40) < 0.6                               # about 60% have a stock future
    res = K.long_short(alpha, C, b, shortable, max_w=0.05, gross=1.0, risk_aversion=5.0)
    w = res["w"]
    assert res["ok"], res["message"]
    assert abs(w.sum()) < 1e-6                                            # dollar neutral
    assert abs(b @ w) < 1e-6                                              # beta neutral
    assert np.abs(w).max() <= 0.05 + 1e-9                                 # per-name cap
    assert np.abs(w).sum() <= 1.0 + 1e-6                                  # gross cap
    assert (w[~shortable] >= -1e-12).all()                                # no overnight cash shorts
    assert alpha @ w > 0


def test_long_short_with_no_alpha_holds_nothing_and_ranks_by_alpha_when_risk_is_equal():
    C, b = _factor_cov(20)
    zero = K.long_short(np.zeros(20), C, b, np.ones(20, bool))
    assert np.abs(zero["w"]).sum() < 1e-8
    D = np.diag(np.full(6, 0.02 ** 2))
    a = np.array([3, 2, 1, -1, -2, -3]) * 1e-4
    w = K.long_short(a, D, np.ones(6), np.ones(6, bool), max_w=1.0, gross=10.0, risk_aversion=1.0)["w"]
    assert w == pytest.approx(a / 0.02 ** 2, abs=1e-6)                   # unconstrained: w = alpha / (lambda sigma^2)
    # a binding gross cap acts as an L1 penalty: alphas are soft-thresholded, the smallest go to zero
    w1 = K.long_short(a, D, np.ones(6), np.ones(6, bool), max_w=1.0, gross=1.0, risk_aversion=1.0)["w"]
    assert w1 == pytest.approx(np.array([1.5, 0.5, 0, 0, -0.5, -1.5]) * 1e-4 / 0.02 ** 2, abs=1e-6)


def test_fractional_kelly_single_asset_and_gross_cap():
    f = K.fractional_kelly([0.0004], [[0.0002]], fraction=0.25)
    assert f[0] == pytest.approx(0.25 * 0.0004 / 0.0002)
    C, _b = _factor_cov(10)
    big = K.fractional_kelly(np.full(10, 0.01), C, fraction=1.0, gross_cap=1.5)
    assert np.abs(big).sum() == pytest.approx(1.5)


def test_lot_rounding_reports_capacity_and_keeps_the_book_near_dollar_neutral():
    from nexus.masterai import construct as C
    # exact multiples: nothing to round
    r = C.round_to_lots([0.1, -0.1], 1e7, [1000.0, 500.0], [100, 200])
    assert list(r["lots"]) == [10, -10] and r["net_inr"] == 0.0 and r["dropped"] == []
    # the fund's reality: Rs 50 L NAV, Rs 6.5 L lots, 42 names a side at 1.19% each: everything rounds to zero
    w = np.r_[np.full(42, 0.5 / 42), np.full(42, -0.5 / 42)]
    r = C.round_to_lots(w, 5e6, np.full(84, 1300.0), np.full(84, 500))
    assert (r["lots"] == 0).all() and len(r["dropped"]) == 84
    assert r["min_nav"] == pytest.approx(6.5e5 / (0.5 / 42))                    # ~Rs 5.5 Cr before every name gets a lot
    # uneven lots: the greedy pass trims the net dollar exposure below one lot and never flips a side
    r = C.round_to_lots([0.3, 0.3, -0.6], 1e7, [1000.0, 1500.0, 800.0], [70, 40, 90], beta=[1.0, 1.2, 0.9])
    assert abs(r["net_inr"]) <= 72_000 and (np.sign(r["lots"]) == [1, 1, -1]).all()
    assert "beta_net_inr" in r and r["l1_gap"] < 0.05
