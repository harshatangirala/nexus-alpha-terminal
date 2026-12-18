#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
NEXUS INDIA QUANT ENGINE - one file, end to end, for Google Colab Pro+ (GPU)            v1.0  2026-12-04
===================================================================================================

HOW TO RUN ON COLAB
  1. Runtime > Change runtime type > GPU (A100 preferred, T4 works).
  2. Put this file in Google Drive at  MyDrive/antigravity_workspace/nexus_alpha_x/NEXUS_INDIA_ENGINE_Colab.py
     (optional, better data: run tools/alpha_x/export_india_data.py on your PC first; it writes Dhan history to
      MyDrive/antigravity_workspace/nexus_alpha_x/data/india. Without it the engine downloads daily data from Yahoo Finance.)
  3. In a Colab cell:
         from google.colab import drive; drive.mount('/content/drive')
         !python "/content/drive/MyDrive/antigravity_workspace/nexus_alpha_x/NEXUS_INDIA_ENGINE_Colab.py"
     or paste this whole file into one cell and run it. Re-running resumes from the last finished stage.
     Settings: edit CONFIG below, or prefix environment variables, e.g.  !NEXUS_MODE=QUICK python ...
  Outputs: MyDrive/antigravity_workspace/nexus_alpha_x/engine_runs/<run>/  REPORT.md, REPORT.html, registry.json, trials.csv, figures,
           models/, log.txt. Copy registry.json to NEXUS-TERMINAL/data/models/ to see it in Research Lab > Models.

