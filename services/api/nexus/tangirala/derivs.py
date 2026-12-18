"""F&O universe for Tangirala Terminal: every NSE stock future/option underlying plus the traded index derivatives
(NIFTY, BANKNIFTY, FINNIFTY, MIDCPNIFTY, NIFTYNXT50 on NSE; SENSEX, BANKEX on BSE).

Source: Dhan's public detailed instrument master (``api-scrip-master-detailed.csv``). The file is untrusted input:
it is parsed only. It is refreshed when older than ``MAX_AGE_S`` because new monthly contracts and weekly expiries
appear in it as they are listed.
"""
from __future__ import annotations

import csv
import logging
import os
import time
import urllib.request
from dataclasses import dataclass, field
from datetime import date, datetime, time as dtime, timedelta
from pathlib import Path

from ..sessions import IST

log = logging.getLogger(__name__)

MASTER_URL = "https://images.dhan.co/api-data/api-scrip-master-detailed.csv"
MAX_AGE_S = 36 * 3600
# index derivative symbol -> (Dhan IDX_I security id used by the option-chain API and the index feed, display name)
INDEX_DERIVS: dict[str, tuple[int, str]] = {
    "NIFTY": (13, "Nifty 50"), "BANKNIFTY": (25, "Nifty Bank"), "SENSEX": (51, "BSE Sensex"),
    "FINNIFTY": (27, "Nifty Financial Services"), "MIDCPNIFTY": (442, "Nifty Midcap Select"),
    "NIFTYNXT50": (38, "Nifty Next 50"), "BANKEX": (69, "BSE Bankex"),
}
INDEX_ORDER = list(INDEX_DERIVS)
BSE_INDEX = {"SENSEX", "BANKEX"}
EXPIRY_CLOSE = dtime(15, 30)
MONTHS = ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"]


@dataclass
class FutContract:
    key: str            # dhan:NSE_FNO:<id> / dhan:BSE_FNO:<id>
    expiry: str         # YYYY-MM-DD
    lot: int
    inst: str           # FUTSTK / FUTIDX
    series: int = 0     # 1 near, 2 next, 3 far (set after sorting)


@dataclass
class Underlying:
    sym: str
    kind: str           # "I" index, "S" stock
    name: str
    spot_key: str       # board row key of the underlying (dhan:IDX_I:13, dhan:NSE_EQ:2885)
    oc_id: int          # option-chain UnderlyingScrip
    oc_seg: str         # option-chain UnderlyingSeg (IDX_I for indices, NSE_FNO for stocks)
    exch: str
    lot: int = 0
    opt_expiries: list[str] = field(default_factory=list)
    futs: list[FutContract] = field(default_factory=list)

    @property
    def opt_inst(self) -> str:
        return "OPTIDX" if self.kind == "I" else "OPTSTK"


def expiry_ts(expiry: str) -> float:
    """Epoch seconds of 15:30 IST on the expiry date."""
    return datetime.combine(date.fromisoformat(expiry), EXPIRY_CLOSE, IST).timestamp()


def month_label(expiry: str) -> str:
    return MONTHS[int(expiry[5:7]) - 1]


def _num(v: str | None) -> float | None:
    try:
        return float(v)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None


def ensure_master(path: Path, max_age_s: float = MAX_AGE_S, url: str = MASTER_URL, timeout: float = 60.0) -> str:
    """Refresh the public master when it is stale. Returns a short status string; never raises."""
    try:
        if path.exists() and time.time() - path.stat().st_mtime < max_age_s:
            return "fresh"
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (NEXUS terminal; read-only)"})
        with urllib.request.urlopen(req, timeout=timeout) as resp, tmp.open("wb") as out:   # noqa: S310 - fixed https URL
            head = resp.read(64 * 1024)
            if not head.startswith(b"EXCH_ID,"):
                raise ValueError("unexpected master header")
            out.write(head)
            while chunk := resp.read(1 << 20):
                out.write(chunk)
        if tmp.stat().st_size < 5_000_000:
            raise ValueError("master file too small")
        os.replace(tmp, path)
        return "downloaded"
    except Exception as exc:          # stale file stays in use
        log.warning("instrument master refresh failed: %s", exc)
        return f"refresh failed ({type(exc).__name__}); using the cached file"


def load_derivs(path: Path, today: str, equity_keys: dict[str, str] | None = None) -> dict[str, Underlying]:
    """Parse F&O contracts from the master. ``equity_keys`` maps NSE_EQ security id -> symbol (to drop test scrips)."""
    unds: dict[str, Underlying] = {}
    horizon = (date.fromisoformat(today) + timedelta(days=400)).isoformat()
    lots: dict[str, tuple[str, int]] = {}
    with path.open(newline="", encoding="utf-8", errors="replace") as fh:
        for row in csv.DictReader(fh):
            ins = row.get("INSTRUMENT")
            if ins not in ("FUTSTK", "OPTSTK", "FUTIDX", "OPTIDX"):
                continue
            exch = row.get("EXCH_ID")
            sym = (row.get("UNDERLYING_SYMBOL") or "").strip()
            expiry = (row.get("SM_EXPIRY_DATE") or "")[:10]
            sid = (row.get("SECURITY_ID") or "").strip()
            if not sym or not sid or not expiry or expiry < today or expiry > horizon:
                continue
            is_idx = ins.endswith("IDX")
            if is_idx:
                if sym not in INDEX_DERIVS or (exch == "BSE") != (sym in BSE_INDEX):
                    continue
            elif exch != "NSE":
                continue                      # BSE stock derivatives: no liquidity
            u = unds.get(sym)
            if u is None:
                if is_idx:
                    iid, nm = INDEX_DERIVS[sym]
                    u = Underlying(sym, "I", nm, f"dhan:IDX_I:{iid}", iid, "IDX_I", exch)
                else:
                    usid = (row.get("UNDERLYING_SECURITY_ID") or "").strip()
                    if not usid.isdigit() or (equity_keys is not None and usid not in equity_keys):
                        continue
                    u = Underlying(sym, "S", sym, f"dhan:NSE_EQ:{usid}", int(usid), "NSE_FNO", exch)
                unds[sym] = u
            lot = int(_num(row.get("LOT_SIZE")) or 0)
            if lot and (sym not in lots or expiry < lots[sym][0]):
                lots[sym] = (expiry, lot)
            if ins.startswith("FUT"):
                seg = f"{exch}_FNO"
                if not any(f.expiry == expiry for f in u.futs):
                    u.futs.append(FutContract(f"dhan:{seg}:{sid}", expiry, lot, ins))
            elif expiry not in u.opt_expiries:
                u.opt_expiries.append(expiry)
    for sym, u in unds.items():
        u.lot = lots.get(sym, ("", 0))[1]
        u.opt_expiries.sort()
        u.futs.sort(key=lambda f: f.expiry)
        u.futs = u.futs[:3]
        for n, f in enumerate(u.futs, 1):
            f.series = n
    return unds


def ordered(unds: dict[str, Underlying]) -> list[Underlying]:
    idx = [unds[s] for s in INDEX_ORDER if s in unds]
    return idx + sorted((u for u in unds.values() if u.kind == "S"), key=lambda u: u.sym)


def prev_session_close(now_ts: float) -> float:
    """15:30 IST of the previous weekday (exchange holidays not modelled; used for an approximate IV change)."""
    d = datetime.fromtimestamp(now_ts, IST).date() - timedelta(days=1)
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return datetime.combine(d, EXPIRY_CLOSE, IST).timestamp()
