"""Universe for Tangirala Terminal: cap buckets, every NSE index and their constituents, mapped to Dhan keys.

Constituent lists are niftyindices.com's public CSV downloads (cached under data/cache/nse_indices, refreshed
weekly in the background). Parsing only: the files are untrusted data and never executed.
"""
from __future__ import annotations

import csv
import io
import logging
import time
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

from .registry import BUCKETS, GROUP_LABEL, INDICES, NO_EXPAND, SERIES_OK, slug

log = logging.getLogger(__name__)
NI_BASE = "https://www.niftyindices.com/IndexConstituent/"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131 Safari/537.36"
REFRESH_AFTER_S = 7 * 86400


@dataclass
class StockMeta:
    key: str
    sym: str
    name: str
    industry: str
    isin: str
    bucket: str                     # LARGE / MID / SMALL / MICRO / OTHER
    indices: list[str] = field(default_factory=list)   # index ids


@dataclass
class IndexMeta:
    id: str
    name: str
    long: str
    group: str
    family: str | None
    key: str | None                 # dhan:IDX_I:<id> when Dhan streams it
    csv: str | None
    members: list[str] = field(default_factory=list)   # stock keys
    listed: int = 0                 # rows in the constituent file
    unmapped: list[str] = field(default_factory=list)


def read_constituents(path: Path) -> list[dict]:
    text = path.read_text(encoding="utf-8-sig", errors="replace")
    rows = []
    for r in csv.DictReader(io.StringIO(text)):
        sym = (r.get("Symbol") or "").strip()
        if not sym:
            continue
        rows.append({"sym": sym, "name": (r.get("Company Name") or "").strip(), "industry": (r.get("Industry") or "").strip(),
                     "series": (r.get("Series") or "").strip(), "isin": (r.get("ISIN Code") or "").strip()})
    return rows


def download(name: str, dest: Path, timeout: float = 25.0) -> bool:
    req = urllib.request.Request(NI_BASE + name, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:      # public file, parse-only
        body = r.read()
    if not body[:12].lower().startswith(b"company name"):
        return False
    tmp = dest.with_suffix(".part")
    tmp.write_bytes(body)
    tmp.replace(dest)
    return True


def refresh_files(cache: Path, *, force: bool = False) -> dict:
    """Download missing or week-old constituent files. Blocking: run in a thread."""
    cache.mkdir(parents=True, exist_ok=True)
    got, failed = [], []
    for name in sorted({r[4] for r in INDICES if r[4]}):
        p = cache / name
        if p.exists() and not force and time.time() - p.stat().st_mtime < REFRESH_AFTER_S:
            continue
        try:
            (got if download(name, p) else failed).append(name)
        except Exception as exc:                      # keep the old copy; report the failure
            failed.append(f"{name}: {type(exc).__name__}")
        time.sleep(0.2)
    return {"downloaded": got, "failed": failed}


class Universe:
    def __init__(self, cache: Path) -> None:
        self.cache = cache
        self.stocks: dict[str, StockMeta] = {}
        self.indices: list[IndexMeta] = []
        self.by_id: dict[str, IndexMeta] = {}
        self.unmapped: list[str] = []
        self.loaded_at: float | None = None

    def build(self, instruments) -> None:
        """instruments: iterable of catalog Instruments (NSE_EQ equities are matched by symbol, then ISIN)."""
        by_sym, by_isin = {}, {}
        for inst in instruments:
            if inst.segment != "NSE_EQ":
                continue
            by_sym.setdefault(inst.symbol.upper(), inst)
            if inst.isin:
                by_isin.setdefault(inst.isin.upper(), inst)
        stocks: dict[str, StockMeta] = {}
        indices: list[IndexMeta] = []
        unmapped: set[str] = set()
        rows_by_csv: dict[str, list[dict]] = {}
        for name, group, family, dhan_id, csv_name, long in INDICES:
            im = IndexMeta(id=slug(name), name=name, long=long, group=group, family=family,
                           key=f"dhan:IDX_I:{dhan_id}" if dhan_id else None, csv=csv_name)
            if csv_name:
                if csv_name not in rows_by_csv:
                    p = self.cache / csv_name
                    rows_by_csv[csv_name] = read_constituents(p) if p.exists() else []
                rows = rows_by_csv[csv_name]
                im.listed = len(rows)
                for r in rows:
                    if r["series"] and r["series"] not in SERIES_OK:
                        continue
                    inst = by_sym.get(r["sym"].upper()) or (by_isin.get(r["isin"].upper()) if r["isin"] else None)
                    if inst is None:
                        im.unmapped.append(r["sym"])
                        unmapped.add(r["sym"])
                        continue
                    if name in NO_EXPAND and inst.key not in stocks:
                        continue
                    sm = stocks.get(inst.key)
                    if sm is None:
                        sm = stocks[inst.key] = StockMeta(key=inst.key, sym=inst.symbol, name=r["name"] or inst.name,
                                                          industry=r["industry"], isin=r["isin"] or (inst.isin or ""),
                                                          bucket="OTHER")
                    elif not sm.industry and r["industry"]:
                        sm.industry = r["industry"]
                    sm.indices.append(im.id)
                    im.members.append(inst.key)
            indices.append(im)
        by_name = {i.name: i for i in indices}
        for code, _label, idx_name in BUCKETS:
            for k in by_name[idx_name].members:
                if stocks[k].bucket == "OTHER":
                    stocks[k].bucket = code
        self.stocks, self.indices = stocks, indices
        self.by_id = {i.id: i for i in indices}
        self.unmapped = sorted(unmapped)
        self.loaded_at = time.time()
        log.info("tangirala universe: %d stocks, %d indices (%d with live value), %d unmapped symbols",
                 len(stocks), len(indices), sum(1 for i in indices if i.key), len(unmapped))

    def stream_keys(self) -> set[str]:
        return set(self.stocks) | {i.key for i in self.indices if i.key}

    def meta(self) -> dict:
        return {
            "groups": [{"id": g, "label": GROUP_LABEL[g]} for g in GROUP_LABEL],
            "buckets": [{"id": c, "label": label, "index": slug(idx)} for c, label, idx in BUCKETS] +
                       [{"id": "OTHER", "label": "Other index members", "index": None}],
            "indices": [{"id": i.id, "name": i.name, "long": i.long, "group": i.group, "family": i.family, "key": i.key,
                         "members": i.members, "listed": i.listed, "unmapped": len(i.unmapped),
                         "source": "dhan" if i.key else ("constituents" if i.members else "none")}
                        for i in self.indices],
            "unmapped": self.unmapped[:200],
        }
