"""Indian brokerage and statutory fees for simulated trades: schedule IN-2026-12-03.

Identical numbers to ``packages/research/src/nexus_research/costs/india.py`` (a parity test pins both to the same
round-trip results). Sources: https://dhan.co/pricing/ (equity delivery/intraday) and https://zerodha.com/charges
(F&O statutory rows), fetched 2026-12-03; exchange rates are broker-printed and not yet confirmed on NSE's page.
Fees only: spread and impact are added separately (``SLIPPAGE_BPS``).
"""
from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

SCHEDULE_ID = "IN-2026-12-03"
GST, SEBI, IPFT = 0.18, 0.000001, 0.000000001
SEGMENTS = {
    "delivery": {"flat": 0.0, "pct": 0.0, "stt_buy": 0.001, "stt_sell": 0.001, "txn": 0.000030699, "stamp_buy": 0.00015, "dp_sell": 12.50},
    "intraday": {"flat": 20.0, "pct": 0.0003, "stt_buy": 0.0, "stt_sell": 0.00025, "txn": 0.000030699, "stamp_buy": 0.00003, "dp_sell": 0.0},
    "futures": {"flat": 20.0, "pct": None, "stt_buy": 0.0, "stt_sell": 0.0005, "txn": 0.0000183, "stamp_buy": 0.00002, "dp_sell": 0.0},
    "options": {"flat": 20.0, "pct": None, "stt_buy": 0.0, "stt_sell": 0.0015, "txn": 0.0003553, "stamp_buy": 0.00003, "dp_sell": 0.0},
}
# Half-spread + impact per side for liquid NIFTY 100 names with small orders; stop exits pay extra (gaps, fast tape).
SLIPPAGE_BPS = {"delivery": 3.0, "intraday": 3.0, "futures": 1.0, "options": 15.0}
STOP_EXTRA_BPS = 5.0


def _r(x: float, places: str) -> float:
    return float(Decimal(str(x)).quantize(Decimal(places), rounding=ROUND_HALF_UP))


def fees(side: str, qty: float, price: float, segment: str = "delivery") -> float:
    """Rupee fees for one executed order (price = premium for options), rounded like Dhan's contract note."""
    if side not in ("buy", "sell"):
        raise ValueError("side must be buy or sell")
    if qty <= 0 or price <= 0:
        return 0.0
    g = SEGMENTS[segment]
    turnover = qty * price
    brokerage = g["flat"] if g["pct"] is None else (min(g["flat"], g["pct"] * turnover) if g["pct"] else g["flat"])
    stt = _r(turnover * (g["stt_buy"] if side == "buy" else g["stt_sell"]), "1")
    stamp = _r(turnover * g["stamp_buy"], "1") if side == "buy" else 0.0
    exch, sebi, ipft = _r(turnover * g["txn"], "0.01"), _r(turnover * SEBI, "0.01"), _r(turnover * IPFT, "0.01")
    brokerage = _r(brokerage, "0.01")
    dp = _r(g["dp_sell"] * (1 + GST), "0.01") if side == "sell" else 0.0
    gst = _r((brokerage + exch + sebi + ipft) * GST, "0.01")
    return round(brokerage + stt + stamp + exch + sebi + ipft + dp + gst, 2)


def round_trip_bps(price: float, qty: float, segment: str) -> float:
    return 1e4 * (fees("buy", qty, price, segment) + fees("sell", qty, price, segment)) / (qty * price)
