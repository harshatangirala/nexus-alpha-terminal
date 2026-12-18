"""Workflow engine: validate a graph against the catalog, order it, run each node once, cache outputs.

A node's cache key is a hash of its type, its parameters and the keys of its inputs (plus the data-file versions for
source nodes), so re-running after a change recomputes only that node and what is downstream of it, like Dataiku's
smart rebuild. The cache lives in the long-running worker process and is bounded by memory.
"""
from __future__ import annotations

import hashlib
import json
import math
import time
import traceback
from collections import OrderedDict
from typing import Any, Callable

import numpy as np
import pandas as pd

from .catalog import BY_TYPE
from .panel import FlowError, Panel

OPS: dict[str, Callable] = {}
CACHE_MAX_BYTES = 2_500_000_000
VOLATILE = {"src.snapshot", "src.news", "out.publish", "out.csv"}     # always re-run (live data or side effects)


def op(ntype: str):
    def deco(fn):
        if ntype not in BY_TYPE:
            raise KeyError(f"op {ntype} has no catalog entry")
        OPS[ntype] = fn
        return fn
    return deco


class Cancelled(Exception):
    pass


# ====================================================================== graph checks
def coerce(spec: dict, raw: dict | None) -> dict:
    out = {}
    raw = raw or {}
    for p in spec["params"]:
        v = raw.get(p["id"], p["default"])
        t = p["type"]
        try:
            if t == "int":
                v = int(round(float(v)))
                if p.get("min") is not None:
                    v = max(int(p["min"]), v)
                if p.get("max") is not None:
                    v = min(int(p["max"]), v)
            elif t == "float":
                v = float(v)
                if not math.isfinite(v):
                    v = float(p["default"])
                if p.get("min") is not None:
                    v = max(float(p["min"]), v)
                if p.get("max") is not None:
                    v = min(float(p["max"]), v)
            elif t == "bool":
                v = bool(v)
            elif t == "multi":
                v = [str(x) for x in (v or [])][:200]
            elif t == "rules":
                v = [{"a": str(r.get("a", ""))[:60], "op": str(r.get("op", ">"))[:3], "b": str(r.get("b", ""))[:60]}
                     for r in (v or []) if isinstance(r, dict)][:20]
            else:
                v = "" if v is None else str(v)[:4000]
            if t == "select" and isinstance(p.get("options"), list):
                vals = [o[0] for o in p["options"]]
                if v not in vals:
                    v = p["default"]
        except (TypeError, ValueError):
            v = p["default"]
        out[p["id"]] = v
    return out


def validate(graph: dict) -> tuple[dict, list[str]]:
    """Returns (normalised graph, errors). Normalised: nodes {id: {type, params}}, inputs {id: {port: (src, port)}}."""
    errs: list[str] = []
    nodes = {}
    for n in graph.get("nodes", [])[:400]:
        nid, t = str(n.get("id", "")), n.get("type")
        if not nid or t not in BY_TYPE:
            errs.append(f"unknown node type {t!r}")
            continue
        if t not in OPS:
            errs.append(f"{BY_TYPE[t]['label']}: not implemented")
            continue
        nodes[nid] = {"type": t, "params": coerce(BY_TYPE[t], n.get("params")), "label": str(n.get("label") or BY_TYPE[t]["label"])[:80]}
    inputs: dict[str, dict[str, tuple[str, str]]] = {k: {} for k in nodes}
    for e in graph.get("edges", [])[:2000]:
        s, t = str(e.get("source")), str(e.get("target"))
        sh, th = str(e.get("sourceHandle") or "out"), str(e.get("targetHandle") or "in")
        if s not in nodes or t not in nodes:
            continue
        so = {p["id"]: p for p in BY_TYPE[nodes[s]["type"]]["outputs"]}
        ti = {p["id"]: p for p in BY_TYPE[nodes[t]["type"]]["inputs"]}
        if sh not in so or th not in ti:
            errs.append(f"{nodes[t]['label']}: bad connection {sh}->{th}")
            continue
        if so[sh]["type"] != ti[th]["type"]:
            errs.append(f"{nodes[t]['label']}: {ti[th]['label']} needs {ti[th]['type']}, got {so[sh]['type']}")
            continue
        inputs[t][th] = (s, sh)
    for nid, n in nodes.items():
        for p in BY_TYPE[n["type"]]["inputs"]:
            if not p["optional"] and p["id"] not in inputs[nid]:
                n["missing"] = f"connect its '{p['label']}' input"
    # cycles
    state: dict[str, int] = {}

    def visit(u: str, depth: int = 0) -> bool:
        if state.get(u) == 1:
            return False
        if state.get(u) == 2:
            return True
        state[u] = 1
        ok = all(visit(src, depth + 1) for src, _ in inputs[u].values())
        state[u] = 2
        return ok

    for u in nodes:
        if not visit(u):
            errs.append("the graph has a cycle")
            break
    return {"nodes": nodes, "inputs": inputs}, errs


