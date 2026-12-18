"""The CIO desk service behind #/cio (ideas #3, #23, #28, #40, #42, #43, #46, #47, #48; triage in triage.py).

Hooks from the Master AI paper fund, each wrapped by the fund so it can never raise into it:

* ``on_decision(rec)``: every decision and every later status change (working -> filled / missed / cancelled) is queued
  and written to data/cio.db by a worker thread (the fund keeps only its last 600 decisions in memory);
* ``on_open(t, p, rec, book)``: entry lineage, a fingerprint of the daily history the decision used, stale-input flags
  and the market context at the fill;
* ``allocate(p, sz, nav, book)``: the overlap verdict for a sized proposal. Shadow by default: recorded with the
  decision and scored later, not enforced; the owner can switch it to enforce (live book only) or off.

The background loop flushes the queues, replays counterfactuals once a session's decisions are complete, and re-checks
entry lineage whenever the history store refreshes. Views compute on demand in worker threads from snapshots taken on
the event loop. Research and paper only: nothing in this package can place, change or cancel an order.
"""
from __future__ import annotations

import asyncio
import logging
import math
import time
from collections import defaultdict, deque
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from ..masterai.agents import INDEX_KEY, VIX_KEY, side_dict
from ..masterai.evidence import clustered_t
from ..strategies.library import LIBRARY
from ..tangirala.derivs import expiry_ts
from . import attrib as A
from . import hedgelab as H
from . import lineage as L
from . import overlap as O
from . import stoplab as SL
from . import surface as SV
from . import thesis as TH
from .store import CioStore
from .triage import triage_view

log = logging.getLogger(__name__)
IST_S = 19800
YEAR_S = 365.0 * 86400.0
INDEX_UNDS = ("NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY", "SENSEX", "NIFTYNXT50", "BANKEX")
# Locked arbitrage: one underlying against itself (synthetic vs future, cash vs future), so the net delta is zero by
# construction and the P&L to expiry is the lock; interim marks move with the basis, not with the market. Dhan's chain
# IVs are implied from spot, so a conversion's call and put at one strike carry different vols (7% vs 17% on MIDCPNIFTY,
# 2026-12-18) and the legs' deltas would leave a phantom Rs 3 L net delta. Left out of directional risk and listed.
LOCKED = ("PARITY", "CARRY")
LOCKED_NOTE = ("Locked arbitrage (PARITY, CARRY) is left out: synthetic or cash against the same underlying's future "
               "nets to zero delta by construction; its P&L to expiry is the lock and interim marks move with the basis.")
MODES = ("off", "shadow", "enforce")
LIB_SWING = frozenset(s.id for s in LIBRARY if s.bucket != "intraday" and s.kind != "rebalance")
CF_WINDOW_DAYS = 40
LINEAGE_AFTER_CLOSE_DAYS = 10


def ist_iso(ts: float) -> str:
    return datetime.fromtimestamp(float(ts) + IST_S, timezone.utc).date().isoformat()


