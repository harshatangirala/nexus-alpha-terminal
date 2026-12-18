"""Options volatility cockpit: implied vs forecast realised volatility for an index (study O1 in the India research).

* ATM implied volatility per expiry (term structure), front-month put/call skew at about +/-5% from spot, PCR and
  max pain from the chains the provider already serves.
* Realised volatility from daily bars: 20-day close-to-close and Garman-Klass (with the overnight gap), and a HAR-RV
  forecast (Corsi 2009) of the average daily variance until the front expiry, fitted only on rows whose target
  window is complete.
* VRP = front ATM IV minus the HAR forecast, in volatility points. The gate lists each condition of the
  pre-registered short-volatility study; conditions with no data source yet say so instead of passing silently.
"""
from __future__ import annotations

import math

import numpy as np

VIX_KEY = "dhan:IDX_I:21"


def _iv(side) -> float | None:
    if side is None:
        return None
    for g in (side.provider, side.model):
        if g is not None and g.iv is not None and g.iv > 0:
            return float(g.iv)
    return None


def atm_iv(chain) -> float | None:
    if chain.atm_strike is None:
        return None
    row = next((r for r in chain.rows if r.strike == chain.atm_strike), None)
    if row is None:
        return None
    vals = [x for x in (_iv(row.call), _iv(row.put)) if x is not None]
    return 100 * float(np.mean(vals)) if vals else None


def skew(chain) -> float | None:
    """Put IV at ~95% of spot minus call IV at ~105% of spot (volatility points)."""
    if not chain.spot or not chain.rows:
        return None
    put_row = min(chain.rows, key=lambda r: abs(r.strike - 0.95 * chain.spot))
    call_row = min(chain.rows, key=lambda r: abs(r.strike - 1.05 * chain.spot))
    p, c = _iv(put_row.put), _iv(call_row.call)
    return 100 * (p - c) if p is not None and c is not None else None


def gk_var(o, h, l, c) -> np.ndarray:
    o, h, l, c = (np.asarray(x, float) for x in (o, h, l, c))
    v = 0.5 * np.log(h / l) ** 2 - (2 * math.log(2) - 1) * np.log(c / o) ** 2
    gap = np.r_[0.0, np.log(o[1:] / c[:-1])] ** 2
    return np.clip(v + gap, 0, None)


def har_forecast(rv: np.ndarray, horizon: int, min_train: int = 250) -> float | None:
    """Mean daily variance forecast for the next ``horizon`` sessions, made at the last row."""
    n = len(rv)
    if n < min_train + 22 + horizon:
        return None
    w = np.convolve(rv, np.ones(5) / 5, "full")[:n]
    m = np.convolve(rv, np.ones(22) / 22, "full")[:n]
    X = np.column_stack([np.ones(n), rv, w, m])
    csum = np.r_[0.0, np.cumsum(rv)]
    y = np.full(n, np.nan)
    for i in range(n - horizon):
        y[i] = (csum[i + 1 + horizon] - csum[i + 1]) / horizon
    rows = np.arange(21, n - horizon)
    ok = np.isfinite(y[rows])
    if ok.sum() < min_train:
        return None
    coef, *_ = np.linalg.lstsq(X[rows][ok], y[rows][ok], rcond=None)
    return float(max(X[-1] @ coef, 0.01 * np.mean(y[rows][ok])))


async def cockpit(provider, key: str) -> dict:
    expiries = (await provider.option_expiries(key))[:3]
    chains = []
    for e in expiries:
        try:
            chains.append(await provider.option_chain(key, e, 12))
        except Exception:
            continue
    term = [{"expiry": ch.expiry, "dte": ch.days_to_expiry, "atm_iv": atm_iv(ch)} for ch in chains]
    front = chains[0] if chains else None
    series = await provider.candles(key, "D", 700)
    bars = series.candles
    out: dict = {"key": key, "symbol": front.underlying_symbol if front else key, "spot": front.spot if front else None,
                 "term": term, "skew": skew(front) if front else None, "pcr_oi": front.pcr_oi if front else None,
                 "max_pain": front.max_pain if front else None, "front_expiry": front.expiry if front else None,
                 "dte": front.days_to_expiry if front else None, "bars": len(bars), "status": series.prov.status.value}
    if len(bars) > 30:
        o, h, l, c = ([getattr(b, f) for b in bars] for f in "ohlc")
        rv = gk_var(o, h, l, c)
        lr = np.diff(np.log(np.asarray(c, float)))
        out["rv20_cc"] = float(np.std(lr[-20:], ddof=1) * math.sqrt(252) * 100)
        out["rv20_gk"] = float(math.sqrt(np.mean(rv[-20:]) * 252) * 100)
        h_days = max(1, int(round((front.days_to_expiry or 5) * 252 / 365))) if front else 5
        f = har_forecast(rv, h_days)
        out["har_vol"] = float(math.sqrt(f * 252) * 100) if f is not None else None
        out["har_horizon_sessions"] = h_days
    iv0 = term[0]["atm_iv"] if term else None
    out["vrp"] = (iv0 - out["har_vol"]) if iv0 is not None and out.get("har_vol") is not None else None
    vq = (await provider.quotes([VIX_KEY]))[0] if VIX_KEY else None
    out["india_vix"] = vq.last if vq is not None else None
    inverted = len(term) > 1 and term[0]["atm_iv"] is not None and term[1]["atm_iv"] is not None and term[0]["atm_iv"] > term[1]["atm_iv"] + 1.0
    out["gate"] = [
        {"name": "IV above forecast by > 2 vol points", "ok": (out["vrp"] > 2.0) if out["vrp"] is not None else None,
         "detail": f"VRP {out['vrp']:+.1f} pts" if out["vrp"] is not None else "needs IV and 300+ daily bars"},
        {"name": "Term structure not inverted", "ok": (not inverted) if len(term) > 1 else None,
         "detail": " / ".join(f"{t['expiry']}: {t['atm_iv']:.1f}%" for t in term if t["atm_iv"] is not None) or "no IV"},
        {"name": "No scheduled event before expiry", "ok": None, "detail": "event calendar (RBI, Budget, results) not loaded yet"},
        {"name": "Tail-risk overlay off", "ok": None, "detail": "GARCH-EVT overlay runs in research only (study GX-IN-O3 pending)"},
    ]
    out["note"] = ("Descriptive only. Selling volatility earns the premium most of the time and loses heavily in crashes; "
                   "the pre-registered study (GX-IN-O1) has not been run on Indian data yet.")
    return out
