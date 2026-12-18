# Methods triage: the owner's vocabulary lists, 2026-12-18

Every concept in the three lists the owner supplied on 2026-12-18 (499 terms), with one verdict for the Master AI paper fund. The same table is served at `/api/v1/tt/master/methods` and shown on the dashboard (`#/master/methods`). This file is generated from `services/api/nexus/masterai/methods.py`; edit the module, not this file.

**The test a concept had to pass.** The fund is a ₹50 L paper book on NSE equities and F&O. It decides every 20 s to 5 min through a retail API, and real execution is not authorized. So a concept earns its place only if it does one of four things: (a) protects the track record from luck, (b) makes paper fills and costs more realistic, (c) measures risk better, or (d) tests a published effect on data the fund has. Latency engineering, US-only market structure and bigger neural networks do none of these.

| Verdict | Count | Meaning |
|---|---:|---|
| BUILT | 132 | in the code before the 2026-12-17 review; `where` names the file and symbol |
| ADDED | 67 | built during the review (2026-12-17/18), with tests |
| TESTED | 19 | run as a hypothesis on Indian data; the result is read from the stored factory run |
| ROADMAP | 35 | worth doing, blocked by missing data or a prerequisite |
| DISCARD | 246 | does not help this fund; the reason is given |
| **Total** | **499** | |

A test (`tests/test_master_views.py`) checks that every term has exactly one verdict and that every file and symbol cited under BUILT, ADDED or TESTED exists in the repository.

## What the lists changed in the fund

Added during the review and wired into the live paper fund:

- **Market Impact Modeling (Square-Root Law)** (B1.2.19): Square-root law (Y = 1, 20-day ADV, 60-day vol) on taker fills and in the pre-trade cost estimate; arbitrage edges are net of it.
- **Concept Drift Detection (ADWIN / DDM)** (B2.1.22): Decay detection on live records: an always-valid losing bar retires an agent; CUSUM is shown as an early warning.
- **Latency Injection Testing** (B1.2.24): Parity locks are now priced on one consistent snapshot; the old mix of live future and 25-s-old options created up to ₹590 a lot of fake lock.
- **Latency-Aware Execution Scheduling** (S2.3.21): Parity snapshot consistency; option quotes older than 5 minutes can no longer open a trade.
- **Crowding & Liquidity-Adjusted VaR (L-VaR)** (S1.4.14): Liquidity-adjusted VaR: VaR plus the impact cost of liquidating every stock leg (Risk tab).
- **Expected Shortfall (ES) Marginal Contribution** (S1.4.15): Euler split of ES by underlying (Risk tab).
- **Stress-Test Scenario Replay (1987, 2000, 2008, 2020)** (S1.4.16): Today's book through ten Indian episodes 2011-2024 (COVID 2020: NIFTY -37%); 1987/2000/2008 predate the 2010 export.
- **Cryptographic Audit Logs** (B2.4.25): SHA-256 chain over every fill; the head is sealed at each IST day roll, so a rewritten fill changes every later head.
- **End-of-Day Reconciliation & Ledger Sign-Off** (S2.5.30): Daily replay of both ledgers with hash-chain seals (Evidence tab).
- **Data Quality & Anomaly Quarantine Pipeline** (S2.4.21): Flags (never deletes) OHLC inconsistencies, zero volume, 20% jumps and missing sessions (Risk tab).
- **Cornish-Fisher VaR** (B1.3.10): Shown on the Risk tab for the stock book.
- **Realized Volatility Estimators (Parkinson, Garman-Klass, Yang-Zhang)** (S2.1.18): Range estimators beat close-to-close (test); NIFTY and BANKNIFTY on the Risk tab.
- **Principal Component Analysis (PCA)** (B2.1.12): Eigen-decomposition of the book's correlation: absorption ratio and effective number of bets (Risk tab).
- **Gross vs. Net Exposure Limits** (S3.2.38): Gross limit was built; net delta per underlying added.
- **Sector & Geographic Concentration Caps** (S3.2.40): Gross by sector shown; the per-stock 25% cap is the binding limit.

Built and tested but not wired (no validated signal to allocate between yet): equal risk contribution, hierarchical risk parity, beta- and dollar-neutral long/short construction, Ledoit-Wolf shrinkage, integer lot rounding, Kalman hedge ratio, OU fit, variance strip.

## What the strategy factory found

Stored run: `docs/strategies/factory_2026-12-18.json` (80 variants, hurdle t 3.42, 2010-01-04 to 2026-12-16).

- F&O universe (214 names, the ones the fund can short overnight through stock futures): 3 of 80 variants pass every gate, all VOL_SHOCK (abnormal volume, Gervais-Kaniel-Mingelgrin 2001): +2.9 to +3.3 bp/day after costs, t 4.1-4.8, beta 0.07-0.09. The effect has shrunk (first half +4.1 to +5.0 bp/day, second half +1.6 to +1.7) but is still positive in the last two years (+0.94 to +0.98 bp/day) and in the more liquid half.
- All-listed universe (911 names): XS_MOM (12-month momentum) passes with 4 variants and VOL_SHOCK with 1. Most of these names have no futures, so the short leg cannot be held overnight; and the list is today's survivors, which flatters momentum. Not implementable as tested.
- OVERNIGHT (close-to-open) looked strongest (t 10.5 on F&O, 32.7 on all) and is rejected: -1.7 bp/day after costs in the last two years on F&O names, family PBO 0.55 on the full list, and the official close it starts from is a 30-minute VWAP.
- Negative or decayed: IVOL and LOW_VOL lose money after costs (t -3.9 to -5.9); RESID_REV and ST_REV decayed (latest-half t below 2); IND_MOM t 3.47 on F&O misses DSR 0.95 (0.85) and on all names has family PBO 0.79; TOM, PRE_HOLIDAY, HIGH_52W and IDX_TSMOM fail.
- Next step for VOL_SHOCK is a shadow agent, not capital: it must earn its licence on the always-valid record like every other agent.

Caveats that apply to every row:

- Survivorship: both universes are today's listings; the F&O list is today's membership.
- Dividends: prices are not dividend adjusted; long/short books net most of it, single-name results do not.
- Costs: flat one-way cost per trade; square-root impact is not in the factory (it is in the live fund).
- Shorts: Indian cash shorts are intraday only; an overnight short leg needs stock futures, so the 'all' universe (911 names, most without futures) cannot run its short leg as tested.
- OVERNIGHT uses the official close, a 30-minute VWAP (mean |gap| to the last trade 30 bp, Oct-Dec 2026).

## Discard reasons used more than once

| Code | Reason |
|---|---|
| HFT | Latency infrastructure. The fund is a paper book on a retail API with decisions every 20 s to 5 min and no colocation: micro- or nanoseconds buy nothing. Revisit only for a colocated market-making business. |
| PAPER | Live-order machinery. Real execution (Stage 5) is not authorized and order endpoints are prohibited; paper fills are simulated in costs.fill_price, with trade-through rules for resting orders. |
| US | US market structure or data with no Indian equivalent the fund can use. |
| NOINST | The instrument does not trade in India (no listed variance, correlation, skew or dividend swaps or futures, FVAs, TRFs, EFPs; India VIX futures have no liquidity). |
| EURO | NSE index and stock options are European-style: there is no early exercise to price, hedge or arbitrage. |
| DL | More model capacity does not create signal. Every point-in-time source tested has monthly IC near 0.01 (MAOIE H1-H6) and the meta-label AUC is 0.518: a bigger network fits noise. Revisit when a source shows out-of-sample IC above 0.03. |
| ALT | Alternative data the fund cannot obtain point in time for Indian stocks; the text sources it could get tested null (NEXUS Alpha E28/E29b, MAOIE H6). |
| FUND | Needs point-in-time fundamentals with publication dates (Dhan has none; the fundamentals that could be assembled tested NULL in E30). Roadmap with a PIT vendor. |
| OPTHIST | Needs option-chain history per strike; the repo has live snapshots only (since 2026-12-15). Roadmap: record end-of-day chains for a year before any backtest. |
| CRYPTO | Crypto is out of scope (Indian equities and F&O only). |
| FI | Fixed income and FX are out of scope. |
| SIGNAL | A different loss or learner does not create signal; with IC near 0.01 the objective changes nothing measurable. |
| SECONDS | Predicts the next seconds of price; using it needs low-latency passive execution, which a paper book on a retail API does not have. |
| FOLK | Chart-reading concept without peer-reviewed out-of-sample evidence; adding it only raises the trial count against the multiple-testing hurdle. |
| SURV | An exchange or regulator surveillance function, not a fund's. |
| COST4 | Multi-leg option structure (STT, exchange fees and spreads on every leg); without IV history there is no evidence it beats its costs, and the fund already runs one short-vol (VRP_CONDOR) and one long-vol (LONG_VOL) agent. |
| TICKS | Needs trade-by-trade prints with aggressor side; Dhan history is time bars. |
| ALGO | Child-order scheduling matters when an order is a material share of volume over hours. The fund caps orders at 2% of ADV (10% of 5-minute volume intraday) and fills in one piece; square-root impact prices the rest. |
| NOSHORT | Indian cash shorts must be closed the same day (MIS); an overnight short needs stock futures (F&O names only), and securities lending (SLB) is thin. |
| SMALL | No bottleneck to solve at this scale (one process, 925 stocks, daily and 5-minute bars held in memory). |

## Blueprint list, part 1: finance (100 terms)


### Alpha Generation & Strategy Models

| # | Concept | Verdict | Why, for this fund | Where |
|---|---|---|---|---|
| B1.1.1 | Kelly Criterion | BUILT | Per-trade size is quarter-Kelly on the evidence-weighted posterior edge, not the backtest claim: full Kelly on a noisy edge overbets. | `nexus/masterai/quantlib.py:def kelly`<br>`nexus/masterai/cio.py:def size` |
| B1.1.2 | Fractional Kelly | BUILT | 0.25x per trade (cio); book-level c * inverse(Sigma) * mu added in construct (not wired). | `nexus/masterai/cio.py:def size`<br>`nexus/masterai/construct.py:def fractional_kelly` |
| B1.1.3 | Cross-Sectional Momentum | TESTED | Tested in the strategy factory (family XS_MOM). **Result:** fno (214 stocks, 2010-01-04..2026-12-16): 0/12 pass; best XS_MOM(hold=21,look=252,q=0.2,skip=21) net +0.20 bp/day, t 0.18 -> t 0.18 < 3.42; DSR 0.01 < 0.95; family PBO 0.68 >= 0.5 \| all (911 stocks, 2010-01-04..2026-12-16): 4/12 pass; best XS_MOM(hold=21,look=252,q=0.2,skip=21) net +3.40 bp/day, t 3.83 | `nexus/strategies/factory.py:XS_MOM`<br>`nexus/strategies/library.py:MOM_12_1` |
| B1.1.4 | Time-Series Momentum (Trend Following) | TESTED | Tested in the strategy factory (family IDX_TSMOM). **Result:** fno (214 stocks, 2010-01-04..2026-12-16): 0/4 pass; best IDX_TSMOM(hold=21,look=21) net +0.22 bp/day, t 0.18 -> t 0.18 < 3.42; DSR 0.01 < 0.95; family PBO 0.84 >= 0.5; latest half t 1.01 < 2.0 (decayed); last 504 sessions -2.89 bp/day after costs (dead lately) \| all (911 stocks, 2010-01-04..2026-12-16): 0/4 pass; best IDX_TSMOM(hold=21,look=21) net +0.22 bp/day, t 0.18 -> t 0.18 < 3.42; DSR 0.01 < 0.95; family PBO 0.84 >= 0.5; latest half t 1.01 < 2.0 (decayed); last 504 sessions -2.89 bp/day after costs (dead lately) | `nexus/strategies/factory.py:IDX_TSMOM`<br>`nexus/masterai/agents.py:class TsMomFut` |
| B1.1.5 | Pairs Trading (Distance Method) | BUILT | Pairs are selected by cointegration, not price distance (distance pairs have decayed since Gatev et al.); PAIRS_FUT's probation was withdrawn by the review for lack of evidence. | `nexus/masterai/agents.py:class PairsFut` |
| B1.1.6 | Cointegration (Engle-Granger / Johansen) | BUILT | Engle-Granger for two legs; Johansen adds nothing for pairs and is not needed until baskets of 3+ cointegrated names. | `nexus/masterai/quantlib.py:def engle_granger` |
| B1.1.7 | Ornstein-Uhlenbeck (OU) Process | ADDED | Exact AR(1) discretisation: kappa, mu, equilibrium sigma, half-life and the current z-score of a spread. For PAIRS_FUT entry thresholds and holding periods. | `nexus/masterai/quantlib.py:def ou_fit` |
| B1.1.8 | Statistical Arbitrage (StatArb) | TESTED | Tested in the strategy factory (family RESID_REV). **Result:** fno (214 stocks, 2010-01-04..2026-12-16): 0/12 pass; best RESID_REV(hold=5,look=5,q=0.2) net +3.09 bp/day, t 5.66 -> latest half t 1.52 < 2.0 (decayed) \| all (911 stocks, 2010-01-04..2026-12-16): 0/12 pass; best RESID_REV(hold=3,look=5,q=0.2) net +3.05 bp/day, t 5.89 -> latest half t 1.67 < 2.0 (decayed) | `nexus/strategies/factory.py:RESID_REV`<br>`nexus/masterai/agents.py:class ResidRev` |
| B1.1.9 | PCA Eigenportfolios | DISCARD | PCA residuals model the same short-term residual reversal as RESID_REV, which decayed (latest-half t below 2 in both universes): a new variant of a fading effect only adds a trial. |  |
| B1.1.10 | Volatility Risk Premium (VRP) | BUILT | Sells iron condors when implied vol exceeds the GARCH forecast. No backtest exists (no IV history); the review withdrew its probation. | `nexus/masterai/agents.py:class VrpCondor` |
| B1.1.11 | Dispersion Trading | DISCARD | Dispersion needs index and constituent IV history (none) and ~20 stock-option lots per side; at ₹50 L lot sizes and four-leg costs consume the premium. |  |
| B1.1.12 | Gamma Scalping | BUILT | LONG_VOL buys straddles when IV is cheap against GARCH; the hedger rebalances delta on a 0.6-lot band, which is gamma scalping. | `nexus/masterai/agents.py:class LongVol`<br>`nexus/masterai/fund.py:def _hedge` |
| B1.1.13 | Carry Trade (FX & Rates) | DISCARD | Fixed income and FX are out of scope. |  |
| B1.1.14 | Roll Yield / Term Structure Arbitrage | BUILT | Calendar-spread and cost-of-carry agents trade the futures term structure. | `nexus/masterai/agents.py:class CalSpread`<br>`nexus/masterai/quantlib.py:def calendar_mispricing` |
| B1.1.15 | Post-Earnings Announcement Drift (PEAD) | ROADMAP | Needs a point-in-time results calendar and earnings surprises (estimates are paid data). Factory family EVENT_DRIFT is registered as NO DATA so it already counts as a trial. |  |
| B1.1.16 | Order Flow Imbalance (OFI) | DISCARD | Predicts the next seconds of price; using it needs low-latency passive execution, which a paper book on a retail API does not have. |  |
| B1.1.17 | Lead-Lag Arbitrage | DISCARD | Cash-futures and index-stock lead-lag in India lasts milliseconds. Latency infrastructure. The fund is a paper book on a retail API with decisions every 20 s to 5 min and no colocation: micro- or nanoseconds buy nothing. Revisit only for a colocated market-making business. |  |
| B1.1.18 | Index Rebalancing Arbitrage | ROADMAP | NSE index reconstitutions are announced weeks ahead and passive flows are growing; needs a history of announcements with dates. |  |
| B1.1.19 | Convertible Bond Arbitrage | DISCARD | The Indian convertible market is tiny and illiquid; no data. |  |
| B1.1.20 | Merger Arbitrage | DISCARD | Few Indian cash deals, long NCLT timelines and SEBI open offers; no deal database. |  |
| B1.1.21 | Quality Minus Junk (QMJ) | ROADMAP | Needs point-in-time fundamentals with publication dates (Dhan has none; the fundamentals that could be assembled tested NULL in E30). Roadmap with a PIT vendor. |  |
| B1.1.22 | Betting Against Beta (BAB) | TESTED | Tested in the strategy factory (family LOW_VOL). **Result:** fno (214 stocks, 2010-01-04..2026-12-16): 0/6 pass; best LOW_VOL(hold=21,q=0.2,win=126) net -6.60 bp/day, t -4.94 -> t -4.94 < 3.42; DSR 0.00 < 0.95; \|beta\| 0.24 > 0.2; negative after costs; latest half t -2.51 < 2.0 (decayed); last 504 sessions -2.07 bp/day after costs (dead lately); liquid half -0.77 bp/day after costs (lives in illiquid names) \| all (911 stocks, 2010-01-04..2026-12-16): 0/6 pass; best LOW_VOL(hold=21,q=0.2,win=126) net -3.91 bp/day, t -3.85 -> t -3.85 < 3.42; DSR 0.00 < 0.95; family PBO 0.84 >= 0.5; negative after costs; latest half t -2.03 < 2.0 (decayed); last 504 sessions -0.71 bp/day after costs (dead lately); liquid half -3.18 bp/day after costs (lives in illiquid names) | `nexus/strategies/factory.py:LOW_VOL` |
| B1.1.23 | Calendar Spreads | BUILT | Near vs next-month futures against their cost-of-carry value. | `nexus/masterai/agents.py:class CalSpread` |
| B1.1.24 | Intraday Seasonality / Overnight Drift | TESTED | Tested in the strategy factory (family OVERNIGHT). **Result:** fno (214 stocks, 2010-01-04..2026-12-16): 0/2 pass; best OVERNIGHT(look=63,q=0.2) net +7.88 bp/day, t 10.47 -> last 504 sessions -1.68 bp/day after costs (dead lately) \| all (911 stocks, 2010-01-04..2026-12-16): 0/2 pass; best OVERNIGHT(look=63,q=0.2) net +15.45 bp/day, t 32.72 -> family PBO 0.55 >= 0.5 | `nexus/strategies/factory.py:OVERNIGHT`<br>`nexus/strategies/factory.py:TOM`<br>`nexus/strategies/factory.py:PRE_HOLIDAY` |
| B1.1.25 | Crypto Funding Rate Arbitrage | DISCARD | Crypto is out of scope (Indian equities and F&O only). |  |

