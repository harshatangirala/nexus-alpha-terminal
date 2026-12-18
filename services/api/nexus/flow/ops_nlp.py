"""Pretrained language-model nodes: sentiment (FinBERT & co.), zero-shot event tags, embeddings, news features and
event studies. Headlines are third-party text: they are only ever classified, never executed or followed."""
from __future__ import annotations

import math
import re

import numpy as np
import pandas as pd

from .engine import op, thin
from .ops_ml import N_JOBS
from .panel import FlowError, Panel, epoch_s

POS = set("""win wins won secures secured bags bagged order orders contract contracts award awarded approval approves approved record
growth grows surge surges jump jumps rally rallies gain gains profit profits upgrade upgraded upgrades beat beats outperform
dividend bonus buyback acquire acquires acquisition expansion expands launch launches strong robust higher rises rise rose boost
boosts milestone partnership tie-up commissioned commissions capacity raises raised highest beneficial positive optimistic""".split())
NEG = set("""loss losses decline declines declined fall falls fell drop drops slump slumps plunge plunges fraud penalty penalised fine
fined resign resigns resigned resignation downgrade downgraded default defaults probe raid raided strike fire shutdown closure
litigation lawsuit weak weaker miss misses missed cut cuts pledge pledged insolvency bankruptcy delay delayed suspension suspended
negative warning lower lowest disappoint disappointing scam violation notice show-cause investigation recall halt halted""".split())


def lexicon_score(text: str) -> float:
    w = re.findall(r"[a-z\-]+", text.lower())
    p = sum(1 for x in w if x in POS)
    n = sum(1 for x in w if x in NEG)
    return (p - n) / (p + n + 1.0)


def _texts(df: pd.DataFrame, mode: str) -> list[str]:
    t = df["title"].fillna("").astype(str)
    if mode == "title_summary" and "summary" in df:
        t = t + ". " + df["summary"].fillna("").astype(str)
    return t.str.slice(0, 1200).tolist()


def _device_id() -> int:
    try:
        import torch
        return 0 if torch.cuda.is_available() else -1
    except Exception:  # noqa: BLE001
        return -1


@op("nlp.sentiment")
def nlp_sentiment(ctx, ins, p):
    df: pd.DataFrame = ins["in"]
    if "title" not in df:
        raise FlowError("the table has no 'title' column")
    out = df.copy()
    texts = _texts(df, p["text"])
    m = p["model"]
    if m == "provider":
        mp = {"positive": 1.0, "negative": -1.0, "neutral": 0.0}
        out["sent"] = df["sentiment"].map(mp).astype(float) if "sentiment" in df else np.nan
        out["sent_label"] = df.get("sentiment")
    elif m == "lexicon":
        out["sent"] = [lexicon_score(t) for t in texts]
        out["sent_label"] = np.where(out["sent"] > 0.15, "positive", np.where(out["sent"] < -0.15, "negative", "neutral"))
    else:
        import torch
        from transformers import pipeline
        torch.set_num_threads(N_JOBS)
        ctx.log(f"loading {m} (first use downloads the weights)")
        try:
            clf = pipeline("text-classification", model=m, top_k=None, truncation=True, max_length=128, device=_device_id())
        except Exception as exc:  # noqa: BLE001
            raise FlowError(f"could not load {m}: {exc}") from exc
        pos, neg, neu = [], [], []
        B = p["batch"]
        for b0 in range(0, len(texts), B):
            res = clf(texts[b0:b0 + B], batch_size=B)
            for r in res:
                d = {x["label"].lower(): float(x["score"]) for x in (r if isinstance(r, list) else [r])}
                pos.append(sum(v for k, v in d.items() if k.startswith("pos")))
                neg.append(sum(v for k, v in d.items() if k.startswith("neg")))
                neu.append(sum(v for k, v in d.items() if k.startswith("neu")))
            ctx.progress(b0 / max(1, len(texts)), f"{b0:,}/{len(texts):,} headlines")
        out["p_pos"], out["p_neg"], out["p_neu"] = pos, neg, neu
        out["sent"] = out["p_pos"] - out["p_neg"]
        out["sent_label"] = out[["p_pos", "p_neg", "p_neu"]].idxmax(axis=1).map({"p_pos": "positive", "p_neg": "negative", "p_neu": "neutral"})
    lab = out["sent_label"].fillna("none").value_counts()
    items = [{"label": "Model", "value": m.split("/")[-1]}, {"label": "Headlines", "value": len(out)},
             {"label": "Mean sentiment", "value": float(np.nanmean(out["sent"])) if len(out) else None, "fmt": "f3"}]
    if "sentiment" in df and m not in ("provider",):
        agree = (out["sent_label"] == df["sentiment"]).mean()
        items.append({"label": "Agrees with provider label", "value": float(agree), "fmt": "pct"})
    ctx.view("metrics", "Sentiment", items=items)
    ctx.view("bar", "Labels", labels=list(lab.index), series=[{"name": "headlines", "values": lab.values.tolist()}])
    cols = [c for c in ("ist", "sym", "sent", "sent_label", "sentiment", "title") if c in out]
    srt = out.reindex(out["sent"].abs().sort_values(ascending=False).index)
    ctx.view("table", "Strongest headlines", columns=cols, rows=srt[cols].head(150).fillna("").values.tolist(), total=len(out))
    ctx.summary(f"{m.split('/')[-1]} · mean {np.nanmean(out['sent']):+.3f}")
    return {"out": out}


