"""Neural-network layer builder (PyTorch) and pretrained vision nodes (torchvision).

Layer nodes only append a spec to a list; ``nn.train`` turns the list into a module, infers every shape, adds the
head for the task and trains it out-of-sample per split/fold. Sequence inputs are the last W sessions of each feature,
standardised with statistics from the training rows only.
"""
from __future__ import annotations

import math
import os

import numpy as np

from .engine import op
from .ops_data import _feats
from .ops_features import folds_of
from .ops_ml import N_JOBS, _report_fit, auc, task_of
from .panel import FlowError, Panel

LAYER_TYPES = {"nn.dense": "dense", "nn.conv1d": "conv1d", "nn.pool": "pool", "nn.lstm": "lstm", "nn.gru": "gru",
               "nn.transformer": "transformer", "nn.dropout": "dropout", "nn.norm": "norm", "nn.globalpool": "globalpool", "nn.flatten": "flatten"}


@op("nn.input")
def nn_input(ctx, ins, p):
    spec = [{"layer": "input", "kind": p["kind"], "window": p["window"] if p["kind"] == "sequence" else 1}]
    ctx.summary("sequence " + str(p["window"]) + " × features" if p["kind"] == "sequence" else "tabular features")
    return {"out": spec}


def _layer_op(ntype: str):
    def run(ctx, ins, p):
        prev = ins.get("in")
        if not prev or prev[0].get("layer") != "input":
            raise FlowError("connect this layer to an Input layer (directly or through other layers)")
        spec = list(prev) + [{"layer": LAYER_TYPES[ntype], **p}]
        shapes = infer_shapes(spec, 16)
        ctx.summary(f"→ {shapes[-1]}")
        return {"out": spec}
    return run


for _t in LAYER_TYPES:
    op(_t)(_layer_op(_t))


