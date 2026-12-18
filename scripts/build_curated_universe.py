"""Build the curated instrument fixture from Dhan's PUBLIC instrument-master CSVs.

Usage (run isolated, paths as arguments):
    python -I scripts/build_curated_universe.py <india_detailed.csv> <us_master.csv> <out.json>

The CSVs are untrusted downloaded data: they are only parsed with the csv module.
Output is reference metadata (IDs, ISIN, lot/tick, circuit band) - not market data.
Sector tags and size tiers below are hand-curated approximations for the demo
universe and heatmap; live mode should prefer Dhan company-info SECTOR values.
"""
from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

# symbol -> (curated sector, size tier 1..5 used only for demo heatmap sizing)
INDIA = {
    "RELIANCE": ("Energy", 5), "HDFCBANK": ("Banks", 5), "ICICIBANK": ("Banks", 5),
    "INFY": ("IT", 4), "TCS": ("IT", 5), "BHARTIARTL": ("Telecom", 5), "SBIN": ("Banks", 4),
    "ITC": ("FMCG", 4), "LT": ("Capital Goods", 4), "HINDUNILVR": ("FMCG", 4),
    "KOTAKBANK": ("Banks", 4), "AXISBANK": ("Banks", 3), "BAJFINANCE": ("Financials", 4),
    "MARUTI": ("Auto", 3), "SUNPHARMA": ("Pharma", 3), "HCLTECH": ("IT", 3), "WIPRO": ("IT", 2),
    "TECHM": ("IT", 2), "ASIANPAINT": ("Consumer", 2), "TITAN": ("Consumer", 3),
    "ULTRACEMCO": ("Materials", 3), "NTPC": ("Power", 3), "POWERGRID": ("Power", 2),
    "ONGC": ("Energy", 3), "COALINDIA": ("Energy", 2), "TATASTEEL": ("Metals", 2),
    "JSWSTEEL": ("Metals", 2), "HINDALCO": ("Metals", 2), "M&M": ("Auto", 3),
    "BAJAJ-AUTO": ("Auto", 2), "EICHERMOT": ("Auto", 2), "HEROMOTOCO": ("Auto", 1),
    "DRREDDY": ("Pharma", 1), "CIPLA": ("Pharma", 1), "NESTLEIND": ("FMCG", 2),
    "BRITANNIA": ("FMCG", 1), "ADANIENT": ("Infrastructure", 2), "ADANIPORTS": ("Infrastructure", 2),
    "GRASIM": ("Materials", 2), "BAJAJFINSV": ("Financials", 2), "INDUSINDBK": ("Banks", 1),
    "SBILIFE": ("Financials", 2), "HDFCLIFE": ("Financials", 2), "APOLLOHOSP": ("Healthcare", 1),
    "TATACONSUM": ("FMCG", 1), "TRENT": ("Consumer", 2), "BEL": ("Capital Goods", 2),
    "SHRIRAMFIN": ("Financials", 1), "JIOFIN": ("Financials", 2), "ETERNAL": ("Consumer", 2),
}
# Index symbol candidates as they may appear in the master; demo base levels are illustrative.
INDICES = {
    "NIFTY": ("NIFTY 50", 26000.0), "BANKNIFTY": ("NIFTY BANK", 59000.0),
    "INDIA VIX": ("INDIA VIX", 12.5), "SENSEX": ("SENSEX", 85000.0), "FINNIFTY": ("NIFTY FIN SERVICE", 27500.0),
}
US = {
    "AAPL": ("Technology", 5), "MSFT": ("Technology", 5), "NVDA": ("Technology", 5),
    "AMZN": ("Consumer", 5), "GOOGL": ("Communication", 5), "META": ("Communication", 4),
    "TSLA": ("Consumer", 4), "SPY": ("ETF", 5), "QQQ": ("ETF", 5), "DIA": ("ETF", 3),
}


def _f(v: str) -> float | None:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if x == x else None  # drop NaN