### Backtesting Rigor & Statistical Validation

| # | Concept | Verdict | Why, for this fund | Where |
|---|---|---|---|---|
| B1.2.1 | Look-Ahead Bias | BUILT | Every factory signal is tested point in time; one session of implementation lag; the gap-reversal same-print fill was caught and disabled. | `services/api/tests/test_factory.py:test_signals_are_point_in_time`<br>`nexus/strategies/factory.py:calendar_weights` |
| B1.2.2 | Survivorship Bias | ROADMAP | NOT met: the universe is today's F&O list. Needs F&O membership history (NSE circulars) and delisted prices. Every result states the caveat. |  |
| B1.2.3 | Point-in-Time (PIT) Data | BUILT | Prices and the exchange calendar are point in time; fundamentals and index membership are not (roadmap). | `nexus/strategies/factory.py:calendar_weights`<br>`nexus/masterai/lab.py:excess` |
| B1.2.4 | Walk-Forward Optimization (WFO) | BUILT | Walk-forward 70/30 validation for every learner; walk-forward splits in the studio. | `nexus/masterai/rl.py:def validate_gate`<br>`nexus/flow/catalog.py:"split.walk"` |
| B1.2.5 | Purged K-Fold Cross-Validation | BUILT | Walk-forward folds with purging by the label horizon. | `nexus/flow/ops_features.py:def _embargo`<br>`nexus/flow/catalog.py:"split.walk"` |
| B1.2.6 | Embargoing | BUILT | Embargo defaults to the label horizon. | `nexus/flow/ops_features.py:def _embargo` |
| B1.2.7 | Combinatorial Purged Cross-Validation (CPCV) | ROADMAP | CSCV (the same combinatorial split) is built and gates the factory through PBO; full CPCV backtest paths are worth adding once a model is worth selecting. | `nexus/masterai/evidence.py:def pbo_cscv` |
| B1.2.8 | Deflated Sharpe Ratio (DSR) | BUILT | Gates the factory with the trial count of the whole registry. | `nexus/masterai/evidence.py:def deflated_sharpe` |
| B1.2.9 | Probability of Backtest Overfitting (PBO) | BUILT | Per factory family. | `nexus/masterai/evidence.py:def pbo_cscv` |
| B1.2.10 | Monte Carlo Permutation Testing | ADDED | Sign-flip permutation test of a mean return (no distribution assumed). | `nexus/masterai/perf.py:def sign_flip_pvalue` |
| B1.2.11 | Synthetic Data Backtesting | BUILT | Synthetic panels with planted edges and pure noise check that the gates find the one and reject the other. | `services/api/tests/test_factory.py:test_a_planted_momentum_edge_is_found` |
| B1.2.12 | Triple-Barrier Method | BUILT | Triple-barrier labels in the studio; every lab trade has a stop, a target and a time exit. | `nexus/flow/catalog.py:"label.barrier"` |
| B1.2.13 | Meta-Labeling | TESTED | Meta-label model: AUC 0.518, switched off for sizing. | `nexus/masterai/ml.py:def train` |
| B1.2.14 | Information Bars (Tick / Volume / Dollar Bars) | DISCARD | Needs trade-by-trade prints with aggressor side; Dhan history is time bars. Dollar bars rebuilt from 1-minute bars add little. |  |
| B1.2.15 | Fractional Differentiation | DISCARD | Features are returns and ranks (already stationary); fractional differencing helps price-level features, and no representation fix creates IC from 0.01. |  |
| B1.2.16 | Data Snooping / P-Hacking | BUILT | Every variant is registered and counted, including those without data; t hurdle = max(3, Bonferroni). | `nexus/strategies/factory.py:def registry`<br>`nexus/masterai/evidence.py:def hlz_hurdle` |
| B1.2.17 | Regime Filtering (Bull/Bear/High-Vol) | BUILT | Trend and VIX regime labels are context for the RL gate; defensive mode halves size after day losses. | `nexus/masterai/rl.py:def context` |
| B1.2.18 | Slippage Modeling | BUILT | Fills cross the quote when one exists, else pay the slippage schedule; stops pay extra. | `nexus/masterai/costs.py:def fill_price` |
| B1.2.19 | Market Impact Modeling (Square-Root Law) | ADDED | Square-root law (Y = 1, 20-day ADV, 60-day vol) on taker fills and in the pre-trade cost estimate; arbitrage edges are net of it. | `nexus/masterai/execution.py:def impact_bps`<br>`nexus/masterai/costs.py:impact_bps` |
| B1.2.20 | Borrow Cost & Short Availability Simulation | BUILT | Overnight shorts only through stock futures; cash shorts are intraday (MIS). Indian cash shorts must be closed the same day (MIS); an overnight short needs stock futures (F&O names only), and securities lending (SLB) is thin. | `nexus/masterai/construct.py:shortable` |
| B1.2.21 | Dividend & Split Adjustment Accuracy | BUILT | Dhan candles are split/bonus adjusted, not dividend adjusted; the trainer applies a total-return adjustment, the factory states the bias. | `notebooks/MASTER_AI_Colab.py:def total_return_adjust` |
| B1.2.22 | Minimum Backtest Length (MinBTL) | ADDED | Years of data needed before N trials stop producing a lucky Sharpe ratio. | `nexus/masterai/perf.py:def min_backtest_length` |
| B1.2.23 | Parameter Sensitivity Surface | ADDED | Each family is a parameter grid; family PBO measures how fragile the best cell is. | `nexus/strategies/factory.py:FAMILIES` |
| B1.2.24 | Latency Injection Testing | ADDED | Parity locks are now priced on one consistent snapshot; the old mix of live future and 25-s-old options created up to ₹590 a lot of fake lock. | `nexus/masterai/quantlib.py:def synthetic_shift` |
| B1.2.25 | Paper Trading / Shadow Execution | BUILT | Every agent starts in a shadow book; capital follows only an always-valid record. | `nexus/masterai/governor.py:SHADOW` |

### Portfolio Sizing & Quantitative Risk

| # | Concept | Verdict | Why, for this fund | Where |
|---|---|---|---|---|
| B1.3.1 | Volatility Targeting | BUILT | Risk per trade is set in R = stop distance (ATR-based), so size already falls as volatility rises. | `nexus/masterai/cio.py:def size` |
| B1.3.2 | Inverse Volatility Weighting | BUILT | Same mechanism as volatility targeting per trade; ERC as the book-level baseline. | `nexus/masterai/cio.py:def size`<br>`nexus/masterai/construct.py:def erc_weights` |
| B1.3.3 | Risk Parity (Equal Risk Contribution) | ADDED | Equal risk contribution (not wired: no portfolio of validated signals to allocate between yet). | `nexus/masterai/construct.py:def erc_weights` |
| B1.3.4 | Hierarchical Risk Parity (HRP) | ADDED | Hierarchical risk parity (not wired). | `nexus/masterai/construct.py:def hrp_weights` |
| B1.3.5 | Mean-Variance Optimization (Markowitz) | ADDED | max alpha'w - (lambda/2) w'Sigma w with dollar and beta neutrality, name caps and short-ability (not wired: no validated alphas to feed it). | `nexus/masterai/construct.py:def long_short` |
| B1.3.6 | Covariance Matrix Shrinkage (Ledoit-Wolf) | ADDED | Shrinkage covariance. | `nexus/masterai/construct.py:def ledoit_wolf` |
| B1.3.7 | Black-Litterman Allocation | DISCARD | Black-Litterman blends views with an equilibrium; the fund has no validated views and no market-cap equilibrium for a long/short F&O book. Revisit with two or more independent candidates. |  |
| B1.3.8 | Value at Risk (Parametric / Historical / Monte Carlo) | BUILT | Historical and parametric VaR with full option repricing; Monte Carlo VaR uses VIX shocks. | `nexus/masterai/quantlib.py:def var_es_hist`<br>`nexus/masterai/quantlib.py:def var_es_normal`<br>`nexus/masterai/risk.py:def portfolio_var` |
| B1.3.9 | Conditional Value at Risk (CVaR / Expected Shortfall) | BUILT | Expected shortfall beside VaR for all three methods on the Risk tab; the Euler split of ES by underlying was added in the review. | `nexus/masterai/quantlib.py:def var_es_hist` |
| B1.3.10 | Cornish-Fisher VaR | ADDED | Shown on the Risk tab for the stock book. | `nexus/masterai/perf.py:def cornish_fisher_var` |
| B1.3.11 | Sharpe Ratio & Annualization | ADDED | Fund tear sheet on the Evidence tab. | `nexus/masterai/perf.py:def sharpe` |
| B1.3.12 | Sortino Ratio | ADDED | Added in the review, with tests (see where). | `nexus/masterai/perf.py:def sortino` |
| B1.3.13 | Calmar Ratio | ADDED | Added in the review, with tests (see where). | `nexus/masterai/perf.py:def calmar` |
| B1.3.14 | Ulcer Index | ADDED | Ulcer index with drawdown depth, duration and recovery. | `nexus/masterai/perf.py:def drawdowns` |
| B1.3.15 | Tail Ratio | ADDED | Added in the review, with tests (see where). | `nexus/masterai/perf.py:def tail_ratio` |
| B1.3.16 | Factor Neutralization (Barra-Style) | ADDED | Beta and dollar neutrality; Barra-style style factors need fundamentals (roadmap). | `nexus/masterai/construct.py:def long_short` |
| B1.3.17 | Dollar Neutrality vs. Beta Neutrality | BUILT | The hedger keeps beta inside a band with index futures; the constructor solves both neutralities. | `nexus/masterai/fund.py:def _hedge`<br>`nexus/masterai/construct.py:def long_short` |
| B1.3.18 | Dynamic Stop-Loss (ATR-Based) | BUILT | Agents set stops in ATR multiples. | `nexus/indicators.py:def atr` |
| B1.3.19 | Trailing Drawdown Kill-Switch | BUILT | Daily loss stop (2.5% of NAV) and a 15% drawdown halt; no broker kill switch (prohibited), the fund halts itself. | `nexus/masterai/fund.py:def _check_halts` |
| B1.3.20 | Gross & Net Leverage Caps | BUILT | Gross 4x NAV, margin use 80%. | `nexus/masterai/risk.py:max_gross` |
| B1.3.21 | Concentration Limits | BUILT | 25% of NAV per underlying; sector gross now shown on the Risk tab. | `nexus/masterai/fund.py:def _concentration_cap` |
| B1.3.22 | Liquidity Horizon Constraints | ADDED | Entry capped at 2% of ADV; days to liquidate at 20% participation on the Risk tab. | `nexus/masterai/execution.py:def days_to_liquidate`<br>`nexus/masterai/execution.py:def liquidity_cap` |
| B1.3.23 | GARCH(1,1) Volatility Forecasting | BUILT | Drives VRP_CONDOR and LONG_VOL; HAR-RV added beside it. | `nexus/masterai/quantlib.py:def garch11_fit` |
| B1.3.24 | Copula Tail Dependence | DISCARD | With about 40 positions and daily data a fitted copula's tail parameter is mostly noise; crisis replay and empirical ES capture joint tails without a parametric copula. |  |
| B1.3.25 | Return Attribution (Brinson / Factor) | ADDED | CAPM split of the fund's daily return into beta x NIFTY and alpha; P&L by agent. Brinson needs sector benchmark weights (roadmap). | `nexus/masterai/perf.py:def tearsheet` |

### Trade Execution & Market Microstructure

