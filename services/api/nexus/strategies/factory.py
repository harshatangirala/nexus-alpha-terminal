"""Strategy factory: parameterised signal families, every variant registered and counted as a trial.

Why a factory and not hundreds of hand-written agents (2026-12-17 review): variants are cheap; licensed variants
without evidence are what lost money on 2026-12-16. Each family below is a published effect with a search space.
Every variant is evaluated on the same daily panel as a dollar-neutral long/short book (shorts are stock futures in
India: cash shorts are intraday or SLB only), charged futures costs on its turnover, and judged by:
  * Newey-West t of mean daily net return (lags = holding period) against the Harvey-Liu-Zhu hurdle for ALL
    registered trials (including variants that could not be evaluated for lack of data: they were still "tried");
  * the Deflated Sharpe ratio with the same trial count (Bailey & Lopez de Prado 2014);
  * the family's probability of backtest overfitting by CSCV (Bailey, Borwein, Lopez de Prado & Zhu 2017);
  * beta to NIFTY (a long/short book that is really a market bet is not relative value).
Only variants that pass ALL gates become SHADOW candidates; promotion to capital is the licence ladder's job.

Point-in-time rules: the signal at close t uses data up to and including close t; the book trades at close t+1 (one
session of implementation lag) and earns close(t+1) -> close(t+2). Holding H uses H overlapping sub-portfolios
(Jegadeesh & Titman 1993), so turnover per day is about 1/H of the gross.

Assumptions and whether Indian data meets them:
  * Survivorship: the panel is today's listed (F&O) stocks. Delisted and demoted names are missing: momentum and
    low-volatility results are flattered, reversal results are biased in an unknown direction. NOT met: needs index
    membership history.
  * Prices: Dhan daily candles are split/bonus adjusted (verified 2026-12-17: BAJFINANCE, HDFCBANK, NESTLEIND, IOC)
    but not dividend adjusted. Ex-dividend drops look like losses: high-yield names are biased in reversal families.
  * Costs: futures charges (fees_in) plus SLIPPAGE_BPS['futures'] a side; no market impact. Capacity is not modelled.
  * OVERNIGHT enters at the close: the NSE close is the VWAP of the last 30 minutes, so the fill is a VWAP over
    15:00-15:30, not one print; the exit is the opening call-auction price.
"""
from __future__ import annotations

import itertools
import math
import warnings
from contextlib import contextmanager
from dataclasses import dataclass, field

import numpy as np

from .. import fees_in
from ..masterai import evidence as E


@dataclass(frozen=True)
class Variant:
    family: str
    params: tuple
    available: bool = True
    needs: str = ""

    @property
    def id(self) -> str:
        return f"{self.family}(" + ",".join(f"{k}={v}" for k, v in self.params) + ")"


@dataclass
class Family:
    name: str
    paper: str
    rationale: str
    sign: str                                   # expected sign of the signal: what is bought
    grid: dict = field(default_factory=dict)    # parameter -> values
    needs: str = ""                             # data the family needs that this repo does not have ("" = available)

    def variants(self) -> list[Variant]:
        keys = sorted(self.grid)
        combos = itertools.product(*(self.grid[k] for k in keys)) if keys else [()]
        return [Variant(self.name, tuple(zip(keys, c)), not self.needs, self.needs) for c in combos]


