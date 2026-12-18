"""Machine-learning and evaluation nodes. Every score a node reports is out-of-sample (per split or fold)."""
from __future__ import annotations

import math
import os

import numpy as np
import pandas as pd

from .catalog import ALGOS
from .engine import op, thin
from .ops_data import _feats
from .ops_features import folds_of
from .panel import FlowError, Panel, cs_rank, stack_xy

N_JOBS = max(1, (os.cpu_count() or 4) - 2)


# ====================================================================== metrics
def auc(y: np.ndarray, s: np.ndarray) -> float | None:
    m = np.isfinite(y) & np.isfinite(s)
    y, s = y[m], s[m]
    n1 = int((y == 1).sum())
    n0 = int((y == 0).sum())
    if n1 == 0 or n0 == 0:
        return None
    r = pd.Series(s).rank().to_numpy()
    return float((r[y == 1].sum() - n1 * (n1 + 1) / 2) / (n1 * n0))


def roc_points(y: np.ndarray, s: np.ndarray, n: int = 200) -> list:
    m = np.isfinite(y) & np.isfinite(s)
    y, s = y[m], s[m]
    if not len(y) or y.min() == y.max():
        return []
    o = np.argsort(-s)
    y = y[o]
    tp, fp = np.cumsum(y == 1), np.cumsum(y == 0)
    tpr, fpr = tp / max(1, tp[-1]), fp / max(1, fp[-1])
    idx = np.unique(np.linspace(0, len(y) - 1, n).astype(int))
    return [[0.0, 0.0]] + [[float(fpr[i]), float(tpr[i])] for i in idx]


def row_ic(score: np.ndarray, ret: np.ndarray, min_n: int = 8) -> np.ndarray:
    """Spearman correlation per date (row)."""
    m = np.isfinite(score) & np.isfinite(ret)
    a = cs_rank(np.where(m, score, np.nan)).astype(np.float64)
    b = cs_rank(np.where(m, ret, np.nan)).astype(np.float64)
    with np.errstate(invalid="ignore", divide="ignore"):
        am = np.nanmean(a, 1, keepdims=True)
        bm = np.nanmean(b, 1, keepdims=True)
        da, db = np.where(m, a - am, 0), np.where(m, b - bm, 0)
        num = (da * db).sum(1)
        den = np.sqrt((da * da).sum(1) * (db * db).sum(1))
        ic = num / np.where(den > 0, den, np.nan)
    ic[m.sum(1) < min_n] = np.nan
    return ic


def within_date_auc(y: np.ndarray, s: np.ndarray, min_n: int = 10) -> tuple[float | None, float | None, int]:
    vals = []
    for t in range(y.shape[0]):
        m = np.isfinite(y[t]) & np.isfinite(s[t])
        if m.sum() < min_n:
            continue
        a = auc(y[t][m], s[t][m])
        if a is not None:
            vals.append(a)
    if not vals:
        return None, None, 0
    v = np.array(vals)
    return float(v.mean()), float(v.std(ddof=1) / math.sqrt(len(v))) if len(v) > 1 else None, len(v)


# ====================================================================== estimators
def task_of(pan: Panel, task: str) -> str:
    if task != "auto":
        return task
    t = pan.info.get("_label", {}).get("task")
    if t:
        return t
    y = pan.f["label"]
    vals = np.unique(y[np.isfinite(y)])
    return "classification" if len(vals) <= 2 and set(vals.tolist()) <= {0.0, 1.0} else "regression"