| # | Concept | Verdict | Why, for this fund | Where |
|---|---|---|---|---|
| B1.4.1 | Limit Order Book (LOB) Dynamics | BUILT | 20-level depth on the board; not a signal for the fund. | `nexus/microstructure.py:def book_metrics`<br>`nexus/depth.py:class DepthService` |
| B1.4.2 | Bid-Ask Spread Decomposition | DISCARD | Needs trade-by-trade prints with aggressor side; Dhan history is time bars. |  |
| B1.4.3 | Adverse Selection (Toxic Flow) | BUILT | A resting paper order fills only when the market trades through it, the simplest honest model of adverse selection. | `nexus/masterai/execution.py:def traded_through` |
| B1.4.4 | VWAP (Volume-Weighted Average Price) Algo | DISCARD | Child-order scheduling matters when an order is a material share of volume over hours. The fund caps orders at 2% of ADV (10% of 5-minute volume intraday) and fills in one piece; square-root impact prices the rest. |  |
| B1.4.5 | TWAP (Time-Weighted Average Price) Algo | DISCARD | Child-order scheduling matters when an order is a material share of volume over hours. The fund caps orders at 2% of ADV (10% of 5-minute volume intraday) and fills in one piece; square-root impact prices the rest. |  |
| B1.4.6 | Implementation Shortfall (IS) Algo | BUILT | Implementation shortfall is measured on every fill (the algo itself is Live-order machinery. Real execution (Stage 5) is not authorized and order endpoints are prohibited; paper fills are simulated in costs.fill_price, with trade-through rules for resting orders.). | `nexus/masterai/execution.py:def shortfall_bps` |
| B1.4.7 | Percentage of Volume (POV) Algo | BUILT | Participation cap of 10% of 5-minute volume. | `nexus/masterai/execution.py:PCT_BAR_VOL` |
| B1.4.8 | Almgren-Chriss Optimal Execution Framework | DISCARD | Child-order scheduling matters when an order is a material share of volume over hours. The fund caps orders at 2% of ADV (10% of 5-minute volume intraday) and fills in one piece; square-root impact prices the rest. |  |
| B1.4.9 | Iceberg / Hidden Orders | DISCARD | Live-order machinery. Real execution (Stage 5) is not authorized and order endpoints are prohibited; paper fills are simulated in costs.fill_price, with trade-through rules for resting orders. |  |
| B1.4.10 | Dark Pool Routing | DISCARD | NSE has no dark pools (only a block-deal window). |  |
| B1.4.11 | Smart Order Router (SOR) | DISCARD | One venue matters for F&O (NSE). Live-order machinery. Real execution (Stage 5) is not authorized and order endpoints are prohibited; paper fills are simulated in costs.fill_price, with trade-through rules for resting orders. |  |
| B1.4.12 | Maker-Taker Fee Arbitrage | DISCARD | NSE has no maker-taker rebates. |  |
| B1.4.13 | Queue Position Estimation | DISCARD | Latency infrastructure. The fund is a paper book on a retail API with decisions every 20 s to 5 min and no colocation: micro- or nanoseconds buy nothing. Revisit only for a colocated market-making business. |  |
| B1.4.14 | Order Book Imbalance (OBI) Signals | BUILT | Displayed on the board; not a fund signal. Predicts the next seconds of price; using it needs low-latency passive execution, which a paper book on a retail API does not have. | `nexus/microstructure.py:def imbalance` |
| B1.4.15 | Micro-Price Calculation | DISCARD | Predicts the next seconds of price; using it needs low-latency passive execution, which a paper book on a retail API does not have. |  |
| B1.4.16 | VPIN (Volume-Synchronized Probability of Informed Trading) | DISCARD | Needs trade-by-trade prints with aggressor side; Dhan history is time bars. |  |
| B1.4.17 | Quote Stuffing & Spoofing Detection | DISCARD | An exchange or regulator surveillance function, not a fund's. |  |
| B1.4.18 | Pegged Orders (Midpoint / Primary Peg) | DISCARD | Live-order machinery. Real execution (Stage 5) is not authorized and order endpoints are prohibited; paper fills are simulated in costs.fill_price, with trade-through rules for resting orders. |  |
| B1.4.19 | Fill-or-Kill (FOK) & Immediate-or-Cancel (IOC) | DISCARD | Live-order machinery. Real execution (Stage 5) is not authorized and order endpoints are prohibited; paper fills are simulated in costs.fill_price, with trade-through rules for resting orders. |  |
| B1.4.20 | Closing Auction (MOC / LOC) Targeting | DISCARD | NSE equities have no closing auction: the close is the 30-minute VWAP (15:00-15:30). This matters for the factory: an "overnight" return from the official close includes that VWAP gap (mean 30 bp from the last trade). |  |
| B1.4.21 | Transaction Cost Analysis (TCA) | BUILT | Execution tab: shortfall by order kind. | `nexus/masterai/execution.py:def summarize_orders` |
| B1.4.22 | Slippage Attribution | BUILT | Passive, taker and escalated fills are attributed separately. | `nexus/masterai/execution.py:def summarize_orders` |
| B1.4.23 | Cross-Venue Latency Arbitrage | DISCARD | Latency infrastructure. The fund is a paper book on a retail API with decisions every 20 s to 5 min and no colocation: micro- or nanoseconds buy nothing. Revisit only for a colocated market-making business. |  |
| B1.4.24 | Inventory Risk Management (Avellaneda-Stoikov) | DISCARD | Market making needs exchange-grade latency and quote obligations. Latency infrastructure. The fund is a paper book on a retail API with decisions every 20 s to 5 min and no colocation: micro- or nanoseconds buy nothing. Revisit only for a colocated market-making business. |  |
| B1.4.25 | Pre-Trade Risk Checks (Fat-Finger Filters) | BUILT | Margin, gross, concentration, VaR and vega checks before every paper order. | `nexus/masterai/fund.py:def _risk_check`<br>`nexus/masterai/governor.py:def gate` |

## Blueprint list, part 2: AI and technology (100 terms)


### Classical Machine Learning for Tabular Financial Data

| # | Concept | Verdict | Why, for this fund | Where |
|---|---|---|---|---|
| B2.1.1 | Gradient Boosted Decision Trees (XGBoost) | BUILT | In the code before the review (see where). | `notebooks/MASTER_AI_Colab.py:xgboost`<br>`nexus/flow/catalog.py:"xgboost"` |
| B2.1.2 | LightGBM | BUILT | In the code before the review (see where). | `notebooks/MASTER_AI_Colab.py:lightgbm`<br>`nexus/flow/catalog.py:"lightgbm"` |
| B2.1.3 | CatBoost | DISCARD | A third GBM library adds nothing beside XGBoost and LightGBM. A different loss or learner does not create signal; with IC near 0.01 the objective changes nothing measurable. |  |
| B2.1.4 | Random Forests | BUILT | In the code before the review (see where). | `nexus/flow/catalog.py:"random_forest"` |
| B2.1.5 | Lasso Regression (L₁ Regularization) | BUILT | In the code before the review (see where). | `nexus/flow/catalog.py:"lasso"` |
| B2.1.6 | Ridge Regression (L₂ Regularization) | BUILT | In the code before the review (see where). | `nexus/flow/catalog.py:"ridge"` |
| B2.1.7 | Elastic Net | BUILT | In the code before the review (see where). | `nexus/flow/catalog.py:"elasticnet"` |
| B2.1.8 | Support Vector Machines (SVR / SVC) | DISCARD | Kernel SVMs scale poorly to panels of 10^6 rows and are dominated by boosted trees on tabular data. |  |
| B2.1.9 | Hidden Markov Models (HMM) | DISCARD | Regime labels are only context; a filtered HMM state lags the same trend and VIX information, and no strategy's edge has been shown to depend on regime. |  |
| B2.1.10 | Gaussian Mixture Models (GMM) | DISCARD | Same reason as HMM regimes. |  |
| B2.1.11 | K-Means & Hierarchical Clustering | ADDED | Single-linkage clustering inside HRP. | `nexus/masterai/construct.py:def hrp_weights` |
| B2.1.12 | Principal Component Analysis (PCA) | ADDED | Eigen-decomposition of the book's correlation: absorption ratio and effective number of bets (Risk tab). | `nexus/masterai/risk.py:def correlation_eigen` |
| B2.1.13 | Independent Component Analysis (ICA) | DISCARD | No use beyond PCA for this book. |  |
| B2.1.14 | SHAP (SHapley Additive exPlanations) | DISCARD | Gain, coefficient and permutation importance are built; SHAP adds detail to models that have no edge. | `nexus/flow/catalog.py:"eval.importance"` |
| B2.1.15 | Mean Decrease Impurity (MDI) & MDA | BUILT | Permutation importance is MDA; gain is MDI. | `nexus/flow/catalog.py:"eval.importance"` |
| B2.1.16 | Boruta Feature Selection | DISCARD | Selecting among features with IC near 0.01 selects noise; walk-forward permutation importance suffices. |  |
| B2.1.17 | Bayesian Optimization (Optuna / Hyperopt) | DISCARD | Heavy hyperparameter search on a signal with IC near 0.01 overfits the validation block; the studio's AutoML ranks a small model zoo instead. | `nexus/flow/catalog.py:"ml.automl"` |
| B2.1.18 | Sample Weighting by Uniqueness | ROADMAP | Overlapping H-day labels in the Colab trainer should be weighted by uniqueness; the evaluation already corrects with clustered and Newey-West t. |  |
| B2.1.19 | Sequential Bootstrapping | DISCARD | Covered by Newey-West and session-clustered inference. |  |
| B2.1.20 | Isotonic & Platt Calibration | BUILT | Calibration curves and Brier score for the meta-label model. | `nexus/masterai/ml.py:def reliability` |
| B2.1.21 | Online Learning (River / Vowpal Wabbit) | BUILT | Bayesian linear regression updated after every live and shadow trade. | `nexus/masterai/rl.py:class LinTS` |
| B2.1.22 | Concept Drift Detection (ADWIN / DDM) | ADDED | Decay detection on live records: an always-valid losing bar retires an agent; CUSUM is shown as an early warning. | `nexus/masterai/evidence.py:def always_valid_fail`<br>`nexus/masterai/evidence.py:def cusum_down` |
| B2.1.23 | Ensemble Stacking | BUILT | In the code before the review (see where). | `nexus/flow/catalog.py:"ml.ensemble"` |
| B2.1.24 | Quantile Regression | DISCARD | Stops and targets come from ATR; return quantiles forecast with IC near 0.01 are noise. |  |
| B2.1.25 | Target Encoding & Rank Normalization | BUILT | Cross-sectional ranks in the studio and the factory. | `nexus/flow/catalog.py:"prep.normalize"` |

### Deep Learning & Neural Network Architectures

| # | Concept | Verdict | Why, for this fund | Where |
|---|---|---|---|---|
| B2.2.1 | Multilayer Perceptron (MLP) | BUILT | A studio node, not used by the fund. More model capacity does not create signal. Every point-in-time source tested has monthly IC near 0.01 (MAOIE H1-H6) and the meta-label AUC is 0.518: a bigger network fits noise. Revisit when a source shows out-of-sample IC above 0.03. | `nexus/flow/catalog.py:"nn.dense"` |
| B2.2.2 | 1D Convolutional Neural Networks (1D-CNN) | BUILT | A studio node, not used by the fund. More model capacity does not create signal. Every point-in-time source tested has monthly IC near 0.01 (MAOIE H1-H6) and the meta-label AUC is 0.518: a bigger network fits noise. Revisit when a source shows out-of-sample IC above 0.03. | `nexus/flow/catalog.py:"nn.conv1d"` |
| B2.2.3 | WaveNet / Dilated Causal Convolutions | DISCARD | More model capacity does not create signal. Every point-in-time source tested has monthly IC near 0.01 (MAOIE H1-H6) and the meta-label AUC is 0.518: a bigger network fits noise. Revisit when a source shows out-of-sample IC above 0.03. |  |
| B2.2.4 | Long Short-Term Memory (LSTM) | BUILT | A studio node, not used by the fund. More model capacity does not create signal. Every point-in-time source tested has monthly IC near 0.01 (MAOIE H1-H6) and the meta-label AUC is 0.518: a bigger network fits noise. Revisit when a source shows out-of-sample IC above 0.03. | `nexus/flow/catalog.py:"nn.lstm"` |
| B2.2.5 | Gated Recurrent Unit (GRU) | BUILT | A studio node, not used by the fund. More model capacity does not create signal. Every point-in-time source tested has monthly IC near 0.01 (MAOIE H1-H6) and the meta-label AUC is 0.518: a bigger network fits noise. Revisit when a source shows out-of-sample IC above 0.03. | `nexus/flow/catalog.py:"nn.gru"` |
| B2.2.6 | Temporal Fusion Transformer (TFT) | DISCARD | More model capacity does not create signal. Every point-in-time source tested has monthly IC near 0.01 (MAOIE H1-H6) and the meta-label AUC is 0.518: a bigger network fits noise. Revisit when a source shows out-of-sample IC above 0.03. |  |
| B2.2.7 | PatchTST (Patch Time-Series Transformer) | DISCARD | More model capacity does not create signal. Every point-in-time source tested has monthly IC near 0.01 (MAOIE H1-H6) and the meta-label AUC is 0.518: a bigger network fits noise. Revisit when a source shows out-of-sample IC above 0.03. |  |
| B2.2.8 | Informer / Autoformer | DISCARD | More model capacity does not create signal. Every point-in-time source tested has monthly IC near 0.01 (MAOIE H1-H6) and the meta-label AUC is 0.518: a bigger network fits noise. Revisit when a source shows out-of-sample IC above 0.03. |  |
| B2.2.9 | N-BEATS / N-HiTS | DISCARD | More model capacity does not create signal. Every point-in-time source tested has monthly IC near 0.01 (MAOIE H1-H6) and the meta-label AUC is 0.518: a bigger network fits noise. Revisit when a source shows out-of-sample IC above 0.03. |  |
| B2.2.10 | DeepLOB | DISCARD | Needs tick-level order books. Latency infrastructure. The fund is a paper book on a retail API with decisions every 20 s to 5 min and no colocation: micro- or nanoseconds buy nothing. Revisit only for a colocated market-making business. |  |
| B2.2.11 | Graph Neural Networks (GNN / GAT) | DISCARD | More model capacity does not create signal. Every point-in-time source tested has monthly IC near 0.01 (MAOIE H1-H6) and the meta-label AUC is 0.518: a bigger network fits noise. Revisit when a source shows out-of-sample IC above 0.03. |  |
| B2.2.12 | Variational Autoencoders (VAE) | DISCARD | More model capacity does not create signal. Every point-in-time source tested has monthly IC near 0.01 (MAOIE H1-H6) and the meta-label AUC is 0.518: a bigger network fits noise. Revisit when a source shows out-of-sample IC above 0.03. |  |
| B2.2.13 | TimeGAN (Generative Adversarial Networks) | DISCARD | Synthetic market data from a GAN tests nothing a planted-edge panel does not; generated paths cannot validate an edge. |  |
| B2.2.14 | Diffusion Models for Time Series | DISCARD | Same as TimeGAN. |  |
| B2.2.15 | Neural Controlled Differential Equations (Neural CDEs) | DISCARD | More model capacity does not create signal. Every point-in-time source tested has monthly IC near 0.01 (MAOIE H1-H6) and the meta-label AUC is 0.518: a bigger network fits noise. Revisit when a source shows out-of-sample IC above 0.03. |  |
| B2.2.16 | State Space Models (Mamba / S4) | DISCARD | More model capacity does not create signal. Every point-in-time source tested has monthly IC near 0.01 (MAOIE H1-H6) and the meta-label AUC is 0.518: a bigger network fits noise. Revisit when a source shows out-of-sample IC above 0.03. |  |
| B2.2.17 | Deep Hedging (Buehler et al.) | DISCARD | Deep hedging pays for illiquid or exotic books; liquid index options with a 0.6-lot band hedger do not need it, and it needs a simulator calibrated to Indian option dynamics. |  |
| B2.2.18 | Neural Stochastic Differential Equations (Neural SDEs) | DISCARD | More model capacity does not create signal. Every point-in-time source tested has monthly IC near 0.01 (MAOIE H1-H6) and the meta-label AUC is 0.518: a bigger network fits noise. Revisit when a source shows out-of-sample IC above 0.03. |  |
| B2.2.19 | Siamese & Contrastive Networks | DISCARD | More model capacity does not create signal. Every point-in-time source tested has monthly IC near 0.01 (MAOIE H1-H6) and the meta-label AUC is 0.518: a bigger network fits noise. Revisit when a source shows out-of-sample IC above 0.03. |  |
| B2.2.20 | Custom Differentiable Loss Functions | DISCARD | A different loss or learner does not create signal; with IC near 0.01 the objective changes nothing measurable. |  |
| B2.2.21 | Dropout & Variational Dropout | BUILT | Studio training hygiene. | `nexus/flow/catalog.py:"nn.dropout"` |
| B2.2.22 | Weight Decay (AdamW) & Cosine Annealing | BUILT | Studio training hygiene. | `nexus/flow/catalog.py:"nn.train"` |
| B2.2.23 | Gradient Clipping | BUILT | Studio training hygiene. | `nexus/flow/catalog.py:"nn.train"` |
| B2.2.24 | BatchNorm vs. LayerNorm vs. RevIN | BUILT | LayerNorm or BatchNorm in the studio. | `nexus/flow/catalog.py:"nn.norm"` |
| B2.2.25 | Mixture of Experts (MoE) | DISCARD | More model capacity does not create signal. Every point-in-time source tested has monthly IC near 0.01 (MAOIE H1-H6) and the meta-label AUC is 0.518: a bigger network fits noise. Revisit when a source shows out-of-sample IC above 0.03. |  |

### Reinforcement Learning & Alternative Data NLP

