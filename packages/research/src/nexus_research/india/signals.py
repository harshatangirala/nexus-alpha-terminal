"""Signals for the India programme (docs/alpha-x/research/INDIA_STRATEGY_RESEARCH.md).

Conventions, enforced by the tests:
* Inputs are wide frames (rows = sessions in time order, columns = instruments) or series.
* A value at row t uses only rows <= t. Whoever trades on it trades at the next open or later
  (``nexus_research.backtest`` fills at the next open).
* Nothing here is evidence that a signal works. Each is the input to a pre-registered study.

Contents
* momentum, residual_momentum (S1)                    - Jegadeesh-Titman 12-1; Blitz-Huij-Martens residual momentum
* sector_dual_momentum (S2)                           - relative + absolute momentum with a market MA filter
* ewma_vol, apply_vol_target (M4); no_trade_band       - volatility targeting; Cesari-Marzo / Leland bands
* garman_klass_var, har_rv_forecast, vrp_spread, vrp_gate (O1)
* garch11_fit, garch_evt_var_spread, tail_risk_signal (O3) - Packham et al. (2016)
* max_eigen_share, absorption_ratio (M5)               - Duran-Bommarito screen; Kritzman et al. (2011)
* asof_align, overnight_gap, intraday_momentum_features (I1/I2)
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Sequence

import numpy as np
import pandas as pd
from scipy import optimize, signal
from scipy import stats as sst

TRADING_DAYS = 252


# --------------------------------------------------------------------------- momentum (S1)
def momentum(prices: pd.DataFrame, lookback: int = 252, skip: int = 21) -> pd.DataFrame:
    """Total return from t-lookback to t-skip (12-1 momentum with the defaults)."""
    if skip >= lookback:
        raise ValueError("skip must be shorter than lookback")
    return prices.shift(skip) / prices.shift(lookback) - 1.0


def residual_momentum(returns: pd.DataFrame, market: pd.Series, asof: Sequence, beta_window: int = 756,
                      lookback: int = 252, skip: int = 21, min_obs: int = 500) -> pd.DataFrame:
    """Residual momentum (Blitz, Huij & Martens 2011) with a one-factor market model.

    For each date d in ``asof``: regress each stock's returns on the market over the last ``beta_window`` rows up
    to d (with intercept), then score = sum of residuals over rows (d-lookback, d-skip] / their standard deviation.
    The estimation window must be longer than the scoring window: with equal windows the intercept forces the
    residuals to sum to zero and the score collapses into minus the last ``skip`` days (a reversal signal)."""
    if beta_window <= lookback:
        raise ValueError("beta_window must exceed lookback (see docstring)")
    R = returns.astype(float)
    m = market.reindex(R.index).astype(float)
    out = {}
    pos = R.index.get_indexer(pd.Index(asof))
    for d, p in zip(asof, pos):
        if p < 0:
            continue
        lo = max(0, p + 1 - beta_window)
        W = R.iloc[lo:p + 1].to_numpy()
        mw = m.iloc[lo:p + 1].to_numpy()
        mask = np.isfinite(W) & np.isfinite(mw)[:, None]
        n = mask.sum(0)
        Wm = np.where(mask, W, 0.0)
        Mm = np.where(mask, mw[:, None], 0.0)
        with np.errstate(invalid="ignore", divide="ignore"):
            mx = Mm.sum(0) / n
            ry = Wm.sum(0) / n
            dm = np.where(mask, mw[:, None] - mx, 0.0)
            beta = (dm * np.where(mask, W - ry, 0.0)).sum(0) / (dm * dm).sum(0)
            alpha = ry - beta * mx
            E = np.where(mask, W - alpha - beta * mw[:, None], np.nan)
        T = E.shape[0]
        sub = E[max(0, T - lookback):T - skip]
        with np.errstate(invalid="ignore", divide="ignore"):
            score = np.nansum(sub, 0) / np.nanstd(sub, 0, ddof=1)
        score[n < min_obs] = np.nan
        out[d] = score
    return pd.DataFrame.from_dict(out, orient="index", columns=R.columns)


# --------------------------------------------------------------------------- sector rotation (S2)
def sector_dual_momentum(sector_prices: pd.DataFrame, broad: pd.Series, lookbacks: Sequence[int] = (126, 252),
                         top_k: int = 3, ma_days: int = 200, abs_threshold: float = 0.0) -> pd.DataFrame:
    """Weights decided at each close: equal weight in the ``top_k`` sectors by average momentum over
    ``lookbacks`` (relative momentum) whose momentum exceeds ``abs_threshold`` (absolute momentum), and only while
    the broad index is above its ``ma_days`` average (trend filter). The rest sits in a ``CASH`` column."""
    score = sum(sector_prices / sector_prices.shift(k) - 1.0 for k in lookbacks) / len(lookbacks)
    trend_ok = broad > broad.rolling(ma_days, min_periods=ma_days).mean()
    trend_ok = trend_ok.reindex(score.index).fillna(False).astype(bool)
    W = pd.DataFrame(0.0, index=score.index, columns=list(score.columns) + ["CASH"])
    ranks = score.rank(axis=1, ascending=False, method="first")
    eligible = (ranks <= top_k) & (score > abs_threshold) & score.notna()
    eligible = eligible.mul(trend_ok, axis=0)
    W[list(score.columns)] = eligible.astype(float) / top_k
    W["CASH"] = 1.0 - W[list(score.columns)].sum(axis=1)
    return W


# --------------------------------------------------------------------------- vol targeting and bands (M4)
def ewma_vol(returns: pd.Series | pd.DataFrame, halflife: float = 21, min_periods: int = 20,
             periods_per_year: int = TRADING_DAYS):
    """Annualised EWMA volatility at t from returns <= t (zero-mean, RiskMetrics style)."""
    return np.sqrt((returns ** 2).ewm(halflife=halflife, min_periods=min_periods).mean() * periods_per_year)


def apply_vol_target(returns: pd.Series, target: float = 0.12, halflife: float = 21, max_leverage: float = 1.0,
                     min_periods: int = 20) -> pd.DataFrame:
    """Scale decided at close t (from vol up to t) and earned on return t+1. Returns scale and scaled returns."""
    vol = ewma_vol(returns, halflife, min_periods)
    scale = (target / vol).clip(upper=max_leverage)
    held = scale.shift(1)
    return pd.DataFrame({"scale": scale, "held_scale": held, "scaled_return": held * returns, "vol": vol})


@dataclass
class BandResult:
    weights: pd.DataFrame     # holdings after trading at each close
    turnover: pd.Series       # sum |trade| per close (one-way)
    trades: int


def no_trade_band(target: pd.DataFrame, band: float = 0.02, returns: pd.DataFrame | None = None,
                  rebalance_to: str = "edge") -> BandResult:
    """Trade a weight only when it has drifted more than ``band`` from its target. ``rebalance_to='edge'`` moves it
    to the band edge (the cost-optimal rule for proportional costs), ``'target'`` all the way. If ``returns`` are
    given, holdings drift with them between closes (cash earns zero)."""
    if rebalance_to not in ("edge", "target"):
        raise ValueError("rebalance_to must be edge or target")
    tgt = target.fillna(0.0).to_numpy(float)
    rets = None if returns is None else returns.reindex(index=target.index, columns=target.columns).fillna(0.0).to_numpy(float)
    held = np.zeros_like(tgt)
    turn = np.zeros(len(tgt))
    w = np.zeros(tgt.shape[1])
    n_trades = 0
    for t in range(len(tgt)):
        if rets is not None and t > 0:
            grown = w * (1 + rets[t])
            total = 1.0 + (grown - w).sum()
            w = grown / total if total > 0 else grown
        gap = tgt[t] - w
        move = np.abs(gap) > band
        if move.any():
            new = w.copy()
            if rebalance_to == "target":
                new[move] = tgt[t][move]
            else:
                new[move] = tgt[t][move] - np.sign(gap[move]) * band
            turn[t] = np.abs(new - w).sum()
            n_trades += int(move.sum())
            w = new
        held[t] = w
    return BandResult(pd.DataFrame(held, index=target.index, columns=target.columns),
                      pd.Series(turn, index=target.index, name="turnover"), n_trades)


# --------------------------------------------------------------------------- volatility forecasts and VRP (O1)
def garman_klass_var(open_: pd.Series, high: pd.Series, low: pd.Series, close: pd.Series,
                     include_overnight: bool = True) -> pd.Series:
    """Daily variance from OHLC (Garman & Klass 1980), plus the squared close-to-open gap if requested. Use when
    intraday bars are unavailable; with 5-minute bars, the sum of squared returns is better."""
    hl = np.log(high / low)
    co = np.log(close / open_)
    v = 0.5 * hl ** 2 - (2 * math.log(2) - 1) * co ** 2
    if include_overnight:
        v = v + np.log(open_ / close.shift(1)).fillna(0.0) ** 2
    return v.clip(lower=0.0)


def har_rv_forecast(rv: pd.Series, horizon: int = 1, min_train: int = 250, refit_every: int = 21) -> pd.Series:
    """HAR-RV (Corsi 2009) forecast, made at close t, of the mean daily variance over t+1..t+horizon.

    Regressors at t: RV_t, mean RV over t-4..t, mean RV over t-21..t. Coefficients are fitted by OLS on an
    expanding window that uses only rows i whose target window i+1..i+horizon ends at or before t, re-fitted every
    ``refit_every`` rows. Forecasts are floored at 1% of the training mean."""
    x = rv.astype(float).to_numpy()
    n = len(x)
    s = pd.Series(x)
    d, w, m = s.to_numpy(), s.rolling(5).mean().to_numpy(), s.rolling(22).mean().to_numpy()
    X = np.column_stack([np.ones(n), d, w, m])
    y = s[::-1].rolling(horizon).mean()[::-1].shift(-1).to_numpy()   # mean of x[i+1..i+horizon]
    out = np.full(n, np.nan)
    coef = None
    floor = 0.0
    last_fit = -10 ** 9
    for t in range(n):
        last_train = t - horizon                                       # rows i <= t - horizon have known targets
        if last_train - 21 + 1 < min_train:
            continue
        if coef is None or t - last_fit >= refit_every:
            rows = np.arange(21, last_train + 1)
            ok = np.isfinite(X[rows]).all(1) & np.isfinite(y[rows])
            if ok.sum() >= min_train:
                coef, *_ = np.linalg.lstsq(X[rows][ok], y[rows][ok], rcond=None)
                floor = 0.01 * float(np.mean(y[rows][ok]))
                last_fit = t
        if coef is not None and np.isfinite(X[t]).all():
            out[t] = max(float(X[t] @ coef), floor)
    return pd.Series(out, index=rv.index, name=f"har_rv_h{horizon}")


def vrp_spread(iv_annual: pd.Series, rv_forecast_daily_var: pd.Series,
               periods_per_year: int = TRADING_DAYS) -> pd.Series:
    """Implied volatility minus forecast realised volatility, both annualised (volatility points)."""
    return iv_annual - np.sqrt(rv_forecast_daily_var * periods_per_year)


def vrp_gate(spread: pd.Series, margin: float, event_in_window: pd.Series | None = None,
             overlay_on: pd.Series | None = None, term_inverted: pd.Series | None = None) -> pd.DataFrame:
    """Conditions for the defined-risk short-volatility study (O1); every condition is shown, not only the verdict."""
    g = pd.DataFrame({"spread_ok": spread > margin}, index=spread.index)
    for name, cond in (("no_event", event_in_window), ("overlay_off", overlay_on), ("term_ok", term_inverted)):
        g[name] = True if cond is None else ~cond.reindex(spread.index).fillna(True).astype(bool)
    g["pass"] = g.all(axis=1) & spread.notna()
    return g


# --------------------------------------------------------------------------- tail-risk overlay (O3)
def _garch_filter(r: np.ndarray, omega: float, alpha: float, beta: float) -> np.ndarray:
    """s2[i] = conditional variance of r[i]; s2[-1] = next period. The recursion s2[i+1] = omega + alpha r[i]^2 +
    beta s2[i] is a first-order linear filter, run with scipy.signal.lfilter."""
    s0 = r.var() if len(r) > 1 else omega / max(1e-12, 1 - alpha - beta)
    s2 = np.empty(len(r) + 1)
    s2[0] = s0
    s2[1:], _ = signal.lfilter([1.0], [1.0, -beta], omega + alpha * r * r, zi=[beta * s0])
    return s2


def garch11_fit(r: np.ndarray) -> tuple[float, float, float]:
    """Gaussian quasi-maximum-likelihood GARCH(1,1) on demeaned returns: (omega, alpha, beta)."""
    r = np.asarray(r, float)
    r = r - r.mean()
    v = r.var()

    def nll(theta):
        om, a, b = theta
        if om <= 0 or a < 0 or b < 0 or a + b >= 0.9999:
            return 1e10
        s2 = _garch_filter(r, om, a, b)[:-1]
        return 0.5 * np.sum(np.log(s2) + r * r / s2)

    best = None
    for a0, b0 in ((0.05, 0.90), (0.10, 0.80), (0.03, 0.95)):
        x0 = (v * (1 - a0 - b0), a0, b0)
        res = optimize.minimize(nll, x0, method="Nelder-Mead", options={"xatol": 1e-8, "fatol": 1e-8, "maxiter": 2000})
        if best is None or res.fun < best.fun:
            best = res
    om, a, b = best.x
    return float(om), float(a), float(b)


def garch_evt_var_spread(returns: pd.Series, window: int = 300, tail: float = 0.05, q: float = 0.99,
                         refit_every: int = 5, xi_bounds: tuple[float, float] = (-0.5, 0.9)) -> pd.DataFrame:
    """Packham et al. (2016): at each close, fit GARCH(1,1) on the last ``window`` returns, take standardised
    residuals, fit a generalised Pareto distribution to losses beyond the ``tail`` quantile, and compare the
    one-day-ahead loss quantile at level ``q`` under GPD tails (EVT) with the Gaussian one. Output (positive
    losses, return units): var_normal, var_evt, spread = var_evt - var_normal, sigma_next, xi.

    GARCH parameters are re-estimated every ``refit_every`` rows and the variance is filtered daily in between.
    The GPD shape is clipped to ``xi_bounds`` because ~15 exceedances per 300-day window make it noisy."""
    r = returns.astype(float)
    vals = r.to_numpy()
    n = len(vals)
    cols = {k: np.full(n, np.nan) for k in ("var_normal", "var_evt", "spread", "sigma_next", "xi")}
    params = None
    last_fit = -10 ** 9
    zq_norm = -sst.norm.ppf(1 - q)
    for t in range(window - 1, n):
        win = vals[t - window + 1:t + 1]
        if not np.isfinite(win).all():
            continue
        if params is None or t - last_fit >= refit_every:
            params = garch11_fit(win)
            last_fit = t
        mu = win.mean()
        s2 = _garch_filter(win - mu, *params)
        z = (win - mu) / np.sqrt(s2[:-1])
        losses = -z
        u = np.quantile(losses, 1 - tail)
        exc = losses[losses > u] - u
        if len(exc) < 5:
            continue
        xi, _, beta = sst.genpareto.fit(exc, floc=0)
        xi = float(np.clip(xi, *xi_bounds))
        nu = len(exc) / len(losses)
        ratio = (1 - q) / nu
        zq_evt = u + (beta / xi) * (ratio ** (-xi) - 1) if abs(xi) > 1e-8 else u - beta * math.log(ratio)
        sig = math.sqrt(s2[-1])
        cols["var_normal"][t] = sig * zq_norm - mu
        cols["var_evt"][t] = sig * zq_evt - mu
        cols["spread"][t] = cols["var_evt"][t] - cols["var_normal"][t]
        cols["sigma_next"][t] = sig
        cols["xi"][t] = xi
    return pd.DataFrame(cols, index=r.index)


def tail_risk_signal(spread: pd.Series, slope_days: int = 20, k: float = 1.0, min_history: int = 60) -> pd.DataFrame:
    """Risk build-up flag: OLS slope of the VaR spread over the last ``slope_days`` rows is at least ``k`` times
    the mean of the positive slopes seen before t (expanding, past only). Packham et al. re-choose (p, q) each day
    from past performance; that selection belongs in the pre-registered study, not here."""
    s = spread.astype(float)
    x = np.arange(slope_days) - (slope_days - 1) / 2
    slope = s.rolling(slope_days, min_periods=slope_days).apply(lambda v: float(x @ (v - v.mean()) / (x @ x)), raw=True)
    pos = slope.where(slope > 0)
    past_mean = pos.shift(1).expanding(min_periods=min_history).mean()
    flag = (slope >= k * past_mean) & past_mean.notna()
    return pd.DataFrame({"slope": slope, "threshold": k * past_mean, "risk_on": flag})


# --------------------------------------------------------------------------- correlation stress (M5)
def _window_corr_eigs(block: np.ndarray, min_assets: int) -> np.ndarray | None:
    ok = np.isfinite(block).all(0)
    X = block[:, ok]
    if X.shape[1] < min_assets:
        return None
    sd = X.std(0, ddof=1)
    X = X[:, sd > 0]
    if X.shape[1] < min_assets:
        return None
    C = np.corrcoef(X, rowvar=False)
    return np.sort(np.linalg.eigvalsh(C))[::-1]


def max_eigen_share(returns: pd.DataFrame, window: int = 100, min_assets: int = 10) -> pd.Series:
    """Largest eigenvalue of the trailing correlation matrix divided by the number of assets (Duran & Bommarito's
    co-movement screen). Assets with any gap in the window are dropped for that window."""
    A = returns.to_numpy(float)
    out = np.full(len(A), np.nan)
    for t in range(window - 1, len(A)):
        e = _window_corr_eigs(A[t - window + 1:t + 1], min_assets)
        if e is not None:
            out[t] = e[0] / len(e)
    return pd.Series(out, index=returns.index, name="max_eigen_share")


def absorption_ratio(returns: pd.DataFrame, window: int = 252, n_frac: float = 0.2, min_assets: int = 10) -> pd.Series:
    """Kritzman, Li, Page & Rigobon (2011): share of total variance explained by the top ``n_frac`` of eigenvectors
    (of the correlation matrix here, so volatility levels do not dominate)."""
    A = returns.to_numpy(float)
    out = np.full(len(A), np.nan)
    for t in range(window - 1, len(A)):
        e = _window_corr_eigs(A[t - window + 1:t + 1], min_assets)
        if e is not None:
            k = max(1, int(round(n_frac * len(e))))
            out[t] = e[:k].sum() / e.sum()
    return pd.Series(out, index=returns.index, name="absorption_ratio")


# --------------------------------------------------------------------------- global cues and intraday (I1/I2)
IST = "Asia/Kolkata"


def india_open_utc(dates: Sequence, hhmm: str = "09:15") -> pd.DatetimeIndex:
    """Decision timestamps (UTC) for Indian sessions, e.g. the 09:15 IST open."""
    d = pd.to_datetime(pd.Index(dates)).normalize()
    if d.tz is not None:
        d = d.tz_localize(None)
    return (d + pd.Timedelta(hours=int(hhmm[:2]), minutes=int(hhmm[3:]))).tz_localize(IST).tz_convert("UTC")


def asof_align(decision_times: Sequence, observations: pd.DataFrame, time_col: str = "available_at",
               max_staleness: pd.Timedelta | None = None) -> pd.DataFrame:
    """For each decision time, the latest observation that became available strictly before it.

    ``observations`` needs a tz-aware ``time_col`` (when the value could first be known: publication or close
    time, never the reference date). ``max_staleness`` blanks values older than that. This is the guard for the
    global-cue model: a US close dated d-1 is usable at the Indian open on d only because it is published at
    ~01:30-02:30 IST on d."""
    dt = pd.DatetimeIndex(pd.to_datetime(list(decision_times), utc=True)).astype("datetime64[ns, UTC]")
    obs = observations.copy()
    obs[time_col] = pd.to_datetime(obs[time_col], utc=True).astype("datetime64[ns, UTC]")
    obs = obs.sort_values(time_col)
    left = pd.DataFrame({"decision_time": dt}).sort_values("decision_time")
    out = pd.merge_asof(left, obs, left_on="decision_time", right_on=time_col, direction="backward",
                        allow_exact_matches=False)
    if max_staleness is not None:
        stale = (out["decision_time"] - out[time_col]) > max_staleness
        value_cols = [c for c in obs.columns if c != time_col]
        out.loc[stale, value_cols] = np.nan
    return out.set_index("decision_time")


def overnight_gap(open_: pd.Series, close: pd.Series) -> pd.Series:
    """Open of session t over the close of session t-1, minus one."""
    return open_ / close.shift(1) - 1.0


def intraday_momentum_features(bars: pd.DataFrame, first_end: str = "09:45", last_start: str = "15:00",
                               session_close: str = "15:30") -> pd.DataFrame:
    """Per session: first-half-hour return including the overnight gap (previous close -> ``first_end``), the
    return from ``first_end`` to ``last_start`` and the last-half-hour return (the target), from intraday bars
    indexed in IST with a ``close`` column, labelled by bar CLOSE time. Broker candles are often labelled by their
    start time (check Dhan's on a sample): shift such an index forward by the bar length first, or the features
    would end one bar late. The first
    two returns are known at ``last_start``."""
    idx = bars.index
    if idx.tz is None:
        raise ValueError("bars must have a tz-aware index (Asia/Kolkata)")
    b = bars.tz_convert(IST) if str(idx.tz) != IST else bars
    day = b.index.normalize()
    t = b.index.strftime("%H:%M")
    rows = []
    prev_close = np.nan
    for d, g in b.groupby(day):
        tt = t[day == d]
        c = g["close"].to_numpy(float)
        def at(hhmm):
            sel = np.where(tt <= hhmm)[0]
            return c[sel[-1]] if len(sel) else np.nan
        p_first, p_last_start, p_close = at(first_end), at(last_start), at(session_close)
        rows.append({"date": d.tz_localize(None), "r_first": p_first / prev_close - 1.0,
                     "r_mid": p_last_start / p_first - 1.0, "r_last": p_close / p_last_start - 1.0})
        prev_close = p_close
    return pd.DataFrame(rows).set_index("date")
