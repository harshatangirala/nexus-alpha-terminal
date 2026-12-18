"""Tangirala Terminal live board: every NIFTY index constituent and every NSE index, live, with a scanner.

* One Dhan India WebSocket carries all of it (hub system keys "tangirala"; ~1,100 of the 5,000 allowed).
* Each quote updates its row and 1-minute / 5-minute bars built from the stream (server clock, bar start UTC).
* Daily context (previous day levels, 52-week range, 20-day volume, ATR) and 5-minute history are seeded from
  Dhan in the background, two requests at a time so charts never wait long behind the seeding.
* A scan every second derives momentum, relative volume, VWAP distance, order-book pressure, RSI/EMA (5-minute)
  and fires alerts (momentum bursts, volume shocks, breakouts, 52-week extremes, VWAP and EMA crosses ...).
  Alerts describe what happened in numbers. They are not trade recommendations.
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
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

from ..sessions import IST, is_regular_open
from . import calc
from .derivs import Underlying, ensure_master, expiry_ts, load_derivs, month_label
from .universe import StockMeta, Universe, refresh_files

log = logging.getLogger(__name__)

FIELDS = ["last", "chg", "vol", "val", "atp", "op", "hi", "lo", "pc", "r5", "r15", "rvol", "bp", "rsi", "tr", "w52",
          "gap", "sc", "vw", "t", "oi", "oic", "bas", "basp", "cry", "bu", "dte"]
# futures buildup codes (price change vs open-interest change against the previous session)
BUILDUP = {1: "Long buildup", 2: "Short buildup", 3: "Short covering", 4: "Long unwinding"}
RULES = {
    "MOM_UP": "Momentum burst up", "MOM_DN": "Momentum burst down", "VOL_SHOCK": "Volume shock",
    "HOD_BRK": "New day high (breakout)", "LOD_BRK": "New day low (breakdown)",
    "ORB_UP": "Opening-range breakout", "ORB_DN": "Opening-range breakdown",
    "PDH_BRK": "Above previous day high", "PDL_BRK": "Below previous day low",
    "HI52": "52-week high", "LO52": "52-week low",
    "VWAP_UP": "Reclaimed VWAP", "VWAP_DN": "Lost VWAP",
    "EMA_UP": "EMA 9/21 bull cross (5m)", "EMA_DN": "EMA 9/21 bear cross (5m)",
    "RSI_OB": "RSI(5m) above 75", "RSI_OS": "RSI(5m) below 25",
    "BUY_PRESS": "Buyers dominate the book", "SELL_PRESS": "Sellers dominate the book",
    "GAP_UP": "Gap up", "GAP_DN": "Gap down", "BIG_UP": "Big move up", "BIG_DN": "Big move down",
    "FUT_LB": "Futures long buildup", "FUT_SB": "Futures short buildup", "FUT_SC": "Futures short covering",
    "FUT_LU": "Futures long unwinding",
}
STOCK_STEPS = (3, 5, 8, 10, 15, 20)
INDEX_STEPS = (1, 2, 3, 4)
OPEN_UTC_MIN = 3 * 60 + 45            # 09:15 IST
CLOSE_UTC_MIN = 10 * 60               # 15:30 IST


def ist_minutes(ts: float) -> float:
    """Minutes since 09:15 IST for an epoch timestamp."""
    utc_min = (ts % 86400) / 60.0
    return utc_min - OPEN_UTC_MIN


def day_open_ts(ts: float) -> float:
    return ts - (ts % 86400) + OPEN_UTC_MIN * 60


class Row:
    __slots__ = ("i", "key", "sym", "kind", "last", "pc", "op", "hi", "lo", "vol", "atp", "tbq", "tsq", "ts", "ver",
                 "ctx", "m1", "b5", "cum_vol", "d", "fired", "once", "prev_last", "hod_t", "lod_t", "vw_side",
                 "vw_since", "bp_since", "ind_at", "ema_sig", "rsi_prev", "seeded", "derived_ver", "hx", "oi", "poi", "fm")

    def __init__(self, i: int, key: str, sym: str, kind: str) -> None:
        self.i, self.key, self.sym, self.kind = i, key, sym, kind
        self.last = self.pc = self.op = self.hi = self.lo = self.vol = self.atp = self.tbq = self.tsq = None
        self.ts = 0.0
        self.ver = 0
        self.ctx: dict | None = None
        self.m1: deque = deque(maxlen=420)      # [t, o, h, l, c, v] today, from the stream
        self.b5: deque = deque(maxlen=320)      # [t, o, h, l, c, v] seeded + stream
        self.cum_vol: float | None = None
        self.d: dict = {}
        self.fired: dict[str, float] = {}
        self.once: set[str] = set()
        self.prev_last: float | None = None
        self.hod_t = self.lod_t = 0.0
        self.vw_side, self.vw_since = 0, 0.0
        self.bp_since = (0, 0.0)
        self.ind_at = 0.0
        self.ema_sig: list[int] = []
        self.rsi_prev: float | None = None
        self.seeded = False
        self.derived_ver = -1
        self.hx: dict = {}                       # day-extreme tracking: value and when it was set
        self.oi: float | None = None             # futures open interest (stream OI packet) and previous-session OI
        self.poi: float | None = None
        self.fm: dict | None = None              # futures: underlying, spot key, expiry, series, lot


def _bar_update(bars: deque, t: int, price: float, vol: float) -> None:
    if bars and bars[-1][0] == t:
        b = bars[-1]
        if price > b[2]:
            b[2] = price
        if price < b[3]:
            b[3] = price
        b[4] = price
        b[5] += vol
    elif not bars or bars[-1][0] < t:
        bars.append([t, price, price, price, price, vol])


class AlertStore:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        self.lock = threading.Lock()                     # written from a worker thread, read from request handlers
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=NORMAL")
        self.db.execute("""CREATE TABLE IF NOT EXISTS alerts (id INTEGER PRIMARY KEY, ts REAL, day TEXT, key TEXT, sym TEXT,
                           kind TEXT, rule TEXT, dir INTEGER, sev INTEGER, title TEXT, detail TEXT, price REAL, chg REAL,
                           extra TEXT)""")
        self.db.execute("CREATE INDEX IF NOT EXISTS alerts_day ON alerts(day)")
        self.db.commit()

    def max_id(self) -> int:
        with self.lock:
            return int(self.db.execute("SELECT COALESCE(MAX(id), 0) FROM alerts").fetchone()[0])

    def add_many(self, alerts: list[dict]) -> None:
        """One transaction for every alert of a scan; ids are assigned by the board."""
        if not alerts:
            return
        with self.lock:
            self.db.executemany(
                "INSERT OR IGNORE INTO alerts (id, ts, day, key, sym, kind, rule, dir, sev, title, detail, price, chg, extra) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                [(a["id"], a["ts"] / 1000, a["day"], a["key"], a["sym"], a["kind"], a["rule"], a["dir"], a["sev"],
                  a["title"], a["detail"], a.get("price"), a.get("chg"), json.dumps(a.get("x") or {})) for a in alerts])
            self.db.commit()

    def day(self, day: str, limit: int = 3000) -> list[dict]:
        with self.lock:
            rows = self._day_rows(day, limit)
        out = []
        for r in reversed(rows):
            out.append({"id": r[0], "ts": int(r[1] * 1000), "day": r[2], "key": r[3], "sym": r[4], "kind": r[5], "rule": r[6],
                        "dir": r[7], "sev": r[8], "title": r[9], "detail": r[10], "price": r[11], "chg": r[12],
                        "x": json.loads(r[13] or "{}")})
        return out

    def _day_rows(self, day: str, limit: int) -> list:
        return self.db.execute("SELECT id, ts, day, key, sym, kind, rule, dir, sev, title, detail, price, chg, extra FROM alerts "
                               "WHERE day = ? ORDER BY id DESC LIMIT ?", (day, limit)).fetchall()

    def counts(self, days: int = 10) -> list[dict]:
        with self.lock:
            rows = self.db.execute("SELECT day, COUNT(*) FROM alerts GROUP BY day ORDER BY day DESC LIMIT ?", (days,)).fetchall()
        return [{"day": d, "n": n} for d, n in rows]


class TangiralaBoard:
    SCAN_S = 1.0
    SEED_WORKERS = 2

    def __init__(self, *, catalog, provider, hub, clock: Callable[[], datetime], cache_dir: Path, data_dir: Path,
                 masters_ready: Callable[[], bool], demo: bool = False, wall: Callable[[], float] = time.time) -> None:
        self.catalog, self.provider, self.hub, self.clock, self.wall = catalog, provider, hub, clock, wall
        self.cache_dir, self.data_dir, self.masters_ready, self.demo = cache_dir, data_dir, masters_ready, demo
        self.universe = Universe(cache_dir / "nse_indices")
        self.rows: list[Row] = []
        self.by_key: dict[str, Row] = {}
        self.version = 0
        self.alerts: deque = deque(maxlen=4000)
        self.store: AlertStore | None = None
        self.state = "starting"
        self.seed = {"ctx_done": 0, "ctx_total": 0, "bars_done": 0, "bars_total": 0, "errors": 0, "started": None,
                     "finished": None, "fut_done": 0, "fut_total": 0}
        self.files: dict = {}
        self.day = ""
        self.scan_ms = 0.0
        self.last_alert_id = 0
        self._pending: list[dict] = []                   # alerts fired since the last write to the store
        self._tc: tuple = (None, 0.0, False, 0.0)        # (whole second, IST minutes, in session, volume share)
        self._ew_members: list[tuple[Row, list[Row]]] = []
        self.derivs: dict[str, Underlying] = {}
        self.deriv_note = "not loaded"
        self.futs: list[Row] = []
        self._dcache: dict = {}                          # F&O chart bars, briefly cached

    # ------------------------------------------------------------------ setup
    def _instruments(self):
        return self.catalog._values()

    async def _build(self) -> None:
        for _ in range(240):                              # the full Dhan master loads in a thread at startup
            if self.masters_ready() or self.demo:
                break
            await asyncio.sleep(1)
        cache = self.cache_dir / "nse_indices"
        try:
            self.files = await asyncio.to_thread(refresh_files, cache)
        except Exception as exc:
            self.files = {"error": f"{type(exc).__name__}: {exc}"[:200]}
            log.warning("constituent refresh failed: %s", exc)
        await asyncio.to_thread(self.universe.build, self._instruments())
        await self._load_derivs()
        rows: list[Row] = []
        for im in self.universe.indices:
            if im.key:
                inst = self.catalog.get(im.key)
                rows.append(Row(len(rows), im.key, im.name if inst is None else im.name, "I"))
        idx_rows = {r.key: r for r in rows}
        for sm in sorted(self.universe.stocks.values(), key=lambda s: s.sym):
            rows.append(Row(len(rows), sm.key, sm.sym, "S"))
        # constituent-only indices: a synthetic row keyed "ew:<id>" carrying the equal-weighted member change
        for im in self.universe.indices:
            if not im.key and im.members:
                r = Row(len(rows), f"ew:{im.id}", im.name, "E")
                rows.append(r)
        # futures: near, next and far contract of every index and stock underlying
        have = {r.key for r in rows}
        for u in self.derivs.values():
            if u.spot_key not in have:
                continue
            for f in u.futs:
                r = Row(len(rows), f.key, f"{u.sym} {month_label(f.expiry)}", "F")
                r.fm = {"und": u.sym, "spot": u.spot_key, "exp": f.expiry, "exp_ts": expiry_ts(f.expiry), "ser": f.series,
                        "lot": f.lot, "uk": u.kind, "inst": f.inst}
                rows.append(r)
        self.rows = rows
        self.by_key = {r.key: r for r in rows}
        self._ew_members = [(r, [self.by_key[k] for k in self.universe.by_id[r.key[3:]].members if k in self.by_key])
                            for r in rows if r.kind == "E"]
        self.futs = [r for r in rows if r.kind == "F"]
        del idx_rows
        self.store = AlertStore(self.data_dir / "tangirala.db")
        self.day = self._today()
        self.last_alert_id = self.store.max_id()
        for a in self.store.day(self.day):
            self.alerts.append(a)
            self.last_alert_id = max(self.last_alert_id, a["id"])
            r = self.by_key.get(a["key"])
            if r is not None:
                r.fired[a["rule"]] = a["ts"] / 1000
                if (a.get("x") or {}).get("once"):
                    r.once.add(a["x"]["once"])
        self.hub.set_system_keys("tangirala", {r.key for r in rows if r.kind != "E"})
        self.state = "seeding"

    def _today(self) -> str:
        return self.clock().astimezone(IST).date().isoformat()

    async def _load_derivs(self) -> None:
        """F&O underlyings and futures contracts from the Dhan master; F&O stocks outside every index get a stock row."""
        path = self.cache_dir / "dhan_in" / "api-scrip-master-detailed.csv"
        if self.demo or not path.exists():
            self.deriv_note = "instrument master not cached" if not self.demo else "demo mode"
            return
        fresh = await asyncio.to_thread(ensure_master, path)
        eq = {i.security_id: i for i in self._instruments() if i.segment == "NSE_EQ"}
        try:
            unds = await asyncio.to_thread(load_derivs, path, self._today(), {k: v.symbol for k, v in eq.items()})
        except Exception as exc:
            self.deriv_note = f"master parse failed: {type(exc).__name__}"
            log.warning("derivatives master parse failed: %s", exc)
            return
        for u in unds.values():
            if u.kind == "S" and u.spot_key not in self.universe.stocks:
                inst = eq.get(u.spot_key.split(":")[2])
                if inst is not None:
                    self.universe.stocks[u.spot_key] = StockMeta(key=u.spot_key, sym=inst.symbol, name=inst.name, industry="",
                                                                 isin=inst.isin or "", bucket="OTHER")
        self.derivs = unds
        nf = sum(len(u.futs) for u in unds.values())
        self.deriv_note = (f"{sum(1 for u in unds.values() if u.kind == 'I')} index + "
                           f"{sum(1 for u in unds.values() if u.kind == 'S')} stock underlyings, {nf} futures; master {fresh}")

    # ------------------------------------------------------------------ meta / wire
    def meta(self) -> dict:
        m = self.universe.meta()
        m["fields"] = FIELDS
        m["rules"] = RULES
        m["rows"] = [[r.key, r.sym, r.kind] for r in self.rows]
        m["stocks"] = {s.key: [s.name, s.industry, s.bucket, s.indices] for s in self.universe.stocks.values()}
        m["ew"] = {f"ew:{i.id}": i.id for i in self.universe.indices if not i.key and i.members}
        m["futs"] = {r.key: [r.fm["und"], r.fm["spot"], r.fm["exp"], r.fm["ser"], r.fm["lot"], r.fm["uk"], r.fm["inst"]]
                     for r in self.futs}
        m["buildup"] = BUILDUP
        return m

    def wire(self, r: Row) -> list:
        d = r.d
        return [r.i, r.last, d.get("chg"), r.vol, d.get("val"), r.atp, r.op, r.hi, r.lo, r.pc, d.get("r5"), d.get("r15"),
                d.get("rvol"), d.get("bp"), d.get("rsi"), d.get("tr"), d.get("w52"), d.get("gap"), d.get("sc"), d.get("vw"),
                int(r.ts * 1000) if r.ts else None, r.oi, d.get("oic"), d.get("bas"), d.get("basp"), d.get("cry"), d.get("bu"),
                d.get("dte")]

    def snapshot(self) -> tuple[list, int]:
        return [self.wire(r) for r in self.rows if r.ts or r.d], self.version

    def delta(self, since: int) -> tuple[list, int]:
        if since >= self.version:
            return [], self.version
        return [self.wire(r) for r in self.rows if r.ver > since], self.version

    def alerts_after(self, aid: int, limit: int = 500) -> list[dict]:
        out = [a for a in self.alerts if a["id"] > aid]
        return out[-limit:]

    def sparks(self) -> dict:
        start = day_open_ts(self.wall()) if ist_minutes(self.wall()) >= -30 else 0
        out = {}
        for r in self.rows:
            if r.kind != "I" or not r.b5:
                continue
            today = [b for b in r.b5 if b[0] >= start] if start else []
            if not today:                                   # before the open: show the last session
                last_day = r.b5[-1][0] - (r.b5[-1][0] % 86400)
                today = [b for b in r.b5 if b[0] >= last_day]
            out[r.i] = [round(b[4], 2) for b in today]
        return out

    def status(self) -> dict:
        return {"state": self.state, "rows": len(self.rows), "stocks": len(self.universe.stocks),
                "indices": len(self.universe.indices), "live_index_rows": sum(1 for r in self.rows if r.kind == "I"),
                "seed": self.seed, "files": {k: (v if isinstance(v, str) else len(v)) for k, v in self.files.items()},
                "unmapped": len(self.universe.unmapped), "scan_ms": round(self.scan_ms, 1), "alerts_today": len(self.alerts),
                "version": self.version, "market_open": is_regular_open("IN", self.clock()),
                "futures": len(self.futs), "futures_priced": sum(1 for r in self.futs if r.last), "derivs": self.deriv_note}

    # ------------------------------------------------------------------ stream
    async def on_quote(self, q) -> None:
        r = self.by_key.get(q.key)
        if r is None or q.last is None:
            return
        st = getattr(self.provider, "_stream_state", {}).get(q.key) or {}
        atp = st.get("atp") or None
        tbq, tsq = st.get("total_buy_qty"), st.get("total_sell_qty")
        oi = st.get("oi") if r.kind == "F" else None
        if (q.last == r.last and q.volume == r.vol and atp == r.atp and tbq == r.tbq and tsq == r.tsq
                and q.high == r.hi and q.low == r.lo and (q.prev_close or r.pc) == r.pc and oi == r.oi):
            return
        if r.kind == "F":
            r.oi = oi if oi else r.oi
            r.poi = st.get("prev_oi") or r.poi
        now = self.wall()
        live = getattr(q.prov.status, "value", str(q.prov.status)) in ("LIVE", "SIMULATED")
        price = float(q.last)
        session = self._tparts(now)[1]
        if live and r.last is not None and session:
            dv = 0.0
            if q.volume is not None and r.cum_vol is not None and q.volume >= r.cum_vol:
                dv = float(q.volume - r.cum_vol)
            t1 = int(now // 60 * 60)
            _bar_update(r.m1, t1, price, dv)
            _bar_update(r.b5, int(now // 300 * 300), price, dv)
        # in session, cumulative volume only moves forward: a REST re-ingest with an older snapshot would otherwise
        # make the next stream tick count the gap twice. Outside the session, or on a drop of more than half
        # (a new day's counter), the lower value is taken as a reset.
        if q.volume is not None and (r.cum_vol is None or q.volume >= r.cum_vol or not session
                                     or q.volume < 0.5 * r.cum_vol):
            r.cum_vol = float(q.volume)
        r.prev_last = r.last if r.last is not None else price
        r.last, r.vol, r.atp, r.tbq, r.tsq = price, q.volume, atp, tbq, tsq
        r.op, r.hi, r.lo = q.open or r.op, q.high or r.hi, q.low or r.lo
        if q.prev_close:
            r.pc = q.prev_close
        elif r.pc is None and r.ctx:
            r.pc = r.ctx.get("pdc")
        r.ts = now
        self.version += 1
        r.ver = self.version

    # ------------------------------------------------------------------ seeding
    async def _fetch(self, key: str, daily: bool) -> list[tuple]:
        """Bars as tuples (t, o, h, l, c, v). Uses the REST client directly: the provider's candle cache would keep
        ~2,000 series in memory for the whole day."""
        rest = getattr(self.provider, "rest", None)
        inst = self.catalog.get(key)
        if rest is None or inst is None:
            series = await self.provider.candles(key, "D" if daily else "5", 400 if daily else 4)
            return [(c.t, c.o, c.h, c.l, c.c, c.v or 0.0) for c in series.candles]
        from ..dhan.parse import parse_candles
        today = self.clock().astimezone(IST).date()
        instrument = "INDEX" if inst.segment == "IDX_I" else "EQUITY"
        if daily:
            payload = await rest.historical(inst.security_id, inst.segment, instrument,
                                            (today - timedelta(days=400)).isoformat(), (today + timedelta(days=1)).isoformat())
        else:
            payload = await rest.intraday(inst.security_id, inst.segment, instrument, 5,
                                          (today - timedelta(days=5)).isoformat(), (today + timedelta(days=1)).isoformat())
        return [(c.t, c.o, c.h, c.l, c.c, c.v or 0.0) for c in parse_candles(payload, daily)]

    async def _seed_futs(self, stop: asyncio.Event) -> None:
        """Previous-session close and open interest of every futures contract (the feed's prev-OI field is zero for
        F&O), from the previous session's last hourly candle with OI. Cached per day so a restart costs nothing.
        Not daily candles: Dhan's daily series is spliced across expiries and for some contracts reports OI on another
        scale than the stream (seen live 2026-12-15: IDEA daily OI 6.39 B vs 2.12 B intraday and on the stream)."""
        rest = getattr(self.provider, "rest", None)
        if not self.futs or rest is None:
            return
        from ..dhan.parse import parse_candles
        path = self.cache_dir / "tangirala" / f"futctx2_{self._today()}.json"
        try:
            cached: dict = json.loads(path.read_text()) if path.exists() else {}
        except Exception:
            cached = {}
        today = self.clock().astimezone(IST).date()
        today0 = int(datetime.combine(today, datetime.min.time(), timezone.utc).timestamp())
        todo = sorted(self.futs, key=lambda r: (r.fm["ser"], r.fm["uk"] != "I", r.sym))
        self.seed["fut_total"] = len(todo)
        queue = deque(todo)
        fresh = 0
        wlock = asyncio.Lock()

        async def worker() -> None:
            # a few calls in flight: each one mostly waits on the network, the shared data bucket still caps the rate
            nonlocal fresh
            while queue and not stop.is_set():
                r = queue.popleft()
                c = cached.get(r.key)
                if c is None:
                    sid, seg = r.key.split(":")[2], r.key.split(":")[1]
                    try:
                        payload = await rest.intraday(sid, seg, r.fm["inst"], 60, (today - timedelta(days=8)).isoformat(),
                                                      (today + timedelta(days=1)).isoformat(), oi=True)
                        prev = [b for b in parse_candles(payload, False) if b.t < today0 and b.oi]
                        c = {"pc": prev[-1].c, "poi": prev[-1].oi} if prev else {}
                    except Exception as exc:
                        log.info("futures prev OI for %s failed: %s", r.sym, exc)
                        c = {}
                    cached[r.key] = c
                    fresh += 1
                    if fresh % 50 == 0:
                        async with wlock:
                            await asyncio.to_thread(self._write_json, path, dict(cached))
                if c.get("poi") and not r.poi:
                    r.poi = float(c["poi"])
                    self.version += 1
                    r.ver = self.version
                if c.get("pc") and not r.pc:
                    r.pc = float(c["pc"])
                self.seed["fut_done"] += 1

        await asyncio.gather(*(worker() for _ in range(3)))
        if fresh:
            async with wlock:
                await asyncio.to_thread(self._write_json, path, cached)

    @staticmethod
    def _write_json(path: Path, data: dict) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data))
        tmp.replace(path)

    def _ctx_path(self) -> Path:
        return self.cache_dir / "tangirala" / f"ctx_{self._today()}.json"

    async def _seed(self, stop: asyncio.Event) -> None:
        self.seed["started"] = self.clock().isoformat(timespec="seconds")
        order = {"I": 0, "LARGE": 1, "MID": 2, "SMALL": 3, "MICRO": 4, "OTHER": 5}
        def prio(r: Row) -> int:
            if r.kind == "I":
                return 0
            sm = self.universe.stocks.get(r.key)
            return order.get(sm.bucket if sm else "OTHER", 5)
        todo = sorted((r for r in self.rows if r.kind not in ("E", "F")), key=lambda r: (prio(r), r.sym))
        cached: dict = {}
        p = self._ctx_path()
        if p.exists():
            try:
                cached = json.loads(p.read_text())
            except Exception:
                cached = {}
        need_ctx = []
        for r in todo:
            if r.key in cached:
                r.ctx = cached[r.key]
                r.hx["ctx_at"] = self.wall()
                if r.pc is None and r.ctx:
                    r.pc = r.ctx.get("pdc")
            else:
                need_ctx.append(r)
        self.seed.update(ctx_total=len(todo), ctx_done=len(todo) - len(need_ctx), bars_total=len(todo), bars_done=0)
        today_start = day_open_ts(self.wall()) - OPEN_UTC_MIN * 60   # UTC midnight of today

        async def worker(queue: asyncio.Queue, daily: bool) -> None:
            while not stop.is_set():
                try:
                    r = queue.get_nowait()
                except asyncio.QueueEmpty:
                    return
                try:
                    bars = await self._fetch(r.key, daily)
                    if daily:
                        done = [b for b in bars if b[0] < today_start]
                        r.ctx = calc.daily_context(done) or {}
                        r.hx["ctx_at"] = self.wall()
                        cached[r.key] = r.ctx
                        if r.pc is None and r.ctx:
                            r.pc = r.ctx.get("pdc")
                        self.seed["ctx_done"] += 1
                        if self.seed["ctx_done"] % 100 == 0:
                            self._save_ctx(cached)
                    else:
                        self._merge_seed(r, bars)
                        self.seed["bars_done"] += 1
                    r.derived_ver = -1
                    self.version += 1
                    r.ver = self.version
                except Exception as exc:
                    self.seed["errors"] += 1
                    if self.seed["errors"] <= 5:
                        log.warning("tangirala seed %s (%s) failed: %s", r.sym, "daily" if daily else "5m", exc)
                    if "auth" in type(exc).__name__.lower():
                        return
                await asyncio.sleep(0.15)

        for daily, items in ((True, need_ctx), (False, todo)):
            q: asyncio.Queue = asyncio.Queue()
            for r in items:
                q.put_nowait(r)
            await asyncio.gather(*(worker(q, daily) for _ in range(self.SEED_WORKERS)))
            if daily:
                self._save_ctx(cached)
        self.seed["finished"] = self.clock().isoformat(timespec="seconds")
        self.state = "live"

    def _save_ctx(self, cached: dict) -> None:
        try:
            p = self._ctx_path()
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_suffix(".part")
            tmp.write_text(json.dumps(cached))
            tmp.replace(p)
        except Exception:
            log.exception("could not save tangirala context cache")

    def _merge_seed(self, r: Row, bars: list[tuple]) -> None:
        live = list(r.b5)
        first_live = live[0][0] if live else None
        merged = [list(b) for b in bars if first_live is None or b[0] < first_live]
        if live and bars:
            seeded = {b[0]: b for b in bars}
            for lb in live:
                sb = seeded.get(lb[0])
                if sb is not None:                       # forming bar: keep the seeded open and add live extremes
                    lb[1] = sb[1]
                    lb[2] = max(lb[2], sb[2])
                    lb[3] = min(lb[3], sb[3])
                    lb[5] += sb[5]
        r.b5.clear()
        for b in merged + live:
            r.b5.append(b)
        r.seeded = True
        today0 = day_open_ts(self.wall())
        today = [b for b in r.b5 if b[0] >= today0]
        if today and not r.hod_t:
            hb = max(today, key=lambda b: b[2])
            lb = min(today, key=lambda b: b[3])
            r.hod_t, r.lod_t = float(hb[0]), float(lb[0])

    # ------------------------------------------------------------------ derived values
    def _tparts(self, now: float) -> tuple[float, bool, float]:
        """IST minutes since the open, in-session flag and cumulative volume share, computed once per second."""
        k = int(now)
        c = self._tc
        if c[0] != k:
            m = ist_minutes(now)
            sess = is_session_ts(now)
            mm = min(max(m, 0.0), calc.SESSION_MIN)
            share = calc.cum_volume_share(mm) if (sess or mm >= calc.SESSION_MIN) else 1.0
            c = self._tc = (k, m, sess, share)
        return c[1], c[2], c[3]

    def _close_at(self, r: Row, ts: float) -> float | None:
        """Last traded price at or before `ts` (minute bars first, then 5-minute bars)."""
        t1 = int(ts // 60 * 60)
        if r.m1 and r.m1[0][0] <= t1:
            for b in reversed(r.m1):
                if b[0] <= t1:
                    return b[4]
        t5 = int(ts // 300 * 300)
        for b in reversed(r.b5):
            if b[0] + 300 <= ts or b[0] <= t5 - 300:
                return b[4]
        return None

    def _derive(self, r: Row, now: float) -> None:
        d = r.d
        ctx = r.ctx or {}
        last, pc = r.last, r.pc or ctx.get("pdc")
        d["chg"] = calc.rnd(calc.pct(last, pc))
        if r.kind == "E":
            return
        m_raw, session, share = self._tparts(now)
        mins = min(max(m_raw, 0.0), calc.SESSION_MIN)
        d["r5"] = calc.rnd(calc.pct(last, self._close_at(r, now - 300))) if last else None
        d["r15"] = calc.rnd(calc.pct(last, self._close_at(r, now - 900))) if last else None
        d["gap"] = calc.rnd(calc.pct(r.op, pc))
        hi52, lo52 = ctx.get("hi52"), ctx.get("lo52")
        if hi52 and lo52 and last:
            hi, lo = max(hi52, r.hi or 0), min(lo52, r.lo or lo52)
            d["w52"] = calc.rnd((last - lo) / (hi - lo) * 100, 1) if hi > lo else None
        sc = calc.sigma_move(d["r15"], ctx.get("atr_pct"), 15)
        d["sc"] = calc.rnd(max(-12.0, min(12.0, sc)), 2) if sc is not None else None
        if r.kind == "S":
            avg = ctx.get("avg_vol20")
            if r.vol and avg and share > 0.02:
                d["rvol"] = calc.rnd(r.vol / (avg * share), 2)
            else:
                d["rvol"] = None
            d["val"] = calc.rnd(r.vol * r.atp / 1e7, 2) if r.vol and r.atp else None      # turnover, Rs crore
            d["vw"] = calc.rnd(calc.pct(last, r.atp))
            tot = (r.tbq or 0) + (r.tsq or 0)
            d["bp"] = calc.rnd((r.tbq or 0) / tot * 100, 1) if tot > 0 else None
        new_bar = bool(r.b5) and r.b5[-1][0] > r.hx.get("ind_bar", 0)
        if (new_bar or now - r.ind_at >= 30.0) and len(r.b5) >= 22:      # 5-min indicators: on a new bar, else every 30 s
            r.hx["ind_bar"] = r.b5[-1][0]
            r.ind_at = now
            n5 = len(r.b5)
            closes = [r.b5[k][4] for k in range(max(0, n5 - 90), n5)]
            d["rsi"] = calc.rnd(calc.rsi(closes, 14), 1)
            e9, e21 = calc.ema_series(closes, 9), calc.ema_series(closes, 21)
            d["tr"] = 1 if e9[-1] > e21[-1] else -1 if e9[-1] < e21[-1] else 0
            # signs at the last two completed bars, for cross alerts on bar close
            if len(closes) >= 3:
                r.ema_sig = [1 if e9[-3] > e21[-3] else -1, 1 if e9[-2] > e21[-2] else -1]

    def _derive_fut(self, r: Row, now: float) -> None:
        d, fm, last = r.d, r.fm, r.last
        d["chg"] = calc.rnd(calc.pct(last, r.pc))
        sp = self.by_key.get(fm["spot"])
        s = sp.last if sp is not None else None
        t = max(0.0, (fm["exp_ts"] - now) / (365.0 * 86400.0))
        d["dte"] = calc.rnd(t * 365, 2)
        d["bas"] = calc.rnd(last - s) if last and s else None
        d["basp"] = calc.rnd((last / s - 1) * 100, 3) if last and s else None
        # annualised cost of carry implied by the futures price (continuous compounding)
        d["cry"] = calc.rnd(math.log(last / s) / t * 100, 2) if last and s and t > 2 / 365 else None
        d["oic"] = calc.rnd(calc.pct(r.oi, r.poi)) if r.oi and r.poi else None
        d["val"] = calc.rnd(r.vol * r.atp / 1e7, 2) if r.vol and r.atp else None
        d["vw"] = calc.rnd(calc.pct(last, r.atp))
        chg, oic = d["chg"], d["oic"]
        if chg is None or oic is None:
            d["bu"] = None
        elif abs(chg) < 0.05 or abs(oic) < 0.1:
            d["bu"] = 0
        else:
            d["bu"] = (1 if oic > 0 else 3) if chg > 0 else (2 if oic > 0 else 4)
        if r.oi and self._tparts(now)[1]:                # OI each minute, for the 15-minute buildup alert
            h = r.hx.get("oi1")
            if h is None:
                h = r.hx["oi1"] = deque(maxlen=40)
            t1 = int(now // 60 * 60)
            if not h or h[-1][0] != t1:
                h.append([t1, r.oi, last])
            else:
                h[-1][1], h[-1][2] = r.oi, last

    def _scan_fut(self, r: Row, now: float) -> None:
        """Near-month OI buildup over 15 minutes: OI and price both moving by more than a size-aware threshold."""
        fm = r.fm
        if fm["ser"] != 1:
            return
        mins, session, _ = self._tparts(now)
        h = r.hx.get("oi1")
        if not session or mins < 20 or not h or len(h) < 16:
            return
        t0 = h[-1][0] - 900
        base = next((b for b in h if b[0] >= t0), None)
        if base is None or base is h[-1] or not base[1] or not base[2]:
            return
        oi15 = (h[-1][1] / base[1] - 1) * 100
        p15 = (h[-1][2] / base[2] - 1) * 100
        idx = fm["uk"] == "I"
        oi_min, p_min = (2.5, 0.25) if idx else (5.0, 0.5)
        if abs(oi15) < oi_min or abs(p15) < p_min or (not idx and (r.d.get("val") or 0) < 10):
            return
        rule = ("FUT_LB" if p15 > 0 else "FUT_SB") if oi15 > 0 else ("FUT_SC" if p15 > 0 else "FUT_LU")
        build = rule in ("FUT_LB", "FUT_SB")
        sev = (3 if abs(oi15) >= 3 * oi_min else 2) if build else (2 if abs(oi15) >= 2 * oi_min else 1)
        self._fire(r, rule, 1 if p15 > 0 else -1, sev,
                   f"OI {oi15:+.1f}% and price {p15:+.2f}% in 15 min; OI {r.d.get('oic') or 0:+.1f}% vs yesterday, "
                   f"basis {r.d.get('basp') or 0:+.2f}%", cooldown=1800, x={"oi15": round(oi15, 2), "p15": round(p15, 2)})

    # ------------------------------------------------------------------ scanner
    def _fire(self, r: Row, rule: str, direction: int, sev: int, detail: str, *, cooldown: float = 0.0,
              once: str | None = None, x: dict | None = None) -> None:
        now = self.wall()
        if once is not None:
            if once in r.once:
                return
            r.once.add(once)
        if cooldown and now - r.fired.get(rule, 0.0) < cooldown:
            return
        r.fired[rule] = now
        catchup = now - r.hx.get("ctx_at", 0.0) < 90
        if catchup:
            sev = 1
        title = f"{r.sym} · {RULES.get(rule, rule)}"
        a = {"ts": int(now * 1000), "day": self.day, "key": r.key, "sym": r.sym, "kind": r.kind, "rule": rule,
             "dir": direction, "sev": sev, "title": title, "detail": detail, "price": r.last, "chg": r.d.get("chg"),
             "x": {**(x or {}), "once": once, "catchup": catchup, "rvol": r.d.get("rvol"), "r5": r.d.get("r5"), "r15": r.d.get("r15")}}
        self.last_alert_id += 1
        a["id"] = self.last_alert_id
        self.alerts.append(a)
        self._pending.append(a)

    def _scan_row(self, r: Row, now: float, ext: tuple = (None, None)) -> None:
        if r.last is None or r.kind == "E":
            return
        d, ctx = r.d, (r.ctx or {})
        mins, session, _ = self._tparts(now)
        chg, r5, rvol = d.get("chg"), d.get("r5"), d.get("rvol") or 0.0
        last, prev = r.last, (r.prev_last if r.prev_last is not None else r.last)
        fmt = lambda v: f"{v:+.2f}%"  # noqa: E731
        rv = f", RVOL {rvol:.1f}x" if rvol else ""
        # big daily moves (once per threshold)
        if chg is not None:
            steps = INDEX_STEPS if r.kind == "I" else STOCK_STEPS
            hit = [s for s in steps if abs(chg) >= s]
            if hit:
                up = chg > 0
                rule = "BIG_UP" if up else "BIG_DN"
                top = hit[-1]
                # one alert for the highest step crossed; a step already reported at or above it silences this one
                if not any(f"{rule}{s}" in r.once for s in steps if s >= top):
                    for s in hit[:-1]:
                        r.once.add(f"{rule}{s}")
                    sev = 1 if top == steps[0] else 2 if top == steps[1] else 3
                    self._fire(r, rule, 1 if up else -1, sev, f"{fmt(chg)} on the day at {last:,.2f}{rv}",
                               once=f"{rule}{top}", x={"step": top})
        # momentum burst (5 minutes, in units of the stock's typical 5-minute move)
        sig5 = calc.sigma_move(r5, ctx.get("atr_pct"), 5)
        if r5 is not None and sig5 is not None and mins >= 5:
            need_rv = r.kind == "I" or rvol >= 1.5
            if abs(sig5) >= 2.5 and abs(r5) >= (0.25 if r.kind == "I" else 0.6) and need_rv:
                up = r5 > 0
                vw_ok = r.kind == "I" or r.atp is None or (last > r.atp if up else last < r.atp)
                if vw_ok:
                    sev = 3 if abs(sig5) >= 4 and (r.kind == "I" or rvol >= 3) else 2
                    self._fire(r, "MOM_UP" if up else "MOM_DN", 1 if up else -1, sev,
                               f"{fmt(r5)} in 5 min ({abs(sig5):.1f}x a typical 5-min move){rv}"
                               + ("" if r.kind == "I" or r.atp is None else f", {'above' if up else 'below'} VWAP"),
                               cooldown=1200)
        if r.kind != "S":
            return
        # volume shock: last ~5 minutes vs the 20-day average 5-minute volume
        avg = ctx.get("avg_vol20")
        if avg and r.m1 and mins >= 3:
            t0 = now - 359
            v5 = 0.0
            for b in reversed(r.m1):
                if b[0] < t0:
                    break
                v5 += b[5]
            norm = avg / 75.0
            val5 = v5 * (r.atp or last)
            if norm > 0 and v5 >= 5 * norm and val5 >= 1e7:
                k = v5 / norm
                move = f"price {fmt(r5)} in 5 min" if r5 is not None else "5-min price change not available yet"
                self._fire(r, "VOL_SHOCK", 1 if (r5 or 0) >= 0 else -1, 3 if k >= 10 else 2,
                           f"{k:.0f}x normal 5-min volume (Rs {val5 / 1e7:.1f} cr), {move}", cooldown=1800)
        if not session:
            return
        # gaps (first 15 minutes)
        gap = d.get("gap")
        if gap is not None and mins <= 15 and abs(gap) >= 2:
            up = gap > 0
            self._fire(r, "GAP_UP" if up else "GAP_DN", 1 if up else -1, 3 if abs(gap) >= 5 else 2,
                       f"opened {fmt(gap)} vs previous close {r.pc or ctx.get('pdc') or 0:,.2f}", once="GAP_UP" if up else "GAP_DN")
        # day high / low after the previous extreme stood for 20+ minutes
        held_hi, held_lo = ext
        if held_hi is not None and held_hi >= 1200 and mins >= 30 and r.atp and last > r.atp and rvol >= 1.2:
            self._fire(r, "HOD_BRK", 1, 3 if rvol >= 2.5 else 2,
                       f"new day high {last:,.2f}; the old high held {held_hi / 60:.0f} min{rv}, {fmt(chg or 0)} on the day",
                       cooldown=1800)
        if held_lo is not None and held_lo >= 1200 and mins >= 30 and r.atp and last < r.atp and rvol >= 1.2:
            self._fire(r, "LOD_BRK", -1, 3 if rvol >= 2.5 else 2,
                       f"new day low {last:,.2f}; the old low held {held_lo / 60:.0f} min{rv}, {fmt(chg or 0)} on the day",
                       cooldown=1800)
        # opening range (first 15 minutes)
        if 15 <= mins <= 255 and rvol >= 1.2:
            if "orh" not in r.hx and r.seeded:
                o0 = day_open_ts(now)
                orb = []
                for b in reversed(r.b5):
                    if b[0] < o0:
                        break
                    if b[0] < o0 + 900:
                        orb.append(b)
                if len(orb) >= 2:
                    r.hx["orh"], r.hx["orl"] = max(b[2] for b in orb), min(b[3] for b in orb)
            orh, orl = r.hx.get("orh"), r.hx.get("orl")
            if orh and prev <= orh < last:
                self._fire(r, "ORB_UP", 1, 3 if rvol >= 3 else 2 if rvol >= 1.8 else 1,
                           f"broke the 15-min opening range high {orh:,.2f}{rv}", once="ORB_UP")
            elif orl and prev >= orl > last:
                self._fire(r, "ORB_DN", -1, 3 if rvol >= 3 else 2 if rvol >= 1.8 else 1,
                           f"broke the 15-min opening range low {orl:,.2f}{rv}", once="ORB_DN")
        # previous day high / low
        pdh, pdl = ctx.get("pdh"), ctx.get("pdl")
        if pdh and prev <= pdh < last:
            self._fire(r, "PDH_BRK", 1, 2 if rvol >= 2 else 1, f"crossed yesterday's high {pdh:,.2f}{rv}", once="PDH_BRK")
        if pdl and prev >= pdl > last:
            self._fire(r, "PDL_BRK", -1, 2 if rvol >= 2 else 1, f"crossed below yesterday's low {pdl:,.2f}{rv}", once="PDL_BRK")
        # 52-week extremes
        hi52, lo52 = ctx.get("hi52"), ctx.get("lo52")
        if hi52 and last > hi52:
            self._fire(r, "HI52", 1, 3 if rvol >= 1.5 else 2, f"above the 52-week high {hi52:,.2f}{rv}", once="HI52")
        if lo52 and last < lo52:
            self._fire(r, "LO52", -1, 3 if rvol >= 1.5 else 2, f"below the 52-week low {lo52:,.2f}{rv}", once="LO52")
        # VWAP reclaim / loss after 10:00 with volume, the other side held for 10+ minutes
        if r.atp:
            side = 1 if last > r.atp else -1 if last < r.atp else 0
            if side and side != r.vw_side:
                held = now - r.vw_since
                if r.vw_side and held >= 600 and mins >= 45 and rvol >= 1.5:
                    self._fire(r, "VWAP_UP" if side > 0 else "VWAP_DN", side, 1,
                               f"{'back above' if side > 0 else 'fell below'} VWAP {r.atp:,.2f} after {held / 60:.0f} min on the other side{rv}",
                               cooldown=2700)
                r.vw_side, r.vw_since = side, now
        # 5-minute EMA 9/21 cross and RSI extremes on bar close
        if len(r.ema_sig) == 2 and r.ema_sig[0] != r.ema_sig[1] and mins >= 30:
            up = r.ema_sig[1] > 0
            bar_t = int(now // 300 * 300)
            tag = f"EMA{bar_t}"
            if tag not in r.once:
                r.once.add(tag)
                aligned = r.atp is not None and (last > r.atp if up else last < r.atp)
                self._fire(r, "EMA_UP" if up else "EMA_DN", 1 if up else -1, 2 if (aligned and rvol >= 2) else 1,
                           f"EMA 9 crossed {'above' if up else 'below'} EMA 21 on the 5-min chart"
                           + (f", {'above' if up else 'below'} VWAP" if aligned else "") + rv, cooldown=1800)
        rsi_now = d.get("rsi")
        if rsi_now is not None and r.rsi_prev is not None and mins >= 30:
            if r.rsi_prev <= 75 < rsi_now:
                self._fire(r, "RSI_OB", 1, 1, f"RSI(14, 5-min) {rsi_now:.0f}: strong but stretched{rv}", cooldown=3600)
            elif r.rsi_prev >= 25 > rsi_now:
                self._fire(r, "RSI_OS", -1, 1, f"RSI(14, 5-min) {rsi_now:.0f}: heavy selling, stretched{rv}", cooldown=3600)
        if rsi_now is not None:
            r.rsi_prev = rsi_now
        # order-book pressure held for a minute, price agreeing, liquid names only
        bp = d.get("bp")
        val = d.get("val") or 0.0
        if bp is not None and val >= 5 and mins >= 10:
            side = 1 if bp >= 75 else -1 if bp <= 25 else 0
            since_side, since_t = r.bp_since
            if side != since_side:
                r.bp_since = (side, now)
            elif side and now - since_t >= 60 and (r5 or 0) * side >= 0.25 and rvol >= 1.2:
                self._fire(r, "BUY_PRESS" if side > 0 else "SELL_PRESS", side, 2 if (rvol >= 2.5 and abs(r5 or 0) >= 0.5) else 1,
                           f"bid qty {bp:.0f}% of the book for a minute, price {fmt(r5 or 0)} in 5 min{rv}", cooldown=1800)

    def _track_extremes(self, r: Row, now: float) -> tuple[float | None, float | None]:
        """Seconds the previous day high / low had stood when a new one prints (None: no new extreme now)."""
        hx = r.hx
        new_hi = new_lo = None
        if r.hi is not None:
            if "hi" not in hx:
                hx["hi"], hx["hi_t"] = r.hi, (r.hod_t or now)
            elif r.hi > hx["hi"]:
                new_hi = now - hx["hi_t"]
                hx["hi"], hx["hi_t"] = r.hi, now
        if r.lo is not None:
            if "lo" not in hx:
                hx["lo"], hx["lo_t"] = r.lo, (r.lod_t or now)
            elif r.lo < hx["lo"]:
                new_lo = now - hx["lo_t"]
                hx["lo"], hx["lo_t"] = r.lo, now
        return new_hi, new_lo

    def take_pending(self) -> list[dict]:
        out, self._pending = self._pending, []
        return out

    def flush_alerts(self) -> None:
        """Write buffered alerts in one transaction (the run loop does this in a worker thread)."""
        batch = self.take_pending()
        if batch and self.store is not None:
            try:
                self.store.add_many(batch)
            except Exception:
                log.exception("alert store failed for %d alerts", len(batch))

    def scan(self, flush: bool = True) -> None:
        t0 = time.perf_counter()
        now = self.wall()
        today = self._today()
        if today != self.day:                       # new session: reset per-day state, keep history in the store
            self.day = today
            self.alerts.clear()
            for r in self.rows:
                r.once.clear()
                r.fired.clear()
                r.m1.clear()
                r.hx.clear()
                r.cum_vol = None
                r.hod_t = r.lod_t = 0.0
        full = int(now) % 30 == 0
        stream = getattr(self.provider, "_stream_state", {})
        for r in self.rows:
            if r.kind == "E":
                continue
            if r.kind == "F":
                st = stream.get(r.key)
                if st:                                   # OI packets update the stream state without a new quote
                    oi, poi = st.get("oi") or None, st.get("prev_oi") or None
                    if (oi and oi != r.oi) or (poi and poi != r.poi):
                        r.oi, r.poi = oi or r.oi, poi or r.poi
                        self.version += 1
                        r.ver = self.version
                if (r.derived_ver == r.ver and not full) or r.last is None:
                    continue
                self._derive_fut(r, now)
                try:
                    self._scan_fut(r, now)
                except Exception:
                    log.exception("futures scan failed for %s", r.sym)
                r.derived_ver = r.ver
                continue
            if r.derived_ver == r.ver and not full:
                continue
            had = r.derived_ver >= 0
            self._derive(r, now)
            ext = self._track_extremes(r, now)
            if had and r.ctx is not None:
                try:
                    self._scan_row(r, now, ext)
                except Exception:
                    log.exception("scan failed for %s", r.sym)
            r.derived_ver = r.ver
        for er, members in self._ew_members:
            chs = [m.d.get("chg") for m in members if m.d.get("chg") is not None]
            val = calc.rnd(sum(chs) / len(chs)) if chs else None
            if val != er.d.get("chg"):
                er.d["chg"] = val
                er.d["n"] = len(chs)
                er.ts = now
                self.version += 1
                er.ver = self.version
        self.scan_ms = (time.perf_counter() - t0) * 1000
        if flush:
            self.flush_alerts()

    async def run(self, stop: asyncio.Event) -> None:
        try:
            await self._build()
        except Exception:
            log.exception("tangirala build failed")
            self.state = "failed"
            return
        seeder = asyncio.create_task(self._seed(stop), name="tangirala-seed")
        fut_seeder = asyncio.create_task(self._seed_futs(stop), name="tangirala-fut-seed")
        try:
            while not stop.is_set():
                try:
                    self.scan(flush=False)
                except Exception:
                    log.exception("tangirala scan failed")
                batch = self.take_pending()
                if batch and self.store is not None:
                    try:
                        await asyncio.to_thread(self.store.add_many, batch)
                    except Exception:
                        log.exception("alert store failed for %d alerts", len(batch))
                try:
                    await asyncio.wait_for(stop.wait(), timeout=self.SCAN_S)
                except asyncio.TimeoutError:
                    pass
        finally:
            seeder.cancel()
            fut_seeder.cancel()

    # ------------------------------------------------------------------ chart bars (Tickframe format, ms)
    TF = {"1m": ("1", 5, 0), "5m": ("5", 30, 0), "15m": ("15", 75, 0), "30m": ("15", 85, 1800),
          "1h": ("15", 85, 3600), "4h": ("60", 85, 14400), "1D": ("D", 1500, 0)}

    DERIV_INST = ("FUTSTK", "FUTIDX", "OPTSTK", "OPTIDX")

    async def bars(self, key: str, tf: str, before: int | None, count: int, inst: str | None = None) -> dict:
        if tf not in self.TF:
            raise ValueError(f"timeframe must be one of {list(self.TF)}")
        interval, days, agg = self.TF[tf]
        r = self.by_key.get(key)
        dinst = inst or (r.fm["inst"] if r is not None and r.fm else None)
        if dinst:
            raw = await self._deriv_bars(key, dinst, interval, days)
            status = "LIVE" if is_regular_open("IN", self.clock()) else "CLOSED"
            note, adjusted = "Dhan F&O candles with open interest", "not applicable (single contract)"
        else:
            series = await self.provider.candles(key, interval, days)
            raw = [(c.t, c.o, c.h, c.l, c.c, c.v or 0.0) for c in series.candles]
            status = series.prov.status.value if hasattr(series.prov.status, "value") else str(series.prov.status)
            note, adjusted = series.prov.note, series.adjusted
        if agg:
            raw = aggregate(raw, agg)
        out = []
        for b in raw:
            bar = {"time": int(b[0]) * 1000, "open": b[1], "high": b[2], "low": b[3], "close": b[4], "volume": b[5]}
            if len(b) > 6 and b[6] is not None:
                bar["oi"] = b[6]
            out.append(bar)
        if before is not None:
            out = [b for b in out if b["time"] < before]
        out = out[-count:]
        return {"key": key, "tf": tf, "bars": out, "status": status, "note": note, "adjusted": adjusted}

    async def _deriv_bars(self, key: str, inst: str, interval: str, days: int) -> list[tuple]:
        rest = getattr(self.provider, "rest", None)
        parts = key.split(":")
        if inst not in self.DERIV_INST or len(parts) != 3 or parts[1] not in ("NSE_FNO", "BSE_FNO") or not parts[2].isdigit():
            raise ValueError("not a Dhan F&O contract key")
        if rest is None:
            raise ValueError("F&O charts need the live Dhan connection")
        cache = self._dcache
        ck = (key, interval, days)
        hit = cache.get(ck)
        if hit and time.monotonic() - hit[0] < (600.0 if interval == "D" else 20.0):
            return hit[1]
        from ..dhan.parse import parse_candles
        today = self.clock().astimezone(IST).date()
        to = (today + timedelta(days=1)).isoformat()
        if interval == "D":
            payload = await rest.historical(parts[2], parts[1], inst, (today - timedelta(days=int(days * 1.5) + 5)).isoformat(), to, oi=True)
        else:
            frm = today - timedelta(days=min(88, int(days * 1.5) + 2))
            payload = await rest.intraday(parts[2], parts[1], inst, int(interval), frm.isoformat(), to, oi=True)
        raw = [(c.t, c.o, c.h, c.l, c.c, c.v or 0.0, c.oi) for c in parse_candles(payload, interval == "D")]
        if len(cache) > 300:
            cache.clear()
        cache[ck] = (time.monotonic(), raw)
        return raw


def aggregate(bars: list[tuple], step: int) -> list[tuple]:
    """Bars (t, o, h, l, c, v[, oi]) onto a coarser UTC grid; open interest keeps the last value."""
    out: list[list] = []
    for bar in bars:
        t, o, h, low, c, v = bar[:6]
        b = int(t // step * step)
        if out and out[-1][0] == b:
            x = out[-1]
            x[2] = max(x[2], h)
            x[3] = min(x[3], low)
            x[4] = c
            x[5] += v
            if len(bar) > 6:
                x[6] = bar[6]
        else:
            out.append([b, o, h, low, c, v, *bar[6:]])
    return [tuple(x) for x in out]


def is_session_ts(ts: float) -> bool:
    """Inside 09:15-15:30 IST on a weekday (holidays are not checked here; the stream is silent then)."""
    dt = datetime.fromtimestamp(ts, tz=timezone.utc)
    if dt.astimezone(IST).weekday() >= 5:
        return False
    m = ist_minutes(ts)
    return 0 <= m < calc.SESSION_MIN