@op("nlp.zeroshot")
def nlp_zeroshot(ctx, ins, p):
    df: pd.DataFrame = ins["in"]
    labels = [s.strip() for s in p["labels"].split(",") if s.strip()][:20]
    if len(labels) < 2:
        raise FlowError("give at least two labels")
    from transformers import pipeline
    out = df.head(p["max_rows"]).copy()
    ctx.log(f"loading {p['model']}")
    try:
        zs = pipeline("zero-shot-classification", model=p["model"], device=_device_id())
    except Exception as exc:  # noqa: BLE001
        raise FlowError(f"could not load {p['model']}: {exc}") from exc
    tops, sc = [], []
    texts = _texts(out, "title")
    for i, t in enumerate(texts):
        r = zs(t, candidate_labels=labels, multi_label=False)
        tops.append(r["labels"][0])
        sc.append(float(r["scores"][0]))
        if i % 20 == 0:
            ctx.progress(i / max(1, len(texts)), f"{i:,}/{len(texts):,}")
    out["event"], out["event_p"] = tops, sc
    vc = out["event"].value_counts()
    ctx.view("bar", "Event types", labels=list(vc.index), series=[{"name": "headlines", "values": vc.values.tolist()}], horizontal=True)
    cols = [c for c in ("ist", "sym", "event", "event_p", "title") if c in out]
    ctx.view("table", "Tagged headlines", columns=cols, rows=out[cols].head(200).fillna("").values.tolist(), total=len(out))
    ctx.summary(f"{len(out)} tagged · top: {vc.index[0] if len(vc) else '-'}")
    return {"out": out}


@op("nlp.embed")
def nlp_embed(ctx, ins, p):
    import torch
    from transformers import AutoModel, AutoTokenizer
    df: pd.DataFrame = ins["in"]
    texts = _texts(df, "title")
    tok = AutoTokenizer.from_pretrained(p["model"])
    mdl = AutoModel.from_pretrained(p["model"])
    mdl.eval()
    embs = []
    with torch.no_grad():
        for b0 in range(0, len(texts), 64):
            enc = tok(texts[b0:b0 + 64], padding=True, truncation=True, max_length=96, return_tensors="pt")
            h = mdl(**enc).last_hidden_state
            m = enc["attention_mask"].unsqueeze(-1).float()
            e = (h * m).sum(1) / m.sum(1).clamp(min=1)
            embs.append(torch.nn.functional.normalize(e, dim=1).numpy())
            ctx.progress(b0 / max(1, len(texts)), f"{b0:,}/{len(texts):,}")
    E = np.concatenate(embs) if embs else np.zeros((0, 8))
    mu = E.mean(0)
    _, sv, Vt = np.linalg.svd(E - mu, full_matrices=False)
    k = min(p["dims"], Vt.shape[0])
    Z = (E - mu) @ Vt[:k].T
    out = df.copy()
    for j in range(k):
        out[f"emb_{j}"] = Z[:, j]
    ctx.summary(f"{len(out)} × {k} embedding dims")
    return {"out": out}


def session_index(ts: np.ndarray, dates: np.ndarray) -> np.ndarray:
    """Panel row of the first session a headline can affect: IST date, moved to the next session after 15:30 IST."""
    ist = pd.to_datetime(ts, unit="s", utc=True).tz_convert("Asia/Kolkata")
    day = ist.normalize().tz_localize(None)
    late = (ist.hour * 60 + ist.minute) >= 15 * 60 + 30
    d = epoch_s(day) + np.where(late, 86400, 0)
    return np.searchsorted(dates, d, side="left")


