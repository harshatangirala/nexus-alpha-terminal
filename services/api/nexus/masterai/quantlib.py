"""Quant toolkit: the textbook formulas the agents, the risk manager and the hedging engine use.

References are to J. C. Hull, *Options, Futures, and Other Derivatives* (11th ed.): chapter 3 (hedging with futures),
5 (forward and futures prices), 19 (Greeks), 20 (volatility smiles), 22 (VaR and ES), 23 (EWMA and GARCH).
Pure functions on floats and numpy arrays. Every one is unit-tested in tests/test_masterai.py.
"""
from __future__ import annotations

import math
from statistics import NormalDist

import numpy as np

from ..options import bs_greeks, bs_price, ncdf

TRADING_DAYS = 252
_N = NormalDist()


# ------------------------------------------------------------------ futures pricing (Hull ch 5)
def fair_futures(spot: float, r: float, q: float, t: float) -> float:
    """Cost-of-carry price F0 = S0 * exp((r - q) * T)."""
    return spot * math.exp((r - q) * t)


def implied_carry(fut: float, spot: float, t: float) -> float | None:
    """Annualised carry implied by a futures price: ln(F / S) / T."""
    if fut <= 0 or spot <= 0 or t <= 0:
        return None
    return math.log(fut / spot) / t


# ------------------------------------------------------------------ hedging with futures (Hull ch 3)
def min_variance_hedge(ds, df) -> dict | None:
    """Minimum-variance hedge ratio h* = rho * sigma_S / sigma_F from aligned changes (or returns) of the asset and the
    futures; hedge effectiveness = rho^2 (share of variance removed)."""
    a, b = np.asarray(ds, float), np.asarray(df, float)
    ok = np.isfinite(a) & np.isfinite(b)
    a, b = a[ok], b[ok]
    if len(a) < 10:
        return None
    c = np.cov(a, b, ddof=1)
    if c[1, 1] <= 0 or c[0, 0] <= 0:
        return None
    rho = c[0, 1] / math.sqrt(c[0, 0] * c[1, 1])
    return {"h": float(c[0, 1] / c[1, 1]), "rho": float(rho), "sigma_s": float(math.sqrt(c[0, 0])),
            "sigma_f": float(math.sqrt(c[1, 1])), "effectiveness": float(rho * rho), "n": int(len(a))}


def hedge_contracts(h: float, qa: float, qf: float) -> float:
    """Optimal number of contracts N* = h* * QA / QF (QA units hedged, QF units per contract)."""
    return h * qa / qf if qf else 0.0


def beta_hedge_contracts(beta: float, value: float, fut_price: float, lot: int, target_beta: float = 0.0) -> float:
    """Contracts to move a portfolio's beta from beta to target: N* = (beta - target) * VA / VF (Hull 3.5).
    Positive = sell that many index futures contracts."""
    vf = fut_price * lot
    return (beta - target_beta) * value / vf if vf > 0 else 0.0


def beta_ols(ri, rm) -> tuple[float, float, float] | None:
    """OLS beta, alpha (per period) and R^2 of asset returns on market returns."""
    y, x = np.asarray(ri, float), np.asarray(rm, float)
    ok = np.isfinite(x) & np.isfinite(y)
    y, x = y[ok], x[ok]
    if len(x) < 20 or x.var() <= 0:
        return None
    b = float(np.cov(y, x, ddof=1)[0, 1] / x.var(ddof=1))
    a = float(y.mean() - b * x.mean())
    resid = y - a - b * x
    r2 = 1.0 - float(resid.var()) / float(y.var()) if y.var() > 0 else 0.0
    return b, a, r2


def blume(beta: float) -> float:
    """Blume (1975) adjustment toward 1: betas regress to the mean."""
    return 0.67 * beta + 0.33


# ------------------------------------------------------------------ volatility (Hull ch 23)
def log_returns(prices) -> np.ndarray:
    p = np.asarray(prices, float)
    with np.errstate(divide="ignore", invalid="ignore"):
        r = np.diff(np.log(p))
    return r[np.isfinite(r)]


