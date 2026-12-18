"""Fund ledger: cash, trades (pods' positions), legs, fills and NAV history in SQLite (data/masterai.db).

Accounting (all rupees):
* premium-style legs (CNC equity, options): buying pays cash, selling receives it; the leg is worth qty x mark
  (negative for a short option: a liability);
* margin-style legs (futures, MIS equity): no cash moves on entry; the leg is worth (mark - avg) x qty and the
  realised P&L moves into cash when it is reduced;
* every fill pays its charges from cash. Hence NAV = cash + sum(leg values) = corpus + gross P&L - charges.

Each trade (one agent's idea: a stock, a futures position, a four-leg condor, a hedge) owns its legs, like a pod
inside a multi-manager fund; the risk manager nets them across the fund.
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import numpy as np

from .costs import PRODUCT_SEGMENT, breakdown

CORPUS = 5_000_000.0
PREMIUM_PRODUCTS = ("CNC", "OPT")

SCHEMA = """
CREATE TABLE IF NOT EXISTS trades(id INTEGER PRIMARY KEY, agent TEXT, sym TEXT, structure TEXT, side INTEGER, status TEXT,
  opened REAL, closed REAL, p_win REAL, kelly REAL, risk_inr REAL, max_loss REAL, margin REAL, thesis TEXT, plan_json TEXT,
  features_json TEXT, p_json TEXT, gross REAL, charges REAL, net REAL, r_mult REAL, exit_reason TEXT, mfe REAL, mae REAL,
  explore INTEGER DEFAULT 0);
CREATE INDEX IF NOT EXISTS trades_status ON trades(status);
CREATE TABLE IF NOT EXISTS legs(trade_id INTEGER, key TEXT, inst_json TEXT, qty INTEGER, avg REAL, realized REAL, charges REAL,
  mark REAL, mark_ts REAL, mark_src TEXT, PRIMARY KEY(trade_id, key));
CREATE TABLE IF NOT EXISTS fills(id INTEGER PRIMARY KEY, ts REAL, trade_id INTEGER, agent TEXT, key TEXT, sym TEXT, product TEXT,
  side TEXT, qty INTEGER, price REAL, ref REAL, charges REAL, chg_json TEXT, note TEXT);
