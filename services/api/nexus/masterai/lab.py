"""Backtest lab: replays the agents on cached history with the same charges, to give the CIO its priors.

Caveats that travel with every number (they are shown in the UI):
* survivorship: the universe is today's F&O list, so stocks that were dropped or delisted are missing (flatters returns);
* beta: long-only books earn the market's return; for them the lab also reports R in excess of NIFTY over the same days;
* options are model-priced: India VIX stands in for every strike's implied volatility (no skew), weekly expiries are
  simulated every five sessions, and fills pay a fixed rupee spread per leg. Real chains differ;
* the futures agents are replayed on the stock's cash price with futures charges (no basis or roll history);
* FUT_OI and CARRY_ARB need open-interest and basis history the cache does not have: they have no backtest and start
  from an uninformative prior; COLAB_NN is evaluated out of sample on Colab.
Runs in a worker thread (CPU-heavy).
"""
from __future__ import annotations

import bisect
import math
import time
from datetime import datetime, timezone

import numpy as np

from ..sessions import IST
from ..strategies import sim as S
from ..strategies.frame import Frame
from ..strategies.library import LIBRARY, Entry, Spec
from . import quantlib as Q
from . import rl

CAVEATS = [
    "Survivorship: the universe is today's F&O list; stocks dropped or delisted since are missing, which flatters results.",
    "Beta: long-only books earn the market's return; for them the verdict uses R in excess of NIFTY over the same days.",
    "Options are model-priced: India VIX stands in for every strike's implied volatility (no skew); weekly expiries are "
    "simulated every five sessions; each leg pays a fixed Rs 0.5 spread. Real chains differ.",
    "Futures agents are replayed on the stock's cash price with futures charges (no basis or roll history).",
    "FUT_OI and CARRY_ARB need open-interest and basis history the cache does not have, so they start from a flat prior.",
    "CAL_SPREAD and PARITY_ARB need futures-curve and option-quote history the cache does not have: no backtest; they "
    "start in shadow or (arbitrage, profit computed at entry) on probation.",
    "RESID_REV is replayed on cash closes with futures charges, 1 bp slippage a side and equal Rs 5 lakh legs (live trades "
    "one lot of each stock future).",
    "Exit policies (reinforcement learning, optimal stopping) are learned on replayed bar closes and adopted for an agent "
    "only if they beat its own exits on the newest 30% of its trades, which they never saw.",
    "Backtest evidence enters the CIO's prior capped at 30 pseudo-trades; live paper results dominate after that.",
]
CAPITAL = 1_000_000.0
NIFTY_LOT = 75
OPT_SPREAD = 0.5            # rupees per option leg per side


def _day(t: int) -> int:
    return datetime.fromtimestamp(int(t), timezone.utc).astimezone(IST).date().toordinal()


def tsmom_fn(fr: Frame, i: int, ctx: dict) -> Entry | None:
    if i < 260:
        return None
    c = fr.c
    rs = [c[i] / c[i - k] - 1 for k in (21, 63, 126, 252)]
    score = float(np.mean(np.sign(rs)))
    s50, s200, atr = fr.ind("sma:50")[i], fr.ind("sma:200")[i], fr.ind("atr:14")[i]
    if not (math.isfinite(s50) and math.isfinite(s200) and math.isfinite(atr)) or atr <= 0:
        return None
    if score >= 1 and c[i] > s50 > s200:
        return Entry(1, c[i] - 3 * atr, None, max_bars=20, trail_atr=3.0, reason="trend on every look-back")
    if score <= -1 and c[i] < s50 < s200:
        return Entry(-1, c[i] + 3 * atr, None, max_bars=20, trail_atr=3.0, reason="downtrend on every look-back")
    return None


TSMOM_SPEC = Spec("TSMOM_FUT", "Futures time-series momentum", "swing", "trend", "", "", "event", "futures", tsmom_fn,
                  None, 260, 0.005, 5, True)


def _frames(arrs: dict, meta: dict, intraday: bool) -> dict[str, Frame]:
    out = {}
    for k, a in arrs.items():
        if k not in meta or a is None or len(a) < (50 if intraday else 60):
            continue
        sym, ind = meta[k]
        fr = Frame(k, a[:, 0], a[:, 1], a[:, 2], a[:, 3], a[:, 4], a[:, 5], intraday, sym, ind)
        if intraday:
            keep = (fr.minute >= 9 * 60 + 15) & (fr.minute < 15 * 60 + 30)
            fr = fr if keep.all() else fr.subset(keep)
        out[k] = fr
    return out


