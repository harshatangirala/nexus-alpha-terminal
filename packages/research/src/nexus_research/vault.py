"""Protected research boundary (``research/protocols/protected_boundary.json``).

GENESIS code calls the vault before it uses any data:

* ``check_frame`` / ``clip_frame`` refuse rows whose *information date* (max of decision date and label end)
  falls in an enforced window for that market and lane ("bars" = price history and labels, "recorded" = recorder-only
  lanes such as depth, option-chain snapshots, news, auction).
* ``check_path`` refuses reads of protected files (forward-test chains, sealed scorer, frozen records) except for
  hash verification.
* ``verify_files`` re-hashes protected files: forecasts must be unchanged, chains append-only.

ACTIVE and PROPOSED locks are both enforced. A lock opens only through ``python -m nexus_research.vault open <id>``,
which requires an interactive terminal and a typed confirmation; it writes ``research/protocols/unlocks/<id>.json``
and an UNLOCK evidence entry. On a single-user PC this is a procedural control, not cryptographic separation:
GENESIS jobs run without a TTY and without write access to ``research/protocols``.
"""
from __future__ import annotations

import argparse
import getpass
import hashlib
import json
import platform
import sys
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Iterable

import numpy as np
import pandas as pd

from .paths import repo_root

ENFORCED = {"ACTIVE", "PROPOSED"}
LANES = {"bars", "recorded"}


class VaultViolation(PermissionError):
    """Raised when research code touches protected data."""


@dataclass(frozen=True)
class Window:
    lock_id: str
    markets: frozenset[str]
    lanes: frozenset[str]
    start: date
    end: date | None
    status: str

    def mask(self, d: np.ndarray) -> np.ndarray:
        m = d >= np.datetime64(self.start, "D")
        if self.end is not None:
            m &= d <= np.datetime64(self.end, "D")
        return m


def _as_days(values) -> np.ndarray:
    s = pd.Series(values)
    s = pd.to_datetime(s, utc=True) if pd.api.types.is_datetime64_any_dtype(s) else pd.to_datetime(s, utc=True, format="ISO8601")
    return s.dt.tz_convert("UTC").dt.tz_localize(None).values.astype("datetime64[D]")


