"""Live strategy desk: runs the strategy library on live data and keeps a paper book per strategy.

Nothing here can reach a broker (it imports nothing from ``nexus.dhan``; a test enforces it). Flow:
* every completed 5-minute bar (09:20-15:10 IST): intraday strategies scan the universe; entries fill at the
  current quote plus slippage; stops, targets and time exits are checked on every tick; everything intraday is
  closed at 15:15;
* after the close: swing strategies decide on the day's close; entries and exits fill at the next session's
  opening price (market-on-open); trailing stops and time exits update once a day; the allocator re-weights;
* once a day the same code replays history (daily bars ~3 years, 5-minute bars ~60 days) for comparison.
Strategies the allocator suspends keep trading in SHADOW (recorded, zero capital) so they can earn their way back.
"""
from __future__ import annotations

import asyncio
import bisect
import json
import logging
import math
from collections import deque
from datetime import datetime, time as dtime, timedelta, timezone
from typing import Any, Awaitable, Callable

import numpy as np

from ..sessions import IST, is_regular_open
from . import allocator
from .frame import Frame
from .library import BY_ID, LIBRARY, Entry, Spec
from .sim import (EOD_BAR_MIN, NOMINAL_RISK, Position, after_close, fill_px, replay_event, replay_rebalance, size,
                  summarize, summarize_trades, trade_costs)

log = logging.getLogger(__name__)

INDEX_KEY, VIX_KEY = "dhan:IDX_I:13", "dhan:IDX_I:21"
UNIVERSE = "IN_LARGECAP_CURATED"
DEFAULT_LIMITS = {"enabled": True, "capital_per_strategy": 1_000_000, "max_multiplier": 2.0, "max_drawdown_pct": 8.0,
                  "daily_loss_stop_pct": 1.5}
LIMIT_BOUNDS = {"capital_per_strategy": (100_000, 10_000_000), "max_multiplier": (0.25, 3.0), "max_drawdown_pct": (1.0, 30.0),
                "daily_loss_stop_pct": (0.25, 10.0)}
SQUARE_OFF_MIN = 15 * 60 + 15
SWING_EOD_MIN = 15 * 60 + 31


def _iso(t: datetime) -> str:
    return t.astimezone(timezone.utc).isoformat(timespec="seconds")


def _ist_day(epoch: int) -> int:
    """IST calendar-date ordinal of a bar time (the same day numbering as Frame.day)."""
    return datetime.fromtimestamp(int(epoch), timezone.utc).astimezone(IST).date().toordinal()


