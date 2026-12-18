"""Export Indian market history from the running NEXUS terminal (LIVE mode) to Google Drive for the Colab engine.

    uv run --project packages/research python tools/alpha_x/export_india_data.py            # daily + 5-minute
    uv run --project packages/research python tools/alpha_x/export_india_data.py --daily-only

Reads through the terminal's read-only endpoint /api/v1/export/candles, so Dhan credentials never leave this PC and
are never needed on Colab. Output (default G:/My Drive/antigravity_workspace/nexus_alpha_x/data/india):
    daily/<SYMBOL>.parquet      date, open, high, low, close, volume       (50 curated stocks, since 2000 where available)
    index/<NAME>.parquet        same columns                                (NIFTY, BANKNIFTY, SENSEX, INDIA VIX, sector indices)
    intraday5/<SYMBOL>.parquet  ts (UTC epoch s, bar START), open, high, low, close, volume  (last ~5 years)
    manifest.json               rows, first/last date, sha256 per file, source, adjustment status
The whole history is exported; the Colab engine itself keeps 2025-01-01..2026-11-30 sealed (FINAL_TEST=False).
Re-running skips files already written today unless --force.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = ROOT / "services/api/nexus/fixtures/instruments_curated.json"
INDICES = {"NIFTY": 13, "BANKNIFTY": 25, "SENSEX": 51, "INDIAVIX": 21, "FINNIFTY": 27, "MIDCPNIFTY": 442, "NIFTYNXT50": 38,
           "NIFTYIT": 29, "NIFTYAUTO": 14, "NIFTYPHARMA": 32, "NIFTYFMCG": 28, "NIFTYMETAL": 31, "NIFTYREALTY": 34,
           "NIFTYENERGY": 42, "NIFTYPSUBANK": 33, "NIFTYMIDCAP100": 37, "NIFTYSMALLCAP100": 5}
INTRADAY_INDICES = ("NIFTY", "BANKNIFTY")
# Large caps that later fell or shrank: exported so the engine can counter survivorship bias (same list as the engine).
FALLEN = ["ACC", "AMBUJACEM", "BHEL", "GAIL", "IDEA", "IOC", "JINDALSTEL", "JPASSOCIAT", "LUPIN", "NMDC", "PNB", "RELINFRA", "RPOWER",
          "SAIL", "SUZLON", "TATAPOWER", "UPL", "VEDL", "YESBANK", "ZEEL", "BANKBARODA", "HINDPETRO", "AUROPHARMA", "BIOCON", "DLF",
          "CANBK", "UNIONBANK", "IDBI", "SIEMENS", "BOSCHLTD", "DABUR", "ASHOKLEY", "GLENMARK", "BPCL", "IDFCFIRSTB", "PEL"]


def resolve(base: str, symbol: str) -> str | None:
    url = f"{base}/api/v1/instruments/search?{urllib.parse.urlencode({'q': f'{symbol} NSE', 'limit': 5})}"
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"X-Nexus-Client": "web"}), timeout=30) as r:
            hits = json.loads(r.read())
    except (urllib.error.URLError, TimeoutError, ValueError):
        return None
    return next((h["key"] for h in hits if h.get("symbol") == symbol and h.get("segment") == "NSE_EQ"), None)


def get(base: str, params: dict, retries: int = 4) -> dict:
    url = f"{base}/api/v1/export/candles?{urllib.parse.urlencode(params)}"
    req = urllib.request.Request(url, headers={"X-Nexus-Client": "web"})
    for k in range(retries):
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", "replace")[:300]
            if exc.code in (404, 409, 422):
                raise RuntimeError(f"{exc.code}: {body}") from None
            time.sleep(2 * (k + 1))
        except (urllib.error.URLError, TimeoutError):
            time.sleep(2 * (k + 1))
    raise RuntimeError(f"failed after {retries} tries: {params}")


def frame(rows: list, intraday: bool) -> pd.DataFrame:
    df = pd.DataFrame(rows, columns=["t", "open", "high", "low", "close", "volume"])
    if df.empty:
        return df
    df = df.drop_duplicates("t").sort_values("t")
    if intraday:
        return df.rename(columns={"t": "ts"}).reset_index(drop=True)
    df["date"] = pd.to_datetime(df["t"], unit="s", utc=True).dt.tz_convert("Asia/Kolkata").dt.date.astype(str)
    return df.drop(columns="t")[["date", "open", "high", "low", "close", "volume"]].drop_duplicates("date").reset_index(drop=True)


def daily(base: str, key: str, start: date, end: date) -> pd.DataFrame:
    rows, d0 = [], start
    while d0 < end:
        d1 = min(end, d0 + timedelta(days=365 * 5))
        try:
            rows += get(base, {"key": key, "interval": "D", "start": d0.isoformat(), "end": d1.isoformat()})["candles"]
        except RuntimeError as exc:
            print(f"    {key} {d0}..{d1}: {exc}")
        d0 = d1
        time.sleep(0.2)
    return frame(rows, False)


def intraday(base: str, key: str, start: date, end: date) -> pd.DataFrame:
    rows, d0 = [], start
    while d0 < end:
        d1 = min(end, d0 + timedelta(days=85))
        try:
            rows += get(base, {"key": key, "interval": "5", "start": d0.isoformat(), "end": d1.isoformat()})["candles"]
        except RuntimeError as exc:
            print(f"    {key} {d0}..{d1}: {exc}")
        d0 = d1
        time.sleep(0.25)
    return frame(rows, True)


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8730")
    ap.add_argument("--out", default="G:/My Drive/antigravity_workspace/nexus_alpha_x/data/india")
    ap.add_argument("--start", default="2000-01-01")
    ap.add_argument("--daily-only", action="store_true")
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args()
    out = Path(a.out)
    for sub in ("daily", "index", "intraday5"):
        (out / sub).mkdir(parents=True, exist_ok=True)
    stocks = [r for r in json.loads(FIXTURE.read_text(encoding="utf-8")) if r.get("universe") == "IN_LARGECAP_CURATED"]
    today = date.today()
    man_path = out / "manifest.json"
    manifest = json.loads(man_path.read_text(encoding="utf-8")) if man_path.exists() else {"files": {}}
    manifest.update({"source": "Dhan historical/intraday charts via the NEXUS terminal export endpoint (read-only)",
                     "adjusted": "unverified: check splits/bonuses before trusting long-horizon returns",
                     "exported_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                     "universe": {r["symbol"]: r["sector"] for r in stocks}})
    jobs = [("daily", r["symbol"], r["key"]) for r in stocks] + [("index", n, f"dhan:IDX_I:{sid}") for n, sid in INDICES.items()]
    for sym in FALLEN:                                     # needs the full instrument master loaded in the terminal
        key = resolve(a.base, sym)
        if key:
            jobs.append(("daily", sym, key))
        else:
            print(f"  {sym}: not found in the terminal's instrument master, skipped")
    if not a.daily_only:
        jobs += [("intraday5", r["symbol"], r["key"]) for r in stocks] + [("intraday5", n, f"dhan:IDX_I:{INDICES[n]}") for n in INTRADAY_INDICES]
    start = date.fromisoformat(a.start)
    manifest["complete"] = False                      # the Colab engine ignores an export until this is True
    man_path.write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    for i, (kind, name, key) in enumerate(jobs, 1):
        path = out / kind / f"{name.replace('&', '_')}.parquet"
        rel = f"{kind}/{path.name}"
        if path.exists() and not a.force and manifest["files"].get(rel, {}).get("exported", "") == today.isoformat():
            continue
        t0 = time.time()
        df = intraday(a.base, key, today - timedelta(days=5 * 365 - 5), today + timedelta(days=1)) if kind == "intraday5" \
            else daily(a.base, key, start, today + timedelta(days=1))
        if df.empty:
            print(f"[{i}/{len(jobs)}] {kind}/{name}: no data")
            continue
        df.to_parquet(path, index=False)
        first = df["date"].iloc[0] if "date" in df else datetime.fromtimestamp(int(df["ts"].iloc[0]), timezone.utc).date().isoformat()
        last = df["date"].iloc[-1] if "date" in df else datetime.fromtimestamp(int(df["ts"].iloc[-1]), timezone.utc).date().isoformat()
        manifest["files"][rel] = {"key": key, "rows": int(len(df)), "first": first, "last": last, "sha256": sha(path), "exported": today.isoformat()}
        man_path.write_text(json.dumps(manifest, indent=1), encoding="utf-8")
        print(f"[{i}/{len(jobs)}] {rel}: {len(df):,} rows {first}..{last} ({time.time() - t0:.0f} s)")
    manifest["complete"] = True
    manifest["completed_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    man_path.write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    print(f"done -> {out}")


if __name__ == "__main__":
    sys.exit(main())