CREATE INDEX IF NOT EXISTS fills_ts ON fills(ts);
CREATE TABLE IF NOT EXISTS nav(ts REAL PRIMARY KEY, nav REAL, cash REAL, unreal REAL, charges REAL, margin REAL, day TEXT);
CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY, ts REAL, kind TEXT, agent TEXT, text TEXT, x_json TEXT);
CREATE TABLE IF NOT EXISTS journal(id INTEGER PRIMARY KEY, ts REAL, agent TEXT, sym TEXT, tags TEXT, text TEXT, outcome REAL);
CREATE TABLE IF NOT EXISTS kv(k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS risk_days(day TEXT PRIMARY KEY, var99 REAL, es975 REAL, pnl REAL, nav REAL);
CREATE TABLE IF NOT EXISTS orders(id INTEGER PRIMARY KEY, ts REAL, agent TEXT, sym TEXT, book TEXT, kind TEXT, side TEXT,
  qty INTEGER, limit_px REAL, decision_px REAL, status TEXT, fill_px REAL, fill_ts REAL, trade_id INTEGER, is_bps REAL, note TEXT);
CREATE INDEX IF NOT EXISTS orders_ts ON orders(ts);
"""
ORDER_COLS = ("id", "ts", "agent", "sym", "book", "kind", "side", "qty", "limit_px", "decision_px", "status", "fill_px", "fill_ts",
              "trade_id", "is_bps", "note")


@dataclass
class Leg:
    trade_id: int
    key: str
    inst: dict
    qty: int = 0
    avg: float = 0.0
    realized: float = 0.0
    charges: float = 0.0
    mark: float | None = None
    mark_ts: float = 0.0
    mark_src: str = ""

    @property
    def product(self) -> str:
        return self.inst["product"]

    @property
    def premium(self) -> bool:
        return self.product in PREMIUM_PRODUCTS

    def unrealized(self) -> float:
        if not self.qty or self.mark is None:
            return 0.0
        return (self.mark - self.avg) * self.qty

    def value(self) -> float:
        """Contribution to NAV beyond cash."""
        if not self.qty:
            return 0.0
        px = self.mark if self.mark is not None else self.avg
        return self.qty * px if self.premium else (px - self.avg) * self.qty


@dataclass
class Trade:
    id: int
    agent: str
    sym: str
    structure: str
    side: int
    opened: float
    status: str = "OPEN"
    closed: float | None = None
    p_win: float | None = None
    kelly: float | None = None
    risk_inr: float = 0.0
    max_loss: float | None = None
    margin: float = 0.0
    thesis: str = ""
    plan: dict = field(default_factory=dict)
    features: dict = field(default_factory=dict)
    p: dict = field(default_factory=dict)
    legs: dict[str, Leg] = field(default_factory=dict)
    exit_reason: str | None = None
    mfe: float = 0.0
    mae: float = 0.0
    explore: bool = False

    def gross(self) -> float:
        return sum(lg.realized + lg.unrealized() for lg in self.legs.values())

    def charges(self) -> float:
        return sum(lg.charges for lg in self.legs.values())

    def net(self) -> float:
        return self.gross() - self.charges()

    def open_legs(self) -> list[Leg]:
        return [lg for lg in self.legs.values() if lg.qty]


def _json_default(o):
    """numpy scalars and arrays reach the store from the lab and the models; store them as plain JSON."""
    if isinstance(o, np.generic):
        return o.item()
    if isinstance(o, np.ndarray):
        return o.tolist()
    raise TypeError(f"{type(o).__name__} is not JSON serialisable")


class Book:
    def __init__(self, path: Path | str, corpus: float = CORPUS, clock: Callable[[], float] = time.time) -> None:
        self.path, self.clock = path, clock
        if str(path) != ":memory:":                       # ":memory:" = an isolated book (API tests)
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.con = sqlite3.connect(str(path), check_same_thread=False)
        if str(path) != ":memory:":
            self.con.execute("PRAGMA journal_mode=WAL")
        self.con.executescript(SCHEMA)
        self.lock = threading.Lock()
        self.corpus = float(self.kv_get("corpus") or corpus)
        self.cash = float(self.kv_get("cash") if self.kv_get("cash") is not None else self.corpus)
        self.charges_total = float(self.kv_get("charges_total") or 0.0)
        self.trades: dict[int, Trade] = {}
        self._load_open()

    # ------------------------------------------------------------------ persistence
    def kv_get(self, k: str):
        row = self.con.execute("SELECT v FROM kv WHERE k=?", (k,)).fetchone()
        return json.loads(row[0]) if row else None

    def kv_set(self, k: str, v) -> None:
        with self.lock:
            self.con.execute("INSERT OR REPLACE INTO kv(k, v) VALUES(?, ?)", (k, json.dumps(v, default=_json_default)))
            self.con.commit()

    def _load_open(self) -> None:
        for r in self.con.execute("SELECT id, agent, sym, structure, side, opened, status, p_win, kelly, risk_inr, max_loss, "
                                  "margin, thesis, plan_json, features_json, p_json, mfe, mae, explore FROM trades WHERE status='OPEN'"):
            t = Trade(id=r[0], agent=r[1], sym=r[2], structure=r[3], side=r[4], opened=r[5], status=r[6], p_win=r[7], kelly=r[8],
                      risk_inr=r[9] or 0.0, max_loss=r[10], margin=r[11] or 0.0, thesis=r[12] or "",
                      plan=json.loads(r[13] or "{}"), features=json.loads(r[14] or "{}"), p=json.loads(r[15] or "{}"),
                      mfe=r[16] or 0.0, mae=r[17] or 0.0, explore=bool(r[18]))
            self.trades[t.id] = t
        for r in self.con.execute("SELECT trade_id, key, inst_json, qty, avg, realized, charges, mark, mark_ts, mark_src FROM legs"):
            t = self.trades.get(r[0])
            if t is not None:
                t.legs[r[1]] = Leg(r[0], r[1], json.loads(r[2]), r[3], r[4], r[5], r[6], r[7], r[8] or 0.0, r[9] or "")

    def _save_trade(self, t: Trade) -> None:
        g, c = t.gross(), t.charges()
        net = g - c
        r_mult = net / t.risk_inr if t.risk_inr else None
        self.con.execute(
            "INSERT OR REPLACE INTO trades(id, agent, sym, structure, side, status, opened, closed, p_win, kelly, risk_inr, max_loss, "
            "margin, thesis, plan_json, features_json, p_json, gross, charges, net, r_mult, exit_reason, mfe, mae, explore) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (t.id, t.agent, t.sym, t.structure, t.side, t.status, t.opened, t.closed, t.p_win, t.kelly, t.risk_inr, t.max_loss,
             t.margin, t.thesis, json.dumps(t.plan), json.dumps(t.features), json.dumps(t.p), round(g, 2), round(c, 2),
             round(net, 2), r_mult, t.exit_reason, t.mfe, t.mae, int(t.explore)))
        for lg in t.legs.values():
            self.con.execute("INSERT OR REPLACE INTO legs(trade_id, key, inst_json, qty, avg, realized, charges, mark, mark_ts, mark_src) "
                             "VALUES(?,?,?,?,?,?,?,?,?,?)",
                             (t.id, lg.key, json.dumps(lg.inst), lg.qty, lg.avg, lg.realized, lg.charges, lg.mark, lg.mark_ts, lg.mark_src))

    def _commit_cash(self) -> None:
        self.con.execute("INSERT OR REPLACE INTO kv(k, v) VALUES('cash', ?)", (json.dumps(round(self.cash, 4)),))
        self.con.execute("INSERT OR REPLACE INTO kv(k, v) VALUES('charges_total', ?)", (json.dumps(round(self.charges_total, 4)),))
        self.con.execute("INSERT OR REPLACE INTO kv(k, v) VALUES('corpus', ?)", (json.dumps(self.corpus),))

    def save(self, t: Trade) -> None:
        with self.lock:
            self._save_trade(t)
            self.con.commit()

    # ------------------------------------------------------------------ trades and fills
    def new_trade(self, agent: str, sym: str, structure: str, side: int, **kw) -> Trade:
        now = self.clock()
        with self.lock:
            cur = self.con.execute("INSERT INTO trades(agent, sym, structure, side, status, opened) VALUES(?,?,?,?,?,?)",
                                   (agent, sym, structure, side, "OPEN", now))
            t = Trade(id=int(cur.lastrowid), agent=agent, sym=sym, structure=structure, side=side, opened=now, **kw)
            self.trades[t.id] = t
            self._save_trade(t)
            self.con.commit()
        return t

    def fill(self, t: Trade, inst: dict, side: str, qty: int, price: float, ref: float, note: str = "") -> dict:
        """Apply one simulated execution to a trade's leg: position, average price, realised P&L, cash and charges."""
        if qty <= 0 or price <= 0:
            raise ValueError("fill needs a positive quantity and price")
        seg = PRODUCT_SEGMENT[inst["product"]]
        chg = breakdown(side, qty, price, seg)
        key = inst["key"]
        lg = t.legs.get(key)
        if lg is None:
            lg = t.legs[key] = Leg(t.id, key, dict(inst))
        signed = qty if side == "buy" else -qty
        realized = 0.0
        if lg.qty == 0 or (lg.qty > 0) == (signed > 0):          # opening or adding
            tot = lg.qty + signed
            lg.avg = (lg.avg * abs(lg.qty) + price * qty) / abs(tot)
            lg.qty = tot
        else:                                                      # reducing (and maybe flipping)
            direction = 1 if lg.qty > 0 else -1
            close_n = min(qty, abs(lg.qty))
            realized = (price - lg.avg) * close_n * direction
            lg.realized += realized
            lg.qty -= direction * close_n                          # a flat leg keeps its last average for the record
            rest = qty - close_n
            if rest:                                               # flipped through zero: the rest opens at this price
                lg.qty = rest if signed > 0 else -rest
                lg.avg = price
        if lg.premium:
            self.cash -= signed * price
        else:
            self.cash += realized
        self.cash -= chg["total"]
        self.charges_total += chg["total"]
        lg.charges += chg["total"]
        lg.mark = price if lg.mark is None else lg.mark
        now = self.clock()
        row = {"ts": now, "trade_id": t.id, "agent": t.agent, "key": key, "sym": inst.get("sym", key), "product": inst["product"],
               "side": side, "qty": qty, "price": round(price, 4), "ref": round(ref, 4), "charges": chg["total"], "chg": chg,
               "note": note}
        with self.lock:
            cur = self.con.execute("INSERT INTO fills(ts, trade_id, agent, key, sym, product, side, qty, price, ref, charges, chg_json, note) "
                                   "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                                   (now, t.id, t.agent, key, row["sym"], inst["product"], side, qty, price, ref, chg["total"],
                                    json.dumps(chg), note))
            row["id"] = int(cur.lastrowid)
            self._save_trade(t)
            self._commit_cash()
            self.con.commit()
        return row

    def finish(self, t: Trade, reason: str) -> None:
        """Mark a trade closed once every leg is flat."""
        if any(lg.qty for lg in t.legs.values()):
            raise ValueError("trade still has open legs")
        t.status, t.closed, t.exit_reason = "CLOSED", self.clock(), reason
        self.trades.pop(t.id, None)
        self.save(t)

    def cancel_empty(self, t: Trade, reason: str) -> None:
        """A trade whose orders all failed: no fills, nothing to keep open."""
        t.status, t.closed, t.exit_reason = "CANCELLED", self.clock(), reason
        self.trades.pop(t.id, None)
        self.save(t)

    # ------------------------------------------------------------------ valuation
    def open_trades(self) -> list[Trade]:
        return list(self.trades.values())

    def legs(self) -> list[Leg]:
        return [lg for t in self.trades.values() for lg in t.legs.values() if lg.qty]

    def unrealized(self) -> float:
        return sum(lg.unrealized() for lg in self.legs())

    def nav(self) -> float:
        return self.cash + sum(lg.value() for lg in self.legs())

    def gross_pnl(self) -> float:
        return self.nav() - self.corpus + self.charges_total

    # ------------------------------------------------------------------ history
    def record_nav(self, ts: float, nav: float, unreal: float, margin: float, day: str) -> None:
        with self.lock:
            self.con.execute("INSERT OR REPLACE INTO nav(ts, nav, cash, unreal, charges, margin, day) VALUES(?,?,?,?,?,?,?)",
                             (ts, round(nav, 2), round(self.cash, 2), round(unreal, 2), round(self.charges_total, 2), round(margin, 2), day))
            self.con.commit()

    def nav_series(self, since: float = 0.0, limit: int = 20000) -> list[tuple]:
        return self.con.execute("SELECT ts, nav, cash, unreal, charges, margin, day FROM nav WHERE ts>=? ORDER BY ts LIMIT ?",
                                (since, limit)).fetchall()

    def event(self, kind: str, text: str, agent: str = "", **x) -> dict:
        ts = self.clock()
        with self.lock:
            cur = self.con.execute("INSERT INTO events(ts, kind, agent, text, x_json) VALUES(?,?,?,?,?)",
                                   (ts, kind, agent, text, json.dumps(x, default=str)))
            self.con.commit()
        return {"id": int(cur.lastrowid), "ts": ts, "kind": kind, "agent": agent, "text": text, **x}

    def events(self, after: int = 0, limit: int = 300, kinds: tuple[str, ...] | None = None) -> list[dict]:
        q = "SELECT id, ts, kind, agent, text, x_json FROM events WHERE id>?"
        args: list = [after]
        if kinds:
            q += f" AND kind IN ({','.join('?' * len(kinds))})"
            args += list(kinds)
        q += " ORDER BY id DESC LIMIT ?"
        args.append(limit)
        return [{"id": r[0], "ts": r[1], "kind": r[2], "agent": r[3], "text": r[4], **json.loads(r[5] or "{}")}
                for r in self.con.execute(q, args).fetchall()][::-1]

    def fills(self, limit: int = 500, trade_id: int | None = None) -> list[dict]:
        q = "SELECT id, ts, trade_id, agent, key, sym, product, side, qty, price, ref, charges, chg_json, note FROM fills"
        args: list = []
        if trade_id is not None:
            q += " WHERE trade_id=?"
            args.append(trade_id)
        q += " ORDER BY id DESC LIMIT ?"
        args.append(limit)
        return [{"id": r[0], "ts": r[1], "trade_id": r[2], "agent": r[3], "key": r[4], "sym": r[5], "product": r[6], "side": r[7],
                 "qty": r[8], "price": r[9], "ref": r[10], "charges": r[11], "chg": json.loads(r[12] or "{}"), "note": r[13]}
                for r in self.con.execute(q, args).fetchall()]

    def all_fills(self) -> list[dict]:
        """Every fill, oldest first (the ledger the end-of-day reconciliation replays)."""
        return [{"id": r[0], "ts": r[1], "trade_id": r[2], "key": r[3], "product": r[4], "side": r[5], "qty": r[6], "price": r[7],
                 "charges": r[8]}
                for r in self.con.execute("SELECT id, ts, trade_id, key, product, side, qty, price, charges FROM fills ORDER BY id")]

    def leg_rows(self) -> list[dict]:
        rows = self.con.execute("SELECT trade_id, key, qty, avg, realized, charges FROM legs").fetchall()
        return [{"trade_id": r[0], "key": r[1], "qty": r[2], "avg": r[3], "realized": r[4], "charges": r[5]} for r in rows]

    def closed_trades(self, limit: int = 5000, agent: str | None = None, since: float = 0.0) -> list[dict]:
        q = ("SELECT id, agent, sym, structure, side, opened, closed, p_win, kelly, risk_inr, max_loss, thesis, gross, charges, net, "
             "r_mult, exit_reason, mfe, mae, features_json, p_json, explore, plan_json FROM trades WHERE status='CLOSED' AND closed>=?")
        args: list = [since]
        if agent:
            q += " AND agent=?"
            args.append(agent)
        q += " ORDER BY closed DESC LIMIT ?"
        args.append(limit)
        out = []
        for r in self.con.execute(q, args).fetchall():
            out.append({"id": r[0], "agent": r[1], "sym": r[2], "structure": r[3], "side": r[4], "opened": r[5], "closed": r[6],
                        "p_win": r[7], "kelly": r[8], "risk_inr": r[9], "max_loss": r[10], "thesis": r[11], "gross": r[12],
                        "charges": r[13], "net": r[14], "r": r[15], "exit_reason": r[16], "mfe": r[17], "mae": r[18],
                        "features": json.loads(r[19] or "{}"), "p": json.loads(r[20] or "{}"), "explore": bool(r[21]),
                        "plan": json.loads(r[22] or "{}")})
        return out

    def journal_add(self, agent: str, sym: str, tags: str, text: str, outcome: float | None) -> None:
        with self.lock:
            self.con.execute("INSERT INTO journal(ts, agent, sym, tags, text, outcome) VALUES(?,?,?,?,?,?)",
                             (self.clock(), agent, sym, tags, text, outcome))
            self.con.commit()

    def journal(self, limit: int = 5000) -> list[dict]:
        return [{"id": r[0], "ts": r[1], "agent": r[2], "sym": r[3], "tags": r[4], "text": r[5], "outcome": r[6]}
                for r in self.con.execute("SELECT id, ts, agent, sym, tags, text, outcome FROM journal ORDER BY id DESC LIMIT ?",
                                          (limit,)).fetchall()]

    def risk_day(self, day: str, var99: float | None, es975: float | None, pnl: float | None, nav: float) -> None:
        with self.lock:
            self.con.execute("INSERT OR REPLACE INTO risk_days(day, var99, es975, pnl, nav) VALUES(?,?,?,?,?)",
                             (day, var99, es975, pnl, nav))
            self.con.commit()

    def risk_days(self) -> list[tuple]:
        return self.con.execute("SELECT day, var99, es975, pnl, nav FROM risk_days ORDER BY day").fetchall()

    # ------------------------------------------------------------------ orders (execution quality)
    def order_add(self, *, agent: str, sym: str, book: str, kind: str, side: str, qty: int, decision_px: float,
                  limit_px: float | None = None, status: str = "working", fill_px: float | None = None,
                  trade_id: int | None = None, is_bps: float | None = None, note: str = "") -> int:
        now = self.clock()
        with self.lock:
            cur = self.con.execute(
                "INSERT INTO orders(ts, agent, sym, book, kind, side, qty, limit_px, decision_px, status, fill_px, fill_ts, trade_id, "
                "is_bps, note) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (now, agent, sym, book, kind, side, int(qty), limit_px, decision_px, status, fill_px,
                 now if fill_px is not None else None, trade_id, is_bps, note))
            self.con.commit()
        return int(cur.lastrowid)

    def order_update(self, oid: int, **kw) -> None:
        cols = [c for c in kw if c in ORDER_COLS and c != "id"]
        if not cols:
            return
        if "fill_px" in kw and "fill_ts" not in kw:
            kw["fill_ts"] = self.clock()
            cols.append("fill_ts")
        with self.lock:
            self.con.execute(f"UPDATE orders SET {', '.join(c + '=?' for c in cols)} WHERE id=?", [*(kw[c] for c in cols), oid])
            self.con.commit()

    def orders_cancel_working(self, note: str) -> int:
        """Resting orders live only in the engine's memory: after a restart they are gone, so say so in the record."""
        with self.lock:
            cur = self.con.execute("UPDATE orders SET status='cancelled', note=? WHERE status='working'", (note,))
            self.con.commit()
        return cur.rowcount

    def orders(self, limit: int = 2000, since: float = 0.0) -> list[dict]:
        rows = self.con.execute(f"SELECT {', '.join(ORDER_COLS)} FROM orders WHERE ts>=? ORDER BY id DESC LIMIT ?",
                                (since, limit)).fetchall()
        return [dict(zip(ORDER_COLS, r)) for r in rows]

    def reset(self, corpus: float = CORPUS) -> None:
        with self.lock:
            for tbl in ("trades", "legs", "fills", "nav", "events", "journal", "kv", "risk_days", "orders"):
                self.con.execute(f"DELETE FROM {tbl}")
            self.con.commit()
        self.corpus, self.cash, self.charges_total = corpus, corpus, 0.0
        self.trades.clear()
        with self.lock:
            self._commit_cash()
            self.con.commit()