class StrategyEngine:
    TICK_S = 10.0

    def __init__(self, db, catalog, provider, clock: Callable[[], datetime], demo: bool,
                 on_event: Callable[[dict], Awaitable[None]] | None = None) -> None:
        self.db, self.catalog, self.provider, self.clock, self.demo = db, catalog, provider, clock, demo
        self.on_event = on_event
        self.universe = [i.key for i in catalog.universe(UNIVERSE)]
        self.limits = {**DEFAULT_LIMITS, **(db.kv_get("strat_limits", {}) or {})}
        self.state: dict[str, dict] = db.kv_get("strat_state", {}) or {}
        self.regime: dict = db.kv_get("strat_regime", {"label": "unknown"}) or {"label": "unknown"}
        self.swing_day = int(db.kv_get("strat_swing_day", 0) or 0)
        self.rebal_month: dict[str, int] = db.kv_get("strat_rebal_month", {}) or {}
        self.replay: dict = db.kv_get("strat_replay", {}) or {}
        self.events: deque[dict] = deque(maxlen=200)
        self.frames5: dict[str, Frame] = {}
        self.frames_d: dict[str, Frame] = {}
        self.halted_day = 0
        self.last_slot: int | None = None
        self.last_scan: str | None = None
        self.replay_running = False
        self.listeners: list[Callable[[dict[str, Frame], dict, datetime, bool], Awaitable[None]]] = []
        self._lock = asyncio.Lock()

    # ------------------------------------------------------------------ time
    def now_ist(self) -> datetime:
        now = self.clock()
        if self.demo:
            return self.provider.market.sim_time("IN", now).astimezone(IST)
        return now.astimezone(IST)

    def session_open(self) -> bool:
        return True if self.demo else is_regular_open("IN", self.clock())

    def status_of(self, sid: str) -> dict:
        return self.state.get(sid, {"status": "ACTIVE", "multiplier": 1.0})

    def _event(self, kind: str, text: str, **extra: Any) -> None:
        ev = {"ts": _iso(self.clock()), "kind": kind, "text": text, **extra}
        self.events.appendleft(ev)
        if self.on_event is not None:
            try:
                asyncio.get_running_loop().create_task(self.on_event(ev))
            except RuntimeError:          # no running loop (tools/tests): keep the in-memory log only
                pass

    # ------------------------------------------------------------------ loop
    async def run(self, stop: asyncio.Event) -> None:
        while not stop.is_set():
            try:
                await self.tick()
            except Exception:
                log.exception("strategy engine tick failed")
            try:
                await asyncio.wait_for(stop.wait(), timeout=self.TICK_S)
            except asyncio.TimeoutError:
                pass

    async def tick(self) -> None:
        if not self.limits.get("enabled", True):
            return
        async with self._lock:
            t = self.now_ist()
            minute = t.hour * 60 + t.minute
            today = t.date().toordinal()
            if self.session_open() and 555 <= minute < 930:
                await self._fill_pending(t)
                await self._mark_and_exit(t)
                slot = (int(t.timestamp()) - 15) // 300
                if 560 <= minute < SQUARE_OFF_MIN and slot != self.last_slot:
                    self.last_slot = slot
                    await self._intraday_scan(t)
            if minute >= (15 * 60 + 20 if self.demo else SWING_EOD_MIN) and self.swing_day != today:
                await self._swing_eod(t)
        if not self.replay or self.replay.get("day") != today:
            if not self.replay_running:
                self.replay_running = True
                asyncio.get_running_loop().create_task(self._replay_job(today))

    # --------------------------------------------------------------- data
    async def _gather(self, keys: list[str], fn, limit: int = 8) -> dict[str, Any]:
        sem = asyncio.Semaphore(limit)

        async def one(k):
            async with sem:
                try:
                    return k, await fn(k)
                except Exception as exc:          # one bad instrument must not stop the scan
                    log.debug("fetch failed for %s: %s", k, exc)
                    return k, None
        return {k: v for k, v in await asyncio.gather(*(one(k) for k in keys)) if v is not None}

    def _meta(self, key: str) -> tuple[str, str]:
        inst = self.catalog.get(key)
        return (inst.symbol if inst else key), (getattr(inst, "sector", "") or "")

    async def _intraday_frames(self, t: datetime, days: int = 6) -> dict[str, Frame]:
        epoch = int(t.timestamp())
        series = await self._gather(self.universe, lambda k: self.provider.candles(k, "5", days))
        out = {}
        for k, s in series.items():
            if s.candles:
                sym, sec = self._meta(k)
                out[k] = Frame.from_candles(k, s.candles, True, now_epoch=epoch, bar_s=300, symbol=sym, sector=sec)
        return out

    async def _daily_frames(self, t: datetime, days: int = 420, keys: list[str] | None = None) -> dict[str, Frame]:
        keys = keys or (self.universe + [INDEX_KEY, VIX_KEY])
        series = await self._gather(keys, lambda k: self.provider.candles(k, "D", days))
        quotes = {q.key: q for q in await self.provider.quotes(list(series))} if series else {}
        today = t.date()
        midnight = int(datetime.combine(today, dtime(0), IST).timestamp())
        out = {}
        for k, s in series.items():
            rows = list(s.candles)
            if not rows:
                continue
            last_day = datetime.fromtimestamp(rows[-1].t, timezone.utc).astimezone(IST).date()
            q = quotes.get(k)
            traded_today = q is not None and q.last is not None and q.open is not None and (
                self.demo or (q.prov.exchange_ts is not None and q.prov.exchange_ts.astimezone(IST).date() == today))
            if last_day < today and traded_today:        # Dhan's daily history lags: build today's bar from the quote
                from ..contracts import Candle
                rows.append(Candle(t=midnight, o=q.open, h=q.high or q.last, l=q.low or q.last, c=q.last,
                                   v=float(q.volume) if q.volume is not None else None))
            sym, sec = self._meta(k)
            out[k] = Frame.from_candles(k, rows, False, symbol=sym, sector=sec)
        return out

    def _regime(self, frames: dict[str, Frame]) -> dict:
        idx, vix = frames.get(INDEX_KEY), frames.get(VIX_KEY)
        up = None
        if idx is not None and len(idx) > 200:
            s200 = idx.ind("sma:200")[-1]
            up = bool(idx.c[-1] > s200) if math.isfinite(s200) else None
        stocks = [f for k, f in frames.items() if k not in (INDEX_KEY, VIX_KEY) and len(f) > 50]
        breadth = float(np.mean([f.c[-1] > f.ind("sma:50")[-1] for f in stocks])) if stocks else None
        if up is None and breadth is not None:
            up = breadth > 0.5
        vol_level = float(vix.c[-1]) if vix is not None and len(vix) else None
        if vol_level is None and idx is not None and len(idx) > 30:
            vol_level = float(idx.ind("std:20")[-1] * math.sqrt(252) * 100)
        high = vol_level is not None and vol_level > 18
        label = f"{'up' if up else 'down'}-{'high' if high else 'low'}vol" if up is not None else "unknown"
        return {"label": label, "market_up": bool(up) if up is not None else True, "vol_level": vol_level,
                "breadth": breadth, "asof": _iso(self.clock())}

    # ------------------------------------------------------------- trading
    def _open_rows(self, statuses=("OPEN", "PENDING", "EXIT_PENDING")) -> list[dict]:
        return self.db.strat_trades(status=statuses, limit=2000)

    def _capital(self) -> float:
        return float(self.limits["capital_per_strategy"])

    def _new_trade(self, spec: Spec, key: str, e: Entry | None, t: datetime, status: str, ctx: dict,
                   ctx_extra: dict | None = None, **f) -> int:
        st = self.status_of(spec.id)
        shadow = st.get("status", "ACTIVE") != "ACTIVE"
        sym, _ = self._meta(key)
        row = {"strategy": spec.id, "bucket": spec.bucket, "key": key, "symbol": sym, "side": e.side if e else 1,
               "qty": 0, "status": status, "shadow": int(shadow), "signal_ts": _iso(t),
               "stop": e.stop if e else None, "target": e.target if e else None, "trail_atr": e.trail_atr if e else None,
               "max_bars": e.max_bars if e else None, "exit_rule": e.exit_rule if e else None,
               "context_json": json.dumps({"ctx": ctx.get("label", "unknown"), "features": e.features if e else {},
                                           "multiplier": 1.0 if shadow else st.get("multiplier", 1.0), **(ctx_extra or {})}),
               "reason": e.reason if e else "monthly rebalance", **f}
        return self.db.add_strat_trade(row)

    @staticmethod
    def _ctx(row: dict) -> dict:
        try:
            return json.loads(row.get("context_json") or "{}")
        except (ValueError, TypeError):
            return {}

    def _r_of(self, row: dict) -> float:
        """Swing books are judged on R above NIFTY over the holding period (long-only books earn beta); intraday on raw R."""
        if row["bucket"] == "swing":
            xr = self._ctx(row).get("xr")
            if xr is not None:
                return float(xr)
        return float(row["r_mult"] or 0)

    def _mult(self, row: dict) -> float:
        try:
            return float(json.loads(row["context_json"]).get("multiplier", 1.0))
        except (ValueError, TypeError):
            return 1.0

    def _close_trade(self, row: dict, px: float, t: datetime, why: str, mkt_now: float | None = None) -> dict:
        spec = BY_ID[row["strategy"]]
        side, qty, entry = int(row["side"]), int(row["qty"]), float(row["entry_px"])
        exit_px = fill_px(px, side, opening=False, segment=spec.segment, stop_exit=why.startswith("stop"))
        gross = (exit_px - entry) * side * qty
        fees = trade_costs(side, qty, entry, exit_px, spec.segment)
        net = gross - fees
        risk = float(row["risk_inr"] or 0) or entry * qty * NOMINAL_RISK
        ctx = self._ctx(row)
        if mkt_now and ctx.get("mkt_in"):
            m = mkt_now / float(ctx["mkt_in"]) - 1
            ctx["mkt_ret"] = round(m, 6)
            ctx["xr"] = round((net - side * m * entry * qty) / risk, 4) if risk > 0 else None
        upd = {"context_json": json.dumps(ctx), "status": "CLOSED", "exit_ts": _iso(t), "exit_px": round(exit_px, 4), "exit_reason": why, "fees": round(fees, 2),
               "gross_pnl": round(gross, 2), "net_pnl": round(net, 2), "r_mult": round(net / risk, 4) if risk > 0 else 0.0,
               "net_bps": round(1e4 * net / (entry * qty), 2) if qty else 0.0, "last_px": px, "mark_ts": _iso(t)}
        self.db.update_strat_trade(row["id"], **upd)
        tag = " (shadow)" if row["shadow"] else ""
        self._event("exit", f"{row['strategy']}{tag}: closed {row['symbol']} {why}, net Rs {net:,.0f} ({upd['r_mult']:+.2f}R)",
                    strategy=row["strategy"], key=row["key"], symbol=row["symbol"], pnl=net, shadow=bool(row["shadow"]))
        return {**row, **upd}

    @staticmethod
    def _decided_before(r: dict, today) -> bool:
        """Market-on-open orders fill only on a session AFTER the close that decided them (no same-day lookahead)."""
        ts = r["mark_ts"] if r["status"] == "EXIT_PENDING" and r["mark_ts"] else r["signal_ts"]
        return datetime.fromisoformat(ts).astimezone(IST).date() < today

    async def _fill_pending(self, t: datetime) -> None:
        rows = [r for r in self._open_rows(("PENDING", "EXIT_PENDING"))]
        if not rows:
            return
        today = t.date()
        rows = [r for r in rows if self._decided_before(r, today)]
        if not rows:
            return
        qs = {q.key: q for q in await self.provider.quotes(sorted({r["key"] for r in rows} | {INDEX_KEY}))}
        nifty = qs.get(INDEX_KEY)
        n_open = float(nifty.open) if nifty is not None and nifty.open else None
        for r in rows:
            q = qs.get(r["key"])
            if q is None or q.last is None or q.open is None:
                continue
            if not self.demo and (q.prov.exchange_ts is None or q.prov.exchange_ts.astimezone(IST).date() != today):
                continue                                   # wait for today's first trade
            spec = BY_ID[r["strategy"]]
            if r["status"] == "EXIT_PENDING":
                self._close_trade(r, float(q.open), t, r["exit_reason"] or "exit at open", n_open)
                continue
            side = int(r["side"])
            entry = fill_px(float(q.open), side, opening=True, segment=spec.segment)
            mult = 1.0 if r["shadow"] else self._mult(r)
            if spec.kind == "rebalance":
                qty = math.floor(self._capital() * min(1.0, mult) / max(1, spec.max_positions) / entry)
                risk = entry * qty * NOMINAL_RISK
            else:
                stop = float(r["stop"])
                if (entry - stop) * side <= 0:
                    self.db.update_strat_trade(r["id"], status="CANCELLED", exit_reason="opened beyond the stop")
                    continue
                qty = size(self._capital(), spec.risk_frac, entry, stop, False, mult)
                risk = abs(entry - stop) * qty
            if qty <= 0:
                self.db.update_strat_trade(r["id"], status="CANCELLED", exit_reason="size rounds to zero")
                continue
            ctx = self._ctx(r)
            if n_open:
                ctx["mkt_in"] = n_open
            self.db.update_strat_trade(r["id"], status="OPEN", qty=qty, entry_ts=_iso(t), entry_px=round(entry, 4),
                                       risk_inr=round(risk, 2), last_px=float(q.last), mark_ts=_iso(t), context_json=json.dumps(ctx))
            self._event("entry", f"{r['strategy']}{' (shadow)' if r['shadow'] else ''}: bought {qty} {r['symbol']} at the open {entry:.2f}",
                        strategy=r["strategy"], key=r["key"], symbol=r["symbol"])

    async def _mark_and_exit(self, t: datetime) -> None:
        rows = self._open_rows(("OPEN",))
        if not rows:
            return
        qs = {q.key: q for q in await self.provider.quotes(sorted({r["key"] for r in rows} | {INDEX_KEY}))}
        nq = qs.get(INDEX_KEY)
        n_last = float(nq.last) if nq is not None and nq.last else None
        minute = t.hour * 60 + t.minute
        for r in rows:
            q = qs.get(r["key"])
            if q is None or q.last is None:
                continue
            last, side = float(q.last), int(r["side"])
            why = None
            if r["stop"] is not None and (last - float(r["stop"])) * side <= 0:
                why = "stop"
            elif r["target"] is not None and (last - float(r["target"])) * side >= 0:
                why = "target"
            elif r["bucket"] == "intraday":
                entered = datetime.fromisoformat(r["entry_ts"])
                bars = int((t - entered.astimezone(IST)).total_seconds() // 300)
                if r["max_bars"] and bars >= int(r["max_bars"]):
                    why = "time"
                elif minute >= SQUARE_OFF_MIN:
                    why = "end of day"
            if why:
                self._close_trade(r, last, t, why, n_last)
            else:
                self.db.update_strat_trade(r["id"], last_px=last, mark_ts=_iso(t))
        self._check_daily_loss(t)

    def _check_daily_loss(self, t: datetime) -> None:
        today = t.date().toordinal()
        if self.halted_day == today:
            return
        pnl = self.today_pnl(t)
        total_cap = self._capital() * len(LIBRARY)
        if pnl < -float(self.limits["daily_loss_stop_pct"]) / 100 * total_cap:
            self.halted_day = today
            self._event("halt", f"Daily loss stop: paper P&L Rs {pnl:,.0f} is beyond -{self.limits['daily_loss_stop_pct']}% "
                                f"of the paper capital. No new entries today.")

    def _unrealised(self, r: dict) -> float:
        if r["status"] != "OPEN" or r["last_px"] is None or not r["qty"]:
            return 0.0
        spec = BY_ID[r["strategy"]]
        side, qty, entry, last = int(r["side"]), int(r["qty"]), float(r["entry_px"]), float(r["last_px"])
        return (last - entry) * side * qty - trade_costs(side, qty, entry, last, spec.segment)

    def today_pnl(self, t: datetime | None = None) -> float:
        t = t or self.now_ist()
        start = _iso(datetime.combine(t.date(), dtime(0), IST))
        closed = [r for r in self.db.strat_trades("CLOSED", limit=5000) if not r["shadow"] and (r["exit_ts"] or "") >= start]
        return float(sum(r["net_pnl"] or 0 for r in closed) + sum(self._unrealised(r) for r in self._open_rows(("OPEN",)) if not r["shadow"]))

    async def _intraday_scan(self, t: datetime) -> None:
        today, minute = t.date().toordinal(), t.hour * 60 + t.minute
        if self.regime.get("label", "unknown") == "unknown":       # before the first close: NIFTY and India VIX only
            try:
                self.regime = self._regime(await self._daily_frames(t, keys=[INDEX_KEY, VIX_KEY]))
                self.db.kv_set("strat_regime", self.regime)
            except Exception:
                log.exception("regime estimate failed")
        frames = await self._intraday_frames(t)
        self.frames5 = frames
        self.last_scan = _iso(t)
        for cb in self.listeners:
            try:
                await cb(frames, self.regime, t, True)
            except Exception:
                log.exception("intraday listener failed")
        if self.halted_day == today or minute >= SQUARE_OFF_MIN:
            return
        start = _iso(datetime.combine(t.date(), dtime(0), IST))
        todays = self.db.strat_trades(since=start, limit=5000)
        traded = {(r["strategy"], r["key"]) for r in todays if r["bucket"] == "intraday"}
        open_n: dict[str, int] = {}
        for r in self._open_rows(("OPEN",)):
            open_n[r["strategy"]] = open_n.get(r["strategy"], 0) + 1
        specs = [s for s in LIBRARY if s.bucket == "intraday"]
        candidates: list[tuple[Spec, str, Entry]] = []
        for k, fr in frames.items():
            if not len(fr) or fr.day[-1] != today:
                continue
            i = len(fr) - 1
            for spec in specs:
                if spec.window and not spec.window[0] <= fr.minute[i] <= spec.window[1]:
                    continue
                if (spec.id, k) in traded or i < 1:
                    continue
                e = spec.fn(fr, i, self.regime)
                if e is not None and (e.side > 0 or spec.allow_short):
                    candidates.append((spec, k, e))
        if not candidates:
            return
        qs = {q.key: q for q in await self.provider.quotes(sorted({k for _s, k, _e in candidates} | {INDEX_KEY}))}
        nq = qs.get(INDEX_KEY)
        for spec, k, e in candidates:
            if open_n.get(spec.id, 0) >= spec.max_positions:
                continue
            q = qs.get(k)
            if q is None or q.last is None:
                continue
            entry = fill_px(float(q.last), e.side, opening=True, segment=spec.segment)
            if (entry - e.stop) * e.side <= 0 or (e.target is not None and (e.target - entry) * e.side <= 0):
                continue                                  # price already moved through the stop or target
            st = self.status_of(spec.id)
            mult = 1.0 if st.get("status", "ACTIVE") != "ACTIVE" else float(st.get("multiplier", 1.0))
            qty = size(self._capital(), spec.risk_frac, entry, e.stop, True, mult)
            if qty <= 0:
                continue
            tid = self._new_trade(spec, k, e, t, "OPEN", self.regime,
                                  ctx_extra={"mkt_in": float(nq.last)} if nq is not None and nq.last else None,
                                  qty=qty, entry_ts=_iso(t), entry_px=round(entry, 4),
                                  risk_inr=round(abs(entry - e.stop) * qty, 2), last_px=float(q.last), mark_ts=_iso(t))
            open_n[spec.id] = open_n.get(spec.id, 0) + 1
            shadow = st.get("status", "ACTIVE") != "ACTIVE"
            self._event("entry", f"{spec.id}{' (shadow)' if shadow else ''}: {'bought' if e.side > 0 else 'shorted'} {qty} "
                                 f"{self._meta(k)[0]} at {entry:.2f}, stop {e.stop:.2f}" + (f", target {e.target:.2f}" if e.target else "")
                                 + f". {e.reason}", strategy=spec.id, key=k, symbol=self._meta(k)[0], trade_id=tid,
                        side=e.side, shadow=shadow)

    async def _swing_eod(self, t: datetime) -> None:
        today = t.date().toordinal()
        frames = await self._daily_frames(t)
        idx = frames.get(INDEX_KEY)
        if idx is None or not len(idx) or idx.day[-1] != today:
            # no NIFTY bar for today: a holiday/weekend, or the data is missing. Decide nothing; retry tomorrow.
            self.swing_day = today
            self.db.kv_set("strat_swing_day", today)
            self._event("eod", "End of day: no NIFTY bar for today (holiday or data missing) - no swing decisions")
            return
        self.regime = self._regime(frames)
        self.db.kv_set("strat_regime", self.regime)
        stocks = {k: f for k, f in frames.items() if k in set(self.universe) and len(f) and f.day[-1] == today}
        self.frames_d = stocks
        for cb in self.listeners:
            try:
                await cb(stocks, self.regime, t, False)
            except Exception:
                log.exception("daily listener failed")
        rows = self._open_rows()
        # 1. open swing positions: close-of-day rules
        for r in rows:
            if r["bucket"] != "swing" or r["status"] != "OPEN":
                continue
            fr = stocks.get(r["key"])
            if fr is None:
                continue
            spec = BY_ID[r["strategy"]]
            if spec.kind == "rebalance":
                continue
            p = Position(int(r["side"]), float(r["entry_px"]), float(r["stop"]), r["target"], r["max_bars"], r["trail_atr"],
                         r["exit_rule"], int(r["qty"]), 0.0, int(r["bars_held"] or 0))
            hit = after_close(p, fr, len(fr) - 1)
            self.db.update_strat_trade(r["id"], stop=round(p.stop, 4), bars_held=p.bars_held, last_px=float(fr.c[-1]), mark_ts=_iso(t))
            if hit is not None:
                self.db.update_strat_trade(r["id"], status="EXIT_PENDING", exit_reason=hit[1])
        # 2. new swing signals
        rows = self._open_rows()
        held: dict[str, set[str]] = {}
        for r in rows:
            held.setdefault(r["strategy"], set()).add(r["key"])
        month = t.year * 12 + t.month
        for spec in (s for s in LIBRARY if s.bucket == "swing"):
            mine = held.get(spec.id, set())
            if spec.kind == "event":
                n = len(mine)
                for k, fr in stocks.items():
                    if n >= spec.max_positions or k in mine or len(fr) <= spec.warmup or fr.recent_split(len(fr) - 1, spec.warmup):
                        continue
                    e = spec.fn(fr, len(fr) - 1, self.regime)
                    if e is not None and e.side > 0:
                        self._new_trade(spec, k, e, t, "PENDING", self.regime)
                        n += 1
                        self._event("signal", f"{spec.id}: {self._meta(k)[0]} - {e.reason}. Buys at tomorrow's open.",
                                    strategy=spec.id, key=k, symbol=self._meta(k)[0])
            elif self.rebal_month.get(spec.id) != month:
                targets = set(spec.fn(stocks, {k: len(f) - 1 for k, f in stocks.items()}, self.regime))
                for r in rows:
                    if r["strategy"] != spec.id or r["key"] in targets:
                        continue
                    if r["status"] == "OPEN":
                        self.db.update_strat_trade(r["id"], status="EXIT_PENDING", exit_reason="rebalance", mark_ts=_iso(t))
                    elif r["status"] == "PENDING":
                        self.db.update_strat_trade(r["id"], status="CANCELLED", exit_reason="rebalance")
                for k in targets - mine:
                    self._new_trade(spec, k, None, t, "PENDING", self.regime)
                self.rebal_month[spec.id] = month
                self._event("rebalance", f"{spec.id}: monthly rebalance -> {', '.join(self._meta(k)[0] for k in sorted(targets)) or 'cash'}",
                            strategy=spec.id)
        self.db.kv_set("strat_rebal_month", self.rebal_month)
        self._allocate(today)
        self._snapshot_equity(t)
        self.swing_day = today
        self.db.kv_set("strat_swing_day", today)

    # ------------------------------------------------------------ learning
    def _allocate(self, today: int) -> None:
        closed = list(reversed(self.db.strat_trades("CLOSED", limit=20000)))       # oldest first
        per: dict[str, dict] = {s.id: {"rs": [], "ctx_rs": {}, "shadow_rs": [], "pnls": [], **self.status_of(s.id)} for s in LIBRARY}
        for r in closed:
            s = per.get(r["strategy"])
            if s is None or r["r_mult"] is None:
                continue
            ctx = json.loads(r["context_json"]).get("ctx", "unknown")
            rr = self._r_of(r)
            if r["shadow"]:
                if (r["exit_ts"] or "") >= (s.get("suspended_at") or ""):
                    s["shadow_rs"].append(rr)
            else:
                s["rs"].append(rr)
                s["pnls"].append(float(r["net_pnl"] or 0))
                s["ctx_rs"].setdefault(ctx, []).append(rr)
                if (r["exit_ts"] or "") >= (s.get("revived_at") or ""):
                    s.setdefault("kill_rs", []).append(rr)
        decided = allocator.decide(per, self.regime.get("label", "unknown"), self.limits, today, seed=today)
        rows = []
        for sid, d in decided.items():
            prev = self.status_of(sid).get("status", "ACTIVE")
            new = {k: d[k] for k in ("status", "multiplier", "paused_until", "n", "mean_r", "p_positive")}
            if d["status"] == "SUSPENDED" and prev != "SUSPENDED":
                new["suspended_at"] = _iso(self.clock())
            elif d["status"] == "SUSPENDED":
                new["suspended_at"] = self.status_of(sid).get("suspended_at")
            if prev == "SUSPENDED" and d["status"] == "ACTIVE":
                new["revived_at"] = _iso(self.clock())
            elif self.status_of(sid).get("revived_at"):
                new["revived_at"] = self.status_of(sid)["revived_at"]
            self.state[sid] = new
            if d["note"]:
                self._event("allocator", f"{sid}: {d['note']}", strategy=sid)
            rows.append({"ts": _iso(self.clock()), "strategy": sid, "context": d["context"], "n": d["n"], "mean": d["mean_r"],
                         "sd": None, "p_positive": d["p_positive"], "weight": d["multiplier"], "status": d["status"], "note": d["note"]})
        self.db.kv_set("strat_state", self.state)
        self.db.add_strat_alloc(rows)

    def _snapshot_equity(self, t: datetime) -> None:
        hist = self.db.kv_get("strat_equity", []) or []
        closed = self.db.strat_trades("CLOSED", limit=20000)
        by: dict[str, float] = {}
        for r in closed:
            if not r["shadow"]:
                by[r["strategy"]] = by.get(r["strategy"], 0.0) + float(r["net_pnl"] or 0)
        for r in self._open_rows(("OPEN",)):
            if not r["shadow"]:
                by[r["strategy"]] = by.get(r["strategy"], 0.0) + self._unrealised(r)
        day = t.date().isoformat()
        hist = [h for h in hist if h["d"] != day] + [{"d": day, "total": round(sum(by.values()), 2), "by": {k: round(v, 2) for k, v in by.items()}}]
        self.db.kv_set("strat_equity", hist[-750:])

    # ------------------------------------------------------------- replay
    async def _replay_job(self, today: int) -> None:
        try:
            t = self.now_ist()
            daily = await self._daily_frames(t, days=800)
            intraday = await self._intraday_frames(t, days=60)
            result = await asyncio.to_thread(self.compute_replay, daily, intraday)
            result["day"] = today
            result["asof"] = _iso(self.clock())
            self.replay = result
            self.db.kv_set("strat_replay", result)
        except Exception:
            log.exception("strategy replay failed")
        finally:
            self.replay_running = False

    def compute_replay(self, daily: dict[str, Frame], intraday: dict[str, Frame]) -> dict:
        idx = daily.get(INDEX_KEY)
        up_by_day: dict[int, bool] = {}
        if idx is not None and len(idx) > 200:
            s200 = idx.ind("sma:200")
            up_by_day = {int(d): bool(c > s) for d, c, s in zip(idx.day, idx.c, s200) if math.isfinite(s)}
        days_sorted = sorted(up_by_day)

        def ctx_of_day(d: int) -> dict:
            if not days_sorted:
                return {"market_up": True, "label": "unknown"}
            k = bisect.bisect_right(days_sorted, d) - 1          # this day's close for swing decisions
            up = up_by_day[days_sorted[k]] if k >= 0 else True
            return {"market_up": up, "label": "up" if up else "down"}

        def ctx_prev_day(d: int) -> dict:                        # intraday: yesterday's regime is what is known at the open
            return ctx_of_day(d - 1)

        stocks_d = {k: f for k, f in daily.items() if k in set(self.universe)}
        cap = self._capital()
        close_by_day = {int(d): float(c) for d, c in zip(idx.day, idx.c)} if idx is not None and len(idx) else {}
        day_keys = sorted(close_by_day)

        def mkt_ret(t_from: int, t_to: int) -> float | None:          # NIFTY close-to-close between two bar times
            if not day_keys:
                return None
            a = bisect.bisect_right(day_keys, _ist_day(t_from)) - 1
            b = bisect.bisect_right(day_keys, _ist_day(t_to)) - 1
            if a < 0 or b < 0:
                return None
            return close_by_day[day_keys[b]] / close_by_day[day_keys[a]] - 1
        out: dict[str, Any] = {"strategies": {}, "bars": {"daily": int(np.median([len(f) for f in stocks_d.values()])) if stocks_d else 0,
                                                          "intraday_days": int(np.median([len(set(f.day)) for f in intraday.values()])) if intraday else 0}}
        for spec in LIBRARY:
            if spec.bucket == "swing":
                trades = (replay_rebalance if spec.kind == "rebalance" else replay_event)(spec, stocks_d, ctx_of_day, cap, mkt_ret)
            else:
                trades = replay_event(spec, intraday, ctx_prev_day, cap)
            summ = summarize_trades(trades, len(LIBRARY), cap, excess=spec.bucket == "swing")
            eq, run = [], 0.0
            for tr in sorted(trades, key=lambda x: x.exit_t):
                run += tr.net
                eq.append([tr.exit_t, round(run, 2)])
            out["strategies"][spec.id] = {"summary": summ, "equity": eq[-400:], "trades": [
                {"symbol": x.symbol, "side": x.side, "entry_t": x.entry_t, "exit_t": x.exit_t, "entry_px": round(x.entry_px, 2),
                 "exit_px": round(x.exit_px, 2), "net": round(x.net, 2), "r": round(x.r, 3), "exit_reason": x.exit_reason}
                for x in trades[-40:]]}
        return out

    # --------------------------------------------------------------- board
    def board(self) -> dict:
        t = self.now_ist()
        closed = self.db.strat_trades("CLOSED", limit=20000)
        live_rows = self._open_rows()
        cap = self._capital()
        out_specs, buckets = [], {"intraday": {"rs": [], "pnl": [], "wins": 0}, "swing": {"rs": [], "pnl": [], "wins": 0}}
        start = _iso(datetime.combine(t.date(), dtime(0), IST))
        for spec in LIBRARY:
            mine = [r for r in reversed(closed) if r["strategy"] == spec.id and not r["shadow"]]
            shadow = [r for r in closed if r["strategy"] == spec.id and r["shadow"]]
            rs = [self._r_of(r) for r in mine]
            pnl = [float(r["net_pnl"] or 0) for r in mine]
            wins = sum(1 for x in pnl if x > 0)
            b = buckets[spec.bucket]
            b["rs"] += rs
            b["pnl"] += pnl
            b["wins"] += wins
            open_rows = [r for r in live_rows if r["strategy"] == spec.id]
            unreal = sum(self._unrealised(r) for r in open_rows if not r["shadow"])
            today_real = sum(float(r["net_pnl"] or 0) for r in mine if (r["exit_ts"] or "") >= start)
            st = self.status_of(spec.id)
            rep = (self.replay.get("strategies") or {}).get(spec.id, {})
            out_specs.append({
                "id": spec.id, "name": spec.name, "bucket": spec.bucket, "family": spec.family, "thesis": spec.thesis,
                "source": spec.source, "kind": spec.kind, "segment": spec.segment, "allow_short": spec.allow_short,
                "status": st.get("status", "ACTIVE"), "multiplier": st.get("multiplier", 1.0), "p_positive": st.get("p_positive"),
                "live": summarize(rs, pnl, wins, len(LIBRARY), cap), "shadow_n": len(shadow),
                "shadow_pnl": round(sum(float(r["net_pnl"] or 0) for r in shadow), 2),
                "today_pnl": round(today_real + unreal, 2), "unrealised": round(unreal, 2),
                "open": len([r for r in open_rows if r["status"] == "OPEN"]), "pending": len([r for r in open_rows if r["status"] != "OPEN"]),
                "replay": rep.get("summary"), "replay_equity": rep.get("equity", [])[-120:]})
        positions = []
        for r in live_rows:
            u = self._unrealised(r)
            positions.append({k: r[k] for k in ("id", "strategy", "bucket", "key", "symbol", "side", "qty", "status", "shadow",
                                                "entry_ts", "entry_px", "stop", "target", "last_px", "signal_ts", "reason")}
                             | {"unrealised": round(u, 2), "r_now": round(u / r["risk_inr"], 3) if r["risk_inr"] else None})
        recent = [{k: r[k] for k in ("id", "strategy", "bucket", "symbol", "side", "qty", "entry_ts", "entry_px", "exit_ts", "exit_px",
                                     "exit_reason", "net_pnl", "r_mult", "net_bps", "shadow", "reason")} for r in closed[:60]]
        return {"asof": _iso(self.clock()), "market_time": t.isoformat(), "session_open": self.session_open(),
                "regime": self.regime, "limits": self.limits, "halted": self.halted_day == t.date().toordinal(),
                "today_pnl": round(self.today_pnl(t), 2), "capital_total": cap * len(LIBRARY), "last_scan": self.last_scan,
                "buckets": {k: summarize(v["rs"], v["pnl"], v["wins"], len(LIBRARY), cap * sum(1 for s in LIBRARY if s.bucket == k))
                            for k, v in buckets.items()},
                "strategies": out_specs, "positions": positions, "recent": recent, "events": list(self.events)[:60],
                "equity": (self.db.kv_get("strat_equity", []) or [])[-250:],
                "replay_asof": self.replay.get("asof"), "replay_bars": self.replay.get("bars"), "demo": self.demo}

    def opportunities(self) -> list[dict]:
        """Set-ups close to a swing trigger on the latest daily close (watch list, not signals)."""
        out = []
        for k, fr in self.frames_d.items():
            if len(fr) < 210:
                continue
            c = fr.c[-1]
            hh, s200, r2, e20, s50 = (fr.ind(n)[-1] for n in ("hhv:250", "sma:200", "rsi:2", "ema:20", "sma:50"))
            bbw = fr.ind("bbw:20")
            if math.isfinite(hh) and 0.97 <= c / hh <= 1.0:
                out.append({"key": k, "symbol": fr.symbol, "setup": "Near 52-week high", "strategy": "BREAKOUT_52W",
                            "detail": f"{100 * (hh / c - 1):.1f}% below the 52-week high {hh:.2f}", "score": float(c / hh)})
            if math.isfinite(s200) and math.isfinite(r2) and c > s200 and r2 < 25:
                out.append({"key": k, "symbol": fr.symbol, "setup": "Pullback in uptrend", "strategy": "RSI2_MR",
                            "detail": f"RSI-2 {r2:.0f} (trigger < 10) above the 200-day average", "score": float(1 - r2 / 100)})
            if math.isfinite(bbw[-1]) and len(fr) > 140 and bbw[-1] <= np.nanmin(bbw[-121:-1]) * 1.05:
                out.append({"key": k, "symbol": fr.symbol, "setup": "Volatility squeeze", "strategy": "SQUEEZE",
                            "detail": f"Bollinger width {bbw[-1]:.3f} at a 6-month low: waiting for a close above the upper band", "score": 0.5})
            if all(map(math.isfinite, (s50, s200, e20))) and c > s50 > s200 and 0 <= c / e20 - 1 <= 0.01:
                out.append({"key": k, "symbol": fr.symbol, "setup": "Trend near 20-day EMA", "strategy": "TREND_PULLBACK",
                            "detail": f"{100 * (c / e20 - 1):.1f}% above the 20-day EMA in an uptrend", "score": 0.6})
        return sorted(out, key=lambda x: -x["score"])[:60]

    def set_limits(self, patch: dict) -> dict:
        for k, v in patch.items():
            if k == "enabled":
                self.limits["enabled"] = bool(v)
            elif k in LIMIT_BOUNDS:
                lo, hi = LIMIT_BOUNDS[k]
                self.limits[k] = float(min(hi, max(lo, float(v))))
        self.db.kv_set("strat_limits", self.limits)
        self.db.audit("strat_limits", None, json.dumps(self.limits))
        return self.limits

    def apply_history(self, recs: dict, run: str) -> dict:
        """Suspend strategies whose long history loses after costs. They keep trading in shadow, so the allocator can
        revive them if live results disagree with history. CANDIDATE results are shown but never auto-promoted."""
        changed = []
        for sid, r in recs.items():
            if sid not in BY_ID or r.get("action") != "SUSPEND":
                continue
            st = dict(self.status_of(sid))
            if st.get("status") == "SUSPENDED":
                continue
            st.update(status="SUSPENDED", multiplier=0.0, suspended_at=_iso(self.clock()), history_note=r.get("evidence", ""))
            self.state[sid] = st
            changed.append(sid)
            self._event("allocator", f"{sid}: suspended from history ({r.get('evidence', '')}); shadow trading continues", strategy=sid)
        self.db.kv_set("strat_state", self.state)
        self.db.audit("strat_apply_history", run, json.dumps({"suspended": changed}))
        return {"suspended": changed, "candidates": [k for k, v in recs.items() if v.get("action") == "CANDIDATE"],
                "run": run, "note": "Candidates are not promoted automatically."}

    def reset(self) -> None:
        self.db.reset_strat()
        for k in ("strat_state", "strat_rebal_month", "strat_equity", "strat_swing_day"):
            self.db.kv_set(k, {} if k != "strat_equity" else [])
        self.state, self.rebal_month, self.swing_day = {}, {}, 0
        self.events.clear()
        self.db.audit("strat_reset", None, "paper strategy book reset by the owner")