def make_estimator(algo: str, task: str, p: dict, seed: int):
    clf = task == "classification"
    md = p.get("max_depth", 6) or None
    if algo == "lightgbm":
        import lightgbm as lgb
        kw = dict(n_estimators=p.get("n_estimators", 300), learning_rate=p.get("learning_rate", 0.05), num_leaves=p.get("num_leaves", 31),
                  max_depth=md or -1, min_child_samples=p.get("min_child", 200), subsample=p.get("subsample", 0.8), subsample_freq=1,
                  colsample_bytree=p.get("colsample", 0.8), reg_lambda=1.0, random_state=seed, n_jobs=N_JOBS, verbose=-1)
        return lgb.LGBMClassifier(**kw) if clf else lgb.LGBMRegressor(**kw)
    if algo == "xgboost":
        import xgboost as xgb
        dev = "cuda" if _cuda() else "cpu"
        kw = dict(n_estimators=p.get("n_estimators", 300), learning_rate=p.get("learning_rate", 0.05), max_depth=md or 6,
                  min_child_weight=max(1.0, p.get("min_child", 200) / 20), subsample=p.get("subsample", 0.8), colsample_bytree=p.get("colsample", 0.8),
                  tree_method="hist", device=dev, random_state=seed, n_jobs=N_JOBS)
        if p.get("early_stop", True):
            kw["early_stopping_rounds"] = 50
        return xgb.XGBClassifier(eval_metric="auc", **kw) if clf else xgb.XGBRegressor(**kw)
    from sklearn.impute import SimpleImputer
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler
    if algo == "hist_gbm":
        from sklearn.ensemble import HistGradientBoostingClassifier as HC, HistGradientBoostingRegressor as HR
        kw = dict(max_iter=p.get("n_estimators", 300), learning_rate=p.get("learning_rate", 0.05), max_depth=md,
                  min_samples_leaf=p.get("min_child", 200), early_stopping=bool(p.get("early_stop", True)), validation_fraction=0.15, random_state=seed)
        return HC(**kw) if clf else HR(**kw)
    imp = SimpleImputer(strategy="median")
    if algo in ("random_forest", "extra_trees"):
        from sklearn.ensemble import ExtraTreesClassifier, ExtraTreesRegressor, RandomForestClassifier, RandomForestRegressor
        C = {"random_forest": (RandomForestClassifier, RandomForestRegressor), "extra_trees": (ExtraTreesClassifier, ExtraTreesRegressor)}[algo]
        kw = dict(n_estimators=min(p.get("n_estimators", 300), 500), max_depth=md, min_samples_leaf=max(1, p.get("min_child", 200)),
                  max_features="sqrt", n_jobs=N_JOBS, random_state=seed)
        return make_pipeline(imp, C[0](**kw) if clf else C[1](**kw))
    sc = StandardScaler()
    a = float(p.get("alpha", 1.0))
    if algo == "logistic":
        from sklearn.linear_model import LogisticRegression, Ridge
        return make_pipeline(imp, sc, LogisticRegression(C=a, max_iter=400) if clf else Ridge(alpha=1.0 / max(a, 1e-6)))
    if algo == "ridge":
        from sklearn.linear_model import Ridge
        return make_pipeline(imp, sc, Ridge(alpha=a))
    if algo == "lasso":
        from sklearn.linear_model import Lasso
        return make_pipeline(imp, sc, Lasso(alpha=a * 1e-3, max_iter=2000))
    if algo == "elasticnet":
        from sklearn.linear_model import ElasticNet
        return make_pipeline(imp, sc, ElasticNet(alpha=a * 1e-3, l1_ratio=0.5, max_iter=2000))
    if algo == "knn":
        from sklearn.neighbors import KNeighborsClassifier, KNeighborsRegressor
        k = int(p.get("k", 50))
        return make_pipeline(imp, sc, KNeighborsClassifier(k, n_jobs=N_JOBS) if clf else KNeighborsRegressor(k, n_jobs=N_JOBS))
    if algo == "mlp":
        from sklearn.neural_network import MLPClassifier, MLPRegressor
        hid = tuple(int(x) for x in str(p.get("hidden", "64,32")).split(",") if x.strip().isdigit()) or (64,)
        kw = dict(hidden_layer_sizes=hid, learning_rate_init=p.get("learning_rate", 0.001), early_stopping=bool(p.get("early_stop", True)),
                  max_iter=200, random_state=seed)
        return make_pipeline(imp, sc, MLPClassifier(**kw) if clf else MLPRegressor(**kw))
    if algo == "naive_bayes":
        from sklearn.naive_bayes import GaussianNB
        if not clf:
            raise FlowError("naive Bayes is a classifier: use a classification target")
        return make_pipeline(imp, sc, GaussianNB())
    if algo == "linear_svm":
        from sklearn.svm import LinearSVC, LinearSVR
        return make_pipeline(imp, sc, LinearSVC(C=a, dual="auto") if clf else LinearSVR(C=a, dual="auto"))
    raise FlowError(f"unknown algorithm {algo}")


def _cuda() -> bool:
    try:
        import torch
        return bool(torch.cuda.is_available())
    except Exception:  # noqa: BLE001
        return False


