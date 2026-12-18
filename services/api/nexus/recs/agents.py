"""The recommendation agents. Pure functions over a snapshot (live board, chains, regime, news) and daily history.

Every agent returns plain JSON-able dicts with its reasoning ("why") so the UI can show how each idea was reached.
Probabilities are reported two ways wherever possible: a no-edge baseline (random walk / market-implied) and a
calibrated estimate from how the same rule did on stored history (with a Wilson interval). The calibration sample
uses today's stock list (survivorship bias) and overlapping dates, so its intervals are optimistic.
"""
from __future__ import annotations

import math
from collections import defaultdict

import numpy as np
import pandas as pd

from ..masterai import costs as C
from ..masterai import quantlib as QL
from . import quant as Q

DAILY_W = {"mom_12_1": 0.30, "mom_3m": 0.15, "trend": 0.15, "hi52": 0.10, "lowvol": 0.10, "rev_5": 0.10}
INDEX_UNDS = {"NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY", "SENSEX", "BANKEX", "NIFTYNXT50"}
DEFAULTS = {"capital": 5_000_000.0, "risk_pct": 1.0, "max_pos_pct": 15.0, "max_positions": 10, "profile": "balanced",
            "stop_atr": 2.0, "target_atr": 3.0, "horizon": 10, "min_value_cr": 10.0, "cost_pct": 0.25}
PROFILES = {"conservative": {"risk_mult": 0.5, "naked": False, "min_pop": 0.6},
            "balanced": {"risk_mult": 1.0, "naked": False, "min_pop": 0.5},
            "aggressive": {"risk_mult": 1.5, "naked": True, "min_pop": 0.4}}
SIDE = {k: i for i, k in enumerate(("ltp", "chg", "iv", "oi", "oic", "vol", "bid", "ask", "delta", "gamma", "theta", "vega", "sid", "pc", "bq", "aq"))}
BU = {1: "long buildup", 2: "short buildup", 3: "short covering", 4: "long unwinding"}


def _r(x, d: int = 2):
    return None if x is None or not np.isfinite(x) else round(float(x), d)


def zs(s: pd.Series, clip: float = 3.0) -> pd.Series:
    sd = s.std()
    if not np.isfinite(sd) or sd == 0:
        return s * 0.0
    return ((s - s.mean()) / sd).clip(-clip, clip)


# ====================================================================== factors
def atr_abs(a: np.ndarray, n: int = 14) -> float | None:
    if len(a) < n + 1:
        return None
    h, l, c = a[-n:, 2], a[-n:, 3], a[-n - 1:-1, 4]
    tr = np.maximum(h - l, np.maximum(np.abs(h - c), np.abs(l - c)))
    v = float(np.nanmean(tr))
    return v if np.isfinite(v) and v > 0 else None


def stock_factors(hist: dict[str, np.ndarray], stocks: dict[str, dict]) -> pd.DataFrame:
    """One row per stock with history: daily factors (today's live price when the board has it) + live fields."""
    rows = []
    for sym, a in hist.items():
        info = stocks.get(sym)
        if info is None or len(a) < 130:
            continue
        c = a[:, 4]
        live = info.get("last")
        p = float(live) if live else float(c[-1])
        if not (p > 0 and c[-1] > 0):
            continue
        n = len(c)
        atr = atr_abs(a)
        lr = np.diff(np.log(np.where(c > 0, c, np.nan)))[-60:]
        vol60 = float(np.nanstd(lr, ddof=1)) if len(lr) > 20 else None
        val20 = float(np.nanmean(a[-20:, 4] * a[-20:, 5]) / 1e7)
        sma200 = float(np.mean(c[-200:])) if n >= 200 else None
        sma50 = float(np.mean(c[-50:]))
        rows.append({
            "sym": sym, "last": p, "prev": float(c[-1]), "live": bool(live),
            "mom_12_1": (c[-22] / c[-253] - 1) if n >= 253 else np.nan,
            "mom_3m": p / c[-63] - 1, "rev_5": -(p / c[-6] - 1), "trend": (p / sma200 - 1) if sma200 else p / sma50 - 1,
            "above50": p > sma50, "above200": (p > sma200) if sma200 else None, "sma50": sma50, "sma200": sma200,
            "hi52": p / float(np.max(a[-252:, 2])) - 1, "lowvol": -vol60 if vol60 else np.nan, "vol_d": vol60,
            "atr": atr, "atr_pct": 100 * atr / p if atr else None, "val20": val20,
            "ret20": p / c[-21] - 1, "ret5": p / c[-6] - 1,
            **{k: info.get(k) for k in ("name", "industry", "bucket", "fno", "chg", "rvol", "rsi", "r15", "vw", "w52", "gap", "tr", "key", "beta")},
        })
    df = pd.DataFrame(rows).set_index("sym") if rows else pd.DataFrame()
    if df.empty:
        return df
    for k in ("chg", "rvol", "rsi", "r15", "vw", "w52", "gap", "tr", "beta", "atr", "atr_pct", "vol_d", "sma200"):
        df[k] = pd.to_numeric(df[k], errors="coerce")
    zcols = []
    for k in DAILY_W:
        df[f"z_{k}"] = zs(df[k])
        zcols.append(f"z_{k}")
    w = pd.Series(DAILY_W)
    Z = df[zcols].copy()
    Z.columns = list(DAILY_W)
    avail = Z.notna()
    df["score_daily"] = (Z.fillna(0) * w).sum(axis=1) / (avail * w).sum(axis=1).replace(0, np.nan)
    df["decile"] = pd.qcut(df["score_daily"].rank(method="first"), 10, labels=False) + 1 if len(df) >= 30 else np.nan
    return df


# ====================================================================== calibration on history
def _panel(hist: dict[str, np.ndarray], cal_key: str | None, syms: list[str]):
    ref = hist.get(cal_key) if cal_key else None
    dates = ref[:, 0].astype(np.int64) if ref is not None else np.unique(np.concatenate([hist[s][:, 0] for s in syms])).astype(np.int64)
    T, N = len(dates), len(syms)
    Cc, H, L = (np.full((T, N), np.nan) for _ in range(3))
    for j, s in enumerate(syms):
        a = hist[s]
        ix = np.searchsorted(dates, a[:, 0].astype(np.int64))
        ok = (ix < T) & (dates[np.minimum(ix, T - 1)] == a[:, 0].astype(np.int64))
        Cc[ix[ok], j], H[ix[ok], j], L[ix[ok], j] = a[ok, 4], a[ok, 2], a[ok, 3]
    return dates, Cc, H, L


