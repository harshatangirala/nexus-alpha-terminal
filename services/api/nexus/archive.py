"""Alpha X market archive: the canonical, append-only raw layer for research (G1).

It owns no connection of its own. It is fed by the terminal's hub (quotes), depth and CAS services and the
provider (news, option chains, company info, technicals, movers), so Dhan is polled once for both the live UI and
research, under one rate limiter and one 5-socket budget.

Every event is a canonical envelope (must match ``packages/research/src/nexus_research/data/schema.py``):
event_id, schema_version, instrument_id, provider, feed, source_ts (from the packet, or null: never invented),
received_at, available_at (= received_at for live recording), sequence (per run), run_id, quality (bit flags),
session, payload (JSON text), payload_hash. Parts are zstd Parquet files under
``<root>/feed=<feed>/date=<IST date>/part-<run>-<first seq>.parquet`` with an append-only ``_manifest.jsonl``
(rows, SHA-256, sequence range, time range). Recording pauses with an explicit gap marker when free disk falls below
``min_free_gb``; nothing is silently dropped or back-filled.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import shutil
import time as _time
import uuid
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

import pyarrow as pa
import pyarrow.parquet as pq

from .sessions import IST, is_regular_open

log = logging.getLogger(__name__)
SCHEMA_VERSION = 1
ENVELOPE_COLUMNS = ["event_id", "schema_version", "instrument_id", "provider", "feed", "source_ts", "received_at",
                    "available_at", "sequence", "run_id", "quality", "session", "payload", "payload_hash"]
Q_NO_SOURCE_TS, Q_STALE, Q_CROSSED_BOOK, Q_PARTIAL_BOOK, Q_GAP_BEFORE, Q_MARKET_CLOSED, Q_DUPLICATE = 1, 2, 4, 8, 16, 32, 64
_NS = uuid.UUID("6f1c4d0e-2b7a-4c55-9a51-4e8f3b2d7c10")
_SCHEMA = pa.schema([("event_id", pa.string()), ("schema_version", pa.int16()), ("instrument_id", pa.string()),
                     ("provider", pa.string()), ("feed", pa.string()), ("source_ts", pa.timestamp("us", tz="UTC")),
                     ("received_at", pa.timestamp("us", tz="UTC")), ("available_at", pa.timestamp("us", tz="UTC")),
                     ("sequence", pa.int64()), ("run_id", pa.string()), ("quality", pa.int32()), ("session", pa.string()),
                     ("payload", pa.string()), ("payload_hash", pa.string())])


class MarketArchive:
    def __init__(self, root: Path, clock: Callable[[], datetime], *, flush_s: float = 30.0, min_free_gb: float = 3.0,
                 book_min_interval_s: float = 1.0, max_buffer: int = 50_000, provider: str = "dhan") -> None:
        self.root, self.clock = Path(root), clock
        self.flush_s, self.min_free_gb = flush_s, min_free_gb
        self.book_min_interval_s, self.max_buffer, self.provider = book_min_interval_s, max_buffer, provider
        self.run_id = clock().strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:6]
        self.seq = 0
        self._buf: dict[str, list[dict]] = defaultdict(list)
        self._last_hash: dict[tuple[str, str], str] = {}
        self._last_book: dict[tuple[str, int], float] = {}
        self._seen_news: set[str] = set()
        self.counts: Counter[str] = Counter()
        self.flags: Counter[str] = Counter()
        self.files = 0
        self.bytes_written = 0
        self.paused_reason: str | None = None
        self.last_flush: datetime | None = None
        self.errors: list[str] = []
        self.started_at = clock()
        self.gap("recorder started (events before this run are not covered)")

    # ------------------------------------------------------------------ envelope
    def _session(self, instrument_id: str, now: datetime) -> str:
        market = "US" if ":INX_EQ:" in instrument_id else "IN"
        return f"{market}:{'REGULAR' if is_regular_open(market, now) else 'CLOSED'}"

    def record(self, feed: str, instrument_id: str, payload: Any, source_ts: datetime | None = None,
               quality: int = 0, force: bool = False) -> None:
        if self.paused_reason and not force:
            self.counts["dropped_while_paused"] += 1
            return
        now = self.clock()
        text = json.dumps(payload, separators=(",", ":"), sort_keys=True, default=str)
        ph = hashlib.sha256(text.encode()).hexdigest()
        q = quality | (Q_NO_SOURCE_TS if source_ts is None else 0)
        session = self._session(instrument_id, now)
        if session.endswith("CLOSED"):
            q |= Q_MARKET_CLOSED
        if self._last_hash.get((feed, instrument_id)) == ph:
            q |= Q_DUPLICATE
        self._last_hash[(feed, instrument_id)] = ph
        self.seq += 1
        self._buf[feed].append({
            "event_id": uuid.uuid5(_NS, f"{self.run_id}:{self.seq}").hex, "schema_version": SCHEMA_VERSION,
            "instrument_id": instrument_id, "provider": self.provider, "feed": feed,
            "source_ts": source_ts.astimezone(timezone.utc) if source_ts else None, "received_at": now, "available_at": now,
            "sequence": self.seq, "run_id": self.run_id, "quality": q, "session": session, "payload": text, "payload_hash": ph})
        self.counts[feed] += 1
        for bit, name in ((Q_CROSSED_BOOK, "crossed"), (Q_PARTIAL_BOOK, "partial"), (Q_DUPLICATE, "duplicate")):
            if q & bit:
                self.flags[name] += 1
        if sum(len(v) for v in self._buf.values()) >= self.max_buffer:
            self.flush()

    def gap(self, reason: str, instrument_id: str = "*") -> None:
        self.record("gap", instrument_id, {"reason": reason}, quality=Q_GAP_BEFORE, force=True)

    # ------------------------------------------------------------------ hooks
    def on_quote(self, q) -> None:
        """Hub listener: every quote the terminal ingests (REST or stream)."""
        d = q.model_dump(mode="json")
        prov = d.pop("prov", {}) or {}
        d["status"], d["via"] = prov.get("status"), prov.get("note") or "rest"
        self.record("quote", q.key, d, source_ts=getattr(q.prov, "exchange_ts", None))

    def on_book(self, key: str, depth: int, book: dict) -> None:
        """Depth listener, sampled to at most one snapshot per ``book_min_interval_s`` per (instrument, depth)."""
        t = _time.monotonic()
        if t - self._last_book.get((key, depth), -1e9) < self.book_min_interval_s:
            return
        self._last_book[(key, depth)] = t
        bids, asks = book.get("bids") or [], book.get("asks") or []
        q = 0
        if not bids or not asks:
            q |= Q_PARTIAL_BOOK
        elif bids[0][0] >= asks[0][0]:
            q |= Q_CROSSED_BOOK
        self.record("depth20" if depth == 20 else "depth200", key, {"bids": bids, "asks": asks, "depth": depth}, quality=q)

    def on_news(self, items) -> None:
        """Provider news sink: records each headline once per run, at the time this process first saw it."""
        for it in items:
            if it.id in self._seen_news:
                continue
            self._seen_news.add(it.id)
            keys = it.instrument_keys or ["*"]
            self.record("news", keys[0], it.model_dump(mode="json"), source_ts=it.published_at)

    def on_cas(self, key: str, fields: dict) -> None:
        self.record("cas", key, fields)

    # ------------------------------------------------------------------ storage
    def _free_gb(self) -> float:
        self.root.mkdir(parents=True, exist_ok=True)
        return shutil.disk_usage(self.root).free / 1e9

    def flush(self) -> int:
        written = 0
        free = self._free_gb()
        if free < self.min_free_gb and not self.paused_reason:
            self.paused_reason = f"free disk {free:.1f} GB below {self.min_free_gb} GB"
            log.error("market archive paused: %s", self.paused_reason)
            self.gap(f"recording paused: {self.paused_reason}")
        elif self.paused_reason and free >= self.min_free_gb + 0.5:
            self.gap(f"recording resumed after: {self.paused_reason}")
            self.paused_reason = None
        for feed in list(self._buf):
            rows, self._buf[feed] = self._buf[feed], []
            if not rows:
                continue
            by_day: dict[str, list[dict]] = defaultdict(list)
            for r in rows:
                by_day[r["received_at"].astimezone(IST).date().isoformat()].append(r)
            for day, part in by_day.items():
                d = self.root / f"feed={feed}" / f"date={day}"
                d.mkdir(parents=True, exist_ok=True)
                f = d / f"part-{self.run_id}-{part[0]['sequence']:010d}.parquet"
                try:
                    pq.write_table(pa.Table.from_pylist(part, schema=_SCHEMA), f, compression="zstd")
                except Exception as exc:          # keep the rows: retry on the next flush
                    self._buf[feed] = part + self._buf[feed]
                    self.errors.append(f"{type(exc).__name__}: {exc}"[:200])
                    log.exception("archive write failed")
                    continue
                data = f.read_bytes()
                rec = {"file": f.relative_to(self.root).as_posix(), "rows": len(part), "sha256": hashlib.sha256(data).hexdigest(),
                       "bytes": len(data), "run_id": self.run_id, "first_seq": part[0]["sequence"], "last_seq": part[-1]["sequence"],
                       "min_available_at": min(r["available_at"] for r in part).isoformat(),
                       "max_available_at": max(r["available_at"] for r in part).isoformat()}
                with open(self.root / "_manifest.jsonl", "a", encoding="utf-8", newline="\n") as fh:
                    fh.write(json.dumps(rec) + "\n")
                self.files += 1
                self.bytes_written += len(data)
                written += len(part)
        self.last_flush = self.clock()
        return written

    async def run(self, stop: asyncio.Event) -> None:
        while not stop.is_set():
            try:
                await asyncio.wait_for(stop.wait(), timeout=self.flush_s)
            except asyncio.TimeoutError:
                pass
            try:
                await asyncio.to_thread(self.flush)
            except Exception:
                log.exception("archive flush failed")
        self.gap("recorder stopped")
        self.flush()

    def status(self) -> dict:
        hours = max((self.clock() - self.started_at).total_seconds() / 3600, 1e-6)
        return {"run_id": self.run_id, "root": str(self.root), "events": dict(self.counts), "flags": dict(self.flags),
                "buffered": sum(len(v) for v in self._buf.values()), "files": self.files, "bytes_written": self.bytes_written,
                "bytes_per_hour": round(self.bytes_written / hours), "free_gb": round(self._free_gb(), 1),
                "paused": self.paused_reason, "last_flush": self.last_flush.isoformat() if self.last_flush else None,
                "errors": self.errors[-5:]}


class ArchiveScheduler:
    """Periodic snapshots the archive needs beyond what the live UI requests: option chains, movers, company info
    and technicals. Uses the provider's normal (cached, rate-limited) methods."""

    def __init__(self, archive: MarketArchive, provider, universe: list[str], option_underlyings: list[str],
                 clock: Callable[[], datetime], chain_every_s: float = 60.0, movers_every_s: float = 300.0) -> None:
        self.a, self.p, self.universe, self.unders = archive, provider, universe, option_underlyings
        self.clock, self.chain_every_s, self.movers_every_s = clock, chain_every_s, movers_every_s
        self._last: dict[str, float] = {}
        self._daily_done: str | None = None

    def _due(self, name: str, every: float) -> bool:
        t = _time.monotonic()
        if t - self._last.get(name, -1e9) >= every:
            self._last[name] = t
            return True
        return False

    def _watch_reconnects(self) -> None:
        """A feed that reconnected may have missed packets: mark the gap instead of pretending continuity."""
        feeds = {"india": getattr(self.p, "feed", None), "us": getattr(self.p, "us_feed", None)}
        for name, feed in feeds.items():
            if feed is None:
                continue
            c = getattr(feed, "connects", 0)
            prev = self._last.get(f"connects:{name}")
            if prev is not None and c != prev:
                self.a.gap(f"{name} feed reconnected (connects {int(prev)} -> {c})")
            self._last[f"connects:{name}"] = c

    async def tick(self) -> None:
        self._watch_reconnects()
        now = self.clock()
        if is_regular_open("IN", now):
            if self._due("chains", self.chain_every_s):
                for key in self.unders:
                    try:
                        exps = await self.p.option_expiries(key)
                        if exps:
                            ch = await self.p.option_chain(key, exps[0], 25)
                            self.a.record("option_chain", key, ch.model_dump(mode="json"))
                    except Exception as exc:
                        self.a.errors.append(f"chain {key}: {type(exc).__name__}")
            if self._due("movers", self.movers_every_s):
                for cat in ("gainers", "losers"):
                    try:
                        rows = await self.p.movers(cat, 20)
                        self.a.record("movers", f"*:{cat}", [r.model_dump(mode="json") for r in rows])
                    except Exception as exc:
                        self.a.errors.append(f"movers: {type(exc).__name__}")
        ist = now.astimezone(IST)
        day = ist.date().isoformat()
        if ist.hour >= 16 and ist.weekday() < 5 and self._daily_done != day:
            self._daily_done = day
            for key in self.universe:
                try:
                    data, prov = await self.p.company(key)
                    if data:
                        self.a.record("company_info", key, data)
                    vals, basis = await self.p.technical(key)
                    if vals:
                        self.a.record("technical", key, {"values": vals, "basis": basis})
                except Exception as exc:
                    self.a.errors.append(f"daily {key}: {type(exc).__name__}")

    async def run(self, stop: asyncio.Event) -> None:
        while not stop.is_set():
            try:
                await self.tick()
            except Exception:
                log.exception("archive scheduler tick failed")
            try:
                await asyncio.wait_for(stop.wait(), timeout=15)
            except asyncio.TimeoutError:
                pass