def fit(est, algo: str, X: np.ndarray, y: np.ndarray, early: bool, clf: bool):
    if algo == "knn" and len(X) > 60000:
        idx = np.random.default_rng(0).choice(len(X), 60000, replace=False)
        X, y = X[idx], y[idx]
    if algo in ("lightgbm", "xgboost") and early and len(X) > 2000:
        cut = int(len(X) * 0.85)                    # rows are in date order: the last 15% is the most recent
        Xt, yt, Xv, yv = X[:cut], y[:cut], X[cut:], y[cut:]
        if clf and (len(np.unique(yv)) < 2 or len(np.unique(yt)) < 2):
            est.fit(X, y)
            return est
        if algo == "lightgbm":
            import lightgbm as lgb
            est.fit(Xt, yt, eval_set=[(Xv, yv)], callbacks=[lgb.early_stopping(50, verbose=False)])
        else:
            est.fit(Xt, yt, eval_set=[(Xv, yv)], verbose=False)
        return est
    if algo == "xgboost":
        est.set_params(early_stopping_rounds=None)
    est.fit(X, y)
    return est


def predict(est, X: np.ndarray, clf: bool) -> np.ndarray:
    if clf:
        if hasattr(est, "predict_proba"):
            pr = est.predict_proba(X)
            return pr[:, 1] if pr.ndim == 2 and pr.shape[1] > 1 else pr.ravel()
        if hasattr(est, "decision_function"):
            return est.decision_function(X)
    return est.predict(X)


def importance(est, feats: list[str]) -> dict[str, float]:
    m = est.steps[-1][1] if hasattr(est, "steps") else est
    v = None
    if hasattr(m, "feature_importances_"):
        v = np.asarray(m.feature_importances_, float)
    elif hasattr(m, "coef_"):
        v = np.abs(np.asarray(m.coef_, float)).ravel()[: len(feats)]
    if v is None or len(v) != len(feats):
        return {}
    s = v.sum() or 1.0
    return {f: float(x / s) for f, x in sorted(zip(feats, v), key=lambda z: -z[1])}


def _train_rows(pan: Panel, lo: int, hi: int) -> np.ndarray:
    return np.arange(max(0, lo), max(0, min(hi, pan.T)))


def _mask_tradable(pan: Panel, ti: np.ndarray, ni: np.ndarray) -> np.ndarray:
    tr = pan.f.get("tradable")
    return np.ones(len(ti), bool) if tr is None else np.isfinite(tr[ti, ni])