def ewma_variance(r, lam: float = 0.94, seed_n: int = 20) -> float | None:
    """Next-period variance by EWMA: s2(n) = lam * s2(n-1) + (1 - lam) * u(n-1)^2 (RiskMetrics lambda 0.94).
    Seeded with the variance of the first seed_n returns; returns the forecast after the last return."""
    u = np.asarray(r, float)
    u = u[np.isfinite(u)]
    if len(u) < seed_n + 1:
        return None
    s2 = float(np.mean(u[:seed_n] ** 2))
    for x in u[seed_n:]:
        s2 = lam * s2 + (1 - lam) * x * x
    return s2


def ewma_cov(R, lam: float = 0.94, seed_n: int = 20) -> np.ndarray | None:
    """EWMA covariance matrix of T x N returns (Hull 23.7): cov(n) = lam * cov(n-1) + (1 - lam) * u u'."""
    X = np.asarray(R, float)
    if X.ndim != 2 or X.shape[0] < seed_n + 1:
        return None
    X = np.where(np.isfinite(X), X, 0.0)
    c = X[:seed_n].T @ X[:seed_n] / seed_n
    for row in X[seed_n:]:
        c = lam * c + (1 - lam) * np.outer(row, row)
    return c


def _garch_path(u2: np.ndarray, v0: float, omega: float, alpha: float, beta: float) -> np.ndarray:
    """v[0] = v0, v[i] = omega + alpha * u2[i-1] + beta * v[i-1] (a first-order linear filter)."""
    from scipy.signal import lfilter
    out = np.empty_like(u2)
    out[0] = v0
    if len(u2) > 1:
        out[1:] = lfilter([1.0], [1.0, -beta], omega + alpha * u2[:-1], zi=[beta * v0])[0]
    return out


def garch11_fit(r) -> dict | None:
    """GARCH(1,1) by maximum likelihood with variance targeting (Hull 23.4-23.5): V_L = sample variance,
    omega = V_L * (1 - alpha - beta); maximises sum(-ln v_i - u_i^2 / v_i)."""
    from scipy.optimize import minimize

    u = np.asarray(r, float)
    u = u[np.isfinite(u)]
    if len(u) < 120:
        return None
    u = u - u.mean()
    vl = float(u.var())
    u2 = u * u

    def nll(x: np.ndarray) -> float:
        a = 1.0 / (1.0 + math.exp(-x[0]))                  # alpha + beta in (0, 1), split by a share in (0, 1)
        s = 1.0 / (1.0 + math.exp(-x[1]))
        alpha, beta = a * s, a * (1 - s)
        v = _garch_path(u2, vl, vl * (1 - alpha - beta), alpha, beta)
        if (v <= 0).any():
            return 1e12
        return float(np.sum(np.log(v) + u2 / v))

    best = None
    for x0 in ((2.5, -2.0), (3.5, -3.0), (1.5, -1.0)):
        res = minimize(nll, np.array(x0), method="Nelder-Mead", options={"xatol": 1e-6, "fatol": 1e-6, "maxiter": 2000})
        if best is None or res.fun < best.fun:
            best = res
    a = 1.0 / (1.0 + math.exp(-best.x[0]))
    s = 1.0 / (1.0 + math.exp(-best.x[1]))
    alpha, beta = a * s, a * (1 - s)
    omega = vl * (1 - alpha - beta)
    v = float(_garch_path(u2, vl, omega, alpha, beta)[-1])
    v_next = omega + alpha * u2[-1] + beta * v
    return {"omega": omega, "alpha": alpha, "beta": beta, "vl": vl, "persistence": alpha + beta,
            "v_next": float(v_next), "loglik": float(-0.5 * best.fun), "n": int(len(u)),
            "vol_long_run": math.sqrt(vl * TRADING_DAYS), "vol_next": math.sqrt(v_next * TRADING_DAYS)}


def garch_term_vol(fit: dict, horizon_days: float) -> float | None:
    """Average annualised volatility over the next T trading days (Hull eq. 23.14):
    sigma(T)^2 = 252 * (V_L + (1 - e^{-aT}) / (aT) * (V(0) - V_L)), a = ln(1 / (alpha + beta))."""
    if not fit or horizon_days <= 0:
        return None
    p = fit["alpha"] + fit["beta"]
    vl, v0 = fit["vl"], fit["v_next"]
    if p <= 0 or p >= 1:
        return math.sqrt(vl * TRADING_DAYS)
    a = math.log(1.0 / p)
    var = vl + (1 - math.exp(-a * horizon_days)) / (a * horizon_days) * (v0 - vl)
    return math.sqrt(max(var, 0.0) * TRADING_DAYS)


