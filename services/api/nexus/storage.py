"""Local SQLite persistence (single-user, loopback-only Stage 1).

Postgres/Redis from the master prompt are deferred until a measured need
(docs/ARCHITECTURE.md, ADR-003). Schema changes go through numbered migrations.
"""
from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

MIGRATIONS: list[str] = [
    """
    CREATE TABLE watchlists (id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, created_at TEXT NOT NULL);
    CREATE TABLE watchlist_items (
        watchlist_id INTEGER NOT NULL REFERENCES watchlists(id) ON DELETE CASCADE,
        instrument_key TEXT NOT NULL, position INTEGER NOT NULL,
        PRIMARY KEY (watchlist_id, instrument_key));
    CREATE TABLE alert_rules (
        id INTEGER PRIMARY KEY, instrument_key TEXT NOT NULL, condition TEXT NOT NULL, threshold REAL NOT NULL,
        cooldown_s INTEGER NOT NULL, repeat INTEGER NOT NULL, hysteresis_pct REAL NOT NULL,
        session_only INTEGER NOT NULL, note TEXT, enabled INTEGER NOT NULL DEFAULT 1,
        created_at TEXT NOT NULL, state_json TEXT NOT NULL);
    CREATE TABLE alert_events (
        id INTEGER PRIMARY KEY, rule_id INTEGER NOT NULL, dedupe_key TEXT NOT NULL UNIQUE, fired_at TEXT NOT NULL,
        instrument_key TEXT NOT NULL, symbol TEXT NOT NULL, condition TEXT NOT NULL, threshold REAL NOT NULL,
        value REAL, message TEXT NOT NULL, simulated INTEGER NOT NULL, acknowledged_at TEXT);
    CREATE INDEX ix_alert_events_fired ON alert_events (fired_at DESC);
    CREATE TABLE audit (id INTEGER PRIMARY KEY, ts TEXT NOT NULL, kind TEXT NOT NULL, ref TEXT, detail TEXT);
    CREATE TABLE news_items (id TEXT PRIMARY KEY, provider TEXT NOT NULL, published_at TEXT, received_at TEXT NOT NULL,
        payload_json TEXT NOT NULL);
    """,
    # 2: local daily-candle store (full-catalog screener, research) and background jobs (backfills).
    """
    CREATE TABLE daily_bars (key TEXT NOT NULL, d INTEGER NOT NULL, o REAL, h REAL, l REAL, c REAL NOT NULL, v REAL,
        source TEXT NOT NULL, PRIMARY KEY (key, d)) WITHOUT ROWID;
    CREATE TABLE jobs (id INTEGER PRIMARY KEY, kind TEXT NOT NULL, params_json TEXT NOT NULL, state TEXT NOT NULL,
        total INTEGER NOT NULL DEFAULT 0, done INTEGER NOT NULL DEFAULT 0, failed INTEGER NOT NULL DEFAULT 0,
        skipped INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, started_at TEXT, finished_at TEXT, error TEXT);
    """,
    # 3: tick recording (opt-in, retention-limited) and a small key/value settings table.
    """
    CREATE TABLE ticks (key TEXT NOT NULL, ts TEXT NOT NULL, last REAL NOT NULL, volume REAL, status TEXT NOT NULL);
    CREATE INDEX ix_ticks_key_ts ON ticks (key, ts);
    CREATE TABLE kv (k TEXT PRIMARY KEY, v TEXT NOT NULL);
    """,
    # 4: manual portfolios. Money and quantities are stored as decimal strings (exact).
    """
    CREATE TABLE portfolios (id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, base_currency TEXT NOT NULL DEFAULT 'INR',
        created_at TEXT NOT NULL);
    CREATE TABLE transactions (id INTEGER PRIMARY KEY, portfolio_id INTEGER NOT NULL REFERENCES portfolios(id) ON DELETE CASCADE,
        date TEXT NOT NULL, key TEXT NOT NULL, kind TEXT NOT NULL, qty TEXT NOT NULL, price TEXT NOT NULL, fees TEXT NOT NULL,
        currency TEXT NOT NULL, note TEXT, created_at TEXT NOT NULL);
    CREATE INDEX ix_txn_portfolio ON transactions (portfolio_id, date);
    """,
    # 5: signal rules (indicator / news / provider health), paper trading and the trading journal.
    """
    CREATE TABLE signal_rules (id INTEGER PRIMARY KEY, kind TEXT NOT NULL, instrument_key TEXT, params_json TEXT NOT NULL,
        enabled INTEGER NOT NULL DEFAULT 1, cooldown_s INTEGER NOT NULL DEFAULT 3600, created_at TEXT NOT NULL,
        state_json TEXT NOT NULL DEFAULT '{}', last_fired_at TEXT, note TEXT);
    CREATE TABLE paper_orders (id INTEGER PRIMARY KEY, created_at TEXT NOT NULL, key TEXT NOT NULL, side TEXT NOT NULL,
        type TEXT NOT NULL, qty TEXT NOT NULL, limit_price TEXT, stop_price TEXT, status TEXT NOT NULL, reason TEXT,
        filled_at TEXT, fill_price TEXT, fees TEXT, note TEXT);
    CREATE TABLE journal (id INTEGER PRIMARY KEY, ts TEXT NOT NULL, order_id INTEGER, instrument_key TEXT, text TEXT NOT NULL,
        tags TEXT);
    """,
    # strategy desk: automated paper trades per strategy, allocator decisions, live alert feed.
    """
    CREATE TABLE strat_trades (id INTEGER PRIMARY KEY, strategy TEXT NOT NULL, bucket TEXT NOT NULL, key TEXT NOT NULL,
        symbol TEXT NOT NULL, side INTEGER NOT NULL, qty INTEGER NOT NULL, status TEXT NOT NULL, shadow INTEGER NOT NULL DEFAULT 0,
        signal_ts TEXT NOT NULL, entry_ts TEXT, entry_px REAL, stop REAL, target REAL, trail_atr REAL, atr REAL,
        max_bars INTEGER, exit_rule TEXT, bars_held INTEGER NOT NULL DEFAULT 0, exit_ts TEXT, exit_px REAL,
        exit_reason TEXT, fees REAL NOT NULL DEFAULT 0, gross_pnl REAL, net_pnl REAL, r_mult REAL, net_bps REAL,
        last_px REAL, mark_ts TEXT, risk_inr REAL, context_json TEXT NOT NULL, reason TEXT NOT NULL);
    CREATE INDEX ix_strat_trades_status ON strat_trades (status, strategy);
    CREATE TABLE strat_alloc (id INTEGER PRIMARY KEY, ts TEXT NOT NULL, strategy TEXT NOT NULL, context TEXT NOT NULL,
        n INTEGER NOT NULL, mean REAL, sd REAL, p_positive REAL, weight REAL NOT NULL, status TEXT NOT NULL, note TEXT);
    CREATE TABLE live_alerts (id INTEGER PRIMARY KEY, ts TEXT NOT NULL, category TEXT NOT NULL, severity INTEGER NOT NULL,
        bucket TEXT, direction INTEGER, key TEXT, symbol TEXT, title TEXT NOT NULL, note TEXT NOT NULL,
        data_json TEXT NOT NULL, dedupe TEXT NOT NULL UNIQUE);
    CREATE INDEX ix_live_alerts_ts ON live_alerts (ts DESC);
    """,
]