def calibrate(hist: dict[str, np.ndarray], syms: list[str], cal_key: str | None, stop_atr: float, target_atr: float, h: int,
              cost_pct: float, step: int = 5) -> dict:
    """How the daily composite's deciles did historically on the barrier rule used for live ideas.

    Long: target = close + target_atr x ATR14, stop = close - stop_atr x ATR14, within h sessions (same-day tie = stop).
    Short: mirrored. Returns per-decile success rates with Wilson intervals, average R net of round-trip costs."""
    syms = [s for s in syms if s in hist and len(hist[s]) > 300]
    if len(syms) < 40:
        return {"ok": False, "why": "not enough stocks with history"}
    dates, Cc, H, L = _panel(hist, cal_key, syms)
    T, N = Cc.shape
    df = pd.DataFrame(Cc)
    Hd, Ld = pd.DataFrame(H), pd.DataFrame(L)
    lr = np.log(df / df.shift(1))
    fac = {
        "mom_12_1": df.shift(21) / df.shift(252) - 1, "mom_3m": df / df.shift(63) - 1,
        "trend": df / df.rolling(200, min_periods=150).mean() - 1, "hi52": df / Hd.rolling(252, min_periods=200).max() - 1,
        "lowvol": -lr.rolling(60, min_periods=40).std(), "rev_5": -(df / df.shift(5) - 1),
    }
    pc = df.shift(1)
    tr = pd.concat([Hd - Ld, (Hd - pc).abs(), (Ld - pc).abs()]).groupby(level=0).max()
    atr = tr.rolling(14, min_periods=10).mean().to_numpy()

    def cz(x: pd.DataFrame) -> np.ndarray:
        m, s = x.mean(axis=1), x.std(axis=1)
        return ((x.sub(m, axis=0)).div(s.replace(0, np.nan), axis=0)).clip(-3, 3).to_numpy()
    num = np.zeros((T, N))
    den = np.zeros((T, N))
    for k, w in DAILY_W.items():
        z = cz(fac[k])
        ok = np.isfinite(z)
        num += np.where(ok, z, 0) * w
        den += ok * w
    score = np.where(den > 0.5, num / np.where(den > 0, den, 1), np.nan)
    t_idx = np.arange(260, T - h - 1, step)
    if len(t_idx) < 10:
        return {"ok": False, "why": "history too short for calibration"}
    recs = []
    off = np.arange(1, h + 1)
    for t in t_idx:
        sc = score[t]
        ok = np.isfinite(sc) & np.isfinite(Cc[t]) & np.isfinite(atr[t]) & (atr[t] > 0)
        if ok.sum() < 30:
            continue
        n_ok = np.nonzero(ok)[0]
        rk = pd.Series(sc[n_ok]).rank(method="first").to_numpy()
        dec = np.ceil(10 * rk / len(n_ok)).astype(int)
        recs.append((np.full(len(n_ok), t), n_ok, dec))
    if not recs:
        return {"ok": False, "why": "no usable dates"}
    tt = np.concatenate([r[0] for r in recs])
    nn = np.concatenate([r[1] for r in recs])
    dd = np.concatenate([r[2] for r in recs])
    c0, a0 = Cc[tt, nn], atr[tt, nn]
    idx = tt[:, None] + off[None, :]
    HH, LL, CC = H[idx, nn[:, None]], L[idx, nn[:, None]], Cc[tt + h, nn]
    cost_r_long = (cost_pct / 100.0) * c0 / (stop_atr * a0)

    def first(mask: np.ndarray) -> np.ndarray:
        m = np.where(np.isnan(mask), False, mask).astype(bool)
        f = np.argmax(m, axis=1)
        return np.where(m.any(1), f, h + 5)

    out = {}
    for side in ("long", "short"):
        if side == "long":
            up, dn = c0 + target_atr * a0, c0 - stop_atr * a0
            f_win, f_loss = first(HH >= up[:, None]), first(LL <= dn[:, None])
            tret = (CC - c0) / (stop_atr * a0)
        else:
            up, dn = c0 + stop_atr * a0, c0 - target_atr * a0
            f_win, f_loss = first(LL <= dn[:, None]), first(HH >= up[:, None])
            tret = (c0 - CC) / (stop_atr * a0)
        win = f_win < f_loss
        loss = (f_loss <= f_win) & (f_loss < h + 5)
        tim = ~win & ~loss
        R = np.where(win, target_atr / stop_atr, np.where(loss, -1.0, np.nan_to_num(np.clip(tret, -1, target_atr / stop_atr)))) - cost_r_long
        prof = win | (tim & (np.nan_to_num(tret) > 0))
        dec_rows = []
        for d in range(1, 11):
            m = dd == d
            k, n = int(win[m].sum()), int(m.sum())
            p, lo, hi = Q.wilson(k, n)
            pp, plo, phi = Q.wilson(int(prof[m].sum()), n)
            dec_rows.append({"decile": d, "n": n, "win": p, "lo": lo, "hi": hi, "loss": float(loss[m].mean()) if n else None,
                             "time": float(tim[m].mean()) if n else None, "profit": pp, "profit_lo": plo, "profit_hi": phi,
                             "avg_r": float(np.nanmean(R[m])) if n else None})
        k, n = int(win.sum()), len(win)
        out[side] = {"deciles": dec_rows, "base": {"n": n, "win": k / n if n else None, "profit": float(prof.mean()) if n else None,
                                                   "loss": float(loss.mean()) if n else None, "avg_r": float(np.nanmean(R))}}
    yrs = pd.to_datetime(dates[tt], unit="s").year
    top = dd == 10
    by_year = []
    for y in sorted(set(yrs)):
        m = (yrs == y) & top
        if m.sum() > 30:
            f_win = first(HH[m] >= (c0[m] + target_atr * a0[m])[:, None])
            f_loss = first(LL[m] <= (c0[m] - stop_atr * a0[m])[:, None])
            by_year.append([int(y), float((f_win < f_loss).mean()), int(m.sum())])
    return {"ok": True, "n_dates": len(recs), "n_stocks": N, "from": str(pd.to_datetime(dates[tt.min()], unit="s").date()),
            "to": str(pd.to_datetime(dates[tt.max()], unit="s").date()), "h": h, "stop_atr": stop_atr, "target_atr": target_atr,
            "rr": target_atr / stop_atr, "long": out["long"], "short": out["short"], "top_by_year": by_year,
            "note": "Same rule on stored daily history, every 5th session. Today's stock list (survivorship bias) and "
                    "overlapping dates: treat the intervals as optimistic. Gaps through a stop are not modelled."}


def cal_prob(cal: dict | None, side: str, decile) -> dict:
    """Calibrated odds for an idea in this decile. p = P(ends in profit after costs: target first, or ahead at the
    horizon); p_target = P(target before stop); exp_r = average result in R after costs."""
    none = {"p": None, "lo": None, "hi": None, "base": None, "p_target": None, "base_target": None, "p_stop": None, "exp_r": None,
            "base_r": None, "n": 0}
    if not cal or not cal.get("ok") or decile is None or not np.isfinite(decile):
        return none
    d = cal[side]["deciles"][int(decile) - 1]
    b = cal[side]["base"]
    return {"p": d["profit"], "lo": d["profit_lo"], "hi": d["profit_hi"], "base": b["profit"], "p_target": d["win"],
            "target_lo": d["lo"], "target_hi": d["hi"], "base_target": b["win"], "p_stop": d["loss"], "exp_r": d["avg_r"],
            "base_r": b["avg_r"], "n": d["n"]}


# ====================================================================== market strategist
def market_strategist(snap: dict, hist: dict[str, np.ndarray], fac: pd.DataFrame) -> dict:
    why, score = [], 0.0
    reg = snap.get("regime") or {}
    nifty = hist.get("NIFTY")
    nl = (snap.get("indices") or {}).get("nifty-50", {}).get("last")
    trend = {}
    if nifty is not None and len(nifty) > 200:
        c = nifty[:, 4]
        p = nl or c[-1]
        s50, s200 = float(np.mean(c[-50:])), float(np.mean(c[-200:]))
        r20 = p / c[-21] - 1
        trend = {"last": p, "sma50": s50, "sma200": s200, "r20": r20, "r60": p / c[-61] - 1}
        if p > s200:
            score += 1.0
            why.append(f"NIFTY {p:,.0f} is above its 200-day average ({s200:,.0f}): long-term uptrend")
        else:
            score -= 1.0
            why.append(f"NIFTY {p:,.0f} is below its 200-day average ({s200:,.0f}): long-term downtrend")
        score += 0.5 if r20 > 0 else -0.5
        why.append(f"20-session NIFTY return {100 * r20:+.1f}%")
    st = snap.get("stocks") or {}
    chg = [v["chg"] for v in st.values() if v.get("chg") is not None]
    adv, dec = sum(1 for x in chg if x > 0), sum(1 for x in chg if x < 0)
    breadth = adv / (adv + dec) if adv + dec else None
    if breadth is not None:
        score += (breadth - 0.5) * 2
        why.append(f"Breadth today {adv} up / {dec} down ({100 * breadth:.0f}% advancing)")
    a200 = pd.to_numeric(fac["above200"], errors="coerce") if not fac.empty else pd.Series(dtype=float)
    above200 = float(a200.mean()) if a200.notna().any() else None
    if above200 is not None:
        score += (above200 - 0.5)
        why.append(f"{100 * above200:.0f}% of stocks with history trade above their 200-day average")
    vix = (snap.get("indices") or {}).get("india-vix", {}).get("last") or reg.get("vix")
    vixh = hist.get("INDIAVIX")
    vix_pct = None
    if vix:
        if vixh is not None and len(vixh) > 100:
            vix_pct = float((vixh[-250:, 4] < vix).mean())
        if vix > 20:
            score -= 1.0
        elif vix < 14:
            score += 0.3
        why.append(f"India VIX {vix:.1f}" + (f" ({100 * vix_pct:.0f}th percentile of the last year)" if vix_pct is not None else ""))
    opt = (snap.get("chains") or {}).get("NIFTY")
    nsum = (opt or {}).get("sum") or {}
    if nsum.get("pcr") is not None:
        pcr = nsum["pcr"]
        why.append(f"NIFTY put/call OI ratio {pcr:.2f}" + (" (heavy put writing: support below)" if pcr > 1.2 else " (call writing dominates: resistance above)" if pcr < 0.8 else ""))
        score += 0.25 if pcr > 1.2 else -0.25 if pcr < 0.7 else 0
    stance = "risk-on" if score >= 1.0 else "risk-off" if score <= -0.75 else "neutral"
    exposure = {"risk-on": (90, 0.0), "neutral": (60, 0.35), "risk-off": (30, 0.7)}[stance]
    # sector rotation: today's move and 20-session return by industry
    sectors = []
    if not fac.empty:
        tmp = fac.assign(up50=fac["above50"].astype(float), chg_f=pd.to_numeric(fac["chg"], errors="coerce"))
        g = tmp.groupby("industry").agg(n=("last", "size"), chg=("chg_f", "mean"), r20=("ret20", "mean"), up=("up50", "mean"))
        g = g[g["n"] >= 3].sort_values("r20", ascending=False)
        sectors = [{"industry": k, "n": int(r.n), "chg": _r(r.chg), "r20": _r(100 * r.r20, 1), "above50": _r(100 * r.up, 0)} for k, r in g.iterrows()]
    bands = {}
    if trend.get("last") and vix:
        s = trend["last"]
        d1 = s * vix / 100 / math.sqrt(252)
        bands = {"day_1s": [round(s - d1), round(s + d1)], "week_1s": [round(s - d1 * math.sqrt(5)), round(s + d1 * math.sqrt(5))]}
        if nsum.get("em"):
            bands["expiry_em"] = [round(s - nsum["em"]), round(s + nsum["em"])]
            bands["expiry"] = (opt or {}).get("exp")
    return {"stance": stance, "score": round(score, 2), "why": why, "exposure_pct": exposure[0], "hedge_ratio": exposure[1],
            "breadth": {"adv": adv, "dec": dec, "ratio": breadth, "above200": above200}, "vix": vix, "vix_pct": vix_pct,
            "trend": {k: _r(v, 4) for k, v in trend.items()}, "sectors": sectors, "bands": bands,
            "nifty_opt": {k: nsum.get(k) for k in ("atm_iv", "pcr", "max_pain", "em", "res", "sup", "rr25", "dte")} if nsum else None,
            "regime_label": reg.get("label")}


