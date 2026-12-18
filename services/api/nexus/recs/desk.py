"""Agentic recommendation desk: live snapshot -> agents (in a worker thread) -> one state document, plus a track
record that marks every published idea against later prices.

Research and paper output only. Nothing here can place an order: the module imports no broker, HTTP or AI client
(test-enforced). Live values come from the Tangirala board, the option desk and the Master AI fund already in the
gateway; daily history comes from the Master AI cache (3 years, F&O) and the long export (since 2010, all stocks).
"""
from __future__ import annotations

import asyncio
import json
import logging
import math
import sqlite3
import threading
import time
from collections import deque
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

import numpy as np

from . import agents as A
from . import quant as Q

log = logging.getLogger("nexus.recs")
IST = timezone(timedelta(hours=5, minutes=30))
NIFTY_KEY, VIX_KEY = "dhan:IDX_I:13", "dhan:IDX_I:21"
MIN_OOS_AUC = 0.52                # a model vote counts only with some out-of-sample skill
TAIL = 1100                       # daily bars kept per symbol (~4.4 years): factors need 260, calibration the rest
DEFAULT_COST_PCT = float(A.DEFAULTS["cost_pct"])
DISCLAIMER = ("Research and paper-trading output only. Not investment advice. No orders are sent; every number is an "
              "estimate from public prices and simple models, and past hit rates do not guarantee future ones.")
SETTINGS_LIMITS = {"capital": (10_000.0, 1e10), "risk_pct": (0.05, 5.0), "max_pos_pct": (1.0, 100.0), "max_positions": (1, 50),
                   "stop_atr": (0.5, 6.0), "target_atr": (0.5, 12.0), "horizon": (2, 60), "min_value_cr": (0.0, 1000.0),
                   "cost_pct": (0.0, 2.0)}