STRAT_TRADE_COLS = ("strategy", "bucket", "key", "symbol", "side", "qty", "status", "shadow", "signal_ts", "entry_ts",
                    "entry_px", "stop", "target", "trail_atr", "atr", "max_bars", "exit_rule", "bars_held", "exit_ts",
                    "exit_px", "exit_reason", "fees", "gross_pnl", "net_pnl", "r_mult", "net_bps", "last_px", "mark_ts",
                    "risk_inr", "context_json", "reason")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class Database:
    def __init__(self, path: Path | str) -> None:
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        self.bars_version = 0          # bumped on every daily-bar write (cache key for store-derived results)
        with self._lock:
            self._conn.execute("PRAGMA foreign_keys=ON")
            if self.path != ":memory:":
                self._conn.execute("PRAGMA journal_mode=WAL")
                # WAL + NORMAL: no corruption risk; the last commits may be lost on power failure. Avoids an fsync
                # per transaction, which costs ~20 ms on Windows and would stall bulk writes.
                self._conn.execute("PRAGMA synchronous=NORMAL")
        self.migrate()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def _q(self, sql: str, params: Iterable[Any] = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self._conn.execute(sql, tuple(params)).fetchall()

    def _x(self, sql: str, params: Iterable[Any] = ()) -> sqlite3.Cursor:
        with self._lock:
            return self._conn.execute(sql, tuple(params))

    def migrate(self) -> int:
        with self._lock:
            self._conn.execute("CREATE TABLE IF NOT EXISTS schema_version (version INTEGER NOT NULL)")
            row = self._conn.execute("SELECT MAX(version) FROM schema_version").fetchone()
            current = row[0] or 0
            for i, script in enumerate(MIGRATIONS[current:], start=current + 1):
                self._conn.executescript("BEGIN;" + script + f"INSERT INTO schema_version VALUES ({i}); COMMIT;")
            return len(MIGRATIONS)

    def size_bytes(self) -> int | None:
        return Path(self.path).stat().st_size if self.path != ":memory:" and Path(self.path).exists() else None

    # ------------------------------------------------------------ watchlists
    def ensure_watchlist(self, name: str, default_keys: list[str]) -> int:
        rows = self._q("SELECT id FROM watchlists WHERE name=?", (name,))
        if rows:
            return rows[0]["id"]
        wid = self._x("INSERT INTO watchlists(name, created_at) VALUES (?,?)", (name, _now())).lastrowid
        for pos, key in enumerate(default_keys):
            self._x("INSERT OR IGNORE INTO watchlist_items VALUES (?,?,?)", (wid, key, pos))
        return int(wid)

    def watchlists(self) -> list[dict]:
        out = []
        for w in self._q("SELECT id, name FROM watchlists ORDER BY id"):
            keys = [r["instrument_key"] for r in self._q(
                "SELECT instrument_key FROM watchlist_items WHERE watchlist_id=? ORDER BY position", (w["id"],))]
            out.append({"id": w["id"], "name": w["name"], "keys": keys})
        return out

    def watchlist_add(self, wid: int, key: str) -> bool:
        if not self._q("SELECT 1 FROM watchlists WHERE id=?", (wid,)):
            raise KeyError(wid)
        pos = self._q("SELECT COALESCE(MAX(position), -1) + 1 AS p FROM watchlist_items WHERE watchlist_id=?", (wid,))[0]["p"]
        return self._x("INSERT OR IGNORE INTO watchlist_items VALUES (?,?,?)", (wid, key, pos)).rowcount > 0

    def watchlist_remove(self, wid: int, key: str) -> bool:
        return self._x("DELETE FROM watchlist_items WHERE watchlist_id=? AND instrument_key=?", (wid, key)).rowcount > 0

    def all_watchlist_keys(self) -> set[str]:
        return {r["instrument_key"] for r in self._q("SELECT DISTINCT instrument_key FROM watchlist_items")}

    # ---------------------------------------------------------------- alerts
    def insert_rule(self, r: dict) -> int:
        return int(self._x(
            "INSERT INTO alert_rules(instrument_key, condition, threshold, cooldown_s, repeat, hysteresis_pct,"
            " session_only, note, enabled, created_at, state_json) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (r["instrument_key"], r["condition"], r["threshold"], r["cooldown_s"], int(r["repeat"]),
             r["hysteresis_pct"], int(r["session_only"]), r.get("note"), int(r.get("enabled", True)),
             r["created_at"], json.dumps(r["state"]))).lastrowid)

    def rules(self) -> list[dict]:
        out = []
        for row in self._q("SELECT * FROM alert_rules ORDER BY id"):
            d = dict(row)
            d["repeat"], d["session_only"], d["enabled"] = bool(d["repeat"]), bool(d["session_only"]), bool(d["enabled"])
            d["state"] = json.loads(d.pop("state_json"))
            out.append(d)
        return out

    def update_rule_state(self, rule_id: int, state: dict, enabled: bool | None = None) -> None:
        if enabled is None:
            self._x("UPDATE alert_rules SET state_json=? WHERE id=?", (json.dumps(state), rule_id))
        else:
            self._x("UPDATE alert_rules SET state_json=?, enabled=? WHERE id=?", (json.dumps(state), int(enabled), rule_id))

    def set_rule_enabled(self, rule_id: int, enabled: bool) -> bool:
        return self._x("UPDATE alert_rules SET enabled=? WHERE id=?", (int(enabled), rule_id)).rowcount > 0

    def delete_rule(self, rule_id: int) -> bool:
        return self._x("DELETE FROM alert_rules WHERE id=?", (rule_id,)).rowcount > 0

    def insert_event(self, e: dict) -> int | None:
        """Idempotent on dedupe_key: returns None if this firing was already recorded."""
        cur = self._x(
            "INSERT OR IGNORE INTO alert_events(rule_id, dedupe_key, fired_at, instrument_key, symbol, condition,"
            " threshold, value, message, simulated) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (e["rule_id"], e["dedupe_key"], e["fired_at"], e["instrument_key"], e["symbol"], e["condition"],
             e["threshold"], e["value"], e["message"], int(e["simulated"])))
        return int(cur.lastrowid) if cur.rowcount else None

    def events(self, limit: int = 100, unacked_only: bool = False) -> list[dict]:
        where = "WHERE acknowledged_at IS NULL" if unacked_only else ""
        rows = self._q(f"SELECT * FROM alert_events {where} ORDER BY fired_at DESC, id DESC LIMIT ?", (limit,))
        return [{**dict(r), "simulated": bool(r["simulated"])} for r in rows]

    def ack_event(self, event_id: int, when: str | None = None) -> bool:
        return self._x("UPDATE alert_events SET acknowledged_at=? WHERE id=? AND acknowledged_at IS NULL",
                       (when or _now(), event_id)).rowcount > 0

    def audit(self, kind: str, ref: str | None = None, detail: str | None = None) -> None:
        self._x("INSERT INTO audit(ts, kind, ref, detail) VALUES (?,?,?,?)", (_now(), kind, ref, detail))

    def audit_tail(self, limit: int = 50) -> list[dict]:
        return [dict(r) for r in self._q("SELECT * FROM audit ORDER BY id DESC LIMIT ?", (limit,))]

    # ------------------------------------------------------------------ news
    def upsert_news(self, provider: str, items: list[dict]) -> int:
        n = 0
        for it in items:
            n += self._x("INSERT OR IGNORE INTO news_items(id, provider, published_at, received_at, payload_json)"
                         " VALUES (?,?,?,?,?)", (it["id"], provider, it.get("published_at"), it["received_at"],
                                                  json.dumps(it, default=str))).rowcount
        return n

    def recent_news(self, limit: int = 200) -> list[dict]:
        return [json.loads(r["payload_json"]) for r in
                self._q("SELECT payload_json FROM news_items ORDER BY published_at DESC LIMIT ?", (limit,))]

    def purge_news(self, before_iso: str) -> int:
        return self._x("DELETE FROM news_items WHERE received_at < ?", (before_iso,)).rowcount

    # ------------------------------------------------------------ daily bars
    def upsert_bars(self, key: str, rows: list[tuple[int, float | None, float | None, float | None, float, float | None]],
                    source: str) -> int:
        """rows: (epoch day, o, h, l, c, v)."""
        return self.upsert_bars_many([(key, rows)], source)

    def upsert_bars_many(self, items: list[tuple[str, list[tuple]]], source: str) -> int:
        """Several instruments in one transaction (bulk backfill). Safe to call from a worker thread."""
        flat = [(key, d, o, h, lo, c, v, source) for key, rows in items for d, o, h, lo, c, v in rows]
        with self._lock:
            self._conn.execute("BEGIN")
            try:
                self._conn.executemany("INSERT OR REPLACE INTO daily_bars VALUES (?,?,?,?,?,?,?,?)", flat)
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise
            self.bars_version += 1
        return len(flat)

    def bars_since(self, first_day: int, keys: set[str] | None = None) -> list[tuple]:
        """(key, d, h, c, v) tuples ordered by key and day (plain tuples: ~1M rows stay cheap)."""
        with self._lock:
            cur = self._conn.cursor()
            cur.row_factory = None
            rows = cur.execute("SELECT key, d, h, c, v FROM daily_bars WHERE d >= ? ORDER BY key, d", (first_day,)).fetchall()
        return rows if keys is None else [r for r in rows if r[0] in keys]

    def bars(self, key: str, first_day: int = 0) -> list[sqlite3.Row]:
        return self._q("SELECT d, o, h, l, c, v FROM daily_bars WHERE key=? AND d >= ? ORDER BY d", (key, first_day))

    def last_bar_days(self) -> dict[str, int]:
        return {r["key"]: r["d"] for r in self._q("SELECT key, MAX(d) AS d FROM daily_bars GROUP BY key")}

    def store_stats(self) -> dict:
        r = self._q("SELECT COUNT(*) AS bars, COUNT(DISTINCT key) AS keys, MIN(d) AS first, MAX(d) AS last FROM daily_bars")[0]
        by_source = {x["source"]: x["n"] for x in self._q("SELECT source, COUNT(DISTINCT key) AS n FROM daily_bars GROUP BY source")}
        return {"bars": r["bars"], "keys": r["keys"], "first_day": r["first"], "last_day": r["last"], "keys_by_source": by_source}

    # ----------------------------------------------------------- portfolios
    def portfolios(self) -> list[dict]:
        return [dict(r) for r in self._q("SELECT p.*, (SELECT COUNT(*) FROM transactions t WHERE t.portfolio_id=p.id) AS txns "
                                         "FROM portfolios p ORDER BY p.id")]

    def create_portfolio(self, name: str) -> int:
        return int(self._x("INSERT INTO portfolios(name, created_at) VALUES (?,?)", (name, _now())).lastrowid)

    def delete_portfolio(self, pid: int) -> bool:
        return self._x("DELETE FROM portfolios WHERE id=?", (pid,)).rowcount > 0

    def transactions(self, pid: int) -> list[dict]:
        return [dict(r) for r in self._q("SELECT * FROM transactions WHERE portfolio_id=? ORDER BY date, id", (pid,))]

    def add_transaction(self, pid: int, t: dict) -> int:
        return int(self._x("INSERT INTO transactions(portfolio_id, date, key, kind, qty, price, fees, currency, note, created_at) "
                           "VALUES (?,?,?,?,?,?,?,?,?,?)", (pid, t["date"], t["key"], t["kind"], t["qty"], t["price"], t["fees"],
                                                            t["currency"], t.get("note"), _now())).lastrowid)

    def delete_transaction(self, pid: int, tid: int) -> bool:
        return self._x("DELETE FROM transactions WHERE portfolio_id=? AND id=?", (pid, tid)).rowcount > 0

    # --------------------------------------------------------- signal rules
    def signal_rules(self) -> list[dict]:
        out = []
        for r in self._q("SELECT * FROM signal_rules ORDER BY id"):
            d = dict(r)
            d["params"], d["state"] = json.loads(d.pop("params_json")), json.loads(d.pop("state_json"))
            d["enabled"] = bool(d["enabled"])
            out.append(d)
        return out

    def add_signal_rule(self, kind: str, key: str | None, params: dict, cooldown_s: int, note: str | None) -> int:
        return int(self._x("INSERT INTO signal_rules(kind, instrument_key, params_json, cooldown_s, created_at, note) VALUES (?,?,?,?,?,?)",
                           (kind, key, json.dumps(params), cooldown_s, _now(), note)).lastrowid)

    def update_signal_rule(self, rid: int, **f: Any) -> None:
        cols = {"enabled": "enabled", "state": "state_json", "last_fired_at": "last_fired_at"}
        sets = [(cols[k], json.dumps(v) if k == "state" else (int(v) if k == "enabled" else v)) for k, v in f.items() if k in cols]
        if sets:
            self._x(f"UPDATE signal_rules SET {', '.join(f'{c}=?' for c, _ in sets)} WHERE id=?", [v for _, v in sets] + [rid])

    def delete_signal_rule(self, rid: int) -> bool:
        return self._x("DELETE FROM signal_rules WHERE id=?", (rid,)).rowcount > 0

    # --------------------------------------------------------- paper trading
    def paper_orders(self, status: str | None = None) -> list[dict]:
        sql, args = "SELECT * FROM paper_orders", ()
        if status:
            sql, args = sql + " WHERE status=?", (status,)
        return [dict(r) for r in self._q(sql + " ORDER BY id DESC", args)]

    def add_paper_order(self, o: dict) -> int:
        cols = ("created_at", "key", "side", "type", "qty", "limit_price", "stop_price", "status", "reason", "filled_at",
                "fill_price", "fees", "note")
        return int(self._x(f"INSERT INTO paper_orders({', '.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                           [o.get(c) for c in cols]).lastrowid)

    def update_paper_order(self, oid: int, **f: Any) -> None:
        allowed = ("status", "reason", "filled_at", "fill_price", "fees")
        cols = [k for k in f if k in allowed]
        if cols:
            self._x(f"UPDATE paper_orders SET {', '.join(f'{c}=?' for c in cols)} WHERE id=?", [f[c] for c in cols] + [oid])

    def reset_paper(self) -> None:
        self._x("DELETE FROM paper_orders")

    def journal(self, limit: int = 200) -> list[dict]:
        return [dict(r) for r in self._q("SELECT * FROM journal ORDER BY id DESC LIMIT ?", (limit,))]

    def add_journal(self, text: str, order_id: int | None, key: str | None, tags: str | None) -> int:
        return int(self._x("INSERT INTO journal(ts, order_id, instrument_key, text, tags) VALUES (?,?,?,?,?)",
                           (_now(), order_id, key, text, tags)).lastrowid)

    # ------------------------------------------------------ strategy desk
    def add_strat_trade(self, t: dict) -> int:
        cols = [c for c in STRAT_TRADE_COLS if c in t]
        return int(self._x(f"INSERT INTO strat_trades({', '.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                           [t[c] for c in cols]).lastrowid)

    def update_strat_trade(self, tid: int, **f: Any) -> None:
        cols = [k for k in f if k in STRAT_TRADE_COLS and k not in ("strategy", "bucket", "key", "signal_ts")]
        if cols:
            self._x(f"UPDATE strat_trades SET {', '.join(f'{c}=?' for c in cols)} WHERE id=?", [f[c] for c in cols] + [tid])

    def strat_trades(self, status: str | tuple[str, ...] | None = None, strategy: str | None = None,
                     limit: int = 5000, since: str | None = None) -> list[dict]:
        where, args = [], []
        if status:
            st = (status,) if isinstance(status, str) else status
            where.append(f"status IN ({','.join('?' * len(st))})")
            args += list(st)
        if strategy:
            where.append("strategy=?")
            args.append(strategy)
        if since:
            where.append("signal_ts>=?")
            args.append(since)
        sql = "SELECT * FROM strat_trades" + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY id DESC LIMIT ?"
        return [dict(r) for r in self._q(sql, args + [limit])]

    def reset_strat(self) -> None:
        self._x("DELETE FROM strat_trades")
        self._x("DELETE FROM strat_alloc")

    def add_strat_alloc(self, rows: list[dict]) -> None:
        cols = ("ts", "strategy", "context", "n", "mean", "sd", "p_positive", "weight", "status", "note")
        with self._lock:
            self._conn.executemany(f"INSERT INTO strat_alloc({', '.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                                   [[r.get(c) for c in cols] for r in rows])

    def strat_alloc(self, limit: int = 500) -> list[dict]:
        return [dict(r) for r in self._q("SELECT * FROM strat_alloc ORDER BY id DESC LIMIT ?", (limit,))]

    def add_live_alert(self, a: dict) -> int | None:
        cols = ("ts", "category", "severity", "bucket", "direction", "key", "symbol", "title", "note", "data_json", "dedupe")
        try:
            return int(self._x(f"INSERT INTO live_alerts({', '.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                               [a.get(c) for c in cols]).lastrowid)
        except sqlite3.IntegrityError:
            return None            # same dedupe token: already recorded

    def live_alerts(self, limit: int = 200, after_id: int = 0, category: str | None = None) -> list[dict]:
        sql, args = "SELECT * FROM live_alerts WHERE id>?", [after_id]
        if category:
            sql, args = sql + " AND category=?", args + [category]
        rows = self._q(sql + " ORDER BY id DESC LIMIT ?", args + [limit])
        return [{**dict(r), "data": json.loads(r["data_json"])} for r in rows]

    def purge_live_alerts(self, before_iso: str) -> int:
        return self._x("DELETE FROM live_alerts WHERE ts<?", (before_iso,)).rowcount

    # ------------------------------------------------------------- settings
    def kv_get(self, k: str, default: Any = None) -> Any:
        rows = self._q("SELECT v FROM kv WHERE k=?", (k,))
        return json.loads(rows[0]["v"]) if rows else default

    def kv_set(self, k: str, v: Any) -> None:
        self._x("INSERT OR REPLACE INTO kv VALUES (?,?)", (k, json.dumps(v)))

    # ----------------------------------------------------------------- ticks
    def insert_ticks(self, rows: list[tuple[str, str, float, float | None, str]]) -> int:
        with self._lock:
            self._conn.execute("BEGIN")
            self._conn.executemany("INSERT INTO ticks VALUES (?,?,?,?,?)", rows)
            self._conn.execute("COMMIT")
        return len(rows)

    def ticks(self, key: str, since_iso: str, limit: int = 20000) -> list[dict]:
        return [dict(r) for r in self._q("SELECT ts, last, volume, status FROM ticks WHERE key=? AND ts>=? ORDER BY ts LIMIT ?",
                                         (key, since_iso, limit))]

    def purge_ticks(self, before_iso: str) -> int:
        return self._x("DELETE FROM ticks WHERE ts < ?", (before_iso,)).rowcount

    def tick_stats(self) -> dict:
        r = self._q("SELECT COUNT(*) AS n, COUNT(DISTINCT key) AS keys, MIN(ts) AS first, MAX(ts) AS last FROM ticks")[0]
        return dict(r)

    # ------------------------------------------------------------------ jobs
    def create_job(self, kind: str, params: dict, total: int) -> int:
        return int(self._x("INSERT INTO jobs(kind, params_json, state, total, created_at) VALUES (?,?,?,?,?)",
                           (kind, json.dumps(params), "queued", total, _now())).lastrowid)

    def update_job(self, job_id: int, **fields: Any) -> None:
        allowed = {"state", "total", "done", "failed", "skipped", "started_at", "finished_at", "error"}
        cols = [k for k in fields if k in allowed]
        if cols:
            self._x(f"UPDATE jobs SET {', '.join(f'{c}=?' for c in cols)} WHERE id=?", [fields[c] for c in cols] + [job_id])

    def jobs(self, limit: int = 20) -> list[dict]:
        out = []
        for r in self._q("SELECT * FROM jobs ORDER BY id DESC LIMIT ?", (limit,)):
            d = dict(r)
            d["params"] = json.loads(d.pop("params_json"))
            out.append(d)
        return out

    def interrupt_running_jobs(self) -> int:
        """Jobs cannot survive a restart: mark any left 'running'/'queued' as interrupted."""
        return self._x("UPDATE jobs SET state='interrupted', finished_at=? WHERE state IN ('running','queued')",
                       (_now(),)).rowcount