def build(in_csv: Path, us_csv: Path) -> list[dict]:
    out: list[dict] = []
    found: set[str] = set()
    with in_csv.open(newline="", encoding="utf-8", errors="replace") as fh:
        for row in csv.DictReader(fh):
            exch, seg, inst = row.get("EXCH_ID"), row.get("SEGMENT"), row.get("INSTRUMENT")
            sym = (row.get("UNDERLYING_SYMBOL") or "").strip()
            if exch == "NSE" and seg == "E" and row.get("SERIES") == "EQ" and sym in INDIA and sym not in found:
                lo, hi = _f(row.get("SM_LOWER_LIMIT", "")), _f(row.get("SM_UPPER_LIMIT", ""))
                sector, tier = INDIA[sym]
                found.add(sym)
                out.append({
                    "key": f"dhan:NSE_EQ:{row['SECURITY_ID']}", "segment": "NSE_EQ",
                    "security_id": row["SECURITY_ID"], "symbol": sym,
                    "name": (row.get("DISPLAY_NAME") or row.get("SYMBOL_NAME") or sym).strip(),
                    "isin": row.get("ISIN") or None, "exchange": "NSE", "instrument_type": "EQUITY",
                    "currency": "INR", "lot_size": int(_f(row.get("LOT_SIZE", "")) or 1),
                    "tick_size_raw": _f(row.get("TICK_SIZE", "")),
                    "asm_gsm": row.get("ASM_GSM_FLAG") or None,
                    "sector": sector, "size_tier": tier,
                    "demo_base": round((lo + hi) / 2, 2) if lo and hi else None,
                    "universe": "IN_LARGECAP_CURATED",
                })
            elif inst == "INDEX" and exch in ("NSE", "BSE"):
                name_fields = {sym, (row.get("SYMBOL_NAME") or "").strip(), (row.get("DISPLAY_NAME") or "").strip()}
                for cand, (label, base) in INDICES.items():
                    if cand in name_fields and f"IDX:{cand}" not in found:
                        found.add(f"IDX:{cand}")
                        out.append({
                            "key": f"dhan:IDX_I:{row['SECURITY_ID']}", "segment": "IDX_I",
                            "security_id": row["SECURITY_ID"], "symbol": cand, "name": label,
                            "isin": None, "exchange": exch, "instrument_type": "INDEX", "currency": "INR",
                            "lot_size": None, "tick_size_raw": None, "asm_gsm": None, "sector": None,
                            "size_tier": None, "demo_base": base, "universe": "IN_INDEX",
                        })
    with us_csv.open(newline="", encoding="utf-8", errors="replace") as fh:
        for row in csv.DictReader(fh):
            sym = (row.get("SYMBOL") or "").strip()
            if sym in US and f"US:{sym}" not in found:
                lo, hi = _f(row.get("LOWER_LIMIT", "")), _f(row.get("UPPER_LIMIT", ""))
                sector, tier = US[sym]
                found.add(f"US:{sym}")
                out.append({
                    "key": f"dhan:INX_EQ:{row['SCRIP_CODE']}", "segment": "INX_EQ",
                    "security_id": row["SCRIP_CODE"], "symbol": sym,
                    "name": (row.get("CUSTOM_SYMBOL") or row.get("SYMBOL_NAME") or sym).strip(),
                    "isin": row.get("ISIN_CODE") or None, "exchange": (row.get("CUSTOM_EXCH") or "US").strip(),
                    "instrument_type": "ETF" if sector == "ETF" else "EQUITY", "currency": "USD",
                    "lot_size": 1, "tick_size_raw": _f(row.get("TICK_SIZE", "")), "asm_gsm": None,
                    "sector": sector, "size_tier": tier,
                    "demo_base": round((lo + hi) / 2, 2) if lo and hi else None,
                    "fractional": (row.get("FRACTION") or "").lower() == "true", "universe": "US_CURATED",
                })
    missing = sorted(set(INDIA) - found) + sorted(f"IDX:{k}" for k in INDICES if f"IDX:{k}" not in found) \
        + sorted(f"US:{k}" for k in US if f"US:{k}" not in found)
    if missing:
        print("WARNING missing from master:", ", ".join(missing), file=sys.stderr)
    return out


if __name__ == "__main__":
    if len(sys.argv) != 4:
        sys.exit(__doc__)
    rows = build(Path(sys.argv[1]), Path(sys.argv[2]))
    Path(sys.argv[3]).write_text(json.dumps(rows, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"wrote {len(rows)} instruments -> {sys.argv[3]}")
