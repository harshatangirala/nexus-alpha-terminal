"""Strategy library: the same functions drive the live paper engine and the historical replay.

Each strategy states its mechanism and where it comes from. None of them is assumed to work: the live paper
book and the replay measure them after Indian costs, and the allocator moves capital toward the ones whose
net results hold up (docs/alpha-x/research/INDIA_STRATEGY_RESEARCH.md).

Event strategies: ``fn(frame, i, ctx) -> Entry | None`` decided on the close of bar i, filled at the next bar.
Rebalance strategies: ``fn(frames, idx, ctx) -> list[key]`` decided on the first close of a new month.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Callable

import numpy as np

from .frame import OPEN_MIN, Frame


@dataclass(frozen=True)
class Entry:
    side: int                      # +1 long, -1 short
    stop: float
    target: float | None = None
    max_bars: int | None = None    # bars (intraday) or sessions (swing) before a time exit
    trail_atr: float | None = None
    exit_rule: str | None = None   # "close_above_sma5"
    reason: str = ""
    features: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Spec:
    id: str
    name: str
    bucket: str                    # intraday | swing
    family: str                    # momentum | mean_reversion | breakout | trend | defensive | rotation
    thesis: str
    source: str
    kind: str                      # event | rebalance
    segment: str                   # fee segment: intraday | delivery
    fn: Callable
    window: tuple[int, int] | None = None   # intraday: allowed bar START minutes (IST) for entries
    warmup: int = 30
    risk_frac: float = 0.005       # share of strategy capital at risk to the stop per trade
    max_positions: int = 5
    allow_short: bool = False


def _f(x) -> bool:
    return x is not None and math.isfinite(float(x))


def _risk_ok(c: float, stop: float, side: int, lo: float, hi: float) -> bool:
    risk = (c - stop) * side
    return _f(stop) and risk > 0 and lo <= risk / c <= hi


# ------------------------------------------------------------------ intraday (5-minute bars, flat by 15:15)
def orb(fr: Frame, i: int, ctx: dict) -> Entry | None:
    ds = int(fr.day_start[i])
    if i - ds < 3 or fr.minute[ds] != OPEN_MIN:
        return None
    hi, lo = fr.h[ds:ds + 3].max(), fr.l[ds:ds + 3].min()
    c, prev = fr.c[i], fr.c[i - 1]
    if not 0.003 <= (hi - lo) / c <= 0.025:
        return None
    vol = fr.v[ds:i]
    vr = fr.v[i] / np.nanmean(vol) if np.isfinite(fr.v[i]) and np.isfinite(vol).any() and np.nanmean(vol) > 0 else 1.5
    if vr < 1.5:
        return None
    mid = (hi + lo) / 2
    feats = {"range_pct": round(100 * (hi - lo) / c, 2), "vol_ratio": round(float(vr), 2)}
    if c > hi >= prev and _risk_ok(c, mid, 1, 0.0015, 0.02):
        return Entry(1, mid, c + 2 * (c - mid), reason=f"Closed {c:.2f} above the 15-minute opening range high {hi:.2f} on {vr:.1f}x volume", features=feats)
    if c < lo <= prev and _risk_ok(c, mid, -1, 0.0015, 0.02):
        return Entry(-1, mid, c - 2 * (mid - c), reason=f"Closed {c:.2f} below the 15-minute opening range low {lo:.2f} on {vr:.1f}x volume", features=feats)
    return None


def vwap_rev(fr: Frame, i: int, ctx: dict) -> Entry | None:
    ds = int(fr.day_start[i])
    if i - ds < 8:
        return None
    vw = fr.ind("vwap")
    dev = fr.c[ds:i + 1] - vw[ds:i + 1]
    sd = dev.std(ddof=1)
    pc, atr, c = fr.ind("prevclose")[i], fr.ind("atr:14")[i], fr.c[i]
    if sd <= 0 or not _f(atr) or (_f(pc) and abs(c / pc - 1) > 0.02):
        return None
    z = (c - vw[i]) / sd
    feats = {"z_vwap": round(float(z), 2)}
    if z < -2 and c > fr.o[i] and _risk_ok(c, fr.l[i] - 0.5 * atr, 1, 0.0015, 0.02):
        return Entry(1, fr.l[i] - 0.5 * atr, vw[i], max_bars=12, reason=f"Stretched {z:.1f} sd below VWAP {vw[i]:.2f} and turning up", features=feats)
    if z > 2 and c < fr.o[i] and _risk_ok(c, fr.h[i] + 0.5 * atr, -1, 0.0015, 0.02):
        return Entry(-1, fr.h[i] + 0.5 * atr, vw[i], max_bars=12, reason=f"Stretched {z:.1f} sd above VWAP {vw[i]:.2f} and turning down", features=feats)
    return None


def vol_spike(fr: Frame, i: int, ctx: dict) -> Entry | None:
    med = fr.ind("slotmed:5")[i]
    if not _f(med) or med <= 0 or not _f(fr.v[i]):
        return None
    ratio, c, h, l = fr.v[i] / med, fr.c[i], fr.h[i], fr.l[i]
    r = c / fr.c[i - 1] - 1
    pos = (c - l) / (h - l) if h > l else 0.5
    feats = {"vol_ratio": round(float(ratio), 1), "bar_ret_pct": round(100 * r, 2)}
    if ratio >= 4 and r >= 0.006 and pos >= 0.75 and _risk_ok(c, l, 1, 0.0015, 0.025):
        return Entry(1, l, c + 2 * (c - l), max_bars=12, reason=f"Volume {ratio:.1f}x the usual for this time, +{100 * r:.2f}% bar closing near its high", features=feats)
    if ratio >= 4 and r <= -0.006 and pos <= 0.25 and _risk_ok(c, h, -1, 0.0015, 0.025):
        return Entry(-1, h, c - 2 * (h - c), max_bars=12, reason=f"Volume {ratio:.1f}x the usual for this time, {100 * r:.2f}% bar closing near its low", features=feats)
    return None


def _gap(fr: Frame, i: int) -> tuple[int, float, float] | None:
    ds = int(fr.day_start[i])
    pc = fr.ind("prevclose")[i]
    if i - ds != 2 or fr.minute[ds] != OPEN_MIN or not _f(pc):
        return None
    return ds, pc, fr.o[ds] / pc - 1


def gap_go(fr: Frame, i: int, ctx: dict) -> Entry | None:
    g = _gap(fr, i)
    if g is None:
        return None
    ds, pc, gap = g
    c, vw = fr.c[i], fr.ind("vwap")[i]
    lo, hi = fr.l[ds:i + 1].min(), fr.h[ds:i + 1].max()
    feats = {"gap_pct": round(100 * gap, 2)}
    if gap > 0.01 and c > fr.o[ds] and c > vw and _risk_ok(c, lo, 1, 0.0015, 0.03):
        return Entry(1, lo, c + 2 * (c - lo), reason=f"Gapped up {100 * gap:.1f}% and held above the open for 15 minutes", features=feats)
    if gap < -0.01 and c < fr.o[ds] and c < vw and _risk_ok(c, hi, -1, 0.0015, 0.03):
        return Entry(-1, hi, c - 2 * (hi - c), reason=f"Gapped down {100 * gap:.1f}% and stayed below the open for 15 minutes", features=feats)
    return None


def gap_fade(fr: Frame, i: int, ctx: dict) -> Entry | None:
    g = _gap(fr, i)
    if g is None:
        return None
    ds, pc, gap = g
    c = fr.c[i]
    lo, hi = fr.l[ds:i + 1].min(), fr.h[ds:i + 1].max()
    feats = {"gap_pct": round(100 * gap, 2)}
    if gap > 0.015 and c < fr.o[ds] and c > pc and _risk_ok(c, hi, -1, 0.0015, 0.03):
        return Entry(-1, hi, max(pc, c - 2 * (hi - c)), reason=f"Gap up of {100 * gap:.1f}% failing below the open: fade toward yesterday's close", features=feats)
    if gap < -0.015 and c > fr.o[ds] and c < pc and _risk_ok(c, lo, 1, 0.0015, 0.03):
        return Entry(1, lo, min(pc, c + 2 * (c - lo)), reason=f"Gap down of {100 * gap:.1f}% recovering above the open: fade toward yesterday's close", features=feats)
    return None


def pm_momo(fr: Frame, i: int, ctx: dict) -> Entry | None:
    pc, vw, atr, c = fr.ind("prevclose")[i], fr.ind("vwap")[i], fr.ind("atr:14")[i], fr.c[i]
    if not (_f(pc) and _f(atr)):
        return None
    r = c / pc - 1
    feats = {"day_ret_pct": round(100 * r, 2)}
    if r > 0.01 and c > vw and _risk_ok(c, c - 1.5 * atr, 1, 0.001, 0.02):
        return Entry(1, c - 1.5 * atr, None, reason=f"Up {100 * r:.1f}% on the day and above VWAP at 14:45: ride the late-session flow", features=feats)
    if r < -0.01 and c < vw and _risk_ok(c, c + 1.5 * atr, -1, 0.001, 0.02):
        return Entry(-1, c + 1.5 * atr, None, reason=f"Down {100 * r:.1f}% on the day and below VWAP at 14:45: ride the late-session flow", features=feats)
    return None


# ------------------------------------------------------------------ swing (daily bars, long-only delivery)
def breakout_52w(fr: Frame, i: int, ctx: dict) -> Entry | None:
    if i < 260:
        return None
    hh, va, s50, atr, c = fr.ind("hhv:250")[i], fr.ind("vavg:50")[i], fr.ind("sma:50")[i], fr.ind("atr:14")[i], fr.c[i]
    if not all(map(_f, (hh, s50, atr))) or atr / c > 0.05:
        return None
    vr = fr.v[i] / va if _f(va) and va > 0 and _f(fr.v[i]) else 0.0
    if c > hh and vr >= 1.5 and c > s50 and _risk_ok(c, c - 2.5 * atr, 1, 0.01, 0.15):
        return Entry(1, c - 2.5 * atr, None, max_bars=40, trail_atr=3.0,
                     reason=f"New 52-week closing high {c:.2f} on {vr:.1f}x average volume", features={"vol_ratio": round(vr, 2), "atr_pct": round(100 * atr / c, 2)})
    return None


def rsi2_mr(fr: Frame, i: int, ctx: dict) -> Entry | None:
    if i < 210:
        return None
    s200, r2, atr, c = fr.ind("sma:200")[i], fr.ind("rsi:2")[i], fr.ind("atr:14")[i], fr.c[i]
    if all(map(_f, (s200, r2, atr))) and c > s200 and r2 < 10 and _risk_ok(c, c - 3 * atr, 1, 0.01, 0.15):
        return Entry(1, c - 3 * atr, None, max_bars=7, exit_rule="close_above_sma5",
                     reason=f"Short-term washout (RSI-2 {r2:.0f}) inside a long-term uptrend", features={"rsi2": round(float(r2), 1)})
    return None


def trend_pullback(fr: Frame, i: int, ctx: dict) -> Entry | None:
    if i < 210:
        return None
    s50, s200, e20, r14, atr = (fr.ind(n)[i] for n in ("sma:50", "sma:200", "ema:20", "rsi:14", "atr:14"))
    c, l = fr.c[i], fr.l[i]
    if not all(map(_f, (s50, s200, e20, r14, atr))):
        return None
    above = int((fr.c[i - 5:i] > fr.ind("ema:20")[i - 5:i]).sum())
    stop = min(l, s50) - 0.5 * atr
    if c > s50 > s200 and l <= e20 <= c and 40 <= r14 <= 60 and above >= 3 and _risk_ok(c, stop, 1, 0.01, 0.12):
        return Entry(1, stop, c + 2 * (c - stop), max_bars=20,
                     reason=f"Uptrend (price > 50DMA > 200DMA) pulled back to the 20-day EMA and held", features={"rsi14": round(float(r14), 1)})
    return None


def squeeze(fr: Frame, i: int, ctx: dict) -> Entry | None:
    if i < 140:
        return None
    bbw, mid, c = fr.ind("bbw:20"), fr.ind("sma:20")[i], fr.c[i]
    if not (_f(bbw[i]) and _f(mid)):
        return None
    floor = np.nanmin(bbw[i - 120:i])
    upper = mid + bbw[i] * mid / 2
    if np.nanmin(bbw[i - 5:i]) <= floor * 1.05 and c > upper and _risk_ok(c, mid, 1, 0.01, 0.12):
        return Entry(1, mid, c + 2 * (c - mid), max_bars=20,
                     reason="Bollinger width at a 6-month low, now closing above the upper band", features={"bbw": round(float(bbw[i]), 4)})
    return None


# ------------------------------------------------------------------ swing rebalance (monthly)
def _mom(fr: Frame, i: int, look: int, skip: int = 0) -> float:
    return fr.c[i - skip] / fr.c[i - look] - 1 if i >= look else float("nan")


def mom_12_1(frames: dict[str, Frame], idx: dict[str, int], ctx: dict) -> list[str]:
    if not ctx.get("market_up", True):
        return []
    sc = {k: _mom(f, idx[k], 252, 21) for k, f in frames.items() if k in idx}
    sc = {k: v for k, v in sc.items() if math.isfinite(v)}
    return [k for k, _ in sorted(sc.items(), key=lambda kv: -kv[1])[:5]]


def low_vol(frames: dict[str, Frame], idx: dict[str, int], ctx: dict) -> list[str]:
    sc = {}
    for k, f in frames.items():
        i = idx.get(k)
        if i is None or i < 200:
            continue
        s200, sd = f.ind("sma:200")[i], f.ind("std:60")[i]
        if _f(s200) and _f(sd) and f.c[i] > s200:
            sc[k] = sd
    return [k for k, _ in sorted(sc.items(), key=lambda kv: kv[1])[:5]]


def sector_rot(frames: dict[str, Frame], idx: dict[str, int], ctx: dict) -> list[str]:
    if not ctx.get("market_up", True):
        return []
    by: dict[str, list[tuple[str, float, float]]] = {}
    for k, f in frames.items():
        i = idx.get(k)
        if i is None or i < 126 or not f.sector:
            continue
        m6, m3 = _mom(f, i, 126), _mom(f, i, 63)
        if math.isfinite(m6) and math.isfinite(m3):
            by.setdefault(f.sector, []).append((k, m6, m3))
    ranked = sorted(((s, float(np.mean([x[1] for x in v]))) for s, v in by.items() if len(v) >= 2), key=lambda kv: -kv[1])
    out = []
    for s, _ in ranked[:2]:
        out += [k for k, _m6, _m3 in sorted(by[s], key=lambda x: -x[2])[:2]]
    return out


S = Spec
LIBRARY: tuple[Spec, ...] = (
    S("ORB", "Opening-range breakout", "intraday", "breakout",
      "Early-session order imbalance tends to continue once price leaves the first 15-minute range on volume.",
      "Crabel (1990); Zarattini & Aziz (2023) opening-range studies", "event", "intraday", orb, (570, 685), 3, 0.005, 5, True),
    S("VWAP_REV", "VWAP mean reversion", "intraday", "mean_reversion",
      "On non-trend days, stretches far from VWAP revert as liquidity providers lean against them.",
      "Market-making / intraday reversal literature; 151 Strategies s3.9-3.10 (mean reversion)", "event", "intraday", vwap_rev, (600, 865), 9, 0.004, 5, True),
    S("VOL_SPIKE", "Volume-burst momentum", "intraday", "momentum",
      "An unusual volume burst with a strong close signals informed flow that keeps pushing for a while.",
      "Gervais, Kaniel & Mingelgrin (2001) volume premium; Fehle-Zdorovtsov (SSRN 298092) for the reversal risk", "event", "intraday", vol_spike, (570, 865), 30, 0.004, 5, True),
    S("GAP_GO", "Gap and go", "intraday", "momentum",
      "Overnight news gaps that hold for the first 15 minutes keep trending (global cues priced in late).",
      "Overnight-return literature; INDIA_STRATEGY_RESEARCH I1", "event", "intraday", gap_go, (565, 565), 80, 0.005, 5, True),
    S("GAP_FADE", "Gap fade", "intraday", "mean_reversion",
      "Large gaps that fail in the first 15 minutes partially fill toward the previous close.",
      "Gap-fill studies; competes directly with GAP_GO: the scoreboard decides", "event", "intraday", gap_fade, (565, 565), 80, 0.005, 5, True),
    S("PM_MOMO", "Late-session momentum", "intraday", "momentum",
      "Strong day moves tend to extend into the close as late hedging and index flows arrive.",
      "Gao, Han, Li & Zhou (2018) intraday momentum; INDIA_STRATEGY_RESEARCH I2", "event", "intraday", pm_momo, (880, 880), 80, 0.004, 5, True),
    S("BREAKOUT_52W", "52-week-high breakout", "swing", "breakout",
      "Anchoring to the 52-week high delays reaction to good news; breakouts on volume drift higher.",
      "George & Hwang (2004) 52-week high and momentum", "event", "delivery", breakout_52w, None, 260, 0.01, 5),
    S("RSI2_MR", "RSI-2 pullback in uptrend", "swing", "mean_reversion",
      "Short-term overreaction inside a long-term uptrend reverses within days (liquidity provision).",
      "Connors & Alvarez (2008); short-term reversal (Jegadeesh 1990); 151 Strategies s3.9", "event", "delivery", rsi2_mr, None, 210, 0.008, 5),
    S("TREND_PULLBACK", "Trend pullback to 20-day EMA", "swing", "trend",
      "Buying a pause inside an established uptrend improves entry versus chasing strength.",
      "Time-series momentum (Moskowitz, Ooi & Pedersen 2012) applied at stock level", "event", "delivery", trend_pullback, None, 210, 0.01, 5),
    S("SQUEEZE", "Volatility-squeeze breakout", "swing", "breakout",
      "Volatility clusters: a quiet market tends to be followed by a larger move; trade its direction.",
      "Volatility clustering (GARCH literature); Bollinger band squeeze", "event", "delivery", squeeze, None, 140, 0.01, 5),
    S("MOM_12_1", "12-1 momentum (monthly)", "swing", "momentum",
      "Winners of the past year (skipping the last month) keep outperforming; held only when NIFTY is above its 200-day average.",
      "Jegadeesh & Titman (1993); survives costs (Bushee-Raedy SSRN 384500); 151 Strategies s3.1", "rebalance", "delivery", mom_12_1, None, 253, 0.0, 5),
    S("LOW_VOL", "Low-volatility leaders (monthly)", "swing", "defensive",
      "Low-volatility stocks earn similar returns with less risk (leverage constraints push investors to high beta).",
      "Frazzini & Pedersen (2014); Blitz & van Vliet (2007); 151 Strategies s3.4", "rebalance", "delivery", low_vol, None, 201, 0.0, 5),
    S("SECTOR_ROT", "Sector rotation (monthly)", "swing", "rotation",
      "Sector momentum persists; holding leaders of the two strongest sectors, in cash when the market trend is down.",
      "Moskowitz & Grinblatt (1999) industry momentum; 151 Strategies s4.1.1-4.1.2; INDIA_STRATEGY_RESEARCH S2", "rebalance", "delivery", sector_rot, None, 127, 0.0, 4),
)
BY_ID = {s.id: s for s in LIBRARY}