def ist_minute(ts: float) -> int:
    return int(((float(ts) + IST_S) % 86400) // 60)


def ist_weekday(ts: float) -> int:
    return datetime.fromtimestamp(float(ts) + IST_S, timezone.utc).weekday()


def day_t_of(ts: float) -> int:
    """UTC-midnight epoch of the IST trading date of ``ts`` (the daily-bar time convention)."""
    return int((float(ts) + IST_S) // 86400) * 86400


def clean(x):
    """JSON-safe copy: numpy scalars to Python, non-finite floats to None (the API never sends NaN)."""
    if isinstance(x, dict):
        return {str(k): clean(v) for k, v in x.items()}
    if isinstance(x, (list, tuple, set, deque)):
        return [clean(v) for v in x]
    if isinstance(x, np.ndarray):
        return [clean(v) for v in x.tolist()]
    if isinstance(x, (bool, np.bool_)):
        return bool(x)
    if isinstance(x, (int, np.integer)):
        return int(x)
    if isinstance(x, (float, np.floating)):
        v = float(x)
        return v if math.isfinite(v) else None
    if x is None or isinstance(x, str):
        return x
    return str(x)


def merge5(hist: np.ndarray | None, live: list | None) -> np.ndarray | None:
    """5-minute bars from the history store plus the board's live bars (live wins on the same bar start)."""
    rows: dict[float, list] = {}
    if hist is not None and len(hist):
        for r in hist:
            rows[float(r[0])] = [float(x) for x in r[:6]]
    for r in live or []:
        rows[float(r[0])] = [float(x) if x is not None else np.nan for x in list(r)[:6]]
    if not rows:
        return None
    return np.asarray([rows[k] for k in sorted(rows)], float)


class CioDesk:
    FLUSH_S = 15.0
    CF_EVERY_S = 600.0
    RECALL_EVERY_S = 1800.0
    BOOK_TTL = 60.0
    VIEW_TTL = 60.0

    def __init__(self, fund, data_dir: Path | str, *, isolated: bool = False, wall=time.time) -> None:
        self.fund, self.wall = fund, wall
        self.store = CioStore(":memory:" if isolated else Path(data_dir) / "cio.db")
        self._dq: dict[str, dict] = {}
        self._lq: list[dict] = []
        self._book_cache: tuple[float, dict | None] = (0.0, None)
        self._alloc_memo: dict[tuple, tuple[float, dict]] = {}
        self._views: dict[str, tuple[float, dict]] = {}
        self.state: dict = {"started": None, "flushes": 0, "rows": 0, "cf_last": None, "cf_rows": 0, "recall_last": None,
                            "recall_asof": None, "allocs": 0}
        self.errors: deque = deque(maxlen=30)

    # ================================================================== settings
    @property
    def mode(self) -> str:
        m = (getattr(self.fund, "settings", None) or {}).get("overlap_allocator", "shadow")
        return m if m in MODES else "shadow"

    def _err(self, where: str, exc: BaseException) -> None:
        self.errors.append({"ts": self.wall(), "where": where, "error": f"{type(exc).__name__}: {exc}"[:240]})
        log.warning("cio desk %s failed: %s", where, exc)

    # ================================================================== hooks (called on the event loop by the fund)
    def on_decision(self, rec: dict) -> None:
        did = rec.get("did")
        if not did:
            return
        ts = float(rec.get("ts") or self.wall())
        st, why = rec.get("status"), rec.get("why")
        keep = {k: rec.get(k) for k in ("thesis", "p", "p_post", "p_meta", "b", "b_used", "edge_r", "edge_claim", "edge_basis",
                                        "hurdle", "mode", "notional", "capped", "kelly", "rl")}
        if isinstance(keep.get("thesis"), str):
            keep["thesis"] = keep["thesis"][:400]
        keep["cost_total"] = (rec.get("cost") or {}).get("total")
        self._dq[did] = clean({"did": did, "ts": ts, "day": ist_iso(ts), "agent": rec.get("agent"), "sym": rec.get("sym"),
                               "structure": rec.get("structure"), "dir": rec.get("dir"), "book": rec.get("book"),
                               "lic": rec.get("lic"), "status": st, "why": why, "cat": A.category(st, why),
                               "edge_net": rec.get("edge_net"), "cost_r": rec.get("cost_r"), "n": rec.get("n"),
                               "risk_inr": rec.get("risk_inr"), "alloc": rec.get("alloc"), "snap": rec.get("_snap"),
                               "rec": keep, "ts_done": rec.get("ts_done")})

    def on_open(self, t, p, rec: dict, book: str) -> None:
        f = self.fund
        inst = p.legs[0].inst
        spot_key = inst.get("spot_key") or inst["key"]
        ts = float(t.opened or rec.get("ts") or self.wall())
        eday = day_t_of(ts) // 86400
        daily = f.hist.daily.get(spot_key)
        fp = L.fingerprint(daily, eday)
        flags = L.stale_flags(daily, f.hist.daily.get(INDEX_KEY), eday)
        nrow = f.board.by_key.get(INDEX_KEY)
        vrow = f.board.by_key.get(VIX_KEY)
        ctx = {"nifty": float(nrow.last) if nrow is not None and nrow.last else None,
               "vix": float(vrow.last) if vrow is not None and vrow.last else None,
               "regime": (f.regime or {}).get("label"), "beta": f.betas.get(inst["und"]),
               "srcs": [lg.src for lg in p.legs], "hist_asof": f.hist.asof.get("daily"), "did": rec.get("did"),
               "alloc": (rec.get("alloc") or {}).get("action")}
        self._lq.append(clean({"book": book, "trade_id": t.id, "ts": ts, "agent": t.agent, "sym": t.sym, "und": inst["und"],
                               "spot_key": spot_key, "fp": fp["fp"], "bars": fp["bars"], "last_bar": fp["last_bar"],
                               "flags": flags, "ctx": ctx, "status": "OK" if fp["bars"] else "NONE", "diff": None,
                               "checked_ts": ts}))

    def _book_inputs(self, now: float) -> dict:
        ts, cached = self._book_cache
        if cached is not None and now - ts < self.BOOK_TTL:
            return cached
        f = self.fund
        ex = f.exposure(exclude=LOCKED)
        bw, labels = {}, {}
        for und, v in (ex.get("by_und_net") or {}).items():
            u = f.board.derivs.get(und)
            if u is None or v is None or not v:
                continue
            bw[u.spot_key] = bw.get(u.spot_key, 0.0) + float(v)
            labels[u.spot_key] = und
        out = {"w": bw, "labels": labels, "unknown": ex.get("net_unknown") or [], "locked": self._locked()}
        self._book_cache = (now, out)
        return out

    def _locked(self) -> list[dict]:
        """The live book's open locked-arbitrage packages, left out of directional risk."""
        return [{"trade_id": t.id, "agent": t.agent, "sym": t.sym, "structure": t.structure}
                for t in self.fund.book.open_trades() if t.structure in LOCKED]

    def allocate(self, p, sz: dict, nav: float, book: str) -> dict | None:
        """Overlap verdict for a sized proposal (cheap: cached book inputs, memo per underlying and size bucket)."""
        mode = self.mode
        if mode == "off":
            return None
        now = self.wall()
        n = int(sz.get("n") or 0)
        st = p.structure
        unds: dict[str, float] = {}
        opt = False
        for lg in p.legs:
            i = lg.inst
            if i["kind"] in ("EQ", "FUT"):
                unds[i["und"]] = unds.get(i["und"], 0.0) + (1 if lg.side == "buy" else -1) * lg.units * n * float(lg.ref)
            else:
                opt = True
        if st in O.NEUTRAL:
            v = {"action": "add", "why": "market-neutral structure: no directional overlap to judge"}
        elif opt or st in O.OPTIONS:
            v = {"action": "n/a", "why": "option structure: delta-adjusted overlap not judged"}
        elif len(unds) != 1:
            v = {"action": "n/a", "why": "multi-underlying structure: judged leg by leg by the risk manager, not here"}
        else:
            und, inr = next(iter(unds.items()))
            u = self.fund.board.derivs.get(und)
            if u is None or not inr:
                v = {"action": "n/a", "why": "underlying not in the derivatives universe"}
            else:
                key = (u.spot_key, st, int(math.copysign(1, inr)), int(abs(inr) // 25_000))
                hit = self._alloc_memo.get(key)
                if hit and now - hit[0] < self.BOOK_TTL:
                    v = hit[1]
                else:
                    bi = self._book_inputs(now)
                    v = O.judge(book_w=bi["w"], cand=u.spot_key, cand_inr=inr, structure=st, daily=self.fund.hist.daily,
                                ref=self.fund.hist.daily.get(INDEX_KEY), nav=nav, labels={**bi["labels"], u.spot_key: und})
                    v = clean({**v, "cand_inr": round(inr, 0)})
                    self._alloc_memo[key] = (now, v)
                    if len(self._alloc_memo) > 2000:
                        self._alloc_memo = {k: x for k, x in self._alloc_memo.items() if now - x[0] < self.BOOK_TTL}
        self.state["allocs"] += 1
        return {**v, "mode": mode, "enforced": mode == "enforce" and book == "live" and v.get("action") in ("veto", "trim")}

    # ================================================================== background loop
    async def run(self, stop: asyncio.Event) -> None:
        self.state["started"] = self.wall()
        last_cf = last_recall = 0.0
        while not stop.is_set():
            try:
                await self.flush()
                now = self.wall()
                if now - last_cf >= self.CF_EVERY_S:
                    last_cf = now
                    await self.cf_cycle()
                asof = self.fund.hist.asof.get("daily")
                if now - last_recall >= self.RECALL_EVERY_S or asof != self.state["recall_asof"]:
                    last_recall = now
                    await self.recall_cycle()
            except Exception as exc:                       # the desk must never stop the gateway
                self._err("loop", exc)
            try:
                await asyncio.wait_for(stop.wait(), timeout=self.FLUSH_S)
            except asyncio.TimeoutError:
                pass
        try:
            await self.flush()
        except Exception as exc:
            self._err("final flush", exc)

    async def flush(self) -> None:
        if self._dq:
            rows, self._dq = list(self._dq.values()), {}
            await asyncio.to_thread(self.store.upsert_decisions, rows)
            self.state["rows"] += len(rows)
            self.state["flushes"] += 1
        if self._lq:
            lin, self._lq = self._lq, []
            for rec in lin:
                await asyncio.to_thread(self.store.put_lineage, rec)

    # ------------------------------------------------------------------ data helpers (event loop)
    def _today_bar(self, key: str) -> tuple[int, tuple, bool] | None:
        """(bar time, (o, h, l, c, v), full) of the board row's last session, if the row has traded. A row re-seeded
        after a restart can carry the last price without the session's open (seen 2026-12-18): the open is then the
        first 5-minute bar of that session, else the last price, and ``full`` is False. The close, which the rules
        read, is always the live last price."""
        r = self.fund.board.by_key.get(key)
        if r is None or not r.last or not r.ts:
            return None
        bt, last = day_t_of(r.ts), float(r.last)
        o, full = r.op, bool(r.op)
        if not o:
            for b in getattr(r, "b5", None) or ():
                if day_t_of(b[0]) == bt and b[1]:
                    o = b[1]
                    break
        o = float(o or last)
        hi, lo = max(float(r.hi or last), last, o), min(float(r.lo or last), last, o)
        return bt, (o, hi, lo, last, float(r.vol or 0.0)), full

    def daily_with_live(self, key: str) -> np.ndarray | None:
        """History-store daily bars with the board's latest session put in place (today, or a session Dhan has not yet
        published as a daily candle). A published candle is never replaced by a partial live bar."""
        a = self.fund.hist.daily.get(key)
        tb = self._today_bar(key)
        if tb is None:
            return a
        bt, bar, full = tb
        if a is None or not len(a):
            return np.asarray([[bt, *bar]], float)
        last_t = float(a[-1, 0])
        if last_t > bt or (last_t == bt and not full):
            return a
        return np.vstack([a[a[:, 0] < bt], np.asarray([bt, *bar], float)])

    def _b5(self, key: str) -> list:
        r = self.fund.board.by_key.get(key)
        return [list(b) for b in r.b5] if r is not None and getattr(r, "b5", None) else []

    # ------------------------------------------------------------------ counterfactual replay
    async def cf_cycle(self) -> int:
        """Replay every decision of complete sessions that has no final counterfactual yet (one per opportunity)."""
        now = self.wall()
        today = ist_iso(now)
        done_today = ist_minute(now) >= 15 * 60 + 40 or ist_weekday(now) >= 5
        await self.flush()
        rows = await asyncio.to_thread(self.store.decisions, now - CF_WINDOW_DAYS * 86400, 200000, (None, "running"))
        rows = [r for r in rows if r.get("day") and (r["day"] < today or (done_today and r["day"] == today))]
        if not rows:
            return 0
        groups: dict[tuple, list] = defaultdict(list)
        for r in rows:
            groups[A.group_key(r)].append(r)
        reps = {k: A.representative(v) for k, v in groups.items()}
        keys = set()
        for rep in reps.values():
            legs = (rep.get("snap") or {}).get("legs") or []
            if len(legs) == 1 and legs[0].get("spot_key"):
                keys.add(legs[0]["spot_key"])
        daily = {k: self.daily_with_live(k) for k in keys}
        live5 = {k: self._b5(k) for k in keys}
        intra = self.fund.hist.intra
        nav = float(self.fund.book.nav())

        def work() -> int:
            out = []
            for k, members in groups.items():
                rep = reps[k]
                legs = (rep.get("snap") or {}).get("legs") or []
                sk = legs[0].get("spot_key") if len(legs) == 1 else None
                bars5 = merge5(intra.get(sk), live5.get(sk)) if sk and rep.get("structure") == "EQ_MIS" else None
                try:
                    state, cf = A.counterfactual(rep, bars5, daily.get(sk) if sk else None, nav=nav, library=LIB_SWING)
                except Exception as exc:                   # one bad record must not stop the replay
                    state, cf = "na", {"why": f"replay error: {type(exc).__name__}: {exc}"[:200]}
                prev = rep.get("cf") or {}
                cats: dict[str, int] = dict(prev.get("cats") or {})
                if not prev.get("repeats"):
                    for m in members:
                        cats[m.get("cat") or "other"] = cats.get(m.get("cat") or "other", 0) + 1
                cf = {**cf, "repeats": prev.get("repeats") or len(members), "cats": cats}
                out.append((rep["did"], clean(cf), state, now))
                for m in members:
                    if m["did"] != rep["did"]:
                        out.append((m["did"], {"rep": rep["did"]}, "dup", now))
            self.store.set_cf(out)
            return len(out)

        n = await asyncio.to_thread(work)
        self.state["cf_last"], self.state["cf_rows"] = now, self.state["cf_rows"] + n
        self._views.pop("attribution", None)
        return n

    # ------------------------------------------------------------------ lineage recall
    async def recall_cycle(self) -> int:
        await self.flush()
        now = self.wall()
        asof = self.fund.hist.asof.get("daily")
        daily = self.fund.hist.daily
        rows = await asyncio.to_thread(self.store.lineage)
        open_ids = {(name, t.id) for name, t in self.fund._open_all()}

        def work() -> list:
            events = []
            for r in rows:
                if (r["book"], r["trade_id"]) not in open_ids and now - float(r.get("ts") or now) > LINEAGE_AFTER_CLOSE_DAYS * 86400:
                    continue
                if not r.get("bars"):
                    continue
                cmp = L.compare(r["bars"], daily.get(r["spot_key"]))
                prev = r.get("status")
                self.store.update_lineage_check(r["book"], r["trade_id"], cmp["status"],
                                                clean({k: v for k, v in cmp.items() if k != "status"}), now)
                if cmp["status"] not in ("OK", prev):
                    self.store.add_recall_event(now, r["book"], r["trade_id"], r["sym"], cmp["status"], cmp["summary"],
                                                clean({"changed": cmp.get("changed"), "missing": cmp.get("missing")}))
                    events.append((r, cmp))
            return events

        events = await asyncio.to_thread(work)
        for r, cmp in events:
            try:
                self.fund._event("recall", f"Data recall: {r['sym']} trade #{r['trade_id']} ({r['book']}) - {cmp['status']}: "
                                           f"{cmp['summary']}. Re-check the thesis.", agent=r.get("agent") or "",
                                 trade_id=r["trade_id"], book=r["book"])
            except Exception as exc:
                self._err("recall event", exc)
        self.state["recall_asof"], self.state["recall_last"] = asof, now
        return len(events)

    # ================================================================== views
    def _cached(self, name: str, ttl: float | None = None):
        hit = self._views.get(name)
        if hit and self.wall() - hit[0] < (ttl or self.VIEW_TTL):
            return hit[1]
        return None

    def _put(self, name: str, data: dict) -> dict:
        self._views[name] = (self.wall(), data)
        return data

    def state_view(self) -> dict:
        return clean({"mode": self.mode, **self.state, "decisions_stored": self.store.decision_count(),
                      "queued": len(self._dq), "errors": list(self.errors)[-10:], "lib_swing": sorted(LIB_SWING)})

    def triage(self) -> dict:
        return triage_view()

    # ------------------------------------------------------------------ thesis book (#46, #43, attention)
    def _snap_trades(self) -> list[dict]:
        out = []
        for name, t in self.fund._open_all():
            legs = []
            for lg in t.open_legs():
                legs.append({"key": lg.key, "inst": dict(lg.inst), "kind": lg.inst["kind"], "product": lg.inst["product"],
                             "und": lg.inst["und"], "qty": lg.qty, "avg": lg.avg, "mark": lg.mark, "expiry": lg.inst.get("expiry"),
                             "strike": lg.inst.get("strike"), "sym": lg.inst.get("sym"), "spot_key": lg.inst.get("spot_key")})
            out.append({"id": t.id, "book": name, "agent": t.agent, "sym": t.sym, "structure": t.structure, "side": t.side,
                        "opened": t.opened, "thesis": t.thesis, "plan": dict(t.plan or {}), "p": dict(t.p or {}),
                        "features": dict(t.features or {}), "risk_inr": t.risk_inr, "net": t.net(), "p_win": t.p_win, "legs": legs})
        return out

    async def thesis(self) -> dict:
        hit = self._cached("thesis", 20)
        if hit is not None:
            return hit
        f = self.fund
        trades = self._snap_trades()
        now = self.wall()
        unds = {lg["und"] for t in trades for lg in t["legs"]}
        keys = {}
        for und in unds:
            u = f.board.derivs.get(und)
            if u is not None:
                keys[und] = u.spot_key
        daily = {k: self.daily_with_live(k) for k in set(keys.values()) | {INDEX_KEY}}
        liq = {}
        quotes = {}
        for t in trades:
            for lg in t["legs"]:
                if lg["kind"] in ("EQ", "FUT"):
                    try:
                        liq[lg["key"]] = f._liq_stats(lg["inst"])
                    except Exception:
                        liq[lg["key"]] = (None, None)
                else:
                    try:
                        quotes[lg["key"]] = f._chain_side(lg["inst"])[0]
                    except Exception:
                        quotes[lg["key"]] = None
        industry = {}
        uni = getattr(getattr(f.board, "universe", None), "stocks", {})
        for und, k in keys.items():
            sm = uni.get(k) if isinstance(uni, dict) else None
            industry[und] = (getattr(sm, "industry", None) or "") if und not in INDEX_UNDS else ""
        nrow = f.board.by_key.get(INDEX_KEY)
        mark_nifty = float(nrow.last) if nrow is not None and nrow.last else None
        betas = dict(f.betas)
        regime = f._live_regime()
        lin = await asyncio.to_thread(self.store.lineage)
        lin_map = {(r["book"], r["trade_id"]): r for r in lin}

        def work() -> dict:
            held_ind: dict[str, set] = defaultdict(set)
            for t in trades:
                if t["book"] == "live":
                    for lg in t["legs"]:
                        if industry.get(lg["und"]):
                            held_ind[industry[lg["und"]]].add(lg["und"])
            nd = daily.get(INDEX_KEY)
            n_days = (nd[:, 0] // 86400).astype(np.int64) if nd is not None and len(nd) else np.zeros(0, np.int64)
            today = day_t_of(now) // 86400
            cards = []
            for t in trades:
                exits = []
                for lg in t["legs"]:
                    adv, sigma = liq.get(lg["key"], (None, None))
                    crowd = len(held_ind.get(industry.get(lg["und"]) or "", set())) if t["book"] == "live" else 1
                    e = TH.leg_exit(lg, adv, sigma, max(crowd, 1), quotes.get(lg["key"]))
                    exits.append(clean({**e, "sym": lg["sym"], "kind": lg["kind"]}))
                ed = day_t_of(t["opened"]) // 86400 if t.get("opened") else today
                lrec = lin_map.get((t["book"], t["id"]))
                nifty_entry, src = None, None
                if lrec and (lrec.get("ctx") or {}).get("nifty"):
                    nifty_entry, src = float(lrec["ctx"]["nifty"]), "NIFTY at the fill (recorded)"
                elif len(n_days):
                    i = np.nonzero(n_days == ed)[0]
                    if len(i):
                        nifty_entry, src = float(nd[i[0], 4]), "NIFTY close of the entry day (trade opened before the desk recorded it)"
                sk = keys.get(t["legs"][0]["und"]) if t["legs"] else None
                a = daily.get(sk) if sk else None
                closes, eidx = None, None
                if a is not None and len(a):
                    closes = a[:, 4]
                    dd = (a[:, 0] // 86400).astype(np.int64)
                    j = np.nonzero(dd <= ed)[0]
                    eidx = int(j[-1]) if len(j) else 0
                since = int(np.sum((n_days > ed) & (n_days <= today))) if len(n_days) else 0
                lin_out = None
                if lrec:
                    lin_out = {"status": lrec.get("status"), "fp": lrec.get("fp"), "last_bar": lrec.get("last_bar"),
                               "flags": lrec.get("flags") or [], "summary": (lrec.get("diff") or {}).get("summary"),
                               "checked_ts": lrec.get("checked_ts")}
                beta = betas.get(t["legs"][0]["und"]) if t["legs"] else None
                c = TH.card(t, mark_nifty=mark_nifty, nifty_entry=nifty_entry, beta=beta, closes=closes, entry_idx=eidx,
                            exits=exits, lineage=lin_out, regime_now=regime, today=today, sessions_since=since)
                c["nifty_entry_src"] = src
                cards.append(c)
            book = TH.book_view(cards)
            return clean({"ts": now, "cards": cards, "book": book, "mark_nifty": mark_nifty,
                          "note": "Market-explained P&L = position x beta x NIFTY move since entry; the residual is what the idea "
                                  "added (or lost) beyond the market. Exit costs are estimates, not quotes."})

        return self._put("thesis", await asyncio.to_thread(work))

    # ------------------------------------------------------------------ allocation (#40)
    async def allocation(self) -> dict:
        hit = self._cached("allocation", 60)
        if hit is not None:
            return hit
        f = self.fund
        now = self.wall()
        bi = self._book_inputs(now)
        daily = f.hist.daily
        nav = float(f.book.nav())
        await self.flush()
        recent = await asyncio.to_thread(self.store.decisions, now - CF_WINDOW_DAYS * 86400, 60000)
        closed = await asyncio.to_thread(f._closed_both, 5000)
        open_r = {(name, t.id): (t.net() / t.risk_inr if t.risk_inr else None) for name, t in f._open_all()}

        def work() -> dict:
            names = sorted(bi["w"])
            R, kept, mret = O.aligned_returns(daily, names, daily.get(INDEX_KEY))
            w = np.array([bi["w"][k] for k in kept]) if kept else np.zeros(0)
            risk = O.book_risk(w, R, kept, mret, bi["labels"]) if kept else {"sigma": 0.0, "rows": [], "clusters": []}
            dropped = [bi["labels"].get(k, k) for k in names if k not in kept]
            with_alloc = [d for d in recent if d.get("alloc")]
            last = [{"ts": d["ts"], "agent": d["agent"], "sym": d["sym"], "structure": d["structure"], "book": d["book"],
                     "status": d["status"], "action": d["alloc"].get("action"), "why": d["alloc"].get("why"),
                     "rho": d["alloc"].get("rho"), "d_sigma": d["alloc"].get("d_sigma"), "share_after": d["alloc"].get("share_after"),
                     "enforced": d["alloc"].get("enforced")} for d in with_alloc[:150]]
            # shadow scorecard: realised R of taken trades and replayed R of the rest, by the allocator's verdict
            actual = {(r["book"], int(r["id"])): r.get("r") for r in closed}
            by: dict[str, dict[str, list]] = defaultdict(lambda: {"taken_r": [], "taken_days": [], "open": 0, "cf_r": [], "cf_days": []})
            for d in A.opportunities(with_alloc):
                act = (d.get("alloc") or {}).get("action") or "n/a"
                g = by[act]
                if d.get("outcome") == A.TAKEN:
                    m = A.TRADE_RE.search(d.get("why") or "")
                    if m:
                        k = (d.get("book") or "live", int(m.group(1)))
                        if actual.get(k) is not None:
                            g["taken_r"].append(float(actual[k]))
                            g["taken_days"].append(d.get("day"))
                        elif k in open_r:
                            g["open"] += 1
                elif d.get("cf_state") == "final" and (d.get("cf") or {}).get("r") is not None:
                    g["cf_r"].append(float(d["cf"]["r"]))
                    g["cf_days"].append(d.get("day"))
            score = []
            for act, g in by.items():
                tk = clustered_t(g["taken_r"], g["taken_days"]) if g["taken_r"] else None
                cf = clustered_t(g["cf_r"], g["cf_days"]) if g["cf_r"] else None
                score.append({"action": act, "taken_n": len(g["taken_r"]), "taken_mean_r": tk["mean"] if tk else None,
                              "taken_t": A.shown_t(tk), "open": g["open"], "replayed_n": len(g["cf_r"]),
                              "replayed_mean_r": cf["mean"] if cf else None, "replayed_t": A.shown_t(cf)})
            score.sort(key=lambda x: ["veto", "trim", "add", "n/a"].index(x["action"]) if x["action"] in ("veto", "trim", "add", "n/a") else 9)
            return clean({"ts": now, "mode": self.mode, "nav": nav, "risk": risk, "dropped": dropped, "unknown": bi["unknown"],
                          "locked": bi.get("locked") or [], "locked_note": LOCKED_NOTE, "recent": last, "scorecard": score,
                          "limits": {"rho_same": O.RHO_SAME, "cluster_max": O.CLUSTER_MAX, "beta_max": O.BETA_MAX,
                                     "share_trim": O.SHARE_TRIM, "share_target": O.SHARE_TARGET},
                          "note": "Shadow mode records a verdict on every sized proposal without changing it. The scorecard "
                                  "compares what the trades the allocator would veto actually earned against the ones it "
                                  "would add; enforce it only if the vetoed group keeps losing."})

        return self._put("allocation", await asyncio.to_thread(work))

    # ------------------------------------------------------------------ hedge lab (#47)
    def _chain_for(self, sym: str, exp: str | None = None) -> dict | None:
        od = self.fund.optdesk
        u = od.unds.get(sym) if hasattr(od, "unds") else None
        if u is None:
            return None
        exp = exp or od.front(u)
        ch = od.chains.get((sym, exp)) if exp else None
        if not ch:
            return None
        rows = [(float(k), side_dict(c), side_dict(p)) for k, c, p in ch["rows"]]
        return {"rows": rows, "exp": exp, "exp_ts": expiry_ts(exp), "now": self.wall(), "lot": u.lot, "ts": ch.get("ts"),
                "spot": (ch.get("sum") or {}).get("spot")}

    def _fut_of(self, sym: str) -> dict | None:
        u = self.fund.board.derivs.get(sym)
        if u is None:
            return None
        for fu in u.futs:
            r = self.fund.board.by_key.get(fu.key)
            if r is not None and r.last:
                return {"price": float(r.last), "lot": int(fu.lot), "expiry": fu.expiry, "key": fu.key}
        return None

    async def hedge(self) -> dict:
        hit = self._cached("hedge", 60)
        if hit is not None:
            return hit
        f = self.fund
        now = self.wall()
        legs, spots, w = [], {}, {}
        locked = self._locked()
        skip = {x["trade_id"] for x in locked}
        no_spot: set[str] = set()
        for lg in f.book.legs():
            if not lg.qty or lg.trade_id in skip:
                continue
            s = f.spot_of(lg.inst)
            if not s:
                no_spot.add(lg.inst.get("und") or lg.key)       # e.g. a stock row not yet seeded after a restart
                continue
            spots[lg.inst["und"]] = s
            inst = dict(lg.inst)
            if inst.get("expiry"):
                inst["exp_ts"] = expiry_ts(inst["expiry"])
            iv = f.leg_iv.get(lg.key)
            legs.append({"inst": inst, "qty": lg.qty, "mark": lg.mark, "iv": iv,
                         "basis_ratio": (lg.mark / s) if inst["kind"] == "FUT" and lg.mark else 1.0})
            if inst["kind"] in ("EQ", "FUT") and inst["und"] not in INDEX_UNDS:
                w[inst["und"]] = w.get(inst["und"], 0.0) + lg.qty * (lg.mark or lg.avg)
        betas = dict(f.betas)
        nk = f.board.derivs.get("NIFTY")
        bk = f.board.derivs.get("BANKNIFTY")
        closes = {und: f.hist.closes(f.board.derivs[und].spot_key) for und in w if und in f.board.derivs}
        nc = f.hist.closes(INDEX_KEY)
        bc = f.hist.closes(bk.spot_key) if bk else None
        nrow = f.board.by_key.get(INDEX_KEY)
        vrow = f.board.by_key.get(VIX_KEY)
        chain = self._chain_for("NIFTY")
        mk = {"NIFTY": {"spot": float(nrow.last) if nrow is not None and nrow.last else (chain or {}).get("spot"),
                        "lot": int(nk.lot) if nk else (chain or {}).get("lot"), "fut": self._fut_of("NIFTY"), "chain": chain,
                        "beta_vs_nifty": 1.0},
              "BANKNIFTY": {"fut": self._fut_of("BANKNIFTY"), "beta_vs_nifty": betas.get("BANKNIFTY") or 1.0}}
        idx_betas = {u: (1.0 if u == "NIFTY" else float(betas.get(u) or 1.0)) for u in INDEX_UNDS}
        vix0 = float(vrow.last) if vrow is not None and vrow.last else None
        rate = f.rate

        def work() -> dict:
            n = 120
            book_ret, scale = None, 0.0
            series = []
            for und, val in w.items():
                c = closes.get(und)
                if c is None or len(c) < n + 1:
                    series = []
                    break
                series.append(val * np.diff(c[-(n + 1):]) / c[-(n + 1):-1])
            if series:
                scale = sum(abs(v) for v in w.values())
                book_ret = np.sum(series, axis=0) / scale if scale else None
            for name, c in (("NIFTY", nc), ("BANKNIFTY", bc)):
                if c is not None and len(c) >= n + 1:
                    mk[name]["returns"] = np.diff(c[-(n + 1):]) / c[-(n + 1):-1]
            book = {"legs": legs, "spots": spots, "betas": {**betas, **idx_betas}, "index_unds": set(INDEX_UNDS),
                    "index_betas": idx_betas, "returns": book_ret, "ret_scale": scale}
            if not legs:
                return {"ts": now, "empty": True, "locked": locked, "locked_note": LOCKED_NOTE, "no_spot": sorted(no_spot),
                        "note": "no directional live position has a live spot price"}
            q_of = lambda x: 0.012 if x["inst"].get("index") else 0.01      # noqa: E731
            out = H.lab(book, mk, now, rate, 0.012, q_of, vix0)
            out["ts"] = now
            out["chain_age_s"] = round(now - chain["ts"], 1) if chain and chain.get("ts") else None
            out["locked"], out["locked_note"], out["no_spot"] = locked, LOCKED_NOTE, sorted(no_spot)
            return clean(out)

        return self._put("hedge", await asyncio.to_thread(work))

    # ------------------------------------------------------------------ attribution (#42) and decay (#23)
    async def attribution(self, days: int = 30) -> dict:
        key = f"attribution:{days}"
        hit = self._cached(key, 60)
        if hit is not None:
            return hit
        f = self.fund
        now = self.wall()
        await self.flush()
        rows = await asyncio.to_thread(self.store.decisions, now - days * 86400, 200000, ("final", "running", "na", None))
        closed = await asyncio.to_thread(f._closed_both, 5000)

        def work() -> dict:
            opps = A.opportunities(rows)
            for o in opps:
                cf = o.get("cf") or {}
                if cf.get("repeats"):
                    o["repeats"] = cf["repeats"]
                    o["cats_seen"] = cf.get("cats") or o.get("cats_seen")
            summ = A.summarize_cf(opps)
            actual = {(r["book"], int(r["id"])): r.get("r") for r in closed if r.get("r") is not None}
            cal = A.calibration(opps, actual)
            outcome_n: dict[str, int] = defaultdict(int)
            decisions_n: dict[str, int] = defaultdict(int)
            for o in opps:
                outcome_n[o.get("outcome") or "other"] += 1
                for c, k in (o.get("cats_seen") or {}).items():
                    decisions_n[c or "other"] += int(k)
            recent = []
            for o in opps[:250]:
                cf = o.get("cf") or {}
                recent.append({"ts": o["ts"], "day": o.get("day"), "agent": o.get("agent"), "sym": o.get("sym"),
                               "structure": o.get("structure"), "dir": o.get("dir"), "book": o.get("book"), "lic": o.get("lic"),
                               "outcome": o.get("outcome"), "why": o.get("why"), "repeats": o.get("repeats"),
                               "edge_net": o.get("edge_net"), "cost_r": o.get("cost_r"), "cf_state": o.get("cf_state"),
                               "r": cf.get("r"), "r_best": cf.get("r_best"), "r_worst": cf.get("r_worst"), "exit": cf.get("exit"),
                               "method": cf.get("method"), "cf_why": cf.get("why"), "alloc": (o.get("alloc") or {}).get("action")})
            first = min((r["ts"] for r in rows), default=None)
            return clean({"ts": now, "days": days, "first_ts": first, "decisions": len(rows), "opportunities": len(opps),
                          "by_outcome": dict(outcome_n), "decisions_by_cat": dict(decisions_n), **summ, "calibration": cal,
                          "recent": recent,
                          "method": "Repeated decisions on the same idea the same day count once. Rejected ideas are replayed "
                                    "with the agent's own plan on later bars at three entry prices (decision price, the quote "
                                    "crossed, plus 2x slippage), net of charges. Gates need |t| >= 2 clustered by day over 5+ "
                                    "sessions before a verdict. Option and multi-leg ideas: N/A (no option price history)."})

        return self._put(key, await asyncio.to_thread(work))

    async def decay(self, days: int = 60) -> dict:
        key = f"decay:{days}"
        hit = self._cached(key, 120)
        if hit is not None:
            return hit
        f = self.fund
        now = self.wall()
        since = now - days * 86400
        closed = [r for r in await asyncio.to_thread(f._closed_both, 5000) if (r.get("closed") or 0) >= since]
        lab = f.lab or {}
        keys = set()
        for r in closed:
            u = f.board.derivs.get(r["sym"])
            if u is not None:
                keys.add(u.spot_key)
        daily = {k: self.daily_with_live(k) for k in keys}
        live5 = {k: self._b5(k) for k in keys}
        intra = f.hist.intra
        spot_of_sym = {r["sym"]: f.board.derivs[r["sym"]].spot_key for r in closed if r["sym"] in f.board.derivs}

        def fills_of(book) -> dict[int, list]:
            out: dict[int, list] = defaultdict(list)
            for x in book.fills(limit=500000):
                out[int(x["trade_id"])].append(x)
            return out

        def work() -> dict:
            fl = {"live": fills_of(f.book), "shadow": fills_of(f.shadow)}
            rows, skipped = [], 0
            for r in closed:
                fills = sorted(fl[r["book"]].get(int(r["id"]), []), key=lambda x: x["ts"])
                dec = A.decompose(r, fills)
                if dec is None:
                    skipped += 1
                    continue
                mk = {}
                sk = spot_of_sym.get(r["sym"])
                if fills and sk and r["structure"] in ("EQ_MIS", "EQ_CNC", "FUT"):
                    e = fills[0]
                    d = 1 if e["side"] == "buy" else -1
                    plan = r.get("plan") or {}
                    rps = float(plan.get("risk_ps") or 0.0) or (abs(float(e["price"]) - float(plan["stop"])) if plan.get("stop") else 0.0)
                    a = daily.get(sk)
                    ratio = 1.0
                    if r["structure"] == "FUT" and a is not None and len(a):
                        dd = (a[:, 0] // 86400).astype(np.int64)
                        j = np.nonzero(dd <= day_t_of(e["ts"]) // 86400)[0]
                        if len(j):
                            ratio = float(e["price"]) / float(a[j[-1], 4])
                    b5 = merge5(intra.get(sk), live5.get(sk))
                    mk = A.markouts(d, float(e["price"]), float(e["ts"]), rps, b5, a, ratio)
                rows.append({"agent": r["agent"], "book": r["book"], "day": ist_iso(r["opened"] or r["closed"]), **dec,
                             "forecast": (r.get("p") or {}).get("edge_net"), "mk": mk})
            summ = A.summarize_decay(rows, lab)
            tot = {k: (float(np.mean([x[k] for x in rows])) if rows else None) for k in ("signal_r", "exec_r", "charges_r", "net_r")}
            return clean({"ts": now, "days": days, "trades": len(rows), "skipped": skipped, "agents": summ, "total": tot,
                          "horizons": list(A.HORIZONS),
                          "method": "Signal R = P&L had every fill printed at its decision (reference) price; execution R = "
                                    "fills against those prices; charges R = the contract notes; net = the sum. Markouts: "
                                    "signed move after the entry fill (+5 min, +30 min, the fill session's close, 1 and 3 "
                                    "sessions later) in bp and R. Lab gap = live net R minus the lab's expectancy."})

        return self._put(key, await asyncio.to_thread(work))

    # ------------------------------------------------------------------ recall (#48)
    async def recall(self) -> dict:
        await self.flush()
        lin = await asyncio.to_thread(self.store.lineage)
        ev = await asyncio.to_thread(self.store.recall_events, 200)
        open_ids = {(name, t.id) for name, t in self.fund._open_all()}
        rows = []
        for r in lin:
            rows.append({k: r.get(k) for k in ("book", "trade_id", "ts", "agent", "sym", "und", "fp", "last_bar", "flags", "status",
                                               "checked_ts")}
                        | {"open": (r["book"], r["trade_id"]) in open_ids, "summary": (r.get("diff") or {}).get("summary"),
                           "changed": (r.get("diff") or {}).get("changed"), "ctx": r.get("ctx"), "n_bars": len(r.get("bars") or [])})
        counts: dict[str, int] = defaultdict(int)
        for r in rows:
            counts[r["status"] or "?"] += 1
        hs = self.fund.hist.status()
        return clean({"rows": rows, "events": ev, "counts": dict(counts), "history": {"asof": hs.get("asof"), "state": {k: hs.get(k)
                      for k in ("daily", "intra", "errors", "last_error")}}, "last_check": self.state["recall_last"],
                      "method": f"At each entry the last {L.N_BARS} daily bars before the entry day are fingerprinted (SHA-256). "
                                f"Each history refresh is compared: CORRECTED = a bar moved > {100 * L.TOL:.1f}%, ADJUSTED = most "
                                "bars moved by one common factor (corporate action), MISSING = bars gone. Stale = the history "
                                "ended before NIFTY's last session at entry."})

    # ------------------------------------------------------------------ stop lab (#28)
    def resolve(self, sym: str) -> tuple[str | None, str]:
        b = self.fund.board
        s = sym.strip().upper()
        u = b.derivs.get(s)
        if u is not None:
            return u.spot_key, s
        for k, r in b.by_key.items():
            if (r.sym or "").upper() == s and (":NSE_EQ:" in k or ":IDX_I:" in k):
                return k, s
        return None, s

    async def stops(self, sym: str, side: int = 1, r_mult: float = 2.0, hold: int = 20, budget: float = 10_000.0,
                    condition: str = "all") -> dict:
        key, s = self.resolve(sym)
        if key is None:
            return {"error": f"{s} is not on the board"}
        a = self.daily_with_live(key)
        src = "history store (Dhan daily candles) + today's live bar"
        if a is None or len(a) < 120:
            try:
                got = await self.fund.board.bars(key, "1D", None, 900)
                bars = got.get("bars") or []
                a = np.asarray([[b["time"] / 1000, b["open"], b["high"], b["low"], b["close"], b.get("volume") or 0.0] for b in bars], float)
                src = "board daily candles"
            except Exception as exc:
                return {"error": f"no daily history for {s}: {type(exc).__name__}"}
        if a is None or not len(a):
            return {"error": f"no daily history for {s}"}
        res = await asyncio.to_thread(SL.stop_lab, a, side=1 if side >= 0 else -1, r_mult=r_mult, hold=hold, budget=budget,
                                      condition=condition)
        return clean({**res, "sym": s, "key": key, "source": src,
                      "first_day": datetime.fromtimestamp(float(a[0, 0]), timezone.utc).date().isoformat(),
                      "last_day": datetime.fromtimestamp(float(a[-1, 0]), timezone.utc).date().isoformat()})

    # ------------------------------------------------------------------ executable surface and pricer (#3)
    def _chain_rows(self, sym: str, exp: str | None) -> dict:
        od = self.fund.optdesk
        ch = od.chain(sym, exp)
        if "rows" not in ch:
            return {"error": ch.get("error") or "the option chain for this expiry is not cached yet (open it on the Options page)",
                    "sym": sym, "exp": ch.get("exp"), "expiries": ch.get("expiries", [])}
        ch["rows_d"] = [(float(k), side_dict(c), side_dict(p)) for k, c, p in ch["rows"]]
        return ch

    async def surface(self, sym: str, exp: str | None = None) -> dict:
        try:
            ch = self._chain_rows(sym.upper(), exp)
        except KeyError:
            return {"error": f"{sym} has no options on the board"}
        if ch.get("error"):
            return ch
        now = self.wall()
        od = self.fund.optdesk
        spot = (ch.get("sum") or {}).get("spot")
        exp = ch["exp"]
        others = []
        for e in ch.get("expiries", [])[:4]:
            c = od.chains.get((ch["sym"], e))
            if c:
                others.append((e, [(float(k), side_dict(cc), side_dict(pp)) for k, cc, pp in c["rows"]], (c.get("sum") or {}).get("spot")))
        fut = ch.get("fut") or {}
        rate = self.fund.rate

        def work() -> dict:
            T = max(expiry_ts(exp) - now, 0.0) / YEAR_S
            main = SV.slice_fit(ch["rows_d"], float(spot or 0), T, rate, fut.get("last") if fut.get("exp") == exp else None)
            main["exp"] = exp
            sl = [main]
            for e, rows, sp in others:
                if e == exp:
                    continue
                Te = max(expiry_ts(e) - now, 0.0) / YEAR_S
                s2 = SV.slice_fit(rows, float(sp or spot or 0), Te, rate, fut.get("last") if fut.get("exp") == e else None)
                s2["exp"] = e
                sl.append(s2)
            cal = SV.calendar_check(sl)
            term = [{"exp": s["exp"], "T_days": round(365 * s["T"], 2) if s.get("T") else None, "atm_iv": s.get("atm_iv"),
                     "inside_share": s.get("inside_share"), "butterfly_ok": s.get("butterfly_ok"), "error": s.get("error")}
                    for s in sl]
            return clean({"sym": ch["sym"], "exp": exp, "expiries": ch.get("expiries", []), "lot": ch.get("lot"), "spot": spot,
                          "age_s": ch.get("age"), "slice": main, "term": term, "calendar": cal,
                          "note": "SVI fitted to out-of-the-money mid IVs, weighted by 1/(IV spread)^2. 'Inside' = share of strikes "
                                  "where the fit stays within the bid/ask IV band. Chain quotes are snapshots (see age)."})

        return await asyncio.to_thread(work)

    async def price(self, sym: str, exp: str | None, legs: list[dict]) -> dict:
        try:
            ch = self._chain_rows(sym.upper(), exp)
        except KeyError:
            return {"error": f"{sym} has no options on the board"}
        if ch.get("error"):
            return ch
        now = self.wall()
        spot = (ch.get("sum") or {}).get("spot")
        exp = ch["exp"]
        fut = ch.get("fut") or {}
        rate = self.fund.rate
        lot = int(ch.get("lot") or 1)

        def work() -> dict:
            T = max(expiry_ts(exp) - now, 0.0) / YEAR_S
            fit = SV.slice_fit(ch["rows_d"], float(spot or 0), T, rate, fut.get("last") if fut.get("exp") == exp else None)
            res = SV.price_package(legs, ch["rows_d"], float(spot or 0), T, rate, lot, fit if fit.get("params") else None)
            return clean({**res, "sym": ch["sym"], "exp": exp, "lot": lot, "spot": spot, "age_s": ch.get("age"),
                          "fit_ok": bool(fit.get("params")), "fit_error": fit.get("error")})

        return await asyncio.to_thread(work)