def walk_fit(ctx, pan: Panel, feats: list[str], make, fit_fn, pred_fn, max_rows: int, seed: int, refit_live: bool, name: str):
    """Shared train/predict loop for every model family. make() -> new estimator; fit_fn(est, X, y); pred_fn(est, X)."""
    pan.need("label")
    if not feats:
        raise FlowError("no input features: add feature nodes before training (or list fields)")
    folds = folds_of(pan)
    T, N = pan.T, pan.N
    score = np.full((T, N), np.nan, np.float32)
    is_test = np.full((T, N), np.nan, np.float32)
    fold_id = np.full((T, N), np.nan, np.float32)
    y_all = pan.f["label"]
    fm = []
    rng = np.random.default_rng(seed)
    est = None
    for i, f in enumerate(folds):
        ctx.progress(i / (len(folds) + (1 if refit_live else 0)), f"fold {i + 1}/{len(folds)}")
        Xtr, ytr, ti, ni = stack_xy(pan, feats, "label", _train_rows(pan, *f["train"]))
        keep = _mask_tradable(pan, ti, ni)
        Xtr, ytr = Xtr[keep], ytr[keep]
        if len(Xtr) < 200:
            ctx.log(f"fold {i + 1}: only {len(Xtr)} training rows, skipped")
            continue
        if len(Xtr) > max_rows:
            pick = np.sort(rng.choice(len(Xtr), max_rows, replace=False))
            Xtr, ytr = Xtr[pick], ytr[pick]
        est = make()
        fit_fn(est, Xtr, ytr)
        Xte, _, ti2, ni2 = stack_xy(pan, feats, "label", _train_rows(pan, *f["test"]), need_label=False)
        keep2 = _mask_tradable(pan, ti2, ni2)
        Xte, ti2, ni2 = Xte[keep2], ti2[keep2], ni2[keep2]
        if not len(Xte):
            continue
        s = pred_fn(est, Xte).astype(np.float32)
        score[ti2, ni2] = s
        fold_id[ti2, ni2] = i + 1
        yt = y_all[ti2, ni2]
        lab = np.isfinite(yt)
        is_test[ti2[lab], ni2[lab]] = 1
        row = {"fold": i + 1, "train": int(len(Xtr)), "test": int(lab.sum()), "from": pan.date_str(f["test"][0])}
        if lab.any():
            if set(np.unique(yt[lab]).tolist()) <= {0.0, 1.0}:
                row["auc"] = auc(yt[lab], s[lab])
            if "fwd_ret" in pan.f:
                sc = np.full((T, N), np.nan)
                sc[ti2[lab], ni2[lab]] = s[lab]
                ic = row_ic(sc, pan.f["fwd_ret"])
                row["ic"] = float(np.nanmean(ic)) if np.isfinite(ic).any() else None
        fm.append(row)
    if est is None:
        raise FlowError("no fold had enough training data")
    live = np.full((T, N), np.nan, np.float32)
    final = est
    if refit_live:
        ctx.progress(len(folds) / (len(folds) + 1), "refit on all labels")
        Xa, ya, ti, ni = stack_xy(pan, feats, "label")
        keep = _mask_tradable(pan, ti, ni)
        Xa, ya = Xa[keep], ya[keep]
        if len(Xa) > max_rows:
            pick = np.sort(rng.choice(len(Xa), max_rows, replace=False))
            Xa, ya = Xa[pick], ya[pick]
        final = make()
        fit_fn(final, Xa, ya)
        lab_rows = np.isfinite(y_all).any(1)
        last_lab = int(np.nonzero(lab_rows)[0][-1]) if lab_rows.any() else -1
        Xl, _, tl, nl = stack_xy(pan, feats, None, np.arange(last_lab + 1, T), need_label=False)
        if len(Xl):
            live[tl, nl] = pred_fn(final, Xl).astype(np.float32)
    out = pan.with_fields({"score": score, "is_test": is_test, "fold": fold_id, "score_live": live})
    out.info["_model"] = name
    return out, est, final, fm


def _report_fit(ctx, name: str, out: Panel, fm: list[dict], task: str) -> dict:
    tst = np.isfinite(out.f["is_test"])
    y, s = out.f["label"], out.f["score"]
    items = [{"label": "Model", "value": name}, {"label": "Task", "value": task},
             {"label": "OOS rows", "value": f"{int(tst.sum()):,}"}, {"label": "Folds", "value": len(fm)}]
    pooled = ic_mean = None
    if task == "classification":
        pooled = auc(y[tst], s[tst])
        wd, se, nd = within_date_auc(np.where(tst, y, np.nan), np.where(tst, s, np.nan))
        items += [{"label": "OOS AUC (pooled)", "value": pooled, "fmt": "f3"}, {"label": "AUC within date", "value": wd, "fmt": "f3",
                                                                               "sub": f"± {se:.3f} · {nd} dates" if se else ""}]
    if "fwd_ret" in out.f:
        ic = row_ic(np.where(tst, s, np.nan), out.f["fwd_ret"])
        ic_mean = float(np.nanmean(ic)) if np.isfinite(ic).any() else None
        items.append({"label": "Rank IC (mean)", "value": ic_mean, "fmt": "f3"})
    live = np.isfinite(out.f["score_live"]).any(1)
    if live.any():
        items.append({"label": "Live rows scored", "value": int(np.isfinite(out.f["score_live"]).sum()), "sub": f"as of {out.date_str(int(np.nonzero(live)[0][-1]))}"})
    ctx.view("metrics", "Out-of-sample", items=items)
    if fm:
        cols = ["fold", "from", "train", "test"] + [k for k in ("auc", "ic") if any(k in r for r in fm)]
        ctx.view("table", "Per fold", columns=cols, rows=[[r.get(c) for c in cols] for r in fm])
        if any("auc" in r for r in fm):
            ctx.view("bar", "AUC by fold (0.5 = coin flip)", labels=[f"F{r['fold']}" for r in fm],
                     series=[{"name": "AUC", "values": [r.get("auc") for r in fm]}], ref=0.5)
    head = f"{name}"
    if pooled is not None:
        head += f" · AUC {pooled:.3f}"
    if ic_mean is not None:
        head += f" · IC {ic_mean:.3f}"
    ctx.summary(head)
    return {"auc": pooled, "ic": ic_mean}


