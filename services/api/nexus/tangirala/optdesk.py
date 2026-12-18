"""Options desk for Tangirala Terminal: option chains and volatility smiles for every F&O underlying.

Data: Dhan's option-chain API (LTP, IV, greeks, OI, volume, top bid/ask per strike). Its documented limits are one
request per 3 s per (underlying, expiry) and at most 10 distinct underlyings per 8 s; the shared
``OptionChainGate`` in the REST client enforces both. Within that budget the desk schedules:

* chains someone is looking at: every ~3 s (that underlying's other near expiries every ~60 s for the term view),
* the seven index underlyings: front expiry every ~45 s, the next one every ~3 min,
* every stock: front expiry on a rotation (a full pass takes several minutes).

The gate also spaces every option-chain call by 1.5 s (3 s after any rate-limit answer) - see ``OptionChainGate``.

Every payload carries its fetch time so the UI can show its age. Nothing here places orders.
"""
from __future__ import annotations

import asyncio
import logging
import math
import time
from typing import Callable

from ..options import implied_vol
from .derivs import Underlying, expiry_ts, ordered, prev_session_close

log = logging.getLogger(__name__)
YEAR_S = 365.0 * 86400.0
SIDE_KEYS = ("ltp", "chg", "iv", "oi", "oic", "vol", "bid", "ask", "delta", "gamma", "theta", "vega", "sid", "pc", "bq", "aq")


def _f(v) -> float | None:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def _pos(v) -> float | None:
    x = _f(v)
    return x if x is not None and x > 0 else None


def parse_side(d) -> dict | None:
    if not isinstance(d, dict):
        return None
    g = d.get("greeks") or {}
    ltp, pc = _pos(d.get("last_price")), _pos(d.get("previous_close_price"))
    oi, poi = _f(d.get("oi")), _f(d.get("previous_oi"))
    return {
        "ltp": ltp, "pc": pc, "chg": round((ltp / pc - 1) * 100, 2) if ltp and pc else None,
        "iv": round(_pos(d.get("implied_volatility")), 2) if _pos(d.get("implied_volatility")) else None,
        "oi": int(oi) if oi is not None else None,
        "oic": int(oi - poi) if oi is not None and poi is not None else None,
        "vol": int(_f(d.get("volume")) or 0),
        "bid": _pos(d.get("top_bid_price")), "ask": _pos(d.get("top_ask_price")),
        "bq": int(_f(d.get("top_bid_quantity")) or 0), "aq": int(_f(d.get("top_ask_quantity")) or 0),
        "delta": _f(g.get("delta")), "gamma": _f(g.get("gamma")), "theta": _f(g.get("theta")), "vega": _f(g.get("vega")),
        "sid": str(d["security_id"]) if d.get("security_id") is not None else None,
    }


def parse_chain(payload: dict) -> tuple[float | None, list[tuple[float, dict | None, dict | None]]]:
    data = (payload or {}).get("data") or {}
    spot = _pos(data.get("last_price"))
    rows = []
    for k, v in (data.get("oc") or {}).items():
        strike = _pos(k)
        if strike is None or not isinstance(v, dict):
            continue
        rows.append((strike, parse_side(v.get("ce")), parse_side(v.get("pe"))))
    rows.sort(key=lambda r: r[0])
    return spot, rows


def max_pain(rows: list[tuple[float, dict | None, dict | None]]) -> float | None:
    """Strike that minimises the intrinsic value paid to option holders (open interest held fixed), in O(n)."""
    ks = [r[0] for r in rows]
    c_oi = [float((r[1] or {}).get("oi") or 0) for r in rows]
    p_oi = [float((r[2] or {}).get("oi") or 0) for r in rows]
    if not ks or not (sum(c_oi) or sum(p_oi)):
        return None
    n = len(ks)
    best, best_v = None, math.inf
    a = b = 0.0                                   # calls below X: sum(oi), sum(oi*K)
    d, e = sum(p * k for p, k in zip(p_oi, ks)), sum(p_oi)   # puts above X: sum(oi*K), sum(oi)
    for i in range(n):
        x = ks[i]
        d -= p_oi[i] * x                         # puts at K == X pay nothing
        e -= p_oi[i]
        pay = (x * a - b) + (d - x * e)
        if pay < best_v:
            best, best_v = x, pay
        a += c_oi[i]
        b += c_oi[i] * x
    return best


def _traded(s) -> bool:
    """Side has a price, an IV and volume today."""
    return bool(s and s.get("ltp") and s.get("iv") and (s.get("vol") or 0) > 0)


