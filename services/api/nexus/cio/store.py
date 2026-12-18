"""SQLite store of the CIO desk (data/cio.db): every fund decision, entry lineage and recall events.

Kept apart from the fund's ledger (data/masterai.db) so the ledger's daily seals and replay never see these tables.
One connection guarded by a lock; writes come from worker threads, never from the event loop.
"""
from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS decisions(did TEXT PRIMARY KEY, ts REAL, day TEXT, agent TEXT, sym TEXT, structure TEXT,
  dir INTEGER, book TEXT, lic TEXT, status TEXT, why TEXT, cat TEXT, edge_net REAL, cost_r REAL, n INTEGER, risk_inr REAL,
  alloc_json TEXT, snap_json TEXT, rec_json TEXT, ts_done REAL, cf_json TEXT, cf_state TEXT, cf_ts REAL);
CREATE INDEX IF NOT EXISTS decisions_day ON decisions(day);
CREATE INDEX IF NOT EXISTS decisions_cf ON decisions(cf_state);
CREATE TABLE IF NOT EXISTS lineage(book TEXT, trade_id INTEGER, ts REAL, agent TEXT, sym TEXT, und TEXT, spot_key TEXT,
  fp TEXT, bars_json TEXT, last_bar TEXT, flags_json TEXT, ctx_json TEXT, status TEXT, diff_json TEXT, checked_ts REAL,
  PRIMARY KEY(book, trade_id));
CREATE TABLE IF NOT EXISTS recall_events(id INTEGER PRIMARY KEY, ts REAL, book TEXT, trade_id INTEGER, sym TEXT, kind TEXT,
  text TEXT, x_json TEXT);