@op("nlp.to_panel")
def nlp_to_panel(ctx, ins, p):
    df: pd.DataFrame = ins["news"]
    pan: Panel = ins["in"]
    col = p["score"].strip() or "sent"
    if col not in df:
        if "sentiment" in df:
            ctx.log(f"no '{col}' column: using the provider label as ±1")
            df = df.assign(sent=df["sentiment"].map({"positive": 1.0, "negative": -1.0, "neutral": 0.0}))
            col = "sent"
        else:
            raise FlowError(f"no column {col!r} (run a Sentiment model first)")
    d = df[df["sym"].isin(pan.syms)].copy()
    if d.empty:
        raise FlowError("no headline is about a symbol in the panel")
    d["t"] = session_index(d["ts"].to_numpy(), pan.dates)
    d = d[d["t"] < pan.T]
    col_ix = {s: i for i, s in enumerate(pan.syms)}
    d["n"] = d["sym"].map(col_ix)
    g = d.groupby(["t", "n"])[col].agg(["sum", "count", "mean"]).reset_index()
    T, N = pan.T, pan.N
    S = np.zeros((T, N))
    C = np.zeros((T, N))
    M = np.full((T, N), np.nan)
    S[g["t"], g["n"]] = g["sum"]
    C[g["t"], g["n"]] = g["count"]
    M[g["t"], g["n"]] = g["mean"]
    lam = 0.5 ** (1.0 / p["halflife"])
    D = np.zeros((T, N))
    for t in range(T):
        D[t] = S[t] + (lam * D[t - 1] if t else 0)
    first = int(d["t"].min())
    D[:first] = np.nan                      # before the news store starts the feature is unknown, not zero
    C20 = pd.DataFrame(C).rolling(20, min_periods=1).sum().to_numpy().copy()
    C20[:first] = np.nan
    out = pan.with_fields({"news_sent": M, "news_n": np.where(np.arange(T)[:, None] >= first, C, np.nan), "news_decay": D, "news_n20": C20})
    ctx.summary(f"{len(d)} headlines on {g['n'].nunique()} stocks from {pan.date_str(first)}")
    ctx.log("Features are NaN before the first stored headline (the store starts 2026-12-02): models will see few rows.")
    return {"out": out}


@op("nlp.event_study")
def nlp_event_study(ctx, ins, p):
    df: pd.DataFrame = ins["news"]
    pan: Panel = ins["in"]
    pan.need("close")
    if pan.bench.get("NIFTY") is None:
        raise FlowError("the price panel needs the NIFTY benchmark (Daily prices attaches it)")
    grp = p["group"].strip() or "sentiment"
    d = df[df["sym"].isin(pan.syms)].copy()
    if grp not in d:
        raise FlowError(f"no column {grp!r}")
    if pd.api.types.is_numeric_dtype(d[grp]):
        d["_g"] = np.where(d[grp] > 0.2, "positive", np.where(d[grp] < -0.2, "negative", "neutral"))
    else:
        d["_g"] = d[grp].fillna("none").astype(str)
    d["t"] = session_index(d["ts"].to_numpy(), pan.dates)
    col_ix = {s: i for i, s in enumerate(pan.syms)}
    d["n"] = d["sym"].map(col_ix)
    d = d.drop_duplicates(["n", "t", "_g"])
    c = pan.f["close"].astype(np.float64)
    b = pan.bench["NIFTY"].astype(np.float64)
    with np.errstate(divide="ignore", invalid="ignore"):
        ar = np.log(c[1:] / c[:-1]) - np.log(b[1:] / b[:-1])[:, None]
    ar = np.vstack([np.full((1, pan.N), np.nan), ar])
    pre, post = p["pre"], p["post"]
    offs = np.arange(-pre, post + 1)
    series, rows = [], []
    for g, sub in d.groupby("_g"):
        paths = []
        for t, n in zip(sub["t"].to_numpy(), sub["n"].to_numpy()):
            if t - pre < 1 or t >= pan.T:
                continue
            seg = ar[t - pre: min(pan.T, t + post + 1), n]
            path = np.full(len(offs), np.nan)
            path[: len(seg)] = np.nancumsum(np.nan_to_num(seg))
            path[len(seg):] = np.nan
            paths.append(path)
        if not paths:
            continue
        P = np.array(paths)
        mean = np.nanmean(P, 0)
        n_ok = np.isfinite(P).sum(0)
        se = np.nanstd(P, 0, ddof=1) / np.sqrt(np.maximum(n_ok, 1))
        series.append({"name": f"{g} (n={len(paths)})", "pts": [[int(o), float(m)] for o, m in zip(offs, mean) if np.isfinite(m)]})
        k0 = pre

        def at(k):
            i = k0 + k
            return (float(mean[i]), float(mean[i] / se[i]) if se[i] > 0 else None, int(n_ok[i])) if 0 <= i < len(mean) and np.isfinite(mean[i]) else (None, None, 0)
        r0, r1, r5, rp = at(0), at(1), at(min(5, post)), at(post)
        rows.append([g, len(paths), r0[0], r0[1], r1[0], r5[0], rp[0], rp[1], rp[2]])
    if not series:
        raise FlowError("no event has enough price history around it")
    ctx.view("line", f"Cumulative abnormal return vs NIFTY (day 0 = first session after the headline)", series=series, x="num", fmt="pct2", zero=True)
    ctx.view("table", "Event study", columns=["group", "events", "CAR day 0", "t day 0", "CAR +1", "CAR +5", f"CAR +{post}", f"t +{post}", f"n at +{post}"], rows=rows)
    ctx.view("text", "Reading", text="CAR before day 0 shows information leaking (or the news reacting to a move). Few events and overlapping windows: "
                                      "t-stats are optimistic. The news store is short, so treat this as descriptive.")
    ctx.summary(f"{sum(r[1] for r in rows)} events in {len(rows)} groups")
    return {"report": {"kind": "event_study", "summary": ctx.headline, "metrics": {r[0]: r[2] for r in rows}, "series": series}}


__all__ = ["lexicon_score", "session_index", "math", "thin"]