| # | Concept | Verdict | Why, for this fund | Where |
|---|---|---|---|---|
| B2.3.1 | Markov Decision Process (MDP) | BUILT | The exit policy is an optimal-stopping MDP solved by Monte-Carlo policy iteration on logged paths. | `nexus/masterai/rl.py:def learn_policy` |
| B2.3.2 | Deep Q-Networks (DQN) | DISCARD | A few trades a day: tabular policy iteration is exact for stopping (prices do not depend on the action) and is validated out of sample; a deep Q-network would memorise noise. |  |
| B2.3.3 | Proximal Policy Optimization (PPO) | DISCARD | Same as DQN (and the US PPO notebook is not to be run). |  |
| B2.3.4 | Soft Actor-Critic (SAC) | DISCARD | Same as DQN. |  |
| B2.3.5 | Deep Deterministic Policy Gradient (DDPG) | DISCARD | Same as DQN. |  |
| B2.3.6 | Multi-Agent Reinforcement Learning (MARL) | DISCARD | The agents do not interact through prices (a paper price-taker); multi-agent RL models strategic interaction that does not exist here. |  |
| B2.3.7 | Reward Shaping (Differential Sharpe Ratio) | DISCARD | Rewards are net R after costs per trade; a differential Sharpe reward suits continuous position policies the fund does not run. |  |
| B2.3.8 | Offline RL (Conservative Q-Learning) | BUILT | Learned offline from logged paths with exact counterfactual evaluation; conservative Q-learning solves a problem (extrapolation error) that exact evaluation avoids. | `nexus/masterai/rl.py:def train_validate` |
| B2.3.9 | Inverse Reinforcement Learning (IRL) | DISCARD | No expert to infer a reward from. |  |
| B2.3.10 | FinBERT / Domain-Adapted Transformers | TESTED | FinBERT sentiment tested in NEXUS Alpha E28 and E29b: not kept (no out-of-sample gain). | `nexus/flow/catalog.py:"nlp.sentiment"` |
| B2.3.11 | Large Language Model (LLM) Factor Extraction | TESTED | LLM-derived factors rejected in MAOIE H6; the LLM is used as a reviewer with read-only tools, never as a signal. | `nexus/masterai/llm.py:class LlmCio` |
| B2.3.12 | Retrieval-Augmented Generation (RAG) for Research | BUILT | BM25 retrieval over the fund's own journal and research for the LLM reviewer. | `nexus/masterai/rag.py:class BM25` |
| B2.3.13 | Event-Driven News Embedding | BUILT | Studio nodes; tested null as an alpha source. | `nexus/flow/catalog.py:"nlp.embed"`<br>`nexus/flow/catalog.py:"nlp.event_study"` |
| B2.3.14 | Earnings Call Audio & Tone Analysis | DISCARD | Alternative data the fund cannot obtain point in time for Indian stocks; the text sources it could get tested null (NEXUS Alpha E28/E29b, MAOIE H6). |  |
| B2.3.15 | Knowledge Graphs for Supply Chain Alpha | DISCARD | Indian filings do not disclose major customers the way US 10-Ks do. Alternative data the fund cannot obtain point in time for Indian stocks; the text sources it could get tested null (NEXUS Alpha E28/E29b, MAOIE H6). |  |
| B2.3.16 | Geospatial & Satellite Computer Vision | DISCARD | Alternative data the fund cannot obtain point in time for Indian stocks; the text sources it could get tested null (NEXUS Alpha E28/E29b, MAOIE H6). |  |
| B2.3.17 | Web-Scraped Pricing & Consumer Panel Data | DISCARD | Alternative data the fund cannot obtain point in time for Indian stocks; the text sources it could get tested null (NEXUS Alpha E28/E29b, MAOIE H6). |  |
| B2.3.18 | Limit Order Book Tokenization | DISCARD | Latency infrastructure. The fund is a paper book on a retail API with decisions every 20 s to 5 min and no colocation: micro- or nanoseconds buy nothing. Revisit only for a colocated market-making business. |  |
| B2.3.19 | Causal Inference (Double Machine Learning) | DISCARD | The shadow book is the fund's counterfactual for its decisions (what a refused or licensed trade would have done); double ML adds nothing measurable at these sample sizes. |  |
| B2.3.20 | Granger Causality & Transfer Entropy | DISCARD | Daily lead-lag among Indian stocks is weak, and intraday lead-lag is a latency game. |  |
| B2.3.21 | Dynamic Time Warping (DTW) | DISCARD | Pattern matching with no out-of-sample evidence. Chart-reading concept without peer-reviewed out-of-sample evidence; adding it only raises the trial count against the multiple-testing hurdle. |  |
| B2.3.22 | Topological Data Analysis (Persistent Homology) | DISCARD | No evidence it adds to returns or risk measurement here. |  |
| B2.3.23 | Wavelet Transforms | DISCARD | A smoothing transform; no source of signal. |  |
| B2.3.24 | Kalman Filters & Extended Kalman Filters | ADDED | Random-walk hedge ratio, filtered with data up to each day; beats a static beta out of sample on a drifting ratio (test). Not wired into the hedger until it beats the Blume-adjusted OLS beta on the fund's own book. | `nexus/masterai/quantlib.py:def kalman_beta` |
| B2.3.25 | Particle Filters (Sequential Monte Carlo) | DISCARD | Kalman is enough for linear-Gaussian hedge ratios. |  |

### Quant Data Engineering & Low-Latency Execution Tech

| # | Concept | Verdict | Why, for this fund | Where |
|---|---|---|---|---|
| B2.4.1 | Tick-by-Tick Data Ingestion (ITCH / OUCH / FIX) | DISCARD | Dhan's WebSocket is the feed; ITCH/OUCH are exchange member protocols. Latency infrastructure. The fund is a paper book on a retail API with decisions every 20 s to 5 min and no colocation: micro- or nanoseconds buy nothing. Revisit only for a colocated market-making business. |  |
| B2.4.2 | FIX Protocol (Financial Information eXchange) | DISCARD | No FIX access for retail on Dhan. Live-order machinery. Real execution (Stage 5) is not authorized and order endpoints are prohibited; paper fills are simulated in costs.fill_price, with trade-through rules for resting orders. |  |
| B2.4.3 | Time-Series Databases (kdb+/q, TimescaleDB, ClickHouse) | DISCARD | No bottleneck to solve at this scale (one process, 925 stocks, daily and 5-minute bars held in memory). |  |
| B2.4.4 | Apache Parquet & Apache Arrow | DISCARD | Compressed numpy arrays load the 17-year export in under 2 s. No bottleneck to solve at this scale (one process, 925 stocks, daily and 5-minute bars held in memory). |  |
| B2.4.5 | Vectorized vs. Event-Driven Backtesters | BUILT | Vectorised factory for screening, event-driven replay (stops, targets, intraday exits) for the lab. | `nexus/strategies/factory.py:def backtest`<br>`nexus/strategies/sim.py:def replay_event` |
| B2.4.6 | Polars & DuckDB | DISCARD | No bottleneck to solve at this scale (one process, 925 stocks, daily and 5-minute bars held in memory). |  |
| B2.4.7 | Feature Store Architecture | DISCARD | No bottleneck to solve at this scale (one process, 925 stocks, daily and 5-minute bars held in memory). |  |
| B2.4.8 | Point-in-Time Joins (ASOF Join) | BUILT | Lab features join the market regime as of the day before each trade. | `nexus/masterai/lab.py:reg.before` |
| B2.4.9 | C++20 / Rust Execution Engines | DISCARD | Latency infrastructure. The fund is a paper book on a retail API with decisions every 20 s to 5 min and no colocation: micro- or nanoseconds buy nothing. Revisit only for a colocated market-making business. |  |
| B2.4.10 | Lock-Free Ring Buffers (LMAX Disruptor) | DISCARD | Latency infrastructure. The fund is a paper book on a retail API with decisions every 20 s to 5 min and no colocation: micro- or nanoseconds buy nothing. Revisit only for a colocated market-making business. |  |
| B2.4.11 | Kernel Bypass Networking (Solarflare OpenOnload / DPDK) | DISCARD | Latency infrastructure. The fund is a paper book on a retail API with decisions every 20 s to 5 min and no colocation: micro- or nanoseconds buy nothing. Revisit only for a colocated market-making business. |  |
| B2.4.12 | FPGA (Field-Programmable Gate Arrays) | DISCARD | Latency infrastructure. The fund is a paper book on a retail API with decisions every 20 s to 5 min and no colocation: micro- or nanoseconds buy nothing. Revisit only for a colocated market-making business. |  |
| B2.4.13 | Co-Location & Cross-Connects | DISCARD | Latency infrastructure. The fund is a paper book on a retail API with decisions every 20 s to 5 min and no colocation: micro- or nanoseconds buy nothing. Revisit only for a colocated market-making business. |  |
| B2.4.14 | PTP (Precision Time Protocol) Clock Sync | DISCARD | Latency infrastructure. The fund is a paper book on a retail API with decisions every 20 s to 5 min and no colocation: micro- or nanoseconds buy nothing. Revisit only for a colocated market-making business. |  |
| B2.4.15 | ONNX Runtime & TensorRT | DISCARD | Inference is not the bottleneck (a few predictions a minute). |  |
| B2.4.16 | Model Quantization (FP16 / INT8) | DISCARD | Same. |  |
| B2.4.17 | GPU Cluster Orchestration (CUDA / Ray) | DISCARD | Colab GPUs are enough for the trainer; the nightly retrain runs on CPU. |  |
| B2.4.18 | MLOps & Experiment Tracking (MLflow / Weights & Biases) | BUILT | The trial registry and the lab and model views are the experiment record; MLflow adds no evidence. | `nexus/strategies/factory.py:def registry`<br>`nexus/masterai/fund.py:def models_view` |
| B2.4.19 | Automated CI/CD for Trading Strategies | BUILT | pytest, tsc, vitest, build, Playwright and the secret scan on every change; every formula has a test. | `scripts/test.ps1:pytest` |
| B2.4.20 | Real-Time Telemetry & Observability (Prometheus / Grafana) | BUILT | Health endpoint polled by the watchdog, logs in data/logs. | `scripts/ops/tt_watchdog.ps1:health` |
| B2.4.21 | Automated Circuit Breakers & Watchdogs | BUILT | Task Scheduler watchdog restarts the gateway; the fund halts itself on loss limits. | `scripts/ops/tt_watchdog.ps1:watchdog.log`<br>`nexus/masterai/fund.py:def _check_halts` |
| B2.4.22 | Chaos Engineering & Failover Testing | BUILT | Restart tests reload state from SQLite; ledger reconciliation now checks the state every day. | `services/api/tests/test_masterai_review.py:restart` |
| B2.4.23 | Docker & Kubernetes (K8s) | DISCARD | One Windows host under Task Scheduler. No bottleneck to solve at this scale (one process, 925 stocks, daily and 5-minute bars held in memory). |  |
| B2.4.24 | ZeroMQ / Aeron Messaging | DISCARD | Latency infrastructure. The fund is a paper book on a retail API with decisions every 20 s to 5 min and no colocation: micro- or nanoseconds buy nothing. Revisit only for a colocated market-making business. |  |
| B2.4.25 | Cryptographic Audit Logs | ADDED | SHA-256 chain over every fill; the head is sealed at each IST day roll, so a rewritten fill changes every later head. | `nexus/masterai/reconcile.py:def chain` |

## Stock-market list, 1-100


### Equity Alpha & Cross-Sectional Factor Strategies

| # | Concept | Verdict | Why, for this fund | Where |
|---|---|---|---|---|
| S1.1.1 | Accruals Anomaly (Sloan) | ROADMAP | Needs point-in-time fundamentals with publication dates (Dhan has none; the fundamentals that could be assembled tested NULL in E30). Roadmap with a PIT vendor. |  |
| S1.1.2 | Asset Growth Anomaly | ROADMAP | Needs point-in-time fundamentals with publication dates (Dhan has none; the fundamentals that could be assembled tested NULL in E30). Roadmap with a PIT vendor. |  |
| S1.1.3 | Net Share Issuance Anomaly | ROADMAP | Needs shares-outstanding history and buyback dates (corporate-action master). |  |
| S1.1.4 | Short Interest Ratio / Days-to-Cover Alpha | ROADMAP | India has no cash short-interest reporting; NSE publishes SLB and F&O open interest. FUT_OI uses live OI; the factory family OI_POSITIONING waits for OI history. |  |
| S1.1.5 | Insider Cluster Buying Signals | ROADMAP | India's equivalent of Form 4 is the SEBI PIT Regulation 7 disclosure on NSE and BSE: needs a dated historical scrape. |  |
| S1.1.6 | Analyst Estimate Revision Momentum | ROADMAP | Analyst estimates are paid data. |  |
| S1.1.7 | Earnings Whisper / Standardized Unexpected Earnings (SUE) | ROADMAP | Needs a results calendar and estimates (as PEAD). |  |
| S1.1.8 | R&D-to-Market-Cap Intensity | DISCARD | Few Indian firms report R&D in usable detail; the universe of R&D-intensive names is tiny. |  |
| S1.1.9 | Gross Profitability (Novy-Marx) | ROADMAP | Needs point-in-time fundamentals with publication dates (Dhan has none; the fundamentals that could be assembled tested NULL in E30). Roadmap with a PIT vendor. |  |
| S1.1.10 | Low-Volatility Anomaly | TESTED | Tested in the strategy factory (family LOW_VOL). **Result:** fno (214 stocks, 2010-01-04..2026-12-16): 0/6 pass; best LOW_VOL(hold=21,q=0.2,win=126) net -6.60 bp/day, t -4.94 -> t -4.94 < 3.42; DSR 0.00 < 0.95; \|beta\| 0.24 > 0.2; negative after costs; latest half t -2.51 < 2.0 (decayed); last 504 sessions -2.07 bp/day after costs (dead lately); liquid half -0.77 bp/day after costs (lives in illiquid names) \| all (911 stocks, 2010-01-04..2026-12-16): 0/6 pass; best LOW_VOL(hold=21,q=0.2,win=126) net -3.91 bp/day, t -3.85 -> t -3.85 < 3.42; DSR 0.00 < 0.95; family PBO 0.84 >= 0.5; negative after costs; latest half t -2.03 < 2.0 (decayed); last 504 sessions -0.71 bp/day after costs (dead lately); liquid half -3.18 bp/day after costs (lives in illiquid names) | `nexus/strategies/factory.py:LOW_VOL`<br>`nexus/strategies/library.py:LOW_VOL` |
| S1.1.11 | Idiosyncratic Volatility (IVOL) Puzzle | TESTED | Tested in the strategy factory (family IVOL). **Result:** fno (214 stocks, 2010-01-04..2026-12-16): 0/2 pass; best IVOL(hold=21,q=0.2,win=63) net -7.00 bp/day, t -5.85 -> t -5.85 < 3.42; DSR 0.00 < 0.95; negative after costs; latest half t -3.03 < 2.0 (decayed); last 504 sessions -2.01 bp/day after costs (dead lately); liquid half -1.58 bp/day after costs (lives in illiquid names) \| all (911 stocks, 2010-01-04..2026-12-16): 0/2 pass; best IVOL(hold=21,q=0.2,win=63) net -4.27 bp/day, t -4.71 -> t -4.71 < 3.42; DSR 0.00 < 0.95; family PBO 0.71 >= 0.5; negative after costs; latest half t -2.38 < 2.0 (decayed); last 504 sessions -0.93 bp/day after costs (dead lately); liquid half -3.64 bp/day after costs (lives in illiquid names) | `nexus/strategies/factory.py:IVOL` |
| S1.1.12 | 52-Week High Anchoring Bias | TESTED | Tested in the strategy factory (family HIGH_52W). **Result:** fno (214 stocks, 2010-01-04..2026-12-16): 0/4 pass; best HIGH_52W(hold=63,q=0.2) net -2.82 bp/day, t -1.91 -> t -1.91 < 3.42; DSR 0.00 < 0.95; negative after costs; latest half t 1.10 < 2.0 (decayed) \| all (911 stocks, 2010-01-04..2026-12-16): 0/4 pass; best HIGH_52W(hold=63,q=0.2) net +0.39 bp/day, t 0.43 -> t 0.43 < 3.42; DSR 0.03 < 0.95; latest half t 1.78 < 2.0 (decayed) | `nexus/strategies/factory.py:HIGH_52W`<br>`nexus/strategies/library.py:BREAKOUT_52W` |
| S1.1.13 | Industry Momentum / Lead-Lag | TESTED | Tested in the strategy factory (family IND_MOM). **Result:** fno (214 stocks, 2010-01-04..2026-12-16): 0/2 pass; best IND_MOM(hold=21,look=126,q=0.2) net +2.74 bp/day, t 3.47 -> DSR 0.85 < 0.95 \| all (911 stocks, 2010-01-04..2026-12-16): 0/2 pass; best IND_MOM(hold=21,look=126,q=0.2) net +3.74 bp/day, t 6.57 -> family PBO 0.79 >= 0.5 | `nexus/strategies/factory.py:IND_MOM`<br>`nexus/strategies/library.py:SECTOR_ROT` |
| S1.1.14 | Customer-Supplier Momentum Spillover | DISCARD | Alternative data the fund cannot obtain point in time for Indian stocks; the text sources it could get tested null (NEXUS Alpha E28/E29b, MAOIE H6). |  |
| S1.1.15 | Geographic / Conglomerate Comomentum | DISCARD | No segment data. Alternative data the fund cannot obtain point in time for Indian stocks; the text sources it could get tested null (NEXUS Alpha E28/E29b, MAOIE H6). |  |
| S1.1.16 | Short-Term Reversal (1-Week / 1-Month) | TESTED | Tested in the strategy factory (family ST_REV). **Result:** fno (214 stocks, 2010-01-04..2026-12-16): 0/16 pass; best ST_REV(hold=5,look=1,q=0.2) net +1.10 bp/day, t 3.22 -> t 3.22 < 3.42; DSR 0.67 < 0.95; latest half t -0.30 < 2.0 (decayed); last 504 sessions -1.10 bp/day after costs (dead lately) \| all (911 stocks, 2010-01-04..2026-12-16): 0/16 pass; best ST_REV(hold=5,look=3,q=0.2) net +1.01 bp/day, t 2.33 -> t 2.33 < 3.42; DSR 0.51 < 0.95; latest half t -0.60 < 2.0 (decayed) | `nexus/strategies/factory.py:ST_REV` |
| S1.1.17 | Turn-of-the-Month Effect | TESTED | Tested in the strategy factory (family TOM). **Result:** fno (214 stocks, 2010-01-04..2026-12-16): 0/2 pass; best TOM(post=3) net +1.66 bp/day, t 2.17 -> t 2.17 < 3.42; DSR 0.38 < 0.95; family PBO 0.69 >= 0.5; \|beta\| 0.22 > 0.2 \| all (911 stocks, 2010-01-04..2026-12-16): 0/2 pass; best TOM(post=3) net +1.66 bp/day, t 2.17 -> t 2.17 < 3.42; DSR 0.38 < 0.95; family PBO 0.69 >= 0.5; \|beta\| 0.22 > 0.2 | `nexus/strategies/factory.py:TOM` |
| S1.1.18 | Pre-Holiday Drift | TESTED | Tested in the strategy factory (family PRE_HOLIDAY). **Result:** fno (214 stocks, 2010-01-04..2026-12-16): 0/1 pass; best PRE_HOLIDAY(hold=1) net +0.22 bp/day, t 0.60 -> t 0.60 < 3.42; DSR 0.03 < 0.95; latest half t -0.22 < 2.0 (decayed); last 504 sessions -1.77 bp/day after costs (dead lately) \| all (911 stocks, 2010-01-04..2026-12-16): 0/1 pass; best PRE_HOLIDAY(hold=1) net +0.22 bp/day, t 0.60 -> t 0.60 < 3.42; DSR 0.03 < 0.95; latest half t -0.22 < 2.0 (decayed); last 504 sessions -1.77 bp/day after costs (dead lately) | `nexus/strategies/factory.py:PRE_HOLIDAY` |
| S1.1.19 | Open-to-Close vs. Close-to-Open Decomposition | TESTED | Tested in the strategy factory (family OVERNIGHT). **Result:** fno (214 stocks, 2010-01-04..2026-12-16): 0/2 pass; best OVERNIGHT(look=63,q=0.2) net +7.88 bp/day, t 10.47 -> last 504 sessions -1.68 bp/day after costs (dead lately) \| all (911 stocks, 2010-01-04..2026-12-16): 0/2 pass; best OVERNIGHT(look=63,q=0.2) net +15.45 bp/day, t 32.72 -> family PBO 0.55 >= 0.5 | `nexus/strategies/factory.py:OVERNIGHT`<br>`nexus/strategies/factory.py:GAP_REV` |
| S1.1.20 | Institutional Crowding / 13F Overlap Score | ROADMAP | 13F is US-only; India's analogue is the monthly mutual-fund portfolio disclosure, which needs a dated scrape. |  |
| S1.1.21 | Dividend Capture & Ex-Dividend Drift | DISCARD | Dividends are taxed at the slab rate in India since 2020, so dividend capture loses for a taxable fund; the ex-date drop is also a known bias in the (not dividend-adjusted) price data. |  |
| S1.1.22 | Spin-Off & Special Situations Mispricing | DISCARD | About ten Indian demergers a year and no event database. |  |
| S1.1.23 | Dual-Class Share Spread Arbitrage | DISCARD | Indian DVR shares are essentially gone (Tata Motors DVR was cancelled in 2024). |  |
| S1.1.24 | ADR vs. Local Share Arbitrage | DISCARD | ADRs are not two-way fungible for Indian stocks and the fund cannot trade US hours or FX. |  |
| S1.1.25 | Stock Split & Buyback Announcement Drift | ROADMAP | Needs a corporate-action master with announcement dates. |  |

