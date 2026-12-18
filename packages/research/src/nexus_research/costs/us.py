"""US equity fees for research backtests (Track A), as a dated schedule.

``US-2026-12-03`` regulatory fees as printed on https://zerodha.com/charges (US equity section, fetched 2026-12-03):
SEC fee 0.00206% of sell value; FINRA TAF $0.000195 per share sold (max $9.79), "paused from 1st October to
31st December 2026". Broker commission and INR<->USD conversion for an Indian resident trading through Dhan were
NOT found (Dhan pricing page has no US table): they are explicit parameters, default 0 with the assumption reported.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date

US_SCHEDULES = {
    "US-2026-12-03": {
        "verified_on": "2026-12-03", "source": "https://zerodha.com/charges (US equity section)",
        "sec_fee_sell": 0.0000206, "finra_taf_per_share": 0.000195, "finra_taf_max": 9.79,
        "finra_taf_paused": ("2026-10-01", "2026-12-31"),
    },
}
DEFAULT = "US-2026-12-03"


@dataclass(frozen=True)
class USFees:
    notional: float
    commission: float
    sec_fee: float
    finra_taf: float
    fx: float

    @property
    def total(self) -> float:
        return self.commission + self.sec_fee + self.finra_taf + self.fx

    @property
    def bps(self) -> float:
        return 1e4 * self.total / self.notional if self.notional else 0.0


def us_trade_costs(side: str, shares: float, price: float, trade_date: date | None = None,
                   commission_per_share: float = 0.0, commission_min: float = 0.0, fx_bps: float = 0.0,
                   schedule: str = DEFAULT) -> USFees:
    if side not in ("buy", "sell") or shares <= 0 or price <= 0:
        raise ValueError("side buy/sell with positive shares and price required")
    s = US_SCHEDULES[schedule]
    notional = shares * price
    commission = max(commission_min, commission_per_share * shares) if commission_per_share or commission_min else 0.0
    sec = notional * s["sec_fee_sell"] if side == "sell" else 0.0
    taf = 0.0
    if side == "sell":
        lo, hi = (date.fromisoformat(x) for x in s["finra_taf_paused"])
        paused = trade_date is not None and lo <= trade_date <= hi
        taf = 0.0 if paused else min(s["finra_taf_max"], s["finra_taf_per_share"] * shares)
    return USFees(notional, commission, sec, taf, notional * fx_bps / 1e4)
