#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
MASTER AI - Colab Pro+ trainer for the COLAB_NN agent (Tangirala Terminal paper fund)          v1.1  2026-12-16
=================================================================================================================

HOW TO RUN
  1. In the terminal: Master AI > Models & Colab. Either export writes to
        MyDrive/antigravity_workspace/nexus_masterai/data/ and copies this file to nexus_masterai/
       - "Export training data to Drive"       -> daily.npz + meta.json (F&O stocks, ~4 years) + lab_rows.json
       - "Long export: all stocks since 2010"  -> daily_long.npz + meta_long.json (every board stock, ~16 years)
  2. On Colab: Runtime > Change runtime type > GPU (A100 or T4), High-RAM for the long data. Then in one cell:
        from google.colab import drive; drive.mount('/content/drive')
        !pip -q install lightgbm xgboost yfinance scikit-learn
        !python "/content/drive/MyDrive/antigravity_workspace/nexus_masterai/MASTER_AI_Colab.py"
     Settings by environment variable:
        MASTER_AI_DATA       auto (long file if present, else short) | long | short
        MASTER_AI_GBM        auto (XGBoost on the GPU when there is one, else LightGBM) | xgboost | lightgbm
        MASTER_AI_MAX_STOCKS 0 = all; e.g. 40 for a quick smoke test (F&O names first)
        MASTER_AI_MIN_VALUE_CR  liquidity floor, Rs crore of median daily traded value (default 5)
        MASTER_AI_ADJUST     yahoo (default, long data) | none
        MASTER_AI_DIR, MASTER_AI_H (horizon, sessions), MASTER_AI_EPOCHS
  3. It writes  nexus_masterai/signals/signals_latest.json  (+ a report). The terminal reads it within 10 minutes.
     The COLAB_NN agent trades it only while the file is under 4 days old AND the out-of-sample AUC written here
     is at least 0.52; even then the CIO sizes it on its own track record, and it is paper only.

WHAT IT DOES
  - Long data only: Dhan's daily candles are exchange-grade but NOT adjusted for splits, bonuses or dividends. Each
    stock is scaled by the factor Yahoo's total-return close implies (5-session rolling median, so one bad Yahoo day
    cannot move it), one-day spikes where the two sources disagree are repaired from the source that does not spike,
    and traded value is kept (volume = value / adjusted close). Stocks Yahoo does not have are dropped, not guessed.
    Yahoo data is cached on Drive (cache/yahoo_tr.npz) and reused while it reaches the export's last session.
  - Liquidity: a stock-day is used only when the 60-session median traded value is at least MIN_VALUE_CR crore.
  - Point-in-time features at each session's close (~40: returns 1..250d, 12-1 momentum, volatility, ATR, RSI,
    52-week distance, moving averages, volume, gap, rolling beta and residual momentum, NIFTY / India VIX state,
    cross-sectional ranks).
  - Label: the stock is up more than a 0.3% cost hurdle from the NEXT session's close to H sessions later (the agent
    can only buy the day after the file is written, so the first day is skipped).
  - Walk-forward, expanding window, purged so no training label overlaps a test day. Short data: 126-session test
    blocks; long data: 1000 sessions before the first test and 252-session (one year) blocks.
  - Two models: a gradient-boosted tree model (XGBoost on the GPU, or LightGBM) and a temporal CNN (60-session
    sequences + the tabular features, PyTorch, GPU), averaged. Both stop early on a purged validation slice at the
    end of each training window (the CNN after 3 epochs without improvement).
  - Honest scoring: pooled AUC AND the mean within-day AUC (pure stock picking, market direction removed). The number
    the terminal gates on is the SMALLER of the two. Also IC, decile spreads, excess return over NIFTY, payoff.
  - Final models retrained on every labelled day, scored on the last session -> signals_latest.json (liquid names).
  - If lab_rows.json exists: a gradient-boosted meta-label model vs logistic regression on the terminal's backtest
    trades (report only; the terminal keeps its own gated logistic model).

READ BEFORE TRUSTING IT
  - Survivorship bias. The short data is TODAY's F&O list; the long data is TODAY's ~925 listed stocks carried back to
    2010, which is worse: names that were delisted, merged or went bust are missing, and the survivors' past looks
    better than the market did. A good long-data AUC can partly be this bias.
  - Yahoo's adjustment is itself imperfect (missed or doubled splits do happen); single-day moves over 40% after
    adjustment are counted in the report so they can be checked.
  - AUC 0.52-0.55 is typical of real but weak equity signals and is easily noise. Prior research in this project
    (several pipelines, point-in-time data) found no robust daily-horizon edge.
  - Pooled AUC mixes stock picking with market timing (beta); that is why the gate uses the within-day AUC too.
  - Nothing here places orders. The terminal's Master AI is a paper fund.
"""
from __future__ import annotations

import json
import math
import os
import sys
import time
import warnings
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd

warnings.filterwarnings("ignore", category=RuntimeWarning)
warnings.filterwarnings("ignore", category=FutureWarning)

CONFIG = {
    "DIR": os.environ.get("MASTER_AI_DIR", "/content/drive/MyDrive/antigravity_workspace/nexus_masterai"),
    "DATA": os.environ.get("MASTER_AI_DATA", "auto"),  # auto | long | short
    "H": int(os.environ.get("MASTER_AI_H", "5")),      # holding horizon in sessions
    "SKIP": 1,                                         # sessions between the signal and the entry
    "HURDLE": 0.003,                                   # label = forward return above this (round-trip CNC costs ~0.25%)
    "COST": 0.0025,                                    # round-trip cost used for payoff / spreads
    "MIN_TRAIN": 500,                                  # sessions before the first test block (short data)
    "TEST_BLOCK": 126,
    "LONG_MIN_TRAIN": 1000,                            # long data (more than 2000 sessions): ~4 years, then
    "LONG_TEST_BLOCK": 252,                            # one-year test blocks
    "SEQ": 60,                                         # CNN look-back (sessions)
    "CNN_EPOCHS": int(os.environ.get("MASTER_AI_EPOCHS", "10")),
    "CNN_PATIENCE": 3,
    "GBM": os.environ.get("MASTER_AI_GBM", "auto"),    # auto | xgboost | lightgbm
    "MIN_VALUE_CR": float(os.environ.get("MASTER_AI_MIN_VALUE_CR", "5")),   # liquidity floor (Rs crore / day, median 60d)
    "MAX_STOCKS": int(os.environ.get("MASTER_AI_MAX_STOCKS", "0")),          # 0 = all
    "ADJUST": os.environ.get("MASTER_AI_ADJUST", "yahoo"),                    # long data: yahoo | none
    "SEED": 7,
    "SELFTEST": os.environ.get("MASTER_AI_SELFTEST") == "1",
}
MIN_HISTORY = 300                                      # sessions a stock needs to be used


def log(msg: str) -> None:
    print(f"[{datetime.now().strftime('%H:%M:%S')}] {msg}", flush=True)


# ================================================================== data
def load_npz(path: Path) -> dict[str, np.ndarray]:
    """The terminal's npz format: a JSON key list + a0..aN arrays [t, o, h, l, c, v] (t = UTC midnight, seconds)."""
    with np.load(path, allow_pickle=False) as z:
        keys = json.loads(str(z["keys"]))
        return {k: np.asarray(z[f"a{i}"], dtype=float) for i, k in enumerate(keys)}