@op("ml.train")
def ml_train(ctx, ins, p):
    pan: Panel = ins["in"]
    task = task_of(pan, p["task"])
    clf = task == "classification"
    feats = _feats(pan, p["features"])
    algo = p["algo"]
    ctx.log(f"{len(feats)} features: {', '.join(feats[:20])}{' …' if len(feats) > 20 else ''}")
    out, est, final, fm = walk_fit(ctx, pan, feats, lambda: make_estimator(algo, task, p, p["seed"]),
                                   lambda e, X, y: fit(e, algo, X, y, p["early_stop"], clf), lambda e, X: predict(e, X, clf),
                                   p["max_rows"], p["seed"], p["refit_live"], algo)
    res = _report_fit(ctx, dict(ALGOS).get(algo, algo), out, fm, task)
    imp = importance(final, feats)
    if imp:
        top = list(imp.items())[:20]
        ctx.view("bar", "Feature importance (final model)", labels=[k for k, _ in top], series=[{"name": "share", "values": [v for _, v in top]}], horizontal=True)
    Xs, ys, _, _ = stack_xy(out, feats, "label", np.nonzero(np.isfinite(out.f["is_test"]).any(1))[0])
    if len(Xs) > 20000:
        pick = np.random.default_rng(1).choice(len(Xs), 20000, replace=False)
        Xs, ys = Xs[pick], ys[pick]
    model = {"kind": "sk", "algo": algo, "task": task, "features": feats, "est": final, "importance": imp, "folds": fm,
             "sample": (Xs, ys), "summary": ctx.headline, **res}
    return {"model": model, "pred": out}


@op("ml.automl")
def ml_automl(ctx, ins, p):
    pan: Panel = ins["in"]
    task = task_of(pan, "auto")
    clf = task == "classification"
    feats = _feats(pan, p["features"])
    folds = folds_of(pan)
    f0 = folds[0]
    lo, hi = f0["train"]
    cut = lo + int((hi - lo) * 0.8)
    Xtr, ytr, ti, ni = stack_xy(pan, feats, "label", np.arange(lo, cut))
    Xva, yva, tv, nv = stack_xy(pan, feats, "label", np.arange(cut + int(pan.info.get("_label", {}).get("h", 5)), hi))
    if len(Xtr) < 500 or len(Xva) < 100:
        raise FlowError("too little data in the first training window for model selection")
    rng = np.random.default_rng(p["seed"])
    if len(Xtr) > p["max_rows"]:
        pick = np.sort(rng.choice(len(Xtr), p["max_rows"], replace=False))
        Xtr, ytr = Xtr[pick], ytr[pick]
    # Auto picks a cross-sectional metric: pooled AUC on one short window mostly rewards market timing.
    metric = p["metric"] if p["metric"] != "auto" else ("auc_wd" if clf else "ic")
    board = []
    base = {"n_estimators": 300, "learning_rate": 0.05, "max_depth": 6, "num_leaves": 31, "min_child": 200, "subsample": 0.8, "colsample": 0.8,
            "alpha": 1.0, "k": 50, "hidden": "64,32", "early_stop": True}
    for i, algo in enumerate(p["algos"] or ["logistic", "lightgbm"]):
        ctx.progress(i / max(1, len(p["algos"])), f"trying {algo}")
        try:
            est = make_estimator(algo, task, base, p["seed"])
            fit(est, algo, Xtr, ytr, True, clf)
            s = predict(est, Xva, clf)
        except (ImportError, FlowError, ValueError) as exc:
            board.append([algo, None, str(exc)[:80]])
            continue
        if metric == "auc":
            val = auc(yva, s)
        elif metric == "auc_wd":
            sc = np.full((pan.T, pan.N), np.nan)
            sc[tv, nv] = s
            yy = np.full((pan.T, pan.N), np.nan)
            yy[tv, nv] = yva
            val = within_date_auc(yy, sc)[0]
        else:
            sc = np.full((pan.T, pan.N), np.nan)
            sc[tv, nv] = s
            ic = row_ic(sc, pan.f["fwd_ret"] if "fwd_ret" in pan.f else pan.f["label"])
            val = float(np.nanmean(ic)) if np.isfinite(ic).any() else None
        board.append([algo, val, ""])
        ctx.log(f"{algo}: validation {metric} = {val if val is None else round(val, 4)}")
    ok = [b for b in board if b[1] is not None]
    if not ok:
        raise FlowError("no candidate could be trained")
    best = max(ok, key=lambda b: b[1])[0]
    ctx.view("table", f"Leaderboard (inner validation {metric.upper()}, first training window)", columns=["algorithm", metric, "note"],
             rows=sorted(board, key=lambda b: -(b[1] if b[1] is not None else -9)))
    ctx.log(f"best: {best}; now walk-forward with it")
    params = {**base}
    out, est, final, fm = walk_fit(ctx, pan, feats, lambda: make_estimator(best, task, params, p["seed"]),
                                   lambda e, X, y: fit(e, best, X, y, True, clf), lambda e, X: predict(e, X, clf),
                                   p["max_rows"], p["seed"], True, best)
    res = _report_fit(ctx, f"AutoML → {best}", out, fm, task)
    imp = importance(final, feats)
    model = {"kind": "sk", "algo": best, "task": task, "features": feats, "est": final, "importance": imp, "folds": fm, "summary": ctx.headline, **res}
    return {"model": model, "pred": out}


