"""Source corrections and decision recall (idea #48).

At entry the fund's daily history for the underlying is fingerprinted: the last 30 sessions before the entry day
(dates and OHLCV, prices to the paisa) and a SHA-256 of them. The history store is refetched every morning and
refreshed through the day (Dhan publishes a session's candle hours after the close; corporate actions re-adjust old
bars). Each refresh is compared with the fingerprint:

* CORRECTED  a bar's open/high/low/close moved by more than 0.2% (a vendor correction);
* ADJUSTED   most bars moved by one common factor (a split, bonus or other corporate-action adjustment);
* MISSING    bars the decision used are no longer in the history;
* OK         unchanged.

Stale inputs are flagged at entry: the underlying's last daily bar is older than NIFTY's last bar before the entry day
(using NIFTY's calendar, so exchange holidays are not mistaken for gaps).
"""
from __future__ import annotations

import hashlib
import json
from datetime import date

import numpy as np

N_BARS = 30
TOL = 0.002


def _iso(day_num: int) -> str:
    return date.fromordinal(date(1970, 1, 1).toordinal() + int(day_num)).isoformat()


def bars_before(daily: np.ndarray | None, entry_day: int, n: int = N_BARS) -> list[list]:
    if daily is None or not len(daily):
        return []
    days = (daily[:, 0] // 86400).astype(np.int64)
    sel = daily[days < entry_day][-n:]
    return [[_iso(int(r[0] // 86400)), round(float(r[1]), 2), round(float(r[2]), 2), round(float(r[3]), 2), round(float(r[4]), 2),
             int(r[5]) if np.isfinite(r[5]) else None] for r in sel]


def fingerprint(daily: np.ndarray | None, entry_day: int, n: int = N_BARS) -> dict:
    bars = bars_before(daily, entry_day, n)
    fp = hashlib.sha256(json.dumps(bars, separators=(",", ":")).encode()).hexdigest()[:16] if bars else None
    return {"fp": fp, "bars": bars, "last_bar": bars[-1][0] if bars else None}


def stale_flags(daily: np.ndarray | None, ref_daily: np.ndarray | None, entry_day: int) -> list[str]:
    """Inputs the decision should not have trusted: no history, or history ending before the market's last session."""
    if daily is None or not len(daily):
        return ["no daily history for this underlying at entry"]
    d = (daily[:, 0] // 86400).astype(np.int64)
    mine = d[d < entry_day]
    if ref_daily is None or not len(ref_daily):
        return []
    rd = (ref_daily[:, 0] // 86400).astype(np.int64)
    mkt = rd[rd < entry_day]
    if not len(mkt):
        return []
    if not len(mine):
        return ["no daily bar before the entry day"]
    if mine[-1] < mkt[-1]:
        return [f"stale input: the daily history ended {_iso(int(mine[-1]))}, the market's last session was {_iso(int(mkt[-1]))}"]
    return []


def compare(old: list[list], daily: np.ndarray | None, tol: float = TOL) -> dict:
    """Compare a stored fingerprint's bars with the current history."""
    if not old:
        return {"status": "OK", "changed": [], "missing": [], "summary": "nothing was fingerprinted"}
    cur = {}
    if daily is not None and len(daily):
        for r in daily:
            cur[_iso(int(r[0] // 86400))] = r
    changed, missing, ratios = [], [], []
    for row in old:
        d = row[0]
        r = cur.get(d)
        if r is None:
            missing.append(d)
            continue
        diffs = {}
        for j, name in ((1, "open"), (2, "high"), (3, "low"), (4, "close")):
            o, n_ = float(row[j]), float(r[j])
            if o > 0 and abs(n_ / o - 1) > tol:
                diffs[name] = {"old": o, "new": round(n_, 2), "rel": round(n_ / o - 1, 5)}
        if float(row[4]) > 0 and r[4] > 0:
            ratios.append(float(r[4]) / float(row[4]))
        if diffs:
            changed.append({"day": d, **diffs})
    if missing and len(missing) >= len(old) // 2:
        return {"status": "MISSING", "changed": changed, "missing": missing,
                "summary": f"{len(missing)} of {len(old)} bars the entry used are gone from the history"}
    if changed:
        ra = np.array(ratios)
        f = float(np.median(ra)) if len(ra) else 1.0
        moved = sum(1 for x in ra if abs(x - 1) > tol)
        if len(ra) >= 5 and abs(f - 1) > 0.01 and moved >= 0.6 * len(ra) and float(np.std(ra[np.abs(ra - 1) > tol])) < 0.01:
            return {"status": "ADJUSTED", "changed": changed[-5:], "missing": missing, "factor": round(f, 5),
                    "summary": f"history re-based by a factor of {f:.4f} on {moved} of {len(ra)} bars (corporate action?)"}
        worst = max(changed, key=lambda c: max(abs(v["rel"]) for k, v in c.items() if k != "day"))
        top = max((abs(v["rel"]) for k, v in worst.items() if k != "day"), default=0.0)
        return {"status": "CORRECTED", "changed": changed[-8:], "missing": missing, "max_rel": round(top, 5),
                "summary": f"{len(changed)} bar(s) changed, largest {100 * top:.2f}% on {worst['day']}"}
    if missing:
        return {"status": "OK", "changed": [], "missing": missing, "summary": f"{len(missing)} old bar(s) rolled out of the window"}
    return {"status": "OK", "changed": [], "missing": [], "summary": "unchanged"}