def synthetic(n_stocks: int = 60, n_days: int = 900, seed: int = 3) -> tuple[dict, dict]:
    """Self-test data: random walks with a small planted momentum effect, so the pipeline has something to find."""
    rng = np.random.default_rng(seed)
    k = float(os.environ.get("MASTER_AI_SELFTEST_K", "0.04"))      # planted effect size
    t0 = int(datetime(2023, 1, 2, tzinfo=timezone.utc).timestamp())
    t = t0 + 86400 * np.arange(n_days)
    mkt = rng.normal(0.0004, 0.01, n_days)
    arrs, meta = {}, {}
    for name, r in (("NIFTY", mkt), ("INDIAVIX", rng.normal(0, 0.03, n_days))):
        c = (14 if name == "INDIAVIX" else 20000) * np.exp(np.cumsum(r))
        arrs[name] = np.column_stack([t, c, c * 1.005, c * 0.995, c, np.full(n_days, 1e6)])
        meta[name] = {"kind": "I"}
    for i in range(n_stocks):
        beta = rng.uniform(0.6, 1.4)
        e = rng.normal(0, 0.018, n_days)
        r = beta * mkt + e
        for d in range(25, n_days):                    # planted: 20-day momentum predicts the next 5 days a little
            r[d] += k * r[d - 25:d - 5].mean()
        c = 500 * np.exp(np.cumsum(r))
        o = c * (1 + rng.normal(0, 0.003, n_days))
        hi, lo = np.maximum(o, c) * (1 + abs(rng.normal(0, 0.006, n_days))), np.minimum(o, c) * (1 - abs(rng.normal(0, 0.006, n_days)))
        start = 0 if i % 7 else 200                     # some late listings
        arrs[f"STK{i}"] = np.column_stack([t, o, hi, lo, c, rng.lognormal(12, 0.5, n_days)])[start:]
        meta[f"STK{i}"] = {"kind": "S", "industry": f"IND{i % 6}"}
    return arrs, meta


def pick_data(base: Path, mode: str) -> tuple[str, Path, Path] | None:
    """Which export to train on: the long one (all stocks since 2010) when present and allowed, else the short one."""
    d = base / "data"
    long_ok = (d / "daily_long.npz").exists() and (d / "meta_long.json").exists()
    if mode == "long" or (mode == "auto" and long_ok):
        return ("long", d / "daily_long.npz", d / "meta_long.json") if long_ok else None
    short_ok = (d / "daily.npz").exists() and (d / "meta.json").exists()
    return ("short", d / "daily.npz", d / "meta.json") if short_ok else None


def subsample(arrs: dict, meta: dict, n: int) -> tuple[dict, dict]:
    """Smoke tests: keep the indices and n stocks (F&O first, then the longest histories), deterministically."""
    stocks = [k for k, m in meta.items() if m.get("kind") == "S" and k in arrs]
    stocks.sort(key=lambda k: (not meta[k].get("fno"), -len(arrs[k]), k))
    keep = set(stocks[:n]) | {k for k, m in meta.items() if m.get("kind") != "S"}
    return {k: v for k, v in arrs.items() if k in keep}, {k: v for k, v in meta.items() if k in keep}


def _yahoo_cache_read(cache: Path) -> dict[str, pd.DataFrame]:
    with np.load(cache, allow_pickle=False) as z:
        names = json.loads(str(z["syms"]))
        idx = pd.to_datetime(z["t"].astype(np.int64), unit="s")
        A = np.asarray(z["ohlc"], dtype=float)                                       # [S, T, 4]
    out = {}
    for i, s in enumerate(names):
        df = pd.DataFrame(A[i], index=idx, columns=["open", "high", "low", "close"]).dropna(subset=["close"])
        if len(df):
            out[s] = df
    return out