FAMILIES: list[Family] = [
    Family("XS_MOM", "Jegadeesh & Titman (1993); Asness, Moskowitz & Pedersen (2013)",
           "underreaction / slow diffusion of information; behavioural, crashes in rebounds",
           "buy past winners, sell past losers", {"look": (63, 126, 252), "skip": (0, 21), "hold": (21,), "q": (0.1, 0.2)}),
    Family("ST_REV", "Lehmann (1990); Jegadeesh (1990); Nagel (2012)",
           "compensation for liquidity provision to short-term order imbalances",
           "buy recent losers, sell recent winners", {"look": (1, 3, 5, 10), "hold": (1, 5), "q": (0.1, 0.2)}),
    Family("RESID_REV", "Avellaneda & Lee (2010); Da, Liu & Schaumburg (2014)",
           "liquidity-driven deviations from the industry co-movement revert",
           "buy industry-relative losers, sell industry-relative winners", {"look": (3, 5, 10), "hold": (3, 5), "q": (0.1, 0.2)}),
    Family("LOW_VOL", "Frazzini & Pedersen (2014); Ang, Hodrick, Xing & Zhang (2006)",
           "leverage-constrained investors overpay for high-volatility stocks",
           "buy low volatility, sell high volatility", {"win": (21, 63, 126), "hold": (21,), "q": (0.1, 0.2)}),
    Family("HIGH_52W", "George & Hwang (2004)", "anchoring on the 52-week high delays the reaction to good news",
           "buy near the 52-week high, sell far below it", {"hold": (21, 63), "q": (0.1, 0.2)}),
    Family("VOL_SHOCK", "Gervais, Kaniel & Mingelgrin (2001)", "high abnormal volume raises visibility and later demand",
           "buy abnormal-volume stocks, sell quiet ones", {"win": (5, 20), "hold": (5, 21), "q": (0.2,)}),
    Family("GAP_REV", "Overnight/intraday decomposition (Lou, Polk & Skouras 2019)",
           "overnight gaps driven by uninformed order flow partly revert intraday",
           "buy gap-downs, sell gap-ups at the open, flat at the close", {"q": (0.1, 0.2)},
           # On daily bars the fill would be the same opening auction print that defines the signal. The first run on
           # 2010-2026 data (2026-12-17) gave a Sharpe ratio of 12 from exactly that; it needs an entry after the open.
           needs="5-minute bars (enter after the opening print, not at it)"),
    Family("IDX_TSMOM", "Moskowitz, Ooi & Pedersen (2012)", "trend in the index (time-series momentum); this is a market bet",
           "long NIFTY futures after a positive look-back, short after a negative one", {"look": (21, 63, 126, 252), "hold": (21,)}),
    # added 2026-12-18 (methods triage): published effects the daily panel can test
    Family("IND_MOM", "Moskowitz & Grinblatt (1999)", "industry-level momentum explains much of stock momentum",
           "buy stocks in past-winner industries, sell those in past-loser industries",
           {"look": (63, 126), "hold": (21,), "q": (0.2,)}),
    Family("IVOL", "Ang, Hodrick, Xing & Zhang (2006)", "lottery demand overprices high idiosyncratic volatility",
           "buy low market-residual volatility, sell high", {"win": (21, 63), "hold": (21,), "q": (0.2,)}),
    Family("OVERNIGHT", "Lou, Polk & Skouras (2019); Cliff, Cooper & Gulen (2008)",
           "persistent overnight-return clienteles: stocks with high past overnight returns keep earning them",
           "buy high past overnight return, sell low; held close -> next open only", {"look": (21, 63), "q": (0.2,)}),
    Family("TOM", "Ariel (1987); Lakonishok & Smidt (1988)", "month-end flows (salaries, fund inflows) lift the index",
           "long NIFTY futures from the last session of the month through the first `post` sessions",
           {"post": (2, 3)}),
    Family("PRE_HOLIDAY", "Ariel (1990); Lakonishok & Smidt (1988)", "pre-holiday mood and short covering",
           "long NIFTY futures on the session before an exchange holiday", {"hold": (1,)}),
    # families the brief asks for whose data this repo does not have (they still count as trials)
    Family("CARRY_BASIS", "Koijen, Moskowitz, Pedersen & Vrugt (2018)", "futures carry", "buy high carry",
           {"hold": (5, 21)}, needs="daily futures basis history"),
    Family("VRP", "Carr & Wu (2009); Goyal & Saretto (2009)", "variance risk premium", "sell rich implied volatility",
           {"tenor": (7, 30)}, needs="option implied-volatility history per strike"),
    Family("SKEW", "Bakshi, Kapadia & Madan (2003)", "risk-neutral skew predicts returns", "buy low skew",
           {"hold": (5, 21)}, needs="option chain history"),
    Family("OI_POSITIONING", "futures open-interest build-up", "positioning pressure", "follow long build-up",
           {"hold": (1, 5)}, needs="daily futures open-interest history"),
    Family("EVENT_DRIFT", "Bernard & Thomas (1989), post-earnings drift", "underreaction to earnings news",
           "buy positive surprises", {"hold": (21, 63)}, needs="point-in-time earnings calendar and surprises"),
    Family("QUALITY_VALUE", "Fama & French (1993, 2015); Asness, Frazzini & Pedersen (2019)", "value and quality premia",
           "buy cheap / high quality", {"hold": (63,)}, needs="point-in-time fundamentals"),
]