def _summ(trades: list, excess: bool) -> dict:
    s = S.summarize_trades(trades, len(LIBRARY) + 4, CAPITAL, excess=excess)
    # the CIO's prior must use the verdict's measure: raw R of a long-only book includes the market's drift
    rs = [(t.xr if excess and t.xr is not None else t.r) for t in sorted(trades, key=lambda x: x.exit_t)]
    wins = [x for x in rs if x > 0]
    losses = [-x for x in rs if x < 0]
    s["avg_win_r"] = float(np.mean(wins)) if wins else None
    s["avg_loss_r"] = float(np.mean(losses)) if losses else None
    s["rs"] = [round(x, 4) for x in rs[-400:]]
    eq, run = [], 0.0
    for t in sorted(trades, key=lambda x: x.exit_t):
        run += t.net
        eq.append([int(t.exit_t), round(run, 2)])
    s["equity"] = eq[-300:]
    return s


class RegimeTable:
    """Market state by IST day ordinal, from NIFTY and India VIX daily bars (known at that day's close)."""

    def __init__(self, nifty: Frame | None, vix: Frame | None) -> None:
        self.days: list[int] = []
        self.rows: list[dict] = []
        if nifty is None or not len(nifty):
            return
        s200 = nifty.ind("sma:200")
        vmap = {int(d): float(c) for d, c in zip(vix.day, vix.c)} if vix is not None and len(vix) else {}
        for i in range(len(nifty)):
            d = int(nifty.day[i])
            self.days.append(d)
            self.rows.append({"mkt_up": 1.0 if math.isfinite(s200[i]) and nifty.c[i] > s200[i] else 0.0,
                              "nifty_r20": 100 * (nifty.c[i] / nifty.c[i - 20] - 1) if i >= 20 else 0.0,
                              "vix": vmap.get(d), "market_up": bool(math.isfinite(s200[i]) and nifty.c[i] > s200[i])})

    def before(self, day: int) -> dict:
        k = bisect.bisect_left(self.days, day) - 1
        return self.rows[k] if k >= 0 else {"mkt_up": 0.5, "market_up": True}

    def at(self, day: int) -> dict:
        k = bisect.bisect_right(self.days, day) - 1
        return self.rows[k] if k >= 0 else {"mkt_up": 0.5, "market_up": True}


def _stock_feats(fr: Frame | None, day: int) -> dict:
    if fr is None or not len(fr):
        return {}
    k = int(np.searchsorted(fr.day, day)) - 1          # last session before the entry day
    if k < 20:
        return {}
    atr, rsi = fr.ind("atr:14")[k], fr.ind("rsi:14")[k]
    return {"atr_pct": float(100 * atr / fr.c[k]) if math.isfinite(atr) else None,
            "r20d": float(100 * (fr.c[k] / fr.c[k - 20] - 1)), "rsi_d": float(rsi) if math.isfinite(rsi) else None}