def _yahoo_cache_write(cache: Path, got: dict[str, pd.DataFrame]) -> None:
    names = sorted(got)
    idx = pd.DatetimeIndex(sorted(set().union(*(got[s].index for s in names))))
    A = np.full((len(names), len(idx), 4), np.nan, dtype=np.float32)
    for i, s in enumerate(names):
        A[i] = got[s].reindex(idx)[["open", "high", "low", "close"]].to_numpy(dtype=np.float32)
    t = ((idx - pd.Timestamp("1970-01-01")) // pd.Timedelta(seconds=1)).to_numpy(dtype=np.int64)
    cache.parent.mkdir(parents=True, exist_ok=True)
    tmp = cache.with_name(cache.stem + "_tmp.npz")
    np.savez_compressed(tmp, syms=json.dumps(names), t=t, ohlc=A)
    tmp.replace(cache)


def yahoo_ohlc(syms: list[str], start: str, cache: Path | None, until: pd.Timestamp | None = None) -> dict[str, pd.DataFrame]:
    """Yahoo total-return OHLC (auto_adjust: splits, bonuses AND dividends) for SYM.NS, in batches, cached on Drive.
    The cache is used only if it reaches `until` (the export's last session): a stale cache would drop new sessions."""
    got: dict[str, pd.DataFrame] = {}
    if cache is not None and cache.exists():
        try:
            c = _yahoo_cache_read(cache)
            last = max((df.index[-1] for df in c.values()), default=None)
            first = min((df.index[0] for df in c.values()), default=None)
            fresh = last is not None and (until is None or last >= until) and first <= pd.Timestamp(start) + pd.Timedelta(days=30)
            if fresh:
                want = set(syms)
                got = {s: df for s, df in c.items() if s in want}
                log(f"Yahoo cache: {len(got)} of {len(syms)} stocks from {cache} (to {last.date()})")
            else:
                log(f"Yahoo cache ends {None if last is None else last.date()}, export ends "
                    f"{None if until is None else until.date()}: refetching")
        except Exception as exc:
            log(f"Yahoo cache unreadable ({type(exc).__name__}); refetching")
            got = {}
    need = [s for s in syms if s not in got]
    if not need:
        return got
    try:
        import yfinance as yf                                                        # type: ignore
    except ImportError:
        log("yfinance is not installed: pip install yfinance")
        return got
    log(f"Yahoo: fetching {len(need)} stocks since {start} (batches of 50)")
    fetched = 0
    for attempt in range(2):                                                         # second pass retries the misses
        todo = [s for s in need if s not in got]
        for i in range(0, len(todo), 50):
            chunk = todo[i:i + 50]
            tick = [f"{s}.NS" for s in chunk]
            df = None
            for k in range(3):
                try:
                    df = yf.download(tick, start=start, auto_adjust=True, progress=False, threads=True, group_by="ticker")
                    break
                except Exception as exc:
                    log(f"  yahoo batch {i // 50 + 1}: {type(exc).__name__}: {str(exc)[:80]} (retry {k + 1}/3)")
                    time.sleep(5 * (k + 1))
            if df is None or not len(df):
                continue
            for s, tk in zip(chunk, tick):
                try:
                    sub = df[tk] if isinstance(df.columns, pd.MultiIndex) else df
                except KeyError:
                    continue
                sub = sub.rename(columns=lambda c: str(c).lower())
                if not {"open", "high", "low", "close"} <= set(sub.columns):
                    continue
                sub = sub[["open", "high", "low", "close"]].astype(float).dropna(subset=["close"])
                if len(sub) < 20:
                    continue
                ix = pd.DatetimeIndex(sub.index)
                sub.index = (ix.tz_localize(None) if ix.tz is not None else ix).normalize()
                got[s] = sub[~sub.index.duplicated(keep="last")].sort_index()
                fetched += 1
            time.sleep(1.0)
        if attempt == 0 and any(s not in got for s in need):
            time.sleep(10)
    log(f"Yahoo: {fetched} fetched now, {sum(1 for s in syms if s not in got)} still missing")
    if cache is not None and fetched:
        try:
            _yahoo_cache_write(cache, got)
        except Exception as exc:
            log(f"Yahoo cache not written ({type(exc).__name__}: {exc})")
    return got


def total_return_adjust(a: np.ndarray, yh: pd.DataFrame | None) -> tuple[np.ndarray | None, dict]:
    """Dhan rows [t, o, h, l, c, v] (unadjusted) -> total-return adjusted rows, using Yahoo's adjusted close as the
    reference (same method as NEXUS_INDIA_ENGINE_Colab.total_return_adjust). Sessions without a Yahoo factor are
    dropped rather than guessed; traded value is kept."""
    if yh is None or not len(yh):
        return None, {"status": "no yahoo series"}
    idx = pd.to_datetime(a[:, 0].astype(np.int64), unit="s")
    dh = pd.DataFrame(a[:, :6], index=idx, columns=["t", "open", "high", "low", "close", "volume"])
    dh = dh[~dh.index.duplicated(keep="last")]
    dh["value"] = dh["close"] * dh["volume"]
    raw = (yh["close"].reindex(dh.index) / dh["close"].where(dh["close"] > 0)).replace([np.inf, -np.inf], np.nan)
    f = raw.rolling(5, center=True, min_periods=1).median().ffill(limit=3)
    ok = f.notna() & raw.ffill(limit=3).notna()            # only where Yahoo has started (no stretched factors)
    out = dh[ok].copy()
    for c in ("open", "high", "low", "close"):
        out[c] = out[c] * f[ok]
    # Two-source consensus: where the two disagree by more than 2% on a day, the source whose price spikes away from
    # both neighbours is wrong for that day.
    yr = yh.reindex(out.index)
    la, ly = np.log(out["close"]), np.log(yr["close"])
    dis = (la.diff() - ly.diff()).abs() > 0.02
    spike_a = (la - (la.shift(1) + la.shift(-1)) / 2).abs()
    spike_y = (ly - (ly.shift(1) + ly.shift(-1)) / 2).abs()
    bad = (dis | dis.shift(-1, fill_value=False)) & (spike_a > spike_y + 0.02) & yr["close"].notna()
    for c in ("open", "high", "low", "close"):
        out.loc[bad, c] = yr.loc[bad, c]
    out["volume"] = out["value"] / out["close"]
    rd = np.log(out["close"]).diff()
    ry = np.log(yr["close"]).diff()
    both = rd.notna() & ry.notna()
    stats = {"status": "adjusted", "sessions": int(ok.sum()), "dropped_no_factor": int((~ok).sum()),
             "return_corr": float(np.corrcoef(rd[both], ry[both])[0, 1]) if both.sum() > 50 else None,
             "repaired_from_yahoo": int(bad.sum()), "jumps_over_40pct": int((rd.abs() > math.log(1.4)).sum())}
    rows = out[["t", "open", "high", "low", "close", "volume"]].to_numpy(dtype=float)
    return rows, stats


def adjust_all(arrs: dict, meta: dict, cache: Path | None) -> tuple[dict, dict, dict] | None:
    stocks = sorted(k for k, m in meta.items() if m.get("kind") == "S" and k in arrs and len(arrs[k]))
    t0 = min(int(arrs[k][0, 0]) for k in stocks)
    start = (datetime.fromtimestamp(t0, timezone.utc).date() - timedelta(days=10)).isoformat()
    until = pd.Timestamp(datetime.fromtimestamp(int(arrs["NIFTY"][-1, 0]), timezone.utc).date()) if "NIFTY" in arrs else None
    yh = yahoo_ohlc(stocks, start, cache, until)
    if len(yh) < 0.5 * len(stocks):
        log(f"Yahoo returned only {len(yh)} of {len(stocks)} stocks; it is probably rate-limiting. Re-run in a few "
            "minutes (what was fetched is cached), or set MASTER_AI_ADJUST=none to train on unadjusted prices "
            "(not recommended: every split then looks like a crash).")
        return None
    out = {k: v for k, v in arrs.items() if meta.get(k, {}).get("kind") != "S"}
    m2 = {k: v for k, v in meta.items() if v.get("kind") != "S"}
    summ = {"stocks_in": len(stocks), "no_yahoo": [], "too_short": 0, "repaired_days": 0, "dropped_sessions": 0,
            "jumps_over_40pct": 0, "low_corr": []}
    for s in stocks:
        rows, st = total_return_adjust(arrs[s], yh.get(s))
        if rows is None:
            summ["no_yahoo"].append(s)
            continue
        summ["repaired_days"] += st["repaired_from_yahoo"]
        summ["dropped_sessions"] += st["dropped_no_factor"]
        summ["jumps_over_40pct"] += st["jumps_over_40pct"]
        if st["return_corr"] is not None and st["return_corr"] < 0.9:
            summ["low_corr"].append(s)
        if len(rows) < MIN_HISTORY:
            summ["too_short"] += 1
            continue
        out[s] = rows
        m2[s] = {**meta[s], "adjust": st}
    summ["stocks_out"] = sum(1 for m in m2.values() if m.get("kind") == "S")
    log(f"adjusted {summ['stocks_out']} of {len(stocks)} stocks to total return (no Yahoo series: "
        f"{len(summ['no_yahoo'])}, too short: {summ['too_short']}); {summ['repaired_days']} Dhan days repaired from "
        f"Yahoo, {summ['dropped_sessions']} sessions without a factor dropped, {summ['jumps_over_40pct']} one-day moves "
        f"over 40% left (real crashes or a bad split adjustment), {len(summ['low_corr'])} stocks with Dhan/Yahoo return "
        "correlation under 0.9")
    summ["no_yahoo"] = summ["no_yahoo"][:200]
    summ["low_corr"] = summ["low_corr"][:200]
    return out, m2, summ


def build_panel(arrs: dict, meta: dict, min_value_cr: float = 0.0) -> dict:
    nifty = arrs["NIFTY"]
    cal = pd.Index(nifty[:, 0].astype(np.int64), name="t")
    syms = sorted(k for k, m in meta.items() if m.get("kind") == "S" and k in arrs and len(arrs[k]) >= MIN_HISTORY)

    def series(a: np.ndarray, col: int) -> pd.Series:
        t = a[:, 0].astype(np.int64)
        keep = ~pd.Index(t).duplicated(keep="last")
        return pd.Series(a[keep, col], index=t[keep])

    P = {}
    for name, col in (("O", 1), ("H", 2), ("L", 3), ("C", 4), ("V", 5)):
        P[name] = pd.DataFrame({s: series(arrs[s], col) for s in syms}).reindex(cal).astype(float)
    P["C"] = P["C"].where(P["C"] > 0)
    # Traded value is the same before and after adjustment (volume = value / adjusted close).
    med_value = (P["C"] * P["V"]).rolling(60, min_periods=40).median()
    P["liquid"] = med_value >= min_value_cr * 1e7 if min_value_cr > 0 else P["C"].notna()
    P["mkt"] = series(nifty, 4).reindex(cal)
    P["vix"] = series(arrs["INDIAVIX"], 4).reindex(cal).ffill() if "INDIAVIX" in arrs else pd.Series(np.nan, index=cal)
    P["cal"], P["syms"] = cal, syms
    return P


# ================================================================== features and labels
def features(P: dict) -> dict[str, pd.DataFrame]:
    C, O, H, L, V = P["C"], P["O"], P["H"], P["L"], P["V"]
    lr = np.log(C).diff()
    m = np.log(P["mkt"]).diff()
    F: dict[str, pd.DataFrame] = {}
    for n in (1, 5, 10, 20, 60, 120, 250):
        F[f"r{n}"] = np.log(C / C.shift(n))
    F["mom_12_1"] = F["r250"] - F["r20"]
    F["vol20"] = lr.rolling(20, min_periods=15).std()
    F["vol60"] = lr.rolling(60, min_periods=40).std()
    F["vol_ratio"] = F["vol20"] / F["vol60"]
    pc = C.shift()
    tr = np.maximum(np.maximum(H - L, (H - pc).abs()), (L - pc).abs())
    F["atr14"] = tr.rolling(14, min_periods=10).mean() / C
    d = C.diff()
    up = d.clip(lower=0).ewm(alpha=1 / 14, min_periods=14).mean()
    dn = (-d).clip(lower=0).ewm(alpha=1 / 14, min_periods=14).mean()
    F["rsi14"] = 100 - 100 / (1 + up / dn)
    F["dist_hi250"] = C / H.rolling(250, min_periods=120).max() - 1
    F["dist_lo250"] = C / L.rolling(250, min_periods=120).min() - 1
    for n in (20, 50, 200):
        F[f"sma{n}"] = C / C.rolling(n, min_periods=int(0.8 * n)).mean() - 1
    F["volz20"] = np.log(V / V.rolling(20, min_periods=10).mean()).replace([np.inf, -np.inf], np.nan)
    F["gap"] = O / pc - 1
    F["range"] = (H - L) / C
    mx, mm = lr.rolling(60, min_periods=40).mean(), m.rolling(60, min_periods=40).mean()
    cxy = lr.mul(m, axis=0).rolling(60, min_periods=40).mean() - mx.mul(mm, axis=0)
    F["beta60"] = cxy.div(m.rolling(60, min_periods=40).var(ddof=0), axis=0)
    m20 = np.log(P["mkt"] / P["mkt"].shift(20))
    F["resid_r20"] = F["r20"] - F["beta60"].mul(m20, axis=0)
    ones = pd.DataFrame(1.0, index=C.index, columns=C.columns)
    mk = P["mkt"]
    for name, s in (("m_r1", m), ("m_r5", np.log(mk / mk.shift(5))), ("m_r20", m20),
                    ("m_vol20", m.rolling(20, min_periods=15).std()),
                    ("m_up200", (mk > mk.rolling(200, min_periods=150).mean()).astype(float)),
                    ("vix", P["vix"]), ("vix_r5", np.log(P["vix"] / P["vix"].shift(5)))):
        F[name] = ones.mul(s, axis=0)
    for k in ("r5", "r20", "r60", "mom_12_1", "vol20", "dist_hi250", "volz20", "resid_r20", "rsi14"):
        F[f"xr_{k}"] = F[k].rank(axis=1, pct=True)
    return F


def labels(P: dict, H: int, skip: int, hurdle: float):
    C, mk = P["C"], P["mkt"]
    fwd = C.shift(-(skip + H)) / C.shift(-skip) - 1
    mfwd = mk.shift(-(skip + H)) / mk.shift(-skip) - 1
    y = (fwd > hurdle).astype(float).where(fwd.notna())
    return fwd, mfwd, y


def to_long(F: dict, fwd: pd.DataFrame, mfwd: pd.Series, y: pd.DataFrame, liquid: pd.DataFrame):
    names = list(F)
    T, S = fwd.shape
    X = np.stack([F[k].to_numpy(dtype=np.float32) for k in names], axis=-1)       # [T, S, nF]
    day = np.repeat(np.arange(T), S)
    stock = np.tile(np.arange(S), T)
    X = X.reshape(T * S, len(names))
    X[~np.isfinite(X)] = np.nan                                                   # XGBoost rejects inf
    fw = fwd.to_numpy().reshape(-1)
    mf = np.repeat(mfwd.to_numpy(), S)
    yy = y.to_numpy().reshape(-1)
    has_x = np.isfinite(X[:, names.index("r60")]) & np.isfinite(X[:, names.index("vol20")])
    liq = liquid.reindex(index=fwd.index, columns=fwd.columns).fillna(False).to_numpy(dtype=bool).reshape(-1)
    return {"X": X, "names": names, "day": day, "stock": stock, "fwd": fw, "mfwd": mf, "y": yy, "has_x": has_x,
            "liquid": liq}


def seq_tensor(P: dict, F: dict) -> np.ndarray:
    """[S, T, channels] for the CNN; every channel is known at that session's close."""
    lr = np.log(P["C"]).diff()
    vol = F["vol60"].replace(0, np.nan)
    ch = [lr / vol, F["range"] / vol, F["volz20"], F["gap"] / vol, F["sma20"] / vol,
          F["m_r1"] / F["m_vol20"].replace(0, np.nan), F["xr_r5"] - 0.5, np.log(F["vix"] / F["vix"].shift(1)) * 10]
    A = np.stack([c.to_numpy(dtype=np.float32) for c in ch], axis=-1)              # [T, S, C]
    A = np.clip(np.nan_to_num(A, nan=0.0, posinf=0.0, neginf=0.0), -6, 6)
    return np.ascontiguousarray(A.transpose(1, 0, 2))


# ================================================================== models
def auc(y: np.ndarray, p: np.ndarray) -> float | None:
    y = np.asarray(y, bool)
    n1, n0 = int(y.sum()), int((~y).sum())
    if n1 == 0 or n0 == 0:
        return None
    r = pd.Series(p).rank().to_numpy()
    return float((r[y].sum() - n1 * (n1 + 1) / 2) / (n1 * n0))


def _has_gpu() -> bool:
    try:
        import torch
        return bool(torch.cuda.is_available())
    except ImportError:
        return False


def choose_gbm(pref: str) -> str | None:
    have = {}
    for name in ("xgboost", "lightgbm"):
        try:
            __import__(name)
            have[name] = True
        except ImportError:
            have[name] = False
    if pref in have and have[pref]:
        return pref
    if pref in have:
        log(f"{pref} is not installed; falling back")
    if have["xgboost"] and _has_gpu():
        return "xgboost"
    if have["lightgbm"]:
        return "lightgbm"
    return "xgboost" if have["xgboost"] else None


class GBM:
    """Gradient-boosted trees: XGBoost (GPU when present) or LightGBM (CPU), with one early-stopping protocol."""

    def __init__(self, backend: str, seed: int = 7):
        self.backend, self.seed, self.best, self.bst = backend, seed, 0, None
        self.device = "cuda" if backend == "xgboost" and _has_gpu() else "cpu"

    @property
    def label(self) -> str:
        return "XGBoost (GPU)" if self.device == "cuda" else ("XGBoost" if self.backend == "xgboost" else "LightGBM")

    def fit(self, Xtr, ytr, Xva=None, yva=None, rounds: int | None = None) -> "GBM":
        if self.backend == "lightgbm":
            import lightgbm as lgb
            params = {"objective": "binary", "learning_rate": 0.03, "num_leaves": 31, "min_data_in_leaf": 200,
                      "feature_fraction": 0.7, "bagging_fraction": 0.7, "bagging_freq": 1, "lambda_l2": 1.0,
                      "verbose": -1, "seed": self.seed, "num_threads": max(1, (os.cpu_count() or 2) - 1)}
            dtr = lgb.Dataset(Xtr, ytr)
            if rounds is not None:
                self.best = max(int(rounds), 20)
                self.bst = lgb.train(params, dtr, num_boost_round=self.best)
            else:
                dva = lgb.Dataset(Xva, yva, reference=dtr)
                self.bst = lgb.train(params, dtr, num_boost_round=1500, valid_sets=[dva],
                                     callbacks=[lgb.early_stopping(100, verbose=False)])
                self.best = int(self.bst.best_iteration or 100)
            return self
        import xgboost as xgb
        params = {"objective": "binary:logistic", "eval_metric": "logloss", "eta": 0.03, "max_depth": 6,
                  "min_child_weight": 50, "subsample": 0.7, "colsample_bytree": 0.7, "lambda": 1.0,
                  "tree_method": "hist", "device": self.device, "seed": self.seed, "verbosity": 0}
        dtr = xgb.DMatrix(Xtr, label=ytr, missing=np.nan)
        if rounds is not None:
            self.best = max(int(rounds), 20)
            self.bst = xgb.train(params, dtr, num_boost_round=self.best)
        else:
            dva = xgb.DMatrix(Xva, label=yva, missing=np.nan)
            self.bst = xgb.train(params, dtr, num_boost_round=1500, evals=[(dva, "va")], early_stopping_rounds=100,
                                 verbose_eval=False)
            self.best = int(self.bst.best_iteration) + 1
        return self

    def predict(self, X) -> np.ndarray:
        if not len(X):
            return np.zeros(0)
        if self.backend == "lightgbm":
            return np.asarray(self.bst.predict(X, num_iteration=self.best))
        import xgboost as xgb
        return np.asarray(self.bst.predict(xgb.DMatrix(X, missing=np.nan), iteration_range=(0, self.best)))


class CNNRunner:
    """Temporal CNN over the last SEQ sessions + an MLP on the tabular features; trained on GPU when present."""

    def __init__(self, seqs: np.ndarray, n_tab: int, seq_len: int, seed: int, patience: int = 3):
        import torch
        import torch.nn as nn
        self.torch, self.nn = torch, nn
        self.dev = torch.device("cuda" if torch.cuda.is_available() else "cpu")
        self.patience = patience
        torch.manual_seed(seed)
        self.seqs = torch.tensor(seqs, device=self.dev)                             # [S, T, C]
        self.L = seq_len
        self.n_tab, self.c_in = n_tab, seqs.shape[-1]
        self.offs = torch.arange(-seq_len + 1, 1, device=self.dev)

    def model(self):
        nn, torch = self.nn, self.torch

        class Net(nn.Module):
            def __init__(s, c_in, n_tab):
                super().__init__()
                s.conv = nn.Sequential(nn.Conv1d(c_in, 32, 5, padding=2), nn.GELU(),
                                       nn.Conv1d(32, 32, 5, padding=4, dilation=2), nn.GELU(),
                                       nn.Conv1d(32, 32, 5, padding=8, dilation=4), nn.GELU())
                s.tab = nn.Sequential(nn.Linear(n_tab, 64), nn.GELU(), nn.Dropout(0.2))
                s.head = nn.Sequential(nn.Linear(32 * 2 + 64, 64), nn.GELU(), nn.Dropout(0.2), nn.Linear(64, 1))

            def forward(s, x, tab):
                h = s.conv(x.transpose(1, 2))                                        # [B, 32, L]
                z = torch.cat([h.mean(-1), h[..., -1], s.tab(tab)], dim=-1)
                return s.head(z).squeeze(-1)

        return Net(self.c_in, self.n_tab).to(self.dev)

    def batch(self, stock, day, tab):
        idx = day[:, None] + self.offs[None, :]
        return self.seqs[stock[:, None], idx], tab

    def _tensors(self, rows, D, mu, sd):
        t = self.torch
        X = np.nan_to_num((D["X"][rows] - mu) / sd, nan=0.0, posinf=0.0, neginf=0.0).clip(-6, 6).astype(np.float32)
        return (t.tensor(D["stock"][rows], device=self.dev), t.tensor(D["day"][rows], device=self.dev),
                t.tensor(X, device=self.dev), t.tensor(D["y"][rows].astype(np.float32), device=self.dev))

    def fit_predict(self, D, tr, va, te, epochs, fixed_epochs=None):
        t = self.torch
        mu = np.nanmean(D["X"][tr], axis=0)
        sd = np.nanstd(D["X"][tr], axis=0) + 1e-6
        net = self.model()
        opt = t.optim.AdamW(net.parameters(), lr=1e-3, weight_decay=1e-4)
        lossf = self.nn.BCEWithLogitsLoss()
        S_tr = self._tensors(tr, D, mu, sd)
        S_va = self._tensors(va, D, mu, sd) if va is not None and len(va) else None
        best, best_ep, best_state = 1e9, 0, None
        n_ep = fixed_epochs or epochs
        bs = 2048 if len(S_tr[0]) < 1_000_000 else 8192
        for ep in range(n_ep):
            net.train()
            perm = t.randperm(len(S_tr[0]), device=self.dev)
            for i in range(0, len(perm), bs):
                j = perm[i:i + bs]
                x, tab = self.batch(S_tr[0][j], S_tr[1][j], S_tr[2][j])
                loss = lossf(net(x, tab), S_tr[3][j])
                opt.zero_grad()
                loss.backward()
                opt.step()
            if S_va is not None and fixed_epochs is None:
                vl = self._eval_loss(net, S_va, lossf)
                if vl < best - 1e-4:
                    best, best_ep = vl, ep + 1
                    best_state = {k: v.detach().clone() for k, v in net.state_dict().items()}
                elif ep + 1 - best_ep >= self.patience:
                    break
        if best_state is not None:
            net.load_state_dict(best_state)
        S_te = self._tensors(te, D, mu, sd)
        return self._predict(net, S_te), (best_ep or n_ep)

    def _eval_loss(self, net, S, lossf):
        t = self.torch
        net.eval()
        tot, n = 0.0, 0
        with t.no_grad():
            for i in range(0, len(S[0]), 8192):
                x, tab = self.batch(S[0][i:i + 8192], S[1][i:i + 8192], S[2][i:i + 8192])
                tot += float(lossf(net(x, tab), S[3][i:i + 8192])) * len(x)
                n += len(x)
        return tot / max(n, 1)

    def _predict(self, net, S):
        t = self.torch
        net.eval()
        out = []
        with t.no_grad():
            for i in range(0, len(S[0]), 8192):
                x, tab = self.batch(S[0][i:i + 8192], S[1][i:i + 8192], S[2][i:i + 8192])
                out.append(t.sigmoid(net(x, tab)).float().cpu().numpy())
        return np.concatenate(out) if out else np.zeros(0)


# ================================================================== evaluation
def score_oos(day, p, y, fwd, mfwd, cost, h: int = 5):
    df = pd.DataFrame({"day": day, "p": p, "y": y, "fwd": fwd, "mfwd": mfwd})
    pooled = auc(df["y"].to_numpy(), df["p"].to_numpy())
    within, ics, top, bot, top_x, hit = [], [], [], [], [], []
    for _, g in df.groupby("day"):
        if len(g) < 20:
            continue
        a = auc(g["y"].to_numpy(), g["p"].to_numpy())
        if a is not None:
            within.append(a)
        ics.append(g["p"].rank().corr(g["fwd"].rank()))
        q = max(1, len(g) // 10)
        gs = g.sort_values("p")
        top.append(gs["fwd"].iloc[-q:].mean())
        bot.append(gs["fwd"].iloc[:q].mean())
        top_x.append((gs["fwd"] - gs["mfwd"]).iloc[-q:].mean())
        hit.append((gs["fwd"].iloc[-q:] > cost).mean())
    picks = df[df["p"] >= 0.55]
    if len(picks) < 200:
        picks = df[df["p"] >= df["p"].quantile(0.9)]
    net = picks["fwd"] - cost
    wins, losses = net[net > 0], -net[net < 0]
    payoff = float(wins.mean() / losses.mean()) if len(wins) and len(losses) and losses.mean() > 0 else None
    ic = np.array([x for x in ics if np.isfinite(x)])
    # Daily ICs on overlapping h-session returns are autocorrelated, so their t-stat is inflated (roughly by sqrt(h)).
    # Every h-th day gives non-overlapping returns and an honest t.
    ic_no = np.array([x for x in ics[::max(1, h)] if np.isfinite(x)])
    return {"auc_pooled": pooled, "auc_within_day": float(np.mean(within)) if within else None, "days": int(len(within)),
            "ic_mean": float(ic.mean()) if len(ic) else None,
            "ic_t": float(ic.mean() / (ic.std(ddof=1) / math.sqrt(len(ic)))) if len(ic) > 2 and ic.std() > 0 else None,
            "ic_t_nonoverlap": float(ic_no.mean() / (ic_no.std(ddof=1) / math.sqrt(len(ic_no))))
            if len(ic_no) > 2 and ic_no.std() > 0 else None,
            "top_decile_fwd": float(np.mean(top)) if top else None, "bottom_decile_fwd": float(np.mean(bot)) if bot else None,
            "top_minus_bottom": float(np.mean(top) - np.mean(bot)) if top else None,
            "top_decile_excess_vs_nifty": float(np.mean(top_x)) if top_x else None,
            "top_decile_hit_after_cost": float(np.mean(hit)) if hit else None,
            "picks": int(len(picks)), "picks_win_rate_after_cost": float((net > 0).mean()) if len(net) else None,
            "payoff": payoff, "n": int(len(df))}


def exp_ret_map(p, fwd):
    """Decile of OOS probability -> mean realised forward return (used to fill exp_ret honestly)."""
    edges = np.unique(np.quantile(p, np.linspace(0, 1, 11)))
    if len(edges) < 3:
        return lambda q: None
    means = []
    for i in range(len(edges) - 1):
        m = (p >= edges[i]) & ((p < edges[i + 1]) | (i == len(edges) - 2))
        means.append(float(np.mean(fwd[m])) if m.any() else None)

    def f(q: float):
        i = int(np.clip(np.searchsorted(edges, q, side="right") - 1, 0, len(means) - 1))
        return means[i]
    return f


# ================================================================== main
def main() -> int:
    cfg = CONFIG
    np.random.seed(cfg["SEED"])
    base = Path(cfg["DIR"])
    t_start = time.time()
    data_info: dict = {}
    if cfg["SELFTEST"]:
        log("SELF-TEST on synthetic data (nothing is written to Drive)")
        arrs, meta = synthetic()
        base = Path(os.environ.get("MASTER_AI_SELFTEST_OUT", "./master_ai_selftest"))
        lab_rows = None
        mode, min_value = "selftest", 0.0
    else:
        pick = pick_data(base, cfg["DATA"])
        if pick is None and ("google.colab" in sys.modules or Path("/content").exists()):
            try:
                from google.colab import drive                                       # type: ignore
                drive.mount("/content/drive")
            except Exception as exc:
                log(f"Drive mount failed: {exc}")
            pick = pick_data(base, cfg["DATA"])
        if pick is None:
            log(f"No {'long ' if cfg['DATA'] == 'long' else ''}export found at {base / 'data'}. In the terminal: "
                "Master AI > Models & Colab > Export (or Long export).")
            return 2
        mode, npz, mpath = pick
        arrs = load_npz(npz)
        meta = json.loads(mpath.read_text(encoding="utf-8"))
        log(f"data: {mode} export {npz.name} ({sum(1 for m in meta.values() if m.get('kind') == 'S')} stocks)")
        data_info = {"mode": mode, "file": npz.name, "stocks_in_file": sum(1 for m in meta.values() if m.get("kind") == "S")}
        if cfg["MAX_STOCKS"] > 0:
            arrs, meta = subsample(arrs, meta, cfg["MAX_STOCKS"])
            log(f"MAX_STOCKS={cfg['MAX_STOCKS']}: smoke test on {sum(1 for m in meta.values() if m.get('kind') == 'S')} stocks")
        if mode == "long":
            if cfg["ADJUST"] == "yahoo":
                res = adjust_all(arrs, meta, base / "cache" / "yahoo_tr.npz")
                if res is None:
                    return 3
                arrs, meta, data_info["adjust"] = res
            else:
                log("WARNING: MASTER_AI_ADJUST=none - unadjusted prices, splits and bonuses look like crashes")
                data_info["adjust"] = "none (unadjusted Dhan prices)"
        lr_path = base / "data" / "lab_rows.json"
        lab_rows = json.loads(lr_path.read_text(encoding="utf-8")) if lr_path.exists() else None
        min_value = cfg["MIN_VALUE_CR"]
    if "NIFTY" not in arrs:
        log("The export has no NIFTY series; cannot align the calendar.")
        return 2
    H, SKIP = cfg["H"], cfg["SKIP"]
    P = build_panel(arrs, meta, min_value)
    del arrs
    T, S = len(P["cal"]), len(P["syms"])
    long_run = T > 2000
    log(f"{S} stocks x {T} sessions ({datetime.fromtimestamp(int(P['cal'][0]), timezone.utc).date()} .. "
        f"{datetime.fromtimestamp(int(P['cal'][-1]), timezone.utc).date()}), horizon {H}, skip {SKIP}")
    F = features(P)
    fwd, mfwd, y = labels(P, H, SKIP, cfg["HURDLE"])
    D = to_long(F, fwd, mfwd, y, P["liquid"])
    labelled = D["has_x"] & np.isfinite(D["y"]) & (D["day"] >= cfg["SEQ"]) & D["liquid"]
    n_liq = pd.Series(D["liquid"] & D["has_x"]).groupby(D["day"]).sum()
    log(f"{len(D['names'])} features; {int(labelled.sum()):,} labelled liquid rows; base rate "
        f"{np.nanmean(D['y'][labelled]):.3f}; liquid names per day (floor Rs {min_value:g} cr): "
        f"median {int(n_liq.median())}, first year {int(n_liq.iloc[:250].median())}, last {int(n_liq.iloc[-1])}")
    data_info.update({"stocks_used": S, "sessions": T, "min_value_cr": min_value,
                      "liquid_names_median": int(n_liq.median()), "liquid_names_last": int(n_liq.iloc[-1])})

    try:
        seqs = seq_tensor(P, F)
        cnn = CNNRunner(seqs, len(D["names"]), cfg["SEQ"], cfg["SEED"], cfg["CNN_PATIENCE"])
        del seqs
        log(f"CNN on {cnn.dev}")
    except ImportError:
        cnn = None
        log("PyTorch not installed: CNN skipped")
    del F
    backend = choose_gbm(cfg["GBM"])
    gbm = GBM(backend, cfg["SEED"]) if backend else None
    log(f"tree model: {gbm.label}" if gbm else "Neither XGBoost nor LightGBM is installed: trees skipped")
    if cnn is None and gbm is None:
        log("No model library is available (pip install lightgbm xgboost torch).")
        return 2

    gap = H + SKIP + 1
    last_lab = T - (H + SKIP)                       # first day without a label
    if long_run:
        min_train, block = cfg["LONG_MIN_TRAIN"], cfg["LONG_TEST_BLOCK"]
    else:
        min_train = min(cfg["MIN_TRAIN"], max(150, int(0.45 * T)))
        block = cfg["TEST_BLOCK"] if T > 700 else max(40, (last_lab - min_train) // 3)
    folds, oos = [], {"day": [], "gbm": [], "cnn": [], "y": [], "fwd": [], "mfwd": []}
    gbm_rounds, cnn_epochs = [], []
    for st in range(min_train, last_lab, block):
        en = min(st + block, last_lab)
        tr_all = np.where(labelled & (D["day"] < st - gap))[0]
        te = np.where(labelled & (D["day"] >= st) & (D["day"] < en))[0]
        if len(tr_all) < 2000 or len(te) < 200:
            continue
        cut_day = st - gap - max(40, int(0.15 * (st - gap)))
        tr = tr_all[D["day"][tr_all] < cut_day - gap]
        va = tr_all[D["day"][tr_all] >= cut_day]
        row = {"test_from": int(st), "test_to": int(en), "train_rows": int(len(tr)), "val_rows": int(len(va)),
               "test_rows": int(len(te)),
               "test_dates": [datetime.fromtimestamp(int(P["cal"][st]), timezone.utc).date().isoformat(),
                              datetime.fromtimestamp(int(P["cal"][en - 1]), timezone.utc).date().isoformat()]}
        p_g = p_c = None
        if gbm is not None:                          # the early-stopped model itself scores the test block
            gbm.fit(D["X"][tr], D["y"][tr], D["X"][va], D["y"][va])
            p_g = gbm.predict(D["X"][te])
            gbm_rounds.append(gbm.best)
            row["gbm_auc"], row["gbm_rounds"] = auc(D["y"][te], p_g), gbm.best
        if cnn is not None:
            p_c, ep = cnn.fit_predict(D, tr, va, te, cfg["CNN_EPOCHS"])
            cnn_epochs.append(ep)
            row["cnn_auc"], row["cnn_epochs"] = auc(D["y"][te], p_c), ep
        p_e = np.mean([x for x in (p_g, p_c) if x is not None], axis=0)
        row["ens_auc"] = auc(D["y"][te], p_e)
        folds.append(row)
        for k, v in (("day", D["day"][te]), ("y", D["y"][te]), ("fwd", D["fwd"][te]), ("mfwd", D["mfwd"][te]),
                     ("gbm", p_g if p_g is not None else np.full(len(te), np.nan)),
                     ("cnn", p_c if p_c is not None else np.full(len(te), np.nan))):
            oos[k].append(v)
        log(f"fold {len(folds)}: {row['test_dates'][0]}..{row['test_dates'][1]}  " + "  ".join(
            f"{k} {row[k]:.3f}" for k in ("gbm_auc", "cnn_auc", "ens_auc") if row.get(k) is not None)
            + f"  (rounds {row.get('gbm_rounds', '-')}, epochs {row.get('cnn_epochs', '-')})")
    if not folds:
        log("Not enough history for one walk-forward fold.")
        return 2
    O = {k: np.concatenate(v) for k, v in oos.items()}
    p_ens = np.nanmean(np.vstack([O["gbm"], O["cnn"]]), axis=0)
    rep = {name: score_oos(O["day"], p, O["y"], O["fwd"], O["mfwd"], cfg["COST"], H)
           for name, p in (("ensemble", p_ens), ("gbm", O["gbm"]), ("cnn", O["cnn"])) if np.isfinite(p).all()}
    ens = rep["ensemble"]
    gate_auc = min(x for x in (ens["auc_pooled"], ens["auc_within_day"]) if x is not None)
    log(f"OOS ensemble: pooled AUC {ens['auc_pooled']:.3f}, within-day AUC {ens['auc_within_day']:.3f} "
        f"-> gate AUC {gate_auc:.3f}; IC {ens['ic_mean']:.4f} (t {ens['ic_t']:.2f} on overlapping days, "
        f"{ens['ic_t_nonoverlap']:.2f} on every {H}th day); "
        f"top-bottom decile {100 * ens['top_minus_bottom']:.2f}% per {H} sessions")
    er = exp_ret_map(p_ens, O["fwd"])

    # ---------------------------------------------------------------- final models on every labelled day
    all_rows = np.where(labelled)[0]
    last_day = T - 1
    live = np.where(D["has_x"] & D["liquid"] & (D["day"] == last_day))[0]
    p_g = p_c = None
    if gbm is not None:
        gbm.fit(D["X"][all_rows], D["y"][all_rows], rounds=int(np.median(gbm_rounds)))
        p_g = gbm.predict(D["X"][live])
    if cnn is not None and len(live):
        p_c, _ = cnn.fit_predict(D, all_rows, None, live, cfg["CNN_EPOCHS"], fixed_epochs=max(1, int(np.median(cnn_epochs))))
    p_live = np.mean([x for x in (p_g, p_c) if x is not None], axis=0) if len(live) else np.zeros(0)
    syms = P["syms"]
    sig = sorted(({"sym": syms[D["stock"][i]], "p_up": round(float(p), 4),
                   "exp_ret": None if er(float(p)) is None else round(er(float(p)), 5),
                   "fno": bool(meta.get(syms[D["stock"][i]], {}).get("fno", mode != "long")), "liquid": True}
                  for i, p in zip(live, p_live)), key=lambda d: -d["p_up"])
    asof = datetime.fromtimestamp(int(P["cal"][-1]), timezone.utc).replace(hour=10, minute=0)    # 15:30 IST close
    models = "+".join(n for n, ok in ((gbm.label if gbm else "", gbm is not None), ("temporal CNN", cnn is not None)) if ok)
    if mode == "long":
        caveats = [f"Universe = today's {S} listed stocks carried back to "
                   f"{datetime.fromtimestamp(int(P['cal'][0]), timezone.utc).year}: strong survivorship bias "
                   "(delisted and merged names are missing).",
                   "Prices = Dhan daily candles scaled by Yahoo total-return factors (splits, bonuses, dividends); "
                   "stocks without a Yahoo series dropped." if cfg["ADJUST"] == "yahoo" else
                   "Prices are UNADJUSTED: splits and bonuses look like crashes.",
                   f"Liquidity floor: 60-session median traded value >= Rs {min_value:g} crore (nominal).",
                   "Pooled AUC includes market timing; the gate uses min(pooled, within-day).",
                   "Paper trading only."]
    else:
        caveats = ["Universe = today's F&O list (survivorship bias).",
                   "About 4 years of daily data; one regime can dominate.",
                   "Pooled AUC includes market timing; the gate uses min(pooled, within-day).",
                   "Paper trading only."]
    out = {"generated_at": asof.isoformat().replace("+00:00", "Z"), "run_at": datetime.now(timezone.utc).isoformat(),
           "model": f"{models} (walk-forward, purged)", "horizon_days": H, "skip_days": SKIP,
           "label": f"up more than {100 * cfg['HURDLE']:.1f}% from the next close to {H} sessions later",
           "oos": {"auc": gate_auc, "n": ens["n"], "payoff": ens["payoff"], **{k: v for k, v in ens.items() if k not in ("n", "payoff")}},
           "models_oos": rep, "folds": folds, "universe": len(syms), "data": data_info, "features": D["names"],
           "caveats": caveats, "signals": sig}
    sig_dir = base / "signals"
    sig_dir.mkdir(parents=True, exist_ok=True)
    tmp = sig_dir / "signals_latest.tmp"
    tmp.write_text(json.dumps(out, indent=1), encoding="utf-8")
    tmp.replace(sig_dir / "signals_latest.json")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M")
    (sig_dir / f"report_{stamp}.json").write_text(json.dumps({k: v for k, v in out.items() if k != "signals"}, indent=1),
                                                  encoding="utf-8")
    log(f"wrote {sig_dir / 'signals_latest.json'}: {len(sig)} liquid names ({sum(1 for d in sig if d['fno'])} F&O); "
        "top 5: " + ", ".join(f"{d['sym']} {d['p_up']:.2f}" for d in sig[:5]))
    if gate_auc < 0.52:
        log("Gate AUC below 0.52: the COLAB_NN agent will NOT trade this file (that is the honest outcome).")

    # ---------------------------------------------------------------- meta-label comparison (report only)
    if lab_rows and gbm is not None and len(lab_rows) >= 400:
        try:
            rep_m = meta_label_report(lab_rows, cfg["SEED"], backend)
            (sig_dir / "meta_label_gbm.json").write_text(json.dumps(rep_m, indent=1), encoding="utf-8")
            log(f"meta-label on {rep_m['n']:,} backtest trades: {rep_m['gbm']} AUC {rep_m['gbm_auc']}, "
                f"logistic {rep_m['logit_auc']}")
        except Exception as exc:
            log(f"meta-label report failed: {exc}")
    log(f"done in {time.time() - t_start:.0f}s")
    return 0


def meta_label_report(rows: list[dict], seed: int, backend: str = "lightgbm") -> dict:
    rows = sorted((r for r in rows if r.get("win") is not None), key=lambda r: r.get("t", 0))
    fams = sorted({str(r.get("family", "")) for r in rows})
    keys = sorted({k for r in rows for k in (r.get("features") or {})})

    def vec(r):
        f = r.get("features") or {}
        return [float(f.get(k)) if isinstance(f.get(k), (int, float)) else np.nan for k in keys] + \
               [float(r.get("side") or 0), float(r.get("p_raw") or 0.5), float(r.get("b") or 1.0)] + \
               [1.0 if r.get("family") == fm else 0.0 for fm in fams]
    X = np.array([vec(r) for r in rows], dtype=float)
    X[~np.isfinite(X)] = np.nan
    yv = np.array([1.0 if r["win"] else 0.0 for r in rows])
    cut = int(0.7 * len(rows))
    g = GBM(backend, seed).fit(X[:cut], yv[:cut], rounds=300)
    p_g = g.predict(X[cut:])
    mu, sd = np.nanmean(X[:cut], 0), np.nanstd(X[:cut], 0) + 1e-9
    Z = np.nan_to_num((X - mu) / sd)
    try:
        from sklearn.linear_model import LogisticRegression
        lr = LogisticRegression(C=0.5, max_iter=500).fit(Z[:cut], yv[:cut])
        p_l = lr.predict_proba(Z[cut:])[:, 1]
        a_l = auc(yv[cut:], p_l)
    except ImportError:
        a_l = None
    a_g = auc(yv[cut:], p_g)
    return {"n": len(rows), "test_n": len(rows) - cut, "base_rate": float(yv[:cut].mean()), "gbm": g.label,
            "gbm_auc": None if a_g is None else round(a_g, 4), "logit_auc": None if a_l is None else round(a_l, 4),
            "note": "Time-ordered 70/30 split of the terminal's backtest trades; report only."}


if __name__ == "__main__":
    sys.exit(main())