@op("ml.ensemble")
def ml_ensemble(ctx, ins, p):
    ps = [ins[k] for k in ("a", "b", "c") if ins.get(k) is not None]
    try:
        w = [float(x) for x in p["weights"].split(",")]
    except ValueError as exc:
        raise FlowError("weights must be numbers") from exc
    base = ps[0]
    for q in ps[1:]:
        if q.T != base.T or q.N != base.N:
            raise FlowError("ensemble inputs must come from the same panel (same dates and symbols)")
    new = {}
    for fld in ("score", "score_live"):
        acc = np.zeros((base.T, base.N))
        wt = np.zeros((base.T, base.N))
        for i, q in enumerate(ps):
            if fld not in q.f:
                continue
            r = cs_rank(q.f[fld]).astype(np.float64)
            m = np.isfinite(r)
            acc[m] += w[i % len(w)] * r[m]
            wt[m] += w[i % len(w)]
        new[fld] = np.where(wt > 0, acc / np.where(wt > 0, wt, 1), np.nan)
    out = base.with_fields(new)
    if "is_test" in base.f:
        both = np.ones((base.T, base.N), bool)
        for q in ps:
            both &= np.isfinite(q.f.get("is_test", np.full((base.T, base.N), np.nan)))
        out.f["is_test"] = np.where(both, 1, np.nan).astype(np.float32)
    ctx.summary(f"rank-average of {len(ps)} models")
    return {"pred": out}


