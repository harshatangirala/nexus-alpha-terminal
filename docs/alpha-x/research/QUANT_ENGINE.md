# NEXUS quant engine: live desk, learning loop and the Colab research engine (2026-12-04)

## The premise

No tool makes endless money. Edges in liquid Indian large caps are small, they fade, and Indian costs remove most
of them (about 24 bps per delivery round trip before spread). The engine is built to do the four things that decide
whether a strategy is worth risking money on, and to say "no" most of the time:

1. **Find** candidates with a stated economic reason (13 live strategies, 7 rule factors, 5 model families).
2. **Test** them honestly: point-in-time data, next-open fills, Indian fees and slippage, walk-forward, every trial
   counted, multiple-testing haircuts, a sealed final test.
3. **Paper-trade** the survivors on live data, which is the only test that cannot be overfitted.
4. **Allocate** paper capital toward what keeps working and cut what stops (the learning loop), inside limits the
   owner sets and the machine cannot change.

## How the pieces fit

```
                         Dhan (quotes, candles, chains, depth, news)      FRED (global, US, India macro)
                                        |                                         |
  NEXUS terminal backend ---------------+-----------------------------------------+------------------------
    strategies/engine.py   13 strategies on live data -> paper book per strategy (Indian fees, slippage)
    strategies/allocator   Thompson-sampling bandit on net R -> risk multiplier per strategy (0.25x..owner max)
    live_alerts.py         volume bursts, shocks, indicators, 52-week/trend events, news tone, strategy activity
    economy.py             indicator cards + market-impact rules; global ticker (Indian + sector indices, MCX, FRED)
    volcockpit.py          ATM IV term structure, skew, HAR forecast, volatility premium, short-vol gate
    /api/v1/export/candles read-only history export (LIVE mode) -> tools/alpha_x/export_india_data.py -> Google Drive
                                        |
  NEXUS terminal UI (pages): Home desk (6 tiles) | Equities | Options | Futures | Strategies | Alerts |
                             Research Lab | Economy | Portfolio | Data
                                        |
  Colab engine (notebooks/NEXUS_INDIA_ENGINE_Colab.py, one file, GPU) <- Drive data (Dhan export or Yahoo)
    -> trials.csv, REPORT.md/html, registry.json (champions, artifacts, desk strategy history, allocators)
    -> copy registry.json to NEXUS-TERMINAL/data/models/ -> Research Lab > Models (review only; promotion is manual)
```

## Live strategy desk (paper only)

| Bucket | Strategy | Mechanism (why it might pay) | Source |
|---|---|---|---|
| Intraday | ORB | early order imbalance continues after a 15-minute range break on volume | Crabel 1990; Zarattini & Aziz 2023 |
| Intraday | VWAP_REV | stretched moves revert on non-trend days | intraday mean reversion |
| Intraday | VOL_SPIKE | an unusual volume burst with a strong close signals informed flow | Gervais, Kaniel & Mingelgrin 2001 |
| Intraday | GAP_GO / GAP_FADE | gaps that hold trend; gaps that fail fill (competing hypotheses) | overnight-return literature |
| Intraday | PM_MOMO | strong days extend into the close | Gao, Han, Li & Zhou 2018 |
| Swing | BREAKOUT_52W | anchoring to the 52-week high delays reaction to good news | George & Hwang 2004 |
| Swing | RSI2_MR | short-term washouts inside uptrends revert | Connors & Alvarez 2008; Jegadeesh 1990 |
| Swing | TREND_PULLBACK | buying pauses in established trends | Moskowitz, Ooi & Pedersen 2012 |
| Swing | SQUEEZE | volatility clusters: quiet precedes movement | GARCH literature |
| Swing | MOM_12_1 | 12-1 momentum with a market trend filter | Jegadeesh & Titman 1993 |
| Swing | LOW_VOL | low-volatility anomaly | Frazzini & Pedersen 2014 |
| Swing | SECTOR_ROT | industry momentum | Moskowitz & Grinblatt 1999 |

* One code path: the same functions drive live paper trading, the terminal's daily history replay and the Colab
  engine's 20-year replay (ported verbatim, parity within paise of fees).
