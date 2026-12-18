"""Executable volatility surface and package pricer (idea #3).

Per expiry, out-of-the-money quotes (puts below the forward, calls above) give a bid IV, an ask IV and a mid IV. A raw
SVI slice  w(k) = a + b (rho (k - m) + sqrt((k - m)^2 + s^2))  (total variance w = IV^2 T, k = ln(K / F)) is fitted to
the mids with weights 1 / (ask IV - bid IV)^2, so tight quotes pull hardest. The fit is quasi-explicit (Zeliade 2009):
for each (m, s) on a grid the problem is linear in (a, b rho, b); the best grid point is refined by bounded least
squares. Checks: the share of mids the fit keeps inside the bid/ask band, Gatheral's butterfly condition g(k) >= 0 and,
across expiries, calendar monotonicity of total variance.

The forward comes from put-call parity at the strikes nearest the money (median of K + e^{rT}(C - P)), else the futures
price, else spot x e^{rT}.

The pricer takes legs (right, strike, buy/sell, lots) and returns each leg at mid, at the executable side (buy at the
ask, sell at the bid), the SVI model value, the spread paid, whether the size fits the displayed top-of-book quantity,
and the contract-note charges: what a package costs to trade, and which leg eats the edge.
"""
from __future__ import annotations

import math

import numpy as np

from ..masterai.costs import breakdown
from ..options import bs_price, implied_vol

YEAR = 365.0 * 86400.0


def _mid(s: dict | None) -> float | None:
    if not s:
        return None
    b, a = s.get("bid"), s.get("ask")
    if b and a and a >= b > 0 and a <= 3 * b + 1.0:
        return (a + b) / 2
    return None


def forward(rows: list, spot: float, T: float, r: float, fut: float | None = None) -> tuple[float, str]:
    near = sorted(rows, key=lambda x: abs(x[0] - spot))[:6]
    est = []
    for k, ce, pe in near:
        c, p = _mid(ce), _mid(pe)
        if c is not None and p is not None:
            est.append(k + math.exp(r * T) * (c - p))
    if len(est) >= 2:
        return float(np.median(est)), "put-call parity"
    if fut:
        return float(fut), "futures price"
    return spot * math.exp(r * T), "spot x e^(rT)"


def points(rows: list, spot: float, F: float, T: float, r: float, max_k: float = 0.35) -> list[dict]:
    """Bid / mid / ask IV of the OTM side at each strike, on the forward (q implied by F)."""
    q = r - math.log(F / spot) / T if T > 0 and F > 0 and spot > 0 else 0.0
    out = []
    for k, ce, pe in rows:
        if k <= 0:
            continue
        kk = math.log(k / F)
        if abs(kk) > max_k:
            continue
        side, kind = (pe, "P") if k < F else (ce, "C")
        if not side:
            continue
        b, a = side.get("bid"), side.get("ask")
        if not (b and a and a >= b > 0):
            continue
        ivb = implied_vol(b, spot, k, T, r, q, kind)
        iva = implied_vol(a, spot, k, T, r, q, kind)
        ivm = implied_vol((a + b) / 2, spot, k, T, r, q, kind)
        if ivm is None or iva is None:
            continue
        out.append({"strike": float(k), "k": kk, "kind": kind, "bid": b, "ask": a, "iv_bid": ivb, "iv_ask": iva, "iv_mid": ivm,
                    "traded": bool(side.get("vol")), "oi": side.get("oi"), "bq": side.get("bq"), "aq": side.get("aq")})
    return out


def svi_w(k, a, b, rho, m, s):
    k = np.asarray(k, float)
    return a + b * (rho * (k - m) + np.sqrt((k - m) ** 2 + s * s))


