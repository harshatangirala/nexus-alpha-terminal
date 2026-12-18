"""Data-source and preparation nodes."""
from __future__ import annotations

import numpy as np
import pandas as pd

from .engine import op
from .panel import FlowError, Panel, cs_rank, cs_zscore, epoch_s, f32


def _feats(p: Panel, spec: str) -> list[str]:
    if not spec or spec.strip().lower() == "auto":
        return p.features()
    names = [s.strip() for s in spec.split(",") if s.strip()]
    p.need(*names)
    return names


def _ints(spec: str, lo: int = 1, hi: int = 100000) -> list[int]:
    out = []
    for s in str(spec).replace(";", ",").split(","):
        s = s.strip()
        if s:
            try:
                v = int(float(s))
            except ValueError as exc:
                raise FlowError(f"not a number: {s!r}") from exc
            if lo <= v <= hi:
                out.append(v)
    return sorted(set(out))


# ====================================================================== sources
@op("src.daily")
def src_daily(ctx, ins, p):
    pan = ctx.sources.daily(p["source"], p["universe"], p["custom"], p["start"] or None, p["end"] or None, p["adjust"],
                            p["min_bars"], log=ctx.log)
    ctx.summary(f"{pan.N} stocks · {pan.T} sessions · {pan.date_str(0)} → {pan.date_str(pan.T - 1)}")
    return {"out": pan}


@op("src.index")
def src_index(ctx, ins, p):
    names = p["names"] or ["NIFTY 50"]
    pan = ctx.sources.indices(names, p["source"], p["start"] or None, p["end"] or None)
    miss = [n for n in names if n not in pan.syms]
    if miss:
        ctx.log(f"not available in this source: {', '.join(miss)}")
    ctx.summary(f"{pan.N} indices · {pan.T} sessions")
    return {"out": pan}


@op("src.intraday")
def src_intraday(ctx, ins, p):
    pan = ctx.sources.intraday(p["universe"], p["custom"], p["days"])
    ctx.summary(f"{pan.N} stocks · {pan.T} bars (5 min)")
    return {"out": pan}


@op("src.news")
def src_news(ctx, ins, p):
    df = ctx.sources.news(p["days"], p["categories"], p["sentiment"], p["mapped_only"])
    if df.empty:
        raise FlowError("no headlines match (the store starts on 2026-12-02)")
    ctx.summary(f"{len(df)} headlines · {df['sym'].nunique()} stocks")
    counts = df["sentiment"].fillna("none").value_counts()
    ctx.view("metrics", "Headlines", items=[{"label": "Headlines", "value": len(df)}, {"label": "Stocks", "value": int(df["sym"].nunique())},
                                           {"label": "From", "value": df["ist"].min()}, {"label": "To", "value": df["ist"].max()}])
    ctx.view("bar", "Provider sentiment", labels=list(counts.index), series=[{"name": "headlines", "values": counts.values.tolist()}])
    ctx.view("table", "Latest headlines", columns=["ist", "sym", "category", "sentiment", "title"],
             rows=df.sort_values("ts", ascending=False)[["ist", "sym", "category", "sentiment", "title"]].head(200).fillna("").values.tolist(), total=len(df))
    return {"out": df}


@op("src.snapshot")
def src_snapshot(ctx, ins, p):
    pan = ctx.sources.snapshot()
    ctx.summary(f"{pan.N} stocks live")
    return {"out": pan}


