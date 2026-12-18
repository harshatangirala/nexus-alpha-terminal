"""Risk manager: pre-trade limits, the fund's Greeks, VaR / ES three ways, stress tests and the VaR backtest.

Positions are revalued in full (Hull ch 22): equity and futures linearly, options with Black-Scholes at their current
implied volatility, which moves with India VIX in each scenario (vol up when the index falls, Hull ch 27). Three VaR
estimates are shown side by side because each has a known blind spot:
* historical simulation: the last 500 daily moves of every underlying (and of India VIX), applied to today's book;
* model-building (delta-normal): exposures and an EWMA covariance matrix (lambda 0.94);
* Monte Carlo: 2,000 one-day draws from that covariance, fully revalued.
"""
from __future__ import annotations

import math

import numpy as np

from . import quantlib as Q

LIMITS = {
    "max_risk_per_trade": 0.0075, "daily_loss_stop": 0.025, "dd_halt": 0.15, "max_margin_use": 0.80,
    "max_gross": 4.0, "max_und_gross": 0.25, "max_open_trades": 40, "var_limit": 0.04, "max_short_vega": 0.004,
}
YEAR_S = 365.0 * 86400.0
VOL_BETA = 1.0          # option IV moves by this multiple of the relative change in India VIX


def leg_iv(leg: dict) -> float | None:
    v = leg.get("iv")
    return v if v and v > 0 else None


def leg_value(leg: dict, s: float, t_years: float, iv: float | None, r: float, q: float) -> float:
    """Value per unit of one leg given the underlying level (options: BS at iv; others: the level itself)."""
    k = leg["inst"]["kind"]
    if k in ("CE", "PE"):
        if iv is None:
            return float(leg.get("mark") or 0.0)
        return Q.option_value(k, s, leg["inst"]["strike"], max(t_years, 1e-6), r, q, iv)
    return s * leg.get("basis_ratio", 1.0)


def greeks(legs: list[dict], spots: dict[str, float], now: float, r: float, q_of) -> dict:
    """Book Greeks per underlying: delta (units and rupees per 1% move), gamma (rupees per 1% move squared), vega
    (rupees per vol point), theta (rupees per day)."""
    out: dict[str, dict] = {}
    for lg in legs:
        u = lg["inst"]["und"]
        s = spots.get(u)
        if not s:
            continue
        g = out.setdefault(u, {"delta_units": 0.0, "delta_inr": 0.0, "gamma_inr": 0.0, "vega_inr": 0.0, "theta_inr": 0.0,
                               "notional": 0.0, "spot": s})
        qty = lg["qty"]
        k = lg["inst"]["kind"]
        if k in ("CE", "PE"):
            iv = leg_iv(lg)
            t = max(lg["inst"].get("exp_ts", now) - now, 0.0) / YEAR_S
            gk = Q.option_greeks(k, s, lg["inst"]["strike"], max(t, 1e-6), r, q_of(lg), iv) if iv else None
            if gk is None:
                continue
            g["delta_units"] += gk.delta * qty
            g["gamma_inr"] += 0.5 * gk.gamma * (0.01 * s) ** 2 * qty
            g["vega_inr"] += gk.vega * qty
            g["theta_inr"] += gk.theta * qty
            g["notional"] += abs(gk.delta * qty) * s
        else:
            g["delta_units"] += qty
            g["notional"] += abs(qty) * s
        g["delta_inr"] = g["delta_units"] * s * 0.01
    return out