def _pairs_backtest(daily: dict[str, Frame], meta: dict, fno: set[str]) -> list[S.TradeRec]:
    """Formation on up to 500 older sessions, trading on the newest 250 (no look-ahead in pair selection)."""
    by_ind: dict[str, list] = {}
    for k, fr in daily.items():
        sym, ind = meta[k]
        if sym in fno and ind and len(fr) >= 700:
            by_ind.setdefault(ind, []).append(fr)
    out: list[S.TradeRec] = []
    for frs in by_ind.values():
        frs = frs[:12]
        for i in range(len(frs)):
            for j in range(i + 1, len(frs)):
                fy, fx = frs[i], frs[j]
                common = np.intersect1d(fy.day, fx.day)
                if len(common) < 700:
                    continue
                iy = np.searchsorted(fy.day, common)
                ix = np.searchsorted(fx.day, common)
                ly, lx = np.log(fy.c[iy]), np.log(fx.c[ix])
                n = len(common)
                form = slice(max(0, n - 750), n - 250)      # the cache holds ~746 sessions: a negative start would be empty
                eg = Q.engle_granger(ly[form], lx[form])
                if not eg or eg["adf_p"] is None or eg["adf_p"] > 0.05 or not eg["half_life"] or not 2 <= eg["half_life"] <= 25:
                    continue
                if np.corrcoef(np.diff(ly[form]), np.diff(lx[form]))[0, 1] < 0.6 or not 0.3 <= eg["b"] <= 3.0:
                    continue
                mu, sd, a, b = float(eg["resid"].mean()), float(eg["resid"].std(ddof=1)), eg["a"], eg["b"]
                hold_max = int(min(20, max(5, 2 * eg["half_life"])))
                t = n - 250
                while t < n - 1:
                    z = (ly[t] - a - b * lx[t] - mu) / sd
                    if not 2.0 <= abs(z) <= 3.0:
                        t += 1
                        continue
                    side = -1 if z > 0 else 1
                    e = t + 1
                    py0, px0 = fy.o[iy[e]], fx.o[ix[e]]
                    k = e
                    why = "time"
                    while k < n - 1 and k - e < hold_max:
                        zk = (ly[k] - a - b * lx[k] - mu) / sd
                        if abs(zk) <= 0.5 or zk * z < 0:
                            why = "mean"
                            break
                        if abs(zk) >= 3.5:
                            why = "stop"
                            break
                        k += 1
                    x = min(k + 1, n - 1)
                    py1, px1 = fy.o[iy[x]], fx.o[ix[x]]
                    notional = 1_000_000.0
                    qy, qx = notional / py0, b * notional / px0
                    gross = side * (qy * (py1 - py0) - qx * (px1 - px0))
                    fees = (S.trade_costs(side, int(qy), py0, py1, "futures") + S.trade_costs(-side, int(qx), px0, px1, "futures")
                            + (qy * (py0 + py1) + qx * (px0 + px1)) * 1e-4)
                    risk = notional * 1.5 * sd
                    net = gross - fees
                    out.append(S.TradeRec(f"{fy.key}|{fx.key}", f"{fy.symbol}/{fx.symbol}", side, int(fy.t[iy[e]]), int(fy.t[iy[x]]),
                                          py0, py1, int(qy), fees, net, net / risk, 1e4 * net / notional, f"z {z:+.2f}", why))
                    t = x + 1
    return out


RESID_LEG = 500_000.0


def _resid_rev_backtest(stocks: dict[str, Frame], nifty: Frame | None, meta: dict, hold: int = 5) -> list[S.TradeRec]:
    """Market-neutral residual reversal: at each close with no basket open, long the 2 largest industry-demeaned 5-day
    residual losers and short the 2 largest winners (|z| >= 1.5), equal Rs 5 lakh legs, exit after `hold` sessions or
    at a 1R basket stop (1R = 1.5% of gross) checked on closes. Same functions as the live RESID_REV agent."""
    if nifty is None or len(nifty) < 120:
        return []
    days = nifty.day.astype(np.int64)
    n = len(days)
    keys = [k for k, f in stocks.items() if len(f) >= 120]
    if len(keys) < 10:
        return []
    C = np.full((n, len(keys)), np.nan)
    for j, k in enumerate(keys):
        fr = stocks[k]
        idx = np.searchsorted(days, fr.day)
        ok = idx < n
        ok[ok] = days[idx[ok]] == fr.day[ok]
        C[idx[ok], j] = fr.c[ok]
    names = [meta[k][0] for k in keys]
    col = {s: j for j, s in enumerate(names)}
    inds = [meta[k][1] for k in keys]
    gross_n = 4 * RESID_LEG
    risk = 0.015 * gross_n
    out: list[S.TradeRec] = []
    d = 66
    while d < n - 1:
        res5, sd5 = Q.resid_matrix(C[d - 65:d + 1], nifty.c[d - 65:d + 1])
        z = Q.resid_scores(names, inds, res5, sd5)
        pick = Q.pick_basket(z, {s: RESID_LEG for s in z}, 2, 1.5)
        if pick is None:
            d += 1
            continue
        longs, shorts, _imb = pick
        cols = [(col[s], 1) for s in longs] + [(col[s], -1) for s in shorts]
        px0 = {j: float(C[d, j]) for j, _ in cols}
        qty = {j: int(RESID_LEG / px0[j]) for j, _ in cols}
        exit_d, why = d, "time"
        for h in range(1, hold + 1):
            e = d + h
            if e >= n:
                why = "open (marked)"
                break
            if any(not np.isfinite(C[e, j]) for j, _ in cols):
                why = "data gap"
                break
            exit_d = e
            pnl = sum(sd * qty[j] * (C[e, j] - px0[j]) for j, sd in cols)
            if pnl - gross_n * 4e-4 <= -risk:
                why = "stop"
                break
        if exit_d == d:
            d += 1
            continue
        gross = sum(sd * qty[j] * (C[exit_d, j] - px0[j]) for j, sd in cols)
        fees = sum(S.trade_costs(sd, qty[j], px0[j], float(C[exit_d, j]), "futures") for j, sd in cols)
        fees += sum(qty[j] * (px0[j] + float(C[exit_d, j])) for j, _ in cols) * 1e-4
        net = gross - fees
        label = "+" + "+".join(longs) + " / -" + "-".join(shorts)
        out.append(S.TradeRec("BASKET", label, 1, int(nifty.t[d]), int(nifty.t[exit_d]), 0.0, 0.0, 0, fees, net, net / risk,
                              1e4 * net / gross_n, "z " + ", ".join(f"{s} {z[s]:+.1f}" for s in longs + shorts), why))
        d = exit_d + 1
    return out