# ------------------------------------------------------------------ VaR and expected shortfall (Hull ch 22)
def var_es_hist(pnl, level: float = 0.99) -> tuple[float, float] | None:
    """Historical-simulation VaR and ES as positive rupee losses. With n scenarios, m = max(1, round(n * (1 - level)));
    VaR = m-th worst loss, ES = mean of the m worst losses (Hull 22.2: 500 scenarios -> 99% VaR is the 5th worst)."""
    x = np.asarray(pnl, float)
    x = x[np.isfinite(x)]
    if len(x) < 20:
        return None
    losses = np.sort(-x)[::-1]
    m = max(1, int(round(len(x) * (1 - level))))
    return float(losses[m - 1]), float(losses[:m].mean())


def var_es_normal(sd: float, level: float = 0.99, mean: float = 0.0) -> tuple[float, float]:
    """Delta-normal VaR and ES of a P&L with standard deviation sd: VaR = z * sd - mean, ES = sd * phi(z) / (1 - level) - mean."""
    z = _N.inv_cdf(level)
    return z * sd - mean, sd * math.exp(-z * z / 2) / math.sqrt(2 * math.pi) / (1 - level) - mean


def kupiec_pof(exceptions: int, n: int, level: float = 0.99) -> dict | None:
    """Kupiec proportion-of-failures test for a VaR backtest (Hull 22.10). Null: the exception rate is 1 - level."""
    if n <= 0:
        return None
    p = 1 - level
    x = exceptions
    phat = x / n
    def ll(q: float) -> float:
        if q <= 0:
            return 0.0 if x == 0 else -math.inf
        if q >= 1:
            return 0.0 if x == n else -math.inf
        return (n - x) * math.log(1 - q) + x * math.log(q)
    lr = -2 * (ll(p) - ll(phat))
    from scipy.stats import chi2
    return {"exceptions": x, "n": n, "expected": p * n, "lr": lr, "p_value": float(1 - chi2.cdf(lr, 1)),
            "reject": bool(lr > 3.841)}


# ------------------------------------------------------------------ sizing
def kelly(p: float, b: float) -> float:
    """Kelly fraction for a bet that wins b per 1 risked with probability p: f* = p - (1 - p) / b."""
    if b <= 0:
        return 0.0
    return p - (1 - p) / b


def expected_r(p: float, b: float) -> float:
    """Expected R multiple of a trade that wins b R with probability p and loses 1 R otherwise."""
    return p * b - (1 - p)


# ------------------------------------------------------------------ statistical arbitrage
def engle_granger(y, x) -> dict | None:
    """Two-step cointegration on log prices: OLS y = a + b x + e, then an ADF test on e (Engle-Granger).
    Half-life of mean reversion from the AR(1) coefficient of the residual: -ln 2 / ln(phi)."""
    Y, X = np.asarray(y, float), np.asarray(x, float)
    ok = np.isfinite(X) & np.isfinite(Y)
    Y, X = Y[ok], X[ok]
    if len(X) < 60 or X.var() <= 0:
        return None
    b = float(np.cov(Y, X, ddof=1)[0, 1] / X.var(ddof=1))
    a = float(Y.mean() - b * X.mean())
    e = Y - a - b * X
    phi = float(np.dot(e[1:] - e[1:].mean(), e[:-1] - e[:-1].mean()) / np.dot(e[:-1] - e[:-1].mean(), e[:-1] - e[:-1].mean()))
    hl = -math.log(2) / math.log(phi) if 0 < phi < 1 else None
    p = None
    try:
        from statsmodels.tsa.stattools import adfuller
        try:
            res = adfuller(e, maxlag=1, regression="c", autolag=None, result_object=False)
        except TypeError:                      # statsmodels before the result_object switch
            res = adfuller(e, maxlag=1, regression="c", autolag=None)
        p = float(res[1])
    except Exception:          # statsmodels missing or a degenerate series: the pair is simply not tradable
        p = None
    return {"a": a, "b": b, "resid": e, "half_life": hl, "adf_p": p, "sd": float(e.std(ddof=1)), "n": int(len(e))}