# ====================================================================== evaluation
@op("eval.classify")
def eval_classify(ctx, ins, p):
    pan: Panel = ins["in"]
    fld = p["field"] or "score"
    pan.need(fld, "label")
    tst = np.isfinite(pan.f["is_test"]) if "is_test" in pan.f else np.isfinite(pan.f[fld])
    y, s = pan.f["label"].astype(np.float64), pan.f[fld].astype(np.float64)
    m = tst & np.isfinite(y) & np.isfinite(s)
    yy, ss = y[m], s[m]
    if not len(yy) or not set(np.unique(yy).tolist()) <= {0.0, 1.0}:
        raise FlowError("classification report needs a 0/1 target and scores")
    pooled = auc(yy, ss)
    wd, se, nd = within_date_auc(np.where(m, y, np.nan), np.where(m, s, np.nan))
    prob = ss.min() >= 0 and ss.max() <= 1
    items = [{"label": "AUC (pooled)", "value": pooled, "fmt": "f3"},
             {"label": "AUC within date", "value": wd, "fmt": "f3", "sub": f"± {se:.3f} (se) · {nd} dates" if se else ""},
             {"label": "Rows", "value": f"{len(yy):,}"}, {"label": "Base rate", "value": float(yy.mean()), "fmt": "pct"}]
    if prob:
        pc = np.clip(ss, 1e-6, 1 - 1e-6)
        items += [{"label": "Accuracy @0.5", "value": float(((ss >= 0.5) == (yy == 1)).mean()), "fmt": "pct"},
                  {"label": "Log-loss", "value": float(-np.mean(yy * np.log(pc) + (1 - yy) * np.log(1 - pc))), "fmt": "f4"},
                  {"label": "Brier", "value": float(np.mean((ss - yy) ** 2)), "fmt": "f4"}]
    ctx.view("metrics", "Out-of-sample classification", items=items)
    ctx.view("line", "ROC curve", series=[{"name": "model", "pts": roc_points(yy, ss)}, {"name": "chance", "pts": [[0, 0], [1, 1]]}], x="num", square=True)
    q = pd.qcut(pd.Series(ss), 10, labels=False, duplicates="drop")
    cal = pd.DataFrame({"q": q, "s": ss, "y": yy}).groupby("q").mean()
    ctx.view("line", "Calibration (predicted vs realised, by decile)" if prob else "Hit rate by score decile",
             series=[{"name": "realised", "pts": [[float(a), float(b)] for a, b in zip(cal["s"], cal["y"])]},
                     *([{"name": "perfect", "pts": [[float(cal["s"].min()), float(cal["s"].min())], [float(cal["s"].max()), float(cal["s"].max())]]}] if prob else [])], x="num")
    years = pd.to_datetime(pan.dates, unit="s").year
    by_year = []
    for yr in sorted(set(years)):
        rows = years == yr
        mm = m & rows[:, None]
        if mm.sum() > 200:
            by_year.append([str(yr), auc(y[mm], s[mm])])
    if by_year:
        ctx.view("bar", "AUC by year", labels=[b[0] for b in by_year], series=[{"name": "AUC", "values": [b[1] for b in by_year]}], ref=0.5)
    verdict = ("no usable edge (within noise of 0.5)" if pooled is None or abs(pooled - 0.5) < 0.01 else
               "weak edge" if abs(pooled - 0.5) < 0.03 else
               "notable: check for leakage before trusting it" if abs(pooled - 0.5) < 0.1 else
               "implausibly high for daily equity data: almost certainly a leak (a feature built from future data) or a target "
               "that measures volatility rather than direction; compare with Information coefficient")
    ctx.view("text", "Reading", text=f"Pooled AUC {pooled:.3f}: {verdict}. Within-date AUC removes market-wide moves and is the cleaner number for "
                                      "stock selection. Survivorship: the stock list is today's, so history is biased toward winners.")
    ctx.summary(f"AUC {pooled:.3f} · within-date {wd:.3f}" if wd else f"AUC {pooled:.3f}")
    return {"report": {"kind": "classify", "summary": ctx.headline, "metrics": {"auc": pooled, "auc_wd": wd, "rows": len(yy)}}}


@op("eval.ic")
def eval_ic(ctx, ins, p):
    pan: Panel = ins["in"]
    fld, ret = p["field"] or "score", p["ret"] or "fwd_ret"
    pan.need(fld, ret)
    tst = np.isfinite(pan.f["is_test"]) if "is_test" in pan.f else np.ones((pan.T, pan.N), bool)
    s = np.where(tst, pan.f[fld], np.nan).astype(np.float64)
    r = pan.f[ret].astype(np.float64)
    ic = row_ic(s, r)
    fin = np.isfinite(ic)
    if fin.sum() < 5:
        raise FlowError("too few dates with both scores and forward returns")
    h = int(pan.info.get("_label", {}).get("h", 1))
    icv = ic[fin]
    sub = ic[np.nonzero(fin)[0][::max(1, h)]]
    t_no = float(sub.mean() / (sub.std(ddof=1) / math.sqrt(len(sub)))) if len(sub) > 2 and sub.std() > 0 else None
    t_all = float(icv.mean() / (icv.std(ddof=1) / math.sqrt(len(icv)))) if icv.std() > 0 else None
    B = p["buckets"]
    rk = cs_rank(s)
    b = np.where(np.isfinite(rk) & np.isfinite(r), np.minimum((np.nan_to_num(rk) * B).astype(int), B - 1), -1)
    means = []
    for k in range(B):
        mm = b == k
        per_day = np.where(mm, r, np.nan)
        with np.errstate(invalid="ignore"):
            d = np.nanmean(per_day, 1)
        means.append(float(np.nanmean(d)) if np.isfinite(d).any() else None)
    with np.errstate(invalid="ignore"):
        top = np.nanmean(np.where(b == B - 1, r, np.nan), 1)
        bot = np.nanmean(np.where(b == 0, r, np.nan), 1)
    spread = top - bot
    sp = spread[np.isfinite(spread)]
    ann = float(np.nanmean(sp) * 252 / max(1, h)) if len(sp) else None
    items = [{"label": "Mean rank IC", "value": float(icv.mean()), "fmt": "f4"}, {"label": "IC std", "value": float(icv.std()), "fmt": "f4"},
             {"label": "IC IR (per period)", "value": float(icv.mean() / icv.std()) if icv.std() else None, "fmt": "f3"},
             {"label": "t (non-overlapping)", "value": t_no, "fmt": "f2", "sub": f"every {h} sessions · n={len(sub)}"},
             {"label": "t (all dates, inflated)", "value": t_all, "fmt": "f2"}, {"label": "IC > 0", "value": float((icv > 0).mean()), "fmt": "pct"},
             {"label": "Top−bottom spread", "value": float(np.nanmean(sp)) if len(sp) else None, "fmt": "pct2", "sub": f"per {h} sessions · ~{ann:.1%}/yr before costs" if ann is not None else ""}]
    ctx.view("metrics", "Information coefficient (out-of-sample)", items=items)
    ctx.view("bar", f"Mean forward return by score bucket (1 = lowest, {B} = highest)", labels=[str(k + 1) for k in range(B)],
             series=[{"name": "mean fwd return", "values": means}], fmt="pct2")
    cum = np.cumsum(np.where(fin, ic, 0))
    pts = [[int(t) * 1000, float(v)] for t, v, f in zip(pan.dates, cum, fin) if f]
    ctx.view("line", "Cumulative IC", series=[{"name": "cumulative IC", "pts": thin(pts)}], x="time")
    ctx.summary(f"IC {icv.mean():.4f} · t {t_no:.2f}" if t_no is not None else f"IC {icv.mean():.4f}")
    return {"report": {"kind": "ic", "summary": ctx.headline, "metrics": {"ic": float(icv.mean()), "t": t_no, "spread": float(np.nanmean(sp)) if len(sp) else None}}}