def order(g: dict, target: str | None) -> list[str]:
    nodes, inputs = g["nodes"], g["inputs"]
    need: set[str] = set()

    def up(u: str) -> None:
        if u in need:
            return
        need.add(u)
        for src, _ in inputs[u].values():
            up(src)

    if target and target in nodes:
        up(target)
    else:
        need = set(nodes)
    out, seen = [], set()

    def visit(u: str) -> None:
        if u in seen:
            return
        seen.add(u)
        for src, _ in sorted(inputs[u].values()):
            visit(src)
        out.append(u)

    for u in sorted(need):
        visit(u)
    return [u for u in out if u in need]


# ====================================================================== views
def clean(v: Any) -> Any:
    """JSON-safe: NaN/inf -> None, numpy scalars -> Python."""
    if isinstance(v, dict):
        return {str(k): clean(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [clean(x) for x in v]
    if isinstance(v, np.ndarray):
        return clean(v.tolist())
    if isinstance(v, (np.floating, float)):
        f = float(v)
        return round(f, 6) if math.isfinite(f) else None
    if isinstance(v, (np.integer,)):
        return int(v)
    if isinstance(v, (np.bool_,)):
        return bool(v)
    if isinstance(v, pd.Timestamp):
        return str(v.date()) if v.hour == 0 and v.minute == 0 else v.isoformat()
    return v


def thin(pts: list, n: int = 1200) -> list:
    if len(pts) <= n:
        return pts
    step = len(pts) / n
    out = [pts[int(i * step)] for i in range(n)]
    if out[-1] is not pts[-1]:
        out.append(pts[-1])
    return out


def panel_views(p: Panel) -> list[dict]:
    fields = p.fields
    last = p.T - 1
    # latest row with data
    if "close" in p.f:
        cnt = np.isfinite(p.f["close"]).sum(1)
        nz = np.nonzero(cnt)[0]
        if len(nz):
            last = int(nz[-1])
    show = fields[:40]
    rows = []
    for j, s in enumerate(p.syms[:300]):
        rows.append([s] + [p.f[k][last, j] for k in show])
    stats = []
    for k in fields[:80]:
        a = p.f[k]
        fin = np.isfinite(a)
        cnt = int(fin.sum())
        if cnt:
            v = a[fin]
            stats.append([k, cnt, round(100 * (1 - cnt / a.size), 1), float(np.mean(v)), float(np.std(v)), float(np.min(v)),
                          float(np.quantile(v, 0.5)), float(np.max(v))])
        else:
            stats.append([k, 0, 100.0, None, None, None, None, None])
    first = p.date_str(0) if p.T else "—"
    lastd = p.date_str(p.T - 1) if p.T else "—"
    metrics = [{"label": "Dates", "value": p.T, "sub": f"{first} → {lastd}"}, {"label": "Symbols", "value": p.N},
               {"label": "Fields", "value": len(fields)}, {"label": "Memory", "value": f"{p.nbytes() / 1e6:.1f} MB"}]
    if "_label" in p.info:
        lb = p.info["_label"]
        metrics.append({"label": "Target", "value": lb.get("target", "?"), "sub": f"h = {lb.get('h')}"})
    if "_split" in p.info:
        sp = p.info["_split"]
        metrics.append({"label": "Validation", "value": sp.get("kind"), "sub": sp.get("desc", "")})
    if p.info.get("split_repairs"):
        metrics.append({"label": "Split repairs", "value": p.info["split_repairs"]})
    out = [{"kind": "metrics", "title": "Panel", "items": metrics},
           {"kind": "table", "title": f"Cross-section on {p.date_str(last) if p.T else '—'}", "columns": ["sym"] + show, "rows": rows,
            "total": p.N}]
    out.append({"kind": "table", "title": "Field statistics", "columns": ["field", "values", "missing %", "mean", "std", "min", "median", "max"],
                "rows": stats})
    if p.bench.get("NIFTY") is not None and p.info.get("freq") in ("1D", "W", "M"):
        b = p.bench["NIFTY"]
        pts = [[int(t) * 1000, float(v)] for t, v in zip(p.dates, b) if np.isfinite(v)]
        out.append({"kind": "line", "title": "Benchmark (NIFTY 50)", "series": [{"name": "NIFTY 50", "pts": thin(pts)}], "x": "time"})
    return out


def table_views(df: pd.DataFrame, title: str = "Table", rows: int = 200) -> list[dict]:
    cols = [c for c in df.columns if not str(c).startswith("_")][:40]
    return [{"kind": "metrics", "title": title, "items": [{"label": "Rows", "value": len(df)}, {"label": "Columns", "value": len(df.columns)}]},
            {"kind": "table", "title": title, "columns": [str(c) for c in cols], "rows": df[cols].head(rows).values.tolist(), "total": len(df)}]


def summarize(outs: dict) -> str:
    parts = []
    for v in outs.values():
        if isinstance(v, Panel):
            parts.append(f"{v.T}×{v.N} · {len(v.f)} fields")
        elif isinstance(v, pd.DataFrame):
            parts.append(f"{len(v)} rows")
        elif isinstance(v, dict) and v.get("summary"):
            parts.append(str(v["summary"]))
        elif isinstance(v, list) and v and isinstance(v[0], dict) and "layer" in v[0]:
            parts.append(f"{len(v)} layers")
    return " · ".join(parts)[:160]


def size_of(outs: dict) -> int:
    n = 0
    for v in outs.values():
        if isinstance(v, Panel):
            n += v.nbytes()
        elif isinstance(v, pd.DataFrame):
            n += int(v.memory_usage(deep=False).sum())
        elif isinstance(v, dict) and isinstance(v.get("X"), np.ndarray):
            n += v["X"].nbytes
        else:
            n += 1_000_000
    return n


# ====================================================================== context
class Ctx:
    def __init__(self, engine: "Engine", nid: str, label: str, emit: Callable[[dict], None]) -> None:
        self.engine, self.nid, self.label, self._emit = engine, nid, label, emit
        self.views: list[dict] = []
        self.logs: list[str] = []
        self.headline: str | None = None
        self.sources = engine.sources
        self._last_p = 0.0

    def log(self, msg: str) -> None:
        msg = str(msg)[:500]
        self.logs.append(msg)
        self._emit({"ev": "log", "node": self.nid, "msg": msg})

    def progress(self, frac: float, msg: str = "") -> None:
        now = time.monotonic()
        if now - self._last_p < 0.4 and frac < 1:
            return
        self._last_p = now
        self._emit({"ev": "progress", "node": self.nid, "p": round(max(0.0, min(1.0, frac)), 3), "msg": str(msg)[:120]})

    def view(self, kind: str, title: str, **data) -> None:
        self.views.append({"kind": kind, "title": title, **data})

    def summary(self, text: str) -> None:
        self.headline = str(text)[:160]


# ====================================================================== engine
class Engine:
    def __init__(self, sources) -> None:
        self.sources = sources
        self.cache: OrderedDict[str, dict] = OrderedDict()

    def _sig(self, nid: str, g: dict, sigs: dict[str, str]) -> str:
        n = g["nodes"][nid]
        ins = {port: f"{sigs.get(src, '?')}:{sp}" for port, (src, sp) in sorted(g["inputs"][nid].items())}
        extra = ""
        if n["type"].startswith("src."):
            extra = self.sources.version()
        if n["type"] in VOLATILE:
            extra += f"|{time.time()}"
        raw = json.dumps([n["type"], n["params"], ins, extra], sort_keys=True, default=str)
        return hashlib.sha1(raw.encode()).hexdigest()

    def _store(self, sig: str, entry: dict) -> None:
        self.cache[sig] = entry
        self.cache.move_to_end(sig)
        total = sum(e["bytes"] for e in self.cache.values())
        while total > CACHE_MAX_BYTES and len(self.cache) > 1:
            _, old = self.cache.popitem(last=False)
            total -= old["bytes"]

    def run(self, graph: dict, target: str | None, emit: Callable[[dict], None]) -> dict:
        g, errs = validate(graph)
        if errs:
            emit({"ev": "graph_error", "errors": errs[:20]})
        seq = order(g, target)
        emit({"ev": "plan", "nodes": seq})
        sigs: dict[str, str] = {}
        failed: set[str] = set()
        results: dict[str, dict] = {}
        t_run = time.monotonic()
        for nid in seq:
            n = g["nodes"][nid]
            label = n["label"]
            ups = [src for src, _ in g["inputs"][nid].values()]
            if n.get("missing"):
                failed.add(nid)
                emit({"ev": "node", "node": nid, "status": "error", "error": f"{label}: {n['missing']}"})
                continue
            if any(u in failed for u in ups):
                failed.add(nid)
                emit({"ev": "node", "node": nid, "status": "skipped", "error": "an upstream node failed"})
                continue
            sig = self._sig(nid, g, sigs)
            sigs[nid] = sig
            hit = self.cache.get(sig)
            if hit is not None:
                self.cache.move_to_end(sig)
                results[nid] = hit
                emit({"ev": "node", "node": nid, "status": "cached", "ms": hit["ms"], "summary": hit["summary"], "views": hit["views"],
                      "logs": hit["logs"], "fields": hit.get("fields")})
                continue
            emit({"ev": "node", "node": nid, "status": "running"})
            ctx = Ctx(self, nid, label, emit)
            ins = {}
            for port, (src, sp) in g["inputs"][nid].items():
                ins[port] = results[src]["outs"].get(sp)
            t0 = time.monotonic()
            try:
                outs = OPS[n["type"]](ctx, ins, n["params"]) or {}
            except FlowError as exc:
                failed.add(nid)
                emit({"ev": "node", "node": nid, "status": "error", "error": str(exc)[:800], "logs": ctx.logs})
                continue
            except MemoryError:
                failed.add(nid)
                emit({"ev": "node", "node": nid, "status": "error", "error": "out of memory: use a smaller universe, fewer features or fewer rows",
                      "logs": ctx.logs})
                continue
            except ImportError as exc:
                failed.add(nid)
                emit({"ev": "node", "node": nid, "status": "error",
                      "error": f"a library is missing in the worker environment ({exc}). Restart the worker from the toolbar; "
                               "it installs PyTorch / transformers on first start.", "logs": ctx.logs})
                continue
            except Exception as exc:  # noqa: BLE001 - shown on the node, worker keeps running
                failed.add(nid)
                tb = traceback.format_exc(limit=6)
                emit({"ev": "node", "node": nid, "status": "error", "error": f"{type(exc).__name__}: {exc}"[:800], "trace": tb[-3000:],
                      "logs": ctx.logs})
                continue
            ms = int((time.monotonic() - t0) * 1000)
            views = list(ctx.views)
            if not views:
                for v in outs.values():
                    if isinstance(v, Panel):
                        views = panel_views(v)
                        break
                    if isinstance(v, pd.DataFrame):
                        views = table_views(v)
                        break
            fields = None
            for v in outs.values():
                if isinstance(v, Panel):
                    fields = v.fields[:400]
                    break
                if isinstance(v, pd.DataFrame):
                    fields = [str(c) for c in v.columns][:400]
                    break
            summ = ctx.headline or summarize(outs)
            views = clean(views)
            entry = {"outs": outs, "views": views, "summary": summ, "ms": ms, "logs": ctx.logs, "bytes": size_of(outs), "fields": fields}
            results[nid] = entry
            if n["type"] not in VOLATILE:
                self._store(sig, entry)
            emit({"ev": "node", "node": nid, "status": "done", "ms": ms, "summary": summ, "views": views, "logs": ctx.logs, "fields": fields})
        return {"ok": not failed, "failed": sorted(failed), "ms": int((time.monotonic() - t_run) * 1000)}