# ====================================================================== news analyst
def _lex(text: str) -> float:
    from ..flow.ops_nlp import lexicon_score
    return lexicon_score(text)


def news_analyst(news: list[dict], stocks: dict[str, dict], now: float) -> dict:
    per: dict[str, dict] = defaultdict(lambda: {"n": 0, "pos": 0, "neg": 0, "score": 0.0, "w": 0.0, "items": []})
    market = []
    label_v = {"positive": 1.0, "negative": -1.0, "neutral": 0.0, "mixed": 0.0}
    for d in sorted(news, key=lambda x: -x["ts"]):
        lv = label_v.get((d.get("sentiment") or "").lower(), 0.0)
        lx = _lex(f"{d.get('title', '')} {d.get('summary', '')[:300]}")
        tone = 0.6 * lv + 0.4 * max(-1.0, min(1.0, lx))
        age_h = max(0.0, (now - d["ts"]) / 3600)
        w = math.exp(-age_h / 24.0)
        item = {"ts": d["ts"], "title": d.get("title"), "category": d.get("category"), "label": d.get("sentiment"), "tone": round(tone, 2),
                "syms": d.get("syms") or []}
        if not d.get("syms"):
            if (d.get("category") or "") not in ("COMPANIES", "IPO"):
                market.append(item)
            continue
        for s in d["syms"][:3]:
            p = per[s]
            p["n"] += 1
            p["pos"] += lv > 0
            p["neg"] += lv < 0
            p["score"] += w * tone
            p["w"] += w
            if len(p["items"]) < 4:
                p["items"].append(item)
    out = []
    for s, p in per.items():
        info = stocks.get(s, {})
        sc = p["score"] / p["w"] if p["w"] else 0.0
        chg = info.get("chg")
        if sc > 0.25 and chg is not None and chg > 0.5:
            read = "positive news, price confirming"
        elif sc > 0.25 and chg is not None and chg < -0.5:
            read = "positive news but price falling (sell-the-news / distribution?)"
        elif sc < -0.25 and chg is not None and chg < -0.5:
            read = "negative news, price confirming"
        elif sc < -0.25 and chg is not None and chg > 0.5:
            read = "negative news shrugged off (resilience)"
        else:
            read = "no clear read"
        out.append({"sym": s, "name": info.get("name"), "n": p["n"], "pos": p["pos"], "neg": p["neg"], "tone": round(sc, 2), "chg": chg,
                    "rvol": info.get("rvol"), "read": read, "items": p["items"]})
    out.sort(key=lambda x: -abs(x["tone"]) * math.log1p(x["n"]))
    return {"stocks": out[:150], "market": market[:40], "count": len(news),
            "scores": {x["sym"]: x["tone"] for x in out}, "note": "Tone = 60% Dhan's sentiment label + 40% a finance word list; decays with a 24 h half-life-ish weight."}


# ====================================================================== equity analyst
def equity_analyst(fac: pd.DataFrame, cal: dict | None, S: dict, news_scores: dict[str, float], model_scores: dict[str, float],
                   stance: str) -> dict:
    if fac.empty:
        return {"buy": [], "sell": [], "universe": 0, "note": "no history loaded yet"}
    df = fac.copy()
    df["z_news"] = pd.Series(news_scores).reindex(df.index).fillna(0.0).clip(-1, 1)
    ms = pd.Series(model_scores).reindex(df.index)
    df["z_model"] = zs(ms).fillna(0.0) if ms.notna().sum() > 10 else 0.0
    intr = np.sign(df["chg"].fillna(0)) * np.clip(df["rvol"].fillna(1) - 1, 0, 3) / 3
    df["z_intraday"] = intr
    df["score"] = df["score_daily"] + 0.25 * df["z_news"] + 0.35 * df["z_model"] + 0.10 * df["z_intraday"]
    df = df[(df["val20"] >= S["min_value_cr"]) & df["atr"].notna()]
    prof = PROFILES.get(S["profile"], PROFILES["balanced"])
    if not prof["naked"]:                         # micro caps only for the aggressive profile
        df = df[df["bucket"].fillna("") != "MICRO"]
    risk_pct = S["risk_pct"] * prof["risk_mult"] * (0.6 if stance == "risk-off" else 1.0)
    rr = S["target_atr"] / S["stop_atr"]

    def idea(sym: str, r: pd.Series, side: str) -> dict:
        e = float(r["last"])
        a = float(r["atr"])
        stop = e - S["stop_atr"] * a if side == "BUY" else e + S["stop_atr"] * a
        tgt = e + S["target_atr"] * a if side == "BUY" else e - S["target_atr"] * a
        cp = cal_prob(cal, "long" if side == "BUY" else "short", r.get("decile"))
        sz = Q.size_position(S["capital"], risk_pct, e, stop, S["max_pos_pct"])
        vol = r["vol_d"] if r["vol_d"] and np.isfinite(r["vol_d"]) else a / e
        p_rw = Q.p_up_first(e, tgt, stop, vol) if side == "BUY" else Q.p_up_first(e, stop, tgt, vol)
        p_rw = (1 - p_rw) if (p_rw is not None and side == "SELL") else p_rw
        beta = r.get("beta")
        why = []
        if np.isfinite(r["mom_12_1"]):
            why.append(f"12-1 month momentum {100 * r['mom_12_1']:+.0f}%")
        why.append(f"3-month return {100 * r['mom_3m']:+.1f}%, {('above' if r['trend'] > 0 else 'below')} its 200-day average ({100 * r['trend']:+.1f}%)")
        why.append(f"{100 * r['hi52']:.1f}% from the 52-week high; daily vol {100 * (r['vol_d'] or 0):.1f}%")
        if r["z_news"]:
            why.append(f"news tone {r['z_news']:+.2f}")
        if r["z_model"]:
            why.append(f"model signals z {r['z_model']:+.2f}")
        if r.get("rvol") and r["rvol"] > 1.5:
            why.append(f"trading {r['rvol']:.1f}x normal volume today ({r['chg']:+.2f}%)")
        p = cp["p"]
        er = cp["exp_r"]
        return {"sym": sym, "name": r.get("name"), "industry": r.get("industry"), "bucket": r.get("bucket"), "fno": bool(r.get("fno")),
                "side": side, "last": _r(e), "chg": r.get("chg"), "entry": _r(e), "stop": _r(stop), "target": _r(tgt), "rr": round(rr, 2),
                "atr_pct": _r(r["atr_pct"]), "horizon": S["horizon"], "score": _r(r["score"], 3), "score_daily": _r(r["score_daily"], 3),
                "decile": int(r["decile"]) if np.isfinite(r["decile"]) else None,
                "p_success": _r(p, 3), "p_lo": _r(cp["lo"], 3), "p_hi": _r(cp["hi"], 3), "p_base": _r(cp["base"], 3),
                "p_target": _r(cp["p_target"], 3), "p_target_base": _r(cp["base_target"], 3), "p_stop": _r(cp["p_stop"], 3),
                "p_randomwalk": _r(p_rw, 3), "exp_r": _r(er, 3), "base_r": _r(cp["base_r"], 3), "n_hist": cp["n"],
                "exp_inr": round(er * sz["risk"]) if er is not None else None,
                "qty": sz["qty"], "risk_inr": round(sz["risk"]), "notional": round(sz["notional"]), "capped": sz["capped"],
                "beta": _r(beta, 2), "why": why,
                "z": {k: _r(r.get(f"z_{k}"), 2) for k in list(DAILY_W) + ["news", "model", "intraday"]}}
    up = df[(df["score"] > 0.5) & (df["trend"] > 0) & (df["above50"])].sort_values("score", ascending=False)
    dn = df[(df["score"] < -0.5) & (df["trend"] < 0) & (~df["above50"])].sort_values("score")
    n = int(S["max_positions"])
    buy = [idea(s, r, "BUY") for s, r in up.head(max(n * 2, 12)).iterrows()]
    sell = [idea(s, r, "SELL") for s, r in dn.head(max(n * 2, 12)).iterrows()]
    ranked = df.sort_values("score", ascending=False)
    table = [{"sym": s, "name": r.get("name"), "industry": r.get("industry"), "last": _r(r["last"]), "chg": r.get("chg"),
              "score": _r(r["score"], 3), "decile": int(r["decile"]) if np.isfinite(r["decile"]) else None,
              "mom_12_1": _r(100 * r["mom_12_1"], 1) if np.isfinite(r["mom_12_1"]) else None, "mom_3m": _r(100 * r["mom_3m"], 1),
              "trend": _r(100 * r["trend"], 1), "hi52": _r(100 * r["hi52"], 1), "rvol": r.get("rvol"), "news": _r(r["z_news"], 2),
              "model": _r(r["z_model"], 2), "fno": bool(r.get("fno"))} for s, r in ranked.iterrows()]
    return {"buy": buy, "sell": sell, "universe": len(df), "table": table, "risk_pct_used": risk_pct,
            "weights": {**DAILY_W, "news": 0.25, "model": 0.35, "intraday": 0.10},
            "note": "BUY = high composite score in an uptrend (above the 50- and 200-day averages). SELL = low score in a downtrend: "
                    "exit or avoid in cash; shorting overnight needs futures (see Futures). Stops and targets are ATR multiples. "
                    "P(success) = share of past ideas in the same score decile that ended in profit after costs (target first, or "
                    "ahead at the horizon); exp R = their average result in units of the risk taken."}