# ------------------------------------------------------------------ options (Hull ch 15, 19)
RIGHT = {"CE": "C", "PE": "P"}


def option_value(right: str, s: float, k: float, t: float, r: float, q: float, sigma: float) -> float:
    return bs_price(s, k, t, r, q, sigma, RIGHT[right])


def option_greeks(right: str, s: float, k: float, t: float, r: float, q: float, sigma: float):
    return bs_greeks(s, k, t, r, q, sigma, RIGHT[right])


def prob_between(s: float, lo: float, hi: float, t: float, sigma: float, r: float = 0.0, q: float = 0.0) -> float:
    """Risk-neutral probability that S_T ends between lo and hi under lognormal dynamics (N(d2) terms)."""
    if t <= 0 or sigma <= 0:
        return 1.0 if lo <= s <= hi else 0.0
    v = sigma * math.sqrt(t)
    def above(k: float) -> float:
        d2 = (math.log(s / k) + (r - q - 0.5 * sigma * sigma) * t) / v
        return ncdf(d2)
    return max(0.0, above(lo) - above(hi))


def payoff_at_expiry(legs: list[dict], s: float) -> float:
    """Per-unit payoff of option/futures legs at expiry. Leg: {right: CE|PE|FUT, strike, side: +1/-1, units}."""
    tot = 0.0
    for lg in legs:
        u = lg["side"] * lg["units"]
        if lg["right"] == "CE":
            tot += u * max(s - lg["strike"], 0.0)
        elif lg["right"] == "PE":
            tot += u * max(lg["strike"] - s, 0.0)
        else:
            tot += u * (s - lg["strike"])        # FUT: strike = entry price
    return tot


def structure_max_loss(legs: list[dict], net_premium: float) -> float | None:
    """Worst expiry loss in rupees of an options structure: payoff + net premium received (negative if paid), checked
    at every strike and far beyond both ends. None when the loss is unbounded (naked short call or short futures)."""
    ks = sorted({lg["strike"] for lg in legs})
    if not ks:
        return None
    lo, hi = ks[0] * 0.01, ks[-1] * 10.0
    pts = [lo] + ks + [hi]
    vals = [payoff_at_expiry(legs, s) + net_premium for s in pts]
    slope_hi = payoff_at_expiry(legs, hi * 2) - payoff_at_expiry(legs, hi)
    if slope_hi < -1e-9:
        return None
    return max(0.0, -min(vals))


# ---------------------------------------------------------------------- parity and carry (relative value)
def parity_locks(c_bid: float, c_ask: float, p_bid: float, p_ask: float, k: float, f_bid: float, f_ask: float,
                 r: float, t: float) -> tuple[float, float]:
    """Rupees per unit locked until expiry by a conversion (buy future, buy put, sell call) and by a reversal (sell
    future, sell put, buy call) at the given quotes, before charges. Put-call-futures parity: C - P = (F - K) e^(-rT),
    so the premium leg is carried forward at e^(rT) (Hull 11.4 with a future in place of the stock)."""
    g = math.exp(r * t)
    return (c_bid - p_ask) * g + k - f_ask, (p_bid - c_ask) * g + f_bid - k


def synthetic_shift(f_snap: float, f_now: float, k: float, t: float, r: float, iv: float | None) -> tuple[float, float]:
    """First-order move of a call and a put on a future when the future goes from f_snap to f_now with IV unchanged:
    Black-76 deltas e^(-rT) N(d1) and -e^(-rT) N(-d1). The two shifts differ by exactly e^(-rT) (f_now - f_snap), so
    re-marked quotes still obey put-call parity. Used to bring an option-chain snapshot up to the future's live print."""
    df = f_now - f_snap
    disc = math.exp(-r * max(t, 0.0))
    if t <= 0 or not iv or iv <= 0 or f_snap <= 0 or k <= 0:
        nd1 = 1.0 if f_snap > k else 0.0 if f_snap < k else 0.5
    else:
        v = iv * math.sqrt(t)
        nd1 = ncdf((math.log(f_snap / k) + 0.5 * v * v) / v)
    return disc * nd1 * df, -disc * (1.0 - nd1) * df


