"""Execution costs beyond fees: half the quoted spread plus square-root market impact, with stress multipliers.

impact_fraction = eta * sigma_daily * sqrt(order_shares / adv_shares)   (square-root law; Almgren et al. 2005,
Tóth et al. 2011). ``eta`` is an assumption to calibrate from our own fills; until then report results at
eta in {0.5, 1.0} and at stress multipliers 1x/2x/3x. When only bars are available, the spread is an assumed
parameter (or a Corwin-Schultz/Abdi-Ranaldo estimate) and must be stated in the report.
"""
from __future__ import annotations

import math


def execution_cost_fraction(spread_bps: float, order_shares: float = 0.0, adv_shares: float = 0.0,
                            sigma_daily: float = 0.0, eta: float = 0.7, stress: float = 1.0) -> float:
    """One-way cost as a fraction of notional: half-spread + impact, times ``stress``."""
    if spread_bps < 0 or stress <= 0:
        raise ValueError("spread must be >= 0 and stress > 0")
    half_spread = spread_bps / 2 / 1e4
    impact = 0.0
    if order_shares > 0 and adv_shares > 0 and sigma_daily > 0:
        impact = eta * sigma_daily * math.sqrt(order_shares / adv_shares)
    return stress * (half_spread + impact)


def participation_cap(order_shares: float, adv_shares: float, max_participation: float = 0.05) -> float:
    """Shares that can be filled under a maximum share of average daily volume (liquidity cap)."""
    return min(order_shares, max_participation * adv_shares) if adv_shares > 0 else 0.0