# ====================================================================== futures desk
def futures_desk(snap: dict, fac: pd.DataFrame, cal: dict | None, S: dict, mkt: dict, hist: dict[str, np.ndarray]) -> dict:
    out, idx = [], []
    futs = snap.get("futs") or {}
    prof = PROFILES.get(S["profile"], PROFILES["balanced"])
    risk_pct = S["risk_pct"] * prof["risk_mult"]
    rr = S["target_atr"] / S["stop_atr"]
    for und, f in futs.items():
        last, lot = f.get("last"), int(f.get("lot") or 0)
        if not last or lot <= 0:
            continue
        if und in INDEX_UNDS:
            a = hist.get(und)
            if a is None or len(a) < 60:
                continue
            atr = atr_abs(a)
            c = a[:, 4]
            spot = (snap.get("unds") or {}).get(und, {}).get("spot") or c[-1]
            up = spot > np.mean(c[-50:])
            side = "LONG" if mkt["stance"] == "risk-on" and up else "SHORT" if mkt["stance"] == "risk-off" and not up else None
            atr_f = atr * last / c[-1] if atr else None
            row = {"und": und, "kind": "index", "exp": f.get("exp"), "last": last, "chg": f.get("chg"), "lot": lot, "basis_pct": f.get("basp"),
                   "carry": f.get("cry"), "oi_chg": f.get("oic"), "buildup": BU.get(f.get("bu")), "side": side or "NO TRADE",
                   "why": [f"market stance {mkt['stance']}", f"{und} {'above' if up else 'below'} its 50-day average"]}
            if side and atr_f:
                stop = last - S["stop_atr"] * atr_f if side == "LONG" else last + S["stop_atr"] * atr_f
                tgt = last + S["target_atr"] * atr_f if side == "LONG" else last - S["target_atr"] * atr_f
                m_lot = C.future_margin(last * lot, True)
                sz = Q.size_position(S["capital"], risk_pct, last, stop, 100.0, lot, margin_rate=m_lot / (last * lot))
                p_rw = Q.p_up_first(last, max(tgt, stop), min(tgt, stop), atr_f / last / 1.2)
                row.update({"entry": last, "stop": _r(stop), "target": _r(tgt), "rr": rr, "lots": sz["lots"], "margin_per_lot": round(m_lot),
                            "margin": round(m_lot * sz["lots"]), "risk_inr": round(sz["risk"]),
                            "p_randomwalk": _r(p_rw if side == "LONG" else (1 - p_rw) if p_rw is not None else None, 3)})
            else:
                row["why"].append("no directional edge: use index futures as a hedge for the stock book (Risk tab)")
            idx.append(row)
            continue
        if fac.empty or und not in fac.index:
            continue
        r = fac.loc[und]
        if not r.get("atr"):
            continue
        z = r["score_daily"]
        bu = f.get("bu")
        side = None
        if z > 0.6 and r["trend"] > 0 and bu in (1, 3, None):
            side = "LONG"
        elif z < -0.6 and r["trend"] < 0 and bu in (2, 4, None):
            side = "SHORT"
        if side is None:
            continue
        atr_f = float(r["atr"]) * last / float(r["last"])
        stop = last - S["stop_atr"] * atr_f if side == "LONG" else last + S["stop_atr"] * atr_f
        tgt = last + S["target_atr"] * atr_f if side == "LONG" else last - S["target_atr"] * atr_f
        m_lot = C.future_margin(last * lot, False, r.get("atr_pct"))
        sz = Q.size_position(S["capital"], risk_pct, last, stop, S["max_pos_pct"] * 2, lot, margin_rate=m_lot / (last * lot))
        cp = cal_prob(cal, "long" if side == "LONG" else "short", r.get("decile"))
        risk_lot = abs(last - stop) * lot
        fair = 6.5 * (f.get("dte") or 0) / 365
        why = [f"composite score {z:+.2f} (decile {int(r['decile']) if np.isfinite(r['decile']) else '?'})",
               f"{('above' if r['trend'] > 0 else 'below')} the 200-day average ({100 * r['trend']:+.1f}%)"]
        if bu:
            why.append(f"OI: {BU[bu]} (price {f.get('chg') or 0:+.2f}%, OI {f.get('oic') or 0:+.1f}%)")
        if f.get("basp") is not None:
            why.append(f"basis {f['basp']:+.2f}% vs ~{fair:.2f}% fair carry")
        p = cp["p"]
        if sz["lots"] == 0:
            why.append(f"one lot risks ₹{risk_lot:,.0f} to the stop: needs capital of ₹{risk_lot / (risk_pct / 100):,.0f} at {risk_pct:.2f}% risk "
                       "(or trade the stock / an option spread instead)")
        out.append({"und": und, "kind": "stock", "name": r.get("name"), "exp": f.get("exp"), "side": side, "last": last, "chg": f.get("chg"),
                    "lot": lot, "entry": last, "stop": _r(stop), "target": _r(tgt), "rr": round(rr, 2), "lots": sz["lots"],
                    "margin_per_lot": round(m_lot), "margin": round(m_lot * sz["lots"]), "risk_per_lot": round(risk_lot),
                    "min_capital": round(risk_lot / (risk_pct / 100)) if risk_pct else None,
                    "risk_inr": round(sz["risk"]), "basis_pct": f.get("basp"), "carry": f.get("cry"), "oi_chg": f.get("oic"),
                    "buildup": BU.get(bu), "p_success": _r(p, 3), "p_lo": _r(cp["lo"], 3), "p_hi": _r(cp["hi"], 3), "p_base": _r(cp["base"], 3),
                    "p_target": _r(cp["p_target"], 3), "exp_r": _r(cp["exp_r"], 3), "score": _r(z, 3), "why": why})
    out.sort(key=lambda x: -(x["exp_r"] or -9))
    return {"stocks": out[:40], "indices": idx,
            "note": "Lots sized so a stop-out risks the set % of capital. Margin is an estimate (index 12%, stocks 18-40% by volatility); "
                    "the broker's SPAN figure will differ."}


