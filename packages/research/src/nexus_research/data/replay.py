"""Deterministic replay of recorder output (raw layer).

Events are ordered by (available_at, run_id, sequence): the order in which a live process could have seen them.
``stream_hash`` is a running SHA-256 over (event_id, payload_hash) in replay order: two replays of the same files
must give the same hash (record -> replay equality), and a gap or duplicate shows up as a different hash.
"""
from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Iterator

import duckdb
import pandas as pd

from .schema import ENVELOPE_COLUMNS


def load_events(root: str | Path, feeds: list[str] | None = None, start=None, end=None,
                instruments: list[str] | None = None) -> pd.DataFrame:
    root = Path(root)
    glob = (root / "**" / "*.parquet").as_posix()
    conds, params = [], []
    if feeds:
        conds.append("feed IN (SELECT * FROM UNNEST(?))")
        params.append(feeds)
    if instruments:
        conds.append("instrument_id IN (SELECT * FROM UNNEST(?))")
        params.append(instruments)
    if start is not None:
        conds.append("available_at >= ?")
        params.append(pd.Timestamp(start, tz="UTC").to_pydatetime())
    if end is not None:
        conds.append("available_at < ?")
        params.append(pd.Timestamp(end, tz="UTC").to_pydatetime())
    where = ("WHERE " + " AND ".join(conds)) if conds else ""
    q = (f"SELECT {', '.join(ENVELOPE_COLUMNS)} FROM read_parquet('{glob}', hive_partitioning = false, union_by_name = true) "
         f"{where} ORDER BY available_at, run_id, sequence")
    return duckdb.connect().execute(q, params).df()


def replay(events: pd.DataFrame, batch: int = 1000) -> Iterator[pd.DataFrame]:
    ordered = events.sort_values(["available_at", "run_id", "sequence"], kind="mergesort")
    for i in range(0, len(ordered), batch):
        yield ordered.iloc[i:i + batch]


def stream_hash(events: pd.DataFrame) -> str:
    h = hashlib.sha256()
    for b in replay(events):
        for eid, ph in zip(b["event_id"].astype(str), b["payload_hash"].astype(str)):
            h.update(eid.encode())
            h.update(ph.encode())
    return h.hexdigest()


def gaps(events: pd.DataFrame) -> pd.DataFrame:
    """Sequence gaps within each run (missing sequence numbers) and explicit gap markers."""
    rows = []
    for run, g in events.groupby("run_id"):
        seq = g["sequence"].sort_values().to_numpy()
        missing = int((seq[-1] - seq[0] + 1) - len(set(seq))) if len(seq) else 0
        rows.append({"run_id": run, "events": len(g), "missing_sequences": missing,
                     "gap_markers": int((g["feed"] == "gap").sum())})
    return pd.DataFrame(rows)