def scenario_pnl(legs: list[dict], spots: dict[str, float], shocks: dict[str, float], vix_shock: float, now: float,
                 r: float, q_of, horizon_days: float = 1.0) -> float:
    """Full revaluation P&L of the legs for relative underlying shocks and a relative India VIX shock."""
    tot = 0.0
    for lg in legs:
        u = lg["inst"]["und"]
        s = spots.get(u)
        if not s:
            continue
        ds = shocks.get(u, 0.0)
        k = lg["inst"]["kind"]
        if k in ("CE", "PE"):
            iv = leg_iv(lg)
            if iv is None:
                continue
            t0 = max(lg["inst"].get("exp_ts", now) - now, 0.0) / YEAR_S
            t1 = max(t0 - horizon_days / 365.0, 1e-6)
            iv1 = max(0.01, iv * (1 + VOL_BETA * vix_shock))
            v0 = Q.option_value(k, s, lg["inst"]["strike"], max(t0, 1e-6), r, q_of(lg), iv)
            v1 = Q.option_value(k, s * (1 + ds), lg["inst"]["strike"], t1, r, q_of(lg), iv1)
            tot += (v1 - v0) * lg["qty"]
        else:
            tot += s * ds * lg["qty"] * lg.get("basis_ratio", 1.0)
    return tot


def returns_matrix(hist_closes: dict[str, np.ndarray], unds: list[str], n: int = 500) -> tuple[np.ndarray, list[str]]:
    """Aligned daily simple returns (rows = days, newest last) for the underlyings that have history."""
    have = [u for u in unds if u in hist_closes and len(hist_closes[u]) > 30]
    if not have:
        return np.zeros((0, 0)), []
    m = min(n + 1, min(len(hist_closes[u]) for u in have))
    P = np.vstack([hist_closes[u][-m:] for u in have]).T
    with np.errstate(divide="ignore", invalid="ignore"):
        R = P[1:] / P[:-1] - 1
    R = np.where(np.isfinite(R), R, 0.0)
    return R, have


def portfolio_var(legs: list[dict], spots: dict[str, float], hist_closes: dict[str, np.ndarray], vix: np.ndarray | None,
                  now: float, r: float, q_of, nav: float, seed: int = 7) -> dict:
    unds = sorted({lg["inst"]["und"] for lg in legs if spots.get(lg["inst"]["und"])})
    out: dict = {"n_legs": len(legs), "unds": unds}
    if not legs or not unds:
        out.update({"hist": None, "normal": None, "mc": None})
        return out
    R, have = returns_matrix(hist_closes, unds)
    if not len(have):
        out.update({"hist": None, "normal": None, "mc": None, "note": "no history for the book's underlyings yet"})
        return out
    vr = None
    if vix is not None and len(vix) > len(R):
        v = vix[-(len(R) + 1):]
        with np.errstate(divide="ignore", invalid="ignore"):
            vr = np.where(np.isfinite(v[1:] / v[:-1] - 1), v[1:] / v[:-1] - 1, 0.0)
    pnl_h = np.array([scenario_pnl(legs, spots, dict(zip(have, R[i])), float(vr[i]) if vr is not None else 0.0, now, r, q_of)
                      for i in range(len(R))])
    out["hist"] = None
    h99 = Q.var_es_hist(pnl_h, 0.99)
    h975 = Q.var_es_hist(pnl_h, 0.975)
    if h99:
        out["hist"] = {"var99": h99[0], "es99": h99[1], "var975": h975[0] if h975 else None, "es975": h975[1] if h975 else None,
                       "days": int(len(R)), "worst": float(pnl_h.min()), "worst_day_ago": int(len(R) - 1 - int(pnl_h.argmin()))}
    # delta-normal with EWMA covariance (exposures in rupees per unit return)
    gk = greeks(legs, spots, now, r, q_of)
    e = np.array([gk.get(u, {}).get("delta_inr", 0.0) * 100 for u in have])
    C = Q.ewma_cov(R[-250:]) if len(R) >= 40 else None
    if C is not None:
        sd = float(math.sqrt(max(e @ C @ e, 0.0)))
        v99, es99 = Q.var_es_normal(sd, 0.99)
        out["normal"] = {"var99": v99, "es99": es99, "sd": sd}
        # Monte Carlo from the same covariance, full revaluation (vol shock from the index proxy's draw)
        try:
            L = np.linalg.cholesky(C + 1e-12 * np.eye(len(C)))
            rng = np.random.default_rng(seed)
            Z = rng.standard_normal((2000, len(have))) @ L.T
            nifty_col = have.index("NIFTY") if "NIFTY" in have else None
            pnl_mc = np.empty(len(Z))
            for i in range(len(Z)):
                vs = -4.0 * Z[i, nifty_col] if nifty_col is not None else 0.0      # VIX moves ~ -4x NIFTY's return
                pnl_mc[i] = scenario_pnl(legs, spots, dict(zip(have, Z[i])), vs, now, r, q_of)
            m = Q.var_es_hist(pnl_mc, 0.99)
            out["mc"] = {"var99": m[0], "es99": m[1], "paths": len(Z)} if m else None
        except np.linalg.LinAlgError:
            out["mc"] = None
    else:
        out["normal"] = out["mc"] = None
    out["var_pct"] = 100 * (out["hist"] or {}).get("var99", 0.0) / nav if nav else None
    return out


