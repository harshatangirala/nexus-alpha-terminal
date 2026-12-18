"""Feature, target and validation nodes. Every feature at date t uses data up to and including t only."""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

from .engine import op
from .ops_data import _ints
from .panel import FlowError, Panel, cs_rank, f32

ANN = math.sqrt(252.0)


def _df(p: Panel, k: str) -> pd.DataFrame:
    p.need(k)
    return pd.DataFrame(p.f[k].astype(np.float64))


def _bench_df(p: Panel, like: pd.DataFrame, name: str = "NIFTY") -> pd.DataFrame | None:
    b = p.bench.get(name)
    if b is None:
        return None
    return pd.DataFrame(np.repeat(b.astype(np.float64)[:, None], like.shape[1], 1))


def _wilder(df: pd.DataFrame, n: int) -> pd.DataFrame:
    return df.ewm(alpha=1.0 / n, adjust=False, min_periods=n).mean()


def _out(df) -> np.ndarray:
    a = np.asarray(df, dtype=np.float64)
    return np.where(np.isfinite(a), a, np.nan).astype(np.float32)


# ====================================================================== features
@op("feat.returns")
def feat_returns(ctx, ins, p):
    pan: Panel = ins["in"]
    c = _df(pan, "close")
    s = p["skip"]
    b = _bench_df(pan, c) if p["excess"] else None
    if p["excess"] and b is None:
        raise FlowError("excess returns need the NIFTY benchmark (Daily prices attaches it)")
    new = {}
    for w in _ints(p["windows"], 1, 2000):
        num, den = c.shift(s), c.shift(s + w)
        r = np.log(num / den) if p["log"] else num / den - 1
        if b is not None:
            br = np.log(b.shift(s) / b.shift(s + w)) if p["log"] else b.shift(s) / b.shift(s + w) - 1
            r = r - br
        new[f"ret_{w}" + (f"_{s}" if s else "") + ("_x" if p["excess"] else "")] = _out(r)
    return {"out": pan.with_fields(new)}