def registry(families: list[Family] = FAMILIES) -> list[Variant]:
    return [v for f in families for v in f.variants()]


# ====================================================================== panel and costs
@dataclass
class Panel:
    """Aligned daily data: rows = sessions (oldest first), columns = stocks. NaN where a stock has no bar."""
    t: np.ndarray                 # session start, UTC epoch seconds
    o: np.ndarray
    c: np.ndarray
    v: np.ndarray
    names: list[str]
    industries: list[str]
    index_c: np.ndarray           # NIFTY close per session

    @staticmethod
    def from_arrays(index_arr: np.ndarray, stocks: dict[str, np.ndarray], industries: dict[str, str]) -> "Panel":
        days = index_arr[:, 0].astype(np.int64)
        names = sorted(stocks)
        T, N = len(days), len(names)
        o, c, v = (np.full((T, N), np.nan) for _ in range(3))
        for j, k in enumerate(names):
            a = stocks[k]
            idx = np.searchsorted(days, a[:, 0].astype(np.int64))
            ok = idx < T
            ok[ok] = days[idx[ok]] == a[ok, 0].astype(np.int64)
            o[idx[ok], j], c[idx[ok], j], v[idx[ok], j] = a[ok, 1], a[ok, 4], a[ok, 5]
        return Panel(days, o, c, v, names, [industries.get(k, "") for k in names], index_arr[:, 4].astype(float))


def oneway_cost(segment: str = "futures", price: float = 1000.0, qty: int = 500) -> float:
    """Charges + slippage for one side of a trade, as a fraction of notional (fees_in schedule)."""
    rt = fees_in.round_trip_bps(price, qty, segment)
    return (rt / 2 + fees_in.SLIPPAGE_BPS[segment]) / 1e4


def _rank_weights(score: np.ndarray, q: float, min_names: int = 10) -> np.ndarray:
    """Dollar-neutral weights: +0.5 spread over the top q, -0.5 over the bottom q (gross 1). NaN scores ignored."""
    w = np.zeros_like(score)
    ok = np.isfinite(score)
    n = int(ok.sum())
    k = int(math.floor(q * n))
    if n < min_names or k < 1:
        return w
    idx = np.nonzero(ok)[0]
    order = idx[np.argsort(score[ok], kind="mergesort")]
    w[order[-k:]] = 0.5 / k
    w[order[:k]] = -0.5 / k
    return w


# ====================================================================== signals (point in time: row t uses rows <= t)
@contextmanager
def _quiet():
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)          # nan-aggregates over empty slices are expected
        yield


def _ret(c: np.ndarray, k: int) -> np.ndarray:
    out = np.full_like(c, np.nan)
    out[k:] = c[k:] / c[:-k] - 1
    return out


