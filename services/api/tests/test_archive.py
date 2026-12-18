"""Alpha X market archive: canonical envelopes, quality flags, sampling, disk guard, manifest integrity."""
import asyncio
import hashlib
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pyarrow.parquet as pq

from nexus import archive as A
from nexus.archive import ArchiveScheduler, MarketArchive


class Clock:
    def __init__(self, t: datetime) -> None:
        self.t = t

    def __call__(self) -> datetime:
        return self.t


def quote(key="dhan:NSE_EQ:2885", last=1300.0):
    prov = SimpleNamespace(exchange_ts=None)
    q = SimpleNamespace(key=key, prov=prov)
    q.model_dump = lambda mode="json": {"key": key, "last": last, "prov": {"status": "LIVE", "note": "stream"}}
    return q


def read_all(root):
    rows = []
    for f in sorted(root.rglob("*.parquet")):
        rows += pq.read_table(f).to_pylist()
    return sorted(rows, key=lambda r: r["sequence"])


def test_envelope_columns_match_research_schema(tmp_path):
    clk = Clock(datetime(2026, 12, 4, 5, 0, tzinfo=timezone.utc))      # 10:30 IST, session open
    a = MarketArchive(tmp_path, clk)
    a.on_quote(quote())
    a.flush()
    rows = read_all(tmp_path)
    assert list(rows[0].keys()) == A.ENVELOPE_COLUMNS
    gap, q = rows
    assert gap["feed"] == "gap" and q["feed"] == "quote" and q["session"] == "IN:REGULAR"
    assert q["quality"] & A.Q_NO_SOURCE_TS and not q["quality"] & A.Q_MARKET_CLOSED
    assert q["payload_hash"] == hashlib.sha256(q["payload"].encode()).hexdigest()
    assert json.loads(q["payload"])["via"] == "stream"


def test_duplicates_flagged_not_dropped_and_closed_session_flag(tmp_path):
    clk = Clock(datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc))      # 17:30 IST, closed
    a = MarketArchive(tmp_path, clk)
    a.on_quote(quote())
    a.on_quote(quote())
    a.flush()
    q = [r for r in read_all(tmp_path) if r["feed"] == "quote"]
    assert len(q) == 2 and not q[0]["quality"] & A.Q_DUPLICATE and q[1]["quality"] & A.Q_DUPLICATE
    assert all(r["quality"] & A.Q_MARKET_CLOSED for r in q)


def test_book_sampling_and_book_quality(tmp_path):
    clk = Clock(datetime(2026, 12, 4, 5, 0, tzinfo=timezone.utc))
    a = MarketArchive(tmp_path, clk, book_min_interval_s=60)
    a.on_book("dhan:NSE_EQ:2885", 20, {"bids": [[100.0, 5, 1]], "asks": [[100.5, 3, 1]]})
    a.on_book("dhan:NSE_EQ:2885", 20, {"bids": [[100.1, 5, 1]], "asks": [[100.5, 3, 1]]})    # within the interval: skipped
    a.on_book("dhan:NSE_EQ:1333", 20, {"bids": [[101.0, 5, 1]], "asks": [[100.5, 3, 1]]})    # crossed
    a.on_book("dhan:NSE_EQ:4963", 200, {"bids": [[10.0, 1, 1]], "asks": []})                 # one side missing
    a.flush()
    books = [r for r in read_all(tmp_path) if r["feed"].startswith("depth")]
    assert len(books) == 3
    assert books[1]["quality"] & A.Q_CROSSED_BOOK and books[2]["quality"] & A.Q_PARTIAL_BOOK
    assert books[2]["feed"] == "depth200"


def test_news_recorded_once_per_run_at_first_seen_time(tmp_path):
    clk = Clock(datetime(2026, 12, 4, 5, 0, tzinfo=timezone.utc))
    a = MarketArchive(tmp_path, clk)
    item = SimpleNamespace(id="n1", instrument_keys=["dhan:NSE_EQ:2885"], published_at=datetime(2026, 12, 4, 4, 55, tzinfo=timezone.utc))
    item.model_dump = lambda mode="json": {"id": "n1", "title": "t"}
    a.on_news([item])
    clk.t += timedelta(minutes=1)
    a.on_news([item])
    a.flush()
    news = [r for r in read_all(tmp_path) if r["feed"] == "news"]
    assert len(news) == 1 and news[0]["source_ts"].isoformat().startswith("2026-12-04T04:55")
    assert news[0]["received_at"].isoformat().startswith("2026-12-04T05:00")


def test_low_disk_pauses_with_gap_marker(tmp_path, monkeypatch):
    clk = Clock(datetime(2026, 12, 4, 5, 0, tzinfo=timezone.utc))
    a = MarketArchive(tmp_path, clk, min_free_gb=10_000)                  # impossible floor -> pause
    a.flush()
    assert a.paused_reason
    a.on_quote(quote())
    assert a.counts["dropped_while_paused"] == 1
    a.flush()
    gaps = [json.loads(r["payload"])["reason"] for r in read_all(tmp_path) if r["feed"] == "gap"]
    assert any("paused" in g for g in gaps)


def test_manifest_hashes_match_files(tmp_path):
    clk = Clock(datetime(2026, 12, 4, 5, 0, tzinfo=timezone.utc))
    a = MarketArchive(tmp_path, clk)
    for i in range(5):
        a.on_quote(quote(last=1300 + i))
    a.flush()
    recs = [json.loads(x) for x in (tmp_path / "_manifest.jsonl").read_text().splitlines()]
    assert sum(r["rows"] for r in recs) == 6
    for r in recs:
        assert hashlib.sha256((tmp_path / r["file"]).read_bytes()).hexdigest() == r["sha256"]


def test_scheduler_marks_feed_reconnects_and_snapshots_chains(tmp_path):
    clk = Clock(datetime(2026, 12, 4, 5, 0, tzinfo=timezone.utc))
    a = MarketArchive(tmp_path, clk)
    chain = SimpleNamespace(model_dump=lambda mode="json": {"rows": [1, 2]})

    async def expiries(key):
        return ["2026-12-08"]

    async def option_chain(key, exp, n):
        return chain

    async def movers(cat, n):
        return []
    feed = SimpleNamespace(connects=1)
    prov = SimpleNamespace(feed=feed, us_feed=None, option_expiries=expiries, option_chain=option_chain, movers=movers)
    s = ArchiveScheduler(a, prov, [], ["dhan:IDX_I:13"], clk)
    asyncio.run(s.tick())
    feed.connects = 2
    asyncio.run(s.tick())
    a.flush()
    rows = read_all(tmp_path)
    assert any(r["feed"] == "option_chain" for r in rows)
    assert any(r["feed"] == "gap" and "reconnected" in r["payload"] for r in rows)