def fit_svi(k: np.ndarray, w: np.ndarray, wt: np.ndarray) -> dict | None:
    k, w, wt = (np.asarray(x, float) for x in (k, w, wt))
    if len(k) < 5:
        return None
    sw = np.sqrt(wt)
    best = None
    span = max(float(k.max() - k.min()), 0.02)
    for m in np.linspace(k.min() - 0.1 * span, k.max() + 0.1 * span, 21):
        for s in np.geomspace(0.002, 0.6, 21):
            y = k - m
            x = np.sqrt(y * y + s * s)
            A = np.column_stack([np.ones_like(k), y, x]) * sw[:, None]
            coef, *_ = np.linalg.lstsq(A, w * sw, rcond=None)
            a, c, d = (float(v) for v in coef)
            d = max(d, 1e-8)
            c = float(np.clip(c, -0.999 * d, 0.999 * d))
            rho = c / d
            a = max(a, -d * s * math.sqrt(1 - rho * rho) + 1e-10)     # min total variance >= 0
            res = (svi_w(k, a, d, rho, m, s) - w) * sw
            sse = float(res @ res)
            if best is None or sse < best[0]:
                best = (sse, a, d, rho, m, s)
    _, a, b, rho, m, s = best
    try:
        from scipy.optimize import least_squares
        lo = [-1.0, 1e-8, -0.999, k.min() - span, 1e-4]
        hi = [1.0, 10.0, 0.999, k.max() + span, 2.0]
        x0 = np.clip([a, b, rho, m, s], np.array(lo) + 1e-9, np.array(hi) - 1e-9)
        fit = least_squares(lambda p: (svi_w(k, *p) - w) * sw, x0, bounds=(lo, hi), max_nfev=400)
        if fit.success and float(fit.fun @ fit.fun) <= best[0] + 1e-15:
            a, b, rho, m, s = (float(v) for v in fit.x)
    except Exception:                                   # the grid answer stands
        pass
    return {"a": a, "b": b, "rho": rho, "m": m, "s": s}


def butterfly_g(p: dict, k: np.ndarray) -> np.ndarray:
    """Gatheral (2004) density condition; g(k) < 0 means a butterfly arbitrage in the fitted slice."""
    a, b, rho, m, s = p["a"], p["b"], p["rho"], p["m"], p["s"]
    y = k - m
    rt = np.sqrt(y * y + s * s)
    w = a + b * (rho * y + rt)
    w1 = b * (rho + y / rt)
    w2 = b * s * s / rt ** 3
    with np.errstate(divide="ignore", invalid="ignore"):
        return (1 - k * w1 / (2 * w)) ** 2 - (w1 ** 2 / 4) * (1 / w + 0.25) + w2 / 2


def slice_fit(rows: list, spot: float, T: float, r: float, fut: float | None = None) -> dict:
    if T <= 0 or not spot:
        return {"error": "expired or no spot"}
    F, fsrc = forward(rows, spot, T, r, fut)
    pts = points(rows, spot, F, T, r)
    if len(pts) < 5:
        return {"error": f"only {len(pts)} strikes with a two-sided quote", "F": F, "fsrc": fsrc, "points": pts}
    k = np.array([p["k"] for p in pts])
    w = np.array([p["iv_mid"] ** 2 * T for p in pts])
    spread = np.array([max((p["iv_ask"] - (p["iv_bid"] or 0.0)) if p["iv_bid"] else p["iv_ask"] * 0.5, 0.005) for p in pts])
    wt = 1.0 / spread ** 2
    par = fit_svi(k, w, wt)
    if par is None:
        return {"error": "fit failed", "F": F, "fsrc": fsrc, "points": pts}
    fit_iv = np.sqrt(np.maximum(svi_w(k, **par), 1e-12) / T)
    inside = [(p["iv_bid"] or 0.0) - 1e-4 <= fv <= p["iv_ask"] + 1e-4 for p, fv in zip(pts, fit_iv)]
    for p, fv in zip(pts, fit_iv):
        p["iv_fit"] = float(fv)
    grid = np.linspace(k.min(), k.max(), 60)
    g = butterfly_g(par, grid)
    bad = [float(x) for x, gv in zip(grid, g) if np.isfinite(gv) and gv < 0]
    rmse = float(np.sqrt(np.average((fit_iv - np.array([p["iv_mid"] for p in pts])) ** 2, weights=wt)))
    atm_w = float(svi_w(0.0, **par))
    return {"F": F, "fsrc": fsrc, "T": T, "params": par, "points": pts, "inside_share": round(sum(inside) / len(inside), 3),
            "rmse_vol_pts": round(100 * rmse, 3), "atm_iv": math.sqrt(max(atm_w, 0) / T),
            "butterfly_ok": not bad, "butterfly_k": [round(x, 4) for x in bad[:10]],
            "curve": [{"k": float(x), "strike": float(F * math.exp(x)), "iv": float(math.sqrt(max(svi_w(x, **par), 0) / T))} for x in grid]}