@op("feat.volatility")
def feat_volatility(ctx, ins, p):
    pan: Panel = ins["in"]
    c = _df(pan, "close")
    r = np.log(c / c.shift(1))
    new = {}
    wins = _ints(p["windows"], 2, 2000)
    for w in wins:
        new[f"vol_{w}"] = _out(r.rolling(w, min_periods=max(2, w // 2)).std() * ANN)
    if p["atr"] and "high" in pan.f and "low" in pan.f:
        h, lo = _df(pan, "high"), _df(pan, "low")
        pc = c.shift(1)
        tr = pd.concat([h - lo, (h - pc).abs(), (lo - pc).abs()]).groupby(level=0).max()
        new["atr_pct"] = _out(_wilder(tr, p["atr"]) / c)
    w0 = wins[0] if wins else 20
    if p["range_est"] and {"high", "low", "open"} <= set(pan.f):
        h, lo, o = _df(pan, "high"), _df(pan, "low"), _df(pan, "open")
        hl = np.log(h / lo) ** 2
        new[f"park_{w0}"] = _out(np.sqrt(hl.rolling(w0, min_periods=w0 // 2).mean() / (4 * math.log(2))) * ANN)
        gk = 0.5 * hl - (2 * math.log(2) - 1) * np.log(c / o) ** 2
        new[f"gk_{w0}"] = _out(np.sqrt(gk.clip(lower=0).rolling(w0, min_periods=w0 // 2).mean()) * ANN)
    if p["downside"]:
        new[f"dvol_{w0}"] = _out(r.clip(upper=0).rolling(w0, min_periods=w0 // 2).std() * ANN)
    return {"out": pan.with_fields(new)}


def rsi(c: pd.DataFrame, n: int) -> pd.DataFrame:
    d = c.diff()
    up, dn = _wilder(d.clip(lower=0), n), _wilder(-d.clip(upper=0), n)
    return 100 - 100 / (1 + up / dn.replace(0, np.nan))


@op("feat.technical")
def feat_technical(ctx, ins, p):
    pan: Panel = ins["in"]
    c = _df(pan, "close")
    have_hl = "high" in pan.f and "low" in pan.f
    h = _df(pan, "high") if have_hl else c
    lo = _df(pan, "low") if have_hl else c
    v = _df(pan, "volume") if "volume" in pan.f else None
    n, bb = p["n"], p["bb"]
    new = {}
    ind = set(p["indicators"])
    if "rsi" in ind:
        new["rsi"] = _out(rsi(c, n))
    if "macd" in ind:
        m = c.ewm(span=12, adjust=False).mean() - c.ewm(span=26, adjust=False).mean()
        new["macd_hist"] = _out((m - m.ewm(span=9, adjust=False).mean()) / c)
    if "bbp" in ind:
        ma, sd = c.rolling(bb).mean(), c.rolling(bb).std()
        new["bb_pctb"] = _out((c - (ma - 2 * sd)) / (4 * sd).replace(0, np.nan))
    hh, ll = h.rolling(n).max(), lo.rolling(n).min()
    if "stoch" in ind:
        new["stoch_k"] = _out(100 * (c - ll) / (hh - ll).replace(0, np.nan))
    if "willr" in ind:
        new["willr"] = _out(-100 * (hh - c) / (hh - ll).replace(0, np.nan))
    if "cci" in ind:
        tp = (h + lo + c) / 3
        # mean absolute deviation approximated by 0.7979 x rolling std (exact for normal data, avoids a slow apply)
        new["cci"] = _out((tp - tp.rolling(n).mean()) / (0.015 * 0.7979 * tp.rolling(n).std()).replace(0, np.nan))
    if "adx" in ind and have_hl:
        upm, dnm = h.diff(), -lo.diff()
        pdm = upm.where((upm > dnm) & (upm > 0), 0.0)
        ndm = dnm.where((dnm > upm) & (dnm > 0), 0.0)
        pc = c.shift(1)
        tr = pd.concat([h - lo, (h - pc).abs(), (lo - pc).abs()]).groupby(level=0).max()
        atr = _wilder(tr, n)
        pdi, ndi = 100 * _wilder(pdm, n) / atr, 100 * _wilder(ndm, n) / atr
        dx = 100 * (pdi - ndi).abs() / (pdi + ndi).replace(0, np.nan)
        new["adx"] = _out(_wilder(dx, n))
        new["di_diff"] = _out(pdi - ndi)
    if "mfi" in ind and v is not None:
        tp = (h + lo + c) / 3
        mf = tp * v
        pos = mf.where(tp > tp.shift(1), 0.0).rolling(n).sum()
        neg = mf.where(tp < tp.shift(1), 0.0).rolling(n).sum()
        new["mfi"] = _out(100 - 100 / (1 + pos / neg.replace(0, np.nan)))
    if "obv" in ind and v is not None:
        obv = (np.sign(c.diff()).fillna(0) * v.fillna(0)).cumsum()
        new["obv_slope"] = _out((obv - obv.shift(20)) / (v.rolling(20).mean() * 20).replace(0, np.nan))
    if "donchian" in ind:
        H, L = h.rolling(bb).max(), lo.rolling(bb).min()
        new["donch_pos"] = _out((c - L) / (H - L).replace(0, np.nan))
    if "w52" in ind:
        new["dist_52h"] = _out(c / h.rolling(250, min_periods=120).max() - 1)
        new["dist_52l"] = _out(c / lo.rolling(250, min_periods=120).min() - 1)
    if "roc" in ind:
        new[f"roc_{n}"] = _out(c / c.shift(n) - 1)
    return {"out": pan.with_fields(new)}


@op("feat.trend")
def feat_trend(ctx, ins, p):
    pan: Panel = ins["in"]
    c = _df(pan, "close")
    kind = p["kind"]

    def ma(w: int) -> pd.DataFrame:
        return c.rolling(w, min_periods=max(2, int(w * 0.8))).mean() if kind == "sma" else c.ewm(span=w, adjust=False, min_periods=w).mean()

    new = {}
    for w in _ints(p["windows"], 2, 2000):
        new[f"{kind}_{w}_dist"] = _out(c / ma(w) - 1)
    pair = _ints(p["cross"], 2, 2000) if p["cross"].strip() else []
    if len(pair) == 2:
        f, s = pair
        mf, ms = ma(f), ma(s)
        new[f"{kind}_{f}_{s}_cross"] = _out(np.sign(mf - ms).where(mf.notna() & ms.notna()))
        new[f"{kind}_{f}_{s}_spread"] = _out(mf / ms - 1)
    return {"out": pan.with_fields(new)}


@op("feat.volume")
def feat_volume(ctx, ins, p):
    pan: Panel = ins["in"]
    c, v = _df(pan, "close"), _df(pan, "volume")
    w = p["window"]
    r = c / c.shift(1) - 1
    val = c * v
    new = {
        f"rvol_{w}": _out(v / v.rolling(w, min_periods=w // 2).mean().shift(1)),
        "log_value": _out(np.log1p(val.rolling(w, min_periods=w // 2).median() / 1e7)),
        "amihud": _out(np.log1p(1e9 * (r.abs() / val.replace(0, np.nan)).rolling(w, min_periods=w // 2).mean())),
        "vol_z": _out((v - v.rolling(w).mean()) / v.rolling(w).std().replace(0, np.nan)),
        "upvol_share": _out(v.where(r > 0, 0.0).rolling(w).sum() / v.rolling(w).sum().replace(0, np.nan)),
    }
    return {"out": pan.with_fields(new)}


@op("feat.beta")
def feat_beta(ctx, ins, p):
    pan: Panel = ins["in"]
    c = _df(pan, "close")
    b = _bench_df(pan, c)
    if b is None:
        raise FlowError("beta needs the NIFTY benchmark (Daily prices attaches it)")
    w = p["window"]
    ri, rm = np.log(c / c.shift(1)), np.log(b / b.shift(1))
    rm = rm.where(ri.notna())
    mp = max(10, w // 2)
    mi, mm = ri.rolling(w, min_periods=mp).mean(), rm.rolling(w, min_periods=mp).mean()
    cov = (ri * rm).rolling(w, min_periods=mp).mean() - mi * mm
    vm = (rm * rm).rolling(w, min_periods=mp).mean() - mm * mm
    vi = (ri * ri).rolling(w, min_periods=mp).mean() - mi * mi
    beta = cov / vm.replace(0, np.nan)
    corr = cov / np.sqrt(vm * vi).replace(0, np.nan)
    ivol = np.sqrt((vi - beta ** 2 * vm).clip(lower=0)) * ANN
    return {"out": pan.with_fields({f"beta_{w}": _out(beta), f"corr_{w}": _out(corr), f"ivol_{w}": _out(ivol)})}


@op("feat.market")
def feat_market(ctx, ins, p):
    pan: Panel = ins["in"]
    c = _df(pan, "close")
    T, N = pan.T, pan.N
    new = {}

    def bc(x) -> np.ndarray:
        return np.repeat(np.asarray(x, np.float32)[:, None], N, 1)

    b = pan.bench.get("NIFTY")
    if b is not None:
        bs = pd.Series(b.astype(np.float64))
        new["mkt_trend"] = bc(bs / bs.rolling(200, min_periods=150).mean() - 1)
        new["mkt_ret20"] = bc(bs / bs.shift(20) - 1)
        new["mkt_vol20"] = bc(np.log(bs / bs.shift(1)).rolling(20).std() * ANN)
    vix = pan.bench.get("INDIAVIX")
    if vix is not None:
        vs = pd.Series(vix.astype(np.float64))
        new["vix"] = bc(vs)
        new["vix_chg5"] = bc(vs / vs.shift(5) - 1)
    w = p["window"]
    above = (c > c.rolling(w, min_periods=w // 2).mean()).where(c.notna())
    new["breadth"] = bc(above.mean(axis=1))
    r = c / c.shift(1) - 1
    new["dispersion"] = bc(r.std(axis=1).rolling(20, min_periods=5).mean())
    if not new:
        raise FlowError("nothing to compute")
    return {"out": pan.with_fields(new)}


@op("feat.relative")
def feat_relative(ctx, ins, p):
    pan: Panel = ins["in"]
    c = _df(pan, "close")
    w = p["window"]
    r = c / c.shift(w) - 1
    if p["vs"] == "market":
        rel = r.sub(r.mean(axis=1), axis=0)
    else:
        sec = pd.Series([pan.meta.get(s, {}).get("industry") or "?" for s in pan.syms])
        rel = r.copy()
        for name, cols in sec.groupby(sec).groups.items():
            cols = list(cols)
            m = r.iloc[:, cols].mean(axis=1)
            rel.iloc[:, cols] = r.iloc[:, cols].sub(m, axis=0)
    return {"out": pan.with_fields({f"rs_{p['vs']}_{w}": _out(rel)})}


@op("feat.calendar")
def feat_calendar(ctx, ins, p):
    pan: Panel = ins["in"]
    idx = pan.index()
    N = pan.N
    ym = idx.year * 12 + idx.month
    s = pd.Series(np.arange(len(idx)), index=idx)
    pos = s.groupby(ym).cumcount().to_numpy()
    size = s.groupby(ym).transform("size").to_numpy()
    to_end = size - 1 - pos
    tom = ((pos <= 2) | (to_end <= 1)).astype(np.float32)

    def bc(x) -> np.ndarray:
        return np.repeat(np.asarray(x, np.float32)[:, None], N, 1)

    return {"out": pan.with_fields({"dow": bc(idx.dayofweek), "month": bc(idx.month), "turn_of_month": bc(tom), "days_to_month_end": bc(to_end)})}


@op("feat.lags")
def feat_lags(ctx, ins, p):
    pan: Panel = ins["in"]
    names = [s.strip() for s in p["fields"].split(",") if s.strip()] or pan.features()[:10]
    pan.need(*names)
    new = {}
    for k in names:
        for L in _ints(p["lags"], 1, 1000):
            new[f"{k}_lag{L}"] = pd.DataFrame(pan.f[k]).shift(L).to_numpy(np.float32)
    return {"out": pan.with_fields(new)}


# ====================================================================== targets
def forward_returns(pan: Panel, h: int, entry: str) -> np.ndarray:
    c = pan.f["close"].astype(np.float64)
    T = pan.T
    fwd = np.full_like(c, np.nan)
    if entry == "next_open" and "open" in pan.f:
        o = pan.f["open"].astype(np.float64)
        if T > h:
            with np.errstate(divide="ignore", invalid="ignore"):
                fwd[: T - h] = c[h:] / o[1: T - h + 1] - 1
    elif T > h:
        with np.errstate(divide="ignore", invalid="ignore"):
            fwd[: T - h] = c[h:] / c[: T - h] - 1
    return np.where(np.isfinite(fwd), fwd, np.nan)


@op("label.forward")
def label_forward(ctx, ins, p):
    pan: Panel = ins["in"]
    pan.need("close")
    h = p["horizon"]
    fwd = forward_returns(pan, h, p["entry"])
    tgt = p["target"]
    bfwd = None
    if tgt in ("excess", "excess_up"):
        b = pan.bench.get("NIFTY")
        if b is None:
            raise FlowError("excess targets need the NIFTY benchmark")
        bb = b.astype(np.float64)
        bfwd = np.full(pan.T, np.nan)
        if pan.T > h:
            bfwd[: pan.T - h] = bb[h:] / bb[: pan.T - h] - 1
        bfwd = bfwd[:, None]
    trad = pan.f.get("tradable")
    fin = np.isfinite(fwd) & (np.isfinite(trad) if trad is not None else True)
    if tgt == "topq":
        fm = np.where(fin, fwd, np.nan)
        rk = cs_rank(fm)
        y = np.where(fin, (rk >= 1 - p["quantile"]).astype(np.float32), np.nan)
        task = "classification"
    elif tgt == "up":
        y = np.where(fin, (fwd > p["hurdle_bps"] / 1e4).astype(np.float32), np.nan)
        task = "classification"
    elif tgt == "excess_up":
        y = np.where(fin, ((fwd - bfwd) > 0).astype(np.float32), np.nan)
        task = "classification"
    elif tgt == "excess":
        y = np.where(fin, fwd - bfwd, np.nan)
        task = "regression"
    else:
        y = np.where(fin, fwd, np.nan)
        task = "regression"
    out = pan.with_fields({"label": y, "fwd_ret": fwd})
    out.info["_label"] = {"h": h, "target": tgt, "task": task, "entry": p["entry"]}
    lab = np.isfinite(y)
    base = float(np.nanmean(y[lab])) if lab.any() else float("nan")
    ctx.summary(f"{task} · h={h} · {int(lab.sum()):,} labelled rows" + (f" · base rate {base:.1%}" if task == "classification" else ""))
    return {"out": out}


def triple_barrier(c: np.ndarray, hi: np.ndarray, lo: np.ndarray, vol: np.ndarray, pt: float, sl: float, h: int,
                   timeout: str = "zero"):
    """Returns label (1 = take-profit first, 0 = stop first), exit return, holding sessions. Same-day tie: stop.
    A time exit is labelled 0 ("zero"), by the sign of its return ("sign") or left unlabelled ("drop")."""
    T, N = c.shape
    k = np.sqrt(h)
    up = c * np.exp(pt * vol * k)
    dn = c * np.exp(-sl * vol * k)
    label = np.full((T, N), np.nan)
    ret = np.full((T, N), np.nan)
    hold = np.full((T, N), np.nan)
    done = ~(np.isfinite(c) & np.isfinite(vol) & (vol > 0))
    for j in range(1, h + 1):
        if j >= T:
            break
        H, L, C = hi[j:], lo[j:], c[j:]
        rows = slice(0, T - j)
        d = done[rows]
        hit_dn = (~d) & (L <= dn[rows])
        hit_up = (~d) & (H >= up[rows]) & ~hit_dn
        label[rows][hit_dn] = 0
        ret[rows][hit_dn] = dn[rows][hit_dn] / c[rows][hit_dn] - 1
        hold[rows][hit_dn] = j
        label[rows][hit_up] = 1
        ret[rows][hit_up] = up[rows][hit_up] / c[rows][hit_up] - 1
        hold[rows][hit_up] = j
        done[rows] |= hit_dn | hit_up
        if j == h:
            tm = (~done[rows]) & np.isfinite(C)
            if timeout == "sign":
                label[rows][tm] = (C[tm] > c[rows][tm]).astype(float)
            elif timeout == "zero":
                label[rows][tm] = 0
            ret[rows][tm] = C[tm] / c[rows][tm] - 1
            hold[rows][tm] = j
    return label, ret, hold


@op("label.barrier")
def label_barrier(ctx, ins, p):
    pan: Panel = ins["in"]
    pan.need("close", "high", "low")
    c = pan.f["close"].astype(np.float64)
    r = np.log(pd.DataFrame(c) / pd.DataFrame(c).shift(1))
    vol = r.rolling(p["vol_window"], min_periods=p["vol_window"] // 2).std().to_numpy()
    lab, ret, hold = triple_barrier(c, pan.f["high"].astype(np.float64), pan.f["low"].astype(np.float64), vol, p["pt"], p["sl"], p["horizon"],
                                    p.get("timeout", "sign"))
    out = pan.with_fields({"label": lab, "fwd_ret": ret, "hold": hold})
    out.info["_label"] = {"h": p["horizon"], "target": "barrier", "task": "classification", "entry": "close"}
    fin = np.isfinite(lab)
    tm = np.isfinite(hold) & (hold == p["horizon"])
    ctx.log(f"time exits {np.nanmean(tm[np.isfinite(hold)]):.0%} of labelled rows (labelled '{p.get('timeout', 'sign')}'). "
            "With mostly time exits and timeout = 0, the target measures whether a barrier is reachable at all, which is "
            "a volatility question, not direction.")
    ctx.summary(f"barrier · {int(fin.sum()):,} rows · positive {np.nanmean(lab[fin]):.1%}")
    return {"out": out}


# ====================================================================== validation
def _last_labelled(pan: Panel) -> int:
    if "label" not in pan.f:
        raise FlowError("add a target node (Forward return / Triple barrier) before the split")
    cnt = np.isfinite(pan.f["label"]).sum(1)
    nz = np.nonzero(cnt)[0]
    if not len(nz):
        raise FlowError("the target has no labelled rows")
    return int(nz[-1]) + 1


def _embargo(pan: Panel, e: int) -> int:
    return int(pan.info.get("_label", {}).get("h", 5)) if e < 0 else e


@op("split.time")
def split_time(ctx, ins, p):
    pan: Panel = ins["in"]
    L = _last_labelled(pan)
    emb = _embargo(pan, p["embargo"])
    if p["cutoff"]:
        cut = int(np.searchsorted(pan.dates, int(pd.Timestamp(p["cutoff"]).timestamp())))
    else:
        cut = int(L * p["train_frac"])
    if cut - emb < 20 or cut >= L:
        raise FlowError("the split leaves too little training or test data")
    folds = [{"train": [0, cut - emb], "test": [cut, pan.T]}]
    out = pan.copy()
    out.info["_split"] = {"kind": "time", "folds": folds, "desc": f"train → {pan.date_str(cut - emb - 1)} · test {pan.date_str(cut)} → · embargo {emb}"}
    ctx.summary(f"train {cut - emb} · test {L - cut} sessions · embargo {emb}")
    return {"out": out}


@op("split.walk")
def split_walk(ctx, ins, p):
    pan: Panel = ins["in"]
    L = _last_labelled(pan)
    emb = _embargo(pan, p["embargo"])
    start = p["min_train"] + emb
    if start >= L - p["folds"]:
        raise FlowError(f"not enough history: {L} labelled sessions, need more than min_train + embargo = {start}")
    edges = np.linspace(start, L, p["folds"] + 1).astype(int)
    folds = []
    for i in range(p["folds"]):
        s, e = int(edges[i]), int(edges[i + 1]) if i < p["folds"] - 1 else pan.T
        te = s - emb
        ts = 0 if p["window"] == "expanding" else max(0, te - p["rolling_len"])
        folds.append({"train": [ts, te], "test": [s, e]})
    out = pan.copy()
    out.info["_split"] = {"kind": "walk-forward", "folds": folds,
                          "desc": f"{p['folds']} folds · {p['window']} · embargo {emb} · OOS from {pan.date_str(int(edges[0]))}"}
    ctx.view("table", "Folds", columns=["fold", "train from", "train to", "test from", "test to", "test sessions"],
             rows=[[i + 1, pan.date_str(f["train"][0]), pan.date_str(f["train"][1] - 1), pan.date_str(f["test"][0]),
                    pan.date_str(min(f["test"][1], L) - 1), min(f["test"][1], L) - f["test"][0]] for i, f in enumerate(folds)])
    ctx.summary(f"{p['folds']} walk-forward folds · OOS {L - int(edges[0])} sessions")
    return {"out": out}


def folds_of(pan: Panel) -> list[dict]:
    sp = pan.info.get("_split")
    if sp:
        return sp["folds"]
    L = _last_labelled(pan)
    emb = int(pan.info.get("_label", {}).get("h", 5))
    cut = int(L * 0.7)
    return [{"train": [0, max(1, cut - emb)], "test": [cut, pan.T]}]


__all__ = ["folds_of", "forward_returns", "triple_barrier", "rsi", "f32"]
