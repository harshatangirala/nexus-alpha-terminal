"""Master AI fund engine: the agentic loop that runs the paper hedge fund on live Tangirala data.

Every 5 seconds: mark every leg (live stream, option-chain quotes or a Black-Scholes model mark, labelled), enforce
the daily loss stop and the drawdown halt, work the resting passive orders, check every open trade's exits (stop,
target, time, square-off, expiry, the learned exit policy). Then, on schedule: intraday agents after each completed
5-minute bar, option agents at fixed times, the relative-value agents every few minutes, swing agents at 15:20 IST.

Each proposal goes (v2, 2026-12-16): licence (governor.py: LIVE / PROBATION / SHADOW / BENCHED) -> CIO probability and
size (quarter-Kelly for LIVE, a fixed small risk for PROBATION and SHADOW) -> liquidity cap -> cost and P&L gate
(round-trip costs in R, an after-cost hurdle that rises with every trade taken today, daily trade and turnover budgets,
cool-downs, the day's P&L throttle) -> the RL trade gate (rl.py: Thompson draw of the context's net R) -> risk manager
(margin, exposure, concentration, vega, VaR) -> execution (execution.py: a passive limit for single-leg entries, a
marketable order otherwise). SHADOW agents trade a separate shadow book with the same fills and charges and no capital,
so they keep building a record without spending the fund's money. The hedger keeps the options books delta-neutral and
the overnight equity book's beta inside a band. After the close the fund learns: agent posteriors and Thompson
multipliers, the meta-label model, RL gates, licence reviews, the journal and retrieval index; the backtest lab reruns
when fresh history arrives (and relearns the exit policies).

Paper only. This module imports nothing that can place an order (tests enforce it).
"""
from __future__ import annotations

import asyncio
import itertools
import json
import shutil
import logging
import math
import os
import time
from collections import deque
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Callable

import numpy as np

from ..options import implied_vol
from ..sessions import IST, is_regular_open
from ..tangirala.derivs import expiry_ts, month_label
from . import cio, ml, rl
from . import execution as X
from . import governor as G
from . import evidence as E
from . import perf as PF
from . import reconcile as RC
from . import volest as VE
from . import quantlib as Q
from . import risk as R
from .agents import INDEX_KEY, VIX_KEY, Agent, Proposal, ScanCtx, build_agents, opt_ref, read_signals, side_dict
from .book import Book, Trade
from .costs import PRODUCT_SEGMENT, breakdown, fill_price, future_margin, mis_margin, short_option_margin, slip_bps
from .history import HistoryStore
from .lab import run_lab
from ..strategies.library import LIBRARY
from .llm import LlmCio
from .rag import build_index

log = logging.getLogger(__name__)
YEAR_S = 365.0 * 86400.0
DEFAULT_SETTINGS = {"trading": True, "hedge_beta": "auto", "hedge_delta": True, "llm": False, "agents_off": [],
                    "beta_band": 0.30, "overlap_allocator": "shadow"}
ALLOCATOR_MODES = ("off", "shadow", "enforce")   # CIO desk overlap allocator: shadow records verdicts, enforce applies them
INDEX_UNDS = ("NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY", "SENSEX", "NIFTYNXT50", "BANKEX")
REBAL_SHARE = 0.15            # share of NAV a monthly rebalance basket may hold (before its skill multiplier)
SMALL_REBAL = 1 / 3           # probation and shadow rebalance baskets hold a third of that
STALE_S = 120.0
BETA_HEDGE_GAP_S = 20 * 60.0    # minimum time between beta-hedge adjustments (unless the residual is > 2 bands)
SINGLE = ("EQ_MIS", "EQ_CNC", "FUT")
NO_HEDGE = ("PARITY", "CAL_SPREAD", "BASKET", "CARRY", "PAIR")     # structures that carry their own hedge


def ist(now: float) -> datetime:
    return datetime.fromtimestamp(now, timezone.utc).astimezone(IST)


def day_t(d: date) -> int:
    """UTC-midnight epoch of a trading date (the daily-bar time convention)."""
    return int(datetime(d.year, d.month, d.day, tzinfo=timezone.utc).timestamp())