WHAT IT DOES (stages)
  1  Data: 50 large Indian stocks (the terminal's universe), NIFTY/BANKNIFTY/India VIX/sector indices, global markets.
  2  Point-in-time features (~55), forward labels (next open to open), and a lookahead audit that perturbs the future
     and proves past features do not move.
  3  Rule strategies (momentum, residual momentum, low volatility, reversal, 52-week high, trend-filtered momentum,
     sector rotation) as top-K portfolios with Indian costs.
  4  Machine learning, walk-forward by year with purge + embargo: ridge, LightGBM, MLP, LSTM, Transformer (GPU),
     several seeds, and a pre-declared rank ensemble. Horizons 5 and 21 sessions.
  5  The terminal's own swing strategies replayed over 20 years with the SAME code and costs, plus a meta-labelling
     model that learns which signals to skip. Intraday strategies too, if 5-minute history was exported.
  6  Reinforcement learning for capital allocation across strategies: a Thompson-sampling bandit and PPO
     (Dirichlet policy), trained and tested walk-forward against equal weight.
  7  Statistics that try to kill every result: Newey-West t, Harvey-Liu haircut (BHY over all trials, counted
     across runs), Deflated Sharpe Ratio, Probability of Backtest Overfitting, block bootstrap, 2x/3x costs.
  8  Pre-registered gates pick champions (often none - that is a valid result). Final models are retrained on all
     development data and written to registry.json with every number needed to audit them.
  9  FINAL_TEST=True opens the sealed 2025-01-01..2026-11-30 window ONCE for the frozen champions.

WHAT IT NEVER DOES
  Place orders. Use 2025-01-01..2026-11-30 during development. Promote a model to trading (you decide).

DEVIL'S ADVOCATE NOTES (read before believing any number)
  * Survivorship: the universe is TODAY's large caps. Stocks that fell out of the index are missing, which flatters
    momentum and long-only results. Compare strategies with the equal-weight portfolio of the SAME universe.
  * Corporate actions: Yahoo prices are split/dividend adjusted; Dhan exports are 'unverified' - the engine detects
    split-like jumps and back-adjusts them, and reports how many.
  * Costs: Indian delivery fees (schedule IN-2026-12-03: STT, stamp, exchange, SEBI, GST, DP) plus slippage per
    side, applied to every rebalance; results are also shown at 2x and 3x costs.
  * Timing: features use data up to the close of day t; trades fill at the next open; global markets are lagged a
    full calendar day (the US close is known before the Indian open, not before the Indian close of the same date).
  * Multiple testing: every configuration ever run is appended to trials_ledger.csv on Drive. More runs means a
    stricter hurdle. Re-running with tweaked settings until something passes is exactly what this guards against.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import pickle
import platform
import random
import subprocess
import sys
import time
import warnings
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd

warnings.filterwarnings("ignore")
import logging as _logging
_logging.getLogger("matplotlib").setLevel(_logging.ERROR)
ENGINE_VERSION = "1.2.0"

# ============================================================================================ 0. CONFIG
CONFIG = {
    "MODE": "FULL",                    # FULL (hours on GPU) | QUICK (~30-60 min) | SMOKE (minutes, CPU ok)
    "DATA_SOURCE": "auto",             # auto: Drive export (Dhan) if present else Yahoo | drive | yahoo | synthetic
    "DRIVE_ROOT": "/content/drive/MyDrive/antigravity_workspace/nexus_alpha_x",
    "LOCAL_ROOT": "./nexus_engine_runs",
    "DEV_START": "2005-01-01",
    "DEV_END": "2024-12-31",           # development data ends here (protected-boundary lock AX-IN-HIST starts next day)
    "HOLDOUT_START": "2025-01-01",
    "HOLDOUT_END": "2026-11-30",
    "FINAL_TEST": False,               # True = open the sealed window ONCE for the frozen champions
    "FIRST_TEST_YEAR": 2012,
    "FOLD_YEARS": 1,                   # walk-forward test block length in years
    "HORIZONS": [5, 21],
    "TOP_K": 10,
    "SEEDS": [0, 1, 2],
    "SEQ_LEN": 60,
    "EPOCHS": 12,
    "BATCH": 2048,
    "LR": 1e-3,
    "EMBARGO": 5,                      # extra sessions between the last training label and the first test day
    "POSITION_INR": 200000,            # position size used to turn rupee fees into rates
    "SLIPPAGE_BPS": 3.0,
    "COST_MULTS": [1.0, 2.0, 3.0],
    "N_STOCKS": 50,
    "RUN_NN": True,
    "RUN_LGBM": True,
    "RUN_EVENTS": True,
    "RUN_INTRADAY": True,
    "RUN_PPO": True,
    "PPO_ITERS": 300,
    "GATE_BHY_P": 0.05,
    "GATE_DSR": 0.95,
    "GATE_PBO": 0.50,
    "GATE_MAXDD_PP": 10.0,
    "FORCE": False,                    # recompute every stage even if cached
    "SYNTH_SIGNAL": 1.0,               # synthetic data only: 0 = no planted signal (placebo run: every result must vanish)
    "EXTRA_UNIVERSE": True,            # add large caps that later fell (counter survivorship bias)
    "UNIVERSE_SIZE": 50,               # tradable universe on each date: top-N by trailing 1-year rupee volume (past data only)
    "BUFFER": 2.0,
    "TRANCHES": 3,                     # staggered sub-portfolios: removes rebalance-day luck (overlapping portfolios)
    "GATE_POS_YEARS": 0.55,            # stability: beat the benchmark in at least this share of calendar years ...                     # low-turnover variants keep a holding while it ranks inside top_k x BUFFER
    "RUN_RISK": True,                  # volatility / drawdown model (the part of NEXUS Alpha v3 that worked)
    "RUN_CV": True,                    # chart-image CNN challenger (v3's ConvNeXt idea, retrained on Indian charts)
    "CV_BACKBONE": "convnext_tiny",    # convnext_tiny (ImageNet weights via torchvision) | smallcnn
    "CV_EPOCHS": 4,
    "CV_SUBSAMPLE": 5,                 # train on every 5th session (21-day labels overlap anyway)
    "PPO_SEEDS": [0, 1, 2],
}
MODE_OVERRIDES = {
    "QUICK": {"HORIZONS": [21], "SEEDS": [0], "EPOCHS": 8, "FOLD_YEARS": 2, "PPO_ITERS": 150, "CV_EPOCHS": 3},
    "SMOKE": {"HORIZONS": [21], "SEEDS": [0], "EPOCHS": 1, "FOLD_YEARS": 4, "FIRST_TEST_YEAR": 2016, "N_STOCKS": 20,
              "SEQ_LEN": 20, "BATCH": 1024, "PPO_ITERS": 6, "UNIVERSE_SIZE": 20, "CV_BACKBONE": "smallcnn", "CV_EPOCHS": 1,
              "CV_SUBSAMPLE": 10, "PPO_SEEDS": [0]},
}

UNIVERSE = {  # the terminal's IN_LARGECAP_CURATED universe (services/api/nexus/fixtures/instruments_curated.json)
    "BHARTIARTL": "Telecom", "MARUTI": "Auto", "LT": "Capital Goods", "ULTRACEMCO": "Materials", "TCS": "IT", "NTPC": "Power",
    "JSWSTEEL": "Metals", "GRASIM": "Materials", "HDFCBANK": "Banks", "HEROMOTOCO": "Auto", "TECHM": "IT", "HINDALCO": "Metals",
    "HINDUNILVR": "FMCG", "POWERGRID": "Power", "ADANIPORTS": "Infrastructure", "APOLLOHOSP": "Healthcare", "INFY": "IT",
    "ITC": "FMCG", "BAJAJ-AUTO": "Auto", "BAJAJFINSV": "Financials", "NESTLEIND": "FMCG", "JIOFIN": "Financials",
    "KOTAKBANK": "Banks", "TRENT": "Consumer", "M&M": "Auto", "COALINDIA": "Energy", "SBILIFE": "Financials",
    "ASIANPAINT": "Consumer", "ONGC": "Energy", "ADANIENT": "Infrastructure", "RELIANCE": "Energy", "SBIN": "Banks",
    "BAJFINANCE": "Financials", "SUNPHARMA": "Pharma", "TATACONSUM": "FMCG", "TATASTEEL": "Metals", "TITAN": "Consumer",
    "WIPRO": "IT", "BEL": "Capital Goods", "SHRIRAMFIN": "Financials", "HDFCLIFE": "Financials", "ICICIBANK": "Banks",
    "ETERNAL": "Consumer", "INDUSINDBK": "Banks", "BRITANNIA": "FMCG", "AXISBANK": "Banks", "CIPLA": "Pharma",
    "HCLTECH": "IT", "DRREDDY": "Pharma", "EICHERMOT": "Auto",
}
# Large caps that were index members or market leaders and later fell, merged or shrank (non-exhaustive; Yahoo .NS
# symbols that still trade). Today's large caps alone flatter every buy-the-dip and momentum test: the losers are missing.
FALLEN = {
    "ACC": "Materials", "AMBUJACEM": "Materials", "BHEL": "Capital Goods", "GAIL": "Energy", "IDEA": "Telecom", "IOC": "Energy",
    "JINDALSTEL": "Metals", "JPASSOCIAT": "Infrastructure", "LUPIN": "Pharma", "NMDC": "Metals", "PNB": "Banks", "RELINFRA": "Infrastructure",
    "RPOWER": "Power", "SAIL": "Metals", "SUZLON": "Capital Goods", "TATAPOWER": "Power", "UPL": "Materials", "VEDL": "Metals",
    "YESBANK": "Banks", "ZEEL": "Consumer", "BANKBARODA": "Banks", "HINDPETRO": "Energy", "AUROPHARMA": "Pharma", "BIOCON": "Pharma",
    "DLF": "Infrastructure", "CANBK": "Banks", "UNIONBANK": "Banks", "IDBI": "Banks", "SIEMENS": "Capital Goods", "BOSCHLTD": "Auto",
    "DABUR": "FMCG", "ASHOKLEY": "Auto", "GLENMARK": "Pharma", "BPCL": "Energy", "IDFCFIRSTB": "Banks", "PEL": "Financials",
}
SECTOR = {**UNIVERSE, **FALLEN}
YAHOO_INDEX = {"NIFTY": "^NSEI", "BANKNIFTY": "^NSEBANK", "INDIAVIX": "^INDIAVIX", "NIFTYIT": "^CNXIT", "NIFTYAUTO": "^CNXAUTO",
               "NIFTYPHARMA": "^CNXPHARMA", "NIFTYFMCG": "^CNXFMCG", "NIFTYMETAL": "^CNXMETAL", "NIFTYREALTY": "^CNXREALTY",
               "NIFTYENERGY": "^CNXENERGY", "NIFTYPSUBANK": "^CNXPSUBANK"}
YAHOO_GLOBAL = {"SPX": "^GSPC", "NASDAQ": "^IXIC", "NIKKEI": "^N225", "HANGSENG": "^HSI", "USVIX": "^VIX", "CRUDE": "CL=F",
                "GOLD": "GC=F", "DXY": "DX-Y.NYB", "USDINR": "INR=X", "US10Y": "^TNX"}

# ======================================================================================= 1. SETUP
IST_OFFSET = 19800          # seconds; India has no daylight saving


def build_config() -> dict:
    cfg = dict(CONFIG)
    mode = os.environ.get("NEXUS_MODE", cfg["MODE"]).upper()
    cfg["MODE"] = mode
    cfg.update(MODE_OVERRIDES.get(mode, {}))
    for k, v in list(cfg.items()):
        e = os.environ.get(f"NEXUS_{k}")
        if e is None or k == "MODE":
            continue
        if isinstance(v, bool):
            cfg[k] = e.strip().lower() in ("1", "true", "yes")
        elif isinstance(v, int):
            cfg[k] = int(e)
        elif isinstance(v, float):
            cfg[k] = float(e)
        elif isinstance(v, list):
            cfg[k] = json.loads(e)
        else:
            cfg[k] = e
    return cfg


def ensure(module: str, pip_name: str | None = None):
    try:
        return __import__(module)
    except ImportError:
        subprocess.check_call([sys.executable, "-m", "pip", "install", "-q", pip_name or module])
        return __import__(module)


class Log:
    def __init__(self, path: Path) -> None:
        self.f = open(path, "a", encoding="utf-8")

    def __call__(self, *a) -> None:
        line = f"[{datetime.now():%H:%M:%S}] " + " ".join(str(x) for x in a)
        print(line, flush=True)
        self.f.write(line + "\n")
        self.f.flush()


def setup(cfg: dict):
    if Path("/content/drive/MyDrive").exists():
        root = Path(cfg["DRIVE_ROOT"])
    elif "google.colab" in sys.modules:
        from google.colab import drive  # type: ignore
        drive.mount("/content/drive")
        root = Path(cfg["DRIVE_ROOT"])
    else:
        root = Path(cfg["LOCAL_ROOT"])
    keys = {k: v for k, v in cfg.items() if k not in ("FORCE", "FINAL_TEST", "DRIVE_ROOT", "LOCAL_ROOT")}
    chash = hashlib.sha256(json.dumps(keys, sort_keys=True).encode()).hexdigest()[:10]
    run = root / "engine_runs" / f"{cfg['MODE'].lower()}_{chash}"
    for sub in ("cache", "models", "figures"):
        (run / sub).mkdir(parents=True, exist_ok=True)
    log = Log(run / "log.txt")
    random.seed(0)
    np.random.seed(0)
    return root, run, chash, log


class Stages:
    """Each stage's output is pickled; a re-run (same config) resumes after a Colab disconnect."""

    def __init__(self, run: Path, force: bool, log: Log) -> None:
        self.run, self.force, self.log = run, force, log

    def __call__(self, name: str, fn):
        p = self.run / "cache" / f"{name}.pkl"
        if p.exists() and not self.force:
            self.log(f"stage {name}: cached")
            with open(p, "rb") as fh:
                return pickle.load(fh)
        t0 = time.time()
        out = fn()
        with open(p, "wb") as fh:
            pickle.dump(out, fh, protocol=pickle.HIGHEST_PROTOCOL)
        self.log(f"stage {name}: done in {time.time() - t0:.0f} s")
        return out


# =================================================================================== 2. INDIAN COSTS
FEE_SEG = {  # schedule IN-2026-12-03 (identical to services/api/nexus/fees_in.py)
    "delivery": {"flat": 0.0, "pct": 0.0, "stt_buy": 0.001, "stt_sell": 0.001, "txn": 0.000030699, "stamp_buy": 0.00015, "dp_sell": 12.50},
    "intraday": {"flat": 20.0, "pct": 0.0003, "stt_buy": 0.0, "stt_sell": 0.00025, "txn": 0.000030699, "stamp_buy": 0.00003, "dp_sell": 0.0},
}


def fee_inr(side: str, qty: float, px: float, seg: str = "delivery") -> float:
    if qty <= 0 or px <= 0:
        return 0.0
    g, turnover = FEE_SEG[seg], qty * px
    brokerage = g["flat"] if g["pct"] is None else (min(g["flat"], g["pct"] * turnover) if g["pct"] else g["flat"])
    stt = round(turnover * (g["stt_buy"] if side == "buy" else g["stt_sell"]))
    stamp = round(turnover * g["stamp_buy"]) if side == "buy" else 0.0
    exch, sebi = round(turnover * g["txn"], 2), round(turnover * 1e-6, 2)
    dp = round(g["dp_sell"] * 1.18, 2) if side == "sell" else 0.0
    gst = round((brokerage + exch + sebi) * 0.18, 2)
    return brokerage + stt + stamp + exch + sebi + dp + gst


def cost_rates(cfg: dict, seg: str = "delivery") -> tuple[float, float]:
    px = 1000.0
    q = max(1, round(cfg["POSITION_INR"] / px))
    n = q * px
    s = cfg["SLIPPAGE_BPS"] / 1e4
    return fee_inr("buy", q, px, seg) / n + s, fee_inr("sell", q, px, seg) / n + s


# ========================================================================================= 3. DATA
def _yahoo(tickers: dict, start: str, end: str, log: Log) -> dict:
    yf = ensure("yfinance")
    out = {}
    for name, tk in tickers.items():
        for k in range(3):
            try:
                df = yf.download(tk, start=start, end=end, auto_adjust=True, progress=False, threads=False)
                if isinstance(df.columns, pd.MultiIndex):
                    df.columns = df.columns.get_level_values(0)
                if len(df):
                    df = df.rename(columns=str.lower)[["open", "high", "low", "close", "volume"]]
                    df.index = pd.to_datetime(df.index).tz_localize(None).normalize()
                    out[name] = df[~df.index.duplicated()].sort_index()
                    break
            except Exception as exc:
                if k == 2:
                    log(f"  yahoo {tk}: {type(exc).__name__}: {str(exc)[:80]}")
                time.sleep(2 * (k + 1))
        time.sleep(0.25)
    return out


def _drive(root: Path, log: Log) -> dict | None:
    base = root / "data" / "india"
    if not (base / "daily").exists():
        return None
    man = base / "manifest.json"
    if not man.exists() or not json.loads(man.read_text(encoding="utf-8")).get("complete"):
        log(f"  Drive export at {base} is missing or still running (manifest not complete): using Yahoo instead")
        return None
    def rd(p):
        df = pd.read_parquet(p)
        df.index = pd.to_datetime(df.pop("date"))
        df = df[["open", "high", "low", "close", "volume"]].astype(float).sort_index()
        df["value"] = df["close"] * df["volume"]              # rupees traded: invariant to splits, used for liquidity
        return df
    stocks = {p.stem.replace("_", "&") if p.stem == "M_M" else p.stem: rd(p) for p in sorted((base / "daily").glob("*.parquet"))}
    index = {p.stem: rd(p) for p in sorted((base / "index").glob("*.parquet"))}
    if len(stocks) < 10:
        return None
    log(f"  Drive export: {len(stocks)} stocks, {len(index)} indices from {base}")
    return {"stocks": stocks, "index": index, "intraday_dir": base / "intraday5", "source": "drive (Dhan via NEXUS export; adjustment unverified)"}


def _synthetic(cfg: dict) -> dict:
    """Factor model with a slowly varying drift (so momentum carries weak information) - only for offline tests."""
    rng = np.random.default_rng(7)
    dates = pd.bdate_range(cfg["DEV_START"], cfg["HOLDOUT_END"])
    T, names = len(dates), list(UNIVERSE)[: cfg["N_STOCKS"]]
    mkt = rng.normal(0.0004, 0.011, T)
    stocks = {}
    secs = sorted(set(UNIVERSE.values()))
    sec_ret = {s: rng.normal(0, 0.006, T) for s in secs}
    for j, nm in enumerate(names):
        a, drift = 0.0, np.empty(T)
        for t in range(T):
            a = 0.997 * a + rng.normal(0, 0.00004) * cfg["SYNTH_SIGNAL"]
            drift[t] = a
        beta = 0.7 + 0.6 * rng.random()
        r = beta * mkt + sec_ret[UNIVERSE[nm]] + drift + rng.normal(0, 0.014, T)
        c = 100 * np.exp(np.cumsum(r))
        o = np.r_[c[0], c[:-1]] * np.exp(rng.normal(0, 0.004, T))
        h = np.maximum(o, c) * np.exp(np.abs(rng.normal(0, 0.006, T)))
        l = np.minimum(o, c) * np.exp(-np.abs(rng.normal(0, 0.006, T)))
        v = np.exp(13 + rng.normal(0, 0.4, T) + 8 * np.abs(r))
        start = 0 if j % 9 else rng.integers(500, 3500)           # some late listings, like the real universe
        df = pd.DataFrame({"open": o, "high": h, "low": l, "close": c, "volume": v, "value": c * v}, index=dates).iloc[start:]
        stocks[nm] = df
    nifty = 10000 * np.exp(np.cumsum(mkt))
    vol = pd.Series(mkt).rolling(20, min_periods=5).std().bfill().to_numpy() * math.sqrt(252) * 100
    index = {"NIFTY": pd.DataFrame({"open": nifty, "high": nifty * 1.004, "low": nifty * 0.996, "close": nifty, "volume": np.nan}, index=dates),
             "INDIAVIX": pd.DataFrame({"open": vol, "high": vol, "low": vol, "close": vol + rng.normal(0, 0.5, T), "volume": np.nan}, index=dates)}
    glob = {}
    for g in YAHOO_GLOBAL:
        gr = 0.3 * np.r_[mkt[1:], 0] + rng.normal(0, 0.01, T)       # leads India by a day: the lag handling must not leak it
        lvl = 100 * np.exp(np.cumsum(gr))
        glob[g] = pd.DataFrame({"open": lvl, "high": lvl, "low": lvl, "close": lvl, "volume": np.nan}, index=dates)
    return {"stocks": stocks, "index": index, "glob": glob, "intraday_dir": None, "source": "synthetic (offline test only)"}


def total_return_adjust(dh: pd.DataFrame, yh: pd.DataFrame | None) -> tuple[pd.DataFrame, dict]:
    """Dhan OHLC is exchange-grade but unadjusted (no splits, no dividends). Scale it by the factor Yahoo's
    total-return close implies (median-smoothed over 5 sessions against one-day glitches), so splits AND dividends are
    handled and real crashes stay in. Sessions without a Yahoo factor are dropped rather than guessed. Returns the
    adjusted frame and agreement statistics (an audit of both sources)."""
    if yh is None or not len(yh):
        return dh.iloc[0:0], {"status": "no yahoo series: stock dropped"}
    raw = (yh["close"].reindex(dh.index) / dh["close"]).replace([np.inf, -np.inf], np.nan)
    f = raw.rolling(5, center=True, min_periods=1).median().ffill(limit=3)
    ok = f.notna() & raw.ffill(limit=3).notna()          # only where Yahoo has actually started (no stretched factors)
    out = dh[ok].copy()
    for c in ("open", "high", "low", "close"):
        out[c] = out[c] * f[ok]
    # Two-source consensus. Both feeds have bad days: Dhan one-day spikes (AUROPHARMA Rs 786 between Rs 76 days,
    # BHARTIARTL alternating +10%/-9% on 285 days in 2011-18); Yahoo spikes (L&T -50%/+95% in 2006) and stale closes.
    # Where they disagree, the source whose price spikes away from both neighbours is wrong for that day.
    yr = yh.reindex(out.index)
    la, ly = np.log(out["close"]), np.log(yr["close"])
    dis = (la.diff() - ly.diff()).abs() > 0.02
    spike_a = (la - (la.shift(1) + la.shift(-1)) / 2).abs()
    spike_y = (ly - (ly.shift(1) + ly.shift(-1)) / 2).abs()
    bad_dhan = (dis | dis.shift(-1, fill_value=False)) & (spike_a > spike_y + 0.02) & yr["close"].notna()
    for c in ("open", "high", "low", "close"):
        out.loc[bad_dhan, c] = yr.loc[bad_dhan, c]
    out["volume"] = out["value"] / out["close"]                 # adjusted shares, consistent with adjusted prices
    out["factor"] = f[ok]                                        # reused to adjust the 5-minute bars (splits overnight)
    rd, ry = np.log(out["close"]).diff(), np.log(yh["close"].reindex(out.index)).diff()
    both = rd.notna() & ry.notna()
    stats = {"status": "adjusted", "sessions": int(ok.sum()), "dropped_no_factor": int((~ok).sum()),
             "return_corr": float(np.corrcoef(rd[both], ry[both])[0, 1]) if both.sum() > 50 else None,
             "days_disagree_2pct": int((np.abs(rd[both] - ry[both]) > 0.02).sum()), "dhan_days_repaired_from_yahoo": int(bad_dhan.sum())}
    return out, stats


def split_adjust(df: pd.DataFrame) -> tuple[pd.DataFrame, int]:
    """Back-adjust split/bonus-like jumps (|move| > 30% within 3% of a common ratio). Only for unverified sources."""
    ratios = np.array([1 / 2, 1 / 3, 1 / 4, 1 / 5, 1 / 10, 2 / 3, 3 / 4, 4 / 5, 1 / 1.5, 2, 3, 4, 5, 10])
    df = df.copy()
    c = df["close"].to_numpy()
    n = 0
    for t in range(1, len(c)):
        if not (np.isfinite(c[t]) and np.isfinite(c[t - 1])) or c[t - 1] <= 0:
            continue
        q = c[t] / c[t - 1]
        if abs(math.log(q)) > 0.3:
            k = np.argmin(np.abs(ratios / q - 1))
            if abs(ratios[k] / q - 1) < 0.03:
                f = ratios[k]
                df.iloc[:t, :4] = df.iloc[:t, :4].to_numpy() * f
                df.iloc[:t, 4] = df.iloc[:t, 4].to_numpy() / f
                c = df["close"].to_numpy()
                n += 1
    return df, n


def load_data(cfg: dict, root: Path, log: Log) -> dict:
    src = cfg["DATA_SOURCE"]
    D = None
    if src in ("auto", "drive"):
        D = _drive(root, log)
        if D is None and src == "drive":
            raise SystemExit("DATA_SOURCE=drive but no export found under antigravity_workspace/nexus_alpha_x/data/india")
    if D is None and src == "synthetic":
        D = _synthetic(cfg)
    if D is None:
        log("  downloading daily data from Yahoo Finance (survivorship-biased current universe)")
        end = (pd.Timestamp(cfg["HOLDOUT_END"]) + pd.Timedelta(days=5)).date().isoformat()
        names = list(UNIVERSE)[: cfg["N_STOCKS"]] + (list(FALLEN)[: max(10, cfg["N_STOCKS"] // 2) if cfg["MODE"] == "SMOKE" else None] if cfg["EXTRA_UNIVERSE"] else [])
        stocks = _yahoo({n: f"{n}.NS" for n in names}, cfg["DEV_START"], end, log)
        index = _yahoo(YAHOO_INDEX, cfg["DEV_START"], end, log)
        D = {"stocks": stocks, "index": index, "intraday_dir": None, "source": "yahoo (auto-adjusted)"}
    if "glob" not in D:
        end = (pd.Timestamp(cfg["HOLDOUT_END"]) + pd.Timedelta(days=5)).date().isoformat()
        D["glob"] = _yahoo(YAHOO_GLOBAL, cfg["DEV_START"], end, log) if D["source"] != "synthetic (offline test only)" else {}
    adj, quality = 0, {}
    if D["source"].startswith("drive"):
        # An audit of the raw Dhan export found 32 split-like jumps; 10 were REAL crashes (Adani Ent. 2023, Vodafone Idea,
        # Zee, Suzlon, RPower...) that a ratio heuristic would erase, and dividends were missing (Coal India 1.5%/yr price
        # vs 9.7%/yr total return). Hence: Dhan prices x Yahoo total-return factor; no heuristic.
        end = (pd.Timestamp(cfg["HOLDOUT_END"]) + pd.Timedelta(days=5)).date().isoformat()
        yh = _yahoo({n: f"{n}.NS" for n in D["stocks"]}, cfg["DEV_START"], end, log)
        for k in list(D["stocks"]):
            D["stocks"][k], quality[k] = total_return_adjust(D["stocks"][k], yh.get(k))
        D["stocks"] = {k: v for k, v in D["stocks"].items() if len(v) > 300}
        bad = {k: q for k, q in quality.items() if q.get("return_corr") is not None and (q["return_corr"] < 0.97 or q["days_disagree_2pct"] > 25)}
        log(f"  consensus repair: {sum(q.get('dhan_days_repaired_from_yahoo', 0) for q in quality.values())} Dhan bad-tick days replaced "
            f"from Yahoo across {sum(1 for q in quality.values() if q.get('dhan_days_repaired_from_yahoo'))} stocks")
        log(f"  total-return adjustment: {len(D['stocks'])} stocks kept; remaining Dhan vs Yahoo disagreements (Dhan kept, Yahoo glitch or stale): "
            + (", ".join(f"{k} (corr {q['return_corr']:.3f}, {q['days_disagree_2pct']} days)" for k, q in bad.items()) or "none"))
        D["source"] = "drive (Dhan OHLC x Yahoo total-return factor)"
    else:
        for k, v in D["stocks"].items():
            v["value"] = v["close"] * v["volume"]
    D["split_adjustments"] = adj
    D["data_quality"] = quality
    cand = list(UNIVERSE)[: cfg["N_STOCKS"]] + (list(FALLEN) if cfg["EXTRA_UNIVERSE"] else [])
    names = [n for n in cand if n in D["stocks"]]
    D["names"] = names
    D["fallen_loaded"] = [n for n in names if n in FALLEN]
    log(f"  source: {D['source']} | stocks {len(names)} | indices {sorted(D['index'])} | global {sorted(D['glob'])} | split fixes {adj}")
    return D


def panel(D: dict, end: str) -> dict:
    """Wide OHLCV matrices on the NIFTY calendar, cut at ``end`` (the seal)."""
    cal = D["index"]["NIFTY"].index if "NIFTY" in D["index"] else None
    if cal is None:
        cal = pd.DatetimeIndex(sorted(set().union(*[df.index for df in D["stocks"].values()])))
    cal = cal[(cal >= pd.Timestamp(CFG["DEV_START"])) & (cal <= pd.Timestamp(end))]
    P = {f: pd.DataFrame({n: D["stocks"][n][f].reindex(cal) for n in D["names"]}) for f in ("open", "high", "low", "close", "volume", "value")}
    idx = {k: v.reindex(cal) for k, v in D["index"].items()}
    glob = {}
    for k, v in D["glob"].items():
        s = v["close"].copy()
        s.index = s.index + pd.Timedelta(days=1)          # known in India only from the next calendar day
        s = s[~s.index.duplicated()]
        glob[k] = s.reindex(cal.union(s.index)).ffill(limit=5).reindex(cal)
        glob[k] = glob[k][glob[k].index <= pd.Timestamp(end)]
    return {"P": P, "idx": idx, "glob": glob, "dates": cal, "names": D["names"]}


# ===================================================================================== 4. FEATURES
def _rsi(c: pd.DataFrame, n: int) -> pd.DataFrame:
    d = c.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    return 100 - 100 / (1 + up / dn.replace(0, np.nan))


SEQ_FEATS = ["s_r1", "s_hl", "s_gap", "s_volz", "s_mkt", "s_sma20", "s_rsi14", "s_dhi"]


def features(Pn: dict) -> dict:
    P, idx, glob = Pn["P"], Pn["idx"], Pn["glob"]
    O, H, L, C, V, VAL = (P[k] for k in ("open", "high", "low", "close", "volume", "value"))
    # point-in-time universe first, so every cross-sectional statistic is computed among tradable names only
    rupee = VAL.rolling(252, min_periods=120).median()                       # trailing, past data only
    in_uni_df = rupee.rank(axis=1, ascending=False) <= CFG["UNIVERSE_SIZE"]
    in_uni = in_uni_df.to_numpy()
    lc = np.log(C)
    r1 = lc.diff()
    f: dict[str, pd.DataFrame] = {}
    for n in (1, 5, 10, 21, 63, 126, 252):
        f[f"ret_{n}"] = lc - lc.shift(n)
    f["mom_12_1"] = lc.shift(21) - lc.shift(252)
    f["vol_20"] = r1.rolling(20, min_periods=15).std() * math.sqrt(252)
    f["vol_60"] = r1.rolling(60, min_periods=45).std() * math.sqrt(252)
    f["vol_ratio"] = f["vol_20"] / f["vol_60"]
    f["dist_hi"] = C / H.rolling(252, min_periods=200).max() - 1
    f["dist_lo"] = C / L.rolling(252, min_periods=200).min() - 1
    for n in (20, 50, 200):
        f[f"sma_gap_{n}"] = C / C.rolling(n, min_periods=int(n * 0.8)).mean() - 1
    f["rsi_2"] = _rsi(C, 2) / 100 - 0.5
    f["rsi_14"] = _rsi(C, 14) / 100 - 0.5
    pc = C.shift()
    tr = np.maximum(np.maximum(H - L, (H - pc).abs()), (L - pc).abs())
    f["atr_pct"] = tr.ewm(alpha=1 / 14, adjust=False, min_periods=14).mean() / C
    f["bbw"] = 4 * C.rolling(20, min_periods=16).std() / C.rolling(20, min_periods=16).mean()
    lv = np.log(VAL.where(VAL > 0))                                            # traded value: no jump at splits
    f["vol_z"] = (lv - lv.rolling(60, min_periods=40).mean()) / lv.rolling(60, min_periods=40).std()
    f["liq"] = np.log(VAL.rolling(20, min_periods=10).mean())
    gap = np.log(O / pc)
    f["gap"] = gap
    f["gap_abs_20"] = gap.abs().rolling(20, min_periods=10).mean()
    f["range_20"] = np.log(H / L).rolling(20, min_periods=10).mean()
    nifty = idx["NIFTY"]["close"] if "NIFTY" in idx else C.mean(axis=1)
    m = np.log(nifty).diff()
    mm = pd.DataFrame({c: m for c in C.columns})
    cov = (r1 * mm).rolling(60, min_periods=45).mean() - r1.rolling(60, min_periods=45).mean() * mm.rolling(60, min_periods=45).mean()
    beta = cov / mm.rolling(60, min_periods=45).var(ddof=0)
    f["beta_60"] = beta
    resid = r1 - beta * mm
    f["resid_21"] = resid.rolling(21, min_periods=15).sum()
    f["resid_mom"] = (resid.rolling(231, min_periods=180).sum() / (resid.rolling(231, min_periods=180).std() * math.sqrt(231))).shift(21)
    f["dd_63"] = C / C.rolling(63, min_periods=40).max() - 1
    f["skew_63"] = r1.rolling(63, min_periods=45).skew()
    sec = pd.Series({n: SECTOR.get(n, "Other") for n in C.columns})
    r63 = f["ret_63"]
    r63u = r63.where(in_uni_df)
    smean = pd.DataFrame({c: r63u[sec.index[sec == sec[c]]].mean(axis=1) for c in C.columns})
    f["sector_rel_63"] = r63 - smean
    r126 = f["ret_126"]
    r126u = r126.where(in_uni_df)
    f["sector_mom_126"] = pd.DataFrame({c: r126u[sec.index[sec == sec[c]]].mean(axis=1) for c in C.columns})
    for k in ("mom_12_1", "ret_21", "vol_60", "dist_hi", "rsi_14", "vol_z", "resid_mom", "liq", "ret_5", "sector_mom_126"):
        f[f"cs_{k}"] = f[k].where(in_uni_df).rank(axis=1, pct=True) - 0.5
    mk = pd.DataFrame(index=C.index)
    mk["mkt_ret_1"], mk["mkt_ret_5"], mk["mkt_ret_21"] = m, np.log(nifty).diff(5), np.log(nifty).diff(21)
    mk["mkt_vol_20"] = m.rolling(20, min_periods=15).std() * math.sqrt(252)
    mk["mkt_above_200"] = (nifty > nifty.rolling(200, min_periods=150).mean()).astype(float).where(nifty.notna())
    if "INDIAVIX" in idx:
        vix = idx["INDIAVIX"]["close"].ffill(limit=3)
        mk["vix"], mk["vix_chg_5"] = vix / 100, np.log(vix).diff(5)
    above = (C > C.rolling(50, min_periods=40).mean()) & in_uni_df
    mk["breadth_50"] = above.sum(axis=1) / in_uni_df.sum(axis=1).replace(0, np.nan)
    for g, s in glob.items():
        if g in ("US10Y",):
            mk[f"g_{g}_chg5"] = s.diff(5) / 10
        elif g == "USVIX":
            mk["g_usvix"] = s / 100
        else:
            ls = np.log(s)
            mk[f"g_{g}_r1"], mk[f"g_{g}_r5"] = ls.diff(), ls.diff(5)
    seq = {"s_r1": r1.clip(-0.2, 0.2) / 0.03, "s_hl": np.log(H / L).clip(0, 0.3) / 0.03, "s_gap": gap.clip(-0.2, 0.2) / 0.02,
           "s_volz": f["vol_z"].clip(-5, 5) / 2, "s_mkt": mm.clip(-0.2, 0.2) / 0.015, "s_sma20": f["sma_gap_20"] / 0.1,
           "s_rsi14": f["rsi_14"] * 2, "s_dhi": f["dist_hi"] / 0.3}
    names = list(f)
    X = np.stack([f[k].to_numpy(np.float32) for k in names], axis=-1)                          # (T, N, F)
    M = np.repeat(mk.to_numpy(np.float32)[:, None, :], C.shape[1], axis=1)                      # (T, N, Fm)
    S = np.stack([seq[k].to_numpy(np.float32) for k in SEQ_FEATS], axis=-1)
    S = np.nan_to_num(S, nan=0.0, posinf=0.0, neginf=0.0)
    Xall = np.concatenate([X, M], axis=-1)
    valid = np.isfinite(f["ret_252"].to_numpy()) & np.isfinite(C.to_numpy()) & in_uni
    Oa = O.to_numpy(np.float64)
    F1 = Oa[2:] / Oa[1:-1] - 1                                                                 # open t+1 -> open t+2
    F1 = np.vstack([F1, np.full((2, Oa.shape[1]), np.nan)])
    return {"X": Xall, "S": S, "names": names + list(mk.columns), "valid": valid, "F1": F1, "O": Oa, "C": C.to_numpy(),
            "H": H.to_numpy(np.float64), "L": L.to_numpy(np.float64),
            "dates": C.index, "syms": list(C.columns), "in_uni": in_uni, "factor": {k: f[k].to_numpy() for k in ("mom_12_1", "resid_mom", "vol_60", "ret_5",
            "dist_hi", "ret_63", "sector_mom_126")}, "mkt_up": mk["mkt_above_200"].to_numpy(), "mk": mk}


def label(O: np.ndarray, h: int) -> np.ndarray:
    """log(open[t+1+h] / open[t+1]): enter at the next open after the signal, exit h sessions later at the open."""
    T = O.shape[0]
    y = np.full(O.shape, np.nan)
    if T > h + 1:
        y[: T - h - 1] = np.log(O[1 + h:] / O[1:T - h])
    return y


def lookahead_audit(D: dict, log: Log) -> dict:
    """Perturb everything after a cut date; every feature up to the cut must be unchanged."""
    Pn = panel(D, CFG["DEV_END"])
    A = features(Pn)
    cut = len(A["dates"]) // 2
    D2 = {**D, "stocks": {}, "index": {}, "glob": {}}
    cdate = A["dates"][cut]
    for k, df in D["stocks"].items():
        x = df.copy()
        x.loc[x.index > cdate, ["open", "high", "low", "close"]] *= 1.7
        x.loc[x.index > cdate, "volume"] *= 5
        if "value" in x:
            x.loc[x.index > cdate, "value"] *= 5
        D2["stocks"][k] = x
    for grp, after in (("index", cdate), ("glob", cdate - pd.Timedelta(days=1))):
        for k, df in D[grp].items():                       # a global close dated on the cut day must not reach that day
            x = df.copy()
            x.loc[x.index > after, ["open", "high", "low", "close"]] *= 1.3
            D2[grp][k] = x
    B = features(panel(D2, CFG["DEV_END"]))
    a, b = A["X"][: cut + 1], B["X"][: cut + 1]
    same = np.allclose(np.nan_to_num(a, nan=-9e9), np.nan_to_num(b, nan=-9e9), rtol=1e-5, atol=1e-6)
    bad = [A["names"][j] for j in range(a.shape[-1]) if not np.allclose(np.nan_to_num(a[..., j], nan=-9e9), np.nan_to_num(b[..., j], nan=-9e9), rtol=1e-5, atol=1e-6)]
    sa = np.allclose(A["S"][: cut + 1], B["S"][: cut + 1], rtol=1e-5, atol=1e-6)
    log(f"  lookahead audit at {cdate.date()}: static features {'PASS' if same else 'FAIL ' + str(bad)}, sequences {'PASS' if sa else 'FAIL'}")
    if not (same and sa):
        raise SystemExit(f"LOOKAHEAD: features changed when only the future changed: {bad}")
    return {"cut": str(cdate.date()), "static": same, "sequence": sa}


# ============================================================================ 5. PORTFOLIOS AND STATS
def simulate(scores: np.ndarray, F1: np.ndarray, C: np.ndarray, t0: int, t1: int, every: int, top_k: int,
             cb: float, cs: float, mult: float = 1.0, min_names: int = 5, buffer: float = 1.0,
             wvec: np.ndarray | None = None, expo: np.ndarray | None = None) -> tuple[np.ndarray, float]:
    """Long-only top-K decided at the close of day t and held from the next open; weights drift between rebalances;
    costs = turnover x (fees + slippage) x mult. ``buffer`` > 1 keeps a holding while it ranks inside top_k x buffer
    (fewer, smarter trades); ``wvec`` weights picks in proportion (e.g. 1 / forecast volatility) instead of equally;
    ``expo`` scales total exposure (rest in cash). Every input at row t is known at the close of t.
    Returns daily net returns (aligned to t) and turnover per year."""
    N = scores.shape[1]
    w = np.zeros(N)
    out = np.zeros(t1 - t0)
    turn = 0.0
    for j, t in enumerate(range(t0, t1)):
        cost = 0.0
        if j % every == 0:
            s = scores[t]
            ok = np.isfinite(s) & np.isfinite(C[t])
            tgt = np.zeros(N)
            if ok.sum() >= min_names:
                k = min(top_k, int(ok.sum()))
                order = np.argsort(np.where(ok, s, -np.inf))[::-1]
                if buffer > 1:
                    rank = np.empty(N, int)
                    rank[order] = np.arange(N)
                    lim = max(k, min(k * buffer, 0.4 * ok.sum()))        # never "keep everything" in a small universe
                    keep = [i for i in np.nonzero(w > 0)[0] if ok[i] and rank[i] < lim][:k]
                    pick = np.array(keep + [i for i in order if i not in keep][: k - len(keep)], int)
                else:
                    pick = order[:k]
                if wvec is not None and np.isfinite(wvec[t, pick]).all() and (wvec[t, pick] > 0).all():
                    tgt[pick] = wvec[t, pick] / wvec[t, pick].sum()
                else:
                    tgt[pick] = 1.0 / k
                if expo is not None and np.isfinite(expo[t]):
                    tgt *= float(np.clip(expo[t], 0.0, 1.0))
            dw = tgt - w
            buys, sells = dw.clip(min=0).sum(), (-dw).clip(min=0).sum()
            cost = mult * (buys * cb + sells * cs)
            turn += buys + sells
            w = tgt
        r = np.nan_to_num(F1[t])
        out[j] = float(w @ r) - cost
        g = w * (1 + r)
        tot = g.sum() + (1 - w.sum())
        w = g / tot if tot > 0 else w
    years = max(1e-9, (t1 - t0) / 252)
    return out, turn / years


def tranched_sim(scores, F, t0, t1, every, top_k, cb, cs, mult=1.0, n_tr=3, **sim) -> tuple[np.ndarray, float]:
    """Average of n_tr copies rebalancing on staggered days (each starts in cash until its first trade): removes the luck
    of which day of the month a portfolio happens to trade (overlapping-portfolio method)."""
    n = max(1, min(n_tr, every))
    rs, turns = [], []
    for o in sorted({round(k * every / n) for k in range(n)}):
        r, turn = simulate(scores, F["F1"], F["C"], t0 + o, t1, every, top_k, cb, cs, mult, **sim)
        rs.append(np.r_[np.zeros(o), r])
        turns.append(turn)
    return np.mean(rs, 0), float(np.mean(turns))


def ann(x: np.ndarray) -> dict:
    x = np.asarray(x, float)
    if len(x) < 20 or np.std(x) == 0:
        return {"cagr": float("nan"), "vol": float("nan"), "sharpe": float("nan"), "max_dd": float("nan")}
    eq = np.cumprod(1 + x)
    dd = float((eq / np.maximum.accumulate(eq) - 1).min())
    return {"cagr": float(eq[-1] ** (252 / len(x)) - 1), "vol": float(np.std(x, ddof=1) * math.sqrt(252)),
            "sharpe": float(np.mean(x) / np.std(x, ddof=1) * math.sqrt(252)), "max_dd": dd}


def nw_t(x: np.ndarray, lags: int | None = None) -> float:
    x = np.asarray(x, float)
    x = x[np.isfinite(x)]
    n = len(x)
    if n < 30:
        return float("nan")
    lags = lags if lags is not None else int(4 * (n / 100) ** (2 / 9))
    d = x - x.mean()
    v = d @ d / n
    for k in range(1, lags + 1):
        v += 2 * (1 - k / (lags + 1)) * (d[k:] @ d[:-k]) / n
    return float(x.mean() / math.sqrt(max(v, 1e-30) / n))


def norm_cdf(z: float) -> float:
    return 0.5 * (1 + math.erf(z / math.sqrt(2)))


def norm_ppf(p: float) -> float:
    from statistics import NormalDist
    return NormalDist().inv_cdf(min(max(p, 1e-12), 1 - 1e-12))


def psr(x: np.ndarray, sr0: float = 0.0) -> float:
    x = np.asarray(x, float)
    n = len(x)
    sd = x.std(ddof=1)
    if n < 30 or sd == 0:
        return float("nan")
    sr = x.mean() / sd
    z = (x - x.mean()) / sd
    g3, g4 = float((z ** 3).mean()), float((z ** 4).mean())
    den = math.sqrt(max(1e-12, 1 - g3 * sr + (g4 - 1) / 4 * sr * sr))
    return norm_cdf((sr - sr0) * math.sqrt(n - 1) / den)


def dsr(x: np.ndarray, n_trials: int, var_sr: float) -> float:
    if n_trials < 2:
        return psr(x, 0.0)
    g = 0.5772156649015329
    e_max = math.sqrt(max(var_sr, 1e-12)) * ((1 - g) * norm_ppf(1 - 1 / n_trials) + g * norm_ppf(1 - 1 / (n_trials * math.e)))
    return psr(x, e_max)


def bhy(p: np.ndarray) -> np.ndarray:
    p = np.asarray(p, float)
    m = len(p)
    if m == 0:
        return p
    order = np.argsort(p)[::-1]
    adj, run = np.empty(m), 1.0
    for k, i in enumerate(order):
        run = min(run, p[i] * m / (m - k))
        adj[i] = run
    return np.minimum(1.0, adj * sum(1 / i for i in range(1, m + 1)))


def pbo(M: np.ndarray, splits: int = 16) -> float:
    """Probability of backtest overfitting (CSCV) over a T x N matrix of trial returns."""
    from itertools import combinations
    M = M[np.isfinite(M).all(axis=1)]
    T, N = M.shape
    if N < 2 or T < splits * 10:
        return float("nan")
    blocks = np.array_split(np.arange(T), splits)
    sr = lambda X: X.mean(0) / np.where(X.std(0) > 0, X.std(0), np.nan)  # noqa: E731
    lam = []
    combos = list(combinations(range(splits), splits // 2))
    rng = np.random.default_rng(0)
    if len(combos) > 2000:
        combos = [combos[i] for i in rng.choice(len(combos), 2000, replace=False)]
    for cmb in combos:
        ins = np.concatenate([blocks[i] for i in cmb])
        oos = np.concatenate([blocks[i] for i in range(splits) if i not in cmb])
        a, b = sr(M[ins]), sr(M[oos])
        best = int(np.nanargmax(a))
        rank = (np.argsort(np.argsort(np.nan_to_num(b, nan=-np.inf)))[best] + 1) / (N + 1)
        lam.append(math.log(rank / (1 - rank)))
    return float(np.mean(np.array(lam) <= 0))


def boot_sharpe_diff(a: np.ndarray, b: np.ndarray, block: int = 21, n: int = 2000, seed: int = 0) -> tuple[float, float, float]:
    rng = np.random.default_rng(seed)
    T = len(a)
    nb = math.ceil(T / block)
    sh = lambda x: x.mean() / x.std(ddof=1) * math.sqrt(252) if x.std(ddof=1) > 0 else 0.0  # noqa: E731
    d = []
    for _ in range(n):
        idx = (rng.integers(0, T, nb)[:, None] + np.arange(block)[None, :]).ravel()[:T] % T
        d.append(sh(a[idx]) - sh(b[idx]))
    d = np.array(d)
    return float(sh(a) - sh(b)), float(np.quantile(d, 0.025)), float(np.quantile(d, 0.975))


def daily_ic(pred: np.ndarray, y: np.ndarray, ts: np.ndarray) -> np.ndarray:
    out = np.full(len(ts), np.nan)
    for j, t in enumerate(ts):
        ok = np.isfinite(pred[t]) & np.isfinite(y[t])
        if ok.sum() >= 8:
            a = pd.Series(pred[t][ok]).rank().to_numpy()
            b = pd.Series(y[t][ok]).rank().to_numpy()
            out[j] = np.corrcoef(a, b)[0, 1]
    return out


# ============================================================================= 6. WALK-FORWARD SETUP
def folds(dates: pd.DatetimeIndex, h: int, cfg: dict) -> list[dict]:
    end = pd.Timestamp(cfg["DEV_END"])
    yrs = np.array([d.year for d in dates])
    out = []
    for y0 in range(cfg["FIRST_TEST_YEAR"], end.year + 1, cfg["FOLD_YEARS"]):
        test = np.where((yrs >= y0) & (yrs <= y0 + cfg["FOLD_YEARS"] - 1) & (dates <= end))[0]
        if len(test) < 20:
            continue
        t_first = int(test[0])
        train_end = t_first - h - 1 - cfg["EMBARGO"]                      # last label ends before the test starts
        val_start = int(np.searchsorted(dates, dates[train_end] - pd.DateOffset(years=2)))
        inner_end = val_start - h - 1 - cfg["EMBARGO"]
        if inner_end < 600:
            continue
        out.append({"test": (t_first, int(test[-1]) + 1), "train": (0, train_end + 1), "inner": (0, inner_end + 1),
                    "val": (val_start, train_end + 1), "year": y0})
    return out


def rows(valid: np.ndarray, y: np.ndarray | None, span: tuple[int, int], min_t: int) -> tuple[np.ndarray, np.ndarray]:
    t0, t1 = max(span[0], min_t), span[1]
    m = valid[t0:t1].copy()
    if y is not None:
        m &= np.isfinite(y[t0:t1])
    ti, ii = np.nonzero(m)
    return ti + t0, ii


def cs_rank(y: np.ndarray) -> np.ndarray:
    """Cross-sectional rank of each row scaled to unit variance (robust training target)."""
    r = pd.DataFrame(y).rank(axis=1, pct=True).to_numpy()
    return (r - 0.5) * math.sqrt(12)


def scaler(X: np.ndarray, ti: np.ndarray, ii: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    rng = np.random.default_rng(0)
    pick = rng.choice(len(ti), min(len(ti), 200_000), replace=False)
    sample = X[ti[pick], ii[pick]]
    mu, sd = np.nanmean(sample, 0), np.nanstd(sample, 0)
    return mu, np.where(sd > 1e-9, sd, 1.0)


def apply_scaler(X: np.ndarray, mu: np.ndarray, sd: np.ndarray) -> np.ndarray:
    return np.nan_to_num(np.clip((X - mu) / sd, -5, 5), nan=0.0).astype(np.float32)


def standardize(X: np.ndarray, ti: np.ndarray, ii: np.ndarray) -> np.ndarray:
    return apply_scaler(X, *scaler(X, ti, ii))


# ========================================================================================= 7. MODELS
def fit_ridge(Z, Y, tr, lam=50.0):
    Xm = Z[tr[0], tr[1]]
    y = Y[tr[0], tr[1]]
    A = Xm.T @ Xm + lam * np.eye(Xm.shape[1])
    return np.linalg.solve(A, Xm.T @ y)


def fit_lgbm(Z, Y, tr, va, seed):
    lgb = ensure("lightgbm")
    dtr = lgb.Dataset(Z[tr[0], tr[1]], Y[tr[0], tr[1]])
    dva = lgb.Dataset(Z[va[0], va[1]], Y[va[0], va[1]], reference=dtr)
    params = {"objective": "regression", "learning_rate": 0.03, "num_leaves": 31, "min_data_in_leaf": 300, "feature_fraction": 0.7,
              "bagging_fraction": 0.8, "bagging_freq": 1, "lambda_l2": 1.0, "verbose": -1, "seed": seed, "num_threads": os.cpu_count() or 2}
    return lgb.train(params, dtr, num_boost_round=1500 if CFG["MODE"] != "SMOKE" else 60, valid_sets=[dva],
                     callbacks=[lgb.early_stopping(100, verbose=False)])


def torch_parts():
    torch = ensure("torch")
    nn = torch.nn

    class MLP(nn.Module):
        def __init__(self, f):
            super().__init__()
            self.net = nn.Sequential(nn.Linear(f, 128), nn.GELU(), nn.Dropout(0.2), nn.Linear(128, 64), nn.GELU(), nn.Dropout(0.1), nn.Linear(64, 1))

        def forward(self, seq, x):
            return self.net(x).squeeze(-1)

    class SeqNet(nn.Module):
        def __init__(self, fs, f, L, kind):
            super().__init__()
            self.kind = kind
            if kind == "lstm":
                self.enc = nn.LSTM(fs, 64, batch_first=True)
            else:
                self.proj = nn.Linear(fs, 64)
                self.pos = nn.Parameter(torch.zeros(1, L, 64))
                layer = nn.TransformerEncoderLayer(64, 4, 128, 0.1, batch_first=True)
                self.enc = nn.TransformerEncoder(layer, 2)
            self.static = nn.Sequential(nn.Linear(f, 64), nn.GELU())
            self.head = nn.Sequential(nn.Linear(128, 64), nn.GELU(), nn.Dropout(0.1), nn.Linear(64, 1))

        def forward(self, seq, x):
            if self.kind == "lstm":
                _, (h, _) = self.enc(seq)
                z = h[-1]
            else:
                z = self.enc(self.proj(seq) + self.pos).mean(dim=1)
            return self.head(torch.cat([z, self.static(x)], -1)).squeeze(-1)

    return torch, MLP, SeqNet


def fit_torch(kind, Z, S, Y, Yraw, tr, va, seed, log):
    torch, MLP, SeqNet = torch_parts()
    dev = "cuda" if torch.cuda.is_available() else "cpu"
    torch.manual_seed(seed)
    np.random.seed(seed)
    L = CFG["SEQ_LEN"]
    Zt, St, Yt = torch.from_numpy(Z).to(dev), torch.from_numpy(S).to(dev), torch.from_numpy(np.nan_to_num(Y).astype(np.float32)).to(dev)
    ar = torch.arange(-L + 1, 1, device=dev)
    model = (MLP(Z.shape[-1]) if kind == "mlp" else SeqNet(S.shape[-1], Z.shape[-1], L, kind)).to(dev)
    opt = torch.optim.AdamW(model.parameters(), lr=CFG["LR"], weight_decay=1e-4)
    use_amp = dev == "cuda"
    scaler = torch.amp.GradScaler("cuda", enabled=use_amp)

    def batch(ti, ii):
        t = torch.as_tensor(ti, device=dev)
        i = torch.as_tensor(ii, device=dev)
        seq = St[(t[:, None] + ar[None, :]).clamp(min=0), i[:, None]] if kind != "mlp" else None
        return seq, Zt[t, i], t, i

    def predict(ti, ii):
        return torch_predict(model, kind, Zt, St, ti, ii)

    best, best_ic, bad = None, -1e9, 0
    vt = np.unique(va[0])
    for ep in range(CFG["EPOCHS"]):
        model.train()
        perm = np.random.default_rng(seed * 100 + ep).permutation(len(tr[0]))
        for k in range(0, len(perm), CFG["BATCH"]):
            p = perm[k:k + CFG["BATCH"]]
            seq, x, t, i = batch(tr[0][p], tr[1][p])
            with torch.autocast(device_type="cuda", dtype=torch.float16, enabled=use_amp):
                loss = torch.nn.functional.mse_loss(model(seq, x).float(), Yt[t, i])
            opt.zero_grad(set_to_none=True)
            scaler.scale(loss).backward()
            scaler.unscale_(opt)
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            scaler.step(opt)
            scaler.update()
        pv = np.full(Y.shape, np.nan)
        pv[va[0], va[1]] = predict(*va)
        ic = float(np.nanmean(daily_ic(pv, Yraw, vt)))
        if ic > best_ic:
            best_ic, bad = ic, 0
            best = {k: v.detach().clone() for k, v in model.state_dict().items()}
        else:
            bad += 1
            if bad >= 3:
                break
    if best is not None:
        model.load_state_dict(best)
    return model, predict, best_ic


def torch_predict(model, kind, Zt, St, ti, ii):
    import torch
    dev = Zt.device
    use_amp = dev.type == "cuda"
    ar = torch.arange(-CFG["SEQ_LEN"] + 1, 1, device=dev)
    model.eval()
    out = np.empty(len(ti), np.float32)
    with torch.no_grad():
        for k in range(0, len(ti), 8192):
            t = torch.as_tensor(ti[k:k + 8192], device=dev)
            i = torch.as_tensor(ii[k:k + 8192], device=dev)
            seq = St[(t[:, None] + ar[None, :]).clamp(min=0), i[:, None]] if kind != "mlp" else None
            with torch.autocast(device_type="cuda", dtype=torch.float16, enabled=use_amp):
                out[k:k + 8192] = model(seq, Zt[t, i]).float().cpu().numpy()
    return out


def run_ml(F: dict, h: int, cfg: dict, stages: Stages, log: Log, cb: float, cs: float) -> dict:
    """Walk-forward predictions for every model and seed at horizon h; one cached stage per fold."""
    Yraw = label(F["O"], h)
    Y = cs_rank(Yraw).astype(np.float32)
    min_t = max(260, cfg["SEQ_LEN"])
    models = (["ridge"] + (["lgbm"] if cfg["RUN_LGBM"] else []) + (["mlp", "lstm", "transformer"] if cfg["RUN_NN"] else []))
    preds = {m: np.full(Y.shape, np.nan, np.float32) for m in models}
    fold_info = []
    for fo in folds(F["dates"], h, cfg):
        def one():
            tr = rows(F["valid"], Yraw, fo["train"], min_t)
            inner = rows(F["valid"], Yraw, fo["inner"], min_t)
            va = rows(F["valid"], Yraw, fo["val"], min_t)
            te = rows(F["valid"], None, fo["test"], min_t)
            Z = standardize(F["X"], *tr)
            out, info = {}, {"year": fo["year"], "n_train": len(tr[0]), "n_test": len(te[0])}
            beta = fit_ridge(Z, Y, tr)
            out["ridge"] = (te, Z[te[0], te[1]] @ beta)
            if "lgbm" in models:
                ps = []
                for s in cfg["SEEDS"][:2]:
                    b = fit_lgbm(Z, Y, inner, va, s)
                    ps.append(b.predict(Z[te[0], te[1]], num_iteration=b.best_iteration))
                out["lgbm"] = (te, np.mean(ps, 0))
            for kind in ("mlp", "lstm", "transformer"):
                if kind not in models:
                    continue
                ps, ics = [], []
                for s in cfg["SEEDS"]:
                    _m, predict, vic = fit_torch(kind, Z, F["S"], Y, Yraw, inner, va, s, log)
                    ps.append(predict(*te))
                    ics.append(vic)
                out[kind] = (te, np.mean(ps, 0))
                info[f"{kind}_val_ic"] = [round(x, 4) for x in ics]
            return out, info
        res, info = stages(f"ml_h{h}_fold{fo['year']}", one)
        for m, (te, p) in res.items():
            preds[m][te[0], te[1]] = p
        fold_info.append(info)
        log(f"  h={h} fold {fo['year']}: train {info['n_train']:,} rows, test {info['n_test']:,}"
            + "".join(f", {k} {v}" for k, v in info.items() if k.endswith("val_ic")))
    if len(models) > 2:
        rk = [pd.DataFrame(preds[m]).rank(axis=1, pct=True).to_numpy() for m in models if m != "ridge"]
        preds["ensemble"] = np.nanmean(np.stack(rk), 0).astype(np.float32)
    return {"preds": preds, "Yraw": Yraw, "folds": fold_info}


def auc(score: np.ndarray, y: np.ndarray) -> float:
    ok = np.isfinite(score) & np.isfinite(y)
    s, t = score[ok], y[ok].astype(bool)
    if t.sum() == 0 or (~t).sum() == 0:
        return float("nan")
    r = pd.Series(s).rank().to_numpy()
    return float((r[t].sum() - t.sum() * (t.sum() + 1) / 2) / (t.sum() * (~t).sum()))


def r2(pred: np.ndarray, y: np.ndarray) -> float:
    ok = np.isfinite(pred) & np.isfinite(y)
    if ok.sum() < 100:
        return float("nan")
    return float(1 - ((y[ok] - pred[ok]) ** 2).sum() / ((y[ok] - y[ok].mean()) ** 2).sum())


def risk_targets(F: dict, h: int = 21) -> tuple[np.ndarray, np.ndarray]:
    """Forward h-session log realised volatility and a drawdown flag (close falls >10% below today's close)."""
    C = pd.DataFrame(F["C"])
    r1 = np.log(C).diff()
    rv = np.log(r1.rolling(h).std().shift(-h) * math.sqrt(252))
    dd = (C.rolling(h).min().shift(-h) / C - 1 < -0.10).astype(float).where(C.rolling(h).min().shift(-h).notna())
    return rv.to_numpy(), dd.to_numpy()


def run_risk(F: dict, cfg: dict, stages: Stages, log: Log) -> dict:
    """NEXUS Alpha v3's strongest result, rebuilt for India: LightGBM forecasts of next-month volatility and drawdown
    risk, walk-forward, judged against the plain trailing-volatility baseline."""
    lgb = ensure("lightgbm")
    rv, dd = risk_targets(F)
    names = F["names"]
    lv20 = np.log(F["X"][..., names.index("vol_20")].astype(float))
    lv60 = np.log(F["X"][..., names.index("vol_60")].astype(float))
    base_dd = F["X"][..., names.index("vol_60")].astype(float)
    base_rv = np.full(rv.shape, np.nan)               # HAR-style baseline: rv ~ a + b log vol20 + c log vol60, fitted per fold
    p_rv = np.full(rv.shape, np.nan)
    p_dd = np.full(dd.shape, np.nan)
    for fo in folds(F["dates"], 21, cfg):
        def one():
            tr = rows(F["valid"], rv, fo["inner"], 260)
            va = rows(F["valid"], rv, fo["val"], 260)
            te = rows(F["valid"], None, fo["test"], 260)
            Z = standardize(F["X"], *tr)
            prm = {"learning_rate": 0.03, "num_leaves": 31, "min_data_in_leaf": 300, "feature_fraction": 0.7, "bagging_fraction": 0.8,
                   "bagging_freq": 1, "verbose": -1, "num_threads": os.cpu_count() or 2}
            n = 1500 if cfg["MODE"] != "SMOKE" else 60
            m_rv = lgb.train({**prm, "objective": "regression"}, lgb.Dataset(Z[tr[0], tr[1]], rv[tr[0], tr[1]]), n,
                             valid_sets=[lgb.Dataset(Z[va[0], va[1]], rv[va[0], va[1]])], callbacks=[lgb.early_stopping(100, verbose=False)])
            trd = tuple(a[np.isfinite(dd[tr[0], tr[1]])] for a in tr)
            vad = tuple(a[np.isfinite(dd[va[0], va[1]])] for a in va)
            m_dd = lgb.train({**prm, "objective": "binary"}, lgb.Dataset(Z[trd[0], trd[1]], dd[trd[0], trd[1]]), n,
                             valid_sets=[lgb.Dataset(Z[vad[0], vad[1]], dd[vad[0], vad[1]])], callbacks=[lgb.early_stopping(100, verbose=False)])
            return te, m_rv.predict(Z[te[0], te[1]]), m_dd.predict(Z[te[0], te[1]])
        te, a, b = stages(f"risk_fold{fo['year']}", one)
        p_rv[te[0], te[1]], p_dd[te[0], te[1]] = a, b
        trb = rows(F["valid"], rv, fo["train"], 260)
        Xb = np.column_stack([np.ones(len(trb[0])), lv20[trb[0], trb[1]], lv60[trb[0], trb[1]]])
        okb = np.isfinite(Xb).all(1)
        coef = np.linalg.lstsq(Xb[okb], rv[trb[0], trb[1]][okb], rcond=None)[0]
        base_rv[te[0], te[1]] = coef[0] + coef[1] * lv20[te[0], te[1]] + coef[2] * lv60[te[0], te[1]]
    m = np.isfinite(p_rv)
    res = {"rv_r2_model": r2(p_rv[m], rv[m]), "rv_r2_trailing_vol": r2(base_rv[m], rv[m]),
           "dd_auc_model": auc(p_dd[m], dd[m]), "dd_auc_trailing_vol": auc(base_dd[m], dd[m]), "dd_base_rate": float(np.nanmean(dd[m]))}
    res["useful"] = bool(res["rv_r2_model"] > res["rv_r2_trailing_vol"] + 0.01 and res["dd_auc_model"] > res["dd_auc_trailing_vol"] + 0.01)
    log(f"  risk model: volatility R2 {res['rv_r2_model']:.3f} vs fitted trailing-vol baseline {res['rv_r2_trailing_vol']:.3f}; "
        f"drawdown AUC {res['dd_auc_model']:.3f} vs {res['dd_auc_trailing_vol']:.3f} (base rate {res['dd_base_rate']:.2f})")
    return {"p_rv": p_rv, "p_dd": p_dd, "metrics": res}


CNN_USED: dict = {"backbone": None}


def cnn_parts(backbone: str):
    torch = ensure("torch")
    nn = torch.nn

    class SmallCNN(nn.Module):           # TriFrame-style: 3 conv blocks on the bar chart
        def __init__(self):
            super().__init__()
            def blk(a, b):
                return nn.Sequential(nn.Conv2d(a, b, 3, padding=1), nn.BatchNorm2d(b), nn.GELU(), nn.MaxPool2d(2))
            self.f = nn.Sequential(blk(3, 32), blk(32, 64), blk(64, 128), nn.AdaptiveAvgPool2d(1), nn.Flatten())
            self.h = nn.Sequential(nn.Dropout(0.2), nn.Linear(128, 1))

        def forward(self, x):
            return self.h(self.f(x)).squeeze(-1)

    if backbone == "convnext_tiny":
        try:
            tv = ensure("torchvision")
            m = tv.models.convnext_tiny(weights=tv.models.ConvNeXt_Tiny_Weights.DEFAULT)
            m.classifier[2] = nn.Linear(m.classifier[2].in_features, 1)

            class Wrap(nn.Module):
                def __init__(self):
                    super().__init__()
                    self.m = m

                def forward(self, x):
                    return self.m(x).squeeze(-1)
            CNN_USED["backbone"] = "convnext_tiny (ImageNet weights)"
            return torch, Wrap
        except Exception as exc:           # say it loudly: the report must not claim ConvNeXt when it did not run
            CNN_USED["backbone"] = f"smallcnn (FALLBACK: convnext_tiny failed to load: {type(exc).__name__}: {str(exc)[:120]})"
            print("WARNING:", CNN_USED["backbone"], flush=True)
            return torch, SmallCNN
    CNN_USED["backbone"] = "smallcnn"
    return torch, SmallCNN


def chart_batch(torch, O, H, L, C, ti, ii, Lw: int = 60, rows_: int = 64):
    """OHLC bar charts rendered on the GPU from the last Lw sessions up to and including day t (3 px per day:
    open tick, high-low bar, close tick), scaled to the window's own range like TriFrame/v3."""
    t = ti[:, None] + torch.arange(-Lw + 1, 1, device=ti.device)[None, :]
    i = ii[:, None]
    o, h, l, c = (A[t.clamp(min=0), i] for A in (O, H, L, C))
    lo = torch.nan_to_num(l, nan=float("inf")).amin(1, keepdim=True)
    hi = torch.nan_to_num(h, nan=float("-inf")).amax(1, keepdim=True)
    sc = lambda x: ((hi - x) / (hi - lo).clamp(min=1e-9) * (rows_ - 1)).round()  # noqa: E731
    r = torch.arange(rows_, device=ti.device)[None, :, None].float()
    bar = (r >= sc(h)[:, None, :]) & (r <= sc(l)[:, None, :])
    opn = r == sc(o)[:, None, :]
    cls = r == sc(c)[:, None, :]
    img = torch.stack([opn, bar, cls], dim=-1).float().reshape(len(ti), rows_, Lw * 3)
    img = torch.nan_to_num(img)
    return img[:, None].repeat(1, 3, 1, 1)


def run_cnn(F: dict, cfg: dict, stages: Stages, log: Log, Y: np.ndarray, Yraw: np.ndarray) -> np.ndarray:
    torch, Net = cnn_parts(cfg["CV_BACKBONE"])
    dev = "cuda" if torch.cuda.is_available() else "cpu"
    preds = np.full(Y.shape, np.nan, np.float32)
    lp = lambda A: torch.tensor(np.log(np.where(A > 0, A, np.nan)), dtype=torch.float32, device=dev)  # noqa: E731
    O, H, L, C = (lp(F[k]) for k in ("O", "H", "L", "C"))
    Yt = torch.tensor(np.nan_to_num(Y), dtype=torch.float32, device=dev)
    for fo in folds(F["dates"], 21, cfg):
        def one():
            torch.manual_seed(0)
            tr = rows(F["valid"], Yraw, fo["inner"], 260)
            keep = tr[0] % cfg["CV_SUBSAMPLE"] == 0
            tr = (tr[0][keep], tr[1][keep])
            va = rows(F["valid"], Yraw, fo["val"], 260)
            vk = va[0] % cfg["CV_SUBSAMPLE"] == 0
            va = (va[0][vk], va[1][vk])
            te = rows(F["valid"], None, fo["test"], 260)
            net = Net().to(dev)
            opt = torch.optim.AdamW(net.parameters(), lr=3e-4 if cfg["CV_BACKBONE"] == "convnext_tiny" else 1e-3, weight_decay=1e-4)
            amp = dev == "cuda"
            scaler_ = torch.amp.GradScaler("cuda", enabled=amp)

            def pred(ti, ii):
                net.eval()
                out = np.empty(len(ti), np.float32)
                with torch.no_grad():
                    for k in range(0, len(ti), 1024):
                        a = torch.as_tensor(ti[k:k + 1024], device=dev)
                        b = torch.as_tensor(ii[k:k + 1024], device=dev)
                        with torch.autocast(device_type="cuda", dtype=torch.float16, enabled=amp):
                            out[k:k + 1024] = net(chart_batch(torch, O, H, L, C, a, b)).float().cpu().numpy()
                return out
            best, best_ic, bad = None, -1e9, 0
            for ep in range(cfg["CV_EPOCHS"]):
                net.train()
                perm = np.random.default_rng(ep).permutation(len(tr[0]))
                for k in range(0, len(perm), 256):
                    p_ = perm[k:k + 256]
                    a = torch.as_tensor(tr[0][p_], device=dev)
                    b = torch.as_tensor(tr[1][p_], device=dev)
                    with torch.autocast(device_type="cuda", dtype=torch.float16, enabled=amp):
                        loss = torch.nn.functional.mse_loss(net(chart_batch(torch, O, H, L, C, a, b)).float(), Yt[a, b])
                    opt.zero_grad(set_to_none=True)
                    scaler_.scale(loss).backward()
                    scaler_.step(opt)
                    scaler_.update()
                pv = np.full(Y.shape, np.nan)
                pv[va[0], va[1]] = pred(*va)
                ic = float(np.nanmean(daily_ic(pv, Yraw, np.unique(va[0]))))
                if ic > best_ic:
                    best_ic, bad, best = ic, 0, {k: v.detach().clone() for k, v in net.state_dict().items()}
                else:
                    bad += 1
                    if bad >= 2:
                        break
            if best is not None:
                net.load_state_dict(best)
            return te, pred(*te), best_ic
        te, p, vic = stages(f"cnn_fold{fo['year']}", one)
        preds[te[0], te[1]] = p
        log(f"  chart CNN ({CNN_USED['backbone'] or cfg['CV_BACKBONE'] + ' (cached fold)'}) fold {fo['year']}: validation IC {vic:+.4f}")
    return preds


# ====================================================================== 8. DESK STRATEGIES (PORTED)
# Same rules as services/api/nexus/strategies (frame/library/sim); a parity test in the repo pins them together.
class Frame:
    def __init__(self, sym, t, o, h, l, c, v, intraday):
        self.sym, self.intraday = sym, intraday
        self.t = np.asarray(t, np.int64)
        self.o, self.h, self.l, self.c = (np.asarray(a, float) for a in (o, h, l, c))
        self.v = np.asarray(v, float)
        loc = self.t + IST_OFFSET
        self.day = loc // 86400
        self.minute = (loc % 86400) // 60
        starts = np.r_[True, self.day[1:] != self.day[:-1]] if len(self.day) else np.zeros(0, bool)
        self.day_start = np.maximum.accumulate(np.where(starts, np.arange(len(self.day)), 0)) if len(self.day) else np.zeros(0, int)
        self._c = {}

    def __len__(self):
        return len(self.t)

    def ind(self, name):
        if name in self._c:
            return self._c[name]
        kind, _, a = name.partition(":")
        n = int(a) if a else 0
        c = self.c
        s = pd.Series(c)
        if kind == "sma":
            out = s.rolling(n).mean().to_numpy()
        elif kind == "ema":
            out = np.full(len(c), np.nan)
            if len(c) >= n:
                al = 2 / (n + 1)
                out[n - 1] = c[:n].mean()
                for i in range(n, len(c)):
                    out[i] = al * c[i] + (1 - al) * out[i - 1]
        elif kind in ("rsi", "atr"):
            if kind == "rsi":
                d = np.diff(c, prepend=np.nan)
                xs = [np.where(d > 0, d, 0.0), np.where(d < 0, -d, 0.0)]
                start = 1
            else:
                pc = np.roll(c, 1)
                tr = np.maximum(self.h - self.l, np.maximum(np.abs(self.h - pc), np.abs(self.l - pc)))
                tr[0] = self.h[0] - self.l[0]
                xs, start = [tr], 0
            sm = []
            for x in xs:
                o = np.full(len(c), np.nan)
                if len(c) - start >= n:
                    o[start + n - 1] = x[start:start + n].mean()
                    for i in range(start + n, len(c)):
                        o[i] = (o[i - 1] * (n - 1) + x[i]) / n
                sm.append(o)
            if kind == "rsi":
                with np.errstate(divide="ignore", invalid="ignore"):
                    out = 100 - 100 / (1 + sm[0] / sm[1])
                out[(sm[1] == 0) & np.isfinite(sm[0])] = 100.0
            else:
                out = sm[0]
        elif kind == "std":
            r = np.diff(np.log(c), prepend=np.nan)
            out = pd.Series(r).rolling(n).std().to_numpy()
            out = np.r_[np.nan, out[1:]] if len(out) else out
        elif kind == "bbw":
            out = 4 * s.rolling(n).std(ddof=0).to_numpy() / s.rolling(n).mean().to_numpy()
        elif kind in ("hhv", "llv"):
            src = pd.Series(self.h if kind == "hhv" else self.l)
            out = (src.rolling(n).max() if kind == "hhv" else src.rolling(n).min()).shift(1).to_numpy()
        elif kind == "vavg":
            out = pd.Series(self.v).rolling(n, min_periods=1).mean().shift(1).to_numpy().copy()   # pandas 3: to_numpy() can be read-only
            out[:n] = np.nan
        elif kind == "vwap":
            tp = (self.h + self.l + self.c) / 3
            vol = np.where(np.isfinite(self.v) & (self.v > 0), self.v, 1.0)
            g = pd.Series(self.day)
            out = (pd.Series(tp * vol).groupby(g).cumsum() / pd.Series(vol).groupby(g).cumsum()).to_numpy()
        elif kind == "prevclose":
            starts = np.r_[False, self.day[1:] != self.day[:-1]]
            out = pd.Series(np.where(starts, np.r_[np.nan, c[:-1]], np.nan)).ffill().to_numpy()
        elif kind == "slotmed":
            out = np.full(len(c), np.nan)
            hist = {}
            for i in range(len(c)):
                prev = hist.get(int(self.minute[i]), [])
                if len(prev) >= max(2, n // 2):
                    out[i] = float(np.median(prev[-n:]))
                if np.isfinite(self.v[i]):
                    hist.setdefault(int(self.minute[i]), []).append(float(self.v[i]))
        else:
            raise KeyError(name)
        self._c[name] = out
        return out


def _f(x):
    return x is not None and np.isfinite(x)


def _rk(c, stop, side, lo, hi):
    r = (c - stop) * side
    return _f(stop) and r > 0 and lo <= r / c <= hi


OPEN_MIN = 555


def s_breakout(fr, i, ctx):
    if i < 260:
        return None
    hh, va, s50, atr, c = fr.ind("hhv:250")[i], fr.ind("vavg:50")[i], fr.ind("sma:50")[i], fr.ind("atr:14")[i], fr.c[i]
    if not all(map(_f, (hh, s50, atr))) or atr / c > 0.05:
        return None
    vr = fr.v[i] / va if _f(va) and va > 0 and _f(fr.v[i]) else 0.0
    if c > hh and vr >= 1.5 and c > s50 and _rk(c, c - 2.5 * atr, 1, 0.01, 0.15):
        return dict(side=1, stop=c - 2.5 * atr, target=None, max_bars=40, trail=3.0, rule=None)
    return None


def s_rsi2(fr, i, ctx):
    if i < 210:
        return None
    s200, r2, atr, c = fr.ind("sma:200")[i], fr.ind("rsi:2")[i], fr.ind("atr:14")[i], fr.c[i]
    if all(map(_f, (s200, r2, atr))) and c > s200 and r2 < 10 and _rk(c, c - 3 * atr, 1, 0.01, 0.15):
        return dict(side=1, stop=c - 3 * atr, target=None, max_bars=7, trail=None, rule="sma5")
    return None


def s_pullback(fr, i, ctx):
    if i < 210:
        return None
    s50, s200, e20, r14, atr = (fr.ind(n)[i] for n in ("sma:50", "sma:200", "ema:20", "rsi:14", "atr:14"))
    c, l = fr.c[i], fr.l[i]
    if not all(map(_f, (s50, s200, e20, r14, atr))):
        return None
    above = int((fr.c[i - 5:i] > fr.ind("ema:20")[i - 5:i]).sum())
    stop = min(l, s50) - 0.5 * atr
    if c > s50 > s200 and l <= e20 <= c and 40 <= r14 <= 60 and above >= 3 and _rk(c, stop, 1, 0.01, 0.12):
        return dict(side=1, stop=stop, target=c + 2 * (c - stop), max_bars=20, trail=None, rule=None)
    return None


def s_squeeze(fr, i, ctx):
    if i < 140:
        return None
    bbw, mid, c = fr.ind("bbw:20"), fr.ind("sma:20")[i], fr.c[i]
    if not (_f(bbw[i]) and _f(mid)):
        return None
    floor = np.nanmin(bbw[i - 120:i])
    if np.nanmin(bbw[i - 5:i]) <= floor * 1.05 and c > mid + bbw[i] * mid / 2 and _rk(c, mid, 1, 0.01, 0.12):
        return dict(side=1, stop=mid, target=c + 2 * (c - mid), max_bars=20, trail=None, rule=None)
    return None


def i_orb(fr, i, ctx):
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
    if c > hi >= prev and _rk(c, mid, 1, 0.0015, 0.02):
        return dict(side=1, stop=mid, target=c + 2 * (c - mid), max_bars=None, trail=None, rule=None)
    if c < lo <= prev and _rk(c, mid, -1, 0.0015, 0.02):
        return dict(side=-1, stop=mid, target=c - 2 * (mid - c), max_bars=None, trail=None, rule=None)
    return None


def i_vwap(fr, i, ctx):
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
    if z < -2 and c > fr.o[i] and _rk(c, fr.l[i] - 0.5 * atr, 1, 0.0015, 0.02):
        return dict(side=1, stop=fr.l[i] - 0.5 * atr, target=vw[i], max_bars=12, trail=None, rule=None)
    if z > 2 and c < fr.o[i] and _rk(c, fr.h[i] + 0.5 * atr, -1, 0.0015, 0.02):
        return dict(side=-1, stop=fr.h[i] + 0.5 * atr, target=vw[i], max_bars=12, trail=None, rule=None)
    return None


def i_volspike(fr, i, ctx):
    med = fr.ind("slotmed:5")[i]
    if not _f(med) or med <= 0 or not _f(fr.v[i]):
        return None
    ratio, c, h, l = fr.v[i] / med, fr.c[i], fr.h[i], fr.l[i]
    r = c / fr.c[i - 1] - 1
    pos = (c - l) / (h - l) if h > l else 0.5
    if ratio >= 4 and r >= 0.006 and pos >= 0.75 and _rk(c, l, 1, 0.0015, 0.025):
        return dict(side=1, stop=l, target=c + 2 * (c - l), max_bars=12, trail=None, rule=None)
    if ratio >= 4 and r <= -0.006 and pos <= 0.25 and _rk(c, h, -1, 0.0015, 0.025):
        return dict(side=-1, stop=h, target=c - 2 * (h - c), max_bars=12, trail=None, rule=None)
    return None


def _gap(fr, i):
    ds = int(fr.day_start[i])
    pc = fr.ind("prevclose")[i]
    if i - ds != 2 or fr.minute[ds] != OPEN_MIN or not _f(pc):
        return None
    return ds, pc, fr.o[ds] / pc - 1


def i_gapgo(fr, i, ctx):
    g = _gap(fr, i)
    if g is None:
        return None
    ds, pc, gap = g
    c, vw = fr.c[i], fr.ind("vwap")[i]
    lo, hi = fr.l[ds:i + 1].min(), fr.h[ds:i + 1].max()
    if gap > 0.01 and c > fr.o[ds] and c > vw and _rk(c, lo, 1, 0.0015, 0.03):
        return dict(side=1, stop=lo, target=c + 2 * (c - lo), max_bars=None, trail=None, rule=None)
    if gap < -0.01 and c < fr.o[ds] and c < vw and _rk(c, hi, -1, 0.0015, 0.03):
        return dict(side=-1, stop=hi, target=c - 2 * (hi - c), max_bars=None, trail=None, rule=None)
    return None


def i_gapfade(fr, i, ctx):
    g = _gap(fr, i)
    if g is None:
        return None
    ds, pc, gap = g
    c = fr.c[i]
    lo, hi = fr.l[ds:i + 1].min(), fr.h[ds:i + 1].max()
    if gap > 0.015 and c < fr.o[ds] and c > pc and _rk(c, hi, -1, 0.0015, 0.03):
        return dict(side=-1, stop=hi, target=max(pc, c - 2 * (hi - c)), max_bars=None, trail=None, rule=None)
    if gap < -0.015 and c > fr.o[ds] and c < pc and _rk(c, lo, 1, 0.0015, 0.03):
        return dict(side=1, stop=lo, target=min(pc, c + 2 * (c - lo)), max_bars=None, trail=None, rule=None)
    return None


def i_pmmomo(fr, i, ctx):
    pc, vw, atr, c = fr.ind("prevclose")[i], fr.ind("vwap")[i], fr.ind("atr:14")[i], fr.c[i]
    if not (_f(pc) and _f(atr)):
        return None
    r = c / pc - 1
    if r > 0.01 and c > vw and _rk(c, c - 1.5 * atr, 1, 0.001, 0.02):
        return dict(side=1, stop=c - 1.5 * atr, target=None, max_bars=None, trail=None, rule=None)
    if r < -0.01 and c < vw and _rk(c, c + 1.5 * atr, -1, 0.001, 0.02):
        return dict(side=-1, stop=c + 1.5 * atr, target=None, max_bars=None, trail=None, rule=None)
    return None


SWING = {"BREAKOUT_52W": (s_breakout, 260, 0.01), "RSI2_MR": (s_rsi2, 210, 0.008), "TREND_PULLBACK": (s_pullback, 210, 0.01),
         "SQUEEZE": (s_squeeze, 140, 0.01)}
INTRA = {"ORB": (i_orb, (570, 685), 0.005), "VWAP_REV": (i_vwap, (600, 865), 0.004), "VOL_SPIKE": (i_volspike, (570, 865), 0.004),
         "GAP_GO": (i_gapgo, (565, 565), 0.005), "GAP_FADE": (i_gapfade, (565, 565), 0.005), "PM_MOMO": (i_pmmomo, (880, 880), 0.004)}
SLIP = {"delivery": 3.0, "intraday": 3.0}
STOP_EXTRA = 5.0


def _fill(px, side, opening, seg, stop_exit=False):
    bps = SLIP[seg] + (STOP_EXTRA if stop_exit else 0.0)
    return px * (1 + bps / 1e4) if (side > 0) == opening else px * (1 - bps / 1e4)


def _costs(side, qty, entry, exit_, seg):
    if side > 0:
        return fee_inr("buy", qty, entry, seg) + fee_inr("sell", qty, exit_, seg)
    return fee_inr("sell", qty, entry, seg) + fee_inr("buy", qty, exit_, seg)


def replay(fr: Frame, sid: str, fn, window, warm, risk_frac, seg: str, capital: float = 1e6, feat_fn=None) -> list[dict]:
    """Event replay with the desk's exit rules: next-bar-open entry, stop before target on the same bar, gap fills."""
    out, n = [], len(fr)
    i, traded_day = max(warm, 1), -1
    while i < n - 1:
        if window and not (window[0] <= fr.minute[i] <= window[1]):
            i += 1
            continue
        if fr.intraday and (fr.day[i] == traded_day or fr.day[i + 1] != fr.day[i]):
            i += 1
            continue
        e = fn(fr, i, {})
        if e is None or (e["side"] < 0 and not fr.intraday):
            i += 1
            continue
        side, stop, target = e["side"], e["stop"], e["target"]
        entry = _fill(fr.o[i + 1], side, True, seg)
        if (entry - stop) * side <= 0:
            i += 1
            continue
        risk_ps = abs(entry - stop)
        qty = min(math.floor(capital * risk_frac / risk_ps), math.floor(capital * (0.5 if fr.intraday else 0.25) / entry))
        if qty <= 0:
            i += 1
            continue
        traded_day = int(fr.day[i])
        held, j, hit = 0, i + 1, None
        while j < n:
            o, h, l, c = fr.o[j], fr.h[j], fr.l[j], fr.c[j]
            if j > i + 1:
                if (o - stop) * side <= 0:
                    hit = (o, "stop (gap)")
                elif target is not None and (o - target) * side >= 0:
                    hit = (o, "target (gap)")
            if hit is None:
                if (l if side > 0 else h) * side <= stop * side:
                    hit = (stop, "stop")
                elif target is not None and (h if side > 0 else l) * side >= target * side:
                    hit = (target, "target")
            if hit is None:
                if e["rule"] == "sma5" and _f(fr.ind("sma:5")[j]) and c > fr.ind("sma:5")[j]:
                    hit = (c, "rule")
                elif e["trail"] and _f(fr.ind("atr:14")[j]):
                    stop = max(stop, c - e["trail"] * fr.ind("atr:14")[j]) if side > 0 else min(stop, c + e["trail"] * fr.ind("atr:14")[j])
                held += 1
                if hit is None and e["max_bars"] and held >= e["max_bars"]:
                    hit = (c, "time")
                if hit is None and fr.intraday and (fr.minute[j] >= 910 or j + 1 >= n or fr.day[j + 1] != fr.day[j]):
                    hit = (c, "end of day")
            if hit is not None:
                break
            j += 1
        if hit is None:
            hit, j = (fr.c[n - 1], "open (marked)"), n - 1
        xp = _fill(hit[0], side, False, seg, hit[1].startswith("stop"))
        fees = _costs(side, qty, entry, xp, seg)
        net = (xp - entry) * side * qty - fees
        rec = {"sid": sid, "sym": fr.sym, "side": side, "t_sig": int(fr.t[i]), "t_in": int(fr.t[i + 1]), "t_out": int(fr.t[j]),
               "net": net, "fees": fees, "r": net / (risk_ps * qty), "bps": 1e4 * net / (entry * qty), "why": hit[1],
               "ret": net / (entry * qty), "risk_px": risk_ps / entry, "notional": entry * qty}
        if feat_fn is not None:
            rec.update(feat_fn(fr, i))
        out.append(rec)
        i = j + 1
    return out


def trade_features(fr: Frame, i: int) -> dict:
    """Signal-time features for meta-labelling (values known at the signal bar)."""
    c = fr.c[i]
    g = lambda n: fr.ind(n)[i]  # noqa: E731
    return {"m_rsi14": g("rsi:14"), "m_atr": g("atr:14") / c, "m_sma50": c / g("sma:50") - 1 if _f(g("sma:50")) else np.nan,
            "m_sma200": c / g("sma:200") - 1 if len(fr) > 200 and _f(g("sma:200")) else np.nan,
            "m_volr": fr.v[i] / g("vavg:50") if _f(g("vavg:50")) and g("vavg:50") > 0 else np.nan,
            "m_ret5": c / fr.c[max(0, i - 5)] - 1, "m_ret21": c / fr.c[max(0, i - 21)] - 1, "m_bbw": g("bbw:20"),
            "m_minute": float(fr.minute[i]) if fr.intraday else np.nan}


def trade_stats(tr: pd.DataFrame, n_tests: int, col: str = "r") -> dict:
    if not len(tr):
        return {"n": 0}
    r = tr[col].to_numpy()
    t = r.mean() / r.std(ddof=1) * math.sqrt(len(r)) if len(r) > 1 and r.std(ddof=1) > 0 else 0.0
    hurdle = norm_ppf(1 - 0.05 / (2 * max(1, n_tests)))
    out = {"n": int(len(r)), "win": float((tr["net"] > 0).mean()), "avg_r": float(r.mean()), "t": float(t), "hurdle_t": float(hurdle),
           "net_inr": float(tr["net"].sum()), "avg_bps": float(tr["bps"].mean()), "pass": bool(r.mean() > 0 and t >= hurdle and len(r) >= 30),
           "measure": "excess R over the market for the same days" if col == "xr" else "raw R (includes market drift)"}
    if col == "xr" and "r" in tr:
        out["avg_raw_r"] = float(tr["r"].mean())
    return out


def meta_label(tr: pd.DataFrame, log: Log, label: str) -> dict:
    """Walk-forward by year: learn P(trade wins) from signal-time features; compare kept vs all trades out of sample."""
    lgb = ensure("lightgbm")
    feats = [c for c in tr.columns if c.startswith("m_")] + ["side"]
    tr = tr.copy()
    tr["year"] = pd.to_datetime(tr["t_sig"], unit="s").dt.year
    tr["sid_code"] = tr["sid"].astype("category").cat.codes
    feats += ["sid_code"]
    tr["win"] = (tr["r"] > 0).astype(int)
    years = sorted(tr["year"].unique())
    oos = []
    for y in years:
        y_start = int(pd.Timestamp(f"{y}-01-01").timestamp())
        trn, tst = tr[(tr["year"] < y) & (tr["t_out"] < y_start)], tr[tr["year"] == y]     # purge: labels known before the test year
        if len(trn) < 300 or not len(tst):
            continue
        m = lgb.LGBMClassifier(n_estimators=300, learning_rate=0.03, num_leaves=15, min_child_samples=50, subsample=0.8,
                               subsample_freq=1, colsample_bytree=0.8, verbose=-1)
        m.fit(trn[feats], trn["win"])
        oos.append(tst.assign(p=m.predict_proba(tst[feats])[:, 1]))
    if not oos:
        return {"label": label, "note": "not enough trades for walk-forward meta-labelling"}
    o = pd.concat(oos)
    kept = o[o["p"] > 0.5]
    diff = kept["r"].mean() - o["r"].mean() if len(kept) else float("nan")
    res = {"label": label, "oos_trades": int(len(o)), "kept": int(len(kept)), "avg_r_all": float(o["r"].mean()),
           "avg_r_kept": float(kept["r"].mean()) if len(kept) else None, "improvement_r": float(diff),
           "net_all_inr": float(o["net"].sum()), "net_kept_inr": float(kept["net"].sum()) if len(kept) else 0.0,
           "auc_like": float(pd.Series(o["p"]).corr(o["win"], method="spearman"))}
    log(f"  meta-label {label}: OOS {len(o)} trades avg {res['avg_r_all']:+.3f}R -> kept {len(kept)} avg "
        f"{(res['avg_r_kept'] or float('nan')):+.3f}R")
    return res


# =============================================================================== 9. ALLOCATORS (RL)
def bandit_allocator(R: np.ndarray, every: int = 21, half_life: float = 250.0, warm: int = 252, seed: int = 0, cost: float = 0.0005) -> tuple[np.ndarray, np.ndarray]:
    """Thompson sampling over K return streams: weights from posterior draws of mean/variance using only past days."""
    rng = np.random.default_rng(seed)
    T, K = R.shape
    w = np.full(K, 1.0 / K)
    out, W = np.zeros(T), np.zeros((T, K))
    for t in range(T):
        if t >= warm and (t - warm) % every == 0:
            past = np.nan_to_num(R[:t])
            age = np.arange(t)[::-1]
            wt = 0.5 ** (age / half_life)
            n = wt.sum()
            mu = (wt[:, None] * past).sum(0) / n
            var = (wt[:, None] * (past - mu) ** 2).sum(0) / n
            kappa, alpha, beta = 50 + n, 3 + n / 2, 1e-4 * 2 + 0.5 * var * n
            sig2 = beta / rng.gamma(alpha, 1.0, K)
            draw = rng.normal(mu * n / kappa, np.sqrt(sig2 / kappa))
            score = np.clip(draw / np.maximum(sig2, 1e-10), 0, None)
            new = score / score.sum() if score.sum() > 0 else np.full(K, 1.0 / K)
            new = np.minimum(new, 0.4)
            new = new / new.sum()
            out[t] -= cost * np.abs(new - w).sum()
            w = new
        W[t] = w
        out[t] += float(w @ np.nan_to_num(R[t]))
    return out, W


def ppo_allocator(R: np.ndarray, state: np.ndarray, tr: tuple[int, int], va: tuple[int, int], te: tuple[int, int], cfg: dict, log: Log) -> dict:
    """PPO with a Dirichlet policy over strategy weights. Reward: log growth minus turnover cost. The policy sees only
    past returns (state at t is built from days < t). Checkpoint chosen on validation Sharpe; test is untouched."""
    torch = ensure("torch")
    nn = torch.nn
    dev = "cuda" if torch.cuda.is_available() else "cpu"
    torch.manual_seed(int(cfg.get("PPO_SEED", 0)))
    K, d = R.shape[1], state.shape[1]

    class Pol(nn.Module):
        def __init__(self):
            super().__init__()
            self.body = nn.Sequential(nn.Linear(d, 64), nn.Tanh(), nn.Linear(64, 64), nn.Tanh())
            self.conc, self.v = nn.Linear(64, K), nn.Linear(64, 1)

        def forward(self, s):
            z = self.body(s)
            return torch.nn.functional.softplus(self.conc(z)) + 0.5, self.v(z).squeeze(-1)

    pol = Pol().to(dev)
    opt = torch.optim.Adam(pol.parameters(), lr=3e-4)
    Rt, St = torch.tensor(np.nan_to_num(R), dtype=torch.float32, device=dev), torch.tensor(np.nan_to_num(state), dtype=torch.float32, device=dev)
    c = 0.0005

    def run_det(span):
        with torch.no_grad():
            conc, _ = pol(St[span[0]:span[1]])
            w = (conc / conc.sum(-1, keepdim=True)).cpu().numpy()
        r = (w * np.nan_to_num(R[span[0]:span[1]])).sum(1)
        r[1:] -= c * np.abs(np.diff(w, axis=0)).sum(1)
        return r, w

    best, best_sh, L, B = None, -1e9, 126, 16
    for it in range(cfg["PPO_ITERS"]):
        starts = np.random.default_rng(it + 1000 * int(cfg.get("PPO_SEED", 0))).integers(tr[0], max(tr[0] + 1, tr[1] - L), B)
        S, A, LP, RW, V = [], [], [], [], []
        with torch.no_grad():
            for s0 in starts:
                idx = torch.arange(int(s0), int(s0) + L, device=dev)
                conc, v = pol(St[idx])
                dist = torch.distributions.Dirichlet(conc)
                a = dist.sample().clamp(min=1e-6)
                a = a / a.sum(-1, keepdim=True)
                g = (a * Rt[idx]).sum(-1)
                turn = torch.cat([torch.zeros(1, device=dev), (a[1:] - a[:-1]).abs().sum(-1)])
                rew = torch.log1p(g.clamp(min=-0.99)) - c * turn
                S.append(St[idx]); A.append(a); LP.append(dist.log_prob(a)); RW.append(rew * 100); V.append(v)
        S, A, LP, RW, V = (torch.stack(x) for x in (S, A, LP, RW, V))
        adv = torch.zeros_like(RW)
        last = torch.zeros(B, device=dev)
        for t in reversed(range(L)):
            nv = V[:, t + 1] if t + 1 < L else torch.zeros(B, device=dev)
            delta = RW[:, t] + 0.99 * nv - V[:, t]
            last = delta + 0.99 * 0.95 * last
            adv[:, t] = last
        ret = adv + V
        S2, A2, LP2, ADV, RET = S.reshape(-1, d), A.reshape(-1, K), LP.reshape(-1), adv.reshape(-1), ret.reshape(-1)
        ADV = (ADV - ADV.mean()) / (ADV.std() + 1e-8)
        for _ in range(4):
            perm = torch.randperm(len(S2), device=dev)
            for k in range(0, len(perm), 512):
                p = perm[k:k + 512]
                conc, v = pol(S2[p])
                dist = torch.distributions.Dirichlet(conc)
                ratio = torch.exp(dist.log_prob(A2[p]) - LP2[p])
                loss = -torch.min(ratio * ADV[p], ratio.clamp(0.8, 1.2) * ADV[p]).mean() + 0.5 * ((v - RET[p]) ** 2).mean() - 0.001 * dist.entropy().mean()
                opt.zero_grad()
                loss.backward()
                torch.nn.utils.clip_grad_norm_(pol.parameters(), 0.5)
                opt.step()
        if it % 10 == 0 or it == cfg["PPO_ITERS"] - 1:
            rv, _ = run_det(va)
            sh = ann(rv)["sharpe"]
            if np.isfinite(sh) and sh > best_sh:
                best_sh, best = sh, {k: v.detach().clone() for k, v in pol.state_dict().items()}
    if best is not None:
        pol.load_state_dict(best)
    rt, wt = run_det(te)
    log(f"  PPO: best validation Sharpe {best_sh:.2f}; test Sharpe {ann(rt)['sharpe']:.2f}")
    return {"test_returns": rt, "weights": wt, "val_sharpe": best_sh, "state_dict": {k: v.cpu() for k, v in pol.state_dict().items()}}


def allocator_state(R: np.ndarray, mk_up: np.ndarray) -> np.ndarray:
    """Past-only features: 21/63-day mean and volatility of each stream (through t-1) and the market trend flag."""
    df = pd.DataFrame(np.nan_to_num(R)).shift(1)
    feats = [df.rolling(21, min_periods=5).mean() * 252, df.rolling(21, min_periods=5).std() * math.sqrt(252),
             df.rolling(63, min_periods=10).mean() * 252]
    X = np.concatenate([f.to_numpy() for f in feats] + [np.nan_to_num(pd.Series(mk_up).shift(1).to_numpy())[:, None]], axis=1)
    X = np.nan_to_num(X)
    return ((X - X.mean(0)) / np.where(X.std(0) > 0, X.std(0), 1)).astype(np.float32)


# ====================================================================================== 10. MAIN
def main() -> None:
    global CFG
    CFG = build_config()
    root, run, chash, log = setup(CFG)
    st = Stages(run, CFG["FORCE"], log)
    torch_info = "not installed"
    try:
        import torch
        torch_info = f"torch {torch.__version__}, device {'cuda: ' + torch.cuda.get_device_name(0) if torch.cuda.is_available() else 'cpu'}"
    except Exception:
        pass
    log(f"NEXUS INDIA ENGINE {ENGINE_VERSION} | mode {CFG['MODE']} | run {run} | {torch_info} | python {platform.python_version()}")
    cb, cs = cost_rates(CFG)
    log(f"Indian delivery cost per side incl. {CFG['SLIPPAGE_BPS']} bps slippage: buy {1e4 * cb:.1f} bps, sell {1e4 * cs:.1f} bps")
    vers = {}
    for mod in ("numpy", "pandas", "torch", "lightgbm", "yfinance", "torchvision"):
        try:
            vers[mod] = __import__(mod).__version__
        except Exception:
            vers[mod] = None
    manifest = {"versions": vers, "engine": ENGINE_VERSION, "config": CFG, "config_hash": chash, "started": datetime.now(timezone.utc).isoformat(),
                "python": platform.python_version(), "torch": torch_info, "costs_bps": {"buy": 1e4 * cb, "sell": 1e4 * cs}}

    D = st("data", lambda: load_data(CFG, root, log))
    D_seal = {**D, "stocks": {k: v[v.index <= pd.Timestamp(CFG["DEV_END"])] for k, v in D["stocks"].items()},
              "index": {k: v[v.index <= pd.Timestamp(CFG["DEV_END"])] for k, v in D["index"].items()},
              "glob": {k: v[v.index <= pd.Timestamp(CFG["DEV_END"])] for k, v in D["glob"].items()}}
    audit = st("audit", lambda: lookahead_audit(D_seal, log))
    F = st("features", lambda: features(panel(D_seal, CFG["DEV_END"])))
    assert F["dates"][-1] <= pd.Timestamp(CFG["DEV_END"]), "seal violated: development data beyond DEV_END"
    dates = F["dates"]
    log(f"panel: {len(dates)} sessions {dates[0].date()}..{dates[-1].date()} x {len(F['syms'])} stocks, {len(F['names'])} features")
    manifest["data"] = {"source": D["source"], "sessions": len(dates), "first": str(dates[0].date()), "last": str(dates[-1].date()),
                        "stocks": F["syms"], "split_adjustments": D["split_adjustments"], "fallen_loaded": D.get("fallen_loaded", []),
                        "universe_rule": f"top {CFG['UNIVERSE_SIZE']} by trailing 1-year median rupee volume on each date",
                        "close_hash": hashlib.sha256(np.nan_to_num(F["C"]).tobytes()).hexdigest()[:16], "lookahead_audit": audit}

    # ---------- common OOS window (first walk-forward test day .. end of dev)
    fo0 = folds(dates, max(CFG["HORIZONS"]), CFG)
    if not fo0:
        raise SystemExit("not enough history for walk-forward folds")
    t0, t1 = fo0[0]["test"][0], len(dates) - 2
    oos_dates = dates[t0:t1]
    log(f"out-of-sample evaluation window: {oos_dates[0].date()}..{oos_dates[-1].date()} ({len(oos_dates)} sessions)")
    trials: list[dict] = []
    streams: dict[str, np.ndarray] = {}

    def tranched(scores, every, top_k, mult=1.0, **sim):
        return tranched_sim(scores, F, t0, t1, every, top_k, cb, cs, mult, CFG["TRANCHES"], **sim)

    def add(name, family, scores, every, h, extra=None, **sim):
        res = {}
        for m in CFG["COST_MULTS"]:
            res[m] = tranched(scores, every, CFG["TOP_K"], m, **sim)
        r1, turn = res[1.0]
        trials.append({"name": name, "family": family, "horizon": h, "rebalance": every, "returns": r1,
                       "returns_2x": res.get(2.0, res[1.0])[0], "returns_3x": res.get(3.0, res[1.0])[0], "turnover": turn, **(extra or {})})
        streams[name] = r1

    uni = F["valid"]                                   # point-in-time universe with one year of history
    ew_scores = np.where(uni, 0.0, np.nan)
    ew = {h: tranched(ew_scores, h, 10 ** 6)[0] for h in sorted(set(CFG["HORIZONS"] + [21]))}

    # ---------- rule strategies
    fct = F["factor"]
    sec_rank = pd.DataFrame(fct["sector_mom_126"]).rank(axis=1, pct=True).to_numpy()
    rules = {"MOM_12_1": fct["mom_12_1"], "RESID_MOM": fct["resid_mom"], "LOW_VOL": -fct["vol_60"], "REVERSAL_5D": -fct["ret_5"],
             "HIGH_52W": fct["dist_hi"],
             "TREND_MOM": np.where(np.nan_to_num(F["mkt_up"])[:, None] > 0.5, fct["mom_12_1"], np.nan),
             "SECTOR_ROT": np.where(np.nan_to_num(F["mkt_up"])[:, None] > 0.5, sec_rank + 0.5 * pd.DataFrame(fct["ret_63"]).rank(axis=1, pct=True).to_numpy(), np.nan)}
    rules = {k: np.where(uni, v, np.nan) for k, v in rules.items()}
    for nm, sc in rules.items():
        for h in (21,) if nm != "REVERSAL_5D" else (5,):
            add(f"RULE_{nm}_h{h}", "rule", sc, h, h)
    log(f"rule strategies: {len(rules)} evaluated")
    rnd = np.random.default_rng(0).random(F["C"].shape)
    add("CONTROL_RANDOM_h21", "control", np.where(uni, rnd, np.nan), 21, 21)     # must trail equal weight by ~its costs

    # ---------- machine learning (walk-forward)
    ml_info, surv_diag, ml_preds = {}, {}, {}
    for h in CFG["HORIZONS"]:
        out = run_ml(F, h, CFG, st, log, cb, cs)
        ml_info[h] = out["folds"]
        ml_preds[h] = out["preds"]
        for m, p in out["preds"].items():
            ic = daily_ic(p, out["Yraw"], np.arange(t0, t1))
            add(f"ML_{m.upper()}_h{h}", "ml", p, h, h, {"ic_mean": float(np.nanmean(ic)), "ic_t": nw_t(ic, lags=h)})
            log(f"  ML {m} h={h}: OOS IC {np.nanmean(ic):+.4f} (NW t with {h} lags {nw_t(ic, lags=h):+.2f}), Sharpe {ann(streams[f'ML_{m.upper()}_h{h}'])['sharpe']:.2f}")
        if "ensemble" in out["preds"] and D.get("fallen_loaded"):
            surv = np.array([s_ in UNIVERSE for s_ in F["syms"]])
            p_s, y_s = out["preds"]["ensemble"].copy(), out["Yraw"].copy()
            p_s[:, ~surv] = np.nan
            ic_s = float(np.nanmean(daily_ic(p_s, y_s, np.arange(t0, t1))))
            ic_a = float(np.nanmean(daily_ic(out["preds"]["ensemble"], out["Yraw"], np.arange(t0, t1))))
            surv_diag[h] = {"ic_survivors_only": ic_s, "ic_point_in_time_universe": ic_a}
            log(f"  survivorship check h={h}: ensemble IC on today's large caps only {ic_s:+.4f} vs point-in-time universe {ic_a:+.4f}")

    # ---------- risk model (volatility / drawdown) and low-turnover, risk-aware versions of the ensemble
    risk = None
    if CFG["RUN_RISK"]:
        risk = st("risk_model", lambda: run_risk(F, CFG, st, log))
    h_main = 21 if 21 in CFG["HORIZONS"] else CFG["HORIZONS"][0]
    ens = ml_preds.get(h_main, {}).get("ensemble")
    if CFG["RUN_CV"] and h_main == 21:
        Yr21 = label(F["O"], 21)
        cnn = st("cnn_preds", lambda: run_cnn(F, CFG, st, log, cs_rank(Yr21).astype(np.float32), Yr21))
        ic = daily_ic(cnn, Yr21, np.arange(t0, t1))
        add("ML_CNN_CHART_h21", "ml", cnn, 21, 21, {"ic_mean": float(np.nanmean(ic)), "ic_t": nw_t(ic, lags=21)})
        log(f"  ML chart CNN h=21: OOS IC {np.nanmean(ic):+.4f} (NW t {nw_t(ic, lags=21):+.2f})")
        if ens is not None:
            both = np.nanmean(np.stack([pd.DataFrame(ens).rank(axis=1, pct=True).to_numpy(), pd.DataFrame(cnn).rank(axis=1, pct=True).to_numpy()]), 0)
            ic2 = daily_ic(both, Yr21, np.arange(t0, t1))
            add("ML_ENSEMBLE_PLUS_CHART_h21", "ml", both, 21, 21, {"ic_mean": float(np.nanmean(ic2)), "ic_t": nw_t(ic2, lags=21)})
            log(f"  does the chart add to the numbers? ensemble IC {np.nanmean(daily_ic(ens, Yr21, np.arange(t0, t1))):+.4f} -> with chart {np.nanmean(ic2):+.4f}")
    if ens is not None:
        add(f"ML_ENSEMBLE_h{h_main}_BUF", "ml_lowturn", ens, h_main, h_main, buffer=CFG["BUFFER"])
        if risk is not None:
            ivol = 1 / np.exp(risk["p_rv"])
            mdd = pd.Series(np.nanmean(np.where(uni, risk["p_dd"], np.nan), axis=1))
            hot = (mdd > mdd.rolling(252, min_periods=126).quantile(0.8).shift(1)).to_numpy()      # past-only threshold
            expo = np.where(hot, 0.5, 1.0)
            add(f"ML_ENSEMBLE_h{h_main}_BUF_IVOL", "ml_lowturn", ens, h_main, h_main, buffer=CFG["BUFFER"], wvec=ivol)
            add(f"ML_ENSEMBLE_h{h_main}_BUF_IVOL_DDGUARD", "ml_lowturn", ens, h_main, h_main, buffer=CFG["BUFFER"], wvec=ivol, expo=expo)
        for nm in [t_["name"] for t_ in trials if t_["family"] == "ml_lowturn"]:
            tr_ = next(t_ for t_ in trials if t_["name"] == nm)
            log(f"  {nm}: Sharpe {ann(tr_['returns'])['sharpe']:.2f}, turnover {tr_['turnover']:.1f}x/yr")

    # ---------- desk strategies over 20 years (same code as the terminal) + meta-labelling
    events = {}
    if CFG["RUN_EVENTS"]:
        def ev():
            frames = []
            for j, s in enumerate(F["syms"]):
                ok = np.isfinite(F["C"][:, j])
                if ok.sum() < 300:
                    continue
                tt = ((dates[ok] - pd.Timestamp("1970-01-01")) // pd.Timedelta(seconds=1)).to_numpy().astype(np.int64)
                frames.append(Frame(s, tt, D_seal["stocks"][s]["open"].reindex(dates[ok]).to_numpy(), D_seal["stocks"][s]["high"].reindex(dates[ok]).to_numpy(),
                                    D_seal["stocks"][s]["low"].reindex(dates[ok]).to_numpy(), F["C"][ok, j], D_seal["stocks"][s]["volume"].reindex(dates[ok]).to_numpy(), False))
            allt = []
            for fr in frames:
                for sid, (fn, warm, rf) in SWING.items():
                    allt += replay(fr, sid, fn, None, warm, rf, "delivery", feat_fn=trade_features)
            return pd.DataFrame(allt)
        tr = st("desk_swing_trades", ev)
        n_tests = len(SWING) + len(INTRA) + 7
        if len(tr):
            # Long-only trades earn the market's drift. Judge them on the return ABOVE an equal-weight index of the
            # universe over the same entry->exit days (a placebo run on drift-only data showed raw R passing on beta).
            cc = np.nanmean(F["C"][1:] / F["C"][:-1] - 1, axis=1)
            level = pd.Series(np.r_[1.0, np.cumprod(1 + np.nan_to_num(cc))], index=dates)
            d_in = pd.to_datetime(tr["t_in"], unit="s").dt.normalize()
            tr["exit_date"] = pd.to_datetime(tr["t_out"], unit="s").dt.normalize()
            li = level.reindex(d_in, method="ffill").to_numpy()
            lo = level.reindex(tr["exit_date"], method="ffill").to_numpy()
            tr["mkt"] = lo / li - 1
            sym_col = {s_: j for j, s_ in enumerate(F["syms"])}
            sig_day = pd.to_datetime(tr["t_sig"], unit="s").dt.normalize()
            pos = np.clip(dates.searchsorted(sig_day), 0, len(dates) - 1)
            tr = tr[[bool(F["in_uni"][p_, sym_col[s_]]) for p_, s_ in zip(pos, tr["sym"])]].copy()
            tr["xr"] = (tr["ret"] - tr["side"] * tr["mkt"]) / tr["risk_px"]
            tr["xnet"] = tr["net"] - tr["side"] * tr["mkt"] * tr["notional"]
            for sid, g in tr.groupby("sid"):
                g_oos = g[g["exit_date"] >= oos_dates[0]]
                events[sid] = {"all_years": trade_stats(g, n_tests, "xr"), "oos": trade_stats(g_oos, n_tests, "xr"),
                               "by_year": {int(y): trade_stats(x, n_tests, "xr") for y, x in g.groupby(g["exit_date"].dt.year)}}
                per = lambda col: g_oos.groupby("exit_date")[col].sum().reindex(oos_dates).fillna(0).to_numpy() / 1e6  # noqa: E731
                xdaily, fees_d = per("xnet"), per("fees")
                trials.append({"name": f"DESK_{sid}", "family": "desk", "horizon": None, "rebalance": None, "returns": xdaily,
                               "returns_2x": xdaily - fees_d, "returns_3x": xdaily - 2 * fees_d, "turnover": None})
                streams[f"DESK_{sid}"] = per("net")            # the allocator works with what the book actually earned
                s = events[sid]["all_years"]
                log(f"  desk {sid}: {s['n']} trades, win {100 * s.get('win', 0):.0f}%, excess {s.get('avg_r', 0):+.3f}R (raw {s.get('avg_raw_r', 0):+.3f}R), "
                    f"t {s.get('t', 0):+.2f} vs hurdle {s.get('hurdle_t', 0):.2f}")
            events["_meta_label"] = meta_label(tr, log, "swing")

    # ---------- intraday desk strategies (needs the Dhan 5-minute export)
    intraday = {}
    idir = D.get("intraday_dir")
    if CFG["RUN_INTRADAY"] and idir is not None and Path(idir).exists() and any(Path(idir).glob("*.parquet")):
        def iev():
            allt = []
            for p in sorted(Path(idir).glob("*.parquet")):
                if p.stem in ("NIFTY", "BANKNIFTY"):
                    continue
                df = pd.read_parquet(p)
                df = df[pd.to_datetime(df["ts"], unit="s") <= pd.Timestamp(CFG["DEV_END"]) + pd.Timedelta(hours=23)]
                df = df[((df["ts"] + IST_OFFSET) % 86400 // 60).between(555, 929)]
                if len(df) < 5000:
                    continue
                fac = D["stocks"].get(p.stem.replace("M_M", "M&M"), pd.DataFrame()).get("factor")
                if fac is not None:                      # Dhan intraday is unadjusted: apply the same daily factor
                    day = pd.to_datetime((df["ts"] + IST_OFFSET) // 86400 * 86400, unit="s")
                    fx = fac.reindex(day, method="ffill").to_numpy()
                    if np.isfinite(fx).mean() < 0.9:
                        continue
                    df = df.assign(**{c: df[c].to_numpy() * fx for c in ("open", "high", "low", "close")}, volume=df["volume"].to_numpy() / fx)
                    df = df[np.isfinite(fx)]
                lr = np.log(df["close"]).diff()
                tick = (lr.abs() > 0.08) & (lr.shift(-1).abs() > 0.08) & (np.sign(lr) != np.sign(lr.shift(-1)))
                df = df[~tick.to_numpy()]                # one-bar spike that reverses: a bad print, not a trade
                fr = Frame(p.stem, df["ts"], df["open"], df["high"], df["low"], df["close"], df["volume"], True)
                for sid, (fn, win, rf) in INTRA.items():
                    allt += replay(fr, sid, fn, win, 30, rf, "intraday", feat_fn=trade_features)
            return pd.DataFrame(allt)
        itr = st("desk_intraday_trades", iev)
        if len(itr):
            for sid, g in itr.groupby("sid"):
                intraday[sid] = {"stats": trade_stats(g, len(SWING) + len(INTRA) + 7),
                                 "by_year": {int(y): trade_stats(x, 1) for y, x in g.groupby(pd.to_datetime(g["t_out"], unit="s").dt.year)}}
                s = intraday[sid]["stats"]
                log(f"  intraday {sid}: {s['n']} trades, win {100 * s.get('win', 0):.0f}%, avg {s.get('avg_r', 0):+.3f}R, t {s.get('t', 0):+.2f}")
                ed = pd.to_datetime(g["t_out"] + IST_OFFSET, unit="s").dt.normalize()
                net_d = g.groupby(ed)["net"].sum().reindex(oos_dates).fillna(0).to_numpy() / 1e6
                fee_d = g.groupby(ed)["fees"].sum().reindex(oos_dates).fillna(0).to_numpy() / 1e6
                ef = int(np.searchsorted(oos_dates, ed.min()))
                trials.append({"name": f"INTRADAY_{sid}", "family": "intraday", "horizon": None, "rebalance": None, "returns": net_d,
                               "returns_2x": net_d - fee_d, "returns_3x": net_d - 2 * fee_d, "turnover": None, "eval_from": ef})
                streams[f"INTRADAY_{sid}"] = net_d
            intraday["_meta_label"] = meta_label(itr, log, "intraday")
    else:
        log("intraday: skipped (no 5-minute export on Drive; run tools/alpha_x/export_india_data.py)")

    # ---------- allocators across strategies (reinforcement learning)
    alloc = {}
    keys = [k for k in streams if not k.startswith("ML_RIDGE") and not k.startswith("CONTROL_")]
    R = np.column_stack([streams[k] for k in keys])
    br, bw = bandit_allocator(R)
    trials.append({"name": "ALLOC_BANDIT", "family": "allocator", "horizon": None, "rebalance": 21, "returns": br, "returns_2x": br, "returns_3x": br, "turnover": None})
    streams["ALLOC_BANDIT"] = br
    ew_streams = np.nanmean(np.nan_to_num(R), axis=1)
    alloc["bandit"] = {"streams": keys, "final_weights": {k: round(float(x), 4) for k, x in zip(keys, bw[-1])}, **ann(br)}
    log(f"  bandit allocator: Sharpe {alloc['bandit']['sharpe']:.2f} vs equal-weight-of-strategies {ann(ew_streams)['sharpe']:.2f}")
    if CFG["RUN_PPO"]:
        T = len(oos_dates)
        a, b = int(T * 0.55), int(T * 0.72)
        state = allocator_state(R, F["mkt_up"][t0:t1])
        runs_ = [st(f"ppo_seed{sd}", lambda sd=sd: ppo_allocator(R, state, (63, a), (a, b), (b, T), {**CFG, "PPO_SEED": sd}, log))
                 for sd in CFG["PPO_SEEDS"]]
        wavg = np.mean([r_["weights"] for r_ in runs_], 0)          # the deployable policy: average of the seeds
        rr = (wavg * np.nan_to_num(R[b:])).sum(1)
        rr[1:] -= 0.0005 * np.abs(np.diff(wavg, axis=0)).sum(1)
        ppo = {"test_returns": rr, "val_sharpe": float(np.mean([r_["val_sharpe"] for r_ in runs_])), "state_dict": runs_[0]["state_dict"],
               "seed_test_sharpes": [ann(r_["test_returns"])["sharpe"] for r_ in runs_]}
        pr = ew_streams.copy()
        pr[b:] = ppo["test_returns"]
        trials.append({"name": "ALLOC_PPO", "family": "allocator", "horizon": None, "rebalance": 1, "returns": pr, "returns_2x": pr,
                       "returns_3x": pr, "turnover": None, "eval_from": b})
        ewt = ew_streams[b:]
        diff = boot_sharpe_diff(ppo["test_returns"], ewt)
        alloc["ppo"] = {"test_window": [str(oos_dates[b].date()), str(oos_dates[-1].date())], "val_sharpe": ppo["val_sharpe"],
                        "test": ann(ppo["test_returns"]), "ew_test": ann(ewt), "sharpe_diff_vs_ew": diff,
                        "bandit_test": ann(br[b:]), "seed_test_sharpes": ppo["seed_test_sharpes"],
                        "mean_weights": dict(zip(keys, np.round(wavg.mean(0), 4).tolist()))}
        log(f"  PPO vs equal weight on the test window: Sharpe diff {diff[0]:+.2f} [95% CI {diff[1]:+.2f}, {diff[2]:+.2f}]")
        import torch
        torch.save(ppo["state_dict"], run / "models" / "ppo_allocator.pt")

    # ---------- statistics and pre-registered gates
    ledger_path = root / "engine_runs" / "trials_ledger.csv"
    prior = pd.read_csv(ledger_path) if ledger_path.exists() else pd.DataFrame(columns=["run", "name"])
    prior = prior[prior["run"] != chash]
    n_trials = len(prior) + len(trials)
    bench = ew[21]
    def bench_of(fam):                      # fully invested books vs equal weight; desk/intraday streams vs cash (desk is market-adjusted); allocators vs equal weight of strategies
        return {"desk": np.zeros_like(bench), "intraday": np.zeros_like(bench), "allocator": ew_streams}.get(fam, bench)
    BENCH_NAME = {"desk": "market-adjusted trades", "intraday": "cash (intraday is flat overnight)", "allocator": "equal weight of strategies"}
    rows_, exs, exs_full = [], [], []
    for tr_ in trials:
        ef = int(tr_.get("eval_from", 0))           # PPO and intraday have shorter windows: judge them only where they exist
        r = tr_["returns"][ef:]
        bm = bench_of(tr_["family"])[ef:ef + len(r)]
        ex = r - bm
        exs.append(ex)
        exs_full.append(np.r_[np.full(ef, np.nan), ex])
        tt = nw_t(ex)
        yrs = pd.Series(ex, index=oos_dates[ef:ef + len(ex)]).groupby(lambda d: d.year).mean() * 252
        yrs = yrs[pd.Series(ex, index=oos_dates[ef:ef + len(ex)]).groupby(lambda d: d.year).size() >= 60]
        ex_best = float(yrs.drop(yrs.idxmax()).mean()) if len(yrs) > 2 else float("nan")
        sr = float(np.mean(ex) / np.std(ex, ddof=1)) if np.std(ex) > 0 else 0.0
        z = (ex - ex.mean()) / (ex.std(ddof=1) or 1)
        g3, g4 = float((z ** 3).mean()), float((z ** 4).mean())
        mintrl = (1 + (1 - g3 * sr + (g4 - 1) / 4 * sr * sr) * (1.645 / sr) ** 2) / 252 if sr > 0 else float("inf")
        rows_.append({"pos_years": float((yrs > 0).mean()) if len(yrs) else float("nan"), "n_years": int(len(yrs)),
                      "excess_ex_best_year": ex_best, "min_track_record_years": float(mintrl),**{k: v for k, v in tr_.items() if not k.startswith("returns")}, **ann(r), "excess_ann": float(np.mean(ex) * 252),
                      "t_nw": tt, "p": 2 * (1 - norm_cdf(abs(tt))) if np.isfinite(tt) else 1.0, "eval_start": str(oos_dates[ef].date()),
                      "sharpe_2x": ann(tr_["returns_2x"][ef:])["sharpe"], "sharpe_3x": ann(tr_["returns_3x"][ef:])["sharpe"],
                      "excess_2x": float(np.mean(tr_["returns_2x"][ef:] - bm) * 252), "ew_max_dd": ann(bench[ef:ef + len(r)])["max_dd"],
                      "benchmark": BENCH_NAME.get(tr_["family"], "equal weight stocks")})
    tab = pd.DataFrame(rows_)
    sr_pp = np.array([np.mean(x) / np.std(x, ddof=1) if np.std(x) > 0 else 0.0 for x in exs])
    var_sr = float(np.var(sr_pp, ddof=1)) if len(sr_pp) > 1 else 0.0
    prior_p = pd.to_numeric(prior["p"], errors="coerce").fillna(1.0).to_numpy() if "p" in prior else np.ones(len(prior))
    tab["p_bhy"] = bhy(np.r_[tab["p"].fillna(1.0).to_numpy(), prior_p])[: len(tab)]       # BHY across every trial ever run
    tab["dsr"] = [dsr(x, n_trials, var_sr) for x in exs]
    M = np.column_stack(exs_full)
    family_pbo = {fam: pbo(M[:, (tab["family"] == fam).to_numpy()]) for fam in tab["family"].unique() if (tab["family"] == fam).sum() >= 2}
    tab["pbo_family"] = tab["family"].map(family_pbo)
    ew_dd = ann(bench)["max_dd"]
    tab["gate_bhy"] = tab["p_bhy"] < CFG["GATE_BHY_P"]
    tab["gate_dsr"] = tab["dsr"] >= CFG["GATE_DSR"]
    tab["gate_pbo"] = tab["pbo_family"].isna() | (tab["pbo_family"] <= CFG["GATE_PBO"])       # NaN: one pre-declared member, nothing selected
    tab["gate_costs"] = tab["excess_2x"] > 0
    tab["gate_dd"] = tab["max_dd"] >= tab["ew_max_dd"] - CFG["GATE_MAXDD_PP"] / 100
    tab["gate_sign"] = tab["excess_ann"] > 0
    tab["gate_stability"] = (tab["pos_years"] >= CFG["GATE_POS_YEARS"]) & (tab["excess_ex_best_year"] > 0)   # ... and survive without its best year
    gates = ["gate_sign", "gate_bhy", "gate_dsr", "gate_pbo", "gate_costs", "gate_dd", "gate_stability"]
    tab["champion"] = tab[gates].all(axis=1) & (tab["family"] != "control")
    tab = tab.sort_values("excess_ann", ascending=False)
    tab.to_csv(run / "trials.csv", index=False)
    cur = pd.DataFrame({"run": chash, "name": tab["name"].to_numpy(), "p": tab["p"].to_numpy(), "date": datetime.now(timezone.utc).date().isoformat()})
    pd.concat([prior, cur]).to_csv(ledger_path, index=False)
    champs = tab[tab["champion"]]
    log(f"trials this run {len(trials)}, cumulative {n_trials}; family PBO {({k: round(v, 2) for k, v in family_pbo.items()})}")
    log(f"champions: {list(champs['name']) or 'NONE - no strategy cleared every gate (a valid, common result)'}")

    # ---------- final models: every component an ML champion needs, retrained on all development data
    artifacts = []
    need: dict[int, set] = {}
    risk_needed = False
    for _, row in champs.iterrows():
        if row["family"] not in ("ml", "ml_lowturn") or "CNN" in row["name"]:
            continue
        h = int(row["horizon"])
        base = row["name"].split(f"_h{h}")[0]
        need.setdefault(h, set()).update([k for k in ("lgbm", "mlp", "lstm", "transformer")
                                          if (CFG["RUN_LGBM"] if k == "lgbm" else CFG["RUN_NN"])] if "ENSEMBLE" in base else [base.split("_")[1].lower()])
        risk_needed |= "IVOL" in row["name"] or "DDGUARD" in row["name"]
    for h, kinds in need.items():
        Yraw = label(F["O"], h)
        Y = cs_rank(Yraw).astype(np.float32)
        end_ = len(dates) - h - 2
        val_start = int(np.searchsorted(dates, dates[end_] - pd.DateOffset(years=2)))
        inner = rows(F["valid"], Yraw, (0, val_start - h - 1 - CFG["EMBARGO"]), max(260, CFG["SEQ_LEN"]))
        va = rows(F["valid"], Yraw, (val_start, end_), max(260, CFG["SEQ_LEN"]))
        mu, sd = scaler(F["X"], *rows(F["valid"], Yraw, (0, end_), 260))
        Z = apply_scaler(F["X"], mu, sd)
        for kind in sorted(kinds):
            name = f"COMPONENT_{kind.upper()}_h{h}"
            if kind == "ridge":
                path = run / "models" / f"{name}.npy"
                np.save(path, fit_ridge(Z, Y, rows(F["valid"], Yraw, (0, end_), 260)))
            elif kind == "lgbm":
                b = fit_lgbm(Z, Y, inner, va, 0)
                path = run / "models" / f"{name}.txt"
                b.save_model(str(path))
            elif kind in ("mlp", "lstm", "transformer"):
                model, _p, _ic = fit_torch(kind, Z, F["S"], Y, Yraw, inner, va, 0, log)
                import torch
                path = run / "models" / f"{name}.pt"
                torch.save(model.state_dict(), path)
            else:
                continue
            artifacts.append({"name": name, "kind": kind, "horizon": h, "path": str(path), "features": F["names"], "seq_features": SEQ_FEATS,
                              "seq_len": CFG["SEQ_LEN"], "mu": mu.tolist(), "sd": sd.tolist()})
            log(f"  final {name} trained on all development data")

    # ---------- risk model for the terminal (kept only if it beats trailing volatility out of sample)
    if risk is not None and (risk["metrics"]["useful"] or risk_needed):
        lgb = ensure("lightgbm")
        rv, dd = risk_targets(F)
        end = len(dates) - 23
        tr = rows(F["valid"], rv, (0, end), 260)
        mu, sd = scaler(F["X"], *tr)
        Z = apply_scaler(F["X"], mu, sd)
        prm = {"learning_rate": 0.03, "num_leaves": 31, "min_data_in_leaf": 300, "feature_fraction": 0.7, "bagging_fraction": 0.8,
               "bagging_freq": 1, "verbose": -1}
        n_rv = lgb.train({**prm, "objective": "regression"}, lgb.Dataset(Z[tr[0], tr[1]], rv[tr[0], tr[1]]), 400)
        k = np.isfinite(dd[tr[0], tr[1]])
        n_dd = lgb.train({**prm, "objective": "binary"}, lgb.Dataset(Z[tr[0][k], tr[1][k]], dd[tr[0][k], tr[1][k]]), 400)
        n_rv.save_model(str(run / "models" / "RISK_VOL21.txt"))
        n_dd.save_model(str(run / "models" / "RISK_DD21.txt"))
        artifacts.append({"name": "RISK_MODEL", "kind": "lgbm_risk", "paths": [str(run / "models" / "RISK_VOL21.txt"), str(run / "models" / "RISK_DD21.txt")],
                          "features": F["names"], "mu": mu.tolist(), "sd": sd.tolist(), "metrics": risk["metrics"],
                          "use": "position sizing (1/forecast vol) and exposure guard (drawdown probability); not a return forecast"})

    # ---------- what the history says about each live desk strategy (the owner applies it in the terminal)
    recs = {}
    for sid, ev_ in events.items():
        if sid.startswith("_"):
            continue
        o = ev_.get("oos", {})
        recs[sid] = {"action": "SUSPEND" if o.get("n", 0) >= 100 and o.get("t", 0) <= -2 else ("CANDIDATE" if o.get("pass") else "KEEP_TESTING"),
                     "evidence": f"{o.get('n', 0)} trades out of sample, excess {o.get('avg_r', 0):+.3f}R above the market, t {o.get('t', 0):+.2f}"}
    for sid, ev_ in intraday.items():
        if sid.startswith("_"):
            continue
        o = ev_.get("stats", {})
        recs[sid] = {"action": "SUSPEND" if o.get("n", 0) >= 100 and o.get("t", 0) <= -2 else ("CANDIDATE" if o.get("pass") else "KEEP_TESTING"),
                     "evidence": f"{o.get('n', 0)} trades, {o.get('avg_r', 0):+.3f}R after costs, t {o.get('t', 0):+.2f}"}
    log(f"desk recommendations: {({k: v['action'] for k, v in recs.items()})}")

    # ---------- figures, registry, report
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        top = list(tab["name"][:8])
        fig, ax = plt.subplots(figsize=(12, 6))
        for nm in top:
            ax.plot(oos_dates, np.cumprod(1 + streams[nm]), lw=1.2, label=nm)
        ax.plot(oos_dates, np.cumprod(1 + bench), "k--", lw=1.5, label="Equal weight (same universe)")
        ax.set_yscale("log")
        ax.set_title("Out-of-sample equity, net of Indian costs (walk-forward)")
        ax.legend(fontsize=8)
        fig.tight_layout()
        fig.savefig(run / "figures" / "equity_oos.png", dpi=130)
        plt.close(fig)
    except Exception as exc:
        log(f"figure failed: {exc}")

    registry = {"engine_version": ENGINE_VERSION, "run": run.name, "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "config_hash": chash, "mode": CFG["MODE"], "data": manifest["data"], "costs_bps": manifest["costs_bps"],
                "oos_window": [str(oos_dates[0].date()), str(oos_dates[-1].date())], "benchmark": {"equal_weight": ann(bench)},
                "gates": {"bhy_p": CFG["GATE_BHY_P"], "dsr": CFG["GATE_DSR"], "pbo": CFG["GATE_PBO"], "max_dd_pp": CFG["GATE_MAXDD_PP"],
                          "positive_at_2x_costs": True}, "n_trials_cumulative": n_trials,
                "champions": [{k: (None if isinstance(v, float) and not np.isfinite(v) else v) for k, v in r.items()}
                              for r in champs.drop(columns=[c for c in champs.columns if c.startswith("gate_")]).to_dict("records")],
                "artifacts": artifacts, "desk_strategies_20y": events, "intraday": intraday, "allocators": alloc, "survivorship_check": surv_diag,
                "risk_model": risk["metrics"] if risk is not None else None, "desk_recommendations": recs,
                "chart_cnn_backbone": CNN_USED["backbone"],
                "holdout": {"opened": False, "window": [CFG["HOLDOUT_START"], CFG["HOLDOUT_END"]]},
                "promotion": "manual: review the report, then enable in the terminal yourself. Nothing is traded automatically."}
    (run / "registry.json").write_text(json.dumps(registry, indent=1, default=lambda o: o.tolist() if hasattr(o, "tolist") else str(o)), encoding="utf-8")

    show = ["name", "family", "benchmark", "pos_years", "min_track_record_years", "horizon", "cagr", "sharpe", "max_dd", "excess_ann", "t_nw", "p_bhy", "dsr", "pbo_family", "sharpe_2x", "turnover", "champion"]
    md = [f"# NEXUS India engine report ({CFG['MODE']}, {run.name})", "",
          f"Data: {manifest['data']['source']}; {manifest['data']['sessions']} sessions {manifest['data']['first']}..{manifest['data']['last']}; "
          f"{len(F['syms'])} candidate stocks ({len(D.get('fallen_loaded', []))} later-fallen large caps added); tradable universe on each date = "
          f"top {CFG['UNIVERSE_SIZE']} by trailing rupee volume; split fixes {D['split_adjustments']}. Lookahead audit: {'PASS' if audit['static'] and audit['sequence'] else 'FAIL'}.",
          f"Survivorship check (IC on today's large caps only vs point-in-time universe): {json.dumps(surv_diag)}",
          f"Out-of-sample window (walk-forward): {oos_dates[0].date()}..{oos_dates[-1].date()}. Costs per side: buy {1e4 * cb:.1f} bps, sell {1e4 * cs:.1f} bps.",
          f"Benchmark equal weight (same universe): CAGR {100 * ann(bench)['cagr']:.1f}%, Sharpe {ann(bench)['sharpe']:.2f}, max drawdown {100 * ann(bench)['max_dd']:.1f}%.",
          f"Trials this run {len(trials)}; cumulative across runs {n_trials} (all enter the haircut and the Deflated Sharpe Ratio).", "",
          "## All strategies and models (sorted by excess return over equal weight)", "",
          tab[show].to_markdown(index=False, floatfmt=".3f") if hasattr(tab, "to_markdown") and _has_tabulate() else tab[show].to_string(index=False), "",
          "## Champions", "", ("\n".join(f"* {n}" for n in champs["name"]) or "None. No strategy cleared every gate. Keep paper-testing in the terminal; do not trade."), "",
          "## Desk strategies over the development years (same code as the terminal)", "", json.dumps(events, indent=1, default=str)[:20000], "",
          "## Intraday desk strategies", "", json.dumps(intraday, indent=1, default=str)[:20000], "",
          f"## Chart CNN backbone actually used: {CNN_USED['backbone']}", "",
          "## Allocators (reinforcement learning)", "", json.dumps(alloc, indent=1, default=str), "",
          "## Risk model (volatility and drawdown, from NEXUS Alpha v3)", "", json.dumps(risk["metrics"] if risk is not None else None, indent=1, default=str), "",
          "## Recommendations for the live desk (apply in the terminal: Research Lab > Models)", "", json.dumps(recs, indent=1), "",
          "## Caveats", "", "* Survivorship-biased universe (today's large caps); absolute returns are flattering - judge excess over equal weight.",
          "* Walk-forward out-of-sample, but the period was chosen by us and the rule strategies are published ideas: treat passes as candidates for the sealed test and live paper trading, not as proof.",
          "* FINAL_TEST opens 2025-01-01..2026-11-30 once. Do it only after freezing the champions."]
    (run / "REPORT.md").write_text("\n".join(md), encoding="utf-8")
    (run / "REPORT.html").write_text("<html><head><meta charset='utf-8'><title>NEXUS India engine</title></head><body><pre style='font:12px monospace'>"
                                     + "\n".join(md).replace("&", "&amp;").replace("<", "&lt;") + "</pre><img src='figures/equity_oos.png' width='1000'></body></html>", encoding="utf-8")
    manifest["finished"] = datetime.now(timezone.utc).isoformat()
    (run / "run_manifest.json").write_text(json.dumps(manifest, indent=1, default=str), encoding="utf-8")
    log(f"DONE. Report: {run / 'REPORT.md'} | registry: {run / 'registry.json'}")

    if CFG["FINAL_TEST"]:
        final_test(root, run, D, registry, log)


def _has_tabulate() -> bool:
    try:
        import tabulate  # noqa: F401
        return True
    except ImportError:
        return False


def final_test(root: Path, run: Path, D: dict, registry: dict, log: Log) -> None:
    """One-shot evaluation of frozen champions on the sealed window. Refuses to run twice."""
    marker = root / "engine_runs" / "HOLDOUT_OPENED.json"
    if marker.exists():
        log(f"REFUSED: the sealed window was already opened ({marker.read_text(encoding='utf-8')[:200]})")
        return
    champs = [c for c in registry["champions"]]
    if not champs:
        log("FINAL_TEST: no champions to test - the sealed window stays closed.")
        return
    Pn = panel(D, CFG["HOLDOUT_END"])
    F = features(Pn)
    dates = F["dates"]
    h0 = int(np.searchsorted(dates, pd.Timestamp(CFG["HOLDOUT_START"])))
    cb, cs = cost_rates(CFG)
    uni = F["valid"]
    ew = simulate(np.where(uni, 0.0, np.nan), F["F1"], F["C"], h0, len(dates) - 2, 21, 10 ** 6, cb, cs)[0]
    out = {"opened_at": datetime.now(timezone.utc).isoformat(), "run": run.name, "window": [str(dates[h0].date()), str(dates[-1].date())],
           "equal_weight": ann(ew), "results": {}}
    rules = {k: np.where(uni, v, np.nan) for k, v in {"RULE_MOM_12_1_h21": F["factor"]["mom_12_1"], "RULE_RESID_MOM_h21": F["factor"]["resid_mom"],
             "RULE_LOW_VOL_h21": -F["factor"]["vol_60"], "RULE_HIGH_52W_h21": F["factor"]["dist_hi"]}.items()}
    arts = registry.get("artifacts", [])
    ti, ii = rows(uni, None, (0, len(dates)), max(260, CFG["SEQ_LEN"]))

    def component(a):
        if a["features"] != F["names"]:
            raise ValueError("feature set differs from training")
        Z = apply_scaler(F["X"], np.array(a["mu"]), np.array(a["sd"]))
        if a["kind"] == "ridge":
            p = Z[ti, ii] @ np.load(a["path"])
        elif a["kind"] == "lgbm":
            p = ensure("lightgbm").Booster(model_file=a["path"]).predict(Z[ti, ii])
        else:
            import torch
            _t, MLP, SeqNet = torch_parts()
            dev = "cuda" if torch.cuda.is_available() else "cpu"
            model = (MLP(Z.shape[-1]) if a["kind"] == "mlp" else SeqNet(F["S"].shape[-1], Z.shape[-1], a["seq_len"], a["kind"])).to(dev)
            model.load_state_dict(torch.load(a["path"], map_location=dev))
            p = torch_predict(model, a["kind"], torch.from_numpy(Z).to(dev), torch.from_numpy(F["S"]).to(dev), ti, ii)
        out_ = np.full(F["C"].shape, np.nan)
        out_[ti, ii] = p
        return out_

    risk_art = next((a for a in arts if a["kind"] == "lgbm_risk"), None)
    p_rv = p_dd = None
    if risk_art is not None and risk_art["features"] == F["names"]:
        Z = apply_scaler(F["X"], np.array(risk_art["mu"]), np.array(risk_art["sd"]))
        lgb = ensure("lightgbm")
        p_rv, p_dd = np.full(F["C"].shape, np.nan), np.full(F["C"].shape, np.nan)
        p_rv[ti, ii] = lgb.Booster(model_file=risk_art["paths"][0]).predict(Z[ti, ii])
        p_dd[ti, ii] = lgb.Booster(model_file=risk_art["paths"][1]).predict(Z[ti, ii])
    for c in champs:
        nm = c["name"]
        hz = int(c.get("horizon") or 21)
        sim: dict = {}
        try:
            if nm in rules:
                sc = rules[nm]
            elif nm.startswith("ML_") and "CNN" not in nm:
                base = nm.split(f"_h{hz}")[0]
                comps = [a for a in arts if a.get("horizon") == hz and a["name"].startswith("COMPONENT_")]
                if "ENSEMBLE" not in base:
                    comps = [a for a in comps if a["kind"] == base.split("_")[1].lower()]
                if not comps:
                    raise ValueError("no frozen components")
                preds = [component(a) for a in comps]
                sc = preds[0] if len(preds) == 1 else np.nanmean(np.stack([pd.DataFrame(p).rank(axis=1, pct=True).to_numpy() for p in preds]), 0)
                if "_BUF" in nm:
                    sim["buffer"] = CFG["BUFFER"]
                if "IVOL" in nm or "DDGUARD" in nm:
                    if p_rv is None:
                        raise ValueError("risk model artifact missing")
                    sim["wvec"] = 1 / np.exp(p_rv)
                if "DDGUARD" in nm:
                    mdd = pd.Series(np.nanmean(np.where(uni, p_dd, np.nan), axis=1))
                    sim["expo"] = np.where((mdd > mdd.rolling(252, min_periods=126).quantile(0.8).shift(1)).to_numpy(), 0.5, 1.0)
            else:
                out["results"][nm] = {"note": "no frozen scorer (allocators, desk, intraday and CNN champions are judged in live paper trading)"}
                continue
        except ValueError as exc:
            out["results"][nm] = {"error": str(exc)}
            continue
        r = tranched_sim(sc, F, h0, len(dates) - 2, hz, CFG["TOP_K"], cb, cs, 1.0, CFG["TRANCHES"], **sim)[0]
        ewh = tranched_sim(np.where(uni, 0.0, np.nan), F, h0, len(dates) - 2, hz, 10 ** 6, cb, cs, 1.0, CFG["TRANCHES"])[0]
        out["results"][nm] = {**ann(r), "excess_ann": float(np.mean(r - ewh) * 252), "t_nw": nw_t(r - ewh), "sharpe_diff_vs_ew": boot_sharpe_diff(r, ewh)}
    marker.write_text(json.dumps({"opened_at": out["opened_at"], "run": run.name}), encoding="utf-8")
    (run / "holdout_result.json").write_text(json.dumps(out, indent=1, default=str), encoding="utf-8")
    log(f"FINAL TEST written to {run / 'holdout_result.json'}; the sealed window is now spent.")


CFG = build_config()
if __name__ == "__main__":
    main()
