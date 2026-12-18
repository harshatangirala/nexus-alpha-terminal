"""Indian cash-equity and F&O fees, as a dated schedule with sources.

Schedule ``IN-2026-12-03``: values exactly as printed on https://dhan.co/pricing/ (equity delivery/intraday) and
https://zerodha.com/charges (F&O rows; Dhan prints no F&O table), both fetched 2026-12-03. The official NSE
transaction-charge page timed out, so exchange rates are broker-printed and NOT yet confirmed against NSE.
Re-verify before every confirmatory run and add a new schedule rather than editing this one.

Fees only: bid-ask spread and market impact are in ``slippage.py`` (never add them twice).
Dhan rounding: "Stamp Duty and STT are rounded off to the nearest rupee and all other charges to the nearest
2 decimals" (applied per order here, which is slightly conservative versus per-contract-note netting).
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

SCHEDULES: dict[str, dict] = {
    "IN-2026-12-03": {
        "verified_on": "2026-12-03",
        "sources": {"dhan": "https://dhan.co/pricing/", "zerodha": "https://zerodha.com/charges",
                    "nse": "https://www.nseindia.com/static/trade/transaction-charges (NOT READ: timeout)"},
        "gst": 0.18,                       # on brokerage + exchange transaction + SEBI + IPFT (Dhan wording)
        "sebi": 0.000001,                  # 0.0001% of turnover (= Rs 10 / crore)
        "ipft": 0.000000001,               # 0.0000001% of turnover (= Rs 0.01 / crore)
        "segments": {
            "delivery": {"brokerage_flat": 0.0, "brokerage_pct": 0.0, "stt_buy": 0.001, "stt_sell": 0.001,
                         "txn": {"NSE": 0.000030699, "BSE": 0.0000375}, "stamp_buy": 0.00015,
                         "dp_sell_inr": 12.50, "source": "dhan"},
            "intraday": {"brokerage_flat": 20.0, "brokerage_pct": 0.0003, "stt_buy": 0.0, "stt_sell": 0.00025,
                         "txn": {"NSE": 0.000030699, "BSE": 0.0000375}, "stamp_buy": 0.00003, "dp_sell_inr": 0.0,
                         "source": "dhan"},
            "futures": {"brokerage_flat": 20.0, "brokerage_pct": None, "stt_buy": 0.0, "stt_sell": 0.0005,
                        "txn": {"NSE": 0.0000183, "BSE": 0.0}, "stamp_buy": 0.00002, "dp_sell_inr": 0.0,
                        "source": "zerodha (statutory); Dhan brokerage 'Rs 20 per executed order'"},
            "options": {"brokerage_flat": 20.0, "brokerage_pct": None, "stt_buy": 0.0, "stt_sell": 0.0015,
                        "txn": {"NSE": 0.0003553, "BSE": 0.000325}, "stamp_buy": 0.00003, "dp_sell_inr": 0.0,
                        "on_premium": True, "stt_exercise_intrinsic": 0.0015,
                        "source": "zerodha (statutory); Dhan brokerage 'Rs 20 per executed order'"},
        },
    },
}
DEFAULT = "IN-2026-12-03"


def _r(x: float, places: str) -> float:
    return float(Decimal(str(x)).quantize(Decimal(places), rounding=ROUND_HALF_UP))


@dataclass(frozen=True)
class FeeBreakdown:
    turnover: float
    brokerage: float
    stt: float
    exchange: float
    sebi: float
    ipft: float
    stamp: float
    gst: float
    dp: float

    @property
    def total(self) -> float:
        return self.brokerage + self.stt + self.exchange + self.sebi + self.ipft + self.stamp + self.gst + self.dp

    @property
    def bps(self) -> float:
        return 1e4 * self.total / self.turnover if self.turnover else 0.0

    def as_dict(self) -> dict:
        return {**self.__dict__, "total": self.total, "bps": self.bps}


def india_trade_costs(side: str, quantity: float, price: float, segment: str = "delivery", exchange: str = "NSE",
                      schedule: str = DEFAULT, round_like_dhan: bool = True) -> FeeBreakdown:
    """Fees for one executed order. ``price`` is the premium for options. Rupees."""
    if side not in ("buy", "sell"):
        raise ValueError("side must be buy or sell")
    if quantity <= 0 or price <= 0:
        raise ValueError("quantity and price must be positive (zero-price/zero-volume fills are rejected)")
    s = SCHEDULES[schedule]
    g = s["segments"][segment]
    turnover = quantity * price
    pct = g["brokerage_pct"]
    brokerage = g["brokerage_flat"] if pct is None else (min(g["brokerage_flat"], pct * turnover) if pct else g["brokerage_flat"])
    stt = turnover * (g["stt_buy"] if side == "buy" else g["stt_sell"])
    exchange_fee = turnover * g["txn"][exchange]
    sebi = turnover * s["sebi"]
    ipft = turnover * s["ipft"]
    stamp = turnover * g["stamp_buy"] if side == "buy" else 0.0
    dp = g["dp_sell_inr"] * (1 + s["gst"]) if side == "sell" else 0.0          # DP: "Rs 12.50 / instruction / ISIN + GST"
    if round_like_dhan:
        stt, stamp = _r(stt, "1"), _r(stamp, "1")
        brokerage, exchange_fee, sebi, ipft, dp = (_r(v, "0.01") for v in (brokerage, exchange_fee, sebi, ipft, dp))
    gst = (brokerage + exchange_fee + sebi + ipft) * s["gst"]
    if round_like_dhan:
        gst = _r(gst, "0.01")
    return FeeBreakdown(turnover, brokerage, stt, exchange_fee, sebi, ipft, stamp, gst, dp)


def round_trip_bps(price: float, quantity: float, segment: str = "delivery", exchange: str = "NSE",
                   schedule: str = DEFAULT) -> float:
    """Fees of buying then selling ``quantity`` at ``price``, in basis points of the buy turnover."""
    b = india_trade_costs("buy", quantity, price, segment, exchange, schedule)
    s = india_trade_costs("sell", quantity, price, segment, exchange, schedule)
    return 1e4 * (b.total + s.total) / (quantity * price)
