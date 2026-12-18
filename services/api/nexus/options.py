"""Option analytics: Black-Scholes-Merton (European, continuous dividend yield), Greeks,
implied volatility, chain analytics (PCR, max-pain estimate), strategy payoff, and the
deterministic DEMO option chain.

Conventions (docs/QUANT_METHODS.md, "Options"):
* T = ACT/365 calendar time from *now* to 15:30 IST on the expiry date.
* r and q are continuously compounded; theta is per calendar day; vega and rho per 1 vol / rate point.
* IV is solved from the bid/ask mid when both are present, else from the last price, and is
  ``None`` when the price violates no-arbitrage bounds (no silent extrapolation).
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone

from .contracts import (DataStatus, OptionAssumptions, OptionChainOut, OptionGreeks, OptionRow, OptionSide,
                        Provenance, StrategyIn, StrategyOut)
from .sessions import IST

RATE = 0.06          # configurable via NEXUS_OPTIONS_RATE; set to the current 91-day T-bill yield
EXPIRY_TIME = time(15, 30)
SQRT2 = math.sqrt(2.0)
YEAR_S = 365.0 * 86400.0


def ncdf(x: float) -> float:
    return 0.5 * math.erfc(-x / SQRT2)


def npdf(x: float) -> float:
    return math.exp(-0.5 * x * x) / math.sqrt(2.0 * math.pi)


def year_fraction(now: datetime, expiry: date) -> float:
    exp_dt = datetime.combine(expiry, EXPIRY_TIME, IST)
    return max(0.0, (exp_dt - now).total_seconds() / YEAR_S)


def intrinsic(kind: str, s: float, k: float) -> float:
    return max(s - k, 0.0) if kind == "C" else max(k - s, 0.0)


def bs_price(s: float, k: float, t: float, r: float, q: float, sigma: float, kind: str) -> float:
    if t <= 0 or sigma <= 0:
        return intrinsic(kind, s, k)
    v = sigma * math.sqrt(t)
    d1 = (math.log(s / k) + (r - q + 0.5 * sigma * sigma) * t) / v
    d2 = d1 - v
    if kind == "C":
        return s * math.exp(-q * t) * ncdf(d1) - k * math.exp(-r * t) * ncdf(d2)
    return k * math.exp(-r * t) * ncdf(-d2) - s * math.exp(-q * t) * ncdf(-d1)


@dataclass(frozen=True)
class Greeks:
    delta: float
    gamma: float
    theta: float      # per calendar day
    vega: float       # per 1 vol point
    rho: float        # per 1 rate point


def bs_greeks(s: float, k: float, t: float, r: float, q: float, sigma: float, kind: str) -> Greeks | None:
    if t <= 0 or sigma <= 0 or s <= 0 or k <= 0:
        return None
    st = math.sqrt(t)
    d1 = (math.log(s / k) + (r - q + 0.5 * sigma * sigma) * t) / (sigma * st)
    d2 = d1 - sigma * st
    dq, dr = math.exp(-q * t), math.exp(-r * t)
    gamma = dq * npdf(d1) / (s * sigma * st)
    vega = s * dq * npdf(d1) * st / 100.0
    common = -s * dq * npdf(d1) * sigma / (2 * st)
    if kind == "C":
        delta = dq * ncdf(d1)
        theta = common - r * k * dr * ncdf(d2) + q * s * dq * ncdf(d1)
        rho = k * t * dr * ncdf(d2) / 100.0
    else:
        delta = -dq * ncdf(-d1)
        theta = common + r * k * dr * ncdf(-d2) - q * s * dq * ncdf(-d1)
        rho = -k * t * dr * ncdf(-d2) / 100.0
    return Greeks(delta, gamma, theta / 365.0, vega, rho)


def implied_vol(price: float, s: float, k: float, t: float, r: float, q: float, kind: str,
                lo: float = 1e-4, hi: float = 5.0, tol: float = 1e-7) -> float | None:
    """Newton steps safeguarded by bisection. None outside no-arbitrage bounds."""
    if t <= 0 or price <= 0 or s <= 0 or k <= 0:
        return None
    dq, dr = math.exp(-q * t), math.exp(-r * t)
    lower = max(s * dq - k * dr, 0.0) if kind == "C" else max(k * dr - s * dq, 0.0)
    upper = s * dq if kind == "C" else k * dr
    if not (lower + 1e-10 < price < upper):
        return None
    a, b = lo, hi
    if (bs_price(s, k, t, r, q, a, kind) - price) * (bs_price(s, k, t, r, q, b, kind) - price) > 0:
        return None
    x = 0.25
    for _ in range(100):
        f = bs_price(s, k, t, r, q, x, kind) - price
        if abs(f) < tol:
            return x
        if f > 0:
            b = x
        else:
            a = x
        g = bs_greeks(s, k, t, r, q, x, kind)
        vega = g.vega * 100.0 if g else 0.0
        nx = x - f / vega if vega > 1e-10 else (a + b) / 2
        x = nx if a < nx < b else (a + b) / 2
        if b - a < 1e-10:
            return x
    return x


# ------------------------------------------------------------------ chain analytics
def pcr(rows: list[OptionRow]) -> tuple[float | None, float | None, int, int]:
    c_oi = sum((r.call.oi or 0) for r in rows if r.call)
    p_oi = sum((r.put.oi or 0) for r in rows if r.put)
    c_v = sum((r.call.volume or 0) for r in rows if r.call)
    p_v = sum((r.put.volume or 0) for r in rows if r.put)
    return (p_oi / c_oi if c_oi else None), (p_v / c_v if c_v else None), c_oi, p_oi


def max_pain(rows: list[OptionRow]) -> float | None:
    """Strike minimising total intrinsic payout to option holders (OI held constant)."""
    strikes = [r.strike for r in rows]
    if not strikes or not any((r.call and r.call.oi) or (r.put and r.put.oi) for r in rows):
        return None
    best, best_val = None, math.inf
    for x in strikes:
        pay = sum((r.call.oi or 0) * max(x - r.strike, 0) for r in rows if r.call) + \
            sum((r.put.oi or 0) * max(r.strike - x, 0) for r in rows if r.put)
        if pay < best_val:
            best, best_val = x, pay
    return best


def atm_strike(rows: list[OptionRow], spot: float | None) -> float | None:
    if spot is None or not rows:
        return None
    return min((r.strike for r in rows), key=lambda k: abs(k - spot))


def window(rows: list[OptionRow], atm: float | None, n: int) -> list[OptionRow]:
    if atm is None:
        return rows
    i = next((j for j, r in enumerate(rows) if r.strike == atm), len(rows) // 2)
    return rows[max(0, i - n): i + n + 1]


def add_model_greeks(rows: list[OptionRow], spot: float | None, t: float, r: float, q: float) -> None:
    """Fill ``side.model`` from our own IV solve; provider greeks are left untouched."""
    if spot is None or t <= 0:
        return
    for row in rows:
        for kind, side in (("C", row.call), ("P", row.put)):
            if side is None:
                continue
            px = (side.bid + side.ask) / 2 if side.bid and side.ask and side.ask >= side.bid else side.last
            iv = implied_vol(px, spot, row.strike, t, r, q, kind) if px else None
            g = bs_greeks(spot, row.strike, t, r, q, iv, kind) if iv else None
            side.model = OptionGreeks(iv=iv, delta=g.delta if g else None, gamma=g.gamma if g else None,
                                      theta=g.theta if g else None, vega=g.vega if g else None)


def build_chain(*, key: str, symbol: str, spot: float | None, expiry: date, expiries: list[str],
                rows: list[OptionRow], now: datetime, n: int, rate: float, div_yield: float, lot_size: int | None,
                lot_source: str, prov: Provenance) -> OptionChainOut:
    rows = sorted(rows, key=lambda x: x.strike)
    t = year_fraction(now, expiry)
    add_model_greeks(rows, spot, t, rate, div_yield)
    p_oi, p_vol, c_tot, p_tot = pcr(rows)
    atm = atm_strike(rows, spot)
    return OptionChainOut(
        underlying_key=key, underlying_symbol=symbol, spot=spot, expiry=expiry.isoformat(), expiries=expiries,
        days_to_expiry=round(t * 365.0, 3), atm_strike=atm, rows=window(rows, atm, n), strikes_total=len(rows),
        pcr_oi=p_oi, pcr_volume=p_vol, pcr_scope=f"put/call totals over all {len(rows)} strikes returned for this expiry",
        max_pain=max_pain(rows), total_call_oi=c_tot or None, total_put_oi=p_tot or None,
        assumptions=OptionAssumptions(rate=rate, dividend_yield=div_yield, lot_size=lot_size, lot_size_source=lot_source),
        prov=prov)


# --------------------------------------------------------------- strategy payoff
def payoff_span(s0: float, strikes: list[float], ivs: list[float], t: float) -> float:
    """Half-width of the plotted range as a fraction of spot: covers every strike with margin and
    ~3 standard deviations of the expected move, clamped to [2%, 30%]."""
    far = max((abs(k / s0 - 1) for k in strikes), default=0.0)
    iv = sum(ivs) / len(ivs) if ivs else 0.15
    return min(0.30, max(0.02, 1.8 * far, 3 * iv * math.sqrt(max(t, 1 / 365))))


def analyze_strategy(req: StrategyIn, now: datetime, rate: float = RATE, div_yield: float = 0.012,
                     points: int = 161, span: float | None = None) -> StrategyOut:
    expiry = date.fromisoformat(req.expiry)
    t = year_fraction(now, expiry)
    legs = [(lg.kind, lg.strike, lg.lots * req.lot_size, lg.premium, lg.iv or 0.15) for lg in req.legs]
    s0 = req.spot
    if span is None:
        span = payoff_span(s0, [k for _, k, *_ in legs], [iv for *_, iv in legs], t)

    def at_expiry(s: float) -> float:
        return sum(q * (intrinsic(k_, s, k) - prem) for k_, k, q, prem, _iv in legs)

    def now_value(s: float) -> float:
        return sum(q * (bs_price(s, k, t, rate, div_yield, iv, k_) - prem) for k_, k, q, prem, iv in legs)

    lo, hi = s0 * (1 - span), s0 * (1 + span)
    grid = sorted({round(lo + (hi - lo) * i / (points - 1), 2) for i in range(points)} |
                  {k for _, k, *_ in legs if lo <= k <= hi})
    fine = [s0 * 0.5 + s0 * i / 4000 for i in range(4001)]           # 0.5x .. 1.5x spot
    vals = [at_expiry(s) for s in fine]
    breakevens: list[float] = []
    for i in range(1, len(fine)):
        a, b = vals[i - 1], vals[i]
        if a == 0 or (a < 0) != (b < 0):
            x = fine[i - 1] if a == 0 else fine[i - 1] + (fine[i] - fine[i - 1]) * (-a) / (b - a)
            if not breakevens or abs(x - breakevens[-1]) > s0 * 1e-4:
                breakevens.append(round(x, 2))
    slope_up = sum(q for k_, _k, q, *_ in legs if k_ == "C")
    candidates = [at_expiry(x) for x in [0.0] + [k for _, k, *_ in legs] + [s0 * 0.5, s0 * 1.5]]
    profit_unb, loss_unb = slope_up > 0, slope_up < 0
    net = sum(q * prem for _k, _s, q, prem, _iv in legs)
    notes = ["Expiry P&L is exact at expiry (intrinsic minus premium); T+0 curve reprices each leg with BSM at its IV.",
             "Excludes brokerage, taxes, slippage and margin. Displayed for analysis only - no orders are placed."]
    return StrategyOut(
        grid=grid, expiry_pnl=[round(at_expiry(s), 2) for s in grid], now_pnl=[round(now_value(s), 2) for s in grid],
        breakevens=breakevens, max_profit=None if profit_unb else round(max(candidates), 2),
        max_loss=None if loss_unb else round(min(candidates), 2), profit_unbounded=profit_unb,
        loss_unbounded=loss_unb, net_premium=round(net, 2), days_to_expiry=round(t * 365, 3), notes=notes)


# ------------------------------------------------------------- underlyings & demo
@dataclass(frozen=True)
class UnderlyingSpec:
    key: str
    symbol: str
    exchange: str
    step: float
    default_lot: int
    weekly_weekday: int | None   # 0=Mon .. 4=Fri
    monthly_weekday: int
    div_yield: float
    iv_mult: float


INDEX_UNDERLYINGS: dict[str, UnderlyingSpec] = {
    "dhan:IDX_I:13": UnderlyingSpec("dhan:IDX_I:13", "NIFTY", "NSE", 50, 65, 1, 1, 0.012, 1.00),
    "dhan:IDX_I:25": UnderlyingSpec("dhan:IDX_I:25", "BANKNIFTY", "NSE", 100, 30, None, 1, 0.008, 1.18),
    "dhan:IDX_I:27": UnderlyingSpec("dhan:IDX_I:27", "FINNIFTY", "NSE", 50, 60, None, 1, 0.009, 1.08),
    "dhan:IDX_I:51": UnderlyingSpec("dhan:IDX_I:51", "SENSEX", "BSE", 100, 20, 3, 3, 0.012, 1.00),
}


def fallback_expiries(spec: UnderlyingSpec, now: datetime, n_weekly: int = 4, n_monthly: int = 3) -> list[date]:
    """Calendar rule used only when the instrument master is not loaded (holidays ignored)."""
    today = now.astimezone(IST).date()
    after_cut = now.astimezone(IST).time() >= EXPIRY_TIME
    out: set[date] = set()
    if spec.weekly_weekday is not None:
        d = today + timedelta(days=(spec.weekly_weekday - today.weekday()) % 7)
        if d == today and after_cut:
            d += timedelta(days=7)
        for i in range(n_weekly):
            out.add(d + timedelta(days=7 * i))
    y, m = today.year, today.month
    for _ in range(24):
        if n_monthly <= 0:
            break
        last = date(y + (m == 12), m % 12 + 1, 1) - timedelta(days=1)       # last day of month m
        last -= timedelta(days=(last.weekday() - spec.monthly_weekday) % 7)  # back to the expiry weekday
        if last > today or (last == today and not after_cut):
            out.add(last)
            n_monthly -= 1
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return sorted(out)


def _tick(x: float, tick: float = 0.05, mode: str = "near") -> float:
    f = {"near": round, "down": math.floor, "up": math.ceil}[mode]
    return round(max(tick, f(x / tick) * tick), 2)


def demo_rows(spec: UnderlyingSpec, expiry: date, spot: float, vix: float | None, now: datetime,
              strikes: list[float], lot: int, bucket: int, z) -> list[OptionRow]:
    """Simulated chain: BSM prices on a skewed smile, OI walls around ATM. Labelled SIMULATED."""
    t = year_fraction(now, expiry)
    t_eff = max(t, 1 / 365)
    atm_iv = (vix or 13.0) / 100.0 * spec.iv_mult * (1 + 0.1 * math.exp(-t_eff * 52))
    near = t < 8 / 365
    base_oi = 6e6 if near else 1.8e6
    rows: list[OptionRow] = []
    for k in strikes:
        x = math.log(k / spot) / (atm_iv * math.sqrt(t_eff))
        iv = min(max(atm_iv * (1 - 0.07 * x + 0.02 * x * x), 0.4 * atm_iv), 3 * atm_iv)
        dist = (k - spot) / spec.step
        wall = 1.8 if abs(k / (spec.step * 10) - round(k / (spec.step * 10))) < 1e-9 else 1.0
        sides = {}
        for kind, centre in (("C", 2.5), ("P", -2.5)):
            seed = (spec.symbol, expiry, k, kind)
            price = bs_price(spot, k, t, RATE, spec.div_yield, iv, kind)
            ltp = _tick(price * (1 + 0.002 * z(*seed, "l", int(now.timestamp()) // 5)))
            half = max(0.05, price * 0.003)
            oi = int(base_oi * math.exp(-0.5 * ((dist - centre) / 7) ** 2) * wall * math.exp(0.25 * z(*seed, "oi", bucket)))
            oi = max(0, oi // lot * lot)
            prev_oi = int(oi * math.exp(-0.06 * z(*seed, "poi", bucket)))
            vol = int(oi * (2.5 if near else 0.5) * math.exp(0.3 * z(*seed, "v", bucket)))
            g = bs_greeks(spot, k, t, RATE, spec.div_yield, iv, kind) if t > 0 else None
            sides[kind] = OptionSide(
                security_id=f"DEMO-{spec.symbol}-{expiry:%y%m%d}-{k:g}-{'CE' if kind == 'C' else 'PE'}",
                last=ltp, bid=_tick(ltp - half, mode="down"), ask=_tick(ltp + half, mode="up"),
                bid_qty=lot * (1 + int(abs(z(*seed, "bq", bucket)) * 20)), ask_qty=lot * (1 + int(abs(z(*seed, "aq", bucket)) * 20)),
                volume=vol, oi=oi, oi_change=oi - prev_oi,
                prev_close=_tick(bs_price(spot * math.exp(-0.004 * z(spec.symbol, expiry, "pc")), k, t + 1 / 365, RATE,
                                          spec.div_yield, iv, kind)),
                provider=OptionGreeks(iv=iv, delta=g.delta if g else None, gamma=g.gamma if g else None,
                                      theta=g.theta if g else None, vega=g.vega if g else None))
        rows.append(OptionRow(strike=k, call=sides["C"], put=sides["P"]))
    return rows


def demo_strikes(spec: UnderlyingSpec, spot: float, n: int = 40) -> list[float]:
    centre = round(spot / spec.step) * spec.step
    return [centre + i * spec.step for i in range(-n, n + 1) if centre + i * spec.step > 0]
