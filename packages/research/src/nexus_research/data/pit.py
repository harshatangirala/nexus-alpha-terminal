"""Bitemporal point-in-time store on partitioned Parquet, queried with DuckDB.

Each dataset row has ``entity_id``, ``event_time`` (when the fact is about) and ``available_at`` (when it was first
knowable: filing acceptance, news first-seen, bar close + publication delay, recorder receipt). Writes are
append-only new part files with a manifest line (rows, SHA-256); revisions are new rows, never edits.

``as_of(dataset, t)`` returns, per entity, the latest fact with ``available_at <= t``: adding rows that become
available after ``t`` cannot change the answer (tested). ``asof_join`` attaches, to each decision row, the latest
fact available at that row's decision time.
"""
from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timezone
from pathlib import Path

import duckdb
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

REQUIRED = ("entity_id", "event_time", "available_at")


def _utc(s: pd.Series) -> pd.Series:
    s = pd.to_datetime(s, utc=True) if pd.api.types.is_datetime64_any_dtype(s) else pd.to_datetime(s, utc=True, format="ISO8601")
    return s.dt.tz_convert("UTC")


class PITStore:
    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)

    def _dir(self, dataset: str) -> Path:
        if not dataset.replace("_", "").replace("-", "").isalnum():
            raise ValueError("dataset names are alphanumeric with - or _")
        return self.root / dataset

    def write(self, dataset: str, df: pd.DataFrame, source: str = "") -> dict:
        missing = [c for c in REQUIRED if c not in df.columns]
        if missing:
            raise ValueError(f"missing columns {missing}")
        out = df.copy()
        out["event_time"] = _utc(out["event_time"])
        out["available_at"] = _utc(out["available_at"])
        if (out["available_at"] < out["event_time"]).any() and not out.attrs.get("allow_available_before_event"):
            raise ValueError("available_at earlier than event_time: a fact cannot be known before it happens")
        out["ingested_at"] = pd.Timestamp.now(tz="UTC")
        out["source"] = source
        d = self._dir(dataset)
        part_dir = d / f"ingest_date={datetime.now(timezone.utc).date().isoformat()}"
        part_dir.mkdir(parents=True, exist_ok=True)
        f = part_dir / f"part-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%f')}-{uuid.uuid4().hex[:8]}.parquet"
        pq.write_table(pa.Table.from_pandas(out, preserve_index=False), f, compression="zstd")
        sha = hashlib.sha256(f.read_bytes()).hexdigest()
        rec = {"file": f.relative_to(self.root).as_posix(), "rows": len(out), "sha256": sha, "source": source,
               "written_utc": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        with open(d / "_manifest.jsonl", "a", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps(rec) + "\n")
        return rec

    def _glob(self, dataset: str) -> str:
        return (self._dir(dataset) / "**" / "*.parquet").as_posix()

    def verify(self, dataset: str) -> list[str]:
        """Every manifest file present with its recorded hash."""
        d = self._dir(dataset)
        probs = []
        for line in (d / "_manifest.jsonl").read_text(encoding="utf-8").splitlines():
            rec = json.loads(line)
            f = self.root / rec["file"]
            if not f.is_file():
                probs.append(f"missing {rec['file']}")
            elif hashlib.sha256(f.read_bytes()).hexdigest() != rec["sha256"]:
                probs.append(f"changed {rec['file']}")
        return probs

    def as_of(self, dataset: str, t, entity_ids: list[str] | None = None) -> pd.DataFrame:
        ts = pd.Timestamp(t)
        ts = ts.tz_localize("UTC") if ts.tzinfo is None else ts.tz_convert("UTC")
        con = duckdb.connect()
        where = "available_at <= ?"
        params: list = [ts.to_pydatetime()]
        if entity_ids is not None:
            where += " AND entity_id IN (SELECT * FROM UNNEST(?))"
            params.append(list(entity_ids))
        q = f"""SELECT * EXCLUDE (rn) FROM (
                  SELECT *, row_number() OVER (PARTITION BY entity_id ORDER BY event_time DESC, available_at DESC) rn
                  FROM read_parquet('{self._glob(dataset)}', hive_partitioning = false, union_by_name = true)
                  WHERE {where}) WHERE rn = 1 ORDER BY entity_id"""
        return con.execute(q, params).df()

    def asof_join(self, decisions: pd.DataFrame, dataset: str, decision_col: str = "decision_time",
                  value_cols: list[str] | None = None) -> pd.DataFrame:
        """Left rows keep their order; each gets the latest fact with available_at <= its decision time."""
        left = decisions.copy()
        left["_row"] = range(len(left))
        left[decision_col] = _utc(left[decision_col])
        con = duckdb.connect()
        con.register("lft", left)
        cols = ", ".join(f"r.{c}" for c in (value_cols or [])) or "r.*"
        q = f"""SELECT l.*, {cols}, r.available_at AS fact_available_at, r.event_time AS fact_event_time
                FROM lft l ASOF LEFT JOIN
                  (SELECT * FROM read_parquet('{self._glob(dataset)}', hive_partitioning = false, union_by_name = true)) r
                ON l.entity_id = r.entity_id AND l.{decision_col} >= r.available_at
                ORDER BY l._row"""
        return con.execute(q).df().drop(columns="_row")