@op("eval.importance")
def eval_importance(ctx, ins, p):
    m = ins["model"]
    imp = m.get("importance") or {}
    how = "native"
    if not imp and m.get("sample") is not None and m.get("kind") == "sk":
        X, y = m["sample"]
        est = m["est"]
        clf = m["task"] == "classification"
        base = auc(y, predict(est, X, clf)) if clf else None
        rng = np.random.default_rng(0)
        out = {}
        for j, f in enumerate(m["features"]):
            Xp = X.copy()
            Xp[:, j] = rng.permutation(Xp[:, j])
            s = predict(est, Xp, clf)
            out[f] = (base - auc(y, s)) if clf and base is not None else float(np.mean((predict(est, X, clf) - s) ** 2))
        imp = dict(sorted(out.items(), key=lambda z: -z[1]))
        how = "permutation"
    if not imp:
        raise FlowError("this model exposes no importances")
    top = list(imp.items())[: p["top"]]
    ctx.view("bar", f"Feature importance ({how})", labels=[k for k, _ in top], series=[{"name": "importance", "values": [v for _, v in top]}], horizontal=True)
    ctx.summary(f"top: {', '.join(k for k, _ in top[:3])}")
    return {"report": {"kind": "importance", "summary": ctx.headline, "metrics": dict(top[:10])}}


@op("eval.stats")
def eval_stats(ctx, ins, p):
    pan: Panel = ins["in"]
    feats = _feats(pan, p["features"]) or pan.fields
    rows = []
    for k in feats[:100]:
        a = pan.f[k]
        v = a[np.isfinite(a)]
        rows.append([k, int(v.size), round(100 * (1 - v.size / a.size), 1), *(np.quantile(v, [0.01, 0.25, 0.5, 0.75, 0.99]).tolist() if v.size else [None] * 5),
                     float(v.mean()) if v.size else None])
    ctx.view("table", "Distribution", columns=["field", "values", "missing %", "p1", "p25", "median", "p75", "p99", "mean"], rows=rows)
    if p["corr"] and len(feats) >= 2:
        fs = feats[:30]
        X, _, _, _ = stack_xy(pan, fs, None, need_label=False)
        if len(X) > 50000:
            X = X[np.random.default_rng(0).choice(len(X), 50000, replace=False)]
        c = pd.DataFrame(X, columns=fs).rank().corr().to_numpy()
        ctx.view("heat", "Rank correlation", rows=fs, cols=fs, values=np.round(c, 3).tolist(), diverging=True)
    ctx.summary(f"{len(feats)} fields")
    return {"report": {"kind": "stats", "summary": ctx.headline, "metrics": {}}}
