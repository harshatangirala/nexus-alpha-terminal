"""Portfolio construction (2026-12-17 review, layer 6). Pure numpy/scipy: no broker, no network, no clock.

The fund sizes each trade on its own (CIO quarter-Kelly per trade + a 25%-of-NAV concentration cap) and hedges beta
after the fact. This module is the book-level alternative the review recommends; it is NOT wired into the fund yet
(roadmap, docs/REVIEW_2026-12-17.md), so nothing here changes live paper behaviour.

  * ledoit_wolf    shrinkage covariance (Ledoit & Wolf 2004, "A well-conditioned estimator for large-dimensional
                   covariance matrices"): sample covariance shrunk toward a scaled identity by the optimal intensity.
  * erc_weights    equal risk contribution (Maillard, Roncalli & Teiletche 2010).
  * hrp_weights    hierarchical risk parity (Lopez de Prado 2016): single-linkage tree on correlation distance,
                   recursive bisection by inverse-variance cluster risk. Baselines that need no expected returns.
  * long_short     mean-variance long/short: dollar neutral, beta neutral, per-name cap, gross cap, and names that
                   cannot be shorted overnight (no stock future) restricted to longs. In India a cash short must be
                   squared off the same day; an overnight short is a stock future (or SLB, not modelled).
  * fractional_kelly  f = c * inverse(Sigma) * mu (continuous-time Kelly for a portfolio), scaled to a gross cap.
"""
from __future__ import annotations

import numpy as np


def ledoit_wolf(X) -> tuple[np.ndarray, float]:
    """Shrunk covariance of the rows of X (T observations x N assets) and the shrinkage intensity in [0, 1]."""
    X = np.asarray(X, float)
    X = X - X.mean(axis=0)
    n, p = X.shape
    S = X.T @ X / n
    mu = np.trace(S) / p
    X2 = X ** 2
    beta_ = float((X2.T @ X2).sum()) / n - float((S ** 2).sum())        # sum_t ||x_t x_t' - S||^2 / n
    beta = beta_ / n
    delta = float(((S - mu * np.eye(p)) ** 2).sum())
    shrink = 0.0 if delta <= 0 else float(min(max(beta / delta, 0.0), 1.0))
    return (1 - shrink) * S + shrink * mu * np.eye(p), shrink


def risk_contributions(w, cov) -> np.ndarray:
    w = np.asarray(w, float)
    m = np.asarray(cov, float) @ w
    return w * m / float(w @ m)


def erc_weights(cov, iters: int = 10_000, tol: float = 1e-12) -> np.ndarray:
    """Long-only weights (sum 1) whose risk contributions are equal. Fixed-point iteration w <- 1 / (Sigma w)."""
    C = np.asarray(cov, float)
    w = 1.0 / np.sqrt(np.diag(C))
    w /= w.sum()
    for _ in range(iters):
        new = 1.0 / (C @ w)
        new /= new.sum()
        new = 0.5 * (w + new)                                            # damped: converges for any PD matrix here
        if np.max(np.abs(new - w)) < tol:
            w = new
            break
        w = new
    return w


def hrp_weights(cov) -> np.ndarray:
    """Hierarchical risk parity weights (long only, sum 1)."""
    from scipy.cluster.hierarchy import leaves_list, linkage
    from scipy.spatial.distance import squareform

    C = np.asarray(cov, float)
    sd = np.sqrt(np.diag(C))
    corr = np.clip(C / np.outer(sd, sd), -1.0, 1.0)
    dist = np.sqrt(np.clip(0.5 * (1 - corr), 0.0, None))
    np.fill_diagonal(dist, 0.0)
    order = list(leaves_list(linkage(squareform(dist, checks=False), "single")))

    def cvar(ix):
        sub = C[np.ix_(ix, ix)]
        ivp = 1.0 / np.diag(sub)
        ivp /= ivp.sum()
        return float(ivp @ sub @ ivp)

    w = np.ones(len(C))
    stack = [order]
    while stack:
        items = stack.pop()
        if len(items) < 2:
            continue
        h = len(items) // 2
        a, b = items[:h], items[h:]
        va, vb = cvar(a), cvar(b)
        alpha = 1 - va / (va + vb)
        w[a] *= alpha
        w[b] *= 1 - alpha
        stack += [a, b]
    return w / w.sum()