def signal(p: Panel, v: Variant) -> np.ndarray:
    """Score matrix (T x N); higher = buy. Row t only uses data up to and including session t."""
    prm = dict(v.params)
    c = p.c
    if v.family == "XS_MOM":
        look, skip = prm["look"], prm["skip"]
        s = np.full_like(c, np.nan)
        s[look:] = c[look - skip:len(c) - skip] / c[:-look] - 1 if skip else c[look:] / c[:-look] - 1
        return s
    if v.family == "ST_REV":
        return -_ret(c, prm["look"])
    if v.family == "RESID_REV":
        r = _ret(c, prm["look"])
        s = np.full_like(r, np.nan)
        inds = np.asarray(p.industries, dtype=object)
        for ind in set(p.industries):
            m = inds == ind
            if m.sum() < 3:
                continue
            sub = r[:, m]
            with np.errstate(invalid="ignore"), _quiet():
                mu = np.nanmean(sub, axis=1, keepdims=True)                   # industry mean; all-NaN rows stay NaN
            s[:, m] = -(sub - mu)
        return s
    if v.family == "LOW_VOL":
        w = prm["win"]
        r1 = _ret(c, 1)
        s = np.full_like(c, np.nan)
        with _quiet():
            for t in range(w, len(c)):
                s[t] = -np.nanstd(r1[t - w + 1:t + 1], axis=0, ddof=1)
        return s
    if v.family == "HIGH_52W":
        s = np.full_like(c, np.nan)
        with _quiet():
            for t in range(251, len(c)):
                s[t] = c[t] / np.nanmax(c[t - 251:t + 1], axis=0)
        return s
    if v.family == "VOL_SHOCK":
        w = prm["win"]
        lv = np.log(np.where(p.v > 0, p.v, np.nan))
        s = np.full_like(c, np.nan)
        with _quiet():
            for t in range(252, len(c)):
                s[t] = np.nanmean(lv[t - w + 1:t + 1], axis=0) - np.nanmean(lv[t - 251:t - w + 1], axis=0)
        return s
    if v.family == "GAP_REV":
        s = np.full_like(c, np.nan)
        s[1:] = -(p.o[1:] / c[:-1] - 1)              # known at the open of t: traded open -> close of t
        return s
    if v.family == "IND_MOM":
        r = _ret(c, prm["look"])
        s = np.full_like(r, np.nan)
        inds = np.asarray(p.industries, dtype=object)
        for ind in set(p.industries):
            m = inds == ind
            if not ind or m.sum() < 3:
                continue
            with np.errstate(invalid="ignore"), _quiet():
                mu = np.nanmean(r[:, m], axis=1, keepdims=True)
            s[:, m] = np.where(np.isfinite(r[:, m]), mu, np.nan)          # a stock without its own bar is not ranked
        return s
    if v.family == "IVOL":
        w = prm["win"]
        r1 = _ret(c, 1)
        m1 = np.r_[np.nan, p.index_c[1:] / p.index_c[:-1] - 1]
        s = np.full_like(c, np.nan)
        with _quiet(), np.errstate(invalid="ignore", divide="ignore"):
            for t in range(w, len(c)):
                R, m = r1[t - w + 1:t + 1], m1[t - w + 1:t + 1]
                ok = np.isfinite(m)
                if ok.sum() < max(10, w // 2):
                    continue
                R, m = R[ok], m[ok] - m[ok].mean()
                mu = np.nanmean(R, axis=0)
                b = np.nansum((R - mu) * m[:, None], axis=0) / float(m @ m)
                e = R - mu - b * m[:, None]
                n_ok = np.isfinite(R).sum(axis=0)
                sd = np.sqrt(np.nansum(e * e, axis=0) / np.maximum(n_ok - 2, 1))
                s[t] = np.where(n_ok >= max(10, w // 2), -sd, np.nan)
        return s
    if v.family == "OVERNIGHT":
        look = prm["look"]
        with np.errstate(invalid="ignore", divide="ignore"):
            on = np.full_like(c, np.nan)
            on[1:] = p.o[1:] / c[:-1] - 1                                  # overnight return into session t
        s = np.full_like(c, np.nan)
        with _quiet():
            cs = np.nancumsum(np.nan_to_num(on, nan=0.0), axis=0)
            cnt = np.cumsum(np.isfinite(on), axis=0)
            s[look:] = (cs[look:] - cs[:-look]) / np.maximum(cnt[look:] - cnt[:-look], 1)
            s[look:][(cnt[look:] - cnt[:-look]) < look // 2] = np.nan
        return s
    raise ValueError(f"no signal for {v.family}")


def _sessions_dates(t: np.ndarray) -> list:
    from datetime import datetime, timezone
    return [datetime.fromtimestamp(int(x), timezone.utc).date() for x in t]


def calendar_weights(t: np.ndarray, family: str, prm: dict) -> np.ndarray:
    """Index exposure held over close(t-1) -> close(t) for the calendar families. The NSE holiday calendar is published
    for the year in advance, so knowing at close t-1 that t is the month's last session or the eve of a holiday is
    point in time. The last row's eve-of-holiday status is unknown (no next session yet): 0."""
    d = _sessions_dates(t)
    T = len(d)
    held = np.zeros(T)
    if family == "TOM":
        post = int(prm["post"])
        k_in_month = 0
        for i in range(T):
            k_in_month = 1 if i == 0 or d[i].month != d[i - 1].month else k_in_month + 1
            last = i + 1 < T and d[i + 1].month != d[i].month
            if last or (k_in_month <= post and i > 0):
                held[i] = 1.0
        return held
    if family == "PRE_HOLIDAY":
        for i in range(T - 1):
            gap = int(np.busday_count(d[i], d[i + 1]))                    # weekdays from d[i] up to d[i+1]
            if gap > 1:                                                     # a weekday without a session: a holiday
                held[i] = 1.0
        return held
    raise ValueError(family)


def backtest(p: Panel, v: Variant, cost: float | None = None) -> dict:
    """Daily net returns (per unit gross) of the variant's long/short book. Returns {r, gross, turnover, dates}."""
    prm = dict(v.params)
    T = len(p.t)
    with np.errstate(invalid="ignore", divide="ignore"):
        r1 = np.where(np.isfinite(p.c[1:] / p.c[:-1]), p.c[1:] / p.c[:-1] - 1, 0.0)
    ret = np.vstack([np.zeros((1, p.c.shape[1])), r1])                      # ret[t] = close(t-1) -> close(t)
    if v.family == "IDX_TSMOM":
        look, hold = prm["look"], prm["hold"]
        ic = p.index_c
        ir = np.r_[0.0, ic[1:] / ic[:-1] - 1]
        f = np.zeros(T)
        f[look:] = np.sign(ic[look:] / ic[:-look] - 1)
        w = np.array([f[max(0, t - hold + 1):t + 1].mean() for t in range(T)])
        held = np.r_[0.0, 0.0, w[:-2]]                                       # signal t, trade close t+1, earn t+2
        cost = oneway_cost("futures") if cost is None else cost
        turn = np.abs(np.diff(np.r_[0.0, held]))
        net = held * ir - turn * cost
        return {"r": net, "gross": held * ir, "turnover": turn, "beta_book": held}
    if v.family in ("TOM", "PRE_HOLIDAY"):
        ic = p.index_c
        ir = np.r_[0.0, ic[1:] / ic[:-1] - 1]
        held = calendar_weights(p.t, v.family, prm)
        cost = oneway_cost("futures") if cost is None else cost
        turn = np.abs(np.diff(np.r_[0.0, held]))
        return {"r": held * ir - turn * cost, "gross": held * ir, "turnover": turn, "beta_book": held}
    if v.family == "OVERNIGHT":
        q = prm["q"]
        s = signal(p, v)
        cost = oneway_cost("futures") if cost is None else cost
        with np.errstate(invalid="ignore", divide="ignore"):
            co = np.zeros_like(p.c)
            co[1:] = np.where(np.isfinite(p.o[1:] / p.c[:-1]), p.o[1:] / p.c[:-1] - 1, 0.0)   # close(t-1) -> open(t)
        gross = np.zeros(T)
        turn = np.zeros(T)
        for t in range(1, T):
            w = _rank_weights(s[t - 1], q)                 # signal known at close t-1 (its own overnight returns to t-1)
            gross[t] = float(w @ co[t])
            turn[t] = 2 * np.abs(w).sum()                  # in at the close, out at the next open
        return {"r": gross - turn * cost, "gross": gross, "turnover": turn}
    if v.family == "GAP_REV":
        q = prm["q"]
        s = signal(p, v)
        cost = oneway_cost("intraday") if cost is None else cost
        with np.errstate(invalid="ignore", divide="ignore"):
            oc = np.where(np.isfinite(p.c / p.o), p.c / p.o - 1, 0.0)
        gross = np.zeros(T)
        turn = np.zeros(T)
        for t in range(1, T):
            w = _rank_weights(s[t], q)
            gross[t] = float(w @ oc[t])
            turn[t] = 2 * np.abs(w).sum()                                     # in at the open, out at the close
        return {"r": gross - turn * cost, "gross": gross, "turnover": turn}
    q, hold = prm["q"], prm["hold"]
    s = signal(p, v)
    cost = oneway_cost("futures") if cost is None else cost
    F = np.zeros_like(ret)
    for t in range(T):
        F[t] = _rank_weights(s[t], q)
    cs = np.cumsum(F, axis=0)
    W = cs.copy()
    W[hold:] = cs[hold:] - cs[:-hold]
    W /= hold                                                                # J-T overlapping sub-portfolios
    H = np.vstack([np.zeros((2, W.shape[1])), W[:-2]])                       # signal t -> held over t+2
    gross = (H * ret).sum(axis=1)
    turn = np.abs(np.diff(np.vstack([np.zeros((1, H.shape[1])), H]), axis=0)).sum(axis=1)
    return {"r": gross - turn * cost, "gross": gross, "turnover": turn}


# ====================================================================== the research gate
GATE = {"dsr": 0.95, "pbo": 0.5, "max_abs_beta": 0.2, "recent_t": 2.0, "last_days": 504}
# recent_t: the latest half of the sample must stand on its own (Newey-West t >= 2 and positive after costs). Effects
# that were arbitraged away (McLean & Pontiff 2016) pass on the full sample and fail here.
# last_days (added 2026-12-18): the last two years must be positive after costs too. The latest half is eight years;
# OVERNIGHT passed it on 2018-2024 while losing money in 2025-2026.
# liquid half (added 2026-12-18): a cross-sectional book must also be positive after costs on the more liquid half of
# the names (median traded value over the sample). A flat slippage charge flatters illiquid names; OVERNIGHT earned
# +7 bp a day on all F&O names and lost 2.4 bp a day on the 50 most liquid.
INDEX_FAMILIES = ("IDX_TSMOM", "TOM", "PRE_HOLIDAY")


def liquid_half(p: Panel) -> Panel:
    """The half of the names with the larger median daily traded value (a capacity check, not a signal input)."""
    with _quiet():
        val = np.nanmedian(p.c * p.v, axis=0)
    order = np.argsort(-np.nan_to_num(val, nan=-1.0))
    keep = np.sort(order[: max(1, len(order) // 2)])
    return Panel(p.t, p.o[:, keep], p.c[:, keep], p.v[:, keep], [p.names[i] for i in keep],
                 [p.industries[i] for i in keep], p.index_c)


def evaluate(p: Panel, families: list[Family] = FAMILIES, warmup: int = 260, s_blocks: int = 16) -> dict:
    """Run every available variant; judge each with the trial count of the WHOLE registry."""
    reg = registry(families)
    n_trials = len(reg)
    hurdle = E.hlz_hurdle(n_trials)
    ir = np.r_[0.0, p.index_c[1:] / p.index_c[:-1] - 1]
    rows, by_family = [], {}
    p_liq = None
    for v in reg:
        if not v.available:
            rows.append({"id": v.id, "family": v.family, "available": False, "needs": v.needs, "verdict": "NO DATA"})
            continue
        bt = backtest(p, v)
        r = bt["r"][warmup:]
        hold = dict(v.params).get("hold", 1)
        nw = E.newey_west_t(r, max(1, int(hold)))
        sr, sk, ku, n = E.moments(r)
        ba = E.beta_alpha(r, ir[warmup:], lags=max(1, int(hold))) or {}
        half = r[len(r) // 2:]
        rec = E.newey_west_t(half, max(1, int(hold)))
        last = r[-GATE["last_days"]:]
        liq_bps = None
        if v.family not in INDEX_FAMILIES:
            p_liq = p_liq or liquid_half(p)
            liq_bps = 1e4 * float(np.mean(backtest(p_liq, v)["r"][warmup:]))
        rows.append({"id": v.id, "family": v.family, "available": True, "params": dict(v.params), "n_days": n,
                     "t_recent": rec["t"], "mean_recent_bps": 1e4 * float(np.mean(half)) if len(half) else 0.0,
                     "mean_last_bps": 1e4 * float(np.mean(last)) if len(last) else 0.0, "mean_liquid_bps": liq_bps,
                     "mean_bps": 1e4 * float(np.mean(r)) if n else 0.0, "gross_bps": 1e4 * float(np.mean(bt["gross"][warmup:])),
                     "turnover": float(np.mean(bt["turnover"][warmup:])), "t_nw": nw["t"], "sr_ann": sr * math.sqrt(252),
                     "skew": sk, "kurt": ku, "beta": ba.get("beta"), "alpha_t": ba.get("alpha_t")})
        by_family.setdefault(v.family, []).append((len(rows) - 1, r))
    # Luck benchmark: E[max SR] of n_trials zero-edge strategies uses the SAMPLING variance of a zero-mean Sharpe
    # ratio (1/(n-1)). The cross-trial variance of the realised SRs (Bailey & Lopez de Prado's practical proxy) is
    # reported as dsr_xs, but not gated on: it also contains genuine dispersion between families, and mirror-image
    # families (momentum vs reversal) inflate it so far that a planted 8-sigma edge fails (tests/test_factory.py).
    srs = [x["sr_ann"] / math.sqrt(252) for x in rows if x.get("available")]
    var_sr = float(np.var(srs, ddof=1)) if len(srs) > 2 else None
    pbo = {}
    for fam, items in by_family.items():
        if len(items) >= 2:
            L = min(len(r) for _i, r in items)
            res = E.pbo_cscv(np.column_stack([r[-L:] for _i, r in items]), s=s_blocks)
            pbo[fam] = None if res is None else res["pbo"]
    for fam, items in by_family.items():
        for i, r in items:
            d = E.deflated_sharpe(r, n_trials)
            x = rows[i]
            x["dsr"], x["sr0_ann"] = d["dsr"], d["sr0"] * math.sqrt(252)
            x["dsr_xs"] = E.deflated_sharpe(r, n_trials, var_sr)["dsr"] if var_sr else None
            x["pbo_family"] = pbo.get(fam)
            fails = []
            if x["t_nw"] < hurdle:
                fails.append(f"t {x['t_nw']:.2f} < {hurdle:.2f}")
            if d["dsr"] < GATE["dsr"]:
                fails.append(f"DSR {d['dsr']:.2f} < {GATE['dsr']}")
            if pbo.get(fam) is not None and pbo[fam] >= GATE["pbo"]:
                fails.append(f"family PBO {pbo[fam]:.2f} >= {GATE['pbo']}")
            if x["beta"] is not None and abs(x["beta"]) > GATE["max_abs_beta"]:
                fails.append(f"|beta| {abs(x['beta']):.2f} > {GATE['max_abs_beta']}")
            if x["mean_bps"] <= 0:
                fails.append("negative after costs")
            if x["t_recent"] < GATE["recent_t"] or x["mean_recent_bps"] <= 0:
                fails.append(f"latest half t {x['t_recent']:.2f} < {GATE['recent_t']} (decayed)")
            if x["mean_last_bps"] <= 0:
                fails.append(f"last {GATE['last_days']} sessions {x['mean_last_bps']:+.2f} bp/day after costs (dead lately)")
            if x["mean_liquid_bps"] is not None and x["mean_liquid_bps"] <= 0:
                fails.append(f"liquid half {x['mean_liquid_bps']:+.2f} bp/day after costs (lives in illiquid names)")
            x["verdict"] = "SHADOW CANDIDATE" if not fails else "REJECTED"
            x["why"] = "passes every gate" if not fails else "; ".join(fails)
    return {"n_trials": n_trials, "hurdle_t": hurdle, "var_sr": var_sr, "pbo": pbo, "rows": rows,
            "candidates": [x["id"] for x in rows if x.get("verdict") == "SHADOW CANDIDATE"],
            "cost_oneway_bps": {"futures": 1e4 * oneway_cost("futures"), "intraday": 1e4 * oneway_cost("intraday")}}