# ====================================================================== options strategist
def _side(row, right: str):
    v = row[1] if right == "CE" else row[2]
    return v if v else None


def _px(side, sell: bool) -> float | None:
    if side is None:
        return None
    bid, ask, ltp = side[SIDE["bid"]], side[SIDE["ask"]], side[SIDE["ltp"]]
    if bid and ask and ask >= bid > 0 and (ask - bid) / ((ask + bid) / 2) <= 0.25:
        return bid if sell else ask
    if ltp:
        return ltp * (0.97 if sell else 1.03)
    return None


def _liquid(side) -> bool:
    return bool(side) and (side[SIDE["oi"]] or 0) > 0 and bool(side[SIDE["bid"]]) and bool(side[SIDE["ask"]])


def _by_delta(rows, right: str, target: float, spot: float):
    best, bd = None, 9.0
    for row in rows:
        sd = _side(row, right)
        if not _liquid(sd) or sd[SIDE["delta"]] is None:
            continue
        k = row[0]
        if (right == "CE" and k <= spot) or (right == "PE" and k >= spot):
            continue
        d = abs(abs(sd[SIDE["delta"]]) - target)
        if d < bd:
            best, bd = row, d
    return best


def _offset(rows, row, right: str, steps: int):
    ks = [r[0] for r in rows]
    i = ks.index(row[0])
    j = i + steps if right == "CE" else i - steps
    j = max(0, min(len(rows) - 1, j))
    for jj in (range(j, len(rows)) if right == "CE" else range(j, -1, -1)):
        if _liquid(_side(rows[jj], right)):
            return rows[jj]
    return None


def _atm(rows, spot: float):
    return min(rows, key=lambda r: abs(r[0] - spot)) if rows else None


def build_structure(name: str, rows: list, spot: float, em: float) -> list[tuple[str, list, int]] | None:
    """Pick strikes on the live chain: [(right, row, side)]."""
    wing = max(1, int(round(0.35 * em / max(1e-9, np.median(np.diff([r[0] for r in rows])) if len(rows) > 2 else 1))))
    if name == "iron_condor":
        sc, sp = _by_delta(rows, "CE", 0.18, spot), _by_delta(rows, "PE", 0.18, spot)
        if not sc or not sp:
            return None
        lc, lp = _offset(rows, sc, "CE", wing), _offset(rows, sp, "PE", wing)
        if not lc or not lp or lc[0] == sc[0] or lp[0] == sp[0]:
            return None
        return [("CE", sc, -1), ("CE", lc, 1), ("PE", sp, -1), ("PE", lp, 1)]
    if name == "short_strangle":
        sc, sp = _by_delta(rows, "CE", 0.16, spot), _by_delta(rows, "PE", 0.16, spot)
        return [("CE", sc, -1), ("PE", sp, -1)] if sc and sp else None
    if name == "bull_put":
        sp = _by_delta(rows, "PE", 0.30, spot)
        lp = _offset(rows, sp, "PE", wing) if sp else None
        return [("PE", sp, -1), ("PE", lp, 1)] if sp and lp and lp[0] != sp[0] else None
    if name == "bear_call":
        sc = _by_delta(rows, "CE", 0.30, spot)
        lc = _offset(rows, sc, "CE", wing) if sc else None
        return [("CE", sc, -1), ("CE", lc, 1)] if sc and lc and lc[0] != sc[0] else None
    if name == "bull_call":
        a = _atm(rows, spot)
        sc = _by_delta(rows, "CE", 0.25, spot)
        return [("CE", a, 1), ("CE", sc, -1)] if a and sc and sc[0] > a[0] and _liquid(_side(a, "CE")) else None
    if name == "bear_put":
        a = _atm(rows, spot)
        sp = _by_delta(rows, "PE", 0.25, spot)
        return [("PE", a, 1), ("PE", sp, -1)] if a and sp and sp[0] < a[0] and _liquid(_side(a, "PE")) else None
    if name == "long_straddle":
        a = _atm(rows, spot)
        return [("CE", a, 1), ("PE", a, 1)] if a and _liquid(_side(a, "CE")) and _liquid(_side(a, "PE")) else None
    return None


STRAT_LABEL = {"iron_condor": "Iron condor", "short_strangle": "Short strangle (naked)", "bull_put": "Bull put spread (credit)",
               "bear_call": "Bear call spread (credit)", "bull_call": "Bull call spread (debit)", "bear_put": "Bear put spread (debit)",
               "long_straddle": "Long straddle"}