def calendar_check(slices: list[dict]) -> list[dict]:
    """Total variance must not fall with maturity at the same log-moneyness."""
    ok = sorted([s for s in slices if s.get("params")], key=lambda s: s["T"])
    out = []
    for s1, s2 in zip(ok, ok[1:]):
        lo, hi = max(min(p["k"] for p in s1["points"]), min(p["k"] for p in s2["points"])), \
            min(max(p["k"] for p in s1["points"]), max(p["k"] for p in s2["points"]))
        if lo >= hi:
            continue
        grid = np.linspace(lo, hi, 40)
        d = svi_w(grid, **s2["params"]) - svi_w(grid, **s1["params"])
        badk = [float(x) for x, v in zip(grid, d) if v < -1e-6]
        out.append({"near": s1.get("exp"), "far": s2.get("exp"), "ok": not badk, "bad_k": [round(x, 4) for x in badk[:8]]})
    return out


def price_package(legs: list[dict], rows: list, spot: float, T: float, r: float, lot: int, fit: dict | None) -> dict:
    """legs: [{right: CE|PE, strike, side: buy|sell, lots}]. Rupee totals are for the whole size (lots x lot)."""
    by_k = {float(x[0]): x for x in rows}
    F = (fit or {}).get("F") or spot * math.exp(r * T)
    q = r - math.log(F / spot) / T if T > 0 and F > 0 and spot > 0 else 0.0
    out, tot = [], {"mid": 0.0, "exec": 0.0, "model": 0.0, "spread": 0.0, "charges": 0.0}
    model_ok = bool(fit and fit.get("params"))
    for lg in legs:
        k = float(lg["strike"])
        row = by_k.get(k)
        side = (row[1] if lg["right"] == "CE" else row[2]) if row else None
        qty = int(lg["lots"]) * lot
        sgn = 1 if lg["side"] == "buy" else -1
        if not side:
            out.append({**lg, "error": "strike not in the chain"})
            model_ok = False
            continue
        b, a, ltp = side.get("bid"), side.get("ask"), side.get("ltp")
        mid = _mid(side)
        ex = (a if sgn > 0 else b)
        model = None
        if fit and fit.get("params"):
            iv = math.sqrt(max(float(svi_w(math.log(k / F), **fit["params"])), 1e-12) / T)
            model = bs_price(spot, k, T, r, q, iv, "C" if lg["right"] == "CE" else "P")
        disp = side.get("aq") if sgn > 0 else side.get("bq")
        fits = None if not disp else qty <= disp
        row_out = {**lg, "qty": qty, "bid": b, "ask": a, "ltp": ltp, "mid": mid, "exec": ex, "model": model, "displayed": disp,
                   "fits_top": fits, "iv": side.get("iv"), "oi": side.get("oi"), "vol": side.get("vol")}
        if ex is None or mid is None:
            row_out["error"] = "no two-sided quote: not executable at a known price"
            out.append(row_out)
            model_ok = False
            continue
        sp = abs(ex - mid) * qty
        chg = breakdown(lg["side"], qty, ex, "options")["total"]
        row_out.update({"spread_inr": sp, "charges": chg})
        tot["mid"] += sgn * mid * qty
        tot["exec"] += sgn * ex * qty
        tot["spread"] += sp
        tot["charges"] += chg
        if model is not None:
            tot["model"] += sgn * model * qty
        out.append(row_out)
    for row_out in out:
        if row_out.get("spread_inr") is not None and tot["spread"] > 0:
            row_out["spread_share"] = row_out["spread_inr"] / tot["spread"]
    edge = (tot["model"] - tot["exec"] - tot["charges"]) if model_ok else None    # value received minus cost paid (net debit +)
    return {"legs": out, "net_mid": tot["mid"], "net_exec": tot["exec"], "net_model": tot["model"] if model_ok else None,
            "spread_cost": tot["spread"], "charges": tot["charges"], "edge_after_costs": edge,
            "sign": "debit" if tot["exec"] > 0 else "credit", "F": F,
            "note": "net > 0 is a debit (you pay). Edge = SVI model value - executable cost - charges, for the whole size."}