class MasterFund:
    TICK_S = 5.0

    def __init__(self, *, board, optdesk, hub, data_dir: Path, rate: float, fetch=None, analyst=None,
                 wall: Callable[[], float] = time.time, demo: bool = False, drive_dir: Path | None = None,
                 db_file: Path | str | None = None) -> None:
        self.board, self.optdesk, self.hub, self.rate, self.wall, self.demo = board, optdesk, hub, rate, wall, demo
        self.book = Book(db_file or data_dir / "masterai.db", clock=wall)
        if str(db_file) == ":memory:":
            shadow_file: Path | str = ":memory:"
        elif db_file:
            shadow_file = Path(db_file).with_name(Path(db_file).stem + "_shadow.db")
        else:
            shadow_file = data_dir / "masterai_shadow.db"
        self.shadow = Book(shadow_file, clock=wall)              # no-capital book of SHADOW-licensed agents
        self.books = {"live": self.book, "shadow": self.shadow}
        self.gov = G.Governor(self.book.kv_get("gov"))
        self.working: dict[int, X.WorkingOrder] = {}
        # Resting orders live in memory and die with the process. Give their budget back (as a missed order does) before
        # marking them cancelled, so a restart neither leaks today's trade budget nor double-counts it (review 2026-12-17).
        for w in (self.book.kv_get("working_orders") or {}).values():
            if w.get("day") == self.gov.day:
                self.gov.release(w["agent"], w["structure"], float(w["notional"]), w["book"] == "shadow")
        self.book.kv_set("working_orders", {})
        self.book.kv_set("gov", self.gov.to_state())
        self.book.orders_cancel_working("gateway restarted before the order filled")
        self._rng = np.random.default_rng()
        self._liq_cache: dict[tuple, tuple[float | None, float | None]] = {}
        self._review_risk: dict = {}
        self._evidence_cache: dict = {}
        self.rl_gate: dict[str, rl.LinTS] = {}
        self.rl_report: dict = self.book.kv_get("rl") or {}
        self.hist = HistoryStore(data_dir / "masterai" / "hist", fetch, wall)
        self.drive = drive_dir
        self.agents: list[Agent] = build_agents()
        self.by_id = {a.id: a for a in self.agents}
        self.settings = {**DEFAULT_SETTINGS, **(self.book.kv_get("settings") or {})}
        self.state = "starting"
        lab = self.book.kv_get("lab")
        self.lab: dict | None = lab
        self.ml_rows: list[dict] = self.book.kv_get("lab_ml_rows") or []
        self.card: dict | None = self.book.kv_get("ml_card")
        self.post: dict[str, dict] = {}
        self.mults: dict[str, float] = (self.book.kv_get("mults") or {}).get("m", {})
        self.paused: dict[str, str] = self.book.kv_get("paused") or {}
        self.risk_snap: dict = {}
        self.vol: dict[str, dict] = {}
        self.betas: dict[str, float] = {}
        self.regime: dict = {"label": "unknown", "market_up": True}
        self.decisions: deque = deque(maxlen=600)
        self.ciodesk = None                      # nexus.cio.desk.CioDesk, attached by the gateway (research hooks only)
        self._did_seq = itertools.count(1)
        self.opt_quotes: dict[str, tuple[float, float]] = {}
        self.leg_iv: dict[str, float] = {}
        self.traded_today: set = set()
        self.day = ""
        dsn, dsc = self.book.kv_get("day_start_nav"), self.book.kv_get("day_start_charges")
        self.day_start_nav = float(dsn) if dsn is not None else self.book.nav()
        # a stored 0.0 (the first day, which started with no charges) is a value, not a missing key
        self.day_start_charges = float(dsc) if dsc is not None else self.book.charges_total
        self.hwm = float(self.book.kv_get("hwm") or self.book.corpus)
        # Halts are hard limits: they must survive a restart (the Watchdog restarts the gateway after ~15 min without
        # health). Before the 2026-12-17 review they lived only in memory and _new_day cleared the daily-loss halt.
        stored_halt = self.book.kv_get("halt") or {}
        self.halt: dict = {"day_loss": stored_halt.get("day_loss"), "drawdown": bool(stored_halt.get("drawdown")),
                           "manual": bool(stored_halt.get("manual"))}
        self.llm_dir: dict = self.book.kv_get("llm_directive") or {}
        self.sched = {"slot": 0, "times": set(), "every": {}, "eod": None, "post": self.book.kv_get("post_day"), "nav": 0.0,
                      "risk": 0.0, "hedge": 0.0, "signals": 0.0, "sqoff": None, "hist": 0.0}   # post_day: a restart after
        # the close must not run the after-close job (memo, licence review) a second time
        self._stop: asyncio.Event | None = None
        self._hist_task: asyncio.Task | None = None
        self.long_task: asyncio.Task | None = None
        self._beta_hedge_ts = 0.0
        self.long_state: dict = self.book.kv_get("long_export") or {"state": "never"}
        self.signals: dict | None = None
        self.rag = None
        self.llm = LlmCio(analyst, self._llm_tool) if analyst is not None else None
        self.lab_task: asyncio.Task | None = None
        self.last_scan: dict = {}
        self.errors: deque = deque(maxlen=50)
        self.month_start = False
        self._opt_keys: set[str] = set()
        self._ensure_licences(wall())

    # ================================================================== licences (governor)
    def _save_gov(self) -> None:
        self.book.kv_set("gov", self.gov.to_state())

    def _ensure_licences(self, now: float) -> None:
        new = self.gov.ensure([a.id for a in self.agents], (self.lab or {}).get("agents", {}), now)
        if new:
            self._event("licence", "Licences assigned from the backtest evidence: "
                        + "; ".join(f"{a} {lic}" for a, lic, _why in new))
            self._save_gov()

    def _rs_since(self, book: Book, agent: str, since: float) -> list[float]:
        return self._record_since(book, agent, since)[0]

    def _record_since(self, book: Book, agent: str, since: float) -> tuple[list[float], list[str]]:
        """Net R of the trades opened since ``since`` (oldest close first) and the IST trading day each was opened on."""
        rows = [r for r in book.closed_trades(limit=5000, agent=agent) if r["opened"] >= since and r["r"] is not None]
        rows.sort(key=lambda r: r["closed"])
        return [float(r["r"]) for r in rows], [ist(float(r["opened"])).date().isoformat() for r in rows]

    def _review_licences(self, now: float) -> list[str]:
        """Promote or demote agents on the trades made under their current licence (governor.review)."""
        lab = (self.lab or {}).get("agents", {})
        out = []
        for a in self.agents:
            cur = self.gov.lic.get(a.id) or {}
            since = float(cur.get("since") or 0.0)
            live_rs, live_ss = self._record_since(self.book, a.id, since)
            shadow_rs, shadow_ss = self._record_since(self.shadow, a.id, since)
            res = G.review(a.id, cur.get("lic", G.SHADOW), live_rs, shadow_rs, lab.get(a.id), n_agents=len(self.agents),
                           basis=G.licence_basis(cur), live_sessions=live_ss, shadow_sessions=shadow_ss)
            if res and self.gov.set_licence(a.id, res[0], res[1], now, basis="record"):
                out.append(f"{a.id}: {cur.get('lic', '?')} -> {res[0]} ({res[1]})")
                self._event("licence", f"{a.id}: {cur.get('lic', '?')} -> {res[0]}. {res[1]}", agent=a.id)
        self._save_gov()
        return out

    # ================================================================== lifecycle
    async def run(self, stop: asyncio.Event) -> None:
        for _ in range(900):
            if self.board.rows or stop.is_set():
                break
            await asyncio.sleep(1)
        self.hist.load_cached()
        await asyncio.to_thread(self._refresh_models)
        self._learn_sync(rebuild_ml=False)
        self._sync_opt_subs()
        self.state = "running"
        self._stop = stop
        self._hist_task = asyncio.get_running_loop().create_task(self._history_job(stop))
        while not stop.is_set():
            try:
                await self.tick()
            except Exception as exc:                    # one bad tick must never stop the fund
                log.exception("master fund tick failed")
                self.errors.append({"ts": self.wall(), "error": f"{type(exc).__name__}: {exc}"[:300]})
            try:
                await asyncio.wait_for(stop.wait(), timeout=self.TICK_S)
            except asyncio.TimeoutError:
                pass

    async def _history_job(self, stop: asyncio.Event) -> None:
        """Daily and 5-minute history for the universe; waits for the board's own seeding so charts stay quick."""
        for _ in range(600):
            if stop.is_set() or getattr(self.board, "state", "") not in ("starting", "seeding"):
                break
            await asyncio.sleep(1)
        await self._hist_maintain(stop)

    async def _hist_maintain(self, stop: asyncio.Event) -> None:
        """Roll the caches to a new IST day (the gateway can run for days), then catch a daily bar Dhan published late."""
        try:
            keys, intra = self._universe_keys()
            today = ist(self.wall()).date().isoformat()
            changed = False
            if self.hist.asof.get("daily") != today or self.hist.asof.get("intra") != today:
                await self.hist.ensure(keys, intra, stop)
                changed = True
            got = await self.hist.refresh_daily_if_behind(keys, INDEX_KEY, stop)
            if got:
                self._event("data", f"History: Dhan published the {got} daily bars; caches and models refreshed")
                changed = True
            if changed:
                await asyncio.to_thread(self._refresh_models)
            lab_age = self.wall() - (self.lab or {}).get("ran_at", 0)
            if self.hist.daily and lab_age > 20 * 3600:
                await self.run_lab()
        except Exception as exc:
            log.exception("history job failed")
            self.errors.append({"ts": self.wall(), "error": f"history: {exc}"[:300]})

    def _universe_keys(self) -> tuple[list[str], list[str]]:
        stocks = [u.spot_key for u in self.board.derivs.values() if u.kind == "S" and u.spot_key in self.board.by_key]
        idx = [u.spot_key for u in self.board.derivs.values() if u.kind == "I"]
        return sorted(set(stocks + idx + [INDEX_KEY, VIX_KEY])), sorted(stocks)

    # ================================================================== the loop
    async def tick(self) -> None:
        now = self.wall()
        t = ist(now)
        minute = t.hour * 60 + t.minute
        today = t.date().isoformat()
        if today != self.day:
            self._new_day(today, now)
        session = is_regular_open("IN", datetime.fromtimestamp(now, timezone.utc)) and not self.demo_closed()
        self._mark(now)
        nav = self.book.nav()
        if nav > self.hwm:
            self.hwm = nav
        if session:
            self._check_halts(nav, minute)
            await self._work_orders(now, minute)
            await self._exits(now, minute)
            await self._schedule(now, minute)
            if now - self.sched["hedge"] >= 60 and 9 * 60 + 30 <= minute < 15 * 60 + 10:
                self.sched["hedge"] = now
                await self._hedge(now, minute)
        elif self.working:
            await self._work_orders(now, minute)                  # the session ended: nothing rests overnight
        if now - self.sched["nav"] >= (60 if session else 1800):
            self.sched["nav"] = now
            self.book.record_nav(now, nav, self.book.unrealized(), self.margin_used(), today)
            self.shadow.record_nav(now, self.shadow.nav(), self.shadow.unrealized(), 0.0, today)
            self.book.kv_set("hwm", self.hwm)
        if now - self.sched["risk"] >= self._risk_interval(session):
            self.sched["risk"] = now
            await self._compute_risk(now)
        if (t.weekday() < 5 and 7 * 60 <= minute < 15 * 60 + 30 and now - self.sched["hist"] >= 1800
                and self._stop is not None and (self._hist_task is None or self._hist_task.done())):
            self.sched["hist"] = now
            self._hist_task = asyncio.get_running_loop().create_task(self._hist_maintain(self._stop))
        if minute >= 15 * 60 + 35 and self.sched["post"] != today and t.weekday() < 5:
            self.sched["post"] = today
            self.book.kv_set("post_day", today)
            await self._after_close(today, now)

    def demo_closed(self) -> bool:
        return False

    def reconcile_books(self) -> dict:
        """Replay both paper ledgers from their fills and compare with the books (reconcile.reconcile)."""
        out = {}
        for name, bk in (("live", self.book), ("shadow", self.shadow)):
            try:
                out[name] = RC.reconcile(bk.all_fills(), bk.leg_rows(), bk.cash, bk.charges_total, bk.corpus)
            except Exception as exc:                       # a reconciliation failure is reported, never fatal
                out[name] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"[:200]}
        return out

    def _seal_ledger(self, day: str | None) -> None:
        """At the first tick of a new IST day: reconcile the books as they closed and store the hash-chain heads."""
        if not day:
            return
        try:
            rec = self.reconcile_books()
            seals = [x for x in (self.book.kv_get("ledger_seals") or []) if x.get("day") != day][-60:]
            seals.append({"day": day, "ts": self.wall(), **{k: {"ok": v.get("ok"), "head": v.get("head"), "n_fills": v.get("n_fills"),
                                                                 "cash_diff": v.get("cash_diff"), "n_breaks": v.get("n_breaks")}
                                                             for k, v in rec.items()}})
            self.book.kv_set("ledger_seals", seals)
            bad = [k for k, v in rec.items() if not v.get("ok")]
            if bad:
                self._event("risk", f"Ledger reconciliation for {day}: BREAK in {', '.join(bad)} book(s). The track record is "
                                    f"suspect until explained (see the Evidence tab).", level="warn")
        except Exception:
            log.exception("ledger seal failed")

    def _new_day(self, today: str, now: float) -> None:
        self.day = today
        stored = self.book.kv_get("day") or {}
        if stored.get("day") != today:
            self._seal_ledger(stored.get("day"))
            self.day_start_nav = self.book.nav()
            self.day_start_charges = self.book.charges_total
            self.book.kv_set("day", {"day": today})
            self.book.kv_set("day_start_nav", self.day_start_nav)
            self.book.kv_set("day_start_charges", self.day_start_charges)
        start = datetime.combine(date.fromisoformat(today), datetime.min.time(), IST).timestamp()
        self.traded_today = set()
        for bk in (self.book, self.shadow):
            self.traded_today |= {(r["agent"], r["sym"]) for r in bk.closed_trades(limit=2000, since=start)}
            self.traded_today |= {(t.agent, t.sym) for t in bk.open_trades() if t.opened >= start}
        self.gov.start_day(today)
        self._save_gov()
        if self.halt.get("day_loss") != today:             # a restart on the halted day keeps the halt
            self.halt["day_loss"] = None
            self._save_halt()
        self.sched["times"] = set()
        self.sched["eod"] = None
        d = date.fromisoformat(today)
        nifty = self.hist.daily.get(INDEX_KEY)
        last_day = None
        if nifty is not None and len(nifty):
            last = nifty[nifty[:, 0] < day_t(d)]
            if len(last):
                last_day = datetime.fromtimestamp(last[-1, 0], timezone.utc).date()
        self.month_start = last_day is not None and (last_day.year, last_day.month) != (d.year, d.month)
        dirs = self.llm_dir if self.llm_dir.get("for_day") == today else {}
        self.llm_dir = dirs
        rng = np.random.default_rng(int(today.replace("-", "")))
        stored_m = self.book.kv_get("mults") or {}
        if stored_m.get("day") != today:
            self.mults = {a: round(cio.thompson(p, rng), 3) for a, p in self.post.items()} if self.post else {}
            self.book.kv_set("mults", {"day": today, "m": self.mults})

    # ================================================================== marks
    def _chain_side(self, inst: dict) -> tuple[dict | None, float | None]:
        ch = self.optdesk.chains.get((inst["und"], inst["expiry"]))
        if not ch:
            return None, None
        for k, c, p in ch["rows"]:
            if abs(k - inst["strike"]) < 1e-6:
                return side_dict(c if inst["kind"] == "CE" else p), ch["ts"]
        return None, ch["ts"]

    def spot_of(self, inst: dict) -> float | None:
        r = self.board.by_key.get(inst["spot_key"])
        return float(r.last) if r is not None and r.last else None

    def _quote(self, inst: dict, now: float) -> tuple[float | None, float | None, float | None, str, float]:
        """(reference price, bid, ask, source, age seconds) for one instrument."""
        if inst["kind"] in ("EQ", "FUT"):
            r = self.board.by_key.get(inst["key"])
            if r is None or not r.last:
                return None, None, None, "none", math.inf
            return float(r.last), None, None, "live", now - (r.ts or 0)
        q = self.opt_quotes.get(inst["key"])
        if q and now - q[1] < 60:
            return q[0], None, None, "stream", now - q[1]
        sd, ts = self._chain_side(inst)
        ref, b, a = opt_ref(sd)
        if ref is not None and ts and now - ts < 300:
            if sd.get("iv"):
                self.leg_iv[inst["key"]] = sd["iv"] / 100
            return ref, b, a, "chain", now - ts
        s = self.spot_of(inst)
        iv = self.leg_iv.get(inst["key"]) or ((sd or {}).get("iv") or 0) / 100 or None
        if s and iv:
            t = max(expiry_ts(inst["expiry"]) - now, 0.0) / YEAR_S
            v = Q.option_value(inst["kind"], s, inst["strike"], max(t, 1e-6), self.rate, self._q(inst), iv)
            return max(round(v, 2), 0.05), None, None, "model", 0.0
        if ref is not None:
            return ref, b, a, "chain (stale)", now - (ts or 0)
        return None, None, None, "none", math.inf

    def _q(self, inst: dict) -> float:
        return 0.012 if inst.get("index") else 0.01

    def _open_all(self) -> list[tuple[str, Trade]]:
        return [(name, t) for name, bk in self.books.items() for t in bk.open_trades()]

    def _book_of(self, t: Trade) -> str:
        return "shadow" if self.shadow.trades.get(t.id) is t else "live"

    def _mark(self, now: float) -> None:
        for _name, t in self._open_all():
            for lg in t.open_legs():
                px, _b, _a, src, age = self._quote(lg.inst, now)
                if px is not None:
                    lg.mark, lg.mark_ts, lg.mark_src = px, now - (age if math.isfinite(age) else 0), src
            if t.risk_inr:
                r = t.net() / t.risk_inr
                t.mfe, t.mae = max(t.mfe, r), min(t.mae, r)

    def on_quote(self, q) -> None:
        if q.key in self._opt_keys and q.last:
            self.opt_quotes[q.key] = (float(q.last), self.wall())

    def _sync_opt_subs(self) -> None:
        keys = {lg.key for bk in self.books.values() for lg in bk.legs() if lg.inst["kind"] in ("CE", "PE")}
        if keys != self._opt_keys:
            self._opt_keys = keys
            try:
                self.hub.set_system_keys("masterai", set(keys))
            except Exception as exc:
                log.info("option subscriptions failed: %s", exc)

    # ================================================================== margin and exposure
    def trade_margin(self, t: Trade | None = None, legs: list[dict] | None = None, plan: dict | None = None,
                     structure: str = "") -> float:
        """Approximate exchange margin of one trade (see costs.py). Defined-risk option structures: their max loss."""
        if t is not None:
            legs = [{"inst": lg.inst, "qty": lg.qty, "price": lg.mark or lg.avg} for lg in t.open_legs()]
            plan, structure = t.plan, t.structure
        legs = legs or []
        if structure == "IRON_CONDOR" and plan and plan.get("width"):
            units = max((abs(x["qty"]) for x in legs), default=0)
            return max(0.0, (plan["width"] - plan.get("credit", 0.0)) * units)
        tot = 0.0
        for x in legs:
            inst, qty, px = x["inst"], x["qty"], x["price"]
            if inst["kind"] == "EQ":
                tot += mis_margin(qty * px) if inst["product"] == "MIS" else 0.0
            elif inst["kind"] == "FUT":
                tot += future_margin(qty * px, inst.get("index", False), self._atr(inst["und"]))
            elif qty < 0:
                s = self.spot_of(inst) or inst["strike"]
                tot += short_option_margin(inst["kind"], s, inst["strike"], qty, inst.get("index", False), self._atr(inst["und"]))
        return tot

    def _atr(self, sym: str) -> float | None:
        u = self.board.derivs.get(sym)
        r = self.board.by_key.get(u.spot_key) if u else None
        return (r.ctx or {}).get("atr_pct") if r is not None else None

    def margin_used(self) -> float:
        return sum(self.trade_margin(t) for t in self.book.open_trades())

    def premium_assets(self) -> float:
        return sum(lg.value() for lg in self.book.legs() if lg.premium and lg.qty > 0)

    def exposure(self, exclude: tuple[str, ...] = ()) -> dict:
        """Gross and signed delta notional. ``exclude``: structures left out (the CIO desk drops locked arbitrage,
        PARITY and CARRY, whose net delta is zero by construction but shows a phantom delta when the call's and the
        put's vols at one strike disagree, as Dhan's spot-based chain IVs do under a futures premium)."""
        skip = {t.id for t in self.book.open_trades() if t.structure in exclude} if exclude else set()
        eq = fut = opt_delta = 0.0
        by_und: dict[str, float] = {}           # gross per underlying (the concentration limit)
        by_net: dict[str, float] = {}           # signed delta notional per underlying: a hedged pair nets out here
        by_sector: dict[str, float] = {}
        unknown: set[str] = set()               # underlyings with an option leg whose delta cannot be computed now
        now = self.wall()
        for lg in self.book.legs():
            if lg.trade_id in skip:
                continue
            k = lg.inst["kind"]
            px = lg.mark or lg.avg
            if k == "EQ":
                n = lg.qty * px
                eq += abs(n)
            elif k == "FUT":
                n = lg.qty * px
                fut += abs(n)
            else:
                s = self.spot_of(lg.inst)
                iv = self.leg_iv.get(lg.key)
                t = max(expiry_ts(lg.inst["expiry"]) - now, 0.0) / YEAR_S
                if iv is None and s and lg.mark:                      # the leg's own price implies its vol
                    iv = implied_vol(lg.mark, s, lg.inst["strike"], max(t, 1e-6), self.rate, self._q(lg.inst), "C" if k == "CE" else "P")
                    if iv:
                        self.leg_iv[lg.key] = iv
                g = Q.option_greeks(k, s, lg.inst["strike"], max(t, 1e-6), self.rate, self._q(lg.inst), iv) if s and iv else None
                n = (g.delta * lg.qty * s) if g else 0.0
                if g is None:
                    unknown.add(lg.inst["und"])
                opt_delta += abs(n)
            und = lg.inst["und"]
            by_und[und] = by_und.get(und, 0.0) + abs(n)
            by_net[und] = by_net.get(und, 0.0) + n
            if und not in INDEX_UNDS:
                u = self.board.derivs.get(und)
                st = getattr(getattr(self.board, "universe", None), "stocks", {}).get(u.spot_key) if u else None
                sec = getattr(st, "industry", None) or "unclassified"
                by_sector[sec] = by_sector.get(sec, 0.0) + abs(n)
        for u in unknown:                       # a hedged option package with an unknown delta is N/A, never "all future"
            by_net[u] = None
        return {"equity": eq, "futures": fut, "options_delta": opt_delta, "gross": eq + fut + opt_delta, "by_und": by_und,
                "by_und_net": by_net, "net": sum(v for v in by_net.values() if v is not None), "net_unknown": sorted(unknown),
                "by_sector": by_sector}

    # ================================================================== halts
    def _save_halt(self) -> None:
        self.book.kv_set("halt", dict(self.halt))

    def _check_halts(self, nav: float, minute: int) -> None:
        day_pnl = nav - self.day_start_nav
        if self.halt["day_loss"] is None and day_pnl <= -R.LIMITS["daily_loss_stop"] * self.day_start_nav:
            self.halt["day_loss"] = self.day
            self._save_halt()
            self._event("halt", f"Daily loss stop: Rs {day_pnl:,.0f} ({100 * day_pnl / self.day_start_nav:.2f}%). No new trades "
                                f"today; the intraday book is closed.", level="warn")
            asyncio.get_running_loop().create_task(self._flatten(lambda t: t.structure == "EQ_MIS", "daily loss stop"))
        dd = 1 - nav / self.hwm if self.hwm else 0.0
        if not self.halt["drawdown"] and dd >= R.LIMITS["dd_halt"]:
            self.halt["drawdown"] = True
            self._save_halt()
            self._event("halt", f"Drawdown {100 * dd:.1f}% from the high-water mark: trading halted until the owner resumes.",
                        level="warn")

    def trading_allowed(self) -> tuple[bool, str]:
        if not self.settings.get("trading"):
            return False, "trading paused by the owner"
        if self.halt["manual"]:
            return False, "kill switch on"
        if self.halt["day_loss"]:
            return False, "daily loss stop hit"
        if self.halt["drawdown"]:
            return False, "drawdown halt"
        return True, "ok"

    # ================================================================== scheduling and scans
    async def _schedule(self, now: float, minute: int) -> None:
        due: list[Agent] = []
        slot = int(now // 300)
        if slot != self.sched["slot"] and now - slot * 300 >= 8:
            self.sched["slot"] = slot
            due += [a for a in self.agents if a.schedule == "bar5"]
        for a in self.agents:
            if a.schedule == "times":
                for tm in a.times:
                    k = (a.id, tm)
                    if tm <= minute < tm + 20 and k not in self.sched["times"]:
                        self.sched["times"].add(k)
                        due.append(a)
            elif a.schedule == "every" and a.window and a.window[0] <= minute <= a.window[1]:
                if now - self.sched["every"].get(a.id, 0) >= a.every_s:
                    self.sched["every"][a.id] = now
                    due.append(a)
        eod = 15 * 60 + 20 <= minute < 15 * 60 + 29 and self.sched["eod"] != self.day
        if eod:
            self.sched["eod"] = self.day
            due += [a for a in self.agents if a.schedule == "eod"]
        due_ids = {a.id for a in due}
        bar_tick = any(a.schedule == "bar5" for a in due)
        manage = []
        for name, t in self._open_all():
            a = self.by_id.get(t.agent)
            if a is None:
                continue                                     # HEDGER trades are managed by the hedger
            if (eod and a.style in ("swing", "ml")) or (a.schedule == "every" and a.id in due_ids) \
                    or (a.id == "PAIRS_FUT" and bar_tick):
                manage.append((name, t))
        if not due and not manage:
            return
        ok, _why = self.trading_allowed()
        need_b5 = any(a.schedule == "bar5" for a in due)
        ctx = self._ctx(now, minute, need_b5)
        views = [self._trade_view(t, name) for name, t in manage]
        run_agents = [a for a in due if ok and a.id not in self.settings["agents_off"] and a.id not in self.paused
                      and self.gov.licence(a.id) != G.BENCHED]
        t0 = time.time()
        props, exits, errs = await asyncio.to_thread(self._scan, run_agents, views, ctx)
        if run_agents or errs:
            self.last_scan = {"ts": now, "agents": [a.id for a in run_agents], "ms": round(1000 * (time.time() - t0)),
                              "proposals": len(props), "errors": errs}
        for v, reason in exits:
            bk = self.books[v["book"]]
            t = bk.trades.get(v["id"])
            if t is None:
                continue
            t.plan = v["plan"]
            if reason:
                await self._close(t, reason)
            else:
                bk.save(t)
        if props:
            await self._consider(props, ctx)

    def _scan(self, agents: list[Agent], views: list[dict], ctx: ScanCtx) -> tuple[list[Proposal], list, list]:
        props, exits, errs = [], [], []
        for v in views:
            try:
                reason = self.by_id[v["agent"]].manage(v, ctx)
                exits.append((v, reason))
            except Exception as exc:
                errs.append(f"{v['agent']} manage: {type(exc).__name__}: {exc}"[:200])
        for a in agents:
            try:
                props += a.scan(ctx)
            except Exception as exc:
                log.exception("agent %s scan failed", a.id)
                errs.append(f"{a.id}: {type(exc).__name__}: {exc}"[:200])
        return props, exits, errs

    def _trade_view(self, t: Trade, book: str = "live") -> dict:
        return {"id": t.id, "book": book, "agent": t.agent, "sym": t.sym, "side": t.side, "structure": t.structure,
                "plan": json.loads(json.dumps(t.plan)),
                "legs": [{"key": lg.key, "inst": lg.inst, "qty": lg.qty, "avg": lg.avg, "mark": lg.mark} for lg in t.open_legs()]}

    def _ctx(self, now: float, minute: int, need_b5: bool) -> ScanCtx:
        b = self.board
        stocks, unds, idx = {}, {}, {}
        for u in b.derivs.values():
            futs = []
            for f in u.futs:
                r = b.by_key.get(f.key)
                if r is None:
                    continue
                ets = expiry_ts(f.expiry)
                futs.append({"key": f.key, "sym": f"{u.sym} {month_label(f.expiry)} FUT", "exp": f.expiry, "exp_ts": ets,
                             "lot": f.lot, "last": r.last, "ts": r.ts, "oi": r.oi, "poi": r.poi, "d": dict(r.d), "hi": r.hi,
                             "lo": r.lo, "dte_days": (ets - now) / 86400})
            unds[u.sym] = {"sym": u.sym, "kind": u.kind, "spot_key": u.spot_key, "lot": u.lot, "exch": u.exch, "futs": futs,
                           "expiries": self.optdesk.expiries(u)}
            r = b.by_key.get(u.spot_key)
            if r is None:
                continue
            snap = {"key": r.key, "sym": u.sym if u.kind == "S" else r.sym, "last": r.last, "op": r.op, "hi": r.hi, "lo": r.lo,
                    "pc": r.pc, "vol": r.vol, "atp": r.atp, "ts": r.ts, "ctx": dict(r.ctx or {}), "d": dict(r.d),
                    "chg": r.d.get("chg")}
            if u.kind == "S":
                sm = b.universe.stocks.get(u.spot_key)
                snap["ind"] = sm.industry if sm else ""
                if need_b5:
                    snap["b5"] = [list(x) for x in r.b5]
                stocks[r.key] = snap
            else:
                idx[r.key] = snap
        for k in (INDEX_KEY, VIX_KEY):
            r = b.by_key.get(k)
            if r is not None and k not in idx:
                idx[k] = {"key": k, "sym": r.sym, "last": r.last, "ts": r.ts, "chg": r.d.get("chg"), "pc": r.pc}
        held: dict[str, set] = {}
        for _name, t in self._open_all():
            s = held.setdefault(t.agent, set())
            s.add(t.sym)
            for lg in t.legs.values():
                s.add(lg.inst["und"])
        for wo in self.working.values():                     # a resting entry counts as held: no second order
            s = held.setdefault(wo.agent, set())
            s.add(wo.sym)
            s.add(wo.proposal.legs[0].inst["und"])
        self._read_signals(now)
        d = ist(now).date()
        return ScanCtx(now=now, minute=minute, today=d.toordinal(), today_t=day_t(d), session=True, stocks=stocks,
                       unds=unds, idx=idx, chains=dict(self.optdesk.chains), hist=self.hist, vol=self.vol,
                       regime=self._live_regime(), r=self.rate, held=held, traded_today=set(self.traded_today),
                       month_start=self.month_start, signals=self.signals, params={"q_stock": 0.01, "q_index": 0.012})

    def _read_signals(self, now: float, max_age: float = 600) -> None:
        """Re-read the Colab signals file at most every 10 minutes (also outside market hours, for the Models tab)."""
        if self.drive and now - self.sched["signals"] > max_age:
            self.sched["signals"] = now
            self.signals = read_signals(self.drive / "signals" / "signals_latest.json", now)

    def _live_regime(self) -> dict:
        g = dict(self.regime)
        v = self.board.by_key.get(VIX_KEY)
        if v is not None and v.last:
            g["vix"] = float(v.last)
        return g

    # ================================================================== decisions
    async def _consider(self, props: list[Proposal], ctx: ScanCtx) -> None:
        """Licence -> CIO size -> liquidity -> cost and P&L gate -> RL gate -> risk manager -> execution."""
        nav = self.book.nav()
        dd_scale = cio.drawdown_scale(nav, self.hwm)
        risk_mult = float(self.llm_dir.get("risk_multiplier", 1.0)) if self.llm_dir else 1.0
        llm_paused = set(self.llm_dir.get("pause_agents", [])) if self.llm_dir else set()
        t_now = ist(ctx.now)
        minute = t_now.hour * 60 + t_now.minute
        day_pnl_frac = (nav - self.day_start_nav) / self.day_start_nav if self.day_start_nav else 0.0
        open_by_agent: dict[str, int] = {}
        for _name, t in self._open_all():
            open_by_agent[t.agent] = open_by_agent.get(t.agent, 0) + 1
        for wo in self.working.values():
            open_by_agent[wo.agent] = open_by_agent.get(wo.agent, 0) + 1
        props.sort(key=lambda p: -p.priority)
        for p in props:
            a = self.by_id[p.agent]
            lic = self.gov.licence(p.agent)
            shadow = lic == G.SHADOW
            book = "shadow" if shadow else "live"
            arb = p.agent in G.ARBITRAGE
            rec = {"ts": ctx.now, "agent": p.agent, "sym": p.sym, "structure": p.structure, "dir": p.direction, "thesis": p.thesis,
                   "b": round(p.b, 3), "p_raw": p.p_raw, "lic": lic, "book": book,
                   "did": f"{int(ctx.now * 1000):x}-{next(self._did_seq):x}"}
            if self.ciodesk is not None:
                rec["_snap"] = self._proposal_snapshot(p)
            if lic == G.BENCHED:
                self._decide(rec, "rejected", "benched by the owner")
                continue
            if p.agent in llm_paused:
                self._decide(rec, "rejected", "paused by the LLM CIO for today")
                continue
            if open_by_agent.get(p.agent, 0) >= a.max_open:
                self._decide(rec, "rejected", f"agent already has {a.max_open} open trades")
                continue
            if any(self._stale(lg.inst, ctx.now) for lg in p.legs):
                self._decide(rec, "rejected", "a leg's price is stale")
                continue
            post = self.post.get(p.agent) or cio.agent_posterior([], (self.lab or {}).get("agents", {}).get(p.agent), p.b)
            p_meta = ml.score(self.card, a.family, p.direction, p.features, p.p_raw, p.b)
            prob = cio.blend_p(p.p_raw, post["p_post"], p_meta)
            b_use = p.b if not post.get("b_emp") else 0.5 * p.b + 0.5 * post["b_emp"]
            mult = self.mults.get(p.agent, 1.0)
            ev = post.get("edge") or cio.evidence_edge((self.lab or {}).get("agents", {}).get(p.agent), [])
            edge_claim = Q.expected_r(prob, b_use)
            if arb and p.plan.get("arb_edge_r") is not None:
                edge_r, basis = float(p.plan["arb_edge_r"]), "arbitrage: locked at entry after charges"
            elif p.agent in G.EXTERNAL_GATE:
                edge_r, basis = edge_claim, "its own out-of-sample-gated model probability"
            else:                                         # the evidence, not the agent's own payoff claim (review 2026-12-17)
                edge_r = float(ev["mean"])
                basis = (f"evidence: lab {ev['lab_n']} sessions at {ev['lab_mean']:+.2f}R, live {ev['live_n']} trades, "
                         f"shrunk to 0 with a {ev['kappa0']:.0f}-trade prior")
            rec.update({"p_post": round(post["p_post"], 4), "p_meta": None if p_meta is None else round(p_meta, 4), "p": round(prob, 4),
                        "b_used": round(b_use, 3), "mult": mult, "edge_r": round(edge_r, 3), "edge_claim": round(edge_claim, 3),
                        "edge_basis": basis})
            sz = self._size(p, lic, nav, prob, b_use, mult, dd_scale, risk_mult, post,
                            None if (arb or p.agent in G.EXTERNAL_GATE) else (edge_r, float(ev["var"])))
            if not shadow:
                cap = self._concentration_cap(p, nav)
                if cap is not None and cap < sz["n"]:
                    sz = {**sz, "n": max(cap, 0), "reason": sz["reason"] if cap >= 1 else
                          "no room left under the 25%-of-NAV limit for this stock"}
                    rec["capped"] = "concentration"
            liq = self._liq_cap(p)
            if liq is not None and liq < sz["n"]:
                sz = {**sz, "n": max(liq, 0), "reason": sz["reason"] if liq >= 1 else "the stock trades too little for one unit"}
                rec["capped"] = "liquidity"
            if sz["n"] < 1:
                self._decide(rec, "rejected", sz["reason"])
                continue
            alloc = self._cio_allocate(p, sz, nav, book)
            if alloc is not None:
                rec["alloc"] = alloc
                if alloc.get("enforced") and alloc.get("action") == "veto":
                    self.gov.note_reject("overlap")
                    self._decide(rec, "rejected", f"overlap allocator: {alloc.get('why')}")
                    continue
                if alloc.get("enforced") and alloc.get("action") == "trim" and alloc.get("scale"):
                    sz = {**sz, "n": max(1, int(sz["n"] * float(alloc["scale"])))}
                    rec["capped"] = "overlap"
            passive = len(p.legs) == 1 and p.structure in X.PASSIVE_STRUCTURES
            basket = p.sizing == "notional"
            day_r = self._agent_day_r(p.agent, book, ctx.now)
            halved = False
            while True:                                          # the gate may halve the size once (defensive mode)
                n = sz["n"]
                cost = self._est_cost(p, n, passive)
                notional = self._notional(p, n)
                # an arbitrage states its edge after its own charges but before market impact: take impact off here
                edge_use = edge_r - cost.get("impact_extra", 0.0) / (n * p.unit_risk) if arb and p.unit_risk > 0 else edge_r
                v = self.gov.gate(agent=p.agent, lic=lic, structure=p.structure, sym=p.sym, edge_r=edge_use, cost=cost["total"],
                                  risk_inr=n * p.unit_risk, notional=notional, minute=minute, nav=nav, day_pnl_frac=day_pnl_frac,
                                  agent_day_r=day_r, basket=basket)
                if v.ok and v.size_mult < 1.0 and n > 1 and not halved:
                    sz = {**sz, "n": max(1, int(n * v.size_mult))}
                    halved = True
                    continue
                break
            rec.update({"n": sz["n"], "kelly": None if sz.get("kelly") is None else round(sz["kelly"], 4),
                        "explore": lic != G.LIVE, "risk_inr": round(sz["n"] * p.unit_risk, 2), "cost": cost,
                        "cost_r": round(v.cost_r, 3) if math.isfinite(v.cost_r) else None,
                        "edge_net": round(v.edge_net, 3) if math.isfinite(v.edge_net) else None,
                        "hurdle": round(v.hurdle, 3), "mode": v.mode, "notional": round(notional, 0)})
            if not v.ok:
                self._decide(rec, "rejected", v.why)
                continue
            if not shadow and not arb:
                g = self._rl_gate(p, minute, v.cost_r)
                if g is not None:
                    rec["rl"] = g
                    if g["draw"] < 0:
                        self.gov.note_reject("rl gate")
                        self._decide(rec, "rejected", f"RL gate: in this context the learned net R is {g['mean']:+.2f} "
                                                      f"(sd {g['sd']:.2f}); this draw {g['draw']:+.2f} < 0")
                        continue
            if not shadow:
                ok, why = self._risk_check(p, sz["n"], nav)
                if not ok:
                    self._decide(rec, "rejected", why)
                    continue
            self.gov.record(p.agent, p.structure, notional, shadow, basket=basket)
            self._save_gov()
            open_by_agent[p.agent] = open_by_agent.get(p.agent, 0) + 1
            if passive:
                self._place_passive(p, sz, prob, rec, book, ctx.now, notional)
                continue
            t = await self._open(p, sz, prob, rec, book=book)
            if t is not None:
                self._decide(rec, "filled", f"{'shadow ' if shadow else ''}trade #{t.id} (marketable order)")
            else:
                self.gov.release(p.agent, p.structure, notional, shadow)
                self._save_gov()
                self._decide(rec, "rejected", "fill failed")

    # ------------------------------------------------------------------ sizing, costs, gates
    def _size(self, p: Proposal, lic: str, nav: float, prob: float, b_use: float, mult: float, dd_scale: float,
              risk_mult: float, post: dict, evidence: tuple[float, float] | None = None) -> dict:
        a = self.by_id[p.agent]
        small = lic != G.LIVE
        if p.sizing == "notional":
            budget = nav * REBAL_SHARE * min(mult, cio.MAX_MULT) * dd_scale * risk_mult / max(a.max_open, 1)
            if small:
                budget *= SMALL_REBAL
            n = int(budget // max(p.unit_notional, 1e-9))
            return {"n": n, "risk_frac": n * p.unit_risk / nav if nav else 0, "kelly": None,
                    "reason": "ok" if n >= 1 else "budget below one share"}
        if not small:
            return cio.size(nav, prob, b_use, p.unit_risk, mult, dd_scale, max(int(post["live_n"]), cio.EXPLORE_N), p.max_n,
                            risk_mult, float(post.get("p_edge") or 0.5),
                            edge=None if evidence is None else evidence[0], var_r=1.0 if evidence is None else evidence[1])
        if p.unit_risk <= 0:
            return {"n": 0, "risk_frac": 0.0, "kelly": None, "reason": "no defined risk"}
        budget = G.PROBATION_RISK * nav * min(1.0, dd_scale * risk_mult)
        n = int(budget // p.unit_risk)
        if n < 1 and (lic == G.SHADOW or p.unit_risk <= cio.MAX_RISK * nav):
            n = 1                                             # the smallest unit, when one unit stays inside the cap
        n = min(n, p.max_n)
        return {"n": n, "risk_frac": n * p.unit_risk / nav if nav else 0, "kelly": None,
                "reason": "ok" if n >= 1 else f"one unit risks Rs {p.unit_risk:,.0f}, above the {100 * cio.MAX_RISK:.2f}% cap"}

    def _liq_cap(self, p: Proposal) -> int | None:
        """Units allowed by the stock's traded volume (single-leg equity only; index and stock futures are deep)."""
        if len(p.legs) != 1 or p.legs[0].inst["kind"] != "EQ":
            return None
        lg = p.legs[0]
        r = self.board.by_key.get(lg.inst["key"])
        if p.structure == "EQ_MIS":
            vols = [float(b[5]) for b in (getattr(r, "b5", None) or [])][-12:]
            cap = X.liquidity_cap(lg.ref, intraday=True, bar_vols=vols)
        else:
            a = self.hist.daily.get(lg.inst["key"])
            adv = float(np.mean(a[-20:, 4] * a[-20:, 5])) if a is not None and len(a) >= 20 else None
            cap = X.liquidity_cap(lg.ref, intraday=False, adv_value=adv)
        return None if cap is None else cap // max(lg.units, 1)

    def _est_cost(self, p: Proposal, n: int, passive: bool) -> dict:
        legs = [(lg.inst, lg.side, lg.units * n, lg.ref) for lg in p.legs]
        stop = 0.5 if (p.plan.get("stop") is not None or p.plan.get("stop_r") is not None) else 0.0
        impact = [self._impact_bps(lg.inst, lg.units * n * lg.ref) for lg in p.legs]
        return G.round_trip_cost(legs, stop_share=stop, passive_entry=passive,
                                 target_share=0.3 if p.plan.get("target") is not None else 0.0, impact=impact)

    def _liq_stats(self, inst: dict) -> tuple[float | None, float | None]:
        """(20-day average traded value in rupees, daily volatility from 60 closes) of a stock leg's cash market, cached
        per IST day; (None, None) for index legs, options and names without history. Stock futures use the cash
        market's volume (a proxy: Dhan's daily history has no futures volume in the long export)."""
        if inst["kind"] not in ("EQ", "FUT") or inst.get("index") or inst["und"] in INDEX_UNDS:
            return None, None
        key = inst["key"] if inst["kind"] == "EQ" else (inst.get("spot_key") or "")
        ck = (self.day, key)
        if ck in self._liq_cache:
            return self._liq_cache[ck]
        a = self.hist.daily.get(key)
        adv = sig = None
        if a is not None and len(a) >= 20:
            v = a[-20:, 4] * a[-20:, 5]
            v = v[np.isfinite(v) & (v > 0)]
            adv = float(v.mean()) if len(v) >= 10 else None
            c = a[-61:, 4].astype(float)
            c = c[np.isfinite(c) & (c > 0)]
            if len(c) >= 21:
                sig = float(np.diff(np.log(c)).std(ddof=1))
        if len(self._liq_cache) > 4000:
            self._liq_cache.clear()
        self._liq_cache[ck] = (adv, sig)
        return adv, sig

    def _impact_bps(self, inst: dict, notional: float) -> float | None:
        adv, sig = self._liq_stats(inst)
        return X.impact_bps(notional, adv, sig)

    @staticmethod
    def _notional(p: Proposal, n: int) -> float:
        return sum(abs(lg.units * n * lg.ref) for lg in p.legs)

    def _agent_day_r(self, agent: str, book: str, now: float) -> float:
        """R the agent has made today in the book it trades (closed and open trades)."""
        bk = self.books[book]
        start = datetime.combine(ist(now).date(), datetime.min.time(), IST).timestamp()
        tot = sum(r["r"] or 0.0 for r in bk.closed_trades(limit=200, agent=agent, since=start) if r["opened"] >= start)
        tot += sum(t.net() / t.risk_inr for t in bk.open_trades() if t.agent == agent and t.opened >= start and t.risk_inr)
        return float(tot)

    def _rl_gate(self, p: Proposal, minute: int, cost_r: float) -> dict | None:
        m = self.rl_gate.get(p.agent)
        if m is None or not m.ready or not ((self.rl_report.get("gates") or {}).get(p.agent) or {}).get("acting"):
            return None                         # learning only: not validated out of sample
        x = rl.context(p.features, p.direction, minute if p.structure == "EQ_MIS" else None,
                       cost_r if math.isfinite(cost_r) else None, p.priority)
        mean, sd = m.mean_sd(x)
        return {"mean": round(mean, 3), "sd": round(sd, 3), "draw": round(m.sample(x, self._rng), 3), "n": round(m.n, 1)}

    # ------------------------------------------------------------------ execution: resting passive entries
    def _place_passive(self, p: Proposal, sz: dict, prob: float, rec: dict, book: str, now: float, notional: float) -> None:
        lg = p.legs[0]
        r = self.board.by_key.get(lg.inst["key"])
        ref = float(r.last) if r is not None and r.last else lg.ref
        limit = X.passive_limit(ref, lg.side)
        style = "intraday" if p.structure == "EQ_MIS" else "swing" if self.by_id[p.agent].schedule == "eod" else "default"
        oid = self.book.order_add(agent=p.agent, sym=p.sym, book=book, kind="entry passive", side=lg.side,
                                  qty=lg.units * sz["n"], decision_px=ref, limit_px=limit,
                                  note=f"rests {X.passive_window(style):.0f} s one tick inside the last price")
        self.working[oid] = X.WorkingOrder(oid, p.agent, p.sym, book, lg.side, sz["n"], lg.units * sz["n"], limit, ref, now,
                                           now + X.passive_window(style), p.unit_risk, p, sz, prob, rec, oid,
                                           notional=notional)
        self._save_working()
        self.traded_today.add((p.agent, p.sym))
        self._decide(rec, "working", f"passive {lg.side} limit {limit:,.2f} (last {ref:,.2f}); waits "
                                     f"{X.passive_window(style):.0f} s for the market to trade through it")

    def _redecide(self, rec: dict, status: str, why: str) -> None:
        rec["status"], rec["why"] = status, why
        rec["ts_done"] = self.wall()
        self._cio_note(rec)

    async def _work_orders(self, now: float, minute: int) -> None:
        """Fill a resting entry when the market trades through its limit; at timeout cross the spread only if the price
        has not run more than CHASE_R of the risk away, else cancel and record the miss."""
        if not self.working:
            return
        ok, why_not = self.trading_allowed()
        session = is_regular_open("IN", datetime.fromtimestamp(now, timezone.utc)) and not self.demo_closed()
        for oid, wo in list(self.working.items()):
            lg = wo.proposal.legs[0]
            r = self.board.by_key.get(lg.inst["key"])
            last = float(r.last) if r is not None and r.last and now - (r.ts or 0) < STALE_S else None
            if last is not None and (r.ts or 0) >= wo.placed:
                (wo.lows if wo.side == "buy" else wo.highs).append(last)
            bars = [b for b in (getattr(r, "m1", None) or []) if b[0] >= wo.placed] if r is not None else []
            lows = [float(b[3]) for b in bars] + wo.lows
            highs = [float(b[2]) for b in bars] + wo.highs
            late = wo.proposal.structure == "EQ_MIS" and minute > self.gov.cfg["last_intraday_entry"] + 10
            if not ok or not session or late:
                self._order_done(wo, "cancelled", None, f"cancelled: {why_not if not ok else 'session over' if not session else 'too late for intraday'}")
                continue
            if X.traded_through(wo.limit, wo.side, lows, highs, None):
                t = await self._open(wo.proposal, wo.sizing, wo.prob, wo.rec, book=wo.book,
                                     entry={"px": wo.limit, "kind": "entry passive", "order_id": oid})
                if t is not None:
                    self.working.pop(oid, None)
                    self._save_working()
                    self._redecide(wo.rec, "filled", f"{'shadow ' if wo.book == 'shadow' else ''}trade #{t.id}: passive limit "
                                                     f"{wo.limit:,.2f} filled after {now - wo.placed:.0f} s (no spread paid)")
                else:
                    self._order_done(wo, "cancelled", last, "fill failed")
                continue
            if now < wo.expires:
                continue
            if last is not None and wo.chase_ok(last):
                t = await self._open(wo.proposal, wo.sizing, wo.prob, wo.rec, book=wo.book,
                                     entry={"kind": "entry escalated", "order_id": oid})
                self.working.pop(oid, None)
                self._save_working()
                if t is not None:
                    self._redecide(wo.rec, "filled", f"{'shadow ' if wo.book == 'shadow' else ''}trade #{t.id}: passive order timed "
                                                     f"out, price within {X.CHASE_R}R of the decision: crossed the spread")
                else:
                    self._order_done(wo, "cancelled", last, "fill failed")
                continue
            self._order_done(wo, "missed", last, "timed out and the price ran away: not chased")

    def _save_working(self) -> None:
        self.book.kv_set("working_orders", {str(o.id): {"agent": o.agent, "structure": o.proposal.structure, "notional": o.notional,
                                                        "book": o.book, "day": self.gov.day} for o in self.working.values()})

    def _order_done(self, wo: X.WorkingOrder, status: str, last: float | None, why: str) -> None:
        self.working.pop(wo.id, None)
        self._save_working()
        move = X.shortfall_bps(wo.side, wo.decision, last) if last else None
        self.book.order_update(wo.id, status=status, is_bps=None if move is None else round(move, 2), note=why)
        self.gov.release(wo.agent, wo.proposal.structure, wo.notional, wo.book == "shadow")
        self._save_gov()
        self._redecide(wo.rec, status, why + (f" (moved {move:+.1f} bp from the decision price)" if move is not None else ""))

    def _concentration_cap(self, p: Proposal, nav: float) -> int | None:
        """Largest size that keeps every single-stock underlying under max_und_gross of NAV (cash-futures arbitrage exempt)."""
        if p.structure == "CARRY":
            return None
        per: dict[str, float] = {}
        for lg in p.legs:
            if lg.inst["kind"] in ("EQ", "FUT") and lg.inst["und"] not in INDEX_UNDS:
                per[lg.inst["und"]] = per.get(lg.inst["und"], 0.0) + abs(lg.units * lg.ref)
        if not per:
            return None
        by_und = self.exposure()["by_und"]
        return min(int((R.LIMITS["max_und_gross"] * nav - by_und.get(u, 0.0)) // v) for u, v in per.items() if v > 0)

    def _stale(self, inst: dict, now: float) -> bool:
        """No entry on a price the market did not show: stocks and futures need a board print under STALE_S; an option
        needs its own stream tick (< 60 s) or an option-chain quote (< 300 s). A Black-Scholes model value or an older
        chain is fine for marking an open leg, never for opening one (review 2026-12-17)."""
        if inst["kind"] in ("EQ", "FUT"):
            r = self.board.by_key.get(inst["key"])
            return r is None or not r.last or now - (r.ts or 0) > STALE_S
        return self._quote(inst, now)[3] not in ("stream", "chain")

    def _decide(self, rec: dict, status: str, why: str) -> None:
        rec["status"], rec["why"] = status, why
        self.decisions.append(rec)
        self._cio_note(rec)

    # ------------------------------------------------------------------ CIO desk hooks (research only: never raise)
    def _proposal_snapshot(self, p: Proposal) -> dict:
        """What the decision saw, for the CIO desk's counterfactual replay: legs with their quotes and the plan."""
        legs = []
        for lg in p.legs:
            i = lg.inst
            legs.append({"key": i["key"], "sym": i.get("sym"), "kind": i["kind"], "product": i["product"], "und": i["und"],
                         "spot_key": i.get("spot_key"), "side": lg.side, "units": lg.units, "ref": lg.ref, "bid": lg.bid,
                         "ask": lg.ask, "lot": i.get("lot"), "expiry": i.get("expiry"), "strike": i.get("strike"),
                         "spot": self.spot_of(i) if i.get("spot_key") else None})
        plan = {k: v for k, v in p.plan.items() if isinstance(v, (int, float, str, bool)) or v is None}
        return {"legs": legs, "plan": plan, "unit_risk": p.unit_risk, "b": p.b, "sizing": p.sizing,
                "unit_notional": p.unit_notional}

    def _cio_note(self, rec: dict) -> None:
        if self.ciodesk is not None:
            try:
                self.ciodesk.on_decision(rec)
            except Exception as exc:
                log.info("cio desk decision hook failed: %s", exc)

    def _cio_open(self, t: Trade, p: Proposal, rec: dict, book: str) -> None:
        if self.ciodesk is not None:
            try:
                self.ciodesk.on_open(t, p, rec, book)
            except Exception as exc:
                log.info("cio desk entry hook failed: %s", exc)

    def _cio_allocate(self, p: Proposal, sz: dict, nav: float, book: str) -> dict | None:
        if self.ciodesk is None:
            return None
        try:
            return self.ciodesk.allocate(p, sz, nav, book)
        except Exception as exc:
            log.info("cio desk allocator failed: %s", exc)
            return None

    def _risk_check(self, p: Proposal, n: int, nav: float) -> tuple[bool, str]:
        L = R.LIMITS
        if len(self.book.trades) >= L["max_open_trades"]:
            return False, f"fund already has {L['max_open_trades']} open trades"
        legs = [{"inst": lg.inst, "qty": (lg.units * n) * (1 if lg.side == "buy" else -1), "price": lg.ref} for lg in p.legs]
        m_new = self.trade_margin(legs=legs, plan=p.plan, structure=p.structure)
        debit = sum(x["qty"] * x["price"] for x in legs if x["inst"]["product"] in ("CNC", "OPT") and x["qty"] > 0)
        credit = -sum(x["qty"] * x["price"] for x in legs if x["inst"]["product"] == "OPT" and x["qty"] < 0)
        used = self.margin_used()
        free = nav - self.premium_assets() - used
        if m_new + max(debit - credit, 0.0) > free:
            return False, f"not enough free margin (needs Rs {m_new + debit:,.0f}, free Rs {free:,.0f})"
        if used + m_new + self.premium_assets() + debit > L["max_margin_use"] * nav:
            return False, f"margin use would exceed {100 * L['max_margin_use']:.0f}% of NAV"
        ex = self.exposure()
        add = sum(abs(x["qty"] * x["price"]) for x in legs if x["inst"]["kind"] in ("EQ", "FUT"))
        if ex["gross"] + add > L["max_gross"] * nav:
            return False, f"gross exposure would exceed {L['max_gross']:.0f}x NAV"
        for x in legs:
            u = x["inst"]["und"]
            if x["inst"]["kind"] in ("EQ", "FUT") and u not in INDEX_UNDS and p.structure != "CARRY":
                if ex["by_und"].get(u, 0.0) + abs(x["qty"] * x["price"]) > L["max_und_gross"] * nav:
                    return False, f"{u} would exceed {100 * L['max_und_gross']:.0f}% of NAV"
        var = ((self.risk_snap.get("var") or {}).get("hist") or {}).get("var99") or 0.0
        if var + n * p.unit_risk > L["var_limit"] * nav and p.structure not in ("CARRY", "PARITY"):
            return False, f"VaR {var:,.0f} + this trade's risk would exceed {100 * L['var_limit']:.0f}% of NAV"
        if p.structure == "IRON_CONDOR":
            vega = sum(g.get("vega_inr", 0.0) for g in (self.risk_snap.get("greeks") or {}).values())
            if vega < -L["max_short_vega"] * nav:
                return False, f"short vega already Rs {vega:,.0f} per vol point"
        return True, "ok"

    async def _open(self, p: Proposal, sz: dict, prob: float, rec: dict, book: str = "live",
                    entry: dict | None = None) -> Trade | None:
        """Fill the legs on paper. ``entry`` = {"px", "kind", "order_id"} for a resting order that filled at its limit
        (no slippage) or {"kind": "entry escalated", "order_id"} for one that crossed the spread at timeout."""
        bk = self.books[book]
        n = sz["n"]
        plan = dict(p.plan)
        max_loss = p.unit_risk * n if p.structure in ("IRON_CONDOR", "STRADDLE") else None
        feats = {k: v for k, v in p.features.items() if isinstance(v, (int, float, str, bool)) or v is None}
        feats["priority"] = round(float(p.priority), 4)
        pd = {k: rec.get(k) for k in ("p_raw", "p_post", "p_meta", "p", "b_used", "mult", "edge_r", "edge_claim", "edge_basis",
                                      "cost_r", "edge_net", "hurdle", "lic", "mode")}
        pd["rl"] = rec.get("rl")
        pd["cost_est"] = (rec.get("cost") or {}).get("total")
        t = bk.new_trade(p.agent, p.sym, p.structure, p.direction, p_win=round(prob, 4), kelly=sz.get("kelly"),
                         risk_inr=round(p.unit_risk * n, 2), max_loss=max_loss, thesis=p.thesis, plan=plan, features=feats, p=pd,
                         explore=rec.get("lic", G.LIVE) != G.LIVE)
        order = sorted(p.legs, key=lambda lg: 0 if lg.side == "buy" else 1)       # wings before the short strikes
        filled = []
        kind = (entry or {}).get("kind") or ("entry taker" if len(order) == 1 else "entry multi-leg")
        for lg in order:
            qty = lg.units * n
            ref, bid, ask = lg.ref, lg.bid, lg.ask
            live, b2, a2, src, _age = self._quote(lg.inst, self.wall())
            if p.plan.get("fill_at_quotes") and lg.inst["kind"] in ("CE", "PE") and bid and ask:
                src = "chain snapshot"                       # parity: the quotes the lock was computed on
            elif live is not None:
                ref = live
                bid, ask = (b2, a2) if src in ("chain",) else (bid, ask)
            if entry and entry.get("px") is not None:
                px, src = float(entry["px"]), "passive limit"
            else:
                px = fill_price(ref, lg.side, lg.inst["product"], bid, ask, impact_bps=self._impact_bps(lg.inst, qty * ref))
            try:
                bk.fill(t, lg.inst, lg.side, qty, px, ref, note=f"{kind} ({src})")
                filled.append(lg)
            except Exception as exc:
                log.warning("fill failed for %s: %s", lg.inst["key"], exc)
                break
            is_bps = round(X.shortfall_bps(lg.side, lg.ref, px), 2)
            if entry and entry.get("order_id") and len(order) == 1:
                self.book.order_update(entry["order_id"], kind=kind, status="filled", fill_px=px, trade_id=t.id, is_bps=is_bps,
                                       qty=qty)
            else:
                self.book.order_add(agent=p.agent, sym=lg.inst.get("sym", p.sym), book=book, kind=kind, side=lg.side, qty=qty,
                                    decision_px=lg.ref, status="filled", fill_px=px, trade_id=t.id, is_bps=is_bps, note=src)
        if len(filled) != len(order):
            if filled:
                await self._close(t, "entry aborted: a leg could not be filled")
            else:
                bk.cancel_empty(t, "no fill")
            return None
        if p.structure == "IRON_CONDOR":
            units = max(abs(lg.qty) for lg in t.legs.values())
            t.plan["credit_inr"] = -sum(lg.qty * lg.avg for lg in t.legs.values())
            t.plan["units"] = units
        if p.structure == "STRADDLE":
            t.plan["debit_inr"] = sum(lg.qty * lg.avg for lg in t.legs.values())
        if p.structure == "PARITY":                         # what the fills actually locked (quotes may have moved)
            fut = next((lg for lg in t.legs.values() if lg.inst["kind"] == "FUT"), None)
            put = next((lg for lg in t.legs.values() if lg.inst["kind"] == "PE"), None)
            call = next((lg for lg in t.legs.values() if lg.inst["kind"] == "CE"), None)
            if fut and put and call:
                T = max(expiry_ts(fut.inst["expiry"]) - self.wall(), 0.0) / YEAR_S
                k = put.inst["strike"]
                g = math.exp(self.rate * T)
                lock = ((call.avg - put.avg) * g + k - fut.avg) if t.side > 0 else ((put.avg - call.avg) * g + fut.avg - k)
                t.plan["locked_at_fill_inr"] = round(lock * abs(fut.qty) - t.charges(), 2)
        t.margin = self.trade_margin(t) if book == "live" else 0.0
        bk.save(t)
        self._cio_open(t, p, rec, book)
        self.traded_today.add((p.agent, p.sym))
        self._sync_opt_subs()
        legs_txt = ", ".join(f"{'BUY' if lg.qty > 0 else 'SELL'} {abs(lg.qty)} {lg.inst['sym']} @ {lg.avg:,.2f}" for lg in t.legs.values())
        lic = rec.get("lic", G.LIVE)
        if book == "shadow":
            self._event("shadow", f"SHADOW {p.agent}: {legs_txt}. No capital: recorded for its track record. {p.thesis}",
                        agent=p.agent, trade_id=t.id, book="shadow")
        else:
            self._event("entry", f"{p.agent} [{lic}]: {legs_txt}. P(win) {100 * prob:.0f}%, payoff {rec.get('b_used')}R, "
                                 f"risk Rs {t.risk_inr:,.0f}, est. costs {100 * (rec.get('cost_r') or 0):.0f}% of risk, "
                                 f"expected {rec.get('edge_net', 0):+.2f}R after costs. {p.thesis}", agent=p.agent, trade_id=t.id)
        return t

    # ================================================================== exits
    async def _exits(self, now: float, minute: int) -> None:
        today = ist(now).date().isoformat()
        for name, t in self._open_all():
            reason, stop_exit = self._exit_reason(t, now, minute, today)
            if not reason:
                reason = self._rl_exit(t, now, minute, today)
            if reason:
                limit = t.plan.get("target") if reason == "target" else None
                await self._close(t, reason, stop_exit, limit_px=limit)

    def _exit_cost(self, t: Trade) -> float:
        tot = 0.0
        for lg in t.open_legs():
            px = lg.mark or lg.avg
            side = "sell" if lg.qty > 0 else "buy"
            tot += breakdown(side, abs(lg.qty), px, PRODUCT_SEGMENT[lg.product])["total"]
            tot += abs(lg.qty) * px * slip_bps(lg.product) / 1e4
        return tot

    def _exit_policy(self, agent: str) -> dict | None:
        pol = ((self.lab or {}).get("exit_policies") or {}).get(agent)
        return pol if pol and pol.get("adopted") and pol.get("policy") else None

    def _rl_exit(self, t: Trade, now: float, minute: int, today: str) -> str | None:
        """The learned stopping policy (rl.py) for agents where it beat their own exits out of sample. It can only close
        a trade earlier than the agent's rules would: once per 5-minute bar intraday, once a day at 15:20 for swing."""
        pol = self._exit_policy(t.agent)
        if pol is None or t.structure not in SINGLE or len(t.open_legs()) != 1 or not t.risk_inr:
            return None
        lg = t.open_legs()[0]
        if lg.mark is None or now - lg.mark_ts >= STALE_S:
            return None
        if t.structure == "EQ_MIS":
            bars = int((now - t.opened) // 300)
            if bars < 1 or bars <= int(t.plan.get("rl_bar") or 0):
                return None
            t.plan["rl_bar"] = bars
        else:
            if minute < 15 * 60 + 20 or t.plan.get("rl_day") == today:
                return None
            t.plan["rl_day"] = today
            bars = max(1, int(np.busday_count(ist(t.opened).date(), ist(now).date())))
        cost = self._exit_cost(t)
        u = (t.net() - cost) / t.risk_inr
        mfe = max(t.mfe - cost / t.risk_inr, u)
        if rl.should_exit(pol["policy"], u, bars, float(pol.get("length") or 1.0), mfe):
            return f"RL exit policy: {u:+.2f}R after {bars} bar{'s' if bars != 1 else ''} (out-of-sample gain {pol.get('delta', 0):+.3f}R)"
        return None

    def _exit_reason(self, t: Trade, now: float, minute: int, today: str) -> tuple[str | None, bool]:
        plan = t.plan
        legs = t.open_legs()
        if not legs:
            return "flat", False
        if plan.get("eod") and minute >= 15 * 60 + 15:
            return "intraday square-off 15:15", False
        for lg in legs:
            exp = lg.inst.get("expiry")
            if exp and exp <= today:
                cut = plan.get("expiry_exit_min", 15 * 60)
                if t.structure == "CARRY":
                    cut = 14 * 60 + 45
                if minute >= cut or exp < today:
                    return ("expiry: closed before settlement" if lg.inst["kind"] in ("CE", "PE") else "expiry roll"), False
        if plan.get("time_exit") and now >= plan["time_exit"]:
            return "time", False
        fresh = all(lg.mark is not None and now - lg.mark_ts < STALE_S for lg in legs)
        if not fresh:
            return None, False
        if len(legs) == 1 and t.structure in SINGLE:
            mk, s = legs[0].mark, t.side
            if plan.get("stop") is not None and (mk - plan["stop"]) * s <= 0:
                return "stop", True
            # the target rests as a limit order: it fills at the target once the market trades a tick through it
            if plan.get("target") is not None and (mk - plan["target"]) * s >= X.TICK - 1e-9:
                return "target", False
        if plan.get("stop_r") is not None and t.risk_inr and t.net() <= plan["stop_r"] * t.risk_inr:
            return f"stop: loss reached {abs(plan['stop_r']):g}R", True
        g = t.gross()
        if t.structure == "IRON_CONDOR" and plan.get("credit_inr"):
            c = plan["credit_inr"]
            if g >= plan.get("take_frac", 0.5) * c:
                return f"take profit: {100 * g / c:.0f}% of the credit kept", False
            if g <= -plan.get("stop_mult", 1.5) * c:
                return "stop: loss 1.5x the credit", True
        if t.structure == "STRADDLE" and plan.get("debit_inr"):
            d = plan["debit_inr"]
            if g >= plan.get("take_gain", 0.4) * d:
                return "take profit +40%", False
            if g <= -plan.get("stop_loss", 0.4) * d:
                return "stop -40%", True
            exp = legs[0].inst.get("expiry")
            if exp and (expiry_ts(exp) - now) / 86400 <= plan.get("exit_dte", 3.0):
                return "time: 3 days to expiry", False
        return None, False

    async def _close(self, t: Trade, reason: str, stop_exit: bool = False, limit_px: float | None = None) -> None:
        """Close every open leg. Stops are marketable (extra stop slippage); a profit target fills at its limit price."""
        now = self.wall()
        book = self._book_of(t)
        bk = self.books[book]
        order = sorted(t.open_legs(), key=lambda lg: 0 if lg.qty < 0 else 1)      # buy back shorts before selling wings
        kind = "exit stop" if stop_exit else "exit target limit" if limit_px is not None else "exit market"
        for lg in order:
            ref, bid, ask, src, _age = self._quote(lg.inst, now)
            if ref is None:
                ref, src = lg.mark or lg.avg, "last mark"
            side = "sell" if lg.qty > 0 else "buy"
            if limit_px is not None and len(order) == 1:
                px, src = float(limit_px), "resting limit"
            else:
                px = fill_price(ref, side, lg.inst["product"], bid, ask, stop_exit=stop_exit,
                                impact_bps=self._impact_bps(lg.inst, abs(lg.qty) * ref))
            qty = abs(lg.qty)
            decision = lg.mark or ref
            try:
                bk.fill(t, lg.inst, side, qty, px, ref, note=f"exit: {reason} ({src})")
            except Exception as exc:
                log.warning("exit fill failed for %s: %s", lg.key, exc)
                return
            self.book.order_add(agent=t.agent, sym=lg.inst.get("sym", t.sym), book=book, kind=kind, side=side, qty=qty,
                                decision_px=decision, limit_px=limit_px, status="filled", fill_px=px, trade_id=t.id,
                                is_bps=round(X.shortfall_bps(side, decision, px), 2), note=reason[:80])
        bk.finish(t, reason)
        net = t.net()
        r = net / t.risk_inr if t.risk_inr else None
        self._sync_opt_subs()
        if stop_exit and book == "live" and t.structure in SINGLE:
            self.gov.record_stop(t.sym)
            self._save_gov()
        if book == "shadow":
            self._event("shadow", f"SHADOW {t.agent} closed {t.sym} ({reason}): net Rs {net:,.0f}"
                                  + (f" = {r:+.2f}R" if r is not None else "") + " (no capital)", agent=t.agent, trade_id=t.id,
                        net=net, book="shadow")
            return
        tags = f"{t.agent} {t.structure} {'long' if t.side > 0 else 'short'} {self.regime.get('label', '')} {reason}"
        self.book.journal_add(t.agent, t.sym, tags,
                              f"{t.agent} {'long' if t.side > 0 else 'short'} {t.sym} ({t.structure}) in a {self.regime.get('label', '?')} "
                              f"market, VIX {self.regime.get('vix') or 0:.1f}. Entry thesis: {t.thesis} Exit: {reason}. "
                              f"Gross Rs {t.gross():,.0f}, charges Rs {t.charges():,.0f}, net Rs {net:,.0f}"
                              + (f" ({r:+.2f}R)." if r is not None else "."), net)
        self._event("exit", f"{t.agent} closed {t.sym} ({reason}): gross Rs {t.gross():,.0f}, charges Rs {t.charges():,.0f}, "
                            f"net Rs {net:,.0f}" + (f" = {r:+.2f}R" if r is not None else ""), agent=t.agent, trade_id=t.id, net=net)

    async def _flatten(self, pred, reason: str, books: tuple[str, ...] = ("live",)) -> int:
        n = 0
        for name in books:
            for t in list(self.books[name].open_trades()):
                if pred(t):
                    await self._close(t, reason)
                    n += 1
        return n

    # ================================================================== hedging (Hull ch 3, 19)
    def _hedge_trade(self, kind: str, und: str) -> Trade | None:
        for t in self.book.open_trades():
            if t.agent == "HEDGER" and t.structure == kind and t.sym == und:
                return t
        return None

    def _near_fut_inst(self, sym: str, now: float) -> tuple[dict, float] | None:
        u = self.board.derivs.get(sym)
        if u is None:
            return None
        for f in u.futs:
            r = self.board.by_key.get(f.key)
            if r is not None and r.last and (expiry_ts(f.expiry) - now) / 86400 >= 1.0 and now - (r.ts or 0) < STALE_S:
                return ({"key": f.key, "sym": f"{sym} {month_label(f.expiry)} FUT", "kind": "FUT", "product": "FUT", "lot": f.lot,
                         "und": sym, "expiry": f.expiry, "index": u.kind == "I", "spot_key": u.spot_key}, float(r.last))
        return None

    async def _hedge_to(self, kind: str, und: str, lots_delta: int, why: str, now: float) -> None:
        if lots_delta == 0:
            return
        got = self._near_fut_inst(und, now)
        if got is None:
            return
        inst, px = got
        t = self._hedge_trade(kind, und)
        if t is None:
            t = self.book.new_trade("HEDGER", und, kind, 1 if lots_delta > 0 else -1, thesis=why,
                                    plan={"roll_exit": True}, p={})
        side = "buy" if lots_delta > 0 else "sell"
        qty = abs(lots_delta) * int(inst["lot"])
        fp = fill_price(px, side, "FUT")
        self.book.fill(t, inst, side, qty, fp, px, note=why)
        t.margin = self.trade_margin(t)
        self.book.save(t)
        if not t.open_legs():
            self.book.finish(t, "hedge no longer needed")
        self._event("hedge", f"HEDGER {side.upper()} {abs(lots_delta)} lot(s) {inst['sym']} @ {fp:,.2f}: {why}", agent="HEDGER",
                    trade_id=t.id)

    async def _hedge(self, now: float, minute: int) -> None:
        ok, _ = self.trading_allowed()
        if not ok and not self.halt["day_loss"]:
            return
        # 1) delta-hedge the options books per index underlying
        if self.settings.get("hedge_delta"):
            for und in ("NIFTY", "BANKNIFTY", "SENSEX", "FINNIFTY", "MIDCPNIFTY"):
                legs = [lg for t in self.book.open_trades() if t.structure not in NO_HEDGE for lg in t.open_legs()
                        if lg.inst["und"] == und and lg.inst["kind"] in ("CE", "PE")]     # parity carries its own future
                ht = self._hedge_trade("DELTA_HEDGE", und)
                hedge_units = sum(lg.qty for lg in ht.open_legs()) if ht else 0
                if not legs:
                    if hedge_units:
                        lot = int(next(iter(ht.open_legs())).inst["lot"])
                        await self._hedge_to("DELTA_HEDGE", und, -hedge_units // lot, "options book closed: unwind the hedge", now)
                    continue
                s = self.spot_of(legs[0].inst)
                if not s:
                    continue
                delta = 0.0
                for lg in legs:
                    iv = self.leg_iv.get(lg.key)
                    T = max(expiry_ts(lg.inst["expiry"]) - now, 0.0) / YEAR_S
                    g = Q.option_greeks(lg.inst["kind"], s, lg.inst["strike"], max(T, 1e-6), self.rate, self._q(lg.inst), iv) if iv else None
                    if g:
                        delta += g.delta * lg.qty
                lot = int(legs[0].inst["lot"])
                net = delta + hedge_units
                if abs(net) >= 0.6 * lot:
                    lots = -int(round(net / lot))
                    await self._hedge_to("DELTA_HEDGE", und, lots,
                                         f"options delta {delta:+.0f} units, hedge {hedge_units:+d}: band 0.6 lot (Hull 19.4)", now)
        # 2) beta-hedge the OVERNIGHT equity book with NIFTY futures. Intraday (MIS) positions are excluded: they are
        #    flat by 15:15, have their own stops, and swing by more than a futures lot within minutes, so hedging them
        #    churned the hedge (10 futures trades in 85 minutes on 2026-12-16, alternating buy and sell).
        mode = self.settings.get("hedge_beta")
        if mode != "auto":
            return
        nav = self.book.nav()
        beta_exp = 0.0
        for t in self.book.open_trades():
            if t.agent == "HEDGER" or t.structure in NO_HEDGE:
                continue
            for lg in t.open_legs():
                u = lg.inst["und"]
                if u in INDEX_UNDS or lg.inst.get("product") == "MIS":
                    continue
                if lg.inst["kind"] in ("EQ", "FUT"):
                    beta_exp += self.betas.get(u, 1.0) * lg.qty * (lg.mark or lg.avg)
        ht = self._hedge_trade("BETA_HEDGE", "NIFTY")
        hedge_val = sum(lg.qty * (lg.mark or lg.avg) for lg in ht.open_legs()) if ht else 0.0
        resid = beta_exp + hedge_val
        band = self.settings.get("beta_band", 0.30) * nav
        got = self._near_fut_inst("NIFTY", now)
        if got is None:
            return
        inst, px = got
        lot_val = px * int(inst["lot"])
        # Hysteresis: at most one adjustment per BETA_HEDGE_GAP_S unless the residual is beyond twice the band.
        if now - self._beta_hedge_ts < BETA_HEDGE_GAP_S and abs(resid) <= 2 * band:
            return
        if abs(resid) > band:
            lots = -int(round(resid / lot_val))
            if lots:
                self._beta_hedge_ts = now
            await self._hedge_to("BETA_HEDGE", "NIFTY", lots, f"overnight equity beta exposure Rs {beta_exp:,.0f} vs hedge "
                                                               f"Rs {hedge_val:,.0f}; band {100 * self.settings.get('beta_band', 0.3):.0f}% "
                                                               "of NAV (Hull 3.5)", now)
        elif ht and abs(beta_exp) < 0.5 * lot_val and abs(hedge_val) > 0:
            units = sum(lg.qty for lg in ht.open_legs())
            self._beta_hedge_ts = now
            await self._hedge_to("BETA_HEDGE", "NIFTY", -units // int(inst["lot"]), "overnight equity book small: unwind the beta hedge", now)

    # ================================================================== models and risk
    def _refresh_models(self) -> None:
        """GARCH / EWMA for the index underlyings, betas for the stocks, market regime. CPU: run in a thread."""
        vol = {}
        for sym in ("NIFTY", "BANKNIFTY", "FINNIFTY", "SENSEX"):
            u = self.board.derivs.get(sym)
            c = self.hist.closes(u.spot_key) if u else None
            if c is None or len(c) < 200:
                continue
            r = Q.log_returns(c[-1000:])
            fit = Q.garch11_fit(r)
            ew = Q.ewma_variance(r)
            vol[sym] = {"garch": fit, "ewma_vol": math.sqrt(ew * 252) if ew else None,
                        "rv20": float(np.std(r[-20:], ddof=1) * math.sqrt(252)) if len(r) > 21 else None}
        self.vol = vol
        nc = self.hist.closes(INDEX_KEY)
        betas = {}
        if nc is not None and len(nc) > 260:
            rm = np.diff(np.log(nc[-251:]))
            for u in self.board.derivs.values():
                c = self.hist.closes(u.spot_key)
                if c is None or len(c) < 260:
                    continue
                ri = np.diff(np.log(c[-251:]))
                if len(ri) == len(rm):
                    b = Q.beta_ols(ri, rm)
                    if b:
                        betas[u.sym] = round(Q.blume(b[0]), 3)
            s200 = float(np.mean(nc[-200:]))
            vix = self.hist.closes(VIX_KEY)
            self.regime = {"market_up": bool(nc[-1] > s200), "mkt_up": 1.0 if nc[-1] > s200 else 0.0,
                           "nifty_r20": float(100 * (nc[-1] / nc[-21] - 1)), "vix": float(vix[-1]) if vix is not None and len(vix) else None,
                           "label": f"{'up' if nc[-1] > s200 else 'down'}-{'high' if vix is not None and len(vix) and vix[-1] > 18 else 'low'}vol"}
        self.betas = betas

    def _risk_interval(self, session: bool) -> float:
        """Seconds between risk snapshots: 2 minutes in the session, hourly outside it, but 2 minutes while the last
        snapshot had open legs without a live spot (after a restart the board fills in within a minute or two)."""
        snap = self.risk_snap or {}
        if session or (snap.get("priced_legs") or 0) < (snap.get("book_legs") or 0):
            return 120.0
        return 3600.0

    async def _compute_risk(self, now: float) -> None:
        legs, spots = [], {}
        for lg in self.book.legs():
            s = self.spot_of(lg.inst)
            if not s:
                continue
            spots[lg.inst["und"]] = s
            inst = {**lg.inst}
            if inst.get("expiry"):
                inst["exp_ts"] = expiry_ts(inst["expiry"])
            iv = self.leg_iv.get(lg.key)
            if inst["kind"] in ("CE", "PE") and iv is None and lg.mark:
                T = max(inst["exp_ts"] - now, 0.0) / YEAR_S
                iv = implied_vol(lg.mark, s, inst["strike"], max(T, 1e-6), self.rate, self._q(inst), "C" if inst["kind"] == "CE" else "P")
                if iv:
                    self.leg_iv[lg.key] = iv
            legs.append({"inst": inst, "qty": lg.qty, "mark": lg.mark, "iv": iv,
                         "basis_ratio": (lg.mark / s) if inst["kind"] == "FUT" and lg.mark else 1.0})
        closes = {}
        for und in {x["inst"]["und"] for x in legs}:
            u = self.board.derivs.get(und)
            c = self.hist.closes(u.spot_key) if u else None
            if c is not None:
                closes[und] = c
        vix = self.hist.closes(VIX_KEY)
        nav = self.book.nav()
        n_book = len([lg for lg in self.book.legs() if lg.qty])
        q_of = lambda x: self._q(x["inst"])      # noqa: E731
        betas = {**self.betas, **{u: 1.0 for u in INDEX_UNDS}}

        def work():
            g = R.greeks(legs, spots, now, self.rate, q_of)
            v = R.portfolio_var(legs, spots, closes, vix, now, self.rate, q_of, nav)
            st = R.stress(legs, spots, betas, now, self.rate, q_of)
            extra = {"priced_legs": len(legs), "book_legs": n_book}
            try:
                if not legs:                                 # nothing priced (no live spots yet): N/A, never a zero P&L
                    raise LookupError("no leg has a live spot price")
                extra["replay"] = R.replay_episodes(legs, spots, betas, now, self.rate, q_of, own_moves=self._episode_moves(spots))
                extra["es_split"] = R.es_contributions(legs, spots, closes, now, self.rate, q_of)
            except LookupError:
                extra["replay"], extra["es_split"] = None, None
            except Exception as exc:                     # analytics must never stop the risk snapshot
                extra["review_error"] = f"{type(exc).__name__}: {exc}"[:200]
            if now - self._review_risk.get("ts", 0.0) > 600:
                try:
                    self._review_risk = {"ts": now, **self._risk_review(legs, closes)}
                except Exception as exc:
                    self._review_risk = {"ts": now, "error": f"{type(exc).__name__}: {exc}"[:200]}
            return g, v, st, extra
        g, v, st, extra = await asyncio.to_thread(work)
        self.risk_snap = {"ts": now, "greeks": g, "var": v, "stress": st, "spots": spots, **extra}

    # ================================================================== learning
    def _closed_both(self, limit: int = 20000) -> list[dict]:
        rows = [{**r, "book": "live"} for r in self.book.closed_trades(limit=limit)]
        rows += [{**r, "book": "shadow"} for r in self.shadow.closed_trades(limit=limit)]
        return sorted(rows, key=lambda r: r["closed"])

    def _learn_sync(self, rebuild_ml: bool = True) -> None:
        """Agent posteriors from live AND shadow trades (same fills and charges; shadow simply had no capital), the RL
        trade gates, the meta-label model and the retrieval index. CPU: called in a thread after the close."""
        closed = self._closed_both()
        by_agent: dict[str, list] = {}
        for r in closed:
            by_agent.setdefault(r["agent"], []).append(r)
        lab_agents = (self.lab or {}).get("agents", {})
        self.post = {a.id: cio.agent_posterior(by_agent.get(a.id, []), lab_agents.get(a.id), None) for a in self.agents}
        lab_by: dict[str, list] = {}
        for row in self.ml_rows:
            if row.get("agent") and row.get("r") is not None:
                lab_by.setdefault(row["agent"], []).append(row)
        gates, report = {}, {}
        for a in self.agents:
            trades = [{**r, "intraday": r["structure"] == "EQ_MIS"} for r in by_agent.get(a.id, [])]
            m = rl.fit_gate(lab_by.get(a.id, []), trades)
            gates[a.id] = m
            val = rl.validate_gate(lab_by.get(a.id, []) + [{**tr, "t": tr.get("opened") or 0} for tr in trades if tr.get("r") is not None])
            report[a.id] = {"n_eff": round(m.n, 1), "lab_rows": len(lab_by.get(a.id, [])), "trades": len(trades), "ready": m.ready,
                            "coef": m.coef(), "validation": val, "acting": bool(m.ready and rl.gate_validated(val, n_family=len(self.agents)))}
        self.rl_gate = gates
        self.rl_report = {"ts": self.wall(), "gates": report}
        self.book.kv_set("rl", self.rl_report)
        if rebuild_ml:
            rows = list(self.ml_rows)
            fam = {a.id: a.family for a in self.agents}
            for r in closed:
                if r["agent"] in fam:
                    rows.append({"t": r["opened"], "family": fam[r["agent"]], "side": r["side"], "features": r["features"],
                                 "p_raw": (r["p"] or {}).get("p_raw"), "b": (r["p"] or {}).get("b_used"), "win": (r["net"] or 0) > 0})
            self.card = ml.train(rows)
            self.book.kv_set("ml_card", self.card)
        self.rag = build_index([a.meta() for a in self.agents], self.book.journal(3000))

    async def _after_close(self, today: str, now: float) -> None:
        """Square anything intraday that is still open, record the day, relearn, review licences, write the daily memo."""
        await self._flatten(lambda t: t.structure == "EQ_MIS", "after-close square-off", books=("live", "shadow"))
        nav = self.book.nav()
        var = ((self.risk_snap.get("var") or {}).get("hist") or {})
        prev = self.book.kv_get("var_prev")
        if prev:
            self.book.risk_day(today, prev.get("var99"), prev.get("es975"), nav - self.day_start_nav, nav)
        self.book.kv_set("var_prev", {"var99": var.get("var99"), "es975": var.get("es975")})
        await asyncio.to_thread(self._learn_sync, True)
        await asyncio.to_thread(self._refresh_models)
        changes = self._review_licences(now)
        day_charges = self.book.charges_total - self.day_start_charges
        since = datetime.combine(date.fromisoformat(today), datetime.min.time(), IST).timestamp()
        closed = self.book.closed_trades(limit=500, since=since)
        sh = self.shadow.closed_trades(limit=500, since=since)
        best = max(closed, key=lambda r: r["net"] or 0, default=None)
        worst = min(closed, key=lambda r: r["net"] or 0, default=None)
        u = self.gov.used
        rej = ", ".join(f"{k} {v}" for k, v in sorted((u.get("rejects") or {}).items(), key=lambda kv: -kv[1])[:5])
        memo = (f"{today}: NAV Rs {nav:,.0f}; day P&L Rs {nav - self.day_start_nav:,.0f} net of Rs {day_charges:,.0f} charges; "
                f"{len(closed)} live trades closed ({sum(1 for r in closed if (r['net'] or 0) > 0)} winners), {u.get('trades', 0)} "
                f"opened of a budget of {self.gov.cfg['max_trades_day']}; turnover Rs {u.get('turnover', 0):,.0f}. "
                + (f"Best {best['agent']} {best['sym']} Rs {best['net']:,.0f}; worst {worst['agent']} {worst['sym']} Rs {worst['net']:,.0f}. "
                   if best and worst else "")
                + f"Shadow book: {len(sh)} trades, {sum(r['r'] or 0 for r in sh):+.1f}R. "
                + (f"Governor rejections: {rej}. " if rej else "")
                + (f"Licence changes: {'; '.join(changes)}. " if changes else "")
                + f"Open trades {len(self.book.trades)}, margin Rs {self.margin_used():,.0f}. "
                + (f"Meta-label model: {self.card.get('reason')}." if self.card else ""))
        memos = self.book.kv_get("memos") or []
        memos.append({"day": today, "kind": "auto", "text": memo})
        self.book.kv_set("memos", memos[-120:])
        self._event("memo", memo)
        if self.llm is not None and self.settings.get("llm") and self.llm.configured:
            try:
                res = await self.llm.review(today, set(self.by_id))
                if res.get("ok"):
                    d = res["directive"]
                    self.llm_dir = {**d, "for_day": self._next_weekday(today)}
                    self.book.kv_set("llm_directive", self.llm_dir)
                    memos.append({"day": today, "kind": "llm", "text": res["memo"], "directive": d})
                    self.book.kv_set("memos", memos[-120:])
                    self._event("memo", f"LLM CIO memo stored; risk multiplier {d['risk_multiplier']:.2f}, paused {d['pause_agents']}")
            except Exception as exc:
                log.exception("LLM CIO review failed")
                self.errors.append({"ts": now, "error": f"LLM CIO: {exc}"[:300]})
        if self.lab is None or now - self.lab.get("ran_at", 0) > 20 * 3600:
            await self.run_lab()

    @staticmethod
    def _next_weekday(day: str) -> str:
        d = date.fromisoformat(day)
        n = d.toordinal() + 1
        while date.fromordinal(n).weekday() >= 5:
            n += 1
        return date.fromordinal(n).isoformat()

    async def run_lab(self) -> dict:
        if self.lab_task is not None and not self.lab_task.done():
            return {"ok": False, "error": "the lab is already running"}
        if not self.hist.daily:
            return {"ok": False, "error": "history not loaded yet"}

        async def job() -> None:
            meta = {}
            fno = set()
            for u in self.board.derivs.values():
                if u.kind == "S":
                    sm = self.board.universe.stocks.get(u.spot_key)
                    meta[u.spot_key] = (u.sym, sm.industry if sm else "")
                    fno.add(u.sym)
            meta[INDEX_KEY] = ("NIFTY", "")
            meta[VIX_KEY] = ("INDIA VIX", "")
            fam = {a.id: a.family for a in self.agents}
            self._event("lab", "Backtest lab started")
            try:
                res = await asyncio.to_thread(run_lab, dict(self.hist.daily), dict(self.hist.intra), meta, fno, INDEX_KEY, VIX_KEY, fam)
            except Exception as exc:
                log.exception("lab failed")
                self._event("lab", f"Backtest lab failed: {exc}", level="warn")
                return
            try:
                self.ml_rows = res.pop("ml_rows")
                self.lab = res
                self.book.kv_set("lab", res)
                self.book.kv_set("lab_ml_rows", self.ml_rows[-60000:])
                await asyncio.to_thread(self._learn_sync, True)
                self._ensure_licences(self.wall())
            except Exception as exc:                    # never fail silently inside a background task
                log.exception("lab post-processing failed")
                self.errors.append({"ts": self.wall(), "error": f"lab: {type(exc).__name__}: {exc}"[:300]})
                self._event("lab", f"Backtest lab finished but learning from it failed: {exc}", level="warn")
                return
            n = sum(a.get("n", 0) for a in res["agents"].values())
            pols = res.get("exit_policies") or {}
            adopted = [k for k, v in pols.items() if v.get("adopted")]
            self._event("lab", f"Backtest lab done in {res['secs']}s: {n:,} replayed trades over {res['data']['stocks']} stocks; "
                               f"priors, RL gates and the meta-label model updated; RL exit policies tested for {len(pols)} agents, "
                               f"adopted for {len(adopted)}" + (f" ({', '.join(adopted)})" if adopted else " (none beat the agents' own exits out of sample)"))
        self.lab_task = asyncio.get_running_loop().create_task(job())
        return {"ok": True}

    # ================================================================== events
    def _event(self, kind: str, text: str, agent: str = "", **x) -> None:
        try:
            self.book.event(kind, text, agent, **x)
        except Exception:
            log.exception("event write failed")

    # ================================================================== views (API)
    def _pnl(self) -> dict:
        nav = self.book.nav()
        gross = self.book.gross_pnl()
        day_gross = (nav - self.day_start_nav) + (self.book.charges_total - self.day_start_charges)
        return {"nav": nav, "corpus": self.book.corpus, "cash": self.book.cash, "net": nav - self.book.corpus, "gross": gross,
                "charges": self.book.charges_total, "ret_pct": 100 * (nav / self.book.corpus - 1),
                "day_net": nav - self.day_start_nav, "day_gross": day_gross, "day_charges": self.book.charges_total - self.day_start_charges,
                "unrealized": self.book.unrealized(), "hwm": self.hwm, "dd_pct": 100 * (1 - nav / self.hwm) if self.hwm else 0.0}

    def state_view(self) -> dict:
        now = self.wall()
        nav = self.book.nav()
        used = self.margin_used()
        g = self.risk_snap.get("greeks") or {}
        tot = {k: sum(x.get(k, 0.0) for x in g.values()) for k in ("delta_inr", "gamma_inr", "vega_inr", "theta_inr")}
        ok, why = self.trading_allowed()
        return {"state": self.state, "ts": now, "session": is_regular_open("IN", datetime.fromtimestamp(now, timezone.utc)),
                "pnl": self._pnl(), "margin": {"used": used, "premium_assets": self.premium_assets(),
                                               "free": nav - self.premium_assets() - used, "use_pct": 100 * (used + self.premium_assets()) / nav if nav else 0},
                "exposure": self.exposure(), "greeks": tot, "var": (self.risk_snap.get("var") or {}).get("hist"),
                "trading": {"allowed": ok, "why": why, "halt": self.halt, "settings": self.settings},
                "open_trades": len(self.book.trades), "regime": self._live_regime(), "last_scan": self.last_scan,
                "llm": self.llm.status(self.settings.get("llm")) if self.llm else {"configured": False},
                "llm_directive": self.llm_dir, "history": self.hist.status(), "errors": list(self.errors)[-5:],
                "lab_ran_at": (self.lab or {}).get("ran_at"), "lab_running": bool(self.lab_task and not self.lab_task.done()),
                "agents_n": len(self.agents), "month_start": self.month_start,
                "governor": self._gov_summary(nav), "working": len(self.working),
                "shadow": {"open": len(self.shadow.trades), "net": self.shadow.nav() - self.shadow.corpus}}

    def _gov_summary(self, nav: float) -> dict:
        u, c = self.gov.used, self.gov.cfg
        frac = (nav - self.day_start_nav) / self.day_start_nav if self.day_start_nav else 0.0
        counts: dict[str, int] = {}
        for v in self.gov.lic.values():
            counts[v["lic"]] = counts.get(v["lic"], 0) + 1
        return {"mode": self.gov.mode(frac), "day_pnl_pct": round(100 * frac, 3), "trades": u.get("trades", 0),
                "max_trades": c["max_trades_day"], "intraday": u.get("intraday", 0), "max_intraday": c["max_intraday_day"],
                "turnover": round(u.get("turnover", 0.0), 0), "max_turnover": round(c["max_turnover_x"] * nav, 0),
                "hurdle_next_live": round(self.gov.hurdle(G.LIVE, self.gov.mode(frac)), 3), "licences": counts}

    def equity_view(self, days: int = 90) -> dict:
        since = self.wall() - days * 86400
        rows = self.book.nav_series(since=since)
        sh = self.shadow.nav_series(since=since)
        return {"points": [[int(r[0] * 1000), r[1], r[4]] for r in rows], "corpus": self.book.corpus,
                "shadow": [[int(r[0] * 1000), r[1]] for r in sh]}

    def agents_view(self) -> dict:
        out = []
        lab = (self.lab or {}).get("agents", {})
        closed = self.book.closed_trades(limit=20000)
        sclosed = self.shadow.closed_trades(limit=20000)
        opn = self.book.open_trades()
        sopn = self.shadow.open_trades()
        for a in self.agents:
            mine = [r for r in closed if r["agent"] == a.id]
            nets = [r["net"] or 0 for r in mine]
            rs = [r["r"] for r in mine if r["r"] is not None]
            post = self.post.get(a.id) or {}
            ls = lab.get(a.id) or {}
            op = [t for t in opn if t.agent == a.id]
            smine = [r for r in sclosed if r["agent"] == a.id]
            srs = [r["r"] for r in smine if r["r"] is not None]
            lic = self.gov.lic.get(a.id) or {"lic": G.SHADOW}
            status = "OFF" if a.id in self.settings["agents_off"] else "PAUSED" if a.id in self.paused else (
                "PAUSED (LLM)" if a.id in (self.llm_dir.get("pause_agents") or []) else "ACTIVE")
            out.append({**a.meta(), "status": status, "pause_reason": self.paused.get(a.id),
                        "licence": {k: v for k, v in lic.items() if k != "history"},
                        "shadow": {"n": len(smine), "net": sum(r["net"] or 0 for r in smine), "sum_r": float(sum(srs)) if srs else 0.0,
                                   "avg_r": float(np.mean(srs)) if srs else None,
                                   "open": sum(1 for t in sopn if t.agent == a.id)},
                        "live": {"n": len(mine), "wins": sum(1 for x in nets if x > 0), "net": sum(nets),
                                 "gross": sum(r["gross"] or 0 for r in mine), "charges": sum(r["charges"] or 0 for r in mine),
                                 "avg_r": float(np.mean(rs)) if rs else None, "open": len(op),
                                 "open_net": sum(t.net() for t in op), "explore": sum(1 for r in mine if r["explore"])},
                        "post": {k: (round(v, 4) if isinstance(v, float) else v) for k, v in post.items() if not k.startswith("_")},
                        "mult": self.mults.get(a.id), "lab": {k: v for k, v in ls.items() if k not in ("rs", "equity")},
                        "lab_equity": ls.get("equity", [])[-120:]})
        hed = [r for r in closed if r["agent"] == "HEDGER"]
        return {"agents": out, "hedger": {"n": len(hed), "net": sum(r["net"] or 0 for r in hed),
                                          "open": [self._trade_out(t) for t in opn if t.agent == "HEDGER"]}}

    # ------------------------------------------------------------------ v2 views: governor, execution, RL, shadow
    def governor_view(self) -> dict:
        now = self.wall()
        nav = self.book.nav()
        lab = (self.lab or {}).get("agents", {})
        rows = []
        for a in self.agents:
            cur = self.gov.lic.get(a.id) or {"lic": G.SHADOW, "since": 0.0, "why": "", "history": []}
            since = float(cur.get("since") or 0.0)
            live_rs = self._rs_since(self.book, a.id, since)
            shadow_rs = self._rs_since(self.shadow, a.id, since)
            rs = shadow_rs if cur["lic"] == G.SHADOW else live_rs
            post = G.A.posterior(rs) if rs else None
            ls = lab.get(a.id) or {}
            need = (G.SHADOW_N_STRONG if (ls.get("t") or 0) <= G.STRONG_NEG_T else G.SHADOW_N) if cur["lic"] == G.SHADOW else \
                G.LIVE_N if cur["lic"] == G.PROBATION else None
            rows.append({"id": a.id, "name": a.name, "style": a.style, "lic": cur["lic"], "since": since, "why": cur.get("why", ""),
                         "history": cur.get("history", [])[-6:], "n": len(rs), "need": need,
                         "sum_r": round(float(sum(rs)), 3) if rs else 0.0,
                         "mean_r": None if post is None else round(post.mean, 4),
                         "p_edge": None if post is None else round(post.p_positive, 4),
                         "today": self.gov.used.get("by_agent", {}).get(a.id, 0),
                         "today_shadow": self.gov.used.get("shadow_by_agent", {}).get(a.id, 0),
                         "lab_verdict": ls.get("verdict"), "lab_avg_r": ls.get("avg_r"), "lab_t": ls.get("t")})
        dec = list(self.decisions)
        today0 = datetime.combine(ist(now).date(), datetime.min.time(), IST).timestamp()
        td = [d for d in dec if d["ts"] >= today0]
        return {"summary": self._gov_summary(nav), "cfg": self.gov.cfg, "bounds": G.BOUNDS, "defaults": G.DEFAULTS,
                "used": self.gov.used, "agents": rows,
                "decisions_today": {"total": len(td), "filled": sum(1 for d in td if d.get("status") == "filled"),
                                    "working": sum(1 for d in td if d.get("status") == "working"),
                                    "rejected": sum(1 for d in td if d.get("status") == "rejected"),
                                    "missed": sum(1 for d in td if d.get("status") == "missed")},
                "rules": {"probation_risk": G.PROBATION_RISK, "max_risk": cio.MAX_RISK, "promote_p": G.PROMOTE_P,
                          "promote_mean": G.PROMOTE_MEAN, "shadow_n": G.SHADOW_N, "shadow_n_strong": G.SHADOW_N_STRONG,
                          "live_n": G.LIVE_N, "demote_p": G.DEMOTE_P, "live_kill_p": G.LIVE_KILL_P, "demote_n": G.DEMOTE_N,
                          "alpha_probation": G.FAMILY_ALPHA_PROBATION, "alpha_live": G.FAMILY_ALPHA_LIVE, "family": len(self.agents),
                          "loss_r": G.LOSS_R_LIMIT, "dd_r": G.DD_R_LIMIT}}

    def execution_view(self, days: int = 30) -> dict:
        now = self.wall()
        since = now - days * 86400
        rows = self.book.orders(limit=20000, since=since)
        today0 = datetime.combine(ist(now).date(), datetime.min.time(), IST).timestamp()
        by_day: dict[str, dict] = {}
        for name, bk in self.books.items():
            for f in bk.fills(limit=20000):
                if f["ts"] < since:
                    continue
                d = ist(f["ts"]).date().isoformat()
                x = by_day.setdefault(d, {"day": d, "fills": 0, "notional": 0.0, "charges": 0.0, "shadow_fills": 0})
                if name == "shadow":
                    x["shadow_fills"] += 1
                    continue
                x["fills"] += 1
                x["notional"] += f["qty"] * f["price"]
                x["charges"] += f["charges"] or 0.0
        live = [r for r in rows if r["book"] == "live"]
        closed = self.book.closed_trades(limit=20000, since=since)
        gross = sum(r["gross"] or 0 for r in closed)
        charges = sum(r["charges"] or 0 for r in closed)
        work = [{"id": w.id, "agent": w.agent, "sym": w.sym, "book": w.book, "side": w.side, "qty": w.qty, "limit": w.limit,
                 "decision": w.decision, "age_s": round(now - w.placed, 1), "expires_in_s": round(w.expires - now, 1)}
                for w in self.working.values()]
        return {"all": X.summarize_orders(live), "today": X.summarize_orders([r for r in live if r["ts"] >= today0]),
                "shadow": X.summarize_orders([r for r in rows if r["book"] == "shadow"]),
                "days": sorted(by_day.values(), key=lambda x: x["day"])[-days:], "working": work,
                "orders": rows[:300], "closed_gross": gross, "closed_charges": charges,
                "charges_share_of_gross": (charges / abs(gross)) if gross else None,
                "rules": {"passive_s": X.PASSIVE_S, "chase_r": X.CHASE_R, "pct_bar_vol": X.PCT_BAR_VOL, "pct_adv": X.PCT_ADV,
                          "tick": X.TICK}}

    def rl_view(self) -> dict:
        pols = (self.lab or {}).get("exit_policies") or {}
        return {"gates": (self.rl_report or {}).get("gates", {}), "gates_ts": (self.rl_report or {}).get("ts"),
                "ctx_names": list(rl.CTX_NAMES), "ready_n": rl.READY_N, "lab_weight": rl.LAB_W,
                "exit_policies": {k: {kk: vv for kk, vv in v.items() if kk != "policy"} | {"states": len(v.get("policy") or [])}
                                  for k, v in pols.items()},
                "adopt": {"delta": rl.ADOPT_DELTA, "t": rl.family_t(rl.ADOPT_T, len(LIBRARY)), "n": rl.ADOPT_N}, "gate_t": rl.family_t(rl.GATE_T, len(self.agents)), "lab_ran_at": (self.lab or {}).get("ran_at")}

    def shadow_view(self) -> dict:
        sh = self.shadow
        closed = sh.closed_trades(limit=2000)
        by: dict[str, dict] = {}
        for r in closed:
            x = by.setdefault(r["agent"], {"agent": r["agent"], "n": 0, "wins": 0, "net": 0.0, "sum_r": 0.0})
            x["n"] += 1
            x["wins"] += 1 if (r["net"] or 0) > 0 else 0
            x["net"] += r["net"] or 0.0
            x["sum_r"] += r["r"] or 0.0
        return {"nav": sh.nav(), "corpus": sh.corpus, "net": sh.nav() - sh.corpus, "charges": sh.charges_total,
                "open": [self._trade_out(t, "shadow") for t in sorted(sh.open_trades(), key=lambda x: -x.opened)],
                "closed": closed[:300], "by_agent": sorted(by.values(), key=lambda x: -x["sum_r"]),
                "note": "Shadow trades use the same signals, fills and charges as live trades but no capital: they are the "
                        "track record an agent must build before it may risk the fund's money."}

    def _trade_out(self, t: Trade, book: str = "live") -> dict:
        now = self.wall()
        legs = []
        for lg in t.legs.values():
            legs.append({"key": lg.key, "sym": lg.inst.get("sym"), "kind": lg.inst["kind"], "product": lg.product, "qty": lg.qty,
                         "avg": lg.avg, "mark": lg.mark, "src": lg.mark_src, "age": round(now - lg.mark_ts, 1) if lg.mark_ts else None,
                         "unreal": lg.unrealized(), "realized": lg.realized, "charges": lg.charges, "iv": self.leg_iv.get(lg.key),
                         "lot": lg.inst.get("lot"), "expiry": lg.inst.get("expiry")})
        return {"id": t.id, "book": book, "agent": t.agent, "sym": t.sym, "structure": t.structure, "side": t.side, "opened": t.opened,
                "p_win": t.p_win, "kelly": t.kelly, "risk_inr": t.risk_inr, "max_loss": t.max_loss, "margin": self.trade_margin(t),
                "thesis": t.thesis, "plan": t.plan, "p": t.p, "gross": t.gross(), "charges": t.charges(), "net": t.net(),
                "r": t.net() / t.risk_inr if t.risk_inr else None, "mfe": t.mfe, "mae": t.mae, "explore": t.explore, "legs": legs}

    def positions_view(self) -> dict:
        return {"trades": [self._trade_out(t) for t in sorted(self.book.open_trades(), key=lambda x: -x.opened)]}

    def blotter_view(self, limit: int = 400) -> dict:
        return {"fills": self.book.fills(limit), "closed": self.book.closed_trades(limit=limit)}

    def decisions_view(self) -> dict:
        return {"decisions": [{k: v for k, v in d.items() if not k.startswith("_")} for d in list(self.decisions)[-300:][::-1]]}

    def risk_view(self) -> dict:
        nav = self.book.nav()
        hedge = []
        nc = self.hist.closes(INDEX_KEY)
        bk = self.board.derivs.get("BANKNIFTY")
        bc = self.hist.closes(bk.spot_key) if bk else None
        book_ret = self._book_returns()
        if book_ret is not None and nc is not None:
            for name, c in (("NIFTY", nc), ("BANKNIFTY", bc)):
                if c is None or len(c) < len(book_ret) + 1:
                    continue
                rf = np.diff(c[-(len(book_ret) + 1):]) / c[-(len(book_ret) + 1):-1]
                mv = Q.min_variance_hedge(book_ret, rf)
                if mv:
                    hedge.append({"hedge": f"{name} futures", **mv})
        vol = {}
        for sym, v in self.vol.items():
            f = v.get("garch") or {}
            ch = None
            u = self.board.derivs.get(sym)
            if u:
                fr = self.optdesk.front(u)
                ch = self.optdesk.chains.get((sym, fr)) if fr else None
            vol[sym] = {"garch": {k: f.get(k) for k in ("alpha", "beta", "persistence", "vol_long_run", "vol_next")} if f else None,
                        "garch_10d": Q.garch_term_vol(f, 10) if f else None, "ewma_vol": v.get("ewma_vol"), "rv20": v.get("rv20"),
                        "atm_iv": (ch or {}).get("sum", {}).get("atm_iv") if ch else None}
        return {"limits": R.LIMITS, "nav": nav, "risk": {k: v for k, v in self.risk_snap.items() if k != "spots"},
                "margin_used": self.margin_used(), "exposure": self.exposure(), "betas_n": len(self.betas),
                "min_var_hedge": hedge, "vol": vol, "var_backtest": R.var_backtest(self.book.risk_days()),
                "settings": self.settings, "review": {k: v for k, v in self._review_risk.items()}}

    def _book_returns(self) -> np.ndarray | None:
        """Daily returns of the current stock book (equity + stock futures), weights by today's rupee exposure."""
        w: dict[str, float] = {}
        for lg in self.book.legs():
            if lg.inst["kind"] in ("EQ", "FUT") and lg.inst["und"] not in INDEX_UNDS:
                w[lg.inst["und"]] = w.get(lg.inst["und"], 0.0) + lg.qty * (lg.mark or lg.avg)
        if not w:
            return None
        series = []
        for und, val in w.items():
            u = self.board.derivs.get(und)
            c = self.hist.closes(u.spot_key) if u else None
            if c is None or len(c) < 121:
                return None
            series.append(val * np.diff(c[-121:]) / c[-121:-1])
        tot = sum(abs(v) for v in w.values())
        return np.sum(series, axis=0) / tot if tot else None

    def _episode_moves(self, spots: dict) -> dict[str, dict[str, float]]:
        """Each held stock's own close-to-close move over each replay window, where the history store covers it."""
        out: dict[str, dict[str, float]] = {}
        for name, a, b, _m in R.EPISODES:
            ta = datetime.fromisoformat(a).replace(tzinfo=timezone.utc).timestamp()
            tb = datetime.fromisoformat(b).replace(tzinfo=timezone.utc).timestamp()
            for und in spots:
                if und in INDEX_UNDS:
                    continue
                u = self.board.derivs.get(und)
                arr = self.hist.daily.get(u.spot_key) if u else None
                if arr is None or not len(arr) or arr[0, 0] > ta:
                    continue
                i, j = np.searchsorted(arr[:, 0], ta), np.searchsorted(arr[:, 0], tb, side="right") - 1
                if 0 <= i < len(arr) and i < j and abs(arr[i, 0] - ta) < 5 * 86400 and arr[i, 4] > 0:
                    out.setdefault(name, {})[und] = float(arr[j, 4] / arr[i, 4] - 1)
        return out

    def _risk_review(self, legs: list[dict], closes: dict) -> dict:
        """Slower risk analytics (review 2026-12-18), recomputed every 10 minutes off the event loop."""
        out: dict = {}
        vols = {}
        for name, key in (("NIFTY", INDEX_KEY), ("BANKNIFTY", getattr(self.board.derivs.get("BANKNIFTY"), "spot_key", None))):
            a = self.hist.daily.get(key) if key else None
            if a is not None and len(a) > 60:
                vols[name] = VE.ohlc_vols(a)
        out["ohlc_vol"] = vols
        liq, extra = [], 0.0
        for lg in self.book.legs():
            if lg.inst["kind"] not in ("EQ", "FUT") or lg.inst["und"] in INDEX_UNDS or not lg.qty:
                continue
            notional = abs(lg.qty * (lg.mark or lg.avg))
            adv, sig = self._liq_stats(lg.inst)
            imp = X.impact_bps(notional, adv, sig)
            d2l = X.days_to_liquidate(notional, adv)
            extra += notional * (imp or 0.0) / 1e4
            liq.append({"sym": lg.inst.get("sym", lg.key), "notional": round(notional), "adv": None if adv is None else round(adv),
                        "days_to_liquidate": None if d2l is None else round(d2l, 3), "impact_bps": None if imp is None else round(imp, 1)})
        out["liquidity"] = {"rows": sorted(liq, key=lambda x: -(x["days_to_liquidate"] or 0))[:40], "lvar_extra_inr": round(extra, 0),
                            "participation": X.LIQ_PARTICIPATION, "impact_y": X.IMPACT_Y}
        unds = sorted({x["inst"]["und"] for x in legs if x["inst"]["und"] not in INDEX_UNDS and x["inst"]["und"] in closes})
        if len(unds) >= 2:
            m, _have = R.returns_matrix(closes, unds)
            out["correlation"] = R.correlation_eigen(m[-120:]) if len(m) else None
        br = self._book_returns()
        out["book_var_cf"] = PF.cornish_fisher_var(br, 0.99) if br is not None else None
        days = [d for d in self.book.risk_days() if d[1] is not None and d[3] is not None]
        out["christoffersen"] = R.christoffersen([-d[3] > d[1] for d in days], 0.99) if days else None
        try:
            dq = R.data_quality(dict(self.hist.daily), index_key=INDEX_KEY)
            out["data_quality"] = {"totals": dq.get("totals"), "flagged": (dq.get("flagged") or [])[:25]}
        except Exception as exc:
            out["data_quality"] = {"error": f"{type(exc).__name__}: {exc}"[:200]}
        return out

    def _daily_nav(self, bk: Book) -> list[tuple[str, float]]:
        """Last recorded NAV of each IST day."""
        last: dict[str, float] = {}
        for row in bk.nav_series():
            if row[6]:
                last[row[6]] = float(row[1])
        return sorted(last.items())

    def evidence_view(self) -> dict:
        """The statistics behind every licence, the fund's tear sheet and the ledger check (review 2026-12-18)."""
        now = self.wall()
        if self._evidence_cache.get("ts", 0) > now - 30:
            return self._evidence_cache["data"]
        fam = len(self.agents)
        rows = []
        for a in self.agents:
            cur = self.gov.lic.get(a.id) or {"lic": G.SHADOW, "since": 0.0}
            lic = cur.get("lic", G.SHADOW)
            since = float(cur.get("since") or 0.0)
            bk = self.shadow if lic == G.SHADOW else self.book
            rs, ss = self._record_since(bk, a.id, since)
            nxt = {G.SHADOW: (G.PROBATION, G.FAMILY_ALPHA_PROBATION, G.PROMOTE_MEAN), G.PROBATION: (G.LIVE, G.FAMILY_ALPHA_LIVE, 1e-9)}.get(lic)
            up = E.record_pass(rs, ss, nxt[1] / fam, min_mean=nxt[2]) if nxt and rs else None
            down = E.record_fail(rs, ss, G.FAMILY_ALPHA_LIVE / fam) if lic in (G.PROBATION, G.LIVE) and rs else None
            mean, sd = (float(np.mean(rs)), float(np.std(rs, ddof=1))) if len(rs) > 1 else (None, None)
            sr, sk, ku, n = E.moments(rs) if len(rs) > 2 else (None, None, None, len(rs))
            cs = E.cusum_down(rs, mu0=G.PROMOTE_MEAN, k=G.CUSUM_K, h=G.CUSUM_H) if len(rs) > 2 else None
            fin = lambda x: None if x is None or not math.isfinite(x) else round(float(x), 4)      # noqa: E731
            rows.append({"id": a.id, "name": a.name, "lic": lic, "basis": G.licence_basis(cur), "since": since, "book": "shadow" if bk is self.shadow else "live",
                         "n": len(rs), "sessions": len(set(ss)), "sum_r": round(float(sum(rs)), 3) if rs else 0.0, "mean_r": fin(mean), "sd_r": fin(sd),
                         "next": nxt[0] if nxt else None,
                         "promote_need": fin(up["need"]) if up else None, "promote_need_s": fin(up.get("need_s")) if up else None,
                         "promote_sum": fin(up["sum"]) if up else None, "promote_sum_s": fin(up.get("sum_s")) if up else None,
                         "promote_pass": bool(up and up["pass"]),
                         "kill_need": fin(down["need"]) if down else None, "kill_sum": fin(down["sum"]) if down else None,
                         "kill": bool(down and down["fail"]),
                         "psr": fin(E.psr(sr, n, sk, ku)) if sr is not None else None,
                         "min_trl": fin(PF.min_track_record(rs)) if len(rs) > 2 else None,
                         "cusum": None if cs is None else {"s": fin(cs["s"]), "limit": fin(cs["limit"]), "alarm": bool(cs["alarm"])}})
        daily = self._daily_nav(self.book)
        tear = None
        if len(daily) >= 3:
            navs = np.array([x[1] for x in daily])
            r = navs[1:] / navs[:-1] - 1
            nc = self.hist.daily.get(INDEX_KEY)
            bench = None
            if nc is not None and len(nc):
                by_day = {datetime.fromtimestamp(t, timezone.utc).date().isoformat(): c for t, c in zip(nc[:, 0], nc[:, 4])}
                px = [by_day.get(d) for d, _ in daily]
                if all(x is not None for x in px):
                    px = np.array(px, float)
                    bench = px[1:] / px[:-1] - 1
            tear = PF.tearsheet(r, bench, equity=navs)
        rec = self.reconcile_books()
        data = {"ts": now, "family": fam, "alpha_probation": G.FAMILY_ALPHA_PROBATION, "alpha_live": G.FAMILY_ALPHA_LIVE,
                "agents": rows, "fund": {"days": len(daily), "first": daily[0][0] if daily else None, "tear": tear,
                                          "note": "daily NAV returns vs NIFTY; most statistics need 20+ sessions"},
                "ledger": {"live": {k: v for k, v in rec.get("live", {}).items() if k != "breaks"},
                           "shadow": {k: v for k, v in rec.get("shadow", {}).items() if k != "breaks"},
                           "breaks": (rec.get("live", {}).get("breaks") or [])[:10],
                           "seals": (self.book.kv_get("ledger_seals") or [])[-10:]},
                "rl": {"gate_t": rl.family_t(rl.GATE_T, fam), "exit_t": rl.family_t(rl.ADOPT_T, len(LIBRARY))}}
        self._evidence_cache = {"ts": now, "data": data}
        return data

    def lab_view(self) -> dict:
        lab = self.lab or {}
        return {"ran_at": lab.get("ran_at"), "secs": lab.get("secs"), "data": lab.get("data"), "caveats": lab.get("caveats"),
                "agents": {k: {kk: vv for kk, vv in v.items() if kk != "rs"} for k, v in (lab.get("agents") or {}).items()},
                "running": bool(self.lab_task and not self.lab_task.done()), "history": self.hist.status()}

    def models_view(self) -> dict:
        self._read_signals(self.wall())
        card = {k: v for k, v in (self.card or {}).items() if k != "w"}
        sg = self.signals
        return {"meta_label": card, "lab_rows": len(self.ml_rows),
                "vol_models": {s: {k: (v.get("garch") or {}).get(k) for k in ("alpha", "beta", "vol_next", "vol_long_run", "n")}
                               for s, v in self.vol.items()},
                "colab": {"drive_dir": str(self.drive) if self.drive else None, "drive_ok": bool(self.drive and self.drive.exists()),
                          "signals": None if not sg else {k: v for k, v in sg.items() if k != "signals"} | {"n": len(sg["signals"])},
                          "exported": self.book.kv_get("colab_export"), "long_export": self.long_state},
                "llm": self.llm.status(self.settings.get("llm")) if self.llm else {"configured": False},
                "posteriors": {a: {k: (round(v, 4) if isinstance(v, float) else v) for k, v in p.items() if not k.startswith("_")}
                               for a, p in self.post.items()}}

    def research(self, q: str, k: int = 12) -> dict:
        if self.rag is None:
            self.rag = build_index([a.meta() for a in self.agents], self.book.journal(3000))
        return {"results": self.rag.search(q, k) if q else [], "memos": (self.book.kv_get("memos") or [])[-30:][::-1],
                "docs": len(self.rag.docs)}

    def events_view(self, after: int = 0) -> dict:
        return {"events": self.book.events(after=after, limit=200)}

    # ================================================================== owner controls
    async def control(self, action: str, body: dict) -> dict:
        if action == "pause":
            self.settings["trading"] = False
        elif action == "resume":
            self.settings["trading"] = True
            self.halt["drawdown"] = False
            self.halt["manual"] = False
        elif action == "kill":
            self.halt["manual"] = True
            self.settings["trading"] = False
            n = await self._flatten(lambda t: True, "kill switch")
            self._event("halt", f"Kill switch: {n} trades closed, trading stopped", level="warn")
        elif action == "flatten_intraday":
            await self._flatten(lambda t: t.structure == "EQ_MIS", "owner: flatten intraday")
        elif action == "close_trade":
            bk = self.books.get(str(body.get("book") or "live"))
            t = bk.trades.get(int(body.get("id", -1))) if bk is not None else None
            if t is None:
                return {"ok": False, "error": "no such open trade"}
            await self._close(t, "closed by the owner")
        elif action == "licence":
            aid, lic = str(body.get("id")), str(body.get("licence", "")).upper()
            if aid not in self.by_id:
                return {"ok": False, "error": "unknown agent"}
            if lic not in G.LICENCES:
                return {"ok": False, "error": f"licence must be one of {', '.join(G.LICENCES)}"}
            if self.gov.set_licence(aid, lic, f"set by the owner{': ' + str(body.get('why'))[:120] if body.get('why') else ''}",
                                    self.wall(), basis="owner"):
                self._event("licence", f"{aid}: licence set to {lic} by the owner", agent=aid)
            self._save_gov()
            return {"ok": True, "licence": self.gov.lic[aid]}
        elif action == "governor":
            try:
                cfg = self.gov.update_cfg(dict(body.get("settings") or {}))
            except (ValueError, TypeError) as exc:
                return {"ok": False, "error": str(exc)}
            self._save_gov()
            self._event("licence", "Governor settings changed by the owner: "
                        + ", ".join(f"{k}={v}" for k, v in (body.get("settings") or {}).items()))
            return {"ok": True, "cfg": cfg}
        elif action == "agent":
            aid = str(body.get("id"))
            if aid not in self.by_id:
                return {"ok": False, "error": "unknown agent"}
            off = set(self.settings["agents_off"])
            if body.get("enabled"):
                off.discard(aid)
                self.paused.pop(aid, None)
                self.book.kv_set("paused", self.paused)
            else:
                off.add(aid)
            self.settings["agents_off"] = sorted(off)
        elif action == "settings":
            for k in ("hedge_beta", "hedge_delta", "llm", "beta_band"):
                if k in body:
                    v = body[k]
                    if k == "hedge_beta" and v not in ("auto", "off"):
                        return {"ok": False, "error": "hedge_beta must be auto or off"}
                    if k == "beta_band":
                        v = min(1.0, max(0.05, float(v)))
                    if k in ("hedge_delta", "llm"):
                        v = bool(v)
                    self.settings[k] = v
            if "overlap_allocator" in body:
                v = body["overlap_allocator"]
                if v not in ALLOCATOR_MODES:
                    return {"ok": False, "error": "overlap_allocator must be off, shadow or enforce"}
                if v != self.settings.get("overlap_allocator"):
                    self._event("licence", f"Overlap allocator set to {v} by the owner"
                                + (" (vetoes and trims now apply to live trades)" if v == "enforce" else ""))
                self.settings["overlap_allocator"] = v
        elif action == "reset":
            if body.get("confirm") != "RESET":
                return {"ok": False, "error": "type RESET to confirm"}
            for t in list(self.book.open_trades()):
                self.book.trades.pop(t.id, None)
            self.book.reset()
            self.shadow.reset()
            self.working.clear()
            self._save_working()
            self.gov = G.Governor(cfg=self.gov.cfg)
            self._ensure_licences(self.wall())
            self.hwm, self.day_start_nav, self.day_start_charges = self.book.corpus, self.book.corpus, 0.0
            self.halt = {"day_loss": None, "drawdown": False, "manual": False}
            self.paused, self.mults, self.llm_dir = {}, {}, {}
            self.decisions.clear()
            if self.lab:
                self.book.kv_set("lab", self.lab)
                self.book.kv_set("lab_ml_rows", self.ml_rows[-60000:])
            self._sync_opt_subs()
            self._learn_sync(rebuild_ml=True)
            self._event("reset", "Fund reset to Rs 50,00,000 (paper)")
        elif action == "lab":
            return await self.run_lab()
        elif action == "retrain":
            await asyncio.to_thread(self._learn_sync, True)
        elif action == "llm_review":
            if self.llm is None or not self.llm.configured:
                return {"ok": False, "error": "LLM CIO not configured (ANTHROPIC_API_KEY missing)"}
            res = await self.llm.review(self.day, set(self.by_id))
            return {"ok": bool(res.get("ok")), **res}
        elif action == "export_colab":
            return await asyncio.to_thread(self.export_colab)
        elif action == "export_long":
            return self.start_long_export()
        else:
            return {"ok": False, "error": f"unknown action {action}"}
        self._save_halt()
        self.book.kv_set("settings", self.settings)
        return {"ok": True, "settings": self.settings, "halt": self.halt}

    def export_colab(self) -> dict:
        """Write the training data for notebooks/MASTER_AI_Colab.py to Google Drive (or the local data folder)."""
        base = self.drive if self.drive and self.drive.parent.exists() else None
        if base is None:
            return {"ok": False, "error": "Google Drive folder not found; set NEXUS_MASTERAI_DRIVE"}
        out = base / "data"
        out.mkdir(parents=True, exist_ok=True)
        meta = {}
        arrs = {}
        for u in self.board.derivs.values():
            a = self.hist.daily.get(u.spot_key)
            if a is not None and len(a):
                sm = self.board.universe.stocks.get(u.spot_key)
                meta[u.sym] = {"key": u.spot_key, "kind": u.kind, "industry": sm.industry if sm else "", "lot": u.lot}
                arrs[u.sym] = a
        for k, name in ((INDEX_KEY, "NIFTY"), (VIX_KEY, "INDIAVIX")):
            a = self.hist.daily.get(k)
            if a is not None:
                arrs[name] = a
                meta[name] = {"key": k, "kind": "I"}
        HistoryStore._save(out / "daily.npz", arrs)
        (out / "meta.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
        trades = self.book.closed_trades(limit=50000)
        (out / "trades.json").write_text(json.dumps(trades, default=str), encoding="utf-8")
        (out / "lab_rows.json").write_text(json.dumps(self.ml_rows[-60000:]), encoding="utf-8")
        (base / "signals").mkdir(exist_ok=True)
        trainer = Path(__file__).resolve().parents[4] / "notebooks" / "MASTER_AI_Colab.py"
        if trainer.exists():                                   # so Colab needs only one line: !python .../MASTER_AI_Colab.py
            shutil.copyfile(trainer, base / "MASTER_AI_Colab.py")
        info = {"ts": self.wall(), "dir": str(out), "series": len(arrs), "trades": len(trades), "lab_rows": len(self.ml_rows),
                "trainer": trainer.exists()}
        self.book.kv_set("colab_export", info)
        return {"ok": True, **info}

    LONG_START = "2010-01-01"

    def start_long_export(self) -> dict:
        """Daily history since 2010 for every stock on the board (all ~925, not only F&O) + NIFTY and India VIX, for the
        Colab trainer's long mode. One Dhan request per instrument (the daily endpoint serves back to listing)."""
        if self.long_task is not None and not self.long_task.done():
            return {"ok": False, "error": "the long export is already running"}
        base = self.drive if self.drive and self.drive.parent.exists() else None
        if base is None:
            return {"ok": False, "error": "Google Drive folder not found; set NEXUS_MASTERAI_DRIVE"}
        if self.hist.fetch is None:
            return {"ok": False, "error": "no history source"}
        stop = self._stop or asyncio.Event()
        self.long_state = {"state": "running", "started": self.wall(), "done": 0, "total": 0, "errors": 0, "last_error": None}
        self.long_task = asyncio.get_running_loop().create_task(self._long_export(base, stop))
        return {"ok": True}

    async def _long_export(self, base: Path, stop: asyncio.Event) -> None:
        st = self.long_state
        try:
            start = date.fromisoformat(self.LONG_START)
            days = (ist(self.wall()).date() - start).days
            fno = {u.spot_key for u in self.board.derivs.values() if u.kind == "S"}
            jobs: list[tuple[str, str, dict]] = [(INDEX_KEY, "NIFTY", {"key": INDEX_KEY, "kind": "I"}),
                                                 (VIX_KEY, "INDIAVIX", {"key": VIX_KEY, "kind": "I"})]
            for k, m in sorted(self.board.universe.stocks.items(), key=lambda kv: kv[1].sym):
                jobs.append((k, m.sym, {"key": k, "kind": "S", "industry": m.industry, "bucket": m.bucket, "fno": k in fno}))
            st["total"] = len(jobs)
            arrs: dict[str, np.ndarray] = {}
            meta: dict[str, dict] = {}
            q: asyncio.Queue = asyncio.Queue()
            for j in jobs:
                q.put_nowait(j)

            async def worker() -> None:
                while not q.empty() and not stop.is_set():
                    k, sym, m = q.get_nowait()
                    try:
                        bars = await self.hist.fetch(k, True, days)
                        if bars:
                            arrs[sym] = np.asarray([[float(x if x is not None else np.nan) for x in b[:6]] for b in bars], float)
                            meta[sym] = {**m, "first": datetime.fromtimestamp(bars[0][0], timezone.utc).date().isoformat(),
                                         "bars": len(bars)}
                    except Exception as exc:
                        st["errors"] += 1
                        st["last_error"] = f"{sym}: {exc}"[:160]
                    st["done"] += 1
            await asyncio.gather(*(worker() for _ in range(2)))
            if stop.is_set():
                st["state"] = "stopped"
                return
            out = base / "data"
            out.mkdir(parents=True, exist_ok=True)
            n_new = sum(1 for m in meta.values() if m["kind"] == "S")
            try:
                prev = json.loads((out / "meta_long.json").read_text(encoding="utf-8"))
                n_prev = sum(1 for m in prev.values() if isinstance(m, dict) and m.get("kind") == "S")
            except (OSError, ValueError, AttributeError):
                n_prev = 0
            if n_new == 0 or (n_prev and n_new < 0.9 * n_prev):
                # 2026-12-18: a morning run with no internet fetched 0 of 928 names and overwrote the 17-year export
                # with an empty file. An incomplete export never replaces a good one.
                st.update({"state": "failed", "finished": self.wall(), "stocks": n_new,
                           "last_error": (f"export incomplete: {n_new} stocks, {st['errors']} errors of {st['total']} "
                                          f"(previous export {n_prev} stocks): the previous files were kept. "
                                          f"Last error: {st.get('last_error')}")[:300]})
                self._event("data", f"Long export NOT written: {n_new} stocks, {st['errors']} errors (previous {n_prev} stocks "
                                    f"kept). Check the network, then run it again.", level="warn")
                return
            await asyncio.to_thread(HistoryStore._save, out / "daily_long.npz", arrs)
            (out / "meta_long.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
            trainer = Path(__file__).resolve().parents[4] / "notebooks" / "MASTER_AI_Colab.py"
            if trainer.exists():
                shutil.copyfile(trainer, base / "MASTER_AI_Colab.py")
            n_s = sum(1 for m in meta.values() if m["kind"] == "S")
            yrs = [m["bars"] for m in meta.values() if m["kind"] == "S"]
            st.update({"state": "done", "finished": self.wall(), "stocks": n_s, "series": len(arrs), "dir": str(out),
                       "median_bars": int(np.median(yrs)) if yrs else 0, "over_10y": sum(1 for b in yrs if b >= 2400)})
            self._event("data", f"Long export done: {n_s} stocks since {self.LONG_START} (median {st['median_bars']} sessions, "
                                f"{st['over_10y']} with 10+ years), {st['errors']} errors -> {out}")
        except Exception as exc:
            log.exception("long export failed")
            st.update({"state": "failed", "last_error": f"{type(exc).__name__}: {exc}"[:200]})
            self.errors.append({"ts": self.wall(), "error": f"long export: {exc}"[:300]})
        finally:
            self.book.kv_set("long_export", st)

    # ================================================================== LLM tools (read-only)
    def _llm_tool(self, name: str, args: dict) -> Any:
        if name == "fund_state":
            return self.state_view()
        if name == "agent_board":
            return [{k: a[k] for k in ("id", "name", "family", "status", "live", "post", "mult", "lab")} for a in self.agents_view()["agents"]]
        if name == "open_positions":
            return self.positions_view()
        if name == "recent_trades":
            rows = self.book.closed_trades(limit=int(args.get("limit") or 20), agent=args.get("agent"))
            return [{k: r[k] for k in ("agent", "sym", "structure", "side", "gross", "charges", "net", "r", "exit_reason", "thesis")} for r in rows]
        if name == "search_knowledge":
            return self.research(str(args.get("query", ""))[:200], int(args.get("limit") or 6))["results"]
        raise ValueError(f"unknown tool {name}")