def infer_shapes(spec: list[dict], n_feat: int) -> list[str]:
    """Shape after each layer as text ('W×C' for sequences, 'C' for vectors); raises FlowError on an invalid stack."""
    inp = spec[0]
    seq = inp["kind"] == "sequence"
    T, C = int(inp["window"]), n_feat
    out = [f"{T}×{C}" if seq else f"{C}"]
    for L in spec[1:]:
        t = L["layer"]
        if t == "dense":
            C = int(L["units"])
        elif t == "conv1d":
            if not seq:
                raise FlowError("Conv1D needs a sequence input (set the Input layer to 'Sequence')")
            T = (T - int(L["kernel"]) + 2 * (int(L["kernel"]) // 2)) // int(L["stride"]) + 1
            C = int(L["filters"])
        elif t == "pool":
            if not seq:
                raise FlowError("Pool 1D needs a sequence")
            T = max(1, T // int(L["size"]))
        elif t in ("lstm", "gru"):
            if not seq:
                raise FlowError(f"{t.upper()} needs a sequence input")
            C = int(L["units"]) * (2 if L.get("bidirectional") else 1)
            if not L.get("return_sequences"):
                seq = False
        elif t == "transformer":
            if not seq:
                raise FlowError("the Transformer encoder needs a sequence input")
            if int(L["d_model"]) % int(L["heads"]):
                raise FlowError("Transformer: model width must be divisible by heads")
            C = int(L["d_model"])
        elif t in ("globalpool",):
            seq = False
        elif t == "flatten":
            if seq:
                C, seq = T * C, False
        out.append(f"{T}×{C}" if seq else f"{C}")
    return out


# ====================================================================== torch model
def build_module(spec: list[dict], n_feat: int, n_out: int):
    import torch
    from torch import nn

    acts = {"relu": nn.ReLU, "gelu": nn.GELU, "tanh": nn.Tanh, "sigmoid": nn.Sigmoid, "silu": nn.SiLU, "leaky_relu": nn.LeakyReLU}

    class Perm(nn.Module):
        def __init__(self, m):
            super().__init__()
            self.m = m

        def forward(self, x):
            return self.m(x.transpose(1, 2)).transpose(1, 2)

    class RNN(nn.Module):
        def __init__(self, cls, c, L):
            super().__init__()
            self.r = cls(c, int(L["units"]), num_layers=int(L["layers"]), batch_first=True, bidirectional=bool(L.get("bidirectional")),
                         dropout=float(L.get("dropout", 0.0)) if int(L["layers"]) > 1 else 0.0)
            self.seq = bool(L.get("return_sequences"))

        def forward(self, x):
            y, _ = self.r(x)
            return y if self.seq else y[:, -1, :]

    class Enc(nn.Module):
        def __init__(self, c, T, L):
            super().__init__()
            d = int(L["d_model"])
            self.proj = nn.Linear(c, d)
            self.pos = nn.Parameter(torch.zeros(1, max(T, 1), d))
            layer = nn.TransformerEncoderLayer(d, int(L["heads"]), int(L["ff"]), float(L["dropout"]), batch_first=True, norm_first=True)
            self.enc = nn.TransformerEncoder(layer, int(L["layers"]), enable_nested_tensor=False)

        def forward(self, x):
            return self.enc(self.proj(x) + self.pos[:, : x.shape[1]])

    class GPool(nn.Module):
        def __init__(self, mode):
            super().__init__()
            self.mode = mode

        def forward(self, x):
            return x[:, -1, :] if self.mode == "last" else x.mean(1) if self.mode == "avg" else x.amax(1)

    inp = spec[0]
    seq = inp["kind"] == "sequence"
    T, C = int(inp["window"]), n_feat
    mods = []
    for L in spec[1:]:
        t = L["layer"]
        if t == "dense":
            mods.append(nn.Linear(C, int(L["units"])))
            C = int(L["units"])
            if L.get("activation", "none") in acts:
                mods.append(acts[L["activation"]]())
        elif t == "conv1d":
            k = int(L["kernel"])
            mods.append(Perm(nn.Conv1d(C, int(L["filters"]), k, stride=int(L["stride"]), padding=k // 2)))
            T = (T - k + 2 * (k // 2)) // int(L["stride"]) + 1
            C = int(L["filters"])
            if L.get("activation", "none") in acts:
                mods.append(acts[L["activation"]]())
        elif t == "pool":
            s = int(L["size"])
            mods.append(Perm(nn.MaxPool1d(s) if L["mode"] == "max" else nn.AvgPool1d(s)))
            T = max(1, T // s)
        elif t in ("lstm", "gru"):
            mods.append(RNN(nn.LSTM if t == "lstm" else nn.GRU, C, L))
            C = int(L["units"]) * (2 if L.get("bidirectional") else 1)
            if not L.get("return_sequences"):
                seq = False
        elif t == "transformer":
            mods.append(Enc(C, T, L))
            C = int(L["d_model"])
        elif t == "dropout":
            mods.append(nn.Dropout(float(L["p"])))
        elif t == "norm":
            if L["kind"] == "batch":
                mods.append(Perm(nn.BatchNorm1d(C)) if seq else nn.BatchNorm1d(C))
            else:
                mods.append(nn.LayerNorm(C))
        elif t == "globalpool":
            if seq:
                mods.append(GPool(L["mode"]))
                seq = False
        elif t == "flatten":
            if seq:
                mods.append(nn.Flatten())
                C, seq = T * C, False
    if seq:
        mods.append(GPool("last"))
    mods.append(nn.Linear(C, n_out))
    return nn.Sequential(*mods)


def _device(choice: str):
    import torch
    if choice == "cuda" and not torch.cuda.is_available():
        raise FlowError("no CUDA GPU in this worker: use 'auto' or export the workflow to Colab")
    return torch.device("cuda" if choice != "cpu" and torch.cuda.is_available() else "cpu")


def _windows(Fz: np.ndarray, t: np.ndarray, n: np.ndarray, W: int) -> np.ndarray:
    """[S, W, F] windows ending at (t, n) from a standardised [T, N, F] stack."""
    off = np.arange(-W + 1, 1)
    return Fz[t[:, None] + off[None, :], n[:, None], :]


@op("nn.train")
def nn_train(ctx, ins, p):
    import torch
    from torch import nn

    spec, pan = ins["net"], ins["data"]
    if not spec or spec[0].get("layer") != "input":
        raise FlowError("connect a network that starts with an Input layer")
    pan.need("label")
    task = task_of(pan, "auto")
    clf = task == "classification"
    feats = _feats(pan, p["features"])
    if not feats:
        raise FlowError("no input features")
    F = len(feats)
    shapes = infer_shapes(spec, F)
    W = int(spec[0]["window"]) if spec[0]["kind"] == "sequence" else 1
    torch.manual_seed(p["seed"])
    np.random.seed(p["seed"])
    torch.set_num_threads(N_JOBS)
    dev = _device(p["device"])
    ctx.log(f"device {dev}; layers: {' → '.join(L['layer'] for L in spec)}; shapes: {' → '.join(shapes)}")
    T, N = pan.T, pan.N
    stack = np.stack([pan.f[k] for k in feats], -1).astype(np.float32)        # [T, N, F]
    y_all = pan.f["label"]
    tr_mask = pan.f.get("tradable")
    folds = folds_of(pan)
    score = np.full((T, N), np.nan, np.float32)
    is_test = np.full((T, N), np.nan, np.float32)
    live = np.full((T, N), np.nan, np.float32)
    fm, history = [], []
    rng = np.random.default_rng(p["seed"])
    net = None
    lab_rows = np.isfinite(y_all).any(1)
    last_lab = int(np.nonzero(lab_rows)[0][-1]) if lab_rows.any() else -1

    def samples(lo: int, hi: int, need_label: bool):
        lo = max(lo, W - 1)
        if hi <= lo:
            return np.array([], int), np.array([], int)
        sub = np.isfinite(stack[lo:hi]).any(-1)
        if need_label:
            sub &= np.isfinite(y_all[lo:hi])
        if tr_mask is not None:
            sub &= np.isfinite(tr_mask[lo:hi])
        ti, ni = np.nonzero(sub)
        return ti + lo, ni

    for fi, f in enumerate(folds):
        ti, ni = samples(f["train"][0], f["train"][1], True)
        if len(ti) < 500:
            ctx.log(f"fold {fi + 1}: only {len(ti)} samples, skipped")
            continue
        if len(ti) > p["max_rows"]:
            pick = np.sort(rng.choice(len(ti), p["max_rows"], replace=False))
            ti, ni = ti[pick], ni[pick]
        o = np.argsort(ti, kind="stable")
        ti, ni = ti[o], ni[o]
        # standardise with training statistics only
        tr_vals = stack[f["train"][0]:f["train"][1]].reshape(-1, F)
        mu = np.nanmean(tr_vals, 0)
        sd = np.nanstd(tr_vals, 0)
        sd = np.where(sd > 0, sd, 1.0)
        Fz = np.nan_to_num((stack - mu) / sd, nan=0.0, posinf=0.0, neginf=0.0).astype(np.float32)
        y = y_all[ti, ni].astype(np.float32)
        y_mu, y_sd = (0.0, 1.0) if clf else (float(y.mean()), float(y.std() or 1.0))
        yz = (y - y_mu) / y_sd
        cut = int(len(ti) * 0.85)
        idx_tr, idx_va = np.arange(cut), np.arange(cut, len(ti))
        net = build_module(spec, F, 1).to(dev)
        if fi == 0:
            n_par = sum(x.numel() for x in net.parameters())
            ctx.log(f"{n_par:,} trainable parameters")
        opt_cls = {"adamw": torch.optim.AdamW, "adam": torch.optim.Adam, "rmsprop": torch.optim.RMSprop}.get(p["optimizer"])
        opt = opt_cls(net.parameters(), lr=p["lr"], weight_decay=p["weight_decay"]) if opt_cls else \
            torch.optim.SGD(net.parameters(), lr=p["lr"], momentum=0.9, weight_decay=p["weight_decay"])
        sched = None
        if p["scheduler"] == "cosine":
            sched = torch.optim.lr_scheduler.CosineAnnealingLR(opt, T_max=max(1, p["epochs"]))
        elif p["scheduler"] == "plateau":
            sched = torch.optim.lr_scheduler.ReduceLROnPlateau(opt, factor=0.5, patience=1)
        lossf = nn.BCEWithLogitsLoss() if clf else nn.MSELoss()

        def batch_x(sel):
            if W > 1:
                xb = _windows(Fz, ti[sel], ni[sel], W)
            else:
                xb = Fz[ti[sel], ni[sel], :]
            return torch.from_numpy(np.ascontiguousarray(xb)).to(dev)

        best, best_state, bad = math.inf, None, 0
        for ep in range(p["epochs"]):
            net.train()
            perm = rng.permutation(idx_tr)
            tl = 0.0
            for b0 in range(0, len(perm), p["batch"]):
                sel = perm[b0:b0 + p["batch"]]
                if len(sel) < 2:
                    continue
                xb, yb = batch_x(sel), torch.from_numpy(yz[sel]).to(dev)
                opt.zero_grad()
                loss = lossf(net(xb).squeeze(-1), yb)
                loss.backward()
                torch.nn.utils.clip_grad_norm_(net.parameters(), 1.0)
                opt.step()
                tl += loss.item() * len(sel)
            net.eval()
            vl, preds = 0.0, []
            with torch.no_grad():
                for b0 in range(0, len(idx_va), 4096):
                    sel = idx_va[b0:b0 + 4096]
                    out = net(batch_x(sel)).squeeze(-1)
                    vl += float(lossf(out, torch.from_numpy(yz[sel]).to(dev))) * len(sel)
                    preds.append(out.float().cpu().numpy())
            vl /= max(1, len(idx_va))
            tl /= max(1, len(idx_tr))
            va_auc = auc(y[idx_va], np.concatenate(preds)) if clf and preds else None
            history.append({"fold": fi + 1, "epoch": ep + 1, "train": tl, "val": vl, "val_auc": va_auc})
            ctx.progress((fi + (ep + 1) / p["epochs"]) / len(folds), f"fold {fi + 1} epoch {ep + 1}: val {vl:.4f}" + (f" AUC {va_auc:.3f}" if va_auc else ""))
            if sched is not None:
                sched.step(vl) if p["scheduler"] == "plateau" else sched.step()
            if vl < best - 1e-5:
                best, bad = vl, 0
                best_state = {k: v.detach().clone() for k, v in net.state_dict().items()}
            else:
                bad += 1
                if p["patience"] and bad >= p["patience"]:
                    break
        if best_state is not None:
            net.load_state_dict(best_state)
        net.eval()
        te_t, te_n = samples(f["test"][0], f["test"][1], False)
        if len(te_t):
            outs = []
            with torch.no_grad():
                for b0 in range(0, len(te_t), 4096):
                    sl = slice(b0, b0 + 4096)
                    xb = _windows(Fz, te_t[sl], te_n[sl], W) if W > 1 else Fz[te_t[sl], te_n[sl], :]
                    o_ = net(torch.from_numpy(np.ascontiguousarray(xb)).to(dev)).squeeze(-1).float().cpu().numpy()
                    outs.append(o_)
            s = np.concatenate(outs)
            s = 1 / (1 + np.exp(-s)) if clf else s * y_sd + y_mu
            score[te_t, te_n] = s
            yt = y_all[te_t, te_n]
            lab = np.isfinite(yt)
            is_test[te_t[lab], te_n[lab]] = 1
            fm.append({"fold": fi + 1, "from": pan.date_str(f["test"][0]), "train": int(len(ti)), "test": int(lab.sum()),
                       **({"auc": auc(yt[lab], s[lab])} if clf and lab.any() else {})})
            if p["refit_live"] and fi == len(folds) - 1:
                lt, ln = samples(last_lab + 1, T, False)
                if len(lt):
                    with torch.no_grad():
                        xb = _windows(Fz, lt, ln, W) if W > 1 else Fz[lt, ln, :]
                        o_ = net(torch.from_numpy(np.ascontiguousarray(xb)).to(dev)).squeeze(-1).float().cpu().numpy()
                    live[lt, ln] = 1 / (1 + np.exp(-o_)) if clf else o_ * y_sd + y_mu
    if net is None:
        raise FlowError("no fold had enough samples to train")
    out = pan.with_fields({"score": score, "is_test": is_test, "score_live": live})
    if "fwd_ret" not in out.f:
        pass
    res = _report_fit(ctx, f"Network ({' → '.join(L['layer'] for L in spec[1:]) or 'linear'})", out, fm, task)
    if history:
        series = []
        for fi in sorted({h["fold"] for h in history}):
            hs = [h for h in history if h["fold"] == fi]
            series.append({"name": f"F{fi} train", "pts": [[h["epoch"], h["train"]] for h in hs]})
            series.append({"name": f"F{fi} val", "pts": [[h["epoch"], h["val"]] for h in hs]})
        ctx.view("line", "Loss by epoch", series=series[:12], x="num")
    ctx.view("table", "Layers", columns=["#", "layer", "settings", "output"],
             rows=[[i, L["layer"], ", ".join(f"{k}={v}" for k, v in L.items() if k != "layer"), shapes[i]] for i, L in enumerate(spec)])
    state = {k: v.detach().cpu() for k, v in net.state_dict().items()}
    model = {"kind": "torch", "spec": spec, "features": feats, "state": state, "task": task, "history": history, "folds": fm,
             "summary": ctx.headline, **res}
    return {"model": model, "pred": out}


# ====================================================================== chart images
def render(o, h, l, c, v, S: int, style: str, volume: bool) -> np.ndarray:
    W = len(c)
    img = np.zeros((S, S), np.uint8)
    Hp = int(S * 0.8) if volume else S
    lo, hi = np.nanmin(l), np.nanmax(h)
    if not (hi > lo):
        hi = lo + 1e-6
    wd = max(1, S // W)

    def row(x):
        return np.clip(((Hp - 1) * (1 - (x - lo) / (hi - lo))).astype(int), 0, Hp - 1)

    rh, rl, ro, rc = row(h), row(l), row(o), row(c)
    for d in range(W):
        x0 = d * wd
        if x0 >= S:
            break
        cx = min(S - 1, x0 + wd // 2)
        if style == "line":
            if d:
                a, b = sorted((int(rc[d - 1]), int(rc[d])))
                img[a:b + 1, x0] = 255
            img[rc[d], x0:x0 + wd] = 255
            continue
        img[rh[d]:rl[d] + 1, cx] = 255
        if style == "candle" and wd >= 2:
            a, b = sorted((int(ro[d]), int(rc[d])))
            img[a:b + 1, x0:x0 + wd] = 255 if c[d] >= o[d] else 128
        else:
            img[ro[d], x0] = 255
            img[rc[d], min(S - 1, x0 + wd - 1)] = 255
    if volume and np.isfinite(v).any() and np.nanmax(v) > 0:
        vh = (S - Hp - 1) * (np.nan_to_num(v) / np.nanmax(v))
        for d in range(W):
            x0 = d * wd
            if x0 >= S:
                break
            k = int(vh[d])
            if k > 0:
                img[S - k:S, min(S - 1, x0 + wd // 2)] = 200
    return img


@op("cv.charts")
def cv_charts(ctx, ins, p):
    pan: Panel = ins["in"]
    pan.need("open", "high", "low", "close")
    W, S = p["window"], p["size"]
    c = pan.f["close"]
    T, N = c.shape
    ok = np.isfinite(c)
    full = np.lib.stride_tricks.sliding_window_view(ok, W, axis=0).all(-1)          # [T-W+1, N]
    rows = np.arange(W - 1, T)
    stride_ok = ((T - 1 - rows) % p["stride"]) == 0                                  # aligned so the latest date is included
    cand = full & stride_ok[:, None]
    ti, ni = np.nonzero(cand)
    ti = ti + W - 1
    if len(ti) > p["max_images"]:
        rng = np.random.default_rng(p["seed"])
        latest = ti == ti.max()
        keep = np.nonzero(latest)[0]
        rest = np.nonzero(~latest)[0]
        pick = rng.choice(rest, max(0, p["max_images"] - len(keep)), replace=False)
        sel = np.sort(np.concatenate([keep, pick]))
        ti, ni = ti[sel], ni[sel]
    X = np.zeros((len(ti), S, S), np.uint8)
    o, h, l, v = pan.f["open"], pan.f["high"], pan.f["low"], pan.f.get("volume", np.full_like(c, np.nan))
    for i, (t, n) in enumerate(zip(ti, ni)):
        sl = slice(t - W + 1, t + 1)
        X[i] = render(o[sl, n], h[sl, n], l[sl, n], c[sl, n], v[sl, n], S, p["style"], p["volume"])
        if i % 2000 == 0:
            ctx.progress(i / max(1, len(ti)), f"{i:,}/{len(ti):,} images")
    show = np.linspace(0, len(ti) - 1, min(8, len(ti))).astype(int) if len(ti) else []
    ctx.view("images", "Sample chart images", size=S, items=[{"label": f"{pan.syms[ni[i]]} {pan.date_str(ti[i])}", "px": X[i].ravel().tolist()} for i in show])
    ctx.summary(f"{len(ti):,} images · {S}px · {W} sessions")
    return {"images": {"X": X, "t": ti, "n": ni, "size": S, "window": W, "dates": pan.dates, "syms": pan.syms, "summary": f"{len(ti):,} images"}}


_BACKBONE_RES = {"vit_b_16": 224}


def _backbone(name: str, dev):
    import torch
    import torchvision
    from torch import nn
    try:
        m = torchvision.models.get_model(name, weights="DEFAULT")
    except Exception as exc:  # noqa: BLE001 - download or name problems
        raise FlowError(f"could not load pretrained {name} weights ({exc}); the first use downloads them from the internet") from exc
    if hasattr(m, "fc"):
        dim = m.fc.in_features
        m.fc = nn.Identity()
    elif name.startswith("convnext"):
        dim = m.classifier[2].in_features
        m.classifier[2] = nn.Identity()
    elif hasattr(m, "heads"):
        dim = m.heads.head.in_features
        m.heads = nn.Identity()
    else:
        lin = [x for x in m.classifier.modules() if isinstance(x, nn.Linear)] if isinstance(m.classifier, nn.Module) else []
        dim = lin[0].in_features if lin else m.classifier.in_features
        m.classifier = nn.Identity()
    return m.to(dev), dim, torch


def _to_tensor(xb: np.ndarray, res: int, torch):
    import torch.nn.functional as Fn
    x = torch.from_numpy(xb).float().div_(255.0).unsqueeze(1)
    x = Fn.interpolate(x, size=(res, res), mode="bilinear", align_corners=False).repeat(1, 3, 1, 1)
    mean = torch.tensor([0.485, 0.456, 0.406]).view(1, 3, 1, 1)
    std = torch.tensor([0.229, 0.224, 0.225]).view(1, 3, 1, 1)
    return (x - mean) / std


@op("cv.embed")
def cv_embed(ctx, ins, p):
    im, pan = ins["images"], ins["in"]
    if im["dates"] is not pan.dates and (len(im["dates"]) != pan.T or len(im["syms"]) != pan.N):
        raise FlowError("the images must come from the same panel (connect Chart images and this node to the same upstream)")
    dev = _device(p["device"])
    import torch
    torch.set_num_threads(N_JOBS)
    m, dim, _ = _backbone(p["backbone"], dev)
    m.eval()
    res = _BACKBONE_RES.get(p["backbone"], 112)
    X = im["X"]
    E = np.zeros((len(X), dim), np.float32)
    with torch.no_grad():
        for b0 in range(0, len(X), p["batch"]):
            xb = _to_tensor(X[b0:b0 + p["batch"]], res, torch).to(dev)
            E[b0:b0 + p["batch"]] = m(xb).float().cpu().numpy()
            ctx.progress(b0 / max(1, len(X)), f"{b0:,}/{len(X):,} images through {p['backbone']}")
    # PCA fitted on the earliest 60% of images (no look-ahead into the test period)
    order_ = np.argsort(im["t"], kind="stable")
    fit_rows = order_[: max(10, int(len(order_) * 0.6))]
    mu = E[fit_rows].mean(0)
    _, sv, Vt = np.linalg.svd(E[fit_rows] - mu, full_matrices=False)
    k = min(p["dims"], Vt.shape[0])
    Z = (E - mu) @ Vt[:k].T
    expl = float((sv[:k] ** 2).sum() / (sv ** 2).sum()) if sv.size else 0.0
    new = {}
    for j in range(k):
        a = np.full((pan.T, pan.N), np.nan, np.float32)
        a[im["t"], im["n"]] = Z[:, j]
        new[f"img_{j}"] = a
    ctx.view("metrics", "Embeddings", items=[{"label": "Backbone", "value": p["backbone"]}, {"label": "Raw dimension", "value": dim},
                                             {"label": "PCA dimensions", "value": k}, {"label": "Variance kept", "value": expl, "fmt": "pct"},
                                             {"label": "Images", "value": f"{len(X):,}"}, {"label": "Device", "value": str(dev)}])
    ctx.summary(f"{p['backbone']} → {k} features ({expl:.0%} variance)")
    return {"out": pan.with_fields(new)}


@op("cv.finetune")
def cv_finetune(ctx, ins, p):
    import torch
    from torch import nn

    im, pan = ins["images"], ins["in"]
    pan.need("label")
    task = task_of(pan, "auto")
    clf = task == "classification"
    dev = _device(p["device"])
    torch.manual_seed(p["seed"])
    torch.set_num_threads(N_JOBS)
    res = 96
    X, ti, ni = im["X"], im["t"], im["n"]
    y_img = pan.f["label"][ti, ni]
    folds = folds_of(pan)
    score = np.full((pan.T, pan.N), np.nan, np.float32)
    is_test = np.full((pan.T, pan.N), np.nan, np.float32)
    fm = []
    rng = np.random.default_rng(p["seed"])
    for fi, f in enumerate(folds):
        tr = np.nonzero((ti >= f["train"][0]) & (ti < f["train"][1]) & np.isfinite(y_img))[0]
        te = np.nonzero((ti >= f["test"][0]) & (ti < f["test"][1]))[0]
        if len(tr) < 200 or not len(te):
            continue
        if len(tr) > 6000:
            tr = np.sort(rng.choice(tr, 6000, replace=False))
            ctx.log(f"fold {fi + 1}: training on 6,000 sampled images (CPU budget; export to Colab for more)")
        m, dim, _ = _backbone(p["backbone"], dev)
        for prm in m.parameters():
            prm.requires_grad = p["train_last"] == "all"
        if p["train_last"] == "last_block":
            blocks = [c for c in m.children() if any(True for _ in c.parameters())]
            for prm in (blocks[-1].parameters() if blocks else []):
                prm.requires_grad = True
        head = nn.Linear(dim, 1).to(dev)
        params = [q for q in list(m.parameters()) + list(head.parameters()) if q.requires_grad]
        opt = torch.optim.AdamW(params, lr=p["lr"])
        lossf = nn.BCEWithLogitsLoss() if clf else nn.MSELoss()
        yv = y_img[tr].astype(np.float32)
        ymu, ysd = (0.0, 1.0) if clf else (float(yv.mean()), float(yv.std() or 1))
        for ep in range(p["epochs"]):
            m.train()
            perm = rng.permutation(len(tr))
            for b0 in range(0, len(perm), p["batch"]):
                sel = tr[perm[b0:b0 + p["batch"]]]
                xb = _to_tensor(X[sel], res, torch).to(dev)
                yb = torch.from_numpy(((y_img[sel] - ymu) / ysd).astype(np.float32)).to(dev)
                opt.zero_grad()
                loss = lossf(head(m(xb)).squeeze(-1), yb)
                loss.backward()
                opt.step()
                ctx.progress((fi + (ep + b0 / len(perm)) / p["epochs"]) / len(folds), f"fold {fi + 1} epoch {ep + 1}")
        m.eval()
        outs = []
        with torch.no_grad():
            for b0 in range(0, len(te), 512):
                xb = _to_tensor(X[te[b0:b0 + 512]], res, torch).to(dev)
                outs.append(head(m(xb)).squeeze(-1).float().cpu().numpy())
        s = np.concatenate(outs)
        s = 1 / (1 + np.exp(-s)) if clf else s * ysd + ymu
        score[ti[te], ni[te]] = s
        lab = np.isfinite(y_img[te])
        is_test[ti[te][lab], ni[te][lab]] = 1
        fm.append({"fold": fi + 1, "from": pan.date_str(f["test"][0]), "train": int(len(tr)), "test": int(lab.sum()),
                   **({"auc": auc(y_img[te][lab], s[lab])} if clf and lab.any() else {})})
    if not fm:
        raise FlowError("no fold had enough images")
    out = pan.with_fields({"score": score, "is_test": is_test, "score_live": np.full((pan.T, pan.N), np.nan, np.float32)})
    res_ = _report_fit(ctx, f"Fine-tuned {p['backbone']}", out, fm, task)
    return {"model": {"kind": "cnn", "backbone": p["backbone"], "task": task, "folds": fm, "summary": ctx.headline, **res_}, "pred": out}


__all__ = ["infer_shapes", "build_module", "render", "os"]
