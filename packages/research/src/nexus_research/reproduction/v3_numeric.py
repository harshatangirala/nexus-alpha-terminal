"""G0-R1: independent re-implementation of the NEXUS Alpha v3 numbers-only baselines (``prior``, ``baseline_simple``,
``tech_gbm``) from the published method (notebook sections 3-8 at commit 37ff094), on the original data
(``nav3_bars_66.zip`` + the cached SPY extension of the FULL run), scored against the frozen v3 result tables.

    uv run python -m nexus_research.reproduction.v3_numeric --zip C:/Users/harsh/Downloads/nav3_bars_66.zip \
        --spy-ext "G:/My Drive/antigravity_workspace/nexus_alpha_v3/data/spy_extension.parquet" \
        --v3 C:/Users/harsh/alpha-x-legacy/nexus-alpha-v3-university-of-wollongong-in-dubai

Pre-declared criteria (manifest GX-R001): per (model, task, block) |ours - v3| <= 0.005 REPRODUCED, <= 0.02
APPROXIMATE, else NOT REPRODUCED. The data end (2026-10-09) precedes every protected window; the vault is checked.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import platform
import time
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import lightgbm as lgb
import numpy as np
import pandas as pd
import sklearn
from scipy.optimize import minimize_scalar
from scipy.stats import rankdata
from sklearn.linear_model import LogisticRegression, Ridge
from sklearn.preprocessing import StandardScaler

from ..paths import repo_root
from ..vault import Vault

NY = "America/New_York"
HORIZONS = [5, 10, 20, 40]
TASKS = [f"{k}_{h}" for k in ("dir", "vol", "dd") for h in HORIZONS]
CFG = {"warmup_start": "2014-06-01", "decision_start": "2016-10-10", "data_end": "2026-10-09",
       "blocks": {"train": ("2016-10-10", "2020-12-31"), "inner": ("2021-01-01", "2021-12-31"),
                  "val": ("2022-01-01", "2023-12-31"), "test": ("2024-01-01", "2026-10-09")},
       "k_sideways": 0.5, "sigma_window": 60, "dd_threshold": -0.10, "eval_stride": 5, "train_stride": 1,
       "C_grid": [0.003, 0.03, 0.3], "alpha_grid": [1.0, 10.0, 100.0], "max_fit_rows": 15000}
GBM = dict(learning_rate=0.03, n_estimators=2000, num_leaves=15, min_child_samples=200, feature_fraction=0.8,
           bagging_fraction=0.8, bagging_freq=1, lambda_l2=1.0, verbose=-1, n_jobs=8)
SIMPLE_FEATS = {"dir": ["ret_20d", "ret_60d", "ret_120d"], "vol": ["lrv_5d", "lrv_20d", "lrv_60d", "lrv_hourly_5d"],
                "dd": ["lrv_20d", "lrv_hourly_5d", "dd_252", "ret_20d"]}
BLOCK_ORDER = ["train", "inner", "val", "test"]
TOL_EXACT, TOL_APPROX = 0.005, 0.02


# ----------------------------------------------------------------------------------------------- data
def _read(z: zipfile.ZipFile, name: str) -> pd.DataFrame:
    return pd.read_parquet(io.BytesIO(z.read(name)))


def load_daily(d: pd.DataFrame) -> pd.DataFrame:
    d = d.copy()
    d["date"] = pd.to_datetime(d["date"])
    if d["date"].dt.tz is not None:
        d["date"] = d["date"].dt.tz_localize(None)
    d["date"] = d["date"].dt.normalize().astype("datetime64[ns]")
    warm, end = pd.Timestamp(CFG["warmup_start"]), pd.Timestamp(CFG["data_end"])
    d = d[(d["date"] >= warm) & (d["date"] <= end)].sort_values("date").reset_index(drop=True)
    return d[["date", "open", "high", "low", "close", "volume"]].astype({c: float for c in ["open", "high", "low", "close", "volume"]})


def load_hourly(h: pd.DataFrame) -> pd.DataFrame:
    h = h.copy()
    h["timestamp"] = pd.to_datetime(h["timestamp"], utc=True).astype("datetime64[ns, UTC]")
    warm, end = pd.Timestamp(CFG["warmup_start"]), pd.Timestamp(CFG["data_end"])
    h = h[(h["timestamp"] >= warm.tz_localize(NY)) & (h["timestamp"] < (end + pd.Timedelta(days=1)).tz_localize(NY))]
    h = h.sort_values("timestamp").reset_index(drop=True)
    h["session"] = h["timestamp"].dt.tz_convert(NY).dt.tz_localize(None).dt.normalize().astype("datetime64[ns]")
    return h[["timestamp", "session", "open", "high", "low", "close", "volume"]]


def load_data(zip_path: Path, spy_ext: Path, tickers: list[str]):
    z = zipfile.ZipFile(zip_path)
    bars_d = {t: load_daily(_read(z, f"nav3_bars/1day/{t}.parquet")) for t in tickers}
    bars_h = {t: load_hourly(_read(z, f"nav3_bars/1hour/{t}.parquet")) for t in tickers}
    cal = pd.DatetimeIndex(sorted(set().union(*[set(d["date"]) for d in bars_d.values()]))).astype("datetime64[ns]")
    spy = load_daily(_read(z, "nav3_bars/etf/SPY_1day.parquet"))
    spy["source"] = "bundled"
    end = pd.Timestamp(CFG["data_end"])
    if spy["date"].max() < end - pd.Timedelta(days=7):
        last = spy["date"].max()
        ext = pd.read_parquet(spy_ext)
        k = float(spy.set_index("date").loc[last, "close"]) / float(ext.set_index("date").loc[last, "close"])
        ext = ext[(ext["date"] > last) & (ext["date"] <= end)].copy()
        ext[["open", "high", "low", "close"]] *= k
        ext["source"] = "yahoo (scaled)"
        spy = pd.concat([spy, ext[spy.columns]], ignore_index=True).sort_values("date").reset_index(drop=True)
    return bars_d, bars_h, cal, spy


# ----------------------------------------------------------------------------------------------- labels
def session_rv(d: pd.DataFrame, hb: pd.DataFrame) -> np.ndarray:
    c, o = d["close"].values, d["open"].values
    prev_c = np.r_[np.nan, c[:-1]]
    on = np.log(o / prev_c) ** 2
    hb = hb[["session", "open", "close"]].copy()
    hb["prev"] = hb.groupby("session")["close"].shift(1)
    hb["prev"] = hb["prev"].fillna(hb["open"])
    hb["r2"] = np.log(hb["close"] / hb["prev"]) ** 2
    intra = hb.groupby("session")["r2"].sum()
    intra_v = intra.reindex(pd.DatetimeIndex(d["date"])).values
    cc = np.log(c / prev_c) ** 2
    return np.where(np.isfinite(intra_v), np.nan_to_num(on) + intra_v, cc)


def build_panel(bars_d, bars_h, cal, tickers, sector_of):
    cal_pos = {d: i for i, d in enumerate(cal)}
    g0 = int(np.searchsorted(cal.values, np.datetime64(pd.Timestamp(CFG["decision_start"]))))
    hmax = max(HORIZONS)
    blk = {b: (pd.Timestamp(a), pd.Timestamp(z)) for b, (a, z) in CFG["blocks"].items()}
    frames = []
    for t in tickers:
        d, hb = bars_d[t], bars_h[t]
        pos = np.array([cal_pos.get(x, -1) for x in d["date"]])
        c, lo = d["close"].values, d["low"].values
        lr = np.r_[np.nan, np.diff(np.log(c))]
        sig = pd.Series(lr).rolling(CFG["sigma_window"], min_periods=CFG["sigma_window"]).std().values
        rvs = session_rv(d, hb)
        crv = np.r_[0.0, np.nancumsum(rvs)]
        n = len(d)
        idx = np.arange(n)
        keep = (pos >= g0) & (idx + hmax < n) & np.isfinite(sig)
        out = {"ticker": t, "sector": sector_of[t], "date": d["date"].values, "t_idx": idx, "g": pos, "sigma": sig}
        for h in HORIZONS:
            j = np.minimum(idx + h, n - 1)
            r = np.log(c[j] / c)
            thr = CFG["k_sideways"] * sig * np.sqrt(h)
            out[f"ret_{h}"] = r
            out[f"dir_{h}"] = np.where(r > thr, 2, np.where(r < -thr, 0, 1)).astype(float)
            rv = crv[np.minimum(idx + h + 1, n)] - crv[np.minimum(idx + 1, n)]
            out[f"vol_{h}"] = 0.5 * np.log(np.maximum(rv, 1e-12) * 252.0 / h)
            win = np.lib.stride_tricks.sliding_window_view(np.r_[lo, np.full(hmax + 1, np.nan)], h)[1: n + 1]
            out[f"dd_{h}"] = (np.nanmin(win, axis=1) / c - 1 <= CFG["dd_threshold"]).astype(float)
            for k in ("ret", "dir", "vol", "dd"):
                out[f"{k}_{h}"] = np.where(idx + h < n, out[f"{k}_{h}"], np.nan)
        frames.append(pd.DataFrame(out)[keep])
    p = pd.concat(frames, ignore_index=True)
    p["date"] = pd.to_datetime(p["date"])
    p["block"] = None
    for b in BLOCK_ORDER:
        p.loc[(p.date >= blk[b][0]) & (p.date <= blk[b][1]), "block"] = b
    p = p.dropna(subset=["block"])
    for b, nxt in zip(BLOCK_ORDER[:-1], BLOCK_ORDER[1:]):                       # 40-session purge between blocks
        g_next = int(np.searchsorted(cal.values, np.datetime64(blk[nxt][0])))
        p = p[~((p["block"] == b) & (p["g"] + hmax >= g_next))]
    rel = p["g"].values - g0
    eval_row, train_row = rel % CFG["eval_stride"] == 0, rel % CFG["train_stride"] == 0
    p = p[np.where(p["block"].values == "train", train_row, eval_row)].reset_index(drop=True)
    p["month"] = p["date"].dt.to_period("M").astype(str)
    p["label_end"] = cal[np.minimum(p["g"].values + hmax, len(cal) - 1)]
    return p


# ----------------------------------------------------------------------------------------------- features
def wilder(x: np.ndarray, n: int) -> np.ndarray:
    out = np.full(len(x), np.nan)
    s = np.nan
    for i, v in enumerate(x):
        if not np.isfinite(v):
            continue
        s = v if not np.isfinite(s) else s + (v - s) / n
        out[i] = s
    return out


def tech_frame(d: pd.DataFrame, hb: pd.DataFrame, spy: pd.DataFrame) -> pd.DataFrame:
    c, o, hi, lo, v = (d[k].values.astype(float) for k in ("close", "open", "high", "low", "volume"))
    lc = np.log(c)
    lr = np.r_[np.nan, np.diff(lc)]
    s = pd.Series
    f = {}
    for k in (1, 5, 20, 60, 120):
        f[f"ret_{k}d"] = lc - np.r_[np.full(k, np.nan), lc[:-k]]
    for k in (5, 20, 60):
        f[f"lrv_{k}d"] = np.log(s(lr).rolling(k, min_periods=k).std().values * np.sqrt(252) + 1e-6)
    rvs = session_rv(d, hb)
    f["lrv_hourly_5d"] = 0.5 * np.log(s(rvs).rolling(5, min_periods=5).sum().values * 252 / 5 + 1e-12)
    prev_c = np.r_[np.nan, c[:-1]]
    tr = np.nanmax(np.vstack([hi - lo, np.abs(hi - prev_c), np.abs(lo - prev_c)]), axis=0)
    f["atr14_pct"] = wilder(tr, 14) / c
    up, dn = np.clip(np.r_[np.nan, np.diff(c)], 0, None), np.clip(-np.r_[np.nan, np.diff(c)], 0, None)
    au, ad = wilder(up, 14), wilder(dn, 14)
    f["rsi14"] = 100 - 100 / (1 + au / np.maximum(ad, 1e-12))
    for k in (20, 50, 200):
        f[f"dist_sma{k}"] = c / s(c).rolling(k, min_periods=k).mean().values - 1
    sd20 = s(c).rolling(20, min_periods=20).std(ddof=0).values
    f["bb_pos20"] = (c - s(c).rolling(20, min_periods=20).mean().values) / np.maximum(2 * sd20, 1e-12)
    f["log_vol_ratio20"] = np.log((v + 1) / (s(v).rolling(20, min_periods=20).mean().values + 1))
    f["dd_252"] = c / s(hi).rolling(252, min_periods=120).max().values - 1
    mn, mx = s(lo).rolling(20, min_periods=20).min().values, s(hi).rolling(20, min_periods=20).max().values
    f["range_pos20"] = (c - mn) / np.maximum(mx - mn, 1e-12)
    f["gap_1d"] = np.log(o / prev_c)
    sp = spy.set_index("date")["close"].reindex(pd.DatetimeIndex(d["date"])).ffill().values
    lsp = np.log(sp)
    spr = np.r_[np.nan, np.diff(lsp)]
    f["spy_ret_5d"] = lsp - np.r_[np.full(5, np.nan), lsp[:-5]]
    f["spy_ret_20d"] = lsp - np.r_[np.full(20, np.nan), lsp[:-20]]
    f["spy_lrv_20d"] = np.log(s(spr).rolling(20, min_periods=20).std().values * np.sqrt(252) + 1e-6)
    return pd.DataFrame(f)


# ----------------------------------------------------------------------------------------------- models
def _rows(Y, task, mask):
    return np.flatnonzero(mask & np.isfinite(Y[task]))


def fit_heads(Y, X, fit_mask, sel_mask, kind, seed=0, tasks=None):
    rng = np.random.default_rng(seed)
    raw = {}
    X = np.asarray(X, dtype=np.float32)
    okX = np.isfinite(X).all(1) if kind == "linear" else np.ones(len(X), bool)
    for t in tasks or TASKS:
        kd = t.split("_")[0]
        fr = np.intersect1d(_rows(Y, t, fit_mask), np.flatnonzero(okX))
        if len(fr) > CFG["max_fit_rows"]:
            fr = np.sort(rng.choice(fr, CFG["max_fit_rows"], replace=False))
        sr = np.intersect1d(_rows(Y, t, sel_mask), np.flatnonzero(okX))
        y_f, y_s = Y[t][fr], Y[t][sr]
        if kind == "linear":
            sc = StandardScaler().fit(X[fr])
            Xf, Xs, Xa = sc.transform(X[fr]), sc.transform(X[sr]), sc.transform(np.nan_to_num(X))
            best, best_loss = None, np.inf
            for c in (CFG["alpha_grid"] if kd == "vol" else CFG["C_grid"]):
                if kd == "vol":
                    m = Ridge(alpha=c).fit(Xf, y_f)
                    loss = float(np.mean((m.predict(Xs) - y_s) ** 2))
                else:
                    m = LogisticRegression(C=c, max_iter=2000).fit(Xf, y_f.astype(int))
                    ps = np.clip(m.predict_proba(Xs), 1e-9, 1)
                    yi = y_s.astype(int)
                    loss = float(-np.mean(np.log(ps[np.arange(len(yi)), yi])))
                if loss < best_loss:
                    best, best_loss = m, loss
            if kd == "vol":
                out = best.predict(Xa)
            elif kd == "dir":
                out = np.log(np.clip(best.predict_proba(Xa), 1e-9, 1))
            else:
                pp = np.clip(best.predict_proba(Xa)[:, 1], 1e-6, 1 - 1e-6)
                out = np.log(pp / (1 - pp))
            out = np.where(okX[:, None], out, np.nan) if out.ndim == 2 else np.where(okX, out, np.nan)
        else:
            cb = [lgb.early_stopping(100, verbose=False)]
            if kd == "vol":
                m = lgb.LGBMRegressor(**GBM, random_state=seed).fit(X[fr], y_f, eval_set=[(X[sr], y_s)], callbacks=cb)
                out = m.predict(X)
            elif kd == "dir":
                m = lgb.LGBMClassifier(**GBM, objective="multiclass", random_state=seed).fit(
                    X[fr], y_f.astype(int), eval_set=[(X[sr], y_s.astype(int))], callbacks=cb)
                out = np.log(np.clip(m.predict_proba(X), 1e-9, 1))
            else:
                m = lgb.LGBMClassifier(**GBM, random_state=seed).fit(X[fr], y_f.astype(int), eval_set=[(X[sr], y_s.astype(int))], callbacks=cb)
                pp = np.clip(m.predict_proba(X)[:, 1], 1e-6, 1 - 1e-6)
                out = np.log(pp / (1 - pp))
        raw[t] = out
    return raw


def softmax(z):
    z = z - z.max(axis=-1, keepdims=True)
    e = np.exp(z)
    return e / e.sum(axis=-1, keepdims=True)


def calibrate(Y, raw, fit_mask):
    cal = {}
    for h in HORIZONS:
        t = f"dir_{h}"
        r = np.flatnonzero(fit_mask & np.isfinite(Y[t]) & np.isfinite(raw[t]).all(1))
        if len(r) >= 50:
            z, y = np.asarray(raw[t], float)[r], Y[t][r].astype(int)
            nll = lambda T: -np.mean(np.log(np.clip(softmax(z / T)[np.arange(len(y)), y], 1e-9, 1)))  # noqa: E731
            cal[f"T_{h}"] = float(minimize_scalar(nll, bounds=(0.05, 20), method="bounded").x)
        t = f"vol_{h}"
        r = np.flatnonzero(fit_mask & np.isfinite(Y[t]) & np.isfinite(raw[t]))
        if len(r) >= 50:
            x, y = np.asarray(raw[t], float)[r], Y[t][r]
            b = float(np.cov(x, y)[0, 1] / max(np.var(x, ddof=1), 1e-12))
            cal[f"vol_ab_{h}"] = (float(y.mean() - b * x.mean()), b)
        t = f"dd_{h}"
        r = np.flatnonzero(fit_mask & np.isfinite(Y[t]) & np.isfinite(raw[t]))
        if len(r) >= 50 and 0 < Y[t][r].sum() < len(r):
            lr_ = LogisticRegression(C=100.0).fit(np.asarray(raw[t], float)[r].reshape(-1, 1), Y[t][r].astype(int))
            cal[f"dd_ab_{h}"] = (float(lr_.intercept_[0]), float(lr_.coef_[0, 0]))
    out = {}
    for h in HORIZONS:
        out[f"dir_{h}"] = softmax(np.asarray(raw[f"dir_{h}"], float) / cal.get(f"T_{h}", 1.0))
        a, b = cal.get(f"vol_ab_{h}", (0.0, 1.0))
        out[f"vol_{h}"] = a + b * np.asarray(raw[f"vol_{h}"], float)
        a, b = cal.get(f"dd_ab_{h}", (0.0, 1.0))
        out[f"dd_{h}"] = 1.0 / (1.0 + np.exp(-(a + b * np.asarray(raw[f"dd_{h}"], float))))
    return out, cal


def prior_raw(Y, fit_mask, n):
    raw = {}
    for h in HORIZONS:
        y = Y[f"dir_{h}"][fit_mask]
        y = y[np.isfinite(y)].astype(int)
        pri = np.bincount(y, minlength=3) / max(1, len(y))
        raw[f"dir_{h}"] = np.tile(np.log(np.clip(pri, 1e-6, 1)), (n, 1))
        raw[f"vol_{h}"] = np.full(n, float(np.nanmean(Y[f"vol_{h}"][fit_mask])))
        q = min(max(float(np.nanmean(Y[f"dd_{h}"][fit_mask])), 1e-4), 1 - 1e-4)
        raw[f"dd_{h}"] = np.full(n, np.log(q / (1 - q)))
    return raw


def primary(task, y, p):
    kind = task.split("_")[0]
    if kind == "dir":
        yi, yh = y.astype(int), np.asarray(p).argmax(1)
        cm = np.bincount(yi * 3 + yh, minlength=9).reshape(3, 3).astype(float)
        tp, cs, rs = np.diag(cm), cm.sum(0), cm.sum(1)
        prec = np.divide(tp, cs, out=np.zeros(3), where=cs > 0)
        rec = np.divide(tp, rs, out=np.zeros(3), where=rs > 0)
        return float(np.divide(2 * prec * rec, prec + rec, out=np.zeros(3), where=(prec + rec) > 0).mean())
    if kind == "vol":
        e = y - p
        return float(1 - (e ** 2).sum() / max(((y - y.mean()) ** 2).sum(), 1e-12))
    yb = y.astype(bool)
    n1, n0 = int(yb.sum()), int((~yb).sum())
    r = rankdata(p)
    return float((r[yb].sum() - n1 * (n1 + 1) / 2) / (n1 * n0))


def score(Y, pred, mask):
    out = {}
    for t in TASKS:
        p = np.asarray(pred[t])
        ok = mask & np.isfinite(Y[t]) & (np.isfinite(p).all(1) if p.ndim == 2 else np.isfinite(p))
        r = np.flatnonzero(ok)
        out[t] = {"value": primary(t, Y[t][r], p[r]), "n": int(len(r))}
    return out


# ----------------------------------------------------------------------------------------------- run
def run(zip_path: Path, spy_ext: Path, v3: Path, out_dir: Path) -> dict:
    t0 = time.time()
    stocks = pd.read_csv(v3 / "results/tables/dataset_stocks.csv")
    tickers = stocks["ticker"].astype(str).tolist()
    sector_of = dict(zip(tickers, stocks["sector"].astype(str)))
    bars_d, bars_h, cal, spy = load_data(zip_path, spy_ext, tickers)
    P = build_panel(bars_d, bars_h, cal, tickers, sector_of)
    vault = Vault.load()
    vault.check_frame(P, "US", "date", "label_end")              # raises if any row touches a protected window
    blocks = P["block"].to_numpy(dtype=object)
    TR, IN, VA, TE = (blocks == b for b in BLOCK_ORDER)
    Y = {t: P[t].to_numpy(dtype=float) for t in TASKS}
    feats = {t: tech_frame(bars_d[t], bars_h[t], spy) for t in tickers}
    cols = list(next(iter(feats.values())).columns)
    tick = P["ticker"].to_numpy(dtype=object)
    X = np.full((len(P), len(cols)), np.nan, dtype=np.float32)
    for t in tickers:
        m = tick == t
        X[m] = feats[t].values[P.loc[m, "t_idx"].to_numpy()]
    fi = {c: i for i, c in enumerate(cols)}
    models = {"prior": prior_raw(Y, TR, len(P))}
    simple = {}
    for kd, fc in SIMPLE_FEATS.items():
        simple.update(fit_heads(Y, X[:, [fi[c] for c in fc]], TR, IN, "linear", tasks=[f"{kd}_{h}" for h in HORIZONS]))
    models["baseline_simple"] = simple
    models["tech_gbm"] = fit_heads(Y, X, TR, IN, "gbm")
    preds, cals = {}, {}
    for mid, raw in models.items():
        preds[mid], cals[mid] = calibrate(Y, raw, IN)
    ours = {mid: {"val": score(Y, preds[mid], VA), "test": score(Y, preds[mid], TE)} for mid in preds}
    ref = {"val": pd.read_csv(v3 / "results/tables/baselines_val.csv"), "test": pd.read_csv(v3 / "results/tables/cv_leaderboard_test.csv")}
    rows = []
    for blk, df in ref.items():
        for mid in preds:
            for t in TASKS:
                hit = df[(df["model"] == mid) & (df["task"] == t)]
                v3v = float(hit["primary"].iloc[0]) if len(hit) else float("nan")
                v3n = int(hit["n"].iloc[0]) if len(hit) and "n" in hit and pd.notna(hit["n"].iloc[0]) else None
                ov = ours[mid][blk][t]["value"]
                d = ov - v3v
                verdict = ("REPRODUCED" if abs(d) <= TOL_EXACT else "APPROXIMATE" if abs(d) <= TOL_APPROX else "NOT REPRODUCED") \
                    if np.isfinite(d) else "NO REFERENCE"
                rows.append({"block": blk, "model": mid, "task": t, "ours": ov, "v3": v3v, "diff": d,
                             "n_ours": ours[mid][blk][t]["n"], "n_v3": v3n, "verdict": verdict})
    cmp_df = pd.DataFrame(rows)
    out_dir.mkdir(parents=True, exist_ok=True)
    cmp_df.to_csv(out_dir / "comparison.csv", index=False)
    summary = {
        "experiment": "GX-R001", "title": "Reproduction of v3 numbers-only baselines", "utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "inputs": {"zip": str(zip_path), "zip_sha256": hashlib.sha256(zip_path.read_bytes()).hexdigest(),
                   "spy_extension": str(spy_ext), "spy_extension_sha256": hashlib.sha256(spy_ext.read_bytes()).hexdigest(),
                   "v3_commit": "37ff0940e34bbda0bd9929cff5dc2d8c51777b77"},
        "panel": {"rows": int(len(P)), **{b: int((blocks == b).sum()) for b in BLOCK_ORDER}, "stocks": len(tickers),
                  "calendar": [str(cal[0].date()), str(cal[-1].date())], "max_information_date": str(P["label_end"].max().date()),
                  "spy_sources": spy["source"].value_counts().to_dict()},
        "criteria": {"reproduced": TOL_EXACT, "approximate": TOL_APPROX},
        "verdicts": cmp_df["verdict"].value_counts().to_dict(),
        "verdicts_by_model": {m: g["verdict"].value_counts().to_dict() for m, g in cmp_df.groupby("model")},
        "max_abs_diff_by_model": {m: float(g["diff"].abs().max()) for m, g in cmp_df.groupby("model")},
        "calibration": cals,
        "environment": {"python": platform.python_version(), "lightgbm": lgb.__version__, "sklearn": sklearn.__version__,
                        "numpy": np.__version__, "pandas": pd.__version__, "machine": platform.machine(), "cpu_only": True},
        "runtime_s": round(time.time() - t0, 1),
    }
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=1, default=str), encoding="utf-8")
    return summary


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--zip", required=True)
    ap.add_argument("--spy-ext", required=True)
    ap.add_argument("--v3", required=True)
    ap.add_argument("--out", default=str(repo_root() / "research/reports/G0/GX-R001_v3_numeric_baselines"))
    a = ap.parse_args()
    s = run(Path(a.zip), Path(a.spy_ext), Path(a.v3), Path(a.out))
    print(json.dumps({k: s[k] for k in ("panel", "verdicts", "verdicts_by_model", "max_abs_diff_by_model", "runtime_s")}, indent=1))


if __name__ == "__main__":
    main()