def _episodes(trades: list[S.TradeRec], frames: dict[str, Frame], segment: str, max_bars: int = 120,
              max_trades: int = 4000) -> list[rl.Episode]:
    """Bar-by-bar paths of replayed trades for the exit-policy learner: the net R (exit slippage and both sides' charges
    included) if the trade had been closed at each bar's close from the entry bar up to the bar before its actual exit."""
    eps: list[rl.Episode] = []
    for tr in trades[-max_trades:]:
        if tr.exit_reason == "open (marked)" or not tr.r or not math.isfinite(tr.r) or tr.qty <= 0:
            continue
        fr = frames.get(tr.key)
        if fr is None or not len(fr):
            continue
        e, j = int(np.searchsorted(fr.t, tr.entry_t)), int(np.searchsorted(fr.t, tr.exit_t))
        if e >= len(fr) or j >= len(fr) or fr.t[e] != tr.entry_t or fr.t[j] != tr.exit_t or j < e:
            continue
        risk = tr.net / tr.r
        if not risk > 0:
            continue
        cs = fr.c[e:j][:max_bars]
        us = np.empty(len(cs))
        for i, c in enumerate(cs):
            xp = S.fill_px(float(c), tr.side, opening=False, segment=segment)
            gross = (xp - tr.entry_px) * tr.side * tr.qty
            us[i] = (gross - S.trade_costs(tr.side, tr.qty, tr.entry_px, xp, segment)) / risk
        eps.append(rl.Episode(int(tr.entry_t), us, float(tr.r)))
    return eps


def _bs(kind: str, s: float, k: float, t: float, sig: float, r: float = 0.065, q: float = 0.012) -> float:
    return Q.bs_price(s, k, max(t, 1e-6), r, q, sig, "C" if kind == "CE" else "P")


