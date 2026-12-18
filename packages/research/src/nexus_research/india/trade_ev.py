"""Expected value of a bracketed trade (target and stop) after Indian fees and slippage.

Model: the price follows geometric Brownian motion with annual drift ``mu`` and volatility ``sigma``, monitored
continuously. With X = ln(S/S0), log drift nu = mu - sigma^2/2 and lambda = 2 nu / sigma^2, the probability of
reaching the upper barrier U = ln(upper/S0) before the lower barrier L = ln(lower/S0) is

    P_up = (1 - exp(lambda L)) / (1 - exp(-lambda (U - L)))        (= -L / (U - L) when nu = 0)

(first-passage result; the form quoted in SSRN 4718616, whose surrounding probability claims are wrong). The
expected exit time is (P_up U + (1 - P_up) L) / nu, or -L U / sigma^2 when nu = 0.

What the model leaves out, so the caller must not over-read it: overnight gaps through the stop (approximated by
``stop_gap_bps``), price bands, time stops, volatility changes, and the fact that ``mu`` is a view, not a forecast
with demonstrated skill. With ``mu = 0`` the price is a martingale and the gross expected value is exactly zero, so
the expected value equals minus the costs: that is the honest default.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

from ..costs.india import india_trade_costs

TRADING_DAYS = 252


def first_passage_up_probability(s0: float, upper: float, lower: float, mu: float, sigma: float) -> float:
    """P(price reaches ``upper`` before ``lower``) for GBM started at ``s0``; ``mu``, ``sigma`` annual."""
    if not lower < s0 < upper:
        raise ValueError("need lower < s0 < upper")
    if sigma <= 0:
        raise ValueError("sigma must be positive")
    u, l = math.log(upper / s0), math.log(lower / s0)
    nu = mu - 0.5 * sigma * sigma
    lam = 2 * nu / (sigma * sigma)
    if abs(lam * (u - l)) < 1e-10:
        return -l / (u - l)
    x1, x2 = lam * l, -lam * (u - l)
    if max(x1, x2) > 700:                      # strong negative drift: both terms overflow; ratio -> exp(lambda U)
        return math.exp(lam * u)
    return math.expm1(x1) / math.expm1(x2)


def expected_exit_years(s0: float, upper: float, lower: float, mu: float, sigma: float) -> float:
    u, l = math.log(upper / s0), math.log(lower / s0)
    nu = mu - 0.5 * sigma * sigma
    if abs(nu) < 1e-12:
        return -l * u / (sigma * sigma)
    p = first_passage_up_probability(s0, upper, lower, mu, sigma)
    return (p * u + (1 - p) * l) / nu


@dataclass(frozen=True)
class TradeEV:
    side: str
    segment: str
    quantity: float
    entry: float
    target: float
    stop: float
    p_target: float
    expected_days: float
    gross_win: float          # rupees at the target fill, before fees
    gross_loss: float         # rupees at the stop fill (positive), before fees
    fees_entry: float
    fees_exit_target: float
    fees_exit_stop: float
    ev_rupees: float
    ev_bps: float             # of entry notional
    gross_ev_rupees: float    # before fees and slippage
    breakeven_p: float        # target probability at which the net EV is zero
    round_trip_cost_bps: float

    def as_dict(self) -> dict:
        return {k: getattr(self, k) for k in self.__dataclass_fields__}


def trade_ev(entry: float, target: float, stop: float, quantity: float, sigma: float, mu: float = 0.0,
             side: str = "long", segment: str = "delivery", slippage_bps: float = 0.0, stop_gap_bps: float = 0.0,
             exchange: str = "NSE") -> TradeEV:
    """Net expected value of entering at ``entry`` with a target and a stop.

    ``slippage_bps`` applies against the trader on the entry and on both exits; ``stop_gap_bps`` is the extra
    shortfall when the stop fills (gaps, fast markets). Short trades need a shortable segment (futures, intraday,
    options); overnight short delivery is not possible in Indian cash equities."""
    side = side.lower()
    if side not in ("long", "short"):
        raise ValueError("side must be long or short")
    if side == "short" and segment == "delivery":
        raise ValueError("no overnight short selling in Indian cash equities: use futures or intraday")
    if side == "long" and not stop < entry < target:
        raise ValueError("long trade needs stop < entry < target")
    if side == "short" and not target < entry < stop:
        raise ValueError("short trade needs target < entry < stop")

    s = slippage_bps / 1e4
    g = stop_gap_bps / 1e4
    sign = 1 if side == "long" else -1
    fill_in = entry * (1 + sign * s)
    fill_tgt = target * (1 - sign * s)
    fill_stp = stop * (1 - sign * (s + g))

    p_up = first_passage_up_probability(entry, max(target, stop), min(target, stop), mu, sigma)
    p_tgt = p_up if side == "long" else 1 - p_up
    days = expected_exit_years(entry, max(target, stop), min(target, stop), mu, sigma) * TRADING_DAYS

    open_side, close_side = ("buy", "sell") if side == "long" else ("sell", "buy")
    f_in = india_trade_costs(open_side, quantity, fill_in, segment, exchange).total
    f_t = india_trade_costs(close_side, quantity, fill_tgt, segment, exchange).total
    f_s = india_trade_costs(close_side, quantity, fill_stp, segment, exchange).total

    win = sign * (fill_tgt - fill_in) * quantity
    loss = -sign * (fill_stp - fill_in) * quantity
    ev = p_tgt * (win - f_t) - (1 - p_tgt) * (loss + f_s) - f_in
    gross = p_tgt * sign * (target - entry) * quantity - (1 - p_tgt) * sign * (entry - stop) * quantity
    denom = win + loss + f_s - f_t
    breakeven = (loss + f_in + f_s) / denom if denom > 0 else float("nan")
    rt = 1e4 * (f_in + p_tgt * f_t + (1 - p_tgt) * f_s) / (entry * quantity)
    return TradeEV(side, segment, quantity, entry, target, stop, p_tgt, days, win, loss, f_in, f_t, f_s, ev,
                   1e4 * ev / (entry * quantity), gross, breakeven, rt)