CREATE TABLE IF NOT EXISTS kv(k TEXT PRIMARY KEY, v TEXT);
"""
DEC_COLS = ("did", "ts", "day", "agent", "sym", "structure", "dir", "book", "lic", "status", "why", "cat", "edge_net", "cost_r",
            "n", "risk_inr", "alloc_json", "snap_json", "rec_json", "ts_done", "cf_json", "cf_state", "cf_ts")
LIN_COLS = ("book", "trade_id", "ts", "agent", "sym", "und", "spot_key", "fp", "bars_json", "last_bar", "flags_json", "ctx_json",
            "status", "diff_json", "checked_ts")


def _j(x) -> str | None:
    return None if x is None else json.dumps(x, default=float, separators=(",", ":"))


def _row(cols, r) -> dict:
    d = dict(zip(cols, r))
    for k in list(d):
        if k.endswith("_json"):
            v = d.pop(k)
            d[k[:-5]] = json.loads(v) if v else None
    return d


class CioStore:
    def __init__(self, path: Path | str) -> None:
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.Lock()
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        if str(path) != ":memory:":
            self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(SCHEMA)
        self.db.commit()

    # ------------------------------------------------------------------ decisions
    def upsert_decisions(self, rows: list[dict]) -> int:
        """Insert or update decisions by ``did``. A later status (working -> filled / missed) overwrites the earlier one;
        the counterfactual of an updated decision is reset so it is evaluated again."""
        if not rows:
            return 0
        sql = (f"INSERT INTO decisions({','.join(DEC_COLS)}) VALUES({','.join('?' * len(DEC_COLS))}) "
               "ON CONFLICT(did) DO UPDATE SET status=excluded.status, why=excluded.why, cat=excluded.cat, "
               "edge_net=excluded.edge_net, cost_r=excluded.cost_r, n=excluded.n, risk_inr=excluded.risk_inr, "
               "alloc_json=COALESCE(excluded.alloc_json, decisions.alloc_json), rec_json=excluded.rec_json, "
               "ts_done=excluded.ts_done, cf_state=CASE WHEN decisions.status=excluded.status THEN decisions.cf_state ELSE NULL END")
        vals = []
        for d in rows:
            vals.append(tuple(_j(d.get(c[:-5])) if c.endswith("_json") else d.get(c) for c in DEC_COLS))
        with self.lock:
            self.db.executemany(sql, vals)
            self.db.commit()
        return len(vals)

    def decisions(self, since: float = 0.0, limit: int = 20000, states: tuple[str | None, ...] | None = None) -> list[dict]:
        q = f"SELECT {','.join(DEC_COLS)} FROM decisions WHERE ts >= ?"
        args: list = [since]
        if states is not None:
            known = [s for s in states if s is not None]
            parts = []
            if known:
                parts.append(f"cf_state IN ({','.join('?' * len(known))})")
                args += known
            if None in states:
                parts.append("cf_state IS NULL")
            q += " AND (" + " OR ".join(parts) + ")"
        q += " ORDER BY ts DESC LIMIT ?"
        args.append(limit)
        with self.lock:
            rows = self.db.execute(q, args).fetchall()
        return [_row(DEC_COLS, r) for r in rows]

    def set_cf(self, items: list[tuple[str, dict, str, float]]) -> None:
        """items: (did, counterfactual dict, state 'final'|'running'|'na', ts)."""
        if not items:
            return
        with self.lock:
            self.db.executemany("UPDATE decisions SET cf_json=?, cf_state=?, cf_ts=? WHERE did=?",
                                [(_j(cf), st, ts, did) for did, cf, st, ts in items])
            self.db.commit()

    def decision_count(self) -> int:
        with self.lock:
            return int(self.db.execute("SELECT COUNT(*) FROM decisions").fetchone()[0])

    # ------------------------------------------------------------------ lineage
    def put_lineage(self, rec: dict) -> None:
        with self.lock:
            self.db.execute(f"INSERT OR REPLACE INTO lineage({','.join(LIN_COLS)}) VALUES({','.join('?' * len(LIN_COLS))})",
                            tuple(_j(rec.get(c[:-5])) if c.endswith("_json") else rec.get(c) for c in LIN_COLS))
            self.db.commit()

    def lineage(self, book: str | None = None, trade_ids: list[int] | None = None) -> list[dict]:
        q, args = f"SELECT {','.join(LIN_COLS)} FROM lineage WHERE 1=1", []
        if book:
            q += " AND book=?"
            args.append(book)
        if trade_ids is not None:
            if not trade_ids:
                return []
            q += f" AND trade_id IN ({','.join('?' * len(trade_ids))})"
            args += list(trade_ids)
        with self.lock:
            rows = self.db.execute(q + " ORDER BY ts DESC", args).fetchall()
        return [_row(LIN_COLS, r) for r in rows]

    def update_lineage_check(self, book: str, trade_id: int, status: str, diff: dict | None, ts: float) -> None:
        with self.lock:
            self.db.execute("UPDATE lineage SET status=?, diff_json=?, checked_ts=? WHERE book=? AND trade_id=?",
                            (status, _j(diff), ts, book, trade_id))
            self.db.commit()

    def add_recall_event(self, ts: float, book: str, trade_id: int, sym: str, kind: str, text: str, x: dict | None = None) -> None:
        with self.lock:
            self.db.execute("INSERT INTO recall_events(ts, book, trade_id, sym, kind, text, x_json) VALUES(?,?,?,?,?,?,?)",
                            (ts, book, trade_id, sym, kind, text, _j(x)))
            self.db.commit()

    def recall_events(self, limit: int = 300) -> list[dict]:
        cols = ("id", "ts", "book", "trade_id", "sym", "kind", "text", "x_json")
        with self.lock:
            rows = self.db.execute(f"SELECT {','.join(cols)} FROM recall_events ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [_row(cols, r) for r in rows]

    # ------------------------------------------------------------------ kv
    def kv_get(self, k: str):
        with self.lock:
            r = self.db.execute("SELECT v FROM kv WHERE k=?", (k,)).fetchone()
        return json.loads(r[0]) if r else None

    def kv_set(self, k: str, v) -> None:
        with self.lock:
            self.db.execute("INSERT OR REPLACE INTO kv(k, v) VALUES(?, ?)", (k, _j(v)))
            self.db.commit()
