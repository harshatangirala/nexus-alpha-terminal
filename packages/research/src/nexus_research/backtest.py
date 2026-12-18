"""Conservative bar-level portfolio simulator (G2) and simple cross-sectional strategies.

Execution model (stated, not tuned):
* Targets decided at the close of session d are executed at the OPEN of session d+1 (no same-bar fills).
* Fill price = open x (1 + side x (half-spread + sqrt impact)) x stress; impact = eta * sigma20 * sqrt(shares / ADV20),
  with sigma20 / ADV20 from data up to d. Fills capped at ``max_participation`` x ADV20 (rest unfilled, recorded).
* Fees from the dated schedules (``costs.india`` / ``costs.us``). No fill at a missing or non-positive price.
* Marked to market at each close; NAV <= 0 stops the simulation (terminal failure, not a penalty).
Bar data cannot show the real spread or queue: ``spread_bps`` is an assumption reported with every result.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date

import numpy as np
import pandas as pd

from .costs.india import india_trade_costs
from .costs.us import us_trade_costs


@dataclass
class SimConfig:
    market: str = "US"                     # "US" or "IN"
    capital: float = 1_000_000.0
    spread_bps: float = 2.0                # assumed full quoted spread
    eta: float = 0.7
    max_participation: float = 0.05
    stress: float = 1.0                    # multiplies spread + impact
    fees: bool = True
    execution_costs: bool = True
    india_segment: str = "delivery"


@dataclass
class SimResult:
    nav: pd.Series
    returns: pd.Series
    turnover: pd.Series
    costs: dict = field(default_factory=dict)
    trades: int = 0
    unfilled_notional: float = 0.0
    failed: str | None = None

    def summary(self, periods: int = 252) -> dict:
        r = self.returns.dropna()
        ann = (1 + r).prod() ** (periods / max(len(r), 1)) - 1 if len(r) else float("nan")
        sd = r.std(ddof=1)
        eq = (1 + r).cumprod()
        mdd = float((eq / eq.cummax() - 1).min()) if len(eq) else 0.0
        return {"days": int(len(r)), "ann_return": float(ann), "ann_vol": float(sd * math.sqrt(periods)),
                "sharpe": float(r.mean() / sd * math.sqrt(periods)) if sd > 0 else float("nan"), "max_drawdown": mdd,
                "avg_turnover": float(self.turnover.mean()) if len(self.turnover) else 0.0, "trades": self.trades,
                "costs": {k: round(v, 2) for k, v in self.costs.items()}, "unfilled_notional": round(self.unfilled_notional, 2),
                "failed": self.failed}


def simulate(opens: pd.DataFrame, closes: pd.DataFrame, volumes: pd.DataFrame, targets: pd.DataFrame,
             cfg: SimConfig) -> SimResult:
    """``opens/closes/volumes``: sessions x instruments (same index/columns). ``targets``: decision sessions x
    instruments, long-only weights summing to <= 1 (the rest is cash)."""
    idx, cols = closes.index, closes.columns
    if (targets.values < -1e-12).any():
        raise ValueError("long-only simulator: negative weights")
    if (targets.sum(axis=1) > 1 + 1e-9).any():
        raise ValueError("weights sum above 1 (no leverage)")
    ret = np.log(closes).diff()
    sigma = ret.rolling(20, min_periods=10).std().shift(0)     # known at the close of d
    adv = volumes.rolling(20, min_periods=10).mean()
    pos = pd.Series(0.0, index=cols)
    cash = cfg.capital
    navs, turns, tdates = [], [], []
    costs = {"fees": 0.0, "spread": 0.0, "impact": 0.0}
    trades, unfilled = 0, 0.0
    target_at_open: dict = {}
    for d, nxt in zip(idx[:-1], idx[1:]):
        if d in targets.index:
            target_at_open[nxt] = (targets.loc[d].reindex(cols).fillna(0.0), sigma.loc[d], adv.loc[d])
    failed = None
    for d in idx:
        if d in target_at_open:
            w, sig, av = target_at_open.pop(d)
            op = opens.loc[d]
            ok = op.notna() & (op > 0)
            nav_open = cash + float((pos[ok] * op[ok]).sum()) + float((pos[~ok] * closes.shift(1).loc[d][~ok]).fillna(0).sum())
            want = (w * nav_open / op).where(ok, pos)               # cannot trade without a valid open
            delta = (want - pos).fillna(0.0)
            traded_notional = 0.0
            for inst in cols[(delta.abs() > 1e-9).values]:
                if not ok[inst]:
                    continue
                q = float(delta[inst])
                cap = cfg.max_participation * float(av[inst]) if np.isfinite(av[inst]) and av[inst] > 0 else 0.0
                fill = math.copysign(min(abs(q), cap), q) if cap > 0 else 0.0
                if cfg.market == "IN":
                    fill = float(int(fill))                         # whole shares
                unfilled += abs(q - fill) * float(op[inst])
                if abs(fill) < 1e-9:
                    continue
                px = float(op[inst])
                half = cfg.spread_bps / 2e4 if cfg.execution_costs else 0.0
                imp = (cfg.eta * float(sig[inst]) * math.sqrt(abs(fill) / float(av[inst]))
                       if cfg.execution_costs and np.isfinite(sig[inst]) and av[inst] > 0 else 0.0)
                slip = cfg.stress * (half + imp)
                fill_px = px * (1 + math.copysign(slip, fill))
                notional = abs(fill) * fill_px
                fee = 0.0
                if cfg.fees:
                    side = "buy" if fill > 0 else "sell"
                    fee = (india_trade_costs(side, abs(fill), fill_px, cfg.india_segment).total if cfg.market == "IN"
                           else us_trade_costs(side, abs(fill), fill_px, trade_date=d.date() if hasattr(d, "date") else None).total)
                cash -= fill * fill_px + fee
                pos[inst] += fill
                costs["fees"] += fee
                costs["spread"] += abs(fill) * px * cfg.stress * half
                costs["impact"] += abs(fill) * px * cfg.stress * imp
                traded_notional += notional
                trades += 1
            turns.append(traded_notional / nav_open / 2 if nav_open > 0 else 0.0)
            tdates.append(d)
        cl = closes.loc[d]
        nav = cash + float((pos * cl.fillna(0)).sum())
        navs.append(nav)
        if nav <= 0:
            failed = f"NAV <= 0 on {d}"
            break
    nav_s = pd.Series(navs, index=idx[:len(navs)])
    return SimResult(nav_s, nav_s.pct_change().dropna(), pd.Series(turns, index=tdates), costs, trades, unfilled, failed)


def top_k_weights(scores: pd.DataFrame, k: int) -> pd.DataFrame:
    """Equal weight on the k highest scores per decision date (ties broken by column order)."""
    w = pd.DataFrame(0.0, index=scores.index, columns=scores.columns)
    for d, row in scores.iterrows():
        top = row.dropna().sort_values(ascending=False, kind="mergesort").index[:k]
        if len(top):
            w.loc[d, top] = 1.0 / len(top)
    return w


def equal_weight(scores: pd.DataFrame) -> pd.DataFrame:
    avail = scores.notna().astype(float)
    return avail.div(avail.sum(axis=1).replace(0, np.nan), axis=0).fillna(0.0)