STRESS = [("NIFTY -10%, vol +50%", -0.10, 0.5), ("NIFTY -5%, vol +30%", -0.05, 0.3), ("NIFTY -3%, vol +15%", -0.03, 0.15),
          ("NIFTY +3%, vol -10%", 0.03, -0.10), ("NIFTY +5%, vol -15%", 0.05, -0.15), ("Vol +50% only", 0.0, 0.5),
          ("Vol -30% only", 0.0, -0.3)]


def stress(legs: list[dict], spots: dict[str, float], betas: dict[str, float], now: float, r: float, q_of) -> list[dict]:
    """Index shock applied to every underlying through its beta to NIFTY (indices ~1), with an India VIX shock."""
    out = []
    unds = {lg["inst"]["und"] for lg in legs}
    for name, m, v in STRESS:
        shocks = {u: m * betas.get(u, 1.0) for u in unds}
        out.append({"name": name, "pnl": scenario_pnl(legs, spots, shocks, v, now, r, q_of)})
    return out


def var_backtest(days: list[tuple]) -> dict | None:
    """days: (day, var99, es975, pnl, nav) for each closed session with a VaR estimate."""
    rows = [d for d in days if d[1] is not None and d[3] is not None]
    if not rows:
        return None
    exc = sum(1 for d in rows if -d[3] > d[1])
    res = Q.kupiec_pof(exc, len(rows), 0.99) or {}
    return {**res, "days": [{"day": d[0], "var99": d[1], "pnl": d[3], "breach": -d[3] > d[1]} for d in rows[-120:]]}


# ================================================================== review 2026-12-17: historical replay, ES split, VaR independence
# NIFTY peak-to-trough inside each window, measured on the 2010-2026 Dhan daily export (long export, 2026-12-17).
# India VIX is not in that export: the volatility shock uses the fund's Monte Carlo rule (VIX moves about -4x NIFTY's
# return), capped at +150%. That understates panics such as March 2020, when India VIX rose about five-fold.
EPISODES = [
    ("US downgrade 2011", "2011-07-26", "2011-08-26", -0.1484), ("Taper tantrum 2013", "2013-07-23", "2013-08-28", -0.1304),
    ("China devaluation 2015", "2015-08-10", "2015-09-07", -0.1134), ("Demonetisation 2016", "2016-11-08", "2016-11-21", -0.0719),
    ("IL&FS / NBFC 2018", "2018-08-28", "2018-10-26", -0.1455), ("COVID crash 2020", "2020-02-19", "2020-03-23", -0.3724),
    ("Rate shock 2022", "2022-01-17", "2022-03-07", -0.1335), ("Election result 2024", "2024-06-03", "2024-06-04", -0.0593),
    ("Worst day: 2020-03-23", "2020-03-20", "2020-03-23", -0.1298), ("Worst day: 2020-03-12", "2020-03-11", "2020-03-12", -0.0830),
]


def episode_vol_shock(nifty_move: float) -> float:
    return float(min(max(-4.0 * nifty_move, -0.5), 1.5))