class Vault:
    def __init__(self, boundary: dict, unlocked: Iterable[str] = ()) -> None:
        self.boundary = boundary
        self.unlocked = set(unlocked)
        self._windows: list[Window] = []
        for lk in boundary.get("locks", []):
            info = lk.get("information_dates")
            if not info or lk.get("status") not in ENFORCED or lk["id"] in self.unlocked:
                continue
            mk = lk.get("market", "")
            markets = frozenset(mk.split("+")) if mk else frozenset()
            self._windows.append(Window(lk["id"], markets, frozenset(lk.get("lanes", ["bars"])),
                                        date.fromisoformat(info["start"]),
                                        date.fromisoformat(info["end"]) if info.get("end") else None, lk["status"]))
        self._files: dict[str, tuple[str, dict]] = {}
        self._dirs: dict[str, str] = {}
        for lk in boundary.get("locks", []):
            if lk.get("status") in ENFORCED and lk["id"] not in self.unlocked:
                for p, meta in (lk.get("files") or {}).items():
                    self._files[p] = (lk["id"], meta if isinstance(meta, dict) else {"sha256": meta})
                    parent = p.rsplit("/", 1)[0] if "/" in p else ""
                    if parent:                        # new files in a protected folder (e.g. tomorrow's forecast) too
                        self._dirs.setdefault(parent, lk["id"])

    # ------------------------------------------------------------------ loading
    @classmethod
    def load(cls, path: Path | None = None, unlock_dir: Path | None = None) -> "Vault":
        p = path or repo_root() / "research" / "protocols" / "protected_boundary.json"
        ud = unlock_dir or p.parent / "unlocks"
        opened = [f.stem for f in ud.glob("*.json")] if ud.is_dir() else []
        return cls(json.loads(p.read_text(encoding="utf-8")), opened)

    # ------------------------------------------------------------------ dates
    def windows(self, market: str, lane: str = "bars") -> list[Window]:
        if lane not in LANES:
            raise ValueError(f"lane must be one of {sorted(LANES)}")
        return [w for w in self._windows if market in w.markets and lane in w.lanes]

    def last_development_date(self, market: str, lane: str = "bars") -> date | None:
        """Latest information date research may use for this market/lane (None = unrestricted)."""
        ws = self.windows(market, lane)
        if not ws:
            return None
        return (pd.Timestamp(min(w.start for w in ws)) - pd.Timedelta(days=1)).date()

    def _violations(self, market: str, info: np.ndarray, lane: str) -> list[tuple[str, int]]:
        return [(w.lock_id, int(w.mask(info).sum())) for w in self.windows(market, lane) if w.mask(info).any()]

    def check_dates(self, market: str, information_dates, lane: str = "bars", context: str = "") -> None:
        bad = self._violations(market, _as_days(information_dates), lane)
        if bad:
            detail = ", ".join(f"{lk}: {n} rows" for lk, n in bad)
            raise VaultViolation(f"protected information dates for market {market} lane {lane} ({detail}) {context}".strip())

    @staticmethod
    def information_dates(df: pd.DataFrame, decision_col: str, label_end_col: str | None = None) -> np.ndarray:
        d = _as_days(df[decision_col])
        if label_end_col is not None:
            le = _as_days(df[label_end_col].fillna(df[decision_col]))
            d = np.maximum(d, le)
        return d

    def check_frame(self, df: pd.DataFrame, market: str, decision_col: str, label_end_col: str | None = None,
                    lane: str = "bars", market_col: str | None = None) -> None:
        for mk, part in ([(market, df)] if market_col is None else df.groupby(market_col)):
            bad = self._violations(str(mk), self.information_dates(part, decision_col, label_end_col), lane)
            if bad:
                raise VaultViolation(f"frame touches protected data for {mk}: " + ", ".join(f"{a}: {n} rows" for a, n in bad))

    def clip_frame(self, df: pd.DataFrame, market: str, decision_col: str, label_end_col: str | None = None,
                   lane: str = "bars") -> tuple[pd.DataFrame, int]:
        info = self.information_dates(df, decision_col, label_end_col)
        keep = np.ones(len(df), bool)
        for w in self.windows(market, lane):
            keep &= ~w.mask(info)
        return df.loc[keep].copy(), int((~keep).sum())

    # ------------------------------------------------------------------ files
    def check_path(self, path: str | Path, purpose: str = "research") -> None:
        if purpose == "hash-verify":
            return
        s = Path(path).as_posix()
        for rel, (lock_id, _meta) in self._files.items():
            if s == rel or s.endswith("/" + rel):
                raise VaultViolation(f"{rel} is protected by {lock_id}; only hash verification is allowed")
        padded = "/" + s
        for d, lock_id in self._dirs.items():
            if padded.startswith("/" + d + "/") or ("/" + d + "/") in padded:
                raise VaultViolation(f"{s} is inside {d}/, protected by {lock_id}; only hash verification is allowed")

    def verify_files(self, legacy_root: Path) -> dict:
        """Re-hash protected files under a checkout. forecasts/records: unchanged; chains: append-only."""
        out = {"ok": 0, "changed": [], "missing": [], "owner_updated": []}
        for rel, (lock_id, meta) in sorted(self._files.items()):
            f = legacy_root / rel
            if not f.is_file():
                out["missing"].append(rel)
                continue
            data = f.read_bytes()
            mode = meta.get("mode", "immutable")
            if mode == "append-only":
                n = int(meta.get("bytes", len(data)))
                good = len(data) >= n and hashlib.sha256(data[:n]).hexdigest() == meta["sha256"]
            else:
                from .evidence import hash_variants      # tolerate line-ending conversion by git, nothing else
                good = meta["sha256"] in hash_variants(f)
            if good:
                out["ok"] += 1
            elif mode == "owner-process-mutable":
                out["owner_updated"].append(rel)
            else:
                out["changed"].append(f"{rel} ({lock_id}, {mode})")
        return out

    def status(self) -> list[dict]:
        rows = []
        for lk in self.boundary.get("locks", []):
            enforced = lk.get("status") in ENFORCED and lk["id"] not in self.unlocked
            rows.append({"id": lk["id"], "status": "OPENED" if lk["id"] in self.unlocked else lk.get("status"),
                         "enforced": enforced, "market": lk.get("market"), "lanes": lk.get("lanes"),
                         "window": lk.get("information_dates"), "files": len(lk.get("files") or {})})
        return rows


def _open_lock(lock_id: str) -> None:
    v = Vault.load()
    lk = next((x for x in v.boundary["locks"] if x["id"] == lock_id), None)
    if lk is None:
        raise SystemExit(f"unknown lock {lock_id}")
    if not sys.stdin.isatty():
        raise SystemExit("refused: opening a lock needs an interactive terminal (owner only)")
    print(json.dumps({k: lk[k] for k in lk if k != "files"}, indent=1))
    phrase = input(f"Opening is final. Type exactly 'OPEN {lock_id}' to open it once: ")
    if phrase.strip() != f"OPEN {lock_id}":
        raise SystemExit("not opened")
    reason = input("Reason (recorded): ").strip()
    ud = repo_root() / "research" / "protocols" / "unlocks"
    ud.mkdir(parents=True, exist_ok=True)
    rec = {"lock_id": lock_id, "opened_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"), "reason": reason,
           "user": getpass.getuser(), "host": platform.node()}
    (ud / f"{lock_id}.json").write_text(json.dumps(rec, indent=1), encoding="utf-8")
    from .evidence import append
    append("UNLOCK", f"Lock {lock_id} opened by the owner", "COMPLETED", reason,
           artifacts=[ud / f"{lock_id}.json"])
    print(f"{lock_id} opened.")


def main() -> None:
    ap = argparse.ArgumentParser(prog="nexus_research.vault")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    vf = sub.add_parser("verify")
    vf.add_argument("legacy_root")
    op = sub.add_parser("open")
    op.add_argument("lock_id")
    ns = ap.parse_args()
    if ns.cmd == "status":
        for r in Vault.load().status():
            print(r)
    elif ns.cmd == "verify":
        print(json.dumps(Vault.load().verify_files(Path(ns.legacy_root)), indent=1))
    else:
        _open_lock(ns.lock_id)


if __name__ == "__main__":
    main()