# ====================================================================== prepare
@op("prep.liquidity")
def prep_liquidity(ctx, ins, p):
    pan: Panel = ins["in"]
    pan.need("close", "volume")
    val = pan.df("close") * pan.df("volume") / 1e7          # ₹ crore
    med = val.rolling(p["window"], min_periods=max(3, p["window"] // 2)).median().shift(1)   # known before the day trades
    ok = (med >= p["min_value_cr"]).to_numpy().copy()
    ok &= (pan.df("close").shift(1) >= p["min_price"]).to_numpy()
    if p["top_n"] > 0:
        rk = med.rank(axis=1, ascending=False).to_numpy()
        ok &= rk <= p["top_n"]
    keep_cols = ok.any(0)
    out = pan.with_fields({"tradable": np.where(ok, 1.0, np.nan).astype(np.float32)})
    out = out.subset(cols=np.nonzero(keep_cols)[0])
    per_day = np.nansum(out.f["tradable"], 1)
    ctx.summary(f"{out.N} stocks ever tradable · median {int(np.median(per_day[per_day > 0])) if (per_day > 0).any() else 0} per day")
    ctx.log("Rows where 'tradable' is NaN are excluded by Rank -> portfolio and the backtests; models still see them unless filtered.")
    return {"out": out}


@op("prep.dates")
def prep_dates(ctx, ins, p):
    pan: Panel = ins["in"]
    m = np.ones(pan.T, bool)
    idx = pan.index()
    if p["start"]:
        m &= idx >= pd.Timestamp(p["start"])
    if p["end"]:
        m &= idx <= pd.Timestamp(p["end"])
    if not m.any():
        raise FlowError("no session in that range")
    return {"out": pan.subset(rows=np.nonzero(m)[0])}


@op("prep.symbols")
def prep_symbols(ctx, ins, p):
    pan: Panel = ins["in"]
    syms = {s.strip().upper() for s in p["symbols"].split(",") if s.strip()}
    secs = {s.strip().lower() for s in p["sectors"].split(",") if s.strip()}
    buckets = set(p["buckets"])
    match = []
    for s in pan.syms:
        m = pan.meta.get(s, {})
        hit = True
        if syms:
            hit &= s in syms
        if secs:
            hit &= str(m.get("industry", "")).lower() in secs
        if buckets:
            hit &= m.get("bucket") in buckets
        if p["fno"] != "any":
            hit &= bool(m.get("fno")) == (p["fno"] == "yes")
        match.append(hit)
    match = np.array(match)
    keep = match if p["mode"] == "keep" else ~match
    cols = np.nonzero(keep)[0]
    if p["sample"] and len(cols) > p["sample"]:
        rng = np.random.default_rng(p["seed"])
        cols = np.sort(rng.choice(cols, p["sample"], replace=False))
    if not len(cols):
        raise FlowError("no symbol left after the filter")
    return {"out": pan.subset(cols=cols)}


@op("prep.missing")
def prep_missing(ctx, ins, p):
    pan: Panel = ins["in"]
    feats = _feats(pan, p["features"])
    if p["method"] == "drop_syms":
        miss = np.mean([~np.isfinite(pan.f[k]) for k in feats], axis=0).mean(0) if feats else np.zeros(pan.N)
        cols = np.nonzero(miss <= p["max_missing"])[0]
        ctx.log(f"dropped {pan.N - len(cols)} symbols")
        return {"out": pan.subset(cols=cols)}
    new = {}
    for k in feats:
        a = pan.f[k]
        if p["method"] == "ffill":
            new[k] = pd.DataFrame(a).ffill(limit=p["limit"]).to_numpy(np.float32)
        elif p["method"] == "zero":
            new[k] = np.where(np.isfinite(a), a, 0).astype(np.float32)
        else:
            med = np.nanmedian(np.where(np.isfinite(a), a, np.nan), axis=1, keepdims=True)
            new[k] = np.where(np.isfinite(a), a, med).astype(np.float32)
    return {"out": pan.with_fields(new)}


@op("prep.winsorize")
def prep_winsorize(ctx, ins, p):
    pan: Panel = ins["in"]
    feats = _feats(pan, p["features"])
    new = {}
    for k in feats:
        a = pan.f[k]
        if p["scope"] == "global":
            lo, hi = np.nanquantile(a, [p["lower"], p["upper"]])
            new[k] = np.clip(a, lo, hi)
        else:
            lo = np.nanquantile(a, p["lower"], axis=1, keepdims=True)
            hi = np.nanquantile(a, p["upper"], axis=1, keepdims=True)
            new[k] = np.clip(a, lo, hi)
    if p["scope"] == "global":
        ctx.log("global winsorizing uses the whole sample's quantiles (slight look-ahead); per-date is point-in-time")
    return {"out": pan.with_fields(new)}


@op("prep.normalize")
def prep_normalize(ctx, ins, p):
    pan: Panel = ins["in"]
    feats = _feats(pan, p["features"])
    new = {}
    w = p["window"]
    for k in feats:
        a = pan.f[k]
        if p["method"] == "rank":
            v = cs_rank(a)
        elif p["method"] == "zscore":
            v = cs_zscore(a)
        elif p["method"] == "ts_zscore":
            df = pd.DataFrame(a)
            r = df.rolling(w, min_periods=max(10, w // 4))
            v = ((df - r.mean()) / r.std()).to_numpy(np.float32)
        else:
            df = pd.DataFrame(a)
            r = df.rolling(w, min_periods=max(10, w // 4))
            lo, hi = r.min(), r.max()
            v = ((df - lo) / (hi - lo).replace(0, np.nan)).to_numpy(np.float32)
        new[k + p["suffix"]] = v
    return {"out": pan.with_fields(new)}


@op("prep.resample")
def prep_resample(ctx, ins, p):
    pan: Panel = ins["in"]
    pan.need("close")
    rule = {"W": "W-FRI", "M": "ME"}[p["rule"]]
    idx = pan.index()
    agg = {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}
    out_f = {}
    new_idx = None
    for k, how in agg.items():
        if k not in pan.f:
            continue
        df = pd.DataFrame(pan.f[k], index=idx)
        r = df.resample(rule)
        got = getattr(r, how)()
        if how == "sum":
            got = got.where(df.notna().resample(rule).sum() > 0)
        # stamp each bar with its last actual trading date
        last_dates = pd.Series(idx, index=idx).resample(rule).last()
        got.index = last_dates.reindex(got.index).values
        got = got[got.index.notna()]
        new_idx = got.index
        out_f[k] = got.to_numpy(np.float32)
    dates = epoch_s(new_idx)
    bench = {}
    for name, b in pan.bench.items():
        s = pd.Series(b, index=idx).resample(rule).last()
        bench[name] = f32(s.to_numpy()[: len(dates)])
    out = Panel(dates, list(pan.syms), out_f, pan.meta, bench, {**pan.info, "freq": p["rule"]})
    out.info.pop("_split", None)
    out.info.pop("_label", None)
    ctx.summary(f"{out.T} {('weekly' if p['rule'] == 'W' else 'monthly')} bars × {out.N}")
    return {"out": out}


def _rolling(a: np.ndarray, k: int, how: str) -> np.ndarray:
    df = pd.DataFrame(a).rolling(k, min_periods=max(1, k // 2))
    return getattr(df, how)().to_numpy(np.float32)


@op("prep.math")
def prep_math(ctx, ins, p):
    pan: Panel = ins["in"]
    name = p["name"].strip() or "formula"
    pan.need(p["a"])
    a = pan.f[p["a"]].astype(np.float64)
    o, k = p["op"], p["k"]
    with np.errstate(divide="ignore", invalid="ignore"):
        if o in ("add", "sub", "mul", "div"):
            b_name = p["b"].strip()
            try:
                b = np.float64(float(b_name)) if b_name and b_name not in pan.f else pan.f[b_name].astype(np.float64)
            except (KeyError, ValueError) as exc:
                raise FlowError(f"field b {b_name!r} not found") from exc
            v = {"add": a + b, "sub": a - b, "mul": a * b, "div": a / np.where(b == 0, np.nan, b)}[o]
        elif o == "log":
            v = np.log(np.where(a > 0, a, np.nan))
        elif o == "abs":
            v = np.abs(a)
        elif o == "sign":
            v = np.sign(a)
        elif o == "lag":
            v = pd.DataFrame(a).shift(k).to_numpy()
        elif o == "diff":
            v = pd.DataFrame(a).diff(k).to_numpy()
        elif o == "pct":
            v = pd.DataFrame(a).pct_change(k, fill_method=None).to_numpy()
        elif o == "rank":
            v = cs_rank(a)
        elif o == "zscore":
            v = cs_zscore(a)
        else:
            v = _rolling(a, k, o)
    v = np.where(np.isfinite(v), v, np.nan)
    return {"out": pan.with_fields({name: v})}


@op("prep.select")
def prep_select(ctx, ins, p):
    pan: Panel = ins["in"]
    names = [s.strip() for s in p["fields"].split(",") if s.strip()]
    if p["mode"] == "keep":
        pan.need(*names)
        keep = set(names) | ({"close"} & set(pan.f))
        out = pan.copy()
        out.f = {k: v for k, v in pan.f.items() if k in keep}
        return {"out": out}
    return {"out": pan.with_fields({}, drop=names)}


@op("prep.merge")
def prep_merge(ctx, ins, p):
    a: Panel = ins["a"]
    b: Panel = ins["b"]
    if p["how"] == "inner":
        dates = np.intersect1d(a.dates, b.dates)
        syms = [s for s in a.syms if s in set(b.syms)]
        if not len(dates) or not syms:
            raise FlowError("the panels share no dates or no symbols")
        ai = np.searchsorted(a.dates, dates)
        aj = [a.syms.index(s) for s in syms]
        base = a.subset(rows=ai, cols=aj)
    else:
        base = a.copy()
        dates, syms = a.dates, a.syms
    bi = pd.Index(b.dates).get_indexer(dates)
    bj = pd.Index(b.syms).get_indexer(syms)
    new = {}
    single = b.N == 1 and b.syms[0] not in syms      # e.g. an index panel: broadcast its fields to every stock
    for k, v in b.f.items():
        name = p["prefix"] + k
        if name in base.f and not p["prefix"]:
            name = f"b_{k}"
        out = np.full((len(dates), len(syms)), np.nan, np.float32)
        ok_r = bi >= 0
        if single:
            out[ok_r, :] = v[bi[ok_r], 0][:, None]
        else:
            ok_c = bj >= 0
            out[np.ix_(ok_r, ok_c)] = v[np.ix_(bi[ok_r], bj[ok_c])]
        new[name] = out
    if single:
        ctx.log(f"B has one series ({b.syms[0]}): its fields are broadcast to every symbol")
    for name, s in b.bench.items():
        if name not in base.bench:
            vv = np.full(len(dates), np.nan, np.float32)
            vv[bi >= 0] = s[bi[bi >= 0]]
            base.bench[name] = vv
    return {"out": base.with_fields(new)}