### Equity Options & Volatility Strategies

| # | Concept | Verdict | Why, for this fund | Where |
|---|---|---|---|---|
| S1.2.1 | Volatility Surface Skew Trading | ROADMAP | Needs option-chain history per strike; the repo has live snapshots only (since 2026-12-15). Roadmap: record end-of-day chains for a year before any backtest. Live smiles are on the Options page. |  |
| S1.2.2 | Put-Call Parity Arbitrage | BUILT | Fixed in the review: locks priced on one consistent snapshot (synthetic_shift). | `nexus/masterai/agents.py:class ParityArb`<br>`nexus/masterai/quantlib.py:def parity_locks` |
| S1.2.3 | Box Spread Arbitrage | DISCARD | A box is four option legs of charges for a rate the index future already implies; PARITY_ARB trades the same relation with three legs. |  |
| S1.2.4 | Jelly Roll Spread | DISCARD | Multi-leg option structure (STT, exchange fees and spreads on every leg); without IV history there is no evidence it beats its costs, and the fund already runs one short-vol (VRP_CONDOR) and one long-vol (LONG_VOL) agent. |  |
| S1.2.5 | Straddle / Strangle Earnings Crush | ROADMAP | Needs a results calendar and stock-option IV history; Indian stock options are illiquid away from the money. |  |
| S1.2.6 | Reverse Iron Condor / Gamma Breakout | DISCARD | Multi-leg option structure (STT, exchange fees and spreads on every leg); without IV history there is no evidence it beats its costs, and the fund already runs one short-vol (VRP_CONDOR) and one long-vol (LONG_VOL) agent. LONG_VOL's straddle already takes the same long-gamma bet with two legs instead of four. | `nexus/masterai/agents.py:class LongVol` |
| S1.2.7 | Ratio Backspreads (Call / Put) | DISCARD | Multi-leg option structure (STT, exchange fees and spreads on every leg); without IV history there is no evidence it beats its costs, and the fund already runs one short-vol (VRP_CONDOR) and one long-vol (LONG_VOL) agent. |  |
| S1.2.8 | Broken-Wing Butterfly | DISCARD | Multi-leg option structure (STT, exchange fees and spreads on every leg); without IV history there is no evidence it beats its costs, and the fund already runs one short-vol (VRP_CONDOR) and one long-vol (LONG_VOL) agent. |  |
| S1.2.9 | Jade Lizard Strategy | DISCARD | Multi-leg option structure (STT, exchange fees and spreads on every leg); without IV history there is no evidence it beats its costs, and the fund already runs one short-vol (VRP_CONDOR) and one long-vol (LONG_VOL) agent. A naked short put also carries SPAN-heavy tail risk. |  |
| S1.2.10 | ZEBRA (Zero Extrinsic Back Ratio) | DISCARD | Multi-leg option structure (STT, exchange fees and spreads on every leg); without IV history there is no evidence it beats its costs, and the fund already runs one short-vol (VRP_CONDOR) and one long-vol (LONG_VOL) agent. |  |
| S1.2.11 | Poor Man’s Covered Call (Diagonal Debit Spread) | DISCARD | Long-dated Indian options are thin; a future is the cheaper delta. |  |
| S1.2.12 | Risk Reversal (Combo) | DISCARD | A skew bet without IV history. Needs option-chain history per strike; the repo has live snapshots only (since 2026-12-15). Roadmap: record end-of-day chains for a year before any backtest. |  |
| S1.2.13 | Vanna-Volga Pricing & Trading | DISCARD | An FX-exotics pricing method; listed index options are priced from their own quotes. |  |
| S1.2.14 | Variance Swap Replication | ADDED | Model-free implied variance from the chain (the India VIX formula), for measuring the variance risk premium; the swap itself does not trade in India. | `nexus/masterai/quantlib.py:def variance_strip` |
| S1.2.15 | Correlation Swap Trading | DISCARD | The instrument does not trade in India (no listed variance, correlation, skew or dividend swaps or futures, FVAs, TRFs, EFPs; India VIX futures have no liquidity). |  |
| S1.2.16 | 0DTE (Zero Days to Expiration) Gamma Scalping | DISCARD | SEBI's 2024 study found 9 in 10 retail F&O traders lose; expiry-day gamma books on a retail API pay STT and spreads every few minutes for a negative expectation. |  |
| S1.2.17 | Pin Risk Arbitrage at Expiration | DISCARD | Pinning is weak at NSE index strikes and ITM options pay STT at settlement. |  |
| S1.2.18 | Dividend Play / Early Exercise Arbitrage | DISCARD | NSE index and stock options are European-style: there is no early exercise to price, hedge or arbitrage. |  |
| S1.2.19 | Skewness Swap Trading | DISCARD | The instrument does not trade in India (no listed variance, correlation, skew or dividend swaps or futures, FVAs, TRFs, EFPs; India VIX futures have no liquidity). |  |
| S1.2.20 | Forward Volatility Agreements (FVAs) | DISCARD | The instrument does not trade in India (no listed variance, correlation, skew or dividend swaps or futures, FVAs, TRFs, EFPs; India VIX futures have no liquidity). |  |
| S1.2.21 | VIX Futures Term Structure Carry | DISCARD | The instrument does not trade in India (no listed variance, correlation, skew or dividend swaps or futures, FVAs, TRFs, EFPs; India VIX futures have no liquidity). |  |
| S1.2.22 | VIX / SPX Beta-Slippage Harvesting | DISCARD | No leveraged volatility products trade in India. |  |
| S1.2.23 | Pin-Spread / Butterfly Overwriting | DISCARD | Multi-leg option structure (STT, exchange fees and spreads on every leg); without IV history there is no evidence it beats its costs, and the fund already runs one short-vol (VRP_CONDOR) and one long-vol (LONG_VOL) agent. |  |
| S1.2.24 | Stock Replacement via Synthetic Longs | DISCARD | A synthetic long costs two option legs of STT and spread for the delta one future gives. |  |
| S1.2.25 | Tail-Hedged Overwriting | DISCARD | Needs option-chain history per strike; the repo has live snapshots only (since 2026-12-15). Roadmap: record end-of-day chains for a year before any backtest. |  |

### Equity Index Futures & Delta-One Frameworks

| # | Concept | Verdict | Why, for this fund | Where |
|---|---|---|---|---|
| S1.3.1 | Index Cash-and-Carry Arbitrage | BUILT | Stock cash-and-carry with every charge priced at entry; an index basket of 50 stocks costs more than the basis pays. | `nexus/masterai/agents.py:class CarryArb`<br>`nexus/masterai/quantlib.py:def fair_futures` |
| S1.3.2 | Reverse Cash-and-Carry Arbitrage | DISCARD | Indian cash shorts must be closed the same day (MIS); an overnight short needs stock futures (F&O names only), and securities lending (SLB) is thin. |  |
| S1.3.3 | Calendar Roll Arbitrage | BUILT | Near vs next-month futures against their cost-of-carry value (CAL_SPREAD). | `nexus/masterai/agents.py:class CalSpread` |
| S1.3.4 | Exchange for Physical (EFP) Basis Trading | DISCARD | The instrument does not trade in India (no listed variance, correlation, skew or dividend swaps or futures, FVAs, TRFs, EFPs; India VIX futures have no liquidity). |  |
| S1.3.5 | Single-Stock Futures (SSF) Dividend Arbitrage | BUILT | The futures basis implies the dividend and financing rate used by CARRY_ARB. | `nexus/masterai/quantlib.py:def implied_carry` |
| S1.3.6 | Cross-Index Relative Value (e.g., Russell 2000 vs. S&P 500) | ROADMAP | NIFTY against BANKNIFTY futures is testable on the 157 index series; a single pair adds a trial with a low prior. |  |
| S1.3.7 | Sector Futures Rotation (e.g., XLF vs. XLK Futures) | BUILT | Monthly sector rotation in stocks (India has few sector futures). | `nexus/strategies/library.py:SECTOR_ROT` |
| S1.3.8 | Dividend Futures Trading | DISCARD | The instrument does not trade in India (no listed variance, correlation, skew or dividend swaps or futures, FVAs, TRFs, EFPs; India VIX futures have no liquidity). |  |
| S1.3.9 | Total Return Futures (TRF) Financing Spread | DISCARD | The instrument does not trade in India (no listed variance, correlation, skew or dividend swaps or futures, FVAs, TRFs, EFPs; India VIX futures have no liquidity). |  |
| S1.3.10 | Opening Range Breakout (ORB) on Index Futures | BUILT | Opening-range breakout on stocks; lab verdict on the Lab tab. | `nexus/strategies/library.py:ORB` |
| S1.3.11 | Initial Balance (IB) & Market Profile Value Area | DISCARD | Chart-reading concept without peer-reviewed out-of-sample evidence; adding it only raises the trial count against the multiple-testing hurdle. |  |
| S1.3.12 | Cumulative Volume Delta (CVD) Divergence | DISCARD | Needs trade-by-trade prints with aggressor side; Dhan history is time bars. |  |
| S1.3.13 | Fair Value Gap (FVG) & Liquidity Void Fill | DISCARD | Chart-reading concept without peer-reviewed out-of-sample evidence; adding it only raises the trial count against the multiple-testing hurdle. |  |
| S1.3.14 | Pre-Market Globex Overnight Inventory Reversion | DISCARD | GIFT Nifty trades through the night and is priced into NIFTY's opening print; no trade sits between the cause and the open. |  |
| S1.3.15 | MOC (Market-on-Close) Imbalance Scalping | DISCARD | No closing auction in NSE equities (the close is the 30-minute VWAP). |  |
| S1.3.16 | Cross-Market Session Overlap Momentum | DISCARD | The US session is priced into the NIFTY open through GIFT Nifty. |  |
| S1.3.17 | ETF Creation/Redemption Basket Arbitrage | DISCARD | Creation and redemption are for authorised participants; Indian ETF premiums are small and the ETFs thin. |  |
| S1.3.18 | MSCI / FTSE Country Futures Spread | DISCARD | Offshore country futures are out of scope. |  |
| S1.3.19 | Beta-Overlay Cash Equitization | BUILT | The same index-futures overlay is used to set the book's beta. | `nexus/masterai/fund.py:def _hedge` |
| S1.3.20 | Portable Alpha Overlay | DISCARD | Portable alpha needs an alpha source; none passes the gates on liquid names today. |  |
| S1.3.21 | Intraday Mean Reversion to VWAP | BUILT | Lab verdict on the Lab tab. | `nexus/strategies/library.py:VWAP_REV` |
| S1.3.22 | Stop-Run / Liquidity Sweep Reversal | DISCARD | Chart-reading concept without peer-reviewed out-of-sample evidence; adding it only raises the trial count against the multiple-testing hurdle. |  |
| S1.3.23 | Tick Index ($TICK) Extreme Reversal | DISCARD | US market structure or data with no Indian equivalent the fund can use. |  |
| S1.3.24 | TRIN (Arms Index) Breadth Divergence | DISCARD | Chart-reading concept without peer-reviewed out-of-sample evidence; adding it only raises the trial count against the multiple-testing hurdle. |  |
| S1.3.25 | Multi-Timeframe Supertrend / Donchian Channel Breakout | DISCARD | Donchian and Supertrend breakouts are time-series momentum with another filter (IDX_TSMOM, BREAKOUT_52W tested); variants only raise the trial count. |  |