def _options_backtests(nifty: Frame, vix: Frame) -> tuple[list[S.TradeRec], list[S.TradeRec]]:
    """Weekly condors and monthly straddles on NIFTY, priced with BS at India VIX (flat smile)."""
    common = np.intersect1d(nifty.day, vix.day)
    ni, vi = np.searchsorted(nifty.day, common), np.searchsorted(vix.day, common)
    c, v, t_ = nifty.c[ni], vix.c[vi] / 100.0, nifty.t[ni]
    r = np.diff(np.log(c))
    condors: list[S.TradeRec] = []
    straddles: list[S.TradeRec] = []
    fit, fit_at = None, -999
    i = 260
    busy_until = -1
    while i < len(c) - 6:
        if i - fit_at >= 60:
            fit, fit_at = Q.garch11_fit(r[max(0, i - 750):i]), i
        if not fit:
            i += 1
            continue
        s0, iv = c[i], v[i]
        # weekly condor: 5 sessions (7 calendar days)
        if i > busy_until:
            gv = Q.garch_term_vol(fit, 5)
            if gv and iv / gv >= 1.10:
                T = 7 / 365
                em = s0 * iv * math.sqrt(T)
                kc, kp = s0 + em, s0 - em
                w = 0.5 * em
                credit = (_bs("CE", s0, kc, T, iv) + _bs("PE", s0, kp, T, iv) - _bs("CE", s0, kc + w, T, iv)
                          - _bs("PE", s0, kp - w, T, iv)) - 4 * OPT_SPREAD
                if credit > 0.2 * w:
                    s1 = c[i + 5]
                    pay = max(s1 - kc, 0) - max(s1 - kc - w, 0) + max(kp - s1, 0) - max(kp - w - s1, 0)
                    gross = (credit - pay) * NIFTY_LOT
                    fees = 8 * 20 * 1.18 + 0.0015 * (credit + 4 * OPT_SPREAD) * NIFTY_LOT
                    risk = (w - credit) * NIFTY_LOT
                    net = gross - fees
                    condors.append(S.TradeRec("NIFTY", "NIFTY", -1, int(t_[i]), int(t_[i + 5]), credit, pay, NIFTY_LOT, fees, net,
                                              net / risk, 0.0, f"IV/GARCH {iv / gv:.2f}", "expiry"))
                    busy_until = i + 4
        # monthly straddle: hold up to 18 sessions (exit 3 calendar days before a 30-day expiry)
        gv21 = Q.garch_term_vol(fit, 21)
        if gv21 and iv / gv21 <= 0.85 and i + 19 < len(c):
            k = s0
            T0 = 30 / 365
            prem = _bs("CE", s0, k, T0, iv) + _bs("PE", s0, k, T0, iv) + 2 * OPT_SPREAD
            exit_px, why, j = None, "time", i + 1
            while j <= i + 18:
                Tj = max(T0 - (j - i) * 1.4 / 365, 1 / 365)
                val = _bs("CE", c[j], k, Tj, v[j]) + _bs("PE", c[j], k, Tj, v[j]) - 2 * OPT_SPREAD
                if val >= 1.4 * prem:
                    exit_px, why = val, "take profit"
                    break
                if val <= 0.6 * prem:
                    exit_px, why = val, "stop"
                    break
                j += 1
            j = min(j, i + 18)
            if exit_px is None:
                Tj = max(T0 - (j - i) * 1.4 / 365, 1 / 365)
                exit_px = _bs("CE", c[j], k, Tj, v[j]) + _bs("PE", c[j], k, Tj, v[j]) - 2 * OPT_SPREAD
            fees = 4 * 20 * 1.18 + 0.0015 * exit_px * NIFTY_LOT
            net = (exit_px - prem) * NIFTY_LOT - fees
            straddles.append(S.TradeRec("NIFTY", "NIFTY", 1, int(t_[i]), int(t_[j]), prem, exit_px, NIFTY_LOT, fees, net,
                                        net / (0.4 * prem * NIFTY_LOT), 0.0, f"IV/GARCH {iv / gv21:.2f}", why))
            i = j + 1
            continue
        i += 1
    return condors, straddles