def _price(s) -> float | None:
    """Today's price of one side: last trade if it traded, else the bid/ask mid when the quote is not too wide."""
    if not s:
        return None
    if s.get("ltp") and (s.get("vol") or 0) > 0:
        return s["ltp"]
    b, a = s.get("bid"), s.get("ask")
    if b and a and a >= b and a <= b * 1.5:
        return (a + b) / 2
    return None


def _nearest(rows, target: float, pick, key: str):
    """Row whose side value ``key`` is closest to target (sides from ``pick``) - used for the 25-delta strikes."""
    best, bd = None, math.inf
    for r in rows:
        s = pick(r)
        if not s or s.get(key) is None or not s.get("iv") or not s.get("vol"):    # traded today only
            continue
        dist = abs(s[key] - target)
        if dist < bd:
            best, bd = r, dist
    return best if bd < 0.12 else None


def summarise(und: Underlying, expiry: str, spot: float | None, rows, now: float, rate: float,
              spot_prev: float | None) -> dict:
    t = max(0.0, (expiry_ts(expiry) - now) / YEAR_S)
    out: dict = {"spot": spot, "dte": round(t * 365, 3), "strikes": len(rows)}
    if not rows or not spot:
        return out
    near = sorted(rows, key=lambda r: abs(r[0] - spot))
    atm_row = near[0]
    atm = atm_row[0]
    ce, pe = atm_row[1] or {}, atm_row[2] or {}
    # Untraded strikes carry yesterday's price, so Dhan's IV for them is stale against today's spot (seen live:
    # NIFTYNXT50 ATM put at 81% next to a traded call at 13%). ATM IV uses sides that traded today, from the ATM
    # strike or, failing that, the nearest of the next two strikes.
    atm_iv = None
    for r in near[:3]:
        ivs = [x["iv"] for x in (r[1], r[2]) if _traded(x)]
        if ivs:
            atm_iv = sum(ivs) / len(ivs)
            break
    cp, pp = _price(ce), _price(pe)
    straddle = cp + pp if cp and pp else None
    c_oi = sum((r[1] or {}).get("oi") or 0 for r in rows)
    p_oi = sum((r[2] or {}).get("oi") or 0 for r in rows)
    c_v = sum((r[1] or {}).get("vol") or 0 for r in rows)
    p_v = sum((r[2] or {}).get("vol") or 0 for r in rows)
    c_oic = sum((r[1] or {}).get("oic") or 0 for r in rows)
    p_oic = sum((r[2] or {}).get("oic") or 0 for r in rows)
    res = max(rows, key=lambda r: (r[1] or {}).get("oi") or 0)
    sup = max(rows, key=lambda r: (r[2] or {}).get("oi") or 0)
    c25 = _nearest(rows, 0.25, lambda r: r[1], "delta")
    p25 = _nearest(rows, -0.25, lambda r: r[2], "delta")
    rr = fly = None
    if c25 and p25:
        iv_c, iv_p = c25[1]["iv"], p25[2]["iv"]
        rr = round(iv_c - iv_p, 2)
        if atm_iv:
            fly = round((iv_c + iv_p) / 2 - atm_iv, 2)
    # ATM IV change vs the previous close, both solved here with the same r (approximate: holidays not modelled)
    iv_chg = None
    if spot_prev and t > 0:
        t_prev = t + max(0.0, now - prev_session_close(now)) / YEAR_S
        now_iv, prev_iv = [], []
        for kind, side in (("C", ce), ("P", pe)):
            if _traded(side) and side.get("pc"):
                a = implied_vol(side["ltp"], spot, atm, t, rate, 0.0, kind)
                b = implied_vol(side["pc"], spot_prev, atm, t_prev, rate, 0.0, kind)
                if a and b:
                    now_iv.append(a)
                    prev_iv.append(b)
        if now_iv:
            iv_chg = round((sum(now_iv) - sum(prev_iv)) / len(now_iv) * 100, 2)
    out.update({
        "atm": atm, "atm_iv": round(atm_iv, 2) if atm_iv else None, "iv_chg": iv_chg, "rr25": rr, "fly25": fly,
        "pcr": round(p_oi / c_oi, 3) if c_oi else None, "pcr_v": round(p_v / c_v, 3) if c_v else None,
        "max_pain": max_pain(rows), "straddle": round(straddle, 2) if straddle else None,
        "em": round(straddle / spot * 100, 2) if straddle else None,
        "ce_oi": c_oi, "pe_oi": p_oi, "ce_oic": c_oic, "pe_oic": p_oic, "ce_vol": c_v, "pe_vol": p_v,
        "res": res[0] if (res[1] or {}).get("oi") else None, "sup": sup[0] if (sup[2] or {}).get("oi") else None,
    })
    return out