### Dynamic Hedging & Advanced Risk Management

| # | Concept | Verdict | Why, for this fund | Where |
|---|---|---|---|---|
| S1.4.1 | Dynamic Delta Hedging | BUILT | Delta band 0.6 lot. | `nexus/masterai/fund.py:def _hedge` |
| S1.4.2 | Gamma-Vega Neutralization | DISCARD | Gamma and vega are measured and capped (built); neutralising them would mean more option trades, each paying STT and spread, for a small listed book. | `nexus/masterai/risk.py:def greeks`<br>`nexus/masterai/risk.py:max_short_vega` |
| S1.4.3 | Vanna & Charm (Delta Decay) Hedging | DISCARD | Charm moves delta slowly and the band hedger catches it at the open; vanna matters for large vega books (capped at 0.4% of NAV per vol point). |  |
| S1.4.4 | Shadow Gamma / Pin Risk Hedging | DISCARD | Second-order for a small listed-option book. |  |
| S1.4.5 | Local Volatility vs. Stochastic Volatility (SABR) Hedging | DISCARD | Needs option-chain history per strike; the repo has live snapshots only (since 2026-12-15). Roadmap: record end-of-day chains for a year before any backtest. |  |
| S1.4.6 | Minimum-Variance Hedge Ratio | BUILT | Shown on the Risk tab against NIFTY and BANKNIFTY futures. | `nexus/masterai/quantlib.py:def min_variance_hedge` |
| S1.4.7 | Cross-Hedging Basis Risk Management | BUILT | Stock books hedged with index futures through Blume-adjusted betas. | `nexus/masterai/quantlib.py:def beta_hedge_contracts` |
| S1.4.8 | Tail-Risk Collar Construction | DISCARD | Needs option-chain history per strike; the repo has live snapshots only (since 2026-12-15). Roadmap: record end-of-day chains for a year before any backtest. The drawdown halt and VaR limit cap tails without paying for puts. |  |
| S1.4.9 | Put-Spread Collar | DISCARD | Same as the collar. |  |
| S1.4.10 | Dynamic Beta Hedging (Kalman-Filtered) | ADDED | Estimator ready; not wired until it beats the static beta on the fund's own book. | `nexus/masterai/quantlib.py:def kalman_beta` |
| S1.4.11 | Factor-Neutral Orthogonalization | ADDED | Beta-orthogonal weights; style factors need fundamentals. | `nexus/masterai/construct.py:def long_short` |
| S1.4.12 | Idiosyncratic Event Hedging | ROADMAP | Needs the NSE board-meeting calendar: no new entries into a stock on its results day. |  |
| S1.4.13 | Short-Squeeze Circuit Breakers | ROADMAP | A paper fill at a circuit limit should fail (no counterparty); needs the day's price band from the quote or master. |  |
| S1.4.14 | Crowding & Liquidity-Adjusted VaR (L-VaR) | ADDED | Liquidity-adjusted VaR: VaR plus the impact cost of liquidating every stock leg (Risk tab). | `nexus/masterai/execution.py:def impact_bps`<br>`nexus/masterai/fund.py:lvar_extra_inr` |
| S1.4.15 | Expected Shortfall (ES) Marginal Contribution | ADDED | Euler split of ES by underlying (Risk tab). | `nexus/masterai/risk.py:def es_contributions` |
| S1.4.16 | Stress-Test Scenario Replay (1987, 2000, 2008, 2020) | ADDED | Today's book through ten Indian episodes 2011-2024 (COVID 2020: NIFTY -37%); 1987/2000/2008 predate the 2010 export. | `nexus/masterai/risk.py:def replay_episodes` |
| S1.4.17 | Vol-of-Vol (VVIX) Regime Overlay | DISCARD | India has no VVIX, and India VIX is missing from the long export. |  |
| S1.4.18 | Correlation Breakdown Stress Testing | ADDED | Replay moves every stock by beta x NIFTY (correlation one); the absorption ratio shows how much the book already moves as one. | `nexus/masterai/risk.py:def replay_episodes`<br>`nexus/masterai/risk.py:def correlation_eigen` |
| S1.4.19 | Margin Utilization & SPAN / TIMS Stress Buffer | BUILT | SPAN-style margins; margin use capped at 80% of NAV. | `nexus/masterai/costs.py:def future_margin`<br>`nexus/masterai/costs.py:def short_option_margin` |
| S1.4.20 | Hard-to-Borrow Recall Protection | DISCARD | No SLB positions. |  |
| S1.4.21 | Intraday Drawdown Velocity Kill-Switch | BUILT | Day loss 0.75%: defensive; 1.25%: arbitrage only; 2.5%: halt; an agent stops after -1.5R in a day. | `nexus/masterai/governor.py:soft_stop`<br>`nexus/masterai/governor.py:hard_stop` |
| S1.4.22 | Greeks Exposure Limits (Hard Caps) | BUILT | Vega cap; delta held by the hedger. | `nexus/masterai/risk.py:max_short_vega` |
| S1.4.23 | Asymmetric Profit-Lock Trailing Stops | BUILT | No fixed trailing stop: the exit-policy learner (its state includes R given back from the best point) learns when to lock profit, and is adopted only when it beats the agent's own exits out of sample at the family hurdle. | `nexus/masterai/rl.py:def should_exit` |
| S1.4.24 | Capital Allocation via Risk Budgeting | BUILT | Risk per trade by licence (0.1% of NAV on probation) and turnover budgets. | `nexus/masterai/governor.py:PROBATION_RISK` |
| S1.4.25 | Post-Trade Risk Decomposition (Brinson-Fachler + Greeks) | ADDED | ES split plus P&L by agent; Brinson needs a sector benchmark (roadmap). | `nexus/masterai/risk.py:def es_contributions` |

## Stock-market list, 101-250


### Option Pricing, Volatility Modeling & Numerical Tech

| # | Concept | Verdict | Why, for this fund | Where |
|---|---|---|---|---|
| S2.1.1 | Black-Scholes-Merton PDE Solver | BUILT | Closed form: a PDE solver is unnecessary for European options. | `nexus/options.py:def bs_price` |
| S2.1.2 | Binomial & Trinomial Lattice Trees (CRR) | DISCARD | NSE index and stock options are European-style: there is no early exercise to price, hedge or arbitrage. |  |
| S2.1.3 | Finite Difference Methods (Explicit, Implicit, Crank-Nicolson) | DISCARD | Closed forms exist for every listed product the fund trades. |  |
| S2.1.4 | Monte Carlo Path Simulation with Antithetic Variates | DISCARD | No path-dependent products. |  |
| S2.1.5 | Control Variates in Monte Carlo | DISCARD | No path-dependent products. |  |
| S2.1.6 | Quasi-Monte Carlo (Sobol & Halton Sequences) | DISCARD | No path-dependent products. |  |
| S2.1.7 | Heston Stochastic Volatility Model | DISCARD | Needs option-chain history per strike; the repo has live snapshots only (since 2026-12-15). Roadmap: record end-of-day chains for a year before any backtest. Each option is marked at its own implied vol (sticky strike), which listed quotes give directly. |  |
| S2.1.8 | SABR Volatility Model | DISCARD | SVI is the one smile model worth adding (roadmap). |  |
| S2.1.9 | Dupire Local Volatility Surface | DISCARD | Local vol prices exotics; the fund trades listed vanillas. |  |
| S2.1.10 | SVI (Stochastic Volatility Inspired) Parameterization | ROADMAP | Fit a per-expiry SVI smile from the live chain to reprice strikes without quotes in stress tests; today each leg keeps its own IV. |  |
| S2.1.11 | SSVI (Surface SVI) | DISCARD | Per-expiry SVI is enough with two or three liquid expiries. |  |
| S2.1.12 | Carr-Madan FFT Option Pricing | DISCARD | No model needs Fourier pricing. |  |
| S2.1.13 | COS Method (Fourier-Cosine Expansion) | DISCARD | Same. |  |
| S2.1.14 | Adjoint Algorithmic Differentiation (AAD) | DISCARD | Greeks are analytic. |  |
| S2.1.15 | American Option Early Exercise Boundary (Barone-Adesi-Whaley) | DISCARD | NSE index and stock options are European-style: there is no early exercise to price, hedge or arbitrage. |  |
| S2.1.16 | Discrete Dividend Escrowed vs. Forward Model | DISCARD | Index options with a continuous yield; the fund does not trade stock options across ex-dates. |  |
| S2.1.17 | Implied Repo & Dividend Extraction | BUILT | From the futures basis and from put-call parity. | `nexus/masterai/quantlib.py:def implied_carry`<br>`nexus/masterai/agents.py:class ParityArb` |
| S2.1.18 | Realized Volatility Estimators (Parkinson, Garman-Klass, Yang-Zhang) | ADDED | Range estimators beat close-to-close (test); NIFTY and BANKNIFTY on the Risk tab. | `nexus/masterai/volest.py:def yang_zhang`<br>`nexus/masterai/volest.py:def garman_klass`<br>`nexus/masterai/volest.py:def parkinson` |
| S2.1.19 | HAR-RV (Heterogeneous Autoregressive Realized Volatility) | ADDED | Daily, weekly, monthly realised-variance regression; beats a constant out of sample (test). | `nexus/masterai/volest.py:def har_rv` |
| S2.1.20 | Rough Volatility (rBergomi) Models | DISCARD | A pricing model for exotics and VIX derivatives; no use here. |  |
| S2.1.21 | Jump-Diffusion Models (Merton / Kou) | DISCARD | Fat tails are handled in risk by Cornish-Fisher, historical ES and crisis replay; no exotic to price. |  |
| S2.1.22 | Bates Model | DISCARD | Same as Heston. |  |
| S2.1.23 | Deep Calibration of Volatility Surfaces | DISCARD | Same as Heston. |  |
| S2.1.24 | Static Arbitrage Surface Cleaner | ROADMAP | Check that call prices fall and are convex in strike before PARITY_ARB trusts a row: a bad quote looks like an arbitrage. |  |
| S2.1.25 | Greeks Surface Interpolation (Cubic Splines / RBF) | DISCARD | Same as SVI. |  |
| S2.1.26 | Variance Reduction via Importance Sampling | DISCARD | No Monte Carlo pricing. |  |
| S2.1.27 | Longstaff-Schwartz Least-Squares Monte Carlo (LSMC) | DISCARD | NSE index and stock options are European-style: there is no early exercise to price, hedge or arbitrage. |  |
| S2.1.28 | Implied Correlation Matrix Solver | DISCARD | Dispersion is discarded. |  |
| S2.1.29 | Pin-Risk Probability Simulator | DISCARD | Pinning is weak at NSE index strikes. |  |
| S2.1.30 | GPU-Accelerated Option Chain Pricer (CUDA) | DISCARD | Closed-form pricing of a few hundred strikes takes milliseconds. |  |

### AI, Machine Learning & Alpha Discovery for Equities

| # | Concept | Verdict | Why, for this fund | Where |
|---|---|---|---|---|
| S2.2.1 | Cross-Sectional Rank Loss (ListNet / LambdaMART) | DISCARD | A different loss or learner does not create signal; with IC near 0.01 the objective changes nothing measurable. |  |
| S2.2.2 | Information Coefficient (IC) Loss Function | DISCARD | IC is built as the studio's evaluation metric; as a training loss it does not create signal. A different loss or learner does not create signal; with IC near 0.01 the objective changes nothing measurable. | `nexus/flow/catalog.py:"eval.ic"` |
| S2.2.3 | Orthogonalized Target Residualization | BUILT | Lab verdicts use R in excess of NIFTY; the factory gates on beta. | `nexus/masterai/lab.py:excess` |
| S2.2.4 | Symbolic Regression / Genetic Programming (GP Alpha) | DISCARD | Thousands of generated formulas push the multiple-testing hurdle to t > 4-5; 17 years of Indian daily data cannot clear it honestly. |  |
| S2.2.5 | Neural Architecture Search (NAS) for Alpha | DISCARD | More model capacity does not create signal. Every point-in-time source tested has monthly IC near 0.01 (MAOIE H1-H6) and the meta-label AUC is 0.518: a bigger network fits noise. Revisit when a source shows out-of-sample IC above 0.03. |  |
| S2.2.6 | Spatio-Temporal Graph Attention Networks (ST-GAT) | DISCARD | More model capacity does not create signal. Every point-in-time source tested has monthly IC near 0.01 (MAOIE H1-H6) and the meta-label AUC is 0.518: a bigger network fits noise. Revisit when a source shows out-of-sample IC above 0.03. |  |
| S2.2.7 | Hierarchical Attention Networks (HAN) for Filings | DISCARD | Alternative data the fund cannot obtain point in time for Indian stocks; the text sources it could get tested null (NEXUS Alpha E28/E29b, MAOIE H6). |  |
| S2.2.8 | Contrastive Representation Learning (SimCLR for Time Series) | DISCARD | More model capacity does not create signal. Every point-in-time source tested has monthly IC near 0.01 (MAOIE H1-H6) and the meta-label AUC is 0.518: a bigger network fits noise. Revisit when a source shows out-of-sample IC above 0.03. |  |
| S2.2.9 | Foundation Time-Series Models (TimesFM / Chronos / Lag-Llama) | DISCARD | More model capacity does not create signal. Every point-in-time source tested has monthly IC near 0.01 (MAOIE H1-H6) and the meta-label AUC is 0.518: a bigger network fits noise. Revisit when a source shows out-of-sample IC above 0.03. Zero-shot forecasters have shown no out-of-sample skill at the sign of daily returns. |  |
| S2.2.10 | Cross-Asset Attention Transformers | DISCARD | More model capacity does not create signal. Every point-in-time source tested has monthly IC near 0.01 (MAOIE H1-H6) and the meta-label AUC is 0.518: a bigger network fits noise. Revisit when a source shows out-of-sample IC above 0.03. |  |
| S2.2.11 | Meta-Learning (MAML) for Fast Regime Adaptation | DISCARD | More model capacity does not create signal. Every point-in-time source tested has monthly IC near 0.01 (MAOIE H1-H6) and the meta-label AUC is 0.518: a bigger network fits noise. Revisit when a source shows out-of-sample IC above 0.03. |  |
| S2.2.12 | Adversarial Validation | ROADMAP | A cheap check for the Colab trainer: can a classifier tell the training window from the test window? |  |
| S2.2.13 | Orthogonal Feature Pruning | DISCARD | A different loss or learner does not create signal; with IC near 0.01 the objective changes nothing measurable. |  |
| S2.2.14 | Multi-Task Learning (Predicting Return + Volatility + Volume) | DISCARD | More model capacity does not create signal. Every point-in-time source tested has monthly IC near 0.01 (MAOIE H1-H6) and the meta-label AUC is 0.518: a bigger network fits noise. Revisit when a source shows out-of-sample IC above 0.03. |  |
| S2.2.15 | Double Machine Learning (Chernozhukov) | DISCARD | Same as double ML above. |  |
| S2.2.16 | Synthetic Control Method (SCM) | ROADMAP | Useful for index-inclusion event studies once the announcement history exists. |  |
| S2.2.17 | Conformal Prediction Intervals | DISCARD | The AUC confidence interval and always-valid bounds already quantify the uncertainty that matters. |  |
| S2.2.18 | Bayesian Neural Networks / MC Dropout | DISCARD | More model capacity does not create signal. Every point-in-time source tested has monthly IC near 0.01 (MAOIE H1-H6) and the meta-label AUC is 0.518: a bigger network fits noise. Revisit when a source shows out-of-sample IC above 0.03. Bayesian uncertainty is already used where it matters: the agents' edge posteriors and the gate's Normal-Inverse-Gamma regression. | `nexus/masterai/cio.py:def agent_posterior`<br>`nexus/masterai/rl.py:class LinTS` |
| S2.2.19 | Explainable Boosting Machines (EBM) | DISCARD | A different loss or learner does not create signal; with IC near 0.01 the objective changes nothing measurable. |  |
| S2.2.20 | Survival Analysis (Cox Proportional Hazards) for Trades | DISCARD | The exit policy already learns when to stop. |  |
| S2.2.21 | Point Process / Hawkes Process Modeling | DISCARD | Needs trade-by-trade prints with aggressor side; Dhan history is time bars. |  |
| S2.2.22 | NLP Entity Linking & Ticker Disambiguation | BUILT | Headlines mapped to instrument keys. | `nexus/flow/catalog.py:"nlp.to_panel"` |
| S2.2.23 | SEC Filing Diff & Redline Sentiment | DISCARD | Alternative data the fund cannot obtain point in time for Indian stocks; the text sources it could get tested null (NEXUS Alpha E28/E29b, MAOIE H6). |  |
| S2.2.24 | Earnings Call Q&A Evasiveness Scoring | DISCARD | Alternative data the fund cannot obtain point in time for Indian stocks; the text sources it could get tested null (NEXUS Alpha E28/E29b, MAOIE H6). |  |
| S2.2.25 | Patent & Trademark Innovation Velocity Mining | DISCARD | Alternative data the fund cannot obtain point in time for Indian stocks; the text sources it could get tested null (NEXUS Alpha E28/E29b, MAOIE H6). |  |
| S2.2.26 | Job Posting & LinkedIn Headcount Tracking | DISCARD | Alternative data the fund cannot obtain point in time for Indian stocks; the text sources it could get tested null (NEXUS Alpha E28/E29b, MAOIE H6). |  |
| S2.2.27 | App Store Rank & Web Traffic Nowcasting | DISCARD | Alternative data the fund cannot obtain point in time for Indian stocks; the text sources it could get tested null (NEXUS Alpha E28/E29b, MAOIE H6). |  |
| S2.2.28 | Options Flow Unusual Activity Classifier | ROADMAP | Needs option-chain history per strike; the repo has live snapshots only (since 2026-12-15). Roadmap: record end-of-day chains for a year before any backtest. Needs per-strike volume and OI history. |  |
| S2.2.29 | Ensemble Regime Gating | BUILT | The contextual-bandit gate acts only when validated walk-forward at the family hurdle. | `nexus/masterai/rl.py:def gate_validated` |
| S2.2.30 | Automated Alpha Decay & Retirement Pipeline | ADDED | Kill rule (always-valid losing bar), factory recency and last-two-years gates. | `nexus/masterai/governor.py:def review`<br>`nexus/strategies/factory.py:last_days` |