* Fills: intraday entries at the live quote plus slippage; swing decisions after the close fill at the next
  session's opening price, never the same day. Stops are checked before targets. Everything intraday closes at
  15:15 IST. A daily loss stop halts new entries.
* Verdicts: "WORKING" needs at least 20 trades and a t-statistic above a Bonferroni hurdle across the 13
  strategies. Swing verdicts use **R above NIFTY over the same days**; a long-only book earns the market's drift and
  that is not skill (see the audit below).

## The learning loop (reinforcement learning, honestly scoped)

A contextual Thompson-sampling bandit: each strategy's edge per trade (net R) gets a sceptical Normal-Inverse-Gamma
posterior centred on zero, older trades fade with a 60-trade half-life, and the market regime (trend x volatility)
gets its own posterior once it has 15 trades. Every evening the allocator draws from the posteriors and sets
tomorrow's risk multiplier (0.25x to the owner's maximum, Kelly-scaled). After 30 trades with P(edge > 0) < 10% a
strategy is suspended to shadow trading (recorded, no capital) and revived if its shadow trades recover. A drawdown
beyond the owner's limit pauses it for five sessions. Deep reinforcement learning (PPO) is kept in the offline Colab
engine, where it is compared with equal weight on data it never trained on; live, a few trades a day are far too few
samples for a policy network.

## Colab engine

Run instructions are at the top of the file. Modes: SMOKE (minutes, CPU; synthetic or real data), QUICK (21-session
horizon, one seed, two-year folds), FULL (5 and 21 sessions, three seeds, yearly folds; a few hours on a T4, less on
an A100). Every stage is cached on Drive so a disconnect resumes where it stopped.

Pre-registered gates for a champion (all must pass): positive excess return; BHY-adjusted p < 0.05 across every
trial ever run (ledger on Drive); Deflated Sharpe Ratio >= 0.95; family PBO <= 0.5; positive excess at 2x costs;
drawdown no worse than equal weight by more than 10 points. Benchmarks: equal weight of the same stocks for
long-only books, the market over the same days for desk trades, equal weight of strategies for allocators.
FINAL_TEST=True opens 2025-01-01..2026-11-30 once (a marker file refuses a second opening).

## Devil's-advocate audit (run on 2026-12-04, before any real-data result exists)