def clean(x):
    """JSON-safe copy: NaN/inf -> None, numpy scalars -> Python."""
    if isinstance(x, dict):
        return {str(k): clean(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [clean(v) for v in x]
    if isinstance(x, (bool, np.bool_)):
        return bool(x)
    if isinstance(x, (int, np.integer)):
        return int(x)
    if isinstance(x, (float, np.floating)):
        v = float(x)
        return v if math.isfinite(v) else None
    if isinstance(x, np.ndarray):
        return clean(x.tolist())
    return x


def coerce_settings(d: dict) -> dict:
    out = dict(A.DEFAULTS)
    for k, v in (d or {}).items():
        if k == "profile":
            if v in A.PROFILES:
                out[k] = v
            continue
        if k not in SETTINGS_LIMITS or v is None:
            continue
        lo, hi = SETTINGS_LIMITS[k]
        try:
            x = float(v)
        except (TypeError, ValueError):
            continue
        if not math.isfinite(x):
            continue
        x = min(max(x, lo), hi)
        out[k] = int(round(x)) if isinstance(lo, int) else x
    return out


def ist_day(ts: float) -> str:
    return datetime.fromtimestamp(ts, IST).date().isoformat()


def after_sessions(day: str, n: int) -> float:
    """Epoch of 15:30 IST on the n-th weekday after ``day`` (exchange holidays not modelled)."""
    d = date.fromisoformat(day)
    k = 0
    while k < n:
        d += timedelta(days=1)
        if d.weekday() < 5:
            k += 1
    return datetime(d.year, d.month, d.day, 15, 30, tzinfo=IST).timestamp()


def expiry_close(exp: str) -> float:
    d = date.fromisoformat(exp)
    return datetime(d.year, d.month, d.day, 15, 30, tzinfo=IST).timestamp()


# ====================================================================== track record
class TrackRecord:
    """Every idea the CIO published while the market was open, marked to later prices.

    Directional ideas (stock / future) close at the first touch of stop or target (stop wins a same-bar tie), or at
    the horizon. Option structures settle on the underlying's price after the expiry close. Results are in R (risk
    units) after costs: the round-trip cost % for stock / futures ideas, the estimated fees for option structures."""

    COLS = ("id", "ts", "day", "kind", "sym", "side", "label", "entry", "stop", "target", "horizon", "expires", "p", "p_base",
            "exp_r", "mark_key", "status", "closed_ts", "exit", "r", "mfe", "mae", "last", "payload")

    def __init__(self, path: Path | str) -> None:
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        self.lock = threading.Lock()
        with self.lock:
            self.db.execute("""CREATE TABLE IF NOT EXISTS recs(id INTEGER PRIMARY KEY, ts REAL, day TEXT, kind TEXT, sym TEXT,
                side TEXT, label TEXT, entry REAL, stop REAL, target REAL, horizon INTEGER, expires REAL, p REAL, p_base REAL,
                exp_r REAL, mark_key TEXT, status TEXT DEFAULT 'open', closed_ts REAL, exit REAL, r REAL, mfe REAL, mae REAL,
                last REAL, payload TEXT)""")
            self.db.execute("CREATE INDEX IF NOT EXISTS recs_status ON recs(status)")
            self.db.commit()

    def close(self) -> None:
        with self.lock:
            self.db.close()

    def _rows(self, sql: str, args: tuple = ()) -> list[dict]:
        with self.lock:
            cur = self.db.execute(sql, args)
            return [dict(zip(self.COLS, r)) for r in cur.fetchall()]

    def add(self, ideas: list[dict], now: float) -> int:
        """Insert ideas not already recorded today (same kind, symbol and side)."""
        day = ist_day(now)
        with self.lock:
            have = {(k, s, sd) for k, s, sd in self.db.execute("SELECT kind, sym, side FROM recs WHERE day = ? OR status = 'open'", (day,))}
            n = 0
            for x in ideas:
                key = (x["kind"], x["sym"], x["side"])
                if key in have or not x.get("mark_key") or not x.get("entry"):
                    continue
                self.db.execute("INSERT INTO recs(ts, day, kind, sym, side, label, entry, stop, target, horizon, expires, p, p_base, exp_r,"
                                " mark_key, status, last, mfe, mae, payload) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'open',?,0,0,?)",
                                (now, day, x["kind"], x["sym"], x["side"], x.get("label"), x["entry"], x.get("stop"), x.get("target"),
                                 x.get("horizon"), x["expires"], x.get("p"), x.get("p_base"), x.get("exp_r"), x["mark_key"], x["entry"],
                                 json.dumps(x.get("payload")) if x.get("payload") is not None else None))
                have.add(key)
                n += 1
            self.db.commit()
        return n

    def update(self, marks: dict[str, tuple], now: float) -> int:
        """marks: mark_key -> (last, day high, day low). Returns the number of ideas closed."""
        today = ist_day(now)
        closed = 0
        for x in self._rows("SELECT * FROM recs WHERE status = 'open'"):
            m = marks.get(x["mark_key"])
            if m is None or not m[0]:
                continue
            last, hi, lo = float(m[0]), m[1], m[2]
            upd: dict = {"last": last}
            if x["kind"] == "option":
                if now >= x["expires"]:
                    p = json.loads(x["payload"] or "{}")
                    pnl = float(Q.pnl_at_expiry(p.get("legs", []), p.get("prem", 0.0), last)) * p.get("lot", 1) - float(p.get("fees") or 0.0)
                    ml = p.get("max_loss")
                    upd.update({"status": "win" if pnl > 0 else "loss", "closed_ts": now, "exit": last,
                                "r": pnl / ml if ml else (1.0 if pnl > 0 else -1.0)})
            else:
                d = 1.0 if x["side"] in ("BUY", "LONG") else -1.0
                risk = abs(x["entry"] - x["stop"]) or 1e-9
                # round-trip cost in R, as in the calibration (rows from before this field: the default cost)
                cost_r = float(json.loads(x["payload"] or "{}").get("cost_r", DEFAULT_COST_PCT / 100.0 * x["entry"] / risk))
                if today != x["day"] and hi and lo:
                    hi, lo = max(last, float(hi)), min(last, float(lo))
                else:                                   # entry day: the day's range includes prices before the idea
                    hi = lo = last
                fav = ((hi - x["entry"]) if d > 0 else (x["entry"] - lo)) / risk
                adv = ((x["entry"] - lo) if d > 0 else (hi - x["entry"])) / risk
                upd["mfe"], upd["mae"] = max(x["mfe"] or 0.0, fav), max(x["mae"] or 0.0, adv)
                hit_s = lo <= x["stop"] if d > 0 else hi >= x["stop"]
                hit_t = hi >= x["target"] if d > 0 else lo <= x["target"]
                rr = abs(x["target"] - x["entry"]) / risk
                if hit_s:
                    upd.update({"status": "stop", "closed_ts": now, "exit": x["stop"], "r": -1.0 - cost_r})
                elif hit_t:
                    upd.update({"status": "target", "closed_ts": now, "exit": x["target"], "r": rr - cost_r})
                elif now >= x["expires"]:
                    upd.update({"status": "expired", "closed_ts": now, "exit": last,
                                "r": max(-1.0, min(rr, d * (last - x["entry"]) / risk)) - cost_r})
            if "status" in upd:
                closed += 1
            with self.lock:
                self.db.execute(f"UPDATE recs SET {', '.join(f'{k} = ?' for k in upd)} WHERE id = ?", (*upd.values(), x["id"]))
        with self.lock:
            self.db.commit()
        return closed

    def view(self, limit: int = 300) -> dict:
        rows = self._rows("SELECT * FROM recs ORDER BY ts DESC LIMIT ?", (limit,))
        allc = self._rows("SELECT * FROM recs WHERE status != 'open' ORDER BY closed_ts")
        for r in rows:
            r.pop("payload", None)
        by_kind = {}
        for kind in ("stock", "future", "option", "all"):
            xs = [r for r in allc if kind == "all" or r["kind"] == kind]
            n = len(xs)
            wins = sum(1 for r in xs if (r["r"] or 0) > 0)
            p, lo, hi = Q.wilson(wins, n)
            pred = [r["p"] for r in xs if r["p"] is not None]
            base = [r["p_base"] for r in xs if r["p_base"] is not None]
            by_kind[kind] = {"n": n, "wins": wins, "hit": p, "lo": lo, "hi": hi,
                             "avg_r": float(np.mean([r["r"] or 0 for r in xs])) if n else None,
                             "sum_r": float(np.sum([r["r"] or 0 for r in xs])) if n else 0.0,
                             "pred": float(np.mean(pred)) if pred else None, "base": float(np.mean(base)) if base else None}
        buckets = []
        for a, b in ((0.0, 0.4), (0.4, 0.5), (0.5, 0.6), (0.6, 0.7), (0.7, 1.01)):
            xs = [r for r in allc if r["p"] is not None and a <= r["p"] < b]
            k = sum(1 for r in xs if (r["r"] or 0) > 0)
            p, lo, hi = Q.wilson(k, len(xs))
            buckets.append({"bin": f"{int(100 * a)}-{min(100, int(100 * b))}%", "n": len(xs), "pred": float(np.mean([r["p"] for r in xs])) if xs else None,
                            "hit": p, "lo": lo, "hi": hi})
        curve, cum = [], 0.0
        for r in allc:
            cum += r["r"] or 0.0
            curve.append([int((r["closed_ts"] or 0) * 1000), round(cum, 3)])
        with self.lock:
            n_open = self.db.execute("SELECT COUNT(*) FROM recs WHERE status = 'open'").fetchone()[0]
        return clean({"rows": rows, "stats": by_kind, "calibration": buckets, "curve": curve, "open": n_open,
                      "note": "Ideas are recorded when the CIO lists them during market hours and marked every minute against "
                              "live prices (stop wins a same-bar tie; the entry day uses last prices only). Results in R after "
                              "costs (round-trip cost % for stocks and futures, estimated fees for options), the same basis as "
                              "the calibration. A few weeks of records are needed before the hit rates mean anything."})


# ====================================================================== desk
class RecsDesk:
    def __init__(self, *, board, optdesk, master, flow, data_dir: Path, wall: Callable[[], float] = time.time,
                 demo: bool = False, isolated: bool = False) -> None:
        self.board, self.optdesk, self.master, self.flow, self.wall, self.demo = board, optdesk, master, flow, wall, demo
        self.dir = data_dir / "recs"
        self.isolated = isolated
        if not isolated:
            self.dir.mkdir(parents=True, exist_ok=True)
        self.track = TrackRecord(":memory:" if isolated else self.dir / "recs.db")
        self.settings = coerce_settings(self._read_settings())
        self.state = "starting"
        self.out: dict | None = None
        self.hist: dict[str, np.ndarray] = {}
        self.hist_info: dict = {}
        self._hist_sig = None
        self._cal: tuple | None = None
        self._news_cache: tuple[float, list] | None = None
        self._uni_ts = 0.0
        self.errors: deque = deque(maxlen=30)
        self.cycle = {"n": 0, "ms": None, "last": None, "next": None, "added": 0, "closed": 0}
        self._kick = False
        self._busy = False

    # ------------------------------------------------------------------ settings
    def _read_settings(self) -> dict:
        if self.isolated:
            return {}
        try:
            return json.loads((self.dir / "settings.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def set_settings(self, d: dict) -> dict:
        self.settings = coerce_settings({**self.settings, **d})
        self._cal = None if any(k in d for k in ("stop_atr", "target_atr", "horizon", "cost_pct", "min_value_cr")) else self._cal
        if not self.isolated:
            tmp = self.dir / "settings.tmp"
            tmp.write_text(json.dumps(self.settings), encoding="utf-8")
            tmp.replace(self.dir / "settings.json")
        self._kick = True
        return self.settings

    def refresh(self) -> None:
        self._kick = True

    # ------------------------------------------------------------------ views
    def view(self) -> dict:
        base = {"state": self.state, "cycle": self.cycle, "settings": self.settings, "errors": list(self.errors)[-8:],
                "disclaimer": DISCLAIMER, "busy": self._busy}
        return {**(self.out or {}), **base}

    def track_view(self) -> dict:
        return self.track.view()

    # ------------------------------------------------------------------ helpers
    def _session(self) -> bool:
        try:
            return bool(self.board._tparts(self.wall())[1])
        except Exception:  # noqa: BLE001
            return False

    def _err(self, where: str, exc: BaseException) -> None:
        self.errors.append({"ts": self.wall(), "where": where, "error": f"{type(exc).__name__}: {exc}"[:300]})
        log.warning("recs %s failed: %s", where, exc, exc_info=exc)

    # ------------------------------------------------------------------ live snapshot (event loop, fast)
    def snapshot(self) -> dict | None:
        b = self.board
        if b is None or not getattr(b, "rows", None):
            return None
        now = self.wall()
        derivs = getattr(b, "derivs", {}) or {}
        fno = {u.sym for u in derivs.values() if u.kind == "S"}
        smeta = {s.key: s for s in b.universe.stocks.values()}
        m = self.master
        betas = dict(getattr(m, "betas", {}) or {})
        stocks = {}
        for r in b.rows:
            if r.kind != "S":
                continue
            sm = smeta.get(r.key)
            d = r.d
            stocks[r.sym] = {"key": r.key, "last": r.last, "chg": d.get("chg"), "rvol": d.get("rvol"), "rsi": d.get("rsi"), "r15": d.get("r15"),
                             "vw": d.get("vw"), "w52": d.get("w52"), "gap": d.get("gap"), "tr": d.get("tr"), "val": d.get("val"),
                             "name": sm.name if sm else r.sym, "industry": sm.industry if sm else None, "bucket": sm.bucket if sm else None,
                             "fno": r.sym in fno, "beta": betas.get(r.sym)}
        indices = {}
        for im in b.universe.indices:
            r = b.by_key.get(im.key) if im.key else None
            if r is not None and r.last:
                indices[im.id] = {"name": im.name, "last": r.last, "chg": r.d.get("chg"), "key": im.key}
        unds = {}
        for u in derivs.values():
            r = b.by_key.get(u.spot_key)
            if r is not None and r.last:
                unds[u.sym] = {"spot": r.last, "chg": r.d.get("chg"), "kind": u.kind, "lot": u.lot, "key": u.spot_key}
        by_und: dict[str, list] = {}
        for r in getattr(b, "futs", []):
            if r.fm and r.last:
                by_und.setdefault(r.fm["und"], []).append(r)
        futs = {}
        for und, rs in by_und.items():
            rs.sort(key=lambda r: r.fm["ser"] or 9)
            pick = rs[0]
            if (pick.d.get("dte") is not None and pick.d["dte"] < 3) and len(rs) > 1:
                pick = rs[1]                                 # roll: a contract expiring within 3 days is not a fresh idea
            d = pick.d
            futs[und] = {"key": pick.key, "last": pick.last, "chg": d.get("chg"), "lot": pick.fm["lot"], "exp": pick.fm["exp"],
                         "basp": d.get("basp"), "cry": d.get("cry"), "oic": d.get("oic"), "bu": d.get("bu"), "dte": d.get("dte")}
        chains = {}
        od = self.optdesk
        for u in getattr(od, "order", []):
            exp = od.front(u)
            ch = od.chains.get((u.sym, exp)) if exp else None
            if not ch or not ch.get("rows") or not ch.get("sum"):
                continue
            age = now - ch["ts"]
            if age > 3 * 86400:
                continue
            s = dict(ch["sum"])
            s["dte"] = max(0.0, (expiry_close(exp) - now) / 86400)
            if unds.get(u.sym, {}).get("spot"):
                s["spot"] = unds[u.sym]["spot"]
            chains[u.sym] = {"sum": s, "rows": ch["rows"], "lot": u.lot, "kind": u.kind, "exp": exp, "age": round(age)}
        book = {}
        try:
            rs = getattr(m, "risk_snap", {}) or {}
            g = rs.get("greeks") or {}
            book = {"nav": m.book.nav(), "var": (rs.get("var") or {}).get("hist"), "stress": rs.get("stress"),
                    "greeks": {k: sum(x.get(k, 0.0) for x in g.values()) for k in ("delta_inr", "gamma_inr", "vega_inr", "theta_inr")},
                    "trades": m.positions_view()["trades"]}
        except Exception as exc:  # noqa: BLE001
            self._err("book snapshot", exc)
        regime = {}
        try:
            regime = m._live_regime()
        except Exception:  # noqa: BLE001
            regime = dict(getattr(m, "regime", {}) or {})
        return {"ts": now, "session": self._session(), "board_state": getattr(b, "state", None), "stocks": stocks, "indices": indices,
                "unds": unds, "futs": futs, "chains": chains, "book": book, "regime": regime, "vol": dict(getattr(m, "vol", {}) or {}),
                "signals": getattr(m, "signals", None)}

    def marks(self) -> dict[str, tuple]:
        out = {}
        for r in getattr(self.board, "rows", []) or []:
            if r.last:
                out[r.key] = (r.last, r.hi, r.lo)
        return out

    # ------------------------------------------------------------------ worker-thread pieces
    def _load_hist(self) -> None:
        from ..flow.datasets import load_keyed_npz, read_json, split_repair
        b = self.board
        paths = getattr(self.flow, "paths", {}) if self.flow is not None else {}
        long_p = Path(paths["long_npz"]) if paths.get("long_npz") else None
        recent = getattr(getattr(self.master, "hist", None), "daily", {}) or {}
        today = ist_day(self.wall())
        sig = (today, long_p.stat().st_mtime if long_p and long_p.is_file() else 0, len(recent), id(recent))
        if sig == self._hist_sig and self.hist:
            return
        t0 = time.perf_counter()
        key2sym = {s.key: s.sym for s in b.universe.stocks.values()}
        idx = {u.spot_key: u.sym for u in (getattr(b, "derivs", {}) or {}).values() if u.kind == "I"}
        idx.update({NIFTY_KEY: "NIFTY", VIX_KEY: "INDIAVIX"})
        today_t = int(datetime.fromisoformat(today).replace(tzinfo=timezone.utc).timestamp())
        out: dict[str, np.ndarray] = {}
        src = {"long": 0, "recent": 0, "long_asof": None, "recent_asof": None}
        if long_p and long_p.is_file():
            try:
                arrs = load_keyed_npz(long_p)
                meta = read_json(Path(paths["long_meta"]), {}) if paths.get("long_meta") else {}
                for s, a in arrs.items():
                    if s in ("NIFTY", "INDIAVIX") or (meta.get(s) or {}).get("kind") == "S":
                        out[s] = np.asarray(a, np.float64)[-TAIL - 5:]
                src["long"] = len(out)
                if "NIFTY" in arrs and len(arrs["NIFTY"]):
                    src["long_asof"] = datetime.fromtimestamp(float(arrs["NIFTY"][-1, 0]), timezone.utc).date().isoformat()
                del arrs
            except Exception as exc:  # noqa: BLE001
                self._err("long export", exc)
        last_t = 0.0
        for k, a in list(recent.items()):
            s = key2sym.get(k) or idx.get(k)
            if not s or a is None or not len(a):
                continue
            a = np.asarray(a, np.float64)
            old = out.get(s)
            if old is not None and len(old):
                a = np.vstack([old[old[:, 0] < a[0, 0]], a])
            out[s] = a[-TAIL - 5:]
            src["recent"] += 1
            last_t = max(last_t, float(a[-1, 0]))
        if last_t:
            src["recent_asof"] = datetime.fromtimestamp(last_t, timezone.utc).date().isoformat()
        repairs = 0
        dropped = []
        index_names = set(idx.values())
        for s in list(out):
            a = out[s]
            a = a[np.argsort(a[:, 0], kind="stable")]
            a = a[a[:, 0] < today_t]                        # live quotes stand in for today
            if s not in index_names:
                a, n = split_repair(a)
                if n > 6:                                   # more "splits" than any real stock has in 4 years: bad data
                    dropped.append(s)
                    del out[s]
                    continue
                repairs += n
            out[s] = a[-TAIL:]
        src["dropped_bad_data"] = dropped
        self.hist = out
        self._hist_sig = sig
        self.hist_info = {**src, "symbols": len(out), "split_repairs": repairs, "load_s": round(time.perf_counter() - t0, 2),
                          "asof": max(filter(None, [src["long_asof"], src["recent_asof"]]), default=None)}
        self._cal = None if self._cal and self._cal[0][0] != today else self._cal

    def _calibration(self, fac, S: dict) -> dict | None:
        key = (ist_day(self.wall()), S["stop_atr"], S["target_atr"], int(S["horizon"]), S["cost_pct"], S["min_value_cr"])
        if self._cal and self._cal[0] == key:
            return self._cal[1]
        syms = [s for s in fac.index if (fac.at[s, "val20"] or 0) >= S["min_value_cr"]] if not fac.empty else []
        t0 = time.perf_counter()
        cal = A.calibrate(self.hist, syms, "NIFTY", S["stop_atr"], S["target_atr"], int(S["horizon"]), S["cost_pct"])
        cal["secs"] = round(time.perf_counter() - t0, 1)
        self._cal = (key, cal)
        return cal

    def _news(self) -> list[dict]:
        now = self.wall()
        if self._news_cache and now - self._news_cache[0] < 120:
            return self._news_cache[1]
        out = []
        if self.flow is None:
            return out
        from ..flow.datasets import Sources
        if now - self._uni_ts > 3600 or not Path(self.flow.paths["universe"]).is_file():
            self.flow.write_universe()
            self._uni_ts = now
        df = Sources(self.flow.paths).news(3, [], "any", False)
        for r in df.itertuples(index=False):
            out.append({"ts": float(r.ts), "title": r.title, "summary": r.summary, "category": r.category, "sentiment": r.sentiment,
                        "syms": [s for s in (r.syms or "").split(",") if s]})
        self._news_cache = (now, out)
        return out

    def _model_scores(self, snap: dict) -> tuple[dict[str, float], list[dict]]:
        now = self.wall()
        srcs, info = [], []
        def gate(age, n, auc, max_age):
            if age is None or age > max_age:
                return False, f"stale (older than {max_age} days)"
            if n < 20:
                return False, "fewer than 20 names"
            if auc is not None and auc < MIN_OOS_AUC:
                return False, f"out-of-sample AUC {auc:.3f} < {MIN_OOS_AUC}: no demonstrated skill"
            return True, "used"
        sg = snap.get("signals")
        if sg and sg.get("signals"):
            age = sg.get("age_days")
            ok, why = gate(age, len(sg["signals"]), sg.get("oos_auc"), 7)
            info.append({"name": f"Colab model ({sg.get('model') or 'COLAB_NN'})", "n": len(sg["signals"]), "age_days": age,
                         "oos_auc": sg.get("oos_auc"), "used": ok, "why": why})
            if ok:
                srcs.append({x["sym"]: x["p_up"] for x in sg["signals"]})
        if self.flow is not None:
            for name, d in self.flow.published_scores().items():
                created = d.get("created") or 0
                age = (now - created) / 86400 if created else None
                sc = {x["sym"]: x["score"] for x in d.get("scores") or [] if x.get("sym") and x.get("score") is not None}
                auc = (d.get("metrics") or {}).get("oos_auc")
                ok, why = gate(age, len(sc), auc, 10)
                info.append({"name": f"Workflow: {name}", "n": len(sc), "age_days": age, "oos_auc": auc, "used": ok, "why": why})
                if ok:
                    srcs.append(sc)
        acc: dict[str, list[float]] = {}
        for sc in srcs:
            v = np.array(list(sc.values()), float)
            mu, sd = float(np.nanmean(v)), float(np.nanstd(v))
            if not sd:
                continue
            for s, x in sc.items():
                acc.setdefault(s, []).append(max(-3.0, min(3.0, (x - mu) / sd)))
        return {s: float(np.mean(v)) for s, v in acc.items()}, info

    def compute(self, snap: dict, S: dict) -> dict:
        t0 = time.perf_counter()
        self._load_hist()
        hist = self.hist
        now = snap["ts"]
        errs = []

        def guard(name, fn, default):
            try:
                return fn()
            except Exception as exc:  # noqa: BLE001
                self._err(name, exc)
                errs.append(name)
                return default
        import pandas as pd
        fac = guard("factors", lambda: A.stock_factors(hist, snap["stocks"]), pd.DataFrame())
        cal = guard("calibration", lambda: self._calibration(fac, S), None)
        news_list = guard("news store", self._news, [])
        model_scores, model_info = guard("model signals", lambda: self._model_scores(snap), ({}, []))
        mkt = guard("market strategist", lambda: A.market_strategist(snap, hist, fac),
                    {"stance": "neutral", "score": 0.0, "why": ["market strategist failed"], "exposure_pct": 60, "hedge_ratio": 0.35,
                     "breadth": {}, "vix": None, "sectors": [], "bands": {}})
        news = guard("news analyst", lambda: A.news_analyst(news_list, snap["stocks"], now), {"stocks": [], "market": [], "count": 0, "scores": {}})
        eq = guard("equity analyst", lambda: A.equity_analyst(fac, cal, S, news["scores"], model_scores, mkt["stance"]), {"buy": [], "sell": [], "table": []})
        fut = guard("futures desk", lambda: A.futures_desk(snap, fac, cal, S, mkt, hist), {"stocks": [], "indices": []})
        opt = guard("options strategist", lambda: A.options_strategist(snap, hist, fac, S, mkt), {"ideas": [], "sell": [], "iv": []})
        idx = guard("index analyst", lambda: A.index_analyst(snap, hist, mkt, opt), [])
        risk = guard("risk manager", lambda: A.risk_manager(snap, hist, S, mkt, eq, fut, opt),
                     {"rules": [], "risk_pct": S["risk_pct"], "gross_cap_pct": 60, "hedge": None, "book": {"notes": []}, "basket": {}})
        cio = guard("CIO", lambda: A.cio(mkt, eq, fut, opt, news, risk, cal, S), {"top": [], "room": [], "allocation": {}, "summary": ""})
        board_idx = sorted(({"id": k, **v} for k, v in snap["indices"].items() if v.get("chg") is not None), key=lambda x: -x["chg"])
        chain_ages = [c["age"] for c in snap["chains"].values()]
        out = {
            "ts": now, "session": snap["session"], "board_state": snap["board_state"],
            "live": bool(snap["session"] and snap["board_state"] == "live"),
            "market": mkt, "cio": cio, "stocks": eq, "futures": fut, "options": opt, "indices": idx, "index_board": board_idx,
            "news": {k: v for k, v in news.items() if k != "scores"}, "risk": risk, "calibration": cal, "models": model_info,
            "data": {"history": self.hist_info, "stocks_live": sum(1 for v in snap["stocks"].values() if v.get("last")),
                     "factors": int(len(fac)), "chains": len(snap["chains"]),
                     "chain_age_median_s": float(np.median(chain_ages)) if chain_ages else None,
                     "futures": len(snap["futs"]), "news_72h": len(news_list), "model_sources": sum(1 for x in model_info if x.get("used"))},
            "failed": errs, "compute_s": round(time.perf_counter() - t0, 2),
        }
        return clean(out)

    def ideas_for_track(self, out: dict, snap: dict, S: dict) -> list[dict]:
        now = snap["ts"]
        day = ist_day(now)
        exp_dir = after_sessions(day, int(S["horizon"]))
        res = []
        st = {x["sym"]: x for x in out["stocks"].get("buy", []) + out["stocks"].get("sell", [])}
        fu = {x["und"]: x for x in out["futures"].get("stocks", [])}
        op = {(x["und"], x["name"]): x for x in out["options"].get("ideas", [])}
        cost = float(S["cost_pct"]) / 100.0
        cr = lambda x: {"cost_r": round(cost * x["entry"] / (abs(x["entry"] - x["stop"]) or 1e-9), 5)}
        for t in out["cio"].get("top", []):
            if t["kind"] == "stock" and t["sym"] in st:
                x = st[t["sym"]]
                res.append({"kind": "stock", "sym": x["sym"], "side": x["side"], "label": t["label"], "entry": x["entry"], "stop": x["stop"],
                            "target": x["target"], "horizon": x["horizon"], "expires": exp_dir, "p": x["p_success"], "p_base": x["p_base"],
                            "exp_r": x["exp_r"], "mark_key": snap["stocks"].get(x["sym"], {}).get("key"), "payload": cr(x)})
            elif t["kind"] == "future" and t["sym"] in fu:
                x = fu[t["sym"]]
                res.append({"kind": "future", "sym": x["und"], "side": x["side"], "label": t["label"], "entry": x["entry"], "stop": x["stop"],
                            "target": x["target"], "horizon": int(S["horizon"]), "expires": min(exp_dir, expiry_close(x["exp"])) if x.get("exp") else exp_dir,
                            "p": x["p_success"], "p_base": x["p_base"], "exp_r": x["exp_r"], "mark_key": snap["futs"].get(x["und"], {}).get("key"),
                            "payload": cr(x)})
            elif t["kind"] == "option" and (t["sym"], t["side"]) in op:
                x = op[(t["sym"], t["side"])]
                lot = snap["chains"].get(x["und"], {}).get("lot") or 1
                res.append({"kind": "option", "sym": x["und"], "side": x["name"], "label": t["label"], "entry": x["spot"], "stop": None,
                            "target": None, "horizon": None, "expires": expiry_close(x["exp"]), "p": x["pop"], "p_base": x["pop_rn"],
                            "exp_r": t["exp_r"], "mark_key": snap["unds"].get(x["und"], {}).get("key"),
                            "payload": {"legs": [{k: lg[k] for k in ("right", "strike", "side", "units")} for lg in x["legs"]],
                                        "prem": x["net_premium"], "lot": lot, "max_loss": x["max_loss"],
                                        "fees": x.get("fees_round_trip") or 0}})
        return res

    # ------------------------------------------------------------------ loop
    async def cycle_once(self) -> None:
        snap = self.snapshot()
        if snap is None:
            self.state = "waiting for the live board"
            return
        if not snap["stocks"]:
            self.state = "waiting for the live board"
            return
        S = dict(self.settings)
        self._busy = True
        t0 = time.perf_counter()
        try:
            out = await asyncio.to_thread(self.compute, snap, S)
        finally:
            self._busy = False
        self.out = out
        self.state = "ready"
        marks = self.marks()
        added = closed = 0
        try:
            if out.get("live"):
                ideas = self.ideas_for_track(out, snap, S)
                added = await asyncio.to_thread(self.track.add, ideas, snap["ts"])
            closed = await asyncio.to_thread(self.track.update, marks, snap["ts"])
        except Exception as exc:  # noqa: BLE001
            self._err("track record", exc)
        self.cycle.update({"n": self.cycle["n"] + 1, "ms": round(1000 * (time.perf_counter() - t0)), "last": snap["ts"],
                           "added": added, "closed": closed})

    async def run(self, stop: asyncio.Event, first_delay: float = 25.0) -> None:
        try:
            await asyncio.wait_for(stop.wait(), timeout=first_delay)
            return
        except asyncio.TimeoutError:
            pass
        while not stop.is_set():
            self._kick = False
            try:
                await self.cycle_once()
            except Exception as exc:  # noqa: BLE001
                self._err("cycle", exc)
                self.state = "error (retrying)"
            seeded = getattr(self.board, "state", None) == "live"
            every = 60.0 if self._session() or not seeded else 900.0
            self.cycle["next"] = self.wall() + every
            waited = 0.0
            while waited < every and not stop.is_set() and not self._kick:
                await asyncio.sleep(1.0)
                waited += 1.0
                if not seeded and getattr(self.board, "state", None) == "live":
                    break                     # the board just finished seeding: recompute on real prices now

    def stop(self) -> None:
        try:
            self.track.close()
        except Exception:  # noqa: BLE001
            pass