def run_lab(daily_arr: dict, intra_arr: dict, meta: dict, fno: set[str], nifty_key: str, vix_key: str,
            family_of: dict[str, str]) -> dict:
    t0 = time.time()
    daily = _frames(daily_arr, meta, False)
    intra = _frames(intra_arr, meta, True)
    nifty = daily.pop(nifty_key, None)
    vix = daily.pop(vix_key, None)
    if nifty is None and nifty_key in daily_arr:
        a = daily_arr[nifty_key]
        nifty = Frame(nifty_key, a[:, 0], a[:, 1], a[:, 2], a[:, 3], a[:, 4], a[:, 5], False, "NIFTY", "")
    if vix is None and vix_key in daily_arr:
        a = daily_arr[vix_key]
        vix = Frame(vix_key, a[:, 0], a[:, 1], a[:, 2], a[:, 3], a[:, 4], a[:, 5], False, "INDIA VIX", "")
    stocks = {k: f for k, f in daily.items() if meta[k][0] in fno}
    intra = {k: f for k, f in intra.items() if meta[k][0] in fno}
    reg = RegimeTable(nifty, vix)
    close_by_day = {int(d): float(c) for d, c in zip(nifty.day, nifty.c)} if nifty is not None else {}
    day_keys = sorted(close_by_day)

    def mkt_ret(t_from: int, t_to: int) -> float | None:
        if not day_keys:
            return None
        a = bisect.bisect_right(day_keys, _day(t_from)) - 1
        b = bisect.bisect_right(day_keys, _day(t_to)) - 1
        if a < 0 or b < 0:
            return None
        return close_by_day[day_keys[b]] / close_by_day[day_keys[a]] - 1

    agents: dict[str, dict] = {}
    ml_rows: list[dict] = []
    exit_policies: dict[str, dict] = {}

    def collect(aid: str, trades: list, excess: bool, note: str, intraday: bool = False) -> None:
        s = _summ(trades, excess)
        s["note"] = note
        agents[aid] = s
        fam = family_of.get(aid, "")
        for tr in trades:
            if tr.exit_reason == "open (marked)":
                continue
            d = _day(tr.entry_t)
            key = tr.key.split("|")[0]
            f = {**_stock_feats(stocks.get(key), d), **{k: v for k, v in reg.before(d).items() if k != "market_up"}}
            f = {k: (None if v is None or not math.isfinite(float(v)) else float(v)) for k, v in f.items()}
            r = tr.xr if excess and tr.xr is not None else tr.r
            ml_rows.append({"t": int(tr.entry_t), "family": fam, "side": int(tr.side), "features": f, "p_raw": None, "b": None,
                            "win": bool(tr.net > 0), "agent": aid, "intraday": intraday,
                            "r": round(float(r), 4) if r is not None and math.isfinite(r) else None})

    def learn_exits(aid: str, trades: list, frames: dict, segment: str) -> None:
        try:
            res = rl.train_validate(_episodes(trades, frames, segment), n_family=len(LIBRARY))
        except Exception as exc:                          # one agent's learner must not sink the lab
            res = {"adopted": False, "n": 0, "why": f"failed: {type(exc).__name__}: {exc}"[:200], "policy": []}
        res["segment"] = segment
        exit_policies[aid] = res

    for spec in LIBRARY:
        if spec.bucket == "swing":
            trades = (S.replay_rebalance if spec.kind == "rebalance" else S.replay_event)(
                spec, stocks, lambda d: reg.at(d), CAPITAL, mkt_ret)
            collect(spec.id, trades, True, "daily bars; R in excess of NIFTY is the verdict measure (long-only books earn beta)")
            if spec.kind != "rebalance":
                learn_exits(spec.id, trades, stocks, spec.segment)
        else:
            trades = S.replay_event(spec, intra, lambda d: reg.before(d), CAPITAL)
            collect(spec.id, trades, False, f"5-minute bars, about {int(np.median([len(set(f.day)) for f in intra.values()])) if intra else 0} sessions",
                    intraday=True)
            learn_exits(spec.id, trades, intra, spec.segment)
    trades = S.replay_event(TSMOM_SPEC, stocks, lambda d: reg.at(d), CAPITAL, mkt_ret)
    collect("TSMOM_FUT", trades, False, "cash prices with futures charges; trades every qualifying stock (live takes the strongest 4)")
    learn_exits("TSMOM_FUT", trades, stocks, TSMOM_SPEC.segment)
    collect("PAIRS_FUT", _pairs_backtest(stocks, meta, fno), False,
            "pairs chosen on sessions -750..-250, traded on the last 250; futures charges, 1 bp slippage a side")
    collect("RESID_REV", _resid_rev_backtest(stocks, nifty, meta), False,
            "cash closes with futures charges, 1 bp a side, equal Rs 5 lakh legs; 1R = 1.5% of gross; survivorship applies")
    if nifty is not None and vix is not None and len(nifty) > 300:
        cond, strd = _options_backtests(nifty, vix)
        collect("VRP_CONDOR", cond, False, "MODEL-PRICED: India VIX as every strike's IV (no skew), 7-day expiries, Rs 0.5 spread a leg")
        collect("LONG_VOL", strd, False, "MODEL-PRICED: India VIX as IV, 30-day straddles held up to 18 sessions")
    for aid, why in (("FUT_OI", "needs open-interest history the cache does not have"),
                     ("CARRY_ARB", "needs futures basis history the cache does not have"),
                     ("CAL_SPREAD", "needs near- and next-month futures history the cache does not have"),
                     ("PARITY_ARB", "needs synchronous option bid/ask history the cache does not have"),
                     ("COLAB_NN", "evaluated out of sample on Colab (model card)")):
        agents[aid] = {"n": 0, "verdict": "NO BACKTEST", "note": why}
    return {"ran_at": time.time(), "secs": round(time.time() - t0, 1), "agents": agents, "exit_policies": exit_policies,
            "data": {"stocks": len(stocks), "intraday": len(intra), "daily_bars": int(np.median([len(f) for f in stocks.values()])) if stocks else 0,
                     "first_day": datetime.fromordinal(min(int(f.day[0]) for f in stocks.values())).date().isoformat() if stocks else None},
            "caveats": CAVEATS,
            "ml_rows": ml_rows}