def long_short(alpha, cov, beta, shortable, max_w: float = 0.05, gross: float = 1.0, risk_aversion: float = 10.0,
               dollar_neutral: bool = True) -> dict:
    """max alpha'w - (lambda/2) w' Sigma w  s.t.  sum w = 0, beta'w = 0, |w_i| <= max_w, w_i >= 0 where not
    shortable, sum |w| <= gross. Weights are fractions of NAV. Returns {w, ok, message, gross, net, beta}."""
    from scipy.optimize import minimize

    a = np.asarray(alpha, float)
    C = np.asarray(cov, float)
    b = np.asarray(beta, float)
    sh = np.asarray(shortable, bool)
    n = len(a)
    # w = u - v with u, v >= 0; v_i fixed at 0 where the name cannot be shorted overnight
    bounds = [(0.0, max_w)] * n + [(0.0, max_w if sh[i] else 0.0) for i in range(n)]

    # Daily alphas (~1e-4) and variances (~1e-4) make the raw objective tiny and SLSQP stops at the start point;
    # dividing by lambda * mean variance gives a unit-scale Hessian without changing the solution.
    scale = max(risk_aversion * float(np.mean(np.diag(C))), 1e-18)

    def split(z):
        return z[:n] - z[n:]

    def obj(z):
        w = split(z)
        return (-(a @ w) + 0.5 * risk_aversion * (w @ C @ w)) / scale

    def grad(z):
        w = split(z)
        g = (-a + risk_aversion * (C @ w)) / scale
        return np.r_[g, -g]

    cons = [{"type": "ineq", "fun": lambda z: gross - z.sum(), "jac": lambda z: -np.ones(2 * n)}]
    if dollar_neutral:
        cons.append({"type": "eq", "fun": lambda z: split(z).sum(), "jac": lambda z: np.r_[np.ones(n), -np.ones(n)]})
    # SLSQP stalls silently on linearly dependent equalities: when every beta is equal, dollar neutral already is
    # beta neutral, so the beta row is dropped.
    if not (dollar_neutral and np.ptp(b) < 1e-12 * max(1.0, float(np.abs(b).max()))):
        cons.append({"type": "eq", "fun": lambda z: b @ split(z), "jac": lambda z: np.r_[b, -b]})
    res = minimize(obj, np.zeros(2 * n), jac=grad, bounds=bounds, constraints=cons, method="SLSQP",
                   options={"maxiter": 500, "ftol": 1e-12})
    w = split(res.x)
    w[np.abs(w) < 1e-10] = 0.0
    return {"w": w, "ok": bool(res.success), "message": str(res.message), "gross": float(np.abs(w).sum()),
            "net": float(w.sum()), "beta": float(b @ w)}


def fractional_kelly(mu, cov, fraction: float = 0.25, gross_cap: float = 1.0) -> np.ndarray:
    """Portfolio Kelly fraction c * inverse(Sigma) mu (per-period mean and covariance), scaled down to the gross cap."""
    f = fraction * np.linalg.solve(np.asarray(cov, float), np.asarray(mu, float))
    g = float(np.abs(f).sum())
    return f * (gross_cap / g) if g > gross_cap else f


def round_to_lots(w, nav: float, price, lot, beta=None) -> dict:
    """Integer futures lots for target weights ``w`` (fractions of NAV, signed), keeping the book as dollar neutral as
    whole lots allow. Nearest-lot rounding, then a greedy pass that moves one lot at a time while that shrinks the net
    dollar exposure without leaving a name on the wrong side. Reports what rounding cost: names that round to zero, the
    L1 distance from the target, the net dollar and beta exposure left, and ``min_nav``: the NAV at which every target
    name gets at least one lot (the capacity floor of a lot-based book)."""
    w = np.asarray(w, float)
    px = np.asarray(price, float)
    lt = np.asarray(lot, float)
    unit = px * lt                                                     # rupees per lot
    ok = np.isfinite(w) & np.isfinite(unit) & (unit > 0)
    tgt = np.where(ok, w * nav / np.where(ok, unit, 1.0), 0.0)        # target lots, fractional
    lots = np.rint(tgt)
    sign = np.sign(tgt)
    for _ in range(int(np.abs(tgt).sum()) + len(w)):
        net = float(lots @ unit)
        best, gain = None, 0.0
        for i in np.nonzero(ok & (sign != 0))[0]:
            for step in (-1.0, 1.0):
                new = lots[i] + step
                if new * sign[i] < 0:                                  # never flip a name to the other side
                    continue
                g = abs(net) - abs(net + step * unit[i]) - abs(new - tgt[i]) * 1e-9
                if g > gain + 1e-9 and abs(new - tgt[i]) <= abs(lots[i] - tgt[i]) + 1.0:
                    best, gain = (i, step), g
        if best is None:
            break
        lots[best[0]] += best[1]
    wr = lots * unit / nav if nav else lots * 0.0
    nz = ok & (np.abs(w) > 0)
    out = {"lots": lots.astype(int), "w": wr, "net_inr": float(lots @ unit), "gross_inr": float(np.abs(lots) @ unit),
           "l1_gap": float(np.abs(wr - np.where(ok, w, 0.0)).sum()),
           "dropped": [int(i) for i in np.nonzero(nz & (lots == 0))[0]],
           "min_nav": float(np.max(unit[nz] / np.abs(w[nz]))) if nz.any() else None}
    if beta is not None:
        b = np.asarray(beta, float)
        out["beta_net_inr"] = float(np.nansum(lots * unit * b))
    return out
