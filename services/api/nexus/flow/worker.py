"""AI Workflow worker: a long-running process that executes workflow graphs for the gateway.

Started by ``nexus.flow.service`` as ``uv run --no-project --with <ml libs> python -I worker.py``. Protocol: one JSON
object per line on stdin (commands) and on the original stdout (events). Everything else any library prints goes to
stderr (the gateway writes it to data/logs/flow_worker.log), so a stray print cannot corrupt the protocol.

Run directly for a one-off graph (also how the Colab export runs it):
    python -I worker.py --graph workflow.json --paths paths.json
"""
from __future__ import annotations

import json
import os
import sys
import time
import warnings
from pathlib import Path

warnings.filterwarnings("ignore", category=RuntimeWarning)
warnings.filterwarnings("ignore", category=FutureWarning)
ROOT = Path(__file__).resolve().parents[2]          # services/api (isolated mode does not add it to sys.path)
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _proto():
    out = os.fdopen(os.dup(1), "w", buffering=1, encoding="utf-8", newline="\n")
    os.dup2(2, 1)                                   # C-level prints (LightGBM, torch) now land on stderr
    sys.stdout = sys.stderr
    return out


def libs() -> dict:
    from importlib import metadata, util
    out = {}
    for mod, dist in (("numpy", "numpy"), ("pandas", "pandas"), ("sklearn", "scikit-learn"), ("lightgbm", "lightgbm"), ("xgboost", "xgboost"),
                      ("torch", "torch"), ("torchvision", "torchvision"), ("transformers", "transformers")):
        if util.find_spec(mod) is None:
            out[mod] = None
            continue
        try:
            out[mod] = metadata.version(dist)
        except metadata.PackageNotFoundError:
            out[mod] = "?"
    return out


def main() -> int:
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--graph")
    ap.add_argument("--paths")
    ap.add_argument("--target")
    a = ap.parse_args()
    if a.graph:                                       # one-shot mode (Colab / command line): human-readable output
        for s in (sys.stdout, sys.stderr):
            try:
                s.reconfigure(encoding="utf-8", errors="replace")
            except (AttributeError, ValueError):
                pass
        from nexus.flow import datasets, engine, ops_bt, ops_data, ops_features, ops_ml, ops_nlp, ops_nn  # noqa: F401
        graph = json.loads(Path(a.graph).read_text(encoding="utf-8"))
        paths = json.loads(Path(a.paths).read_text(encoding="utf-8")) if a.paths else {}
        eng = engine.Engine(datasets.Sources(paths))

        def show(d: dict) -> None:
            if d.get("ev") == "node":
                print(f"[{d['status']:>7}] {d['node']}: {d.get('summary') or d.get('error') or ''}", flush=True)
            elif d.get("ev") == "log":
                print(f"          {d['msg']}", flush=True)
        res = eng.run(graph, a.target, show)
        print(json.dumps(res))
        return 0 if res["ok"] else 1

    proto = _proto()

    def emit(d: dict) -> None:
        proto.write(json.dumps(d, default=lambda x: None, allow_nan=False) + "\n")
        proto.flush()

    t0 = time.time()
    from nexus.flow import datasets, engine, ops_bt, ops_data, ops_features, ops_ml, ops_nlp, ops_nn  # noqa: F401
    emit({"ev": "ready", "pid": os.getpid(), "libs": libs(), "python": sys.version.split()[0], "import_s": round(time.time() - t0, 2)})
    eng: engine.Engine | None = None
    version = None
    sys.stdin.reconfigure(encoding="utf-8")
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        cmd = msg.get("cmd")
        if cmd == "ping":
            emit({"ev": "pong", "cache": len(eng.cache) if eng else 0})
        elif cmd == "clear":
            if eng:
                eng.cache.clear()
            emit({"ev": "cleared"})
        elif cmd == "run":
            rid = msg.get("run")
            src = datasets.Sources(msg.get("paths") or {})
            v = src.version()
            if eng is None:
                eng = engine.Engine(src)
            elif v != version:
                eng.sources = src                     # new data files: fresh loaders (source-node keys change too)
            else:
                eng.sources.universe = src.universe
                eng.sources.p = src.p
            version = v

            def ev(d: dict, rid=rid) -> None:
                d["run"] = rid
                try:
                    emit(d)
                except (TypeError, ValueError):
                    emit({"ev": "node", "run": rid, "node": d.get("node"), "status": d.get("status"), "error": "result not serialisable"})
            try:
                res = eng.run(msg.get("graph") or {}, msg.get("target"), ev)
                emit({"ev": "done", "run": rid, **res})
            except Exception as exc:  # noqa: BLE001 - keep the worker alive
                emit({"ev": "done", "run": rid, "ok": False, "error": f"{type(exc).__name__}: {exc}"[:500]})
        elif cmd == "exit":
            break
    return 0


if __name__ == "__main__":
    sys.exit(main())