def replay_episodes(legs: list[dict], spots: dict[str, float], betas: dict[str, float], now: float, r: float, q_of,
                    own_moves: dict[str, dict[str, float]] | None = None) -> list[dict]:
    """Today's book through each historical episode: every underlying moves by beta x NIFTY's move (indices by the
    NIFTY move), unless ``own_moves[episode][und]`` gives that stock's own move over the window."""
    unds = {lg["inst"]["und"] for lg in legs}
    out = []
    for name, a, b, m in EPISODES:
        own = (own_moves or {}).get(name, {})
        shocks = {u: own.get(u, m * betas.get(u, 1.0)) for u in unds}
        pnl = scenario_pnl(legs, spots, shocks, episode_vol_shock(m), now, r, q_of)
        out.append({"name": name, "from": a, "to": b, "nifty": m, "vol_shock": episode_vol_shock(m), "pnl": pnl,
                    "own_moves": sorted(own), "basis": "own history" if own else "beta x NIFTY"})
    return out


def es_contributions(legs: list[dict], spots: dict[str, float], hist_closes: dict[str, np.ndarray], now: float, r: float,
                     q_of, level: float = 0.975) -> dict | None:
    """Expected-shortfall split by underlying (historical simulation): each underlying's mean P&L on the days in the
    book's tail. The parts add up to the book's ES (Euler allocation of a coherent risk measure)."""
    unds = sorted({lg["inst"]["und"] for lg in legs if spots.get(lg["inst"]["und"])})
    R, have = returns_matrix(hist_closes, unds)
    if not len(have) or len(R) < 40:
        return None
    parts = {}
    for u in have:
        sub = [lg for lg in legs if lg["inst"]["und"] == u]
        parts[u] = np.array([scenario_pnl(sub, spots, {u: float(R[i, have.index(u)])}, 0.0, now, r, q_of) for i in range(len(R))])
    tot = np.sum(list(parts.values()), axis=0)
    k = max(int(math.floor((1 - level) * len(tot))), 1)
    tail = np.argsort(tot)[:k]
    es = float(-tot[tail].mean())
    rows = [{"und": u, "es": float(-p[tail].mean()), "share": float(-p[tail].mean() / es) if es else None,
             "standalone_es": float(-np.sort(p)[:k].mean())} for u, p in parts.items()]
    return {"level": level, "es": es, "days": int(len(tot)), "tail_days": k,
            "parts": sorted(rows, key=lambda x: -x["es"]), "diversification": float(sum(x["standalone_es"] for x in rows) - es)}


def christoffersen(breaches: list[bool], level: float = 0.99) -> dict | None:
    """Christoffersen (1998): independence of VaR breaches (LR_ind, chi2 1 df) and conditional coverage
    LR_cc = LR_pof + LR_ind (chi2 2 df). Kupiec alone cannot see breaches that come in clusters."""
    x = [bool(b) for b in breaches]
    if len(x) < 20:
        return None
    n00 = n01 = n10 = n11 = 0
    for a, b in zip(x[:-1], x[1:]):
        n00 += (not a) and (not b)
        n01 += (not a) and b
        n10 += a and (not b)
        n11 += a and b

    def ll(p, k0, k1):
        p = min(max(p, 1e-12), 1 - 1e-12)
        return k0 * math.log(1 - p) + k1 * math.log(p)

    pi = (n01 + n11) / max(n00 + n01 + n10 + n11, 1)
    p0 = n01 / max(n00 + n01, 1)
    p1 = n11 / max(n10 + n11, 1)
    lr_ind = -2 * (ll(pi, n00 + n10, n01 + n11) - ll(p0, n00, n01) - ll(p1, n10, n11))
    n, e = len(x), sum(x)
    lr_pof = -2 * (ll(1 - level, n - e, e) - ll(e / n if 0 < e < n else (1e-12 if e == 0 else 1 - 1e-12), n - e, e))
    from statistics import NormalDist
    p_ind = 2 * (1 - NormalDist().cdf(math.sqrt(max(lr_ind, 0.0))))          # chi2(1) tail via the normal
    p_cc = math.exp(-max(lr_pof + lr_ind, 0.0) / 2)                          # chi2(2) tail is exp(-x/2)
    return {"lr_ind": lr_ind, "p_ind": p_ind, "lr_cc": lr_pof + lr_ind, "p_cc": p_cc, "n": n, "breaches": e,
            "n01": n01, "n11": n11}