### Reinforcement Learning & Optimal Execution AI

| # | Concept | Verdict | Why, for this fund | Where |
|---|---|---|---|---|
| S2.3.1 | RL Limit Order Placement Agent | DISCARD | Live-order machinery. Real execution (Stage 5) is not authorized and order endpoints are prohibited; paper fills are simulated in costs.fill_price, with trade-through rules for resting orders. |  |
| S2.3.2 | RL Optimal Execution (Almgren-Chriss Environment) | DISCARD | Child-order scheduling matters when an order is a material share of volume over hours. The fund caps orders at 2% of ADV (10% of 5-minute volume intraday) and fills in one piece; square-root impact prices the rest. |  |
| S2.3.3 | RL Market Making (Avellaneda-Stoikov Gym) | DISCARD | Latency infrastructure. The fund is a paper book on a retail API with decisions every 20 s to 5 min and no colocation: micro- or nanoseconds buy nothing. Revisit only for a colocated market-making business. |  |
| S2.3.4 | RL Dynamic Delta Hedging Agent | DISCARD | The band hedger is adequate for a small listed book. |  |
| S2.3.5 | RL Portfolio Rebalancing with Transaction Costs | DISCARD | Without validated alpha, an RL rebalancer learns to minimise costs, which no-trade bands already do. |  |
| S2.3.6 | Distributional RL (C51 / QR-DQN) | DISCARD | Same as DQN. |  |
| S2.3.7 | Risk-Sensitive RL (CVaR-PPO) | DISCARD | Same as DQN. |  |
| S2.3.8 | Hierarchical Reinforcement Learning (HRL) | DISCARD | Same as DQN. |  |
| S2.3.9 | Imitation Learning / Behavioral Cloning | DISCARD | No expert to imitate. |  |
| S2.3.10 | Model-Based RL (World Models for Order Books) | DISCARD | Latency infrastructure. The fund is a paper book on a retail API with decisions every 20 s to 5 min and no colocation: micro- or nanoseconds buy nothing. Revisit only for a colocated market-making business. |  |
| S2.3.11 | Counterfactual Market Impact Simulator (ABIDES) | DISCARD | Latency infrastructure. The fund is a paper book on a retail API with decisions every 20 s to 5 min and no colocation: micro- or nanoseconds buy nothing. Revisit only for a colocated market-making business. |  |
| S2.3.12 | Adversarial Execution Training | DISCARD | Live-order machinery. Real execution (Stage 5) is not authorized and order endpoints are prohibited; paper fills are simulated in costs.fill_price, with trade-through rules for resting orders. |  |
| S2.3.13 | Multi-Venue Smart Order Routing Bandits | DISCARD | Live-order machinery. Real execution (Stage 5) is not authorized and order endpoints are prohibited; paper fills are simulated in costs.fill_price, with trade-through rules for resting orders. |  |
| S2.3.14 | Dark Pool Fill Probability Estimator | DISCARD | No dark pools in India. |  |
| S2.3.15 | Queue Position Markov Chain Model | DISCARD | Latency infrastructure. The fund is a paper book on a retail API with decisions every 20 s to 5 min and no colocation: micro- or nanoseconds buy nothing. Revisit only for a colocated market-making business. |  |
| S2.3.16 | Toxic Flow / VPIN Real-Time Guardrail | DISCARD | Needs trade-by-trade prints with aggressor side; Dhan history is time bars. |  |
| S2.3.17 | Adaptive Child-Order Sizing | BUILT | Size capped by ADV and 5-minute volume. | `nexus/masterai/execution.py:def liquidity_cap` |
| S2.3.18 | Auction Participation Optimizer (MOC / MOO) | DISCARD | No closing auction; the pre-open call auction is not used by any agent. |  |
| S2.3.19 | Intraday Volume Curve Forecaster | DISCARD | Child-order scheduling matters when an order is a material share of volume over hours. The fund caps orders at 2% of ADV (10% of 5-minute volume intraday) and fills in one piece; square-root impact prices the rest. |  |
| S2.3.20 | Slippage Prediction Model (Pre-Trade TCA) | ADDED | The pre-trade cost estimate now includes square-root impact and the gate rejects trades whose costs exceed the edge. | `nexus/masterai/fund.py:def _est_cost` |
| S2.3.21 | Latency-Aware Execution Scheduling | ADDED | Parity snapshot consistency; option quotes older than 5 minutes can no longer open a trade. | `nexus/masterai/quantlib.py:def synthetic_shift` |
| S2.3.22 | Cross-Asset Hedging Execution Coordinator | BUILT | Beta through index futures, delta for option books. | `nexus/masterai/fund.py:def _hedge` |
| S2.3.23 | Self-Play Market Simulator | DISCARD | Latency infrastructure. The fund is a paper book on a retail API with decisions every 20 s to 5 min and no colocation: micro- or nanoseconds buy nothing. Revisit only for a colocated market-making business. |  |
| S2.3.24 | Offline Safe Policy Improvement (SPIBB) | BUILT | Safe policy improvement in practice: adopted only if it beats the baseline out of sample at the family hurdle. | `nexus/masterai/rl.py:def train_validate` |
| S2.3.25 | Reward Shaping with Implementation Shortfall | DISCARD | Same as DQN. |  |
| S2.3.26 | Action Masking for Compliance & Risk | BUILT | Licences, budgets and risk limits mask actions before any learner sees them. | `nexus/masterai/governor.py:def gate`<br>`nexus/masterai/fund.py:def _risk_check` |
| S2.3.27 | Attention-Based Order Book Encoder | DISCARD | Latency infrastructure. The fund is a paper book on a retail API with decisions every 20 s to 5 min and no colocation: micro- or nanoseconds buy nothing. Revisit only for a colocated market-making business. |  |
| S2.3.28 | Meta-Execution Algo Selector | BUILT | Passive limit or marketable order by structure, with escalation on timeout. | `nexus/masterai/execution.py:PASSIVE_STRUCTURES` |
| S2.3.29 | Post-Trade Counterfactual TCA | BUILT | Missed passive fills are recorded beside the fills (what the fund gave up by waiting). | `nexus/masterai/execution.py:def summarize_orders` |
| S2.3.30 | Continuous Online Bandit Tuning | BUILT | Thompson-sampled capital multipliers each day. | `nexus/masterai/cio.py:def thompson` |

### Market Data Engineering, Simulation & Trading Systems

| # | Concept | Verdict | Why, for this fund | Where |
|---|---|---|---|---|
| S2.4.1 | Order Book Reconstruction Engine (MBO / MBP) | DISCARD | Latency infrastructure. The fund is a paper book on a retail API with decisions every 20 s to 5 min and no colocation: micro- or nanoseconds buy nothing. Revisit only for a colocated market-making business. |  |
| S2.4.2 | Nanosecond PCAP Replay Engine | DISCARD | Latency infrastructure. The fund is a paper book on a retail API with decisions every 20 s to 5 min and no colocation: micro- or nanoseconds buy nothing. Revisit only for a colocated market-making business. |  |
| S2.4.3 | Exchange Matching Engine Simulator | DISCARD | Paper fills use trade-through rules; a matching-engine simulator needs order-level data. |  |
| S2.4.4 | Corporate Action & Symbology Master | ROADMAP | Symbology is built (Dhan master); corporate-action history is missing and biases dividends, splits and F&O membership. |  |
| S2.4.5 | Point-in-Time Fundamentals & Estimates Store | ROADMAP | Needs point-in-time fundamentals with publication dates (Dhan has none; the fundamentals that could be assembled tested NULL in E30). Roadmap with a PIT vendor. |  |
| S2.4.6 | Consolidated Tape (SIP) vs. Direct Feed Arbitration | DISCARD | US market structure or data with no Indian equivalent the fund can use. |  |
| S2.4.7 | Arbitration & Gap-Fill Handlers | BUILT | The history job catches daily bars Dhan publishes late and backfills gaps. | `nexus/masterai/fund.py:refresh_daily_if_behind` |
| S2.4.8 | Zero-Copy Shared Memory (IPC) | DISCARD | Latency infrastructure. The fund is a paper book on a retail API with decisions every 20 s to 5 min and no colocation: micro- or nanoseconds buy nothing. Revisit only for a colocated market-making business. |  |
| S2.4.9 | CPU Core Pinning & NUMA Optimization | DISCARD | Latency infrastructure. The fund is a paper book on a retail API with decisions every 20 s to 5 min and no colocation: micro- or nanoseconds buy nothing. Revisit only for a colocated market-making business. |  |
| S2.4.10 | Busy-Spinning vs. Interrupt-Driven Sockets | DISCARD | Latency infrastructure. The fund is a paper book on a retail API with decisions every 20 s to 5 min and no colocation: micro- or nanoseconds buy nothing. Revisit only for a colocated market-making business. |  |
| S2.4.11 | Cache-Line Alignment (False Sharing Prevention) | DISCARD | Latency infrastructure. The fund is a paper book on a retail API with decisions every 20 s to 5 min and no colocation: micro- or nanoseconds buy nothing. Revisit only for a colocated market-making business. |  |
| S2.4.12 | FIX / OUCH / Binary Order Gateway | DISCARD | Live-order machinery. Real execution (Stage 5) is not authorized and order endpoints are prohibited; paper fills are simulated in costs.fill_price, with trade-through rules for resting orders. |  |
| S2.4.13 | Drop-Copy Reconciliation Engine | ADDED | No broker drop copy on paper: the fills table is replayed from the corpus and compared with the book every day. | `nexus/masterai/reconcile.py:def reconcile` |
| S2.4.14 | Pre-Trade Risk Firewall (Hardware / Inline Software) | BUILT | Every Dhan call passes a read-only allowlist; order endpoints cannot be reached. | `nexus/dhan/endpoints.py:def classify` |
| S2.4.15 | Kill-Switch & Cancel-on-Disconnect (CoD) | DISCARD | Adding a broker kill-switch endpoint is prohibited. The fund halts itself (B1.3.19). |  |
| S2.4.16 | Self-Trade Prevention (STP) Logic | DISCARD | Live-order machinery. Real execution (Stage 5) is not authorized and order endpoints are prohibited; paper fills are simulated in costs.fill_price, with trade-through rules for resting orders. |  |
| S2.4.17 | Short-Locate Automated API Integration | DISCARD | Indian cash shorts must be closed the same day (MIS); an overnight short needs stock futures (F&O names only), and securities lending (SLB) is thin. |  |
| S2.4.18 | Real-Time Greeks & Margin Aggregation Bus | BUILT | Recomputed every risk cycle. | `nexus/masterai/risk.py:def greeks`<br>`nexus/masterai/fund.py:def margin_used` |
| S2.4.19 | Distributed Backtest Grid (Ray / Dask) | DISCARD | 80 factory trials on 17 years x 214 stocks run in under a minute on one CPU. |  |
| S2.4.20 | Deterministic Random Number Seeding | BUILT | Fixed seeds in every test; live Thompson draws are seeded by the date. | `services/api/tests/test_factory.py:default_rng` |
| S2.4.21 | Data Quality & Anomaly Quarantine Pipeline | ADDED | Flags (never deletes) OHLC inconsistencies, zero volume, 20% jumps and missing sessions (Risk tab). | `nexus/masterai/risk.py:def data_quality` |
| S2.4.22 | Incremental Feature Computation DAG | BUILT | The studio's graph engine. | `nexus/flow/engine.py:def run` |
| S2.4.23 | Bitemporal Time-Series Versioning (ArcticDB / LakeFS) | DISCARD | Matters for restated fundamentals, which the fund does not have. |  |
| S2.4.24 | Shadow / Canary Production Deployment | BUILT | Shadow, probation, live: the licence ladder is a canary deployment for strategies. | `nexus/masterai/governor.py:SHADOW` |
| S2.4.25 | Automated Model Retraining & Drift Trigger | BUILT | Weekday 07:05 retrain; decay triggers retire agents (kill rule). | `scripts/ops/masterai_morning.ps1:MASTER_AI_Colab` |
| S2.4.26 | Tick-to-Trade Latency Histogramming (HdrHistogram) | DISCARD | Latency infrastructure. The fund is a paper book on a retail API with decisions every 20 s to 5 min and no colocation: micro- or nanoseconds buy nothing. Revisit only for a colocated market-making business. |  |
| S2.4.27 | Redundant Cross-Connect Failover | DISCARD | Latency infrastructure. The fund is a paper book on a retail API with decisions every 20 s to 5 min and no colocation: micro- or nanoseconds buy nothing. Revisit only for a colocated market-making business. |  |
| S2.4.28 | Synthetic Stress Feed Generator | BUILT | Demo provider and the 500-instrument soak (scripts/perf.ps1). | `nexus/demo.py:demo` |
| S2.4.29 | Post-Trade Surveillance & Wash-Trade Auditor | DISCARD | An exchange or regulator surveillance function, not a fund's. |  |
| S2.4.30 | Immutable Event-Sourced State Store | ADDED | Fills are an append-only event log; the book is replayed from it every day. | `nexus/masterai/book.py:def all_fills`<br>`nexus/masterai/reconcile.py:def replay` |

### Quantitative Portfolio & Risk Engineering Tech