| Check | How | Result |
|---|---|---|
| Lookahead in features | perturb every price after a cut date (and global closes from the cut date), recompute, compare | PASS: 68 static features and 8 sequence features unchanged up to the cut |
| Leakage end to end | placebo run on synthetic data with **no** planted signal | ML out-of-sample IC between -0.018 and +0.018, all \|t\| < 1.6; no champion |
| Power | same run with a weak planted momentum signal | models find it (IC +0.03 to +0.04, t 2-3) yet no champion after the multiple-testing gates: the gates are strict by design |
| Beta mistaken for skill | placebo with market drift only | FOUND: raw-R desk verdicts passed (TREND_PULLBACK t +2.99 vs hurdle 2.97). FIXED in the engine and in the terminal: swing books are judged on R above the market (placebo now +0.015R to -0.059R; the only positive t is +0.24; RSI2_MR is t -3.65 from costs on 2,467 trades) |
| Benchmark fairness | part-time desk books vs a fully invested index | FIXED: desk vs market-adjusted trades, allocators vs equal weight of strategies |
| Same-day fills | market-on-open orders | fill only on a session after the deciding close (unit-tested) |
| Revived strategy re-killed by old losses | allocator test | FIXED: the kill rule uses trades since the last revival |
| Startup race | e2e flake "dictionary changed size during iteration" | FIXED: catalog reads iterate an atomic snapshot |
| Costs | Indian fee schedule IN-2026-12-03 in terminal, research package and Colab engine | parity test pins the same round-trip rupees |
| Survivorship | real-data smoke (Yahoo, 20 of today's large caps) | FOUND: neural-network IC +0.08 to +0.09 (t 6-7), far above credible levels; the strongest single features were "buy the distressed name" (volatility +0.047, drawdown -0.044, reversal -0.041). Among today's survivors the distressed names that collapsed are simply missing. MITIGATED: 36 later-fallen large caps added as candidates and a point-in-time universe (top N by trailing one-year rupee volume, past data only); the engine logs IC on survivors versus the point-in-time universe in every run. Measured on the same Yahoo smoke (29 candidates, 9 of them later-fallen): ensemble IC fell from +0.090 (t 6.7) to +0.042 (t 3.0), the transformer from +0.081 to +0.048, ridge from +0.035 to 0.000, and the ML family's PBO is 0.93, so the gates reject it. Residual bias remains until a true index-membership history is sourced; live paper trading is forward-looking and immune |
| Dhan corporate actions | 32 split-like jumps in Dhan closes checked against Yahoo | FOUND: the ratio heuristic erased 10 REAL crashes (Adani Ent. 2023, Vodafone Idea, Zee x2, Suzlon, RPower, RInfra, Jindal Steel, IndusInd) and Dhan omits dividends (Coal India 1.5%/yr price vs 9.7%/yr total return). FIXED: Dhan OHLC x Yahoo total-return factor (5-day median, only where Yahoo exists); heuristic removed; same factor applied to 5-minute bars |
| Bad ticks in both feeds | per-stock Dhan vs Yahoo return comparison | FOUND: Dhan one-day spikes (AUROPHARMA Rs 786 between Rs 76 days; BHARTIARTL +10%/-9% on 285 days 2011-18), Yahoo spikes (L&T -50%/+95% 2006) and stale closes. FIXED: two-source consensus repair (the source that spikes away from both neighbours loses that day); intraday one-bar reversal spikes dropped. Largest remaining daily moves are real events (2009 election day, March 2020) |
| IC t-statistics | Newey-West lags vs overlapping 21-day labels | FOUND: ~8 lags for a 21-day overlap overstated IC t (QUICK's "t = 4"). FIXED: lags = horizon |
| Rebalance-day luck | single monthly rebalance day | FIXED: three staggered tranches for every portfolio and the benchmark |
| Single-year dependence | gates | ADDED: stability gate (beat the benchmark in >= 55% of years and stay positive without the best year); minimum track record length reported |
| Universe-relative statistics | cross-sectional ranks, sector means, breadth over all 84 candidates | FIXED: computed among the point-in-time universe only; liquidity uses rupees traded (immune to splits) |
| Sealed test coverage | ensemble/low-turnover champions had no frozen scorer | FIXED: every component (ridge, LightGBM, MLP, LSTM, Transformer, risk model) is retrained on all development data and the sealed test rebuilds the exact champion; verified end to end including the one-shot refusal |
| Live desk and splits | raw Dhan daily candles in the terminal | FIXED: swing signals are skipped on stocks with a split-like jump inside the indicator lookback (no guessing which jumps are splits) |
| Stale macro data | live FRED check | FOUND: India CPI (OECD series on FRED) last updated 2025-03, yet its card read as current. FIXED: series older than 10 days (daily) / 100 days (monthly) are flagged stale and excluded from the overall stance |
| Dhan adjustment | corporate actions in exported candles | unverified; the engine back-adjusts split-like jumps and reports the count |

## First real-data look (smoke scale, not a result)

Yahoo daily data 2007-2024, 20 of today's large caps plus 9 later-fallen ones, walk-forward 2016-2024: the four desk
swing setups show **no excess over the market** after costs (BREAKOUT_52W -0.17R, RSI2_MR -0.05R with t -6.1, SQUEEZE
+0.007R, TREND_PULLBACK -0.07R); models show modest information (ensemble IC +0.04) that does not survive the
multiple-testing and overfitting gates. The FULL Colab run (86 candidates, two horizons, three seeds) is the real test.

## What is not done yet

* Point-in-time index membership, results calendar with timestamps, RBI/Budget event calendar (gates show
  "unknown" instead of passing).
* GARCH-EVT tail overlay and option-selling studies on Indian option history (research package code exists; data
  pending the AX-IN locks).
* MCX quotes depend on the Dhan data plan covering MCX; the ticker hides them if not entitled.
* Nothing is ever traded with real money by this system. Promotion from paper to anything else is the owner's call.