def price_structure(name: str, picks, und: dict, hist_c: np.ndarray | None, S: dict) -> dict | None:
    spot, dte, lot, iv = und["spot"], und["dte"], und["lot"], und["atm_iv"]
    legs, prem = [], 0.0
    for right, row, side in picks:
        sd = _side(row, right)
        px = _px(sd, sell=side < 0)
        if px is None:
            return None
        legs.append({"right": right, "strike": float(row[0]), "side": side, "units": 1, "price": round(px, 2), "iv": sd[SIDE["iv"]],
                     "delta": sd[SIDE["delta"]], "oi": sd[SIDE["oi"]]})
        prem += -side * px
    t = max(dte, 0.05) / 365.0
    mp, ml = Q.max_profit_loss(legs, prem, spot)
    pop_rn, ev_rn = Q.pop_lognormal(legs, prem, spot, iv / 100.0, t)
    h = max(1, int(round(dte * 252 / 365)))
    pop_h = ev_h = None
    n_h = 0
    if hist_c is not None and len(hist_c) > h + 60:
        pop_h, ev_h, n_h = Q.pop_empirical(legs, prem, spot, Q.hday_log_returns(hist_c[-760:], h))
    index = und["kind"] == "I"
    if ml is not None:
        margin = ml * lot * 1.1 if any(l["side"] > 0 for l in legs) else None
    else:
        margin = None
    if margin is None:
        margin = sum(C.short_option_margin(l["right"], spot, l["strike"], lot, index, und.get("atr_pct")) for l in legs if l["side"] < 0)
        margin = max(margin, (ml or 0) * lot)
    fees = 0.0
    for lg in legs:                                   # open and close each leg at its entry price (estimate)
        a, b = ("sell", "buy") if lg["side"] < 0 else ("buy", "sell")
        fees += C.breakdown(a, lot, lg["price"], "options")["total"] + C.breakdown(b, lot, lg["price"], "options")["total"]
    risk_budget = S["capital"] * S["risk_pct"] / 100.0 * PROFILES.get(S["profile"], PROFILES["balanced"])["risk_mult"]
    lots = int(risk_budget // (ml * lot)) if ml and ml > 0 else (1 if mp else 0)
    # expected values are per lot and NET of the round-trip fees (fills already at bid/ask)
    return {"name": name, "label": STRAT_LABEL[name], "legs": legs, "net_premium": round(prem, 2), "credit": prem > 0, "lot": lot,
            "max_profit": None if mp is None else round(mp * lot), "max_loss": None if ml is None else round(ml * lot),
            "breakevens": Q.breakevens(legs, prem, spot), "pop_rn": _r(pop_rn, 3), "ev_rn": None if ev_rn is None else round(ev_rn * lot - fees),
            "pop_hist": _r(pop_h, 3), "ev_hist": None if ev_h is None else round(ev_h * lot - fees),
            "ev_hist_gross": None if ev_h is None else round(ev_h * lot), "n_hist": n_h, "margin": round(margin),
            "fees_round_trip": round(fees), "rom": _r((mp * lot) / margin, 3) if mp and margin else None, "lots": lots,
            "payoff": [[round(float(x), 1), round(float(y) * lot)] for x, y in
                       zip(np.linspace(spot * 0.85, spot * 1.15, 61), Q.pnl_at_expiry(legs, prem, np.linspace(spot * 0.85, spot * 1.15, 61)))],
            "unbounded": ml is None}


def options_strategist(snap: dict, hist: dict[str, np.ndarray], fac: pd.DataFrame, S: dict, mkt: dict) -> dict:
    chains = snap.get("chains") or {}
    vol = snap.get("vol") or {}
    prof = PROFILES.get(S["profile"], PROFILES["balanced"])
    ideas, sells, ivtab = [], [], []
    for und, ch in chains.items():
        s = ch.get("sum") or {}
        rows = ch.get("rows") or []
        spot, dte, iv = s.get("spot"), s.get("dte"), s.get("atm_iv")
        if not (spot and dte is not None and iv and rows and ch.get("lot")):
            continue
        kind = ch.get("kind")
        a = hist.get(und) if kind == "I" else hist.get(und)
        c = a[:, 4] if a is not None else None
        rv20 = float(np.std(np.diff(np.log(c[-21:])), ddof=1) * Q.SQ252) * 100 if c is not None and len(c) > 22 else None
        g = (vol.get(und) or {}).get("garch")
        gt = QL.garch_term_vol(g, max(1.0, dte * 252 / 365)) if g else None
        gv = gt * 100 if gt else None
        ref = gv or rv20
        ratio = iv / ref if ref else None
        if kind == "I":
            view = "bull" if mkt["stance"] == "risk-on" else "bear" if mkt["stance"] == "risk-off" else "neutral"
            atr_pct = None
        else:
            r = fac.loc[und] if (not fac.empty and und in fac.index) else None
            z = float(r["score_daily"]) if r is not None else 0.0
            view = "bull" if z > 0.6 and r is not None and r["trend"] > 0 else "bear" if z < -0.6 and r is not None and r["trend"] < 0 else "neutral"
            atr_pct = r.get("atr_pct") if r is not None else None
        em = s.get("em") or spot * iv / 100 * math.sqrt(max(dte, 0.5) / 365)
        regime = "rich" if ratio and ratio >= 1.15 else "cheap" if ratio and ratio <= 0.9 else "fair"
        ivtab.append({"und": und, "kind": kind, "spot": spot, "exp": ch.get("exp"), "dte": dte, "atm_iv": iv, "rv20": _r(rv20, 1), "garch": _r(gv, 1),
                      "iv_rv": _r(ratio, 2), "regime": regime, "view": view, "pcr": s.get("pcr"), "max_pain": s.get("max_pain"), "em": _r(em),
                      "rr25": s.get("rr25"), "res": s.get("res"), "sup": s.get("sup"), "age": ch.get("age")})
        cands = {("rich", "neutral"): ["iron_condor"] + (["short_strangle"] if prof["naked"] else []),
                 ("rich", "bull"): ["bull_put", "iron_condor"], ("rich", "bear"): ["bear_call", "iron_condor"],
                 ("fair", "neutral"): ["iron_condor"], ("fair", "bull"): ["bull_call", "bull_put"], ("fair", "bear"): ["bear_put", "bear_call"],
                 ("cheap", "neutral"): ["long_straddle"], ("cheap", "bull"): ["bull_call"], ("cheap", "bear"): ["bear_put"]}[(regime, view)]
        und_info = {"spot": spot, "dte": dte, "lot": int(ch["lot"]), "atm_iv": iv, "kind": kind, "atr_pct": atr_pct}
        for nm in cands:
            picks = build_structure(nm, rows, spot, em)
            if not picks:
                continue
            st = price_structure(nm, picks, und_info, c, S)
            if not st:
                continue
            why = [f"ATM IV {iv:.1f}% vs {'GARCH' if gv else '20-day realised'} {ref:.1f}% → IV {regime}" if ref else f"ATM IV {iv:.1f}%",
                   f"view {view}" + (f" (market stance {mkt['stance']})" if kind == "I" else ""),
                   f"{dte:.1f} days to expiry, expected move ±{em:,.0f}"]
            if s.get("pcr") is not None:
                why.append(f"PCR {s['pcr']:.2f}, max pain {s.get('max_pain')}")
            pop = st["pop_hist"] if st["pop_hist"] is not None else st["pop_rn"]
            score = (st["ev_hist"] or 0) / max(1.0, st["margin"] or 1.0)
            if st["ev_hist"] is not None and st["ev_hist"] < 0:
                why.append("negative expected value on the underlying's own history: shown for reference, not recommended")
            ideas.append({"und": und, "kind": kind, "exp": ch.get("exp"), "dte": dte, "spot": spot, "iv_regime": regime, "view": view, "why": why,
                          "score": round(score, 4), "pop": _r(pop, 3), "expiry_day": dte < 1.0, "positive_ev": (st["ev_hist"] or 0) > 0, **st})
        # options to sell: single OTM legs
        for row in rows:
            for right in ("CE", "PE"):
                sd = _side(row, right)
                if not _liquid(sd) or sd[SIDE["delta"]] is None:
                    continue
                dl = abs(sd[SIDE["delta"]])
                k = row[0]
                if not (0.08 <= dl <= 0.30) or (right == "CE" and k <= spot) or (right == "PE" and k >= spot):
                    continue
                bid = sd[SIDE["bid"]]
                kiv = (sd[SIDE["iv"]] or iv) / 100.0
                t = max(dte, 0.05) / 365.0
                p_otm = QL.prob_between(spot, 1e-9, k, t, kiv) if right == "CE" else QL.prob_between(spot, k, spot * 100, t, kiv)
                legs = [{"right": right, "strike": float(k), "side": -1, "units": 1}]
                ph = eh = None
                if c is not None and len(c) > 80:
                    ph, eh, _ = Q.pop_empirical(legs, bid, spot, Q.hday_log_returns(c[-760:], max(1, int(round(dte * 252 / 365)))))
                lot = int(ch["lot"])
                mg = C.short_option_margin(right, spot, k, lot, kind == "I", atr_pct)
                fee = C.breakdown("sell", lot, bid, "options")["total"] + C.breakdown("buy", lot, bid, "options")["total"]
                sells.append({"und": und, "kind": kind, "right": right, "strike": k, "exp": ch.get("exp"), "dte": dte, "bid": bid,
                              "premium": round(bid * lot), "delta": _r(sd[SIDE["delta"]], 3), "iv": sd[SIDE["iv"]], "oi": sd[SIDE["oi"]],
                              "pop_rn": _r(p_otm, 3), "pop_hist": _r(ph, 3), "ev_hist": None if eh is None else round(eh * lot - fee),
                              "fees_round_trip": round(fee),
                              "margin": round(mg), "yield_pct": _r(100 * bid * lot / mg, 2) if mg else None,
                              "ann_pct": _r(100 * bid * lot / mg * 365 / max(dte, 0.5), 1) if mg else None,
                              "dist_em": _r(abs(k - spot) / em, 2) if em else None, "lot": lot})
    ideas.sort(key=lambda x: (-(x["score"] or -1), -(x["pop"] or 0)))
    sells.sort(key=lambda x: -((x["ev_hist"] or -1e9) / max(1, x["margin"] or 1)))
    per: dict[str, int] = defaultdict(int)
    sel = []
    for x in sells:
        if per[x["und"]] < 3:
            sel.append(x)
            per[x["und"]] += 1
    return {"ideas": ideas[:60], "sell": sel[:60], "iv": sorted(ivtab, key=lambda x: (x["kind"] != "I", -(x["iv_rv"] or 0))),
            "note": "POP (risk-neutral) uses the chain's implied vol: the market's own odds, so its expected value is ~0 before costs. "
                    "POP (historical) replays the underlying's de-meaned past moves over the same number of sessions; the gap between "
                    "the two is the volatility risk premium you are paid (or pay). Fills assume you sell at the bid and buy at the ask, and "
                    "every expected value is per lot after round-trip fees (so the market-odds EV is slightly negative). "
                    "Naked short options have large tail risk: spreads cap it."}


# ====================================================================== index analyst
def rsi14(c: np.ndarray, n: int = 14) -> float | None:
    """Wilder RSI of the last close."""
    if len(c) < n * 3:
        return None
    d = np.diff(c[-n * 10:])
    up, dn = np.where(d > 0, d, 0.0), np.where(d < 0, -d, 0.0)
    au, ad = up[:n].mean(), dn[:n].mean()
    for u, v in zip(up[n:], dn[n:]):
        au, ad = (au * (n - 1) + u) / n, (ad * (n - 1) + v) / n
    return 100.0 if ad == 0 else float(100 - 100 / (1 + au / ad))


def index_analyst(snap: dict, hist: dict[str, np.ndarray], mkt: dict, opt: dict) -> list[dict]:
    """Trend, momentum, volatility and option-market read for every F&O index, with a plain action."""
    ivmap = {x["und"]: x for x in opt.get("iv", [])}
    best = {}
    for x in opt.get("ideas", []):
        best.setdefault(x["und"], x)
    out = []
    for und in sorted(INDEX_UNDS):
        a = hist.get(und)
        if a is None or len(a) < 210:
            continue
        c = a[:, 4]
        spot = float((snap.get("unds") or {}).get(und, {}).get("spot") or c[-1])
        s20, s50, s200 = float(np.mean(c[-20:])), float(np.mean(c[-50:])), float(np.mean(c[-200:]))
        r5, r20, r60 = spot / c[-6] - 1, spot / c[-21] - 1, spot / c[-61] - 1
        lr = np.diff(np.log(c[-61:]))
        rv20 = float(np.std(lr[-20:], ddof=1) * Q.SQ252 * 100)
        atr = atr_abs(a)
        rsi = rsi14(np.append(c, spot))
        hi52, lo52 = float(np.max(a[-252:, 2])), float(np.min(a[-252:, 3]))
        score = (1 if spot > s200 else -1) + (0.5 if spot > s50 else -0.5) + (0.5 if s20 > s50 else -0.5) + (0.5 if r20 > 0 else -0.5)
        view = "bullish" if score >= 1.5 else "bearish" if score <= -1.5 else "neutral"
        iv = ivmap.get(und) or {}
        sup, res = iv.get("sup"), iv.get("res")
        why = [f"{'above' if spot > s200 else 'below'} the 200-day average ({100 * (spot / s200 - 1):+.1f}%), "
               f"{'above' if spot > s50 else 'below'} the 50-day ({100 * (spot / s50 - 1):+.1f}%)",
               f"returns 1w {100 * r5:+.1f}%, 1m {100 * r20:+.1f}%, 3m {100 * r60:+.1f}%",
               f"20-day realised vol {rv20:.1f}%" + (f", ATM IV {iv['atm_iv']:.1f}% (IV {iv['regime']})" if iv.get("atm_iv") else "")]
        if rsi is not None:
            why.append(f"RSI(14) {rsi:.0f}" + (" (overbought)" if rsi > 70 else " (oversold)" if rsi < 30 else ""))
        if iv.get("pcr") is not None:
            why.append(f"PCR {iv['pcr']:.2f}; option walls: support {sup}, resistance {res}")
        if view == "bullish":
            action = f"Buy dips toward the 20-day average ({s20:,.0f}); trend fails below the 50-day ({s50:,.0f})"
        elif view == "bearish":
            action = f"Sell rallies toward the 20-day average ({s20:,.0f}); hedge long books; trend repairs above the 50-day ({s50:,.0f})"
        else:
            action = "Range-bound: sell premium between the option walls with defined risk, or wait for a break"
        if rsi is not None and rsi > 75 and view == "bullish":
            action += "; stretched (RSI > 75): avoid chasing"
        if rsi is not None and rsi < 25 and view == "bearish":
            action += "; oversold (RSI < 25): avoid fresh shorts"
        wk = spot * (iv.get("atm_iv") or rv20) / 100 * math.sqrt(5 / 252)
        b = best.get(und)
        out.append({"und": und, "spot": _r(spot), "chg": (snap.get("unds") or {}).get(und, {}).get("chg"), "view": view, "score": score,
                    "sma20": _r(s20), "sma50": _r(s50), "sma200": _r(s200), "r5": _r(100 * r5), "r20": _r(100 * r20), "r60": _r(100 * r60),
                    "rv20": _r(rv20, 1), "atm_iv": iv.get("atm_iv"), "iv_regime": iv.get("regime"), "rsi": _r(rsi, 0),
                    "atr": _r(atr), "hi52": _r(hi52), "lo52": _r(lo52), "from_hi52": _r(100 * (spot / hi52 - 1)),
                    "week_range": [round(spot - wk), round(spot + wk)], "sup": sup, "res": res, "pcr": iv.get("pcr"),
                    "max_pain": iv.get("max_pain"), "action": action, "why": why,
                    "option_idea": {"label": b["label"], "pop": b["pop"], "max_loss": b["max_loss"], "max_profit": b["max_profit"]} if b else None,
                    "stance": mkt["stance"]})
    return out


# ====================================================================== risk manager
def risk_manager(snap: dict, hist: dict[str, np.ndarray], S: dict, mkt: dict, eq: dict, fut: dict, opt: dict) -> dict:
    cap = S["capital"]
    prof = PROFILES.get(S["profile"], PROFILES["balanced"])
    risk_pct = S["risk_pct"] * prof["risk_mult"]
    vix = mkt.get("vix")
    vix_mult = 0.5 if vix and vix > 22 else 0.75 if vix and vix > 18 else 1.0
    gross_cap = mkt["exposure_pct"]
    rules = [f"Risk at most {risk_pct * vix_mult:.2f}% of capital (₹{cap * risk_pct * vix_mult / 100:,.0f}) per idea"
             + (" (halved: VIX is high)" if vix_mult < 1 else ""),
             f"Keep gross equity exposure under {gross_cap}% of capital in a {mkt['stance']} market",
             f"At most {S['max_positions']} open ideas and {S['max_pos_pct']:.0f}% of capital in one name",
             "Place the stop when you enter; never widen it, never average down a loser",
             "Daily loss limit: stop opening trades after losing 2% of capital in a day",
             "Prefer defined-risk option spreads to naked short options"]
    picks = eq.get("buy", [])[: int(S["max_positions"])]
    port = []
    tot_val = 0.0
    for p in picks:
        b = p.get("beta")
        port.append({"sym": p["sym"], "industry": p.get("industry"), "value": p["notional"], "risk": p["risk_inr"],
                     "beta": float(b) if b is not None and np.isfinite(b) else 1.0})
        tot_val += p["notional"]
    scale = min(1.0, (gross_cap / 100 * cap) / tot_val) if tot_val > 0 else 1.0
    sectors = defaultdict(float)
    for x in port:
        sectors[x["industry"] or "?"] += x["value"] * scale
    sec = sorted(([k, v, 100 * v / cap] for k, v in sectors.items()), key=lambda r: -r[1])
    for k, v, p in sec:
        if p > 25:
            names = [x["sym"] for x in port if (x["industry"] or "?") == k]
            rules.append(f"Sector cap: {k} would be {p:.0f}% of capital ({', '.join(names)}); keep one sector under 25%: "
                         f"take the best one or two names only")
    beta_val = sum(x["value"] * scale * (x["beta"] or 1.0) for x in port)
    nf = (snap.get("futs") or {}).get("NIFTY") or {}
    hedge = None
    if nf.get("last") and nf.get("lot") and beta_val > 0:
        lot_val = nf["last"] * nf["lot"]
        target = mkt["hedge_ratio"]
        lots = beta_val * target / lot_val
        hedge = {"instrument": f"NIFTY futures {nf.get('exp')}", "lots": round(lots, 2), "lots_int": int(round(lots)), "lot_value": round(lot_val),
                 "beta_exposure": round(beta_val), "ratio": target,
                 "why": f"basket beta exposure ₹{beta_val:,.0f}; {mkt['stance']} market → hedge {100 * target:.0f}% with short NIFTY futures"}
    # basket VaR (historical, 1 day)
    var = es = None
    rets = []
    for x in port:
        a = hist.get(x["sym"])
        if a is not None and len(a) > 260:
            c = a[-251:, 4]
            rets.append((x["value"] * scale, np.diff(np.log(c))))
    if rets:
        n = min(len(r) for _, r in rets)
        pnl = sum(v * r[-n:] for v, r in rets)
        var, es = Q.var_es_hist(pnl, 0.99)
    book = snap.get("book") or {}
    book_notes = []
    if book.get("nav"):
        bv = book.get("var") or {}
        if bv.get("var99") and bv["var99"] > 0.02 * book["nav"]:
            book_notes.append(f"Master AI book 1-day 99% VaR ₹{bv['var99']:,.0f} is above 2% of NAV: trim gross or add hedges")
        g = book.get("greeks") or {}
        if g.get("delta_inr") and abs(g["delta_inr"]) * 100 > 0.5 * book["nav"]:
            book_notes.append(f"Master AI book delta ₹{g['delta_inr']:,.0f} per 1% move: the book behaves like ~₹{100 * g['delta_inr']:,.0f} of index")
        for t in book.get("trades", [])[:80]:
            if t.get("r") is not None and t["r"] < -0.75:
                book_notes.append(f"{t.get('sym')} ({t.get('agent')}) is at {t['r']:+.2f} R: near its stop")
    opt_risk = [o for o in (opt.get("ideas") or [])[:20] if o.get("unbounded")]
    if opt_risk:
        rules.append(f"{len(opt_risk)} option idea(s) are naked shorts (unbounded loss): size them by margin, not by premium")
    return {"capital": cap, "risk_pct": risk_pct * vix_mult, "risk_inr": cap * risk_pct * vix_mult / 100, "gross_cap_pct": gross_cap,
            "vix_mult": vix_mult, "rules": rules, "basket": {"n": len(port), "value": round(tot_val * scale), "scale": round(scale, 3),
            "sectors": [[k, round(v), round(p, 1)] for k, v, p in sec], "beta_value": round(beta_val),
            "var_99": None if var is None else round(var), "es_99": None if es is None else round(es)},
            "hedge": hedge, "book": {"nav": book.get("nav"), "var": book.get("var"), "greeks": book.get("greeks"), "notes": book_notes,
                                     "stress": book.get("stress")},
            "sizing_table": [{"risk_pct": r, "risk_inr": round(cap * r / 100)} for r in (0.25, 0.5, 1.0, 1.5, 2.0)]}


# ====================================================================== CIO
TOP_SLOTS = {"stock": 6, "future": 3, "option": 3}
BASIS = {"stock": "calibrated: R of this score decile in the 3-year replay of the rule",
         "future": "calibrated: R of this score decile in the 3-year replay of the rule",
         "option": "replay of the underlying's own past moves (not a test of the selection rule)"}


def pick_top(cands: list[dict], n: int = 12) -> list[dict]:
    """Headline list. Expected R is not comparable across asset classes (stock/futures R comes from a calibrated replay of the
    rule, option R from replaying the underlying's moves), so each class gets its own slots, best first; empty slots go to the
    next-best ideas of any class. Output keeps class blocks in the order stocks, futures, options."""
    key = lambda t: (-(t["exp_r"] or -9), -(t.get("score") or 0.0))
    by: dict[str, list[dict]] = defaultdict(list)
    for t in cands:
        by[t["kind"]].append(t)
    for v in by.values():
        v.sort(key=key)
    chosen = {k: v[:TOP_SLOTS.get(k, 0)] for k, v in by.items()}
    spare = n - sum(len(v) for v in chosen.values())
    rest = sorted((t for k, v in by.items() for t in v[TOP_SLOTS.get(k, 0):]), key=key)
    for t in rest[:max(0, spare)]:
        chosen[t["kind"]].append(t)
    out = []
    for k in ("stock", "future", "option"):
        for t in chosen.get(k, []):
            out.append({**t, "basis": BASIS[k]})
    return out[:n]


def cio(mkt: dict, eq: dict, fut: dict, opt: dict, news: dict, risk: dict, cal: dict | None, S: dict) -> dict:
    top = []
    per_ind: dict[str, int] = defaultdict(int)
    for x in eq.get("buy", [])[:30]:
        if x.get("exp_r") is not None and x["exp_r"] > 0 and x.get("qty"):
            ind = x.get("industry") or "?"
            if per_ind[ind] >= 2:                  # diversify the headline list: at most two ideas per sector
                continue
            per_ind[ind] += 1
            top.append({"kind": "stock", "label": f"BUY {x['sym']}", "sym": x["sym"], "side": "BUY", "p": x["p_success"], "p_base": x["p_base"],
                        "exp_r": x["exp_r"], "score": x.get("score") or 0.0, "industry": ind,
                        "detail": f"entry {x['entry']} · stop {x['stop']} · target {x['target']} · qty {x['qty']}", "why": x["why"][:2]})
    for x in fut.get("stocks", [])[:15]:
        if x.get("exp_r") is not None and x["exp_r"] > 0 and x.get("lots"):
            top.append({"kind": "future", "label": f"{x['side']} {x['und']} FUT", "sym": x["und"], "side": x["side"], "p": x["p_success"],
                        "p_base": x["p_base"], "exp_r": x["exp_r"], "detail": f"{x['lots']} lot(s) · stop {x['stop']} · target {x['target']} · margin ₹{x['margin']:,}",
                        "why": x["why"][:2]})
    for x in opt.get("ideas", [])[:20]:
        if x.get("ev_hist") is not None and x.get("max_loss") and x["ev_hist"] > 0 and x.get("lots"):
            er = x["ev_hist"] / x["max_loss"]
            top.append({"kind": "option", "label": f"{x['label']} · {x['und']}", "sym": x["und"], "side": x["name"], "p": x["pop"],
                        "p_base": x["pop_rn"], "exp_r": round(er, 3),
                        "detail": f"{'credit' if x['credit'] else 'debit'} ₹{abs(x['net_premium']):,.1f}/unit · max loss ₹{x['max_loss']:,} · POP {100 * (x['pop'] or 0):.0f}%",
                        "why": x["why"][:2]})
    top = pick_top(top)
    edge_note = None
    if cal and cal.get("ok"):
        d10 = cal["long"]["deciles"][9]
        base = cal["long"]["base"]["profit"]
        if d10["profit"] is not None and base is not None:
            edge_note = (f"Historically the top-decile BUY rule ended in profit after costs {100 * d10['profit']:.1f}% of the time "
                         f"(95% CI {100 * d10['profit_lo']:.1f}-{100 * d10['profit_hi']:.1f}%) vs {100 * base:.1f}% for all stocks: "
                         + ("a measurable edge" if d10["profit_lo"] > base else "within noise of no edge") + f". Average result {d10['avg_r']:+.2f} R after costs "
                         f"vs {cal['long']['base']['avg_r']:+.2f} R for all stocks. The test uses today's stock list (survivorship bias flatters "
                         "momentum), so the true edge is smaller: size small.")
    room = [
        {"agent": "Market strategist", "icon": "🧭", "title": f"Stance: {mkt['stance'].upper()}", "text": "; ".join(mkt["why"][:4]),
         "conf": min(1.0, abs(mkt["score"]) / 2.5)},
        {"agent": "Equity analyst", "icon": "📈", "title": f"{len(eq.get('buy', []))} buy / {len(eq.get('sell', []))} sell candidates from {eq.get('universe', 0)} stocks",
         "text": ", ".join(x["sym"] for x in eq.get("buy", [])[:6]) or "no stock passes the trend + score filter", "conf": 0.5},
        {"agent": "Futures desk", "icon": "📊", "title": f"{len(fut.get('stocks', []))} stock-futures ideas",
         "text": ", ".join(f"{x['side']} {x['und']}" for x in fut.get("stocks", [])[:6]) or "no futures setup with OI confirmation", "conf": 0.5},
        {"agent": "Options strategist", "icon": "🧮", "title": f"{len(opt.get('ideas', []))} structures on {len(opt.get('iv', []))} chains",
         "text": "; ".join(f"{x['und']} IV {x['regime']} ({x['iv_rv'] or '—'}x)" for x in opt.get("iv", [])[:5]), "conf": 0.5},
        {"agent": "News analyst", "icon": "📰", "title": f"{news.get('count', 0)} headlines in 72 h",
         "text": "; ".join(f"{x['sym']} {x['read']}" for x in news.get("stocks", [])[:4]) or "no mapped company news", "conf": 0.4},
        {"agent": "Risk manager", "icon": "🛡", "title": f"Risk {risk['risk_pct']:.2f}% per idea · gross ≤ {risk['gross_cap_pct']}%",
         "text": (risk["hedge"]["why"] if risk.get("hedge") else "no hedge needed") + ("; " + "; ".join(risk["book"]["notes"][:2]) if risk["book"]["notes"] else ""),
         "conf": 0.7},
    ]
    alloc = {"risk-on": {"stocks": 60, "futures": 15, "options": 10, "cash": 15},
             "neutral": {"stocks": 40, "futures": 10, "options": 15, "cash": 35},
             "risk-off": {"stocks": 20, "futures": 5, "options": 15, "cash": 60}}[mkt["stance"]]
    return {"stance": mkt["stance"], "top": top, "room": room, "allocation": alloc, "edge_note": edge_note,
            "summary": f"{mkt['stance'].capitalize()} market (score {mkt['score']:+.1f}). Suggested split: "
                       + ", ".join(f"{k} {v}%" for k, v in alloc.items()) + "."}