def calendar_mispricing(f1: float, f2: float, r: float, q: float, t1: float, t2: float, carry_tol: float = 0.005) -> dict:
    """Next-month future vs its cost-of-carry value from the near month, F2* = F1 exp((r - q)(T2 - T1)); ``tol`` is the
    price effect of carry_tol a year of uncertainty in r - q over the gap (dividends and funding are not known exactly)."""
    fair2 = f1 * math.exp((r - q) * (t2 - t1))
    return {"fair2": fair2, "m": f2 - fair2, "tol": f1 * carry_tol * max(t2 - t1, 0.0)}


# ---------------------------------------------------------------------- residual reversal (market-neutral)
def resid_matrix(C: np.ndarray, m: np.ndarray, look: int = 5, est: int = 60) -> tuple[np.ndarray, np.ndarray]:
    """Five-day residual log return of each stock after its market beta, and that residual's own volatility over the
    same horizon. C: closes, rows = sessions oldest first (at least est + look + 1), columns = stocks; m: market closes on
    the same sessions. Columns with gaps, non-positive prices or a daily move above 20% (a split or corporate action in
    the window) come back NaN. Beta is estimated on the est sessions BEFORE the look-back window."""
    C = np.asarray(C, float)[-(est + look + 1):]
    m = np.asarray(m, float)[-(est + look + 1):]
    nan = np.full(C.shape[1], np.nan)
    if len(C) < est + look + 1 or len(m) != len(C) or np.any(m <= 0):
        return nan, nan
    with np.errstate(invalid="ignore", divide="ignore"):
        R = np.diff(np.log(np.where(C > 0, C, np.nan)), axis=0)
        rm = np.diff(np.log(m))
        re, rme = R[:est], rm[:est]
        rc = rme - rme.mean()
        var = float((rc ** 2).mean())
        if var <= 0:
            return nan, nan
        beta = ((re - re.mean(0)) * rc[:, None]).mean(0) / var
        res = re - beta * rme[:, None]
        sd = res.std(0, ddof=1) * math.sqrt(look)
        res5 = R[est:].sum(0) - beta * rm[est:].sum()
        bad = np.isnan(R).any(0) | (np.nan_to_num(np.abs(R), nan=1.0).max(0) > 0.2) | ~(sd > 0)
    res5[bad] = np.nan
    sd[bad] = np.nan
    return res5, sd


def resid_scores(names: list[str], industries: list[str], res5: np.ndarray, sd5: np.ndarray, min_group: int = 3) -> dict[str, float]:
    """z of each stock's 5-day residual after removing its industry's average residual (whole-universe average when
    the industry has fewer than min_group usable members)."""
    ok = [i for i in range(len(names)) if math.isfinite(res5[i]) and math.isfinite(sd5[i])]
    if not ok:
        return {}
    allm = float(np.mean([res5[i] for i in ok]))
    groups: dict[str, list[float]] = {}
    for i in ok:
        if industries[i]:
            groups.setdefault(industries[i], []).append(float(res5[i]))
    out = {}
    for i in ok:
        g = groups.get(industries[i]) or []
        mu = float(np.mean(g)) if len(g) >= min_group else allm
        out[names[i]] = (float(res5[i]) - mu) / float(sd5[i])
    return out


def pick_basket(z: dict[str, float], notional: dict[str, float], k: int = 2, z_min: float = 1.5,
                max_imbalance: float = 0.25, pool: int = 4) -> tuple[list[str], list[str], float] | None:
    """k longs among the most negative z and k shorts among the most positive (|z| >= z_min), choosing the combination
    whose long and short notionals are closest (imbalance = |L - S| / (L + S) <= max_imbalance), ties to the larger |z|."""
    from itertools import combinations
    lows = sorted((s for s in z if z[s] <= -z_min and notional.get(s)), key=lambda s: z[s])[:pool]
    highs = sorted((s for s in z if z[s] >= z_min and notional.get(s)), key=lambda s: -z[s])[:pool]
    if len(lows) < k or len(highs) < k:
        return None
    best = None
    for lo in combinations(lows, k):
        for hi in combinations(highs, k):
            L, S = sum(notional[s] for s in lo), sum(notional[s] for s in hi)
            imb = abs(L - S) / (L + S)
            score = (round(imb, 2), -sum(abs(z[s]) for s in (*lo, *hi)))
            if imb <= max_imbalance and (best is None or score < best[0]):
                best = (score, list(lo), list(hi), imb)
    return None if best is None else (best[1], best[2], best[3])