def smile(rows, spot: float | None, atm_iv: float | None, dte: float, kind: str) -> dict:
    """Strike, call IV, put IV and the out-of-the-money blend inside a window of about four standard deviations.
    Only options that traded today count (an untraded strike's IV is computed from a stale price)."""
    ks, ce, pe, otm = [], [], [], []
    if not spot:
        return {"k": ks, "ce": ce, "pe": pe, "otm": otm}
    sigma = (atm_iv or (15.0 if kind == "I" else 35.0)) / 100.0
    half = max(0.03, min(0.30, 4.0 * sigma * math.sqrt(max(dte, 0.5) / 365.0)))
    lo, hi = spot * (1 - half), spot * (1 + half)
    for k, c, p in rows:
        if k < lo or k > hi:
            continue
        civ = c["iv"] if _traded(c) else None
        piv = p["iv"] if _traded(p) else None
        if civ is None and piv is None:
            continue
        ks.append(k)
        ce.append(civ)
        pe.append(piv)
        otm.append(piv if k < spot and piv is not None else civ if civ is not None else piv)
    return {"k": ks, "ce": ce, "pe": pe, "otm": otm}


class OptionsDesk:
    # Measured live 2026-12-15: Dhan answers 805 ("further requests may result in the user being blocked") after ~17
    # calls in 16 s, ~11-13 in 35 s, ~15 in 90 s and ~45 in 5.5 min (8 a minute), although the documented 1 per 3 s
    # held every time. The gate allows 6 a minute for the whole gateway (the NEXUS archive takes 2) and backs off on
    # an 805, so these are targets, not guarantees.
    FAST_S = 20.0         # viewed chain
    TERM_S = 600.0        # other expiries of a viewed underlying
    INDEX_S = 180.0       # index front expiry
    INDEX2_S = 1800.0     # index nearest/next expiries besides the front
    STOCK_S = 3600.0      # stock front expiry rotation target
    WANT_TTL = 20.0

    def __init__(self, *, provider, board, rate: float, wall: Callable[[], float] = time.time) -> None:
        self.provider, self.board, self.rate, self.wall = provider, board, rate, wall
        self.unds: dict[str, Underlying] = {}
        self.order: list[Underlying] = []
        self.chains: dict[tuple[str, str], dict] = {}
        self.first: dict[tuple[str, str], dict] = {}      # first smile of the day per chain (for the overlay)
        self.ivh: dict[str, list] = {}                    # front-expiry ATM IV through the day: [ts, iv, spot]
        self.want: dict[tuple[str, str], float] = {}
        self.fail: dict[tuple[str, str], float] = {}      # back-off after an error
        self.state = "waiting"
        self.stats = {"fetches": 0, "errors": 0, "last_error": None, "last_fetch": None, "cycle_s": None}
        self._cycle_start = 0.0
        self._day = ""

    # ------------------------------------------------------------------ universe
    def set_universe(self, unds: dict[str, Underlying]) -> None:
        self.unds = unds
        self.order = ordered(unds)

    def expiries(self, und: Underlying) -> list[str]:
        now = self.wall()
        return [e for e in und.opt_expiries if expiry_ts(e) > now]

    def front(self, und: Underlying) -> str | None:
        """Front expiry for the overview: skips a contract expiring within a day (its smile is degenerate)."""
        exps = self.expiries(und)
        now = self.wall()
        for e in exps:
            if expiry_ts(e) - now >= 86400 * 0.75:
                return e
        return exps[0] if exps else None

    # ------------------------------------------------------------------ queries
    def mark_want(self, sym: str, exp: str) -> None:
        self.want[(sym, exp)] = self.wall()

    def overview(self) -> dict:
        items = []
        now = self.wall()
        for u in self.order:
            exp = self.front(u)
            ch = self.chains.get((u.sym, exp)) if exp else None
            row = {"sym": u.sym, "kind": u.kind, "name": u.name, "spot_key": u.spot_key, "lot": u.lot, "exp": exp}
            if ch:
                s = ch["sum"]
                sm = ch["smile"]
                pts = [[round((k / s["spot"] - 1) * 100, 2), v] for k, v in zip(sm["k"], sm["otm"]) if v] if s.get("spot") else []
                if len(pts) > 31:
                    step = len(pts) / 31
                    pts = [pts[int(i * step)] for i in range(31)]
                row.update({k: s.get(k) for k in ("spot", "dte", "atm", "atm_iv", "iv_chg", "rr25", "fly25", "pcr", "pcr_v",
                                                  "max_pain", "straddle", "em", "ce_oi", "pe_oi", "ce_oic", "pe_oic", "res", "sup")})
                row["ts"] = int(ch["ts"] * 1000)
                row["age"] = round(now - ch["ts"], 1)
                row["smile"] = pts
                h = self.ivh.get(u.sym)
                row["ivh"] = [p[1] for p in h[-60:]] if h else []
            items.append(row)
        return {"items": items, "status": self.status()}

    def chain(self, sym: str, exp: str | None) -> dict:
        u = self.unds.get(sym)
        if u is None:
            raise KeyError(sym)
        exps = self.expiries(u)
        if not exp or exp not in exps:
            exp = self.front(u) or (exps[0] if exps else None)
        if exp is None:
            return {"sym": sym, "expiries": [], "error": "no live expiry in the instrument master"}
        self.mark_want(sym, exp)
        now = self.wall()
        ch = self.chains.get((sym, exp))
        term = []
        for e in exps[:8]:
            c = self.chains.get((sym, e))
            term.append({"exp": e, "dte": round((expiry_ts(e) - now) / 86400, 2),
                         "atm_iv": c["sum"].get("atm_iv") if c else None, "age": round(now - c["ts"], 1) if c else None})
        fut = None
        for f in u.futs:
            r = self.board.by_key.get(f.key)
            if r is not None and r.last:
                fut = {"key": f.key, "exp": f.expiry, "last": r.last, "chg": r.d.get("chg")}
                break
        out = {"sym": sym, "kind": u.kind, "name": u.name, "spot_key": u.spot_key, "lot": u.lot, "exp": exp,
               "expiries": exps[:12], "inst": u.opt_inst, "seg": "BSE_FNO" if u.exch == "BSE" else "NSE_FNO",
               "term": term, "fut": fut, "ivh": self.ivh.get(sym, [])[-400:] if exp == self.front(u) else [],
               "status": self.status()}
        if ch:
            out.update({"ts": int(ch["ts"] * 1000), "age": round(now - ch["ts"], 1), "sum": ch["sum"], "smile": ch["smile"],
                        "first": self.first.get((sym, exp)), "rows": ch["rows"]})
            others = {}
            for e in exps[:4]:
                c = self.chains.get((sym, e))
                if e != exp and c:
                    others[e] = {"k": c["smile"]["k"], "otm": c["smile"]["otm"]}
            out["others"] = others
        return out

    def status(self) -> dict:
        return {"state": self.state, "underlyings": len(self.unds), "chains": len(self.chains), **self.stats}

    # ------------------------------------------------------------------ scheduling
    def _session(self) -> bool:
        return bool(self.board._tparts(self.wall())[1])

    def _due(self, now: float) -> tuple[str, str, int] | None:
        """Next (sym, expiry, priority) to fetch, or None when nothing is due."""
        live = self._session()
        best: tuple | None = None

        def consider(sym: str, exp: str, prio: int, every: float) -> None:
            nonlocal best
            key = (sym, exp)
            if now < self.fail.get(key, 0.0):
                return
            ch = self.chains.get(key)
            if ch is not None:
                age = now - ch["ts"]
                if not live:
                    # outside the session the data does not change: one fetch after the close is enough
                    # (a chain being viewed is re-read once a minute)
                    if ch.get("closed") and not (prio == 0 and age >= 60):
                        return
                elif age < every:
                    return
                score = (prio, -age)
            else:
                score = (prio, -1e12)
            if best is None or score < best[0]:
                best = (score, sym, exp, prio)

        for (sym, exp), t in list(self.want.items()):
            if now - t > self.WANT_TTL:
                self.want.pop((sym, exp), None)
                continue
            u = self.unds.get(sym)
            if u is None:
                continue
            consider(sym, exp, 0, self.FAST_S)
            for e in self.expiries(u)[:4]:
                if e != exp:
                    consider(sym, e, 1, self.TERM_S)
        for u in self.order:
            exps = self.expiries(u)
            if not exps:
                continue
            if u.kind == "I":
                f = self.front(u)
                if f:
                    consider(u.sym, f, 2, self.INDEX_S)
                for e in {exps[0], *exps[exps.index(f) + 1: exps.index(f) + 2]} if f in exps else {exps[0]}:
                    if e != f:
                        consider(u.sym, e, 2, self.INDEX2_S)
            else:
                f = self.front(u)
                if f:
                    consider(u.sym, f, 3, self.STOCK_S)
        return None if best is None else (best[1], best[2], best[3])

    async def run(self, stop: asyncio.Event) -> None:
        rest = getattr(self.provider, "rest", None)
        self.state = "waiting for the instrument master"
        while not stop.is_set() and not self.unds:
            if self.board.derivs:
                self.set_universe(self.board.derivs)
                break
            await asyncio.sleep(1.0)
        if rest is None:
            self.state = "unavailable (no Dhan REST client: demo mode or credentials missing)"
            return
        self.state = "starting"
        if "master fresh" not in (getattr(self.board, "deriv_note", "") or ""):
            # each call spends a slot of the ~10-a-minute option-chain budget: only when the master could not be refreshed
            await self._refresh_index_expiries(rest)
        self.state = "running"
        self._cycle_start = self.wall()
        while not stop.is_set():
            now = self.wall()
            day = time.strftime("%Y-%m-%d", time.gmtime(now + 19800))
            if day != self._day:
                self._day = day
                self.first.clear()
                self.ivh.clear()
            job = self._due(now)
            if job is None:
                if self._cycle_start and all((u.sym, self.front(u)) in self.chains for u in self.order if self.front(u)):
                    self.stats["cycle_s"] = round(now - self._cycle_start, 1)
                    self._cycle_start = 0.0
                await asyncio.sleep(0.4)
                continue
            if job[2] == 3 and not self._cycle_start:
                self._cycle_start = now
            await self._fetch(rest, job[0], job[1])

    async def _refresh_index_expiries(self, rest) -> None:
        """Weekly index expiries come from the expiry-list API (the master can be days old)."""
        from ..dhan.parse import parse_expiry_list
        for u in self.order:
            if u.kind != "I":
                continue
            try:
                exps = parse_expiry_list(await rest.expiry_list(u.oc_id, "IDX_I"))
                if exps:
                    u.opt_expiries = sorted(set(exps))
            except Exception as exc:
                log.info("expiry list for %s failed: %s", u.sym, exc)

    async def _fetch(self, rest, sym: str, exp: str) -> None:
        u = self.unds[sym]
        key = (sym, exp)
        try:
            payload = await rest.option_chain(u.oc_id, u.oc_seg, exp)
        except Exception as exc:
            self.stats["errors"] += 1
            self.stats["last_error"] = f"{sym} {exp}: {exc}"[:160]
            self.fail[key] = self.wall() + (30.0 if self.want.get(key) else 600.0)
            # keep the old chain so the page still shows the last good snapshot with its age
            return
        now = self.wall()
        try:
            self._ingest(u, exp, payload, now)
        except Exception:
            log.exception("option chain ingest failed for %s %s", sym, exp)
            self.fail[key] = now + 600.0

    def _ingest(self, u: Underlying, exp: str, payload: dict, now: float) -> None:
        spot, rows = parse_chain(payload)
        spot_row = self.board.by_key.get(u.spot_key)
        if spot is None and spot_row is not None:
            spot = spot_row.last
        spot_prev = spot_row.pc if spot_row is not None else None
        s = summarise(u, exp, spot, rows, now, self.rate, spot_prev)
        sm = smile(rows, spot, s.get("atm_iv"), s.get("dte") or 0.0, u.kind)
        wire = [[k, [c.get(x) for x in SIDE_KEYS] if c else None, [p.get(x) for x in SIDE_KEYS] if p else None] for k, c, p in rows]
        key = (u.sym, exp)
        self.chains[key] = {"ts": now, "sum": s, "smile": sm, "rows": wire, "closed": not self._session()}
        if key not in self.first and sm["k"]:
            self.first[key] = {"k": sm["k"], "otm": sm["otm"], "ts": int(now * 1000)}
        if exp == self.front(u) and s.get("atm_iv"):
            h = self.ivh.setdefault(u.sym, [])
            if not h or now - h[-1][0] / 1000 >= 55:
                h.append([int(now * 1000), s["atm_iv"], spot])
        self.fail.pop(key, None)
        self.stats["fetches"] += 1
        self.stats["last_fetch"] = int(now * 1000)