| # | Concept | Verdict | Why, for this fund | Where |
|---|---|---|---|---|
| S2.5.1 | Convex Optimization Solvers (CVXPY / OSQP / Clarabel) | ADDED | SLSQP with linear constraints (scipy); a general convex solver is not needed at this size. | `nexus/masterai/construct.py:def long_short` |
| S2.5.2 | Mixed-Integer Linear Programming (MILP) | ADDED | Greedy integer lot rounding within one lot of dollar neutrality, and the NAV needed for every name to get a lot. | `nexus/masterai/construct.py:def round_to_lots` |
| S2.5.3 | Factor Covariance Matrix Engine | ADDED | Statistical shrinkage; a factor covariance needs fundamentals. | `nexus/masterai/construct.py:def ledoit_wolf` |
| S2.5.4 | Dynamic Risk-Model Horizon Blending | DISCARD | One horizon (daily) for one book. |  |
| S2.5.5 | Intraday Real-Time VaR & Stress Engine | BUILT | Recomputed off the event loop every risk cycle. | `nexus/masterai/risk.py:def portfolio_var`<br>`nexus/masterai/risk.py:def stress` |
| S2.5.6 | Automated Pair & Basket Cointegration Scanner | BUILT | Scans F&O pairs by Engle-Granger. | `nexus/masterai/agents.py:class PairsFut` |
| S2.5.7 | Cross-Margin & Portfolio Margin Optimizer | DISCARD | The broker applies SPAN; hedge offsets are approximated in trade_margin. |  |
| S2.5.8 | Tax-Loss Harvesting & Wash-Sale Tracker | DISCARD | A paper fund; India has no wash-sale rule. |  |
| S2.5.9 | Corporate Action Auto-Adjuster | ROADMAP | Same as the corporate-action master. |  |
| S2.5.10 | Dividend & Borrow-Rate Forecast Engine | DISCARD | The futures basis gives the implied dividend; no SLB. |  |
| S2.5.11 | Liquidity-Adjusted Position Sizer | BUILT | ADV caps plus impact-aware costs. | `nexus/masterai/fund.py:def _liq_cap`<br>`nexus/masterai/fund.py:def _impact_bps` |
| S2.5.12 | Drawdown-Controlled Leverage Scaler | BUILT | Size scales down in drawdown. | `nexus/masterai/cio.py:def drawdown_scale` |
| S2.5.13 | Multi-Pod Capital Allocator | BUILT | 23 agents as pods: licences, risk budgets and Thompson multipliers. | `nexus/masterai/governor.py:LICENCES`<br>`nexus/masterai/cio.py:def thompson` |
| S2.5.14 | Correlation Regime Change Detector | ADDED | Absorption ratio: high means diversification has collapsed. | `nexus/masterai/risk.py:def correlation_eigen` |
| S2.5.15 | Automated Hedge Ratio Rebalancer | BUILT | In the code before the review (see where). | `nexus/masterai/fund.py:def _hedge` |
| S2.5.16 | Option Assignment & Expiration Workflow Engine | BUILT | Option structures close before expiry at 14:30; nothing is left to settle. | `nexus/masterai/agents.py:expiry_exit_min` |
| S2.5.17 | Broker Slippage & Fill-Quality Scorecard | BUILT | In the code before the review (see where). | `nexus/masterai/fund.py:def execution_view` |
| S2.5.18 | Live P&L Attribution Waterfall | BUILT | Gross, charges and net by agent; the CAPM split is on the Evidence tab. | `nexus/masterai/fund.py:def agents_view` |
| S2.5.19 | Synthetic Instrument / Spread Builder | BUILT | Parity, calendar, condor, straddle, pair and basket structures. | `nexus/options.py:def analyze_strategy`<br>`nexus/masterai/agents.py:"PARITY"` |
| S2.5.20 | Automated News & Earnings Calendar Blocker | ROADMAP | Needs the NSE board-meeting calendar (as S1.4.12). |  |
| S2.5.21 | Circuit-Breaker & LULD (Limit Up-Limit Down) Handler | ROADMAP | NSE price bands (circuits) instead of LULD: a paper fill at the band should fail. Needs the band per stock per day. |  |
| S2.5.22 | Disaster Recovery & State Persistence | BUILT | All state in SQLite (WAL); restarts tested; ledgers reconciled daily. | `nexus/masterai/book.py:def kv_set` |
| S2.5.23 | Multi-Account / Multi-Fund Allocation Engine | DISCARD | One paper fund. |  |
| S2.5.24 | Historical Replay Attribution Dashboard | BUILT | Lab and Factory tabs. | `nexus/masterai/fund.py:def lab_view` |
| S2.5.25 | Feature Drift & PSI (Population Stability Index) Monitor | ROADMAP | PSI on the COLAB_NN features, live against training: worth adding when the model trades. |  |
| S2.5.26 | Automated Regression Testing for Financial Math | BUILT | Every financial formula has a test; real output is pasted into BUILD_STATUS. | `scripts/test.ps1:pytest` |
| S2.5.27 | Low-Latency Serialization (FlatBuffers / Cap'n Proto / SBE) | DISCARD | Latency infrastructure. The fund is a paper book on a retail API with decisions every 20 s to 5 min and no colocation: micro- or nanoseconds buy nothing. Revisit only for a colocated market-making business. |  |
| S2.5.28 | Time-Series Anomaly & Outlier Filter | ADDED | Data-quality flags; R is winsorised before inference. | `nexus/masterai/risk.py:def data_quality`<br>`nexus/masterai/evidence.py:R_CLIP` |
| S2.5.29 | Dynamic Slippage & Impact Calibration | ROADMAP | Calibrate the impact prefactor Y from the fund's own shortfall once about 200 taker fills per liquidity bucket exist. |  |
| S2.5.30 | End-of-Day Reconciliation & Ledger Sign-Off | ADDED | Daily replay of both ledgers with hash-chain seals (Evidence tab). | `nexus/masterai/reconcile.py:def reconcile`<br>`nexus/masterai/fund.py:def _seal_ledger` |

## Portfolio and risk list (49 terms)


### Portfolio Construction & Quantitative Models

| # | Concept | Verdict | Why, for this fund | Where |
|---|---|---|---|---|
| S3.1.1 | Kelly Criterion | BUILT | As B1.1.1. | `nexus/masterai/quantlib.py:def kelly`<br>`nexus/masterai/cio.py:def size` |
| S3.1.2 | Fractional Kelly | BUILT | As B1.1.2. | `nexus/masterai/cio.py:def size` |
| S3.1.3 | Modern Portfolio Theory (MPT) | ADDED | Added in the review, with tests (see where). | `nexus/masterai/construct.py:def long_short` |
| S3.1.4 | Black-Litterman Model | DISCARD | As B1.3.7. |  |
| S3.1.5 | Risk Parity | ADDED | Added in the review, with tests (see where). | `nexus/masterai/construct.py:def erc_weights` |
| S3.1.6 | Mean-Variance Optimization (MVO) | ADDED | Added in the review, with tests (see where). | `nexus/masterai/construct.py:def long_short` |
| S3.1.7 | Capital Asset Pricing Model (CAPM) | ADDED | Beta and alpha with Newey-West t for every record. | `nexus/masterai/evidence.py:def beta_alpha`<br>`nexus/masterai/perf.py:def treynor` |
| S3.1.8 | Fama-French Multi-Factor Models | ROADMAP | Needs point-in-time fundamentals with publication dates (Dhan has none; the fundamentals that could be assembled tested NULL in E30). Roadmap with a PIT vendor. |  |
| S3.1.9 | Arbitrage Pricing Theory (APT) | ROADMAP | Needs point-in-time fundamentals with publication dates (Dhan has none; the fundamentals that could be assembled tested NULL in E30). Roadmap with a PIT vendor. |  |
| S3.1.10 | Hierarchical Risk Parity (HRP) | ADDED | Added in the review, with tests (see where). | `nexus/masterai/construct.py:def hrp_weights` |
| S3.1.11 | Pairs Trading / Cointegration | BUILT | In the code before the review (see where). | `nexus/masterai/agents.py:class PairsFut`<br>`nexus/masterai/quantlib.py:def engle_granger` |
| S3.1.12 | Statistical Arbitrage (StatArb) | TESTED | Tested in the strategy factory (family RESID_REV). **Result:** fno (214 stocks, 2010-01-04..2026-12-16): 0/12 pass; best RESID_REV(hold=5,look=5,q=0.2) net +3.09 bp/day, t 5.66 -> latest half t 1.52 < 2.0 (decayed) \| all (911 stocks, 2010-01-04..2026-12-16): 0/12 pass; best RESID_REV(hold=3,look=5,q=0.2) net +3.05 bp/day, t 5.89 -> latest half t 1.67 < 2.0 (decayed) | `nexus/strategies/factory.py:RESID_REV`<br>`nexus/masterai/agents.py:class ResidRev` |
| S3.1.13 | Momentum Factor Modeling | TESTED | Tested in the strategy factory (family XS_MOM). **Result:** fno (214 stocks, 2010-01-04..2026-12-16): 0/12 pass; best XS_MOM(hold=21,look=252,q=0.2,skip=21) net +0.20 bp/day, t 0.18 -> t 0.18 < 3.42; DSR 0.01 < 0.95; family PBO 0.68 >= 0.5 \| all (911 stocks, 2010-01-04..2026-12-16): 4/12 pass; best XS_MOM(hold=21,look=252,q=0.2,skip=21) net +3.40 bp/day, t 3.83 | `nexus/strategies/factory.py:XS_MOM` |
| S3.1.14 | Mean Reversion Modeling | TESTED | Tested in the strategy factory (family ST_REV). **Result:** fno (214 stocks, 2010-01-04..2026-12-16): 0/16 pass; best ST_REV(hold=5,look=1,q=0.2) net +1.10 bp/day, t 3.22 -> t 3.22 < 3.42; DSR 0.67 < 0.95; latest half t -0.30 < 2.0 (decayed); last 504 sessions -1.10 bp/day after costs (dead lately) \| all (911 stocks, 2010-01-04..2026-12-16): 0/16 pass; best ST_REV(hold=5,look=3,q=0.2) net +1.01 bp/day, t 2.33 -> t 2.33 < 3.42; DSR 0.51 < 0.95; latest half t -0.60 < 2.0 (decayed) | `nexus/strategies/factory.py:ST_REV` |
| S3.1.15 | Volatility Targeting | BUILT | As B1.3.1. | `nexus/masterai/cio.py:def size` |
| S3.1.16 | Discounted Cash Flow (DCF) Valuation | DISCARD | A valuation needs analyst inputs; not a systematic signal without point-in-time data. |  |
| S3.1.17 | Sum-of-the-Parts (SOTP) Valuation | DISCARD | Same as DCF. |  |
| S3.1.18 | Merger Arbitrage Spread Analysis | DISCARD | As B1.1.20. |  |
| S3.1.19 | Convertible Arbitrage Delta-Hedging | DISCARD | As B1.1.19. |  |
| S3.1.20 | Yield Curve Modeling (Nelson-Siegel) | DISCARD | Fixed income and FX are out of scope. |  |
| S3.1.21 | Option Greeks Optimization | DISCARD | Greeks are limited, not optimised: optimising them means more option trades and costs. | `nexus/masterai/risk.py:def greeks` |
| S3.1.22 | Implied vs. Realized Volatility Spread | BUILT | IV against GARCH in the vol agents; range-based realised vol added. | `nexus/masterai/agents.py:class VrpCondor`<br>`nexus/masterai/volest.py:def yang_zhang` |
| S3.1.23 | Execution Algorithms (VWAP / TWAP) | DISCARD | Child-order scheduling matters when an order is a material share of volume over hours. The fund caps orders at 2% of ADV (10% of 5-minute volume intraday) and fills in one piece; square-root impact prices the rest. |  |
| S3.1.24 | Transaction Cost Analysis (TCA) | BUILT | In the code before the review (see where). | `nexus/masterai/execution.py:def summarize_orders` |
| S3.1.25 | Alpha Decay Modeling | ADDED | Decay is gated in research and killed in live records. | `nexus/strategies/factory.py:last_days`<br>`nexus/masterai/evidence.py:def always_valid_fail` |

### Risk Management & Performance Metrics

| # | Concept | Verdict | Why, for this fund | Where |
|---|---|---|---|---|
| S3.2.26 | Value at Risk (VaR) | BUILT | In the code before the review (see where). | `nexus/masterai/risk.py:def portfolio_var` |
| S3.2.27 | Conditional Value at Risk (CVaR / Expected Shortfall) | BUILT | In the code before the review (see where). | `nexus/masterai/quantlib.py:def var_es_hist` |
| S3.2.28 | Sharpe Ratio | ADDED | Added in the review, with tests (see where). | `nexus/masterai/perf.py:def sharpe` |
| S3.2.29 | Sortino Ratio | ADDED | Added in the review, with tests (see where). | `nexus/masterai/perf.py:def sortino` |
| S3.2.30 | Calmar Ratio | ADDED | Added in the review, with tests (see where). | `nexus/masterai/perf.py:def calmar` |
| S3.2.31 | Treynor Ratio | ADDED | None when \|beta\| < 0.1 (a market-neutral book has no meaningful Treynor ratio). | `nexus/masterai/perf.py:def treynor` |
| S3.2.32 | Information Ratio (IR) | ADDED | Against NIFTY. | `nexus/masterai/perf.py:def information_ratio` |
| S3.2.33 | Omega Ratio | ADDED | Added in the review, with tests (see where). | `nexus/masterai/perf.py:def omega` |
| S3.2.34 | Maximum Drawdown (MDD) | ADDED | The 15% drawdown halt was already built. | `nexus/masterai/perf.py:def drawdowns` |
| S3.2.35 | Drawdown Recovery Time | ADDED | Recovery periods and the longest time under water. | `nexus/masterai/perf.py:def drawdowns` |
| S3.2.36 | Monte Carlo Stress Testing | BUILT | Monte Carlo with VIX shocks; historical replay added (preferred: no assumed distribution). | `nexus/masterai/risk.py:def stress`<br>`nexus/masterai/risk.py:def portfolio_var` |
| S3.2.37 | Historical Scenario Stress Testing | ADDED | Added in the review, with tests (see where). | `nexus/masterai/risk.py:def replay_episodes` |
| S3.2.38 | Gross vs. Net Exposure Limits | ADDED | Gross limit was built; net delta per underlying added. | `nexus/masterai/fund.py:by_und_net`<br>`nexus/masterai/risk.py:max_gross` |
| S3.2.39 | Beta-Adjusted Net Exposure | BUILT | Beta band with index futures. | `nexus/masterai/fund.py:def _hedge` |
| S3.2.40 | Sector & Geographic Concentration Caps | ADDED | Gross by sector shown; the per-stock 25% cap is the binding limit. | `nexus/masterai/fund.py:by_sector` |
| S3.2.41 | Liquidity Risk Profiling (Days-to-Liquidate) | ADDED | Added in the review, with tests (see where). | `nexus/masterai/execution.py:def days_to_liquidate` |
| S3.2.42 | Counterparty Credit Risk Monitoring | DISCARD | Exchange-traded through NSE Clearing (a CCP); broker credit risk is outside a paper book. |  |
| S3.2.43 | Margin-to-Equity Ratio | BUILT | Margin use capped at 80% of NAV. | `nexus/masterai/fund.py:def margin_used` |
| S3.2.44 | Correlation Matrix & Eigenvalue Decomposition | ADDED | Added in the review, with tests (see where). | `nexus/masterai/risk.py:def correlation_eigen` |
| S3.2.45 | Tail-Risk Hedging | DISCARD | Needs option-chain history per strike; the repo has live snapshots only (since 2026-12-15). Roadmap: record end-of-day chains for a year before any backtest. The halt and VaR limit cap tails without paying for insurance. |  |
| S3.2.46 | Stop-Loss & Drawdown Triggers | BUILT | In the code before the review (see where). | `nexus/masterai/fund.py:def _check_halts` |
| S3.2.47 | Factor Exposure Attribution | ADDED | Market beta and alpha; style factors need fundamentals. | `nexus/masterai/perf.py:def tearsheet` |
| S3.2.48 | Skewness & Kurtosis Tracking | ADDED | Skew and kurtosis enter PSR, DSR and Cornish-Fisher VaR. | `nexus/masterai/perf.py:def tearsheet`<br>`nexus/masterai/evidence.py:def moments` |
| S3.2.49 | Short Squeeze Vulnerability Scoring | DISCARD | No short-interest data in India; futures OI is the proxy (FUT_OI). |  |