# ------------------------------------------------------------------ added 2026-12-18 (methods triage)
def ou_fit(x, dt: float = 1.0) -> dict | None:
    """Ornstein-Uhlenbeck fit of a spread by its exact AR(1) discretisation x_t = a + b x_{t-1} + e:
    kappa = -ln(b)/dt, mu = a/(1-b), sigma_eq = sd(e)/sqrt(1-b^2), half-life = ln 2 / kappa. None when the spread is
    not mean reverting (b outside (0, 1)) or too short."""
    x = np.asarray(x, float)
    x = x[np.isfinite(x)]
    if len(x) < 30:
        return None
    y, z = x[1:], x[:-1]
    zc = z - z.mean()
    vz = float(zc @ zc)
    if vz <= 0:
        return None
    b = float(zc @ (y - y.mean())) / vz
    a = float(y.mean() - b * z.mean())
    if not 0.0 < b < 1.0:
        return None
    e = y - a - b * z
    kappa = -math.log(b) / dt
    sd_e = float(e.std(ddof=2))
    sig_eq = sd_e / math.sqrt(1 - b * b)
    mu = a / (1 - b)
    return {"kappa": kappa, "mu": mu, "half_life": math.log(2) / kappa, "sigma_eq": sig_eq, "b": b,
            "z_now": (float(x[-1]) - mu) / sig_eq if sig_eq > 0 else None}


def kalman_beta(y, x, q: float = 1e-5, r: float | None = None, beta0: float = 1.0, p0: float = 1.0) -> dict:
    """Time-varying hedge ratio y_t = beta_t x_t + e_t with beta_t a random walk (state noise q, observation noise r;
    r defaults to the variance of y). Returns the filtered beta path, using only data up to each t, and its variance."""
    y, x = np.asarray(y, float), np.asarray(x, float)
    rv = float(np.nanvar(y)) if r is None else float(r)
    b, P = float(beta0), float(p0)
    out, var = np.full(len(y), np.nan), np.full(len(y), np.nan)
    for t in range(len(y)):
        P += q
        if np.isfinite(y[t]) and np.isfinite(x[t]) and x[t] != 0:
            s = x[t] * P * x[t] + rv
            k = P * x[t] / s
            b += k * (y[t] - b * x[t])
            P *= 1 - k * x[t]
        out[t], var[t] = b, P
    return {"beta": out, "var": var, "last": float(out[-1]) if len(out) else None}


def variance_strip(strikes, calls, puts, forward: float, t: float, r: float) -> float | None:
    """Model-free implied variance from out-of-the-money option mid prices (the CBOE / India VIX formula):
    sigma^2 = (2/T) sum dK_i / K_i^2 e^(rT) Q(K_i) - (1/T) (F/K0 - 1)^2, K0 the first strike at or below F, Q the put
    below K0, the call above, their average at K0. Returns the annualised variance, or None with fewer than 5 strikes."""
    k = np.asarray(strikes, float)
    c, p = np.asarray(calls, float), np.asarray(puts, float)
    o = np.argsort(k)
    k, c, p = k[o], c[o], p[o]
    if len(k) < 5 or t <= 0 or forward <= 0:
        return None
    below = np.nonzero(k <= forward)[0]
    if not len(below):
        return None
    i0 = int(below[-1])
    k0 = k[i0]
    q = np.where(k < k0, p, np.where(k > k0, c, 0.5 * (c + p)))
    dk = np.empty_like(k)
    dk[1:-1] = 0.5 * (k[2:] - k[:-2])
    dk[0], dk[-1] = k[1] - k[0], k[-1] - k[-2]
    ok = np.isfinite(q) & (q > 0)
    var = (2.0 / t) * float(np.sum(dk[ok] / k[ok] ** 2 * math.exp(r * t) * q[ok])) - (forward / k0 - 1.0) ** 2 / t
    return var if var > 0 else None