def data_quality(daily: dict[str, np.ndarray], index_key: str | None = None, jump: float = 0.20) -> dict:
    """Flags (never deletes): bars whose open/close lie outside [low, high], zero volume, daily moves beyond ``jump``
    (real crashes are kept: the 2026-12-17 review found the only such moves in 3 years were genuine events) and sessions
    missing against the index calendar."""
    idx = daily.get(index_key) if index_key else None
    cal = set(idx[:, 0].astype(np.int64)) if idx is not None else None
    rows, tot = [], {"series": 0, "bars": 0, "ohlc_bad": 0, "zero_vol": 0, "jumps": 0, "missing": 0}
    for k, a in daily.items():
        if a is None or len(a) < 2 or a.shape[1] < 6:
            continue
        o, h, l, c, v = a[:, 1], a[:, 2], a[:, 3], a[:, 4], a[:, 5]
        bad = int(np.sum((o > h * 1.0001) | (o < l * 0.9999) | (c > h * 1.0001) | (c < l * 0.9999) | (l > h)))
        zv = int(np.sum(v <= 0)) if k != index_key else 0
        with np.errstate(divide="ignore", invalid="ignore"):
            r = c[1:] / c[:-1] - 1
        j = np.nonzero(np.abs(np.nan_to_num(r)) > jump)[0]
        miss = 0
        if cal is not None and k != index_key:
            have = set(a[:, 0].astype(np.int64))
            first = int(a[0, 0])
            miss = sum(1 for t in cal if t >= first and t not in have)
        tot["series"] += 1
        tot["bars"] += len(a)
        tot["ohlc_bad"] += bad
        tot["zero_vol"] += zv
        tot["jumps"] += len(j)
        tot["missing"] += miss
        if bad or len(j) or miss > 2:
            rows.append({"key": k, "bars": int(len(a)), "ohlc_bad": bad, "zero_vol": zv, "missing": miss,
                         "jumps": [{"t": float(a[i + 1, 0]), "move": float(r[i])} for i in j[:5]]})
    return {"totals": tot, "flagged": sorted(rows, key=lambda x: -(x["ohlc_bad"] + len(x["jumps"]) + x["missing"]))[:60],
            "rule": f"flag only: moves beyond {100 * jump:.0f}% are kept (they may be real events)"}


def correlation_eigen(returns: np.ndarray, top: int = 1) -> dict | None:
    """Eigen-structure of the correlation matrix of the book's names (rows = days, columns = names): the share of
    variance in the first ``top`` principal components (the absorption ratio of Kritzman et al. 2011: high = the
    names move as one, diversification is thin) and the effective number of independent bets, exp(entropy of the
    eigenvalue shares). Columns with gaps are dropped."""
    R = np.asarray(returns, float)
    if R.ndim != 2 or R.shape[1] < 2:
        return None
    R = R[:, np.all(np.isfinite(R), axis=0)]
    if R.shape[1] < 2 or R.shape[0] < max(20, R.shape[1] + 1):
        return None
    sd = R.std(axis=0, ddof=1)
    R = R[:, sd > 0]
    if R.shape[1] < 2:
        return None
    C = np.corrcoef(R, rowvar=False)
    w = np.clip(np.linalg.eigvalsh(C)[::-1], 0.0, None)
    sh = w / w.sum()
    nz = sh[sh > 0]
    return {"n": int(R.shape[1]), "absorption": float(sh[:top].sum()), "eig1": float(w[0]),
            "effective_bets": float(np.exp(-(nz * np.log(nz)).sum())), "avg_corr": float((C.sum() - len(C)) / (len(C) * (len(C) - 1)))}
