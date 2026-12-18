"""Gateway side of the AI Workflow Studio: workflows on disk, the worker process, runs, datasets, Colab export.

The worker is a separate ``uv run --no-project --with <ml libs> python -I worker.py`` process (below-normal priority,
no window). It is read by a thread, so it works with any event loop, and a run is cancelled by killing it (the next
run starts a fresh worker). Nothing here can reach a broker.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import subprocess
import threading
import time
import uuid
from collections import deque
from pathlib import Path

from .catalog import catalog
from .datasets import preview, summarize
from .templates import templates

log = logging.getLogger(__name__)
WID = re.compile(r"^[A-Za-z0-9_\-]{1,64}$")
FULL_LIBS = ["numpy", "pandas", "scipy", "scikit-learn", "lightgbm", "xgboost", "torch", "torchvision", "transformers"]
CORE_LIBS = ["numpy", "pandas", "scipy", "scikit-learn", "lightgbm"]
SNAP_FIELDS = ["last", "chg", "vol", "val", "rvol", "rsi", "r5", "r15", "w52", "vw", "gap", "bp", "sc", "tr"]


def build_universe(rows: list, stocks: dict, indices: list, fno: set[str]) -> dict:
    """rows: [[key, sym, kind]], stocks: key -> [name, industry, bucket, idx[]], indices: board index infos."""
    out = {"stocks": {}, "indices": {}, "written": time.time()}
    for key, sym, kind in rows:
        if kind != "S" or key not in stocks:
            continue
        name, ind, bucket, idx = stocks[key]
        out["stocks"][sym] = {"key": key, "name": name, "industry": ind, "bucket": bucket, "fno": sym in fno, "idx": idx}
    for i in indices:
        out["indices"][i["id"]] = {"name": i["name"], "long": i.get("long") or i["name"], "key": i.get("key")}
    return out


class FlowService:
    def __init__(self, *, data_dir: Path, drive_dir: Path | None, board=None, services_root: Path, demo: bool = False) -> None:
        self.dir = data_dir / "flow"
        self.wdir = self.dir / "workflows"
        self.rdir = self.dir / "runs"
        for d in (self.dir, self.wdir, self.rdir, self.dir / "published", self.dir / "exports"):
            d.mkdir(parents=True, exist_ok=True)
        self.board, self.root, self.demo = board, services_root, demo
        self.drive = drive_dir
        self.log_path = data_dir / "logs" / "flow_worker.log"
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        drive_data = drive_dir / "data" if drive_dir else None
        self.paths = {
            "hist_dir": str(data_dir / "masterai" / "hist"),
            "long_npz": str(drive_data / "daily_long.npz") if drive_data else "",
            "long_meta": str(drive_data / "meta_long.json") if drive_data else "",
            "yahoo_cache": str(drive_dir / "cache" / "yahoo_tr.npz") if drive_dir else "",
            "news_db": str(data_dir / "nexus.db"),
            "universe": str(self.dir / "universe.json"),
            "snapshot": str(self.dir / "snapshot.json"),
            "published": str(self.dir / "published"),
            "exports": str(self.dir / "exports"),
        }
        self.proc: subprocess.Popen | None = None
        self.state = "stopped"          # stopped | starting | ready | busy | failed
        self.libs: dict = {}
        self.worker_info: dict = {}
        self.worker_error: str | None = None
        self.mode = "full"
        self.runs: dict[str, dict] = {}
        self.active: str | None = None
        self.loop: asyncio.AbstractEventLoop | None = None
        self._ready = threading.Event()
        self._lock = threading.Lock()
        self._ds_cache: tuple[float, list] | None = None

    # ================================================================== catalog / templates / datasets
    def catalog(self) -> dict:
        c = catalog()
        idx = []
        try:
            from .datasets import Sources
            idx = Sources(self.paths).index_names()
        except Exception:  # noqa: BLE001
            idx = ["NIFTY 50", "INDIA VIX"]
        c["dynamic"] = {"indices": [[n, n] for n in idx]}
        return c

    def templates(self) -> list[dict]:
        return templates()

    async def datasets(self) -> list[dict]:
        now = time.time()
        if self._ds_cache and now - self._ds_cache[0] < 60:
            return self._ds_cache[1]
        await asyncio.to_thread(self.write_universe)
        res = await asyncio.to_thread(summarize, self.paths)
        res.append(self._published_summary())
        self._ds_cache = (now, res)
        return res

    async def preview(self, ds: str, sym: str | None) -> dict:
        return await asyncio.to_thread(preview, self.paths, ds, sym)

    def _published_summary(self) -> dict:
        items = self.published()
        return {"id": "published", "name": "Published model signals", "kind": "signals", "available": bool(items), "rows": len(items),
                "notes": "Signals published by workflows (Publish to recommendations). Research only.", "items": items[:20], "freq": "on run"}

    def published(self) -> list[dict]:
        out = []
        for f in sorted((self.dir / "published").glob("*.json")):
            try:
                d = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            out.append({"name": d.get("name"), "asof": d.get("asof"), "created": d.get("created"), "horizon": d.get("horizon"),
                        "metrics": d.get("metrics"), "n": len(d.get("scores") or []), "model": d.get("model")})
        return sorted(out, key=lambda x: -(x.get("created") or 0))

    def published_scores(self) -> dict[str, dict]:
        """name -> document (for the recommendations desk)."""
        out = {}
        for f in (self.dir / "published").glob("*.json"):
            try:
                d = json.loads(f.read_text(encoding="utf-8"))
                out[d["name"]] = d
            except (OSError, ValueError, KeyError):
                continue
        return out

    # ================================================================== board files for the worker
    def write_universe(self) -> None:
        b = self.board
        if b is None or not getattr(b, "rows", None):
            return
        meta = b.meta()
        fno = {u.sym for u in getattr(b, "derivs", {}).values() if u.kind == "S"}
        doc = build_universe(meta["rows"], meta["stocks"], meta["indices"], fno)
        tmp = self.dir / "universe.tmp"
        tmp.write_text(json.dumps(doc), encoding="utf-8")
        tmp.replace(self.dir / "universe.json")

    def write_snapshot(self) -> None:
        b = self.board
        if b is None or not getattr(b, "rows", None):
            return
        rows = []
        for r in b.rows:
            if r.kind != "S" or r.last is None:
                continue
            d = r.d
            rows.append({"sym": r.sym, "key": r.key, "kind": r.kind, "last": r.last, "chg": d.get("chg"), "vol": r.vol, "val": d.get("val"),
                         "rvol": d.get("rvol"), "rsi": d.get("rsi"), "r5": d.get("r5"), "r15": d.get("r15"), "w52": d.get("w52"),
                         "vw": d.get("vw"), "gap": d.get("gap"), "bp": d.get("bp"), "sc": d.get("sc"), "tr": d.get("tr")})
        tmp = self.dir / "snapshot.tmp"
        tmp.write_text(json.dumps({"ts": time.time(), "fields": SNAP_FIELDS, "rows": rows}), encoding="utf-8")
        tmp.replace(self.dir / "snapshot.json")

    # ================================================================== workflows
    def list_workflows(self) -> list[dict]:
        out = []
        for f in self.wdir.glob("*.json"):
            try:
                d = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            out.append({"id": f.stem, "name": d.get("name", f.stem), "updated": f.stat().st_mtime, "nodes": len(d.get("graph", {}).get("nodes", [])),
                        "desc": d.get("desc", "")})
        return sorted(out, key=lambda x: -x["updated"])

    def get_workflow(self, wid: str) -> dict | None:
        if not WID.match(wid):
            return None
        f = self.wdir / f"{wid}.json"
        if not f.is_file():
            return None
        return json.loads(f.read_text(encoding="utf-8"))

    def save_workflow(self, wid: str, doc: dict) -> dict:
        if not WID.match(wid):
            raise ValueError("bad workflow id")
        raw = json.dumps({"name": str(doc.get("name") or wid)[:120], "desc": str(doc.get("desc") or "")[:500], "graph": doc.get("graph") or {},
                          "saved": time.time()})
        if len(raw) > 2_000_000:
            raise ValueError("workflow too large")
        tmp = self.wdir / f"{wid}.tmp"
        tmp.write_text(raw, encoding="utf-8")
        tmp.replace(self.wdir / f"{wid}.json")
        return {"ok": True, "id": wid}

    def delete_workflow(self, wid: str) -> dict:
        if WID.match(wid):
            (self.wdir / f"{wid}.json").unlink(missing_ok=True)
        return {"ok": True}

    # ================================================================== worker process
    def _uv(self) -> str | None:
        p = Path(os.environ.get("USERPROFILE", "")) / ".local" / "bin" / "uv.exe"
        return str(p) if p.is_file() else shutil.which("uv")

    def worker_status(self) -> dict:
        return {"state": self.state, "libs": self.libs, "mode": self.mode, "error": self.worker_error, "info": self.worker_info,
                "pid": self.proc.pid if self.proc and self.proc.poll() is None else None, "active": self.active}

    def _spawn(self, libs: list[str]) -> None:
        uv = self._uv()
        if not uv:
            raise RuntimeError("uv not found (expected %USERPROFILE%\\.local\\bin\\uv.exe)")
        cmd = [uv, "run", "--no-project", "-q"]
        for lib in libs:
            cmd += ["--with", lib]
        cmd += ["python", "-I", str(self.root / "nexus" / "flow" / "worker.py")]
        flags = 0
        if os.name == "nt":
            flags = subprocess.BELOW_NORMAL_PRIORITY_CLASS | subprocess.CREATE_NO_WINDOW
        errf = open(self.log_path, "ab")  # noqa: SIM115 - handed to the child
        env = {k: v for k, v in os.environ.items() if not k.startswith(("DHAN", "ANTHROPIC", "NEXUS_HOLDOUT"))}   # no secrets in the worker
        env["PYTHONUNBUFFERED"] = "1"
        env["TOKENIZERS_PARALLELISM"] = "false"
        self._ready.clear()
        self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=errf, cwd=str(self.root), creationflags=flags,
                                     env=env, bufsize=0)
        errf.close()
        threading.Thread(target=self._reader, args=(self.proc,), name="flow-worker-reader", daemon=True).start()

    def _reader(self, proc: subprocess.Popen) -> None:
        assert proc.stdout is not None
        for raw in iter(proc.stdout.readline, b""):
            try:
                msg = json.loads(raw.decode("utf-8", "replace"))
            except ValueError:
                continue
            self._on_event(msg)
        code = proc.wait()
        with self._lock:
            if self.proc is proc:
                self.state = "stopped" if self.state != "failed" else "failed"
                if code and not self._ready.is_set():
                    self.state = "failed"
                    self.worker_error = f"worker exited with code {code} during start (see data/logs/flow_worker.log)"
                if self.active and self.runs.get(self.active, {}).get("status") == "running":
                    r = self.runs[self.active]
                    if r.get("status") == "running":
                        self._finish(r, "error" if not r.get("cancelled") else "cancelled", "the worker stopped" if not r.get("cancelled") else None)
                    self.active = None
        self._ready.set()

    def _on_event(self, msg: dict) -> None:
        ev = msg.get("ev")
        if ev == "ready":
            self.libs = msg.get("libs") or {}
            self.worker_info = {"python": msg.get("python"), "pid": msg.get("pid"), "import_s": msg.get("import_s")}
            self.state = "ready"
            self.worker_error = None
            self._ready.set()
            return
        rid = msg.get("run")
        r = self.runs.get(rid)
        if r is None:
            return
        with self._lock:
            r["seq"] += 1
            msg["seq"] = r["seq"]
            if ev == "node":
                r["nodes"][msg["node"]] = {k: v for k, v in msg.items() if k not in ("ev", "run")}
            elif ev == "progress":
                n = r["nodes"].setdefault(msg["node"], {"status": "running"})
                n["p"], n["msg"] = msg.get("p"), msg.get("msg")
                n["seq"] = r["seq"]
            elif ev == "log":
                n = r["nodes"].setdefault(msg["node"], {"status": "running"})
                n.setdefault("live_logs", []).append(msg.get("msg"))
                n["live_logs"] = n["live_logs"][-30:]
                n["seq"] = r["seq"]
            elif ev == "plan":
                r["plan"] = msg.get("nodes")
            elif ev == "graph_error":
                r["errors"] = msg.get("errors")
            elif ev == "done":
                self._finish(r, "done" if msg.get("ok") else "error", msg.get("error"), msg.get("ms"))
                self.active = None
                self.state = "ready"

    def _finish(self, r: dict, status: str, error: str | None = None, ms: int | None = None) -> None:
        r["status"] = status
        r["error"] = error
        r["finished"] = time.time()
        r["ms"] = ms if ms is not None else int((r["finished"] - r["started"]) * 1000)
        r["seq"] += 1
        try:
            (self.rdir / f"{r['id']}.json").write_text(json.dumps({k: v for k, v in r.items() if k != "graph"}, default=str), encoding="utf-8")
            old = sorted(self.rdir.glob("*.json"), key=lambda f: f.stat().st_mtime)[:-40]
            for f in old:
                f.unlink(missing_ok=True)
        except OSError:
            pass
        if len(self.runs) > 30:
            for k in sorted(self.runs, key=lambda k: self.runs[k]["started"])[:-30]:
                if k != self.active:
                    self.runs.pop(k, None)

    async def ensure_worker(self, timeout: float = 1800.0) -> None:
        if self.proc is not None and self.proc.poll() is None and self.state in ("ready", "busy"):
            return
        if self.state == "starting" and self.proc is not None and self.proc.poll() is None:
            pass
        else:
            self.state = "starting"
            self.worker_error = None
            try:
                await asyncio.to_thread(self._spawn, FULL_LIBS if self.mode == "full" else CORE_LIBS)
            except Exception as exc:  # noqa: BLE001
                self.state = "failed"
                self.worker_error = str(exc)
                raise
        ok = await asyncio.to_thread(self._ready.wait, timeout)
        if not ok or self.state != "ready":
            if self.mode == "full":
                log.warning("flow worker failed with the full library set; retrying with the core set")
                self.mode = "core"
                self.state = "stopped"
                await self.ensure_worker(600.0)
                return
            self.state = "failed"
            raise RuntimeError(self.worker_error or "the workflow worker did not start")

    async def warm(self) -> dict:
        if self.state in ("stopped", "failed"):
            self.loop = asyncio.get_running_loop()
            asyncio.get_running_loop().create_task(self._warm_quiet())
        return self.worker_status()

    async def _warm_quiet(self) -> None:
        try:
            await self.ensure_worker()
        except Exception as exc:  # noqa: BLE001
            log.warning("flow worker warm-up failed: %s", exc)

    def stop_worker(self) -> None:
        p = self.proc
        if p is not None and p.poll() is None:
            p.kill()
        self.state = "stopped"

    async def restart_worker(self, mode: str = "full") -> dict:
        self.stop_worker()
        self.mode = "full" if mode != "core" else "core"
        await asyncio.sleep(0.3)
        return await self.warm()

    # ================================================================== runs
    async def start_run(self, graph: dict, target: str | None, wid: str | None) -> dict:
        if self.active and self.runs.get(self.active, {}).get("status") == "running":
            return {"ok": False, "error": "a run is already in progress", "run": self.active}
        rid = uuid.uuid4().hex[:12]
        r = {"id": rid, "wid": wid, "target": target, "status": "running", "started": time.time(), "finished": None, "nodes": {}, "seq": 0,
             "plan": None, "errors": None, "error": None, "ms": None}
        self.runs[rid] = r
        self.active = rid
        # launch in the background: a cold worker takes ~30 s to start, and the UI should get the run id (and show
        # "starting the worker") at once instead of holding the HTTP request open
        self.loop = asyncio.get_running_loop()
        self._launch_task = self.loop.create_task(self._launch(r, graph, target))
        return {"ok": True, "run": rid}

    async def _launch(self, r: dict, graph: dict, target: str | None) -> None:
        try:
            await asyncio.to_thread(self.write_universe)
            await asyncio.to_thread(self.write_snapshot)
            await self.ensure_worker()
            if r["status"] != "running":              # cancelled while the worker was starting
                return
            self.state = "busy"
            line = json.dumps({"cmd": "run", "run": r["id"], "graph": graph, "target": target, "paths": self.paths}) + "\n"
            assert self.proc and self.proc.stdin
            await asyncio.to_thread(self._write, line.encode("utf-8"))
        except Exception as exc:  # noqa: BLE001
            if r["status"] != "running":              # cancelled: keep the 'cancelled' status
                return
            self._finish(r, "error", f"could not start the run: {exc}")
            if self.active == r["id"]:
                self.active = None

    def _write(self, data: bytes) -> None:
        assert self.proc and self.proc.stdin
        self.proc.stdin.write(data)
        self.proc.stdin.flush()

    def run_view(self, rid: str, since: int = 0) -> dict | None:
        r = self.runs.get(rid)
        if r is None:
            f = self.rdir / f"{rid}.json"
            if WID.match(rid) and f.is_file():
                return json.loads(f.read_text(encoding="utf-8"))
            return None
        with self._lock:
            nodes = {k: v for k, v in r["nodes"].items() if v.get("seq", 0) > since or since == 0}
            return {k: v for k, v in r.items() if k not in ("nodes",)} | {"nodes": nodes, "worker": self.state}

    def cancel(self, rid: str) -> dict:
        r = self.runs.get(rid)
        if r and r["status"] == "running":
            r["cancelled"] = True
            self.stop_worker()
            self._finish(r, "cancelled")
            self.active = None
        return {"ok": True}

    def recent_runs(self) -> list[dict]:
        out = [{k: r[k] for k in ("id", "wid", "status", "started", "finished", "ms", "error")} for r in self.runs.values()]
        return sorted(out, key=lambda x: -x["started"])[:30]

    # ================================================================== Colab export
    def export_colab(self, graph: dict, name: str) -> dict:
        """Copy the engine + this graph to Google Drive (nexus_flow/) and write a notebook that runs it on a Colab GPU."""
        safe = re.sub(r"[^A-Za-z0-9_\-]", "_", name)[:60] or "workflow"
        base = self.drive.parent / "nexus_flow" if self.drive else self.dir / "colab"
        eng = base / "engine" / "nexus"
        (eng / "flow").mkdir(parents=True, exist_ok=True)
        src = self.root / "nexus"
        (eng / "__init__.py").write_text('"""NEXUS engine copy for Colab."""\n', encoding="utf-8")
        shutil.copy2(src / "fees_in.py", eng / "fees_in.py")
        for f in (src / "flow").glob("*.py"):
            shutil.copy2(f, eng / "flow" / f.name)
        (base / "workflows").mkdir(parents=True, exist_ok=True)
        (base / "workflows" / f"{safe}.json").write_text(json.dumps(graph), encoding="utf-8")
        drive_root = "/content/drive/MyDrive/antigravity_workspace"
        paths = {"hist_dir": f"{drive_root}/nexus_flow/data/hist", "long_npz": f"{drive_root}/nexus_masterai/data/daily_long.npz",
                 "long_meta": f"{drive_root}/nexus_masterai/data/meta_long.json", "yahoo_cache": f"{drive_root}/nexus_masterai/cache/yahoo_tr.npz",
                 "news_db": f"{drive_root}/nexus_flow/data/nexus_news.db", "universe": f"{drive_root}/nexus_flow/data/universe.json",
                 "snapshot": f"{drive_root}/nexus_flow/data/snapshot.json", "published": f"{drive_root}/nexus_flow/published",
                 "exports": f"{drive_root}/nexus_flow/exports"}
        (base / "workflows" / "paths_colab.json").write_text(json.dumps(paths, indent=1), encoding="utf-8")
        data = base / "data"
        (data / "hist").mkdir(parents=True, exist_ok=True)
        try:
            self.write_universe()
            shutil.copy2(self.dir / "universe.json", data / "universe.json")
            from .datasets import latest
            for kind in ("daily", "intra"):
                f = latest(Path(self.paths["hist_dir"]), kind)
                if f:
                    shutil.copy2(f, data / "hist" / f.name)
            import sqlite3
            src_db = sqlite3.connect(f"file:{Path(self.paths['news_db']).as_posix()}?mode=ro", uri=True)
            dst = sqlite3.connect(str(data / "nexus_news.db"))
            dst.execute("DROP TABLE IF EXISTS news_items")
            dst.execute("CREATE TABLE news_items(id TEXT PRIMARY KEY, provider TEXT, published_at TEXT, received_at TEXT, payload_json TEXT)")
            dst.executemany("INSERT INTO news_items VALUES (?,?,?,?,?)", src_db.execute("SELECT id, provider, published_at, received_at, payload_json FROM news_items"))
            dst.commit()
            dst.close()
            src_db.close()
        except Exception as exc:  # noqa: BLE001
            log.warning("colab export: data copy incomplete: %s", exc)
        cells = [
            ("markdown", f"# NEXUS AI Workflow · {name}\nRuns the workflow exported from the Tangirala Terminal on a Colab GPU. "
                         "Runtime → Change runtime type → GPU, then run all. Research on historical data only; nothing here can trade."),
            ("code", "from google.colab import drive\ndrive.mount('/content/drive')\n!pip -q install lightgbm xgboost transformers torchvision"),
            ("code", f"!cd {drive_root}/nexus_flow/engine && python -I nexus/flow/worker.py --graph ../workflows/{safe}.json --paths ../workflows/paths_colab.json"),
            ("markdown", "Published signals land in `nexus_flow/published/` and CSV exports in `nexus_flow/exports/`."),
        ]
        nb = {"nbformat": 4, "nbformat_minor": 5, "metadata": {"accelerator": "GPU", "colab": {"provenance": []}, "kernelspec": {"name": "python3", "display_name": "Python 3"}},
              "cells": [{"cell_type": t, "metadata": {}, "source": s, **({"outputs": [], "execution_count": None} if t == "code" else {})} for t, s in cells]}
        nb_path = base / f"{safe}.ipynb"
        nb_path.write_text(json.dumps(nb, indent=1), encoding="utf-8")
        dl = Path(os.environ.get("USERPROFILE", "")) / "Downloads"
        local = None
        if dl.is_dir():
            local = dl / f"NEXUS_FLOW_{safe}.ipynb"
            shutil.copy2(nb_path, local)
        return {"ok": True, "drive_folder": str(base), "notebook": str(nb_path), "download": str(local) if local else None,
                "on_drive": self.drive is not None}


__all__ = ["FlowService", "build_universe", "deque"]
