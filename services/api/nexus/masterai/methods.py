"""Methods triage (2026-12-18): every concept in the owner's three vocabulary lists, with a verdict for THIS fund.

Statuses
  BUILT    in the code before the 2026-12-17 review (``where`` names the file and symbol)
  ADDED    built during the review (2026-12-17/18), tested
  TESTED   run as a hypothesis on Indian data; ``result`` gives the outcome (factory rows are read from the stored run)
  ROADMAP  worth doing, blocked by missing data or by a prerequisite (``why`` says which)
  DISCARD  does not help this fund (``why`` says why: latency, instrument, market structure, or no signal to amplify)

The fund is a ₹50 L PAPER book on NSE equities and F&O, decided every 20 s to 5 min through a retail API (Dhan). Real
execution is not authorized. So a concept earns its place only if it (a) protects the track record from luck,
(b) makes the paper fills and costs more realistic, (c) measures risk better, or (d) tests a published effect on the
data the fund has. Latency engineering, US-only market structure and bigger neural networks do none of these.

Pure: reads two JSON files next to this module and the repo's strategy reference file. No broker, network or AI client.
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
FACTORY_REF = REPO / "docs" / "strategies" / "factory_2026-12-18.json"
STATUSES = ("BUILT", "ADDED", "TESTED", "ROADMAP", "DISCARD")
PREFIX = {"ma/": "services/api/nexus/masterai/", "st/": "services/api/nexus/strategies/", "fl/": "services/api/nexus/flow/",
          "nx/": "services/api/nexus/", "nb/": "notebooks/", "sc/": "scripts/", "ts/": "services/api/tests/"}

REASONS = {
    "HFT": "Latency infrastructure. The fund is a paper book on a retail API with decisions every 20 s to 5 min and no "
           "colocation: micro- or nanoseconds buy nothing. Revisit only for a colocated market-making business.",
    "PAPER": "Live-order machinery. Real execution (Stage 5) is not authorized and order endpoints are prohibited; paper fills "
             "are simulated in costs.fill_price, with trade-through rules for resting orders.",
    "US": "US market structure or data with no Indian equivalent the fund can use.",
    "NOINST": "The instrument does not trade in India (no listed variance, correlation, skew or dividend swaps or futures, "
              "FVAs, TRFs, EFPs; India VIX futures have no liquidity).",
    "EURO": "NSE index and stock options are European-style: there is no early exercise to price, hedge or arbitrage.",
    "DL": "More model capacity does not create signal. Every point-in-time source tested has monthly IC near 0.01 (MAOIE "
          "H1-H6) and the meta-label AUC is 0.518: a bigger network fits noise. Revisit when a source shows out-of-sample "
          "IC above 0.03.",
    "ALT": "Alternative data the fund cannot obtain point in time for Indian stocks; the text sources it could get tested "
           "null (NEXUS Alpha E28/E29b, MAOIE H6).",
    "FUND": "Needs point-in-time fundamentals with publication dates (Dhan has none; the fundamentals that could be assembled "
            "tested NULL in E30). Roadmap with a PIT vendor.",
    "OPTHIST": "Needs option-chain history per strike; the repo has live snapshots only (since 2026-12-15). Roadmap: record "
               "end-of-day chains for a year before any backtest.",
    "CRYPTO": "Crypto is out of scope (Indian equities and F&O only).",
    "FI": "Fixed income and FX are out of scope.",
    "SIGNAL": "A different loss or learner does not create signal; with IC near 0.01 the objective changes nothing measurable.",
    "SECONDS": "Predicts the next seconds of price; using it needs low-latency passive execution, which a paper book on a "
               "retail API does not have.",
    "FOLK": "Chart-reading concept without peer-reviewed out-of-sample evidence; adding it only raises the trial count against "
            "the multiple-testing hurdle.",
    "SURV": "An exchange or regulator surveillance function, not a fund's.",
    "COST4": "Multi-leg option structure (STT, exchange fees and spreads on every leg); without IV history there is no evidence "
             "it beats its costs, and the fund already runs one short-vol (VRP_CONDOR) and one long-vol (LONG_VOL) agent.",
    "TICKS": "Needs trade-by-trade prints with aggressor side; Dhan history is time bars.",
    "ALGO": "Child-order scheduling matters when an order is a material share of volume over hours. The fund caps orders at 2% "
            "of ADV (10% of 5-minute volume intraday) and fills in one piece; square-root impact prices the rest.",
    "NOSHORT": "Indian cash shorts must be closed the same day (MIS); an overnight short needs stock futures (F&O names "
               "only), and securities lending (SLB) is thin.",
    "SMALL": "No bottleneck to solve at this scale (one process, 925 stocks, daily and 5-minute bars held in memory).",
}

# id | status | where (prefix:path:symbol; ...) | why (text, or @REASON, or factory:FAMILY for a factory result)
VERDICTS = r"""
B1.1.1|BUILT|ma/quantlib.py:def kelly;ma/cio.py:def size|Per-trade size is quarter-Kelly on the evidence-weighted posterior edge, not the backtest claim: full Kelly on a noisy edge overbets.
B1.1.2|BUILT|ma/cio.py:def size;ma/construct.py:def fractional_kelly|0.25x per trade (cio); book-level c * inverse(Sigma) * mu added in construct (not wired).
B1.1.3|TESTED|st/factory.py:XS_MOM;st/library.py:MOM_12_1|factory:XS_MOM
B1.1.4|TESTED|st/factory.py:IDX_TSMOM;ma/agents.py:class TsMomFut|factory:IDX_TSMOM
B1.1.5|BUILT|ma/agents.py:class PairsFut|Pairs are selected by cointegration, not price distance (distance pairs have decayed since Gatev et al.); PAIRS_FUT's probation was withdrawn by the review for lack of evidence.
B1.1.6|BUILT|ma/quantlib.py:def engle_granger|Engle-Granger for two legs; Johansen adds nothing for pairs and is not needed until baskets of 3+ cointegrated names.
B1.1.7|ADDED|ma/quantlib.py:def ou_fit|Exact AR(1) discretisation: kappa, mu, equilibrium sigma, half-life and the current z-score of a spread. For PAIRS_FUT entry thresholds and holding periods.
B1.1.8|TESTED|st/factory.py:RESID_REV;ma/agents.py:class ResidRev|factory:RESID_REV
B1.1.9|DISCARD||PCA residuals model the same short-term residual reversal as RESID_REV, which decayed (latest-half t below 2 in both universes): a new variant of a fading effect only adds a trial.
B1.1.10|BUILT|ma/agents.py:class VrpCondor|Sells iron condors when implied vol exceeds the GARCH forecast. No backtest exists (no IV history); the review withdrew its probation.
B1.1.11|DISCARD||Dispersion needs index and constituent IV history (none) and ~20 stock-option lots per side; at ₹50 L lot sizes and four-leg costs consume the premium.
B1.1.12|BUILT|ma/agents.py:class LongVol;ma/fund.py:def _hedge|LONG_VOL buys straddles when IV is cheap against GARCH; the hedger rebalances delta on a 0.6-lot band, which is gamma scalping.
B1.1.13|DISCARD||@FI
B1.1.14|BUILT|ma/agents.py:class CalSpread;ma/quantlib.py:def calendar_mispricing|Calendar-spread and cost-of-carry agents trade the futures term structure.
B1.1.15|ROADMAP||Needs a point-in-time results calendar and earnings surprises (estimates are paid data). Factory family EVENT_DRIFT is registered as NO DATA so it already counts as a trial.
B1.1.16|DISCARD||@SECONDS
B1.1.17|DISCARD||Cash-futures and index-stock lead-lag in India lasts milliseconds. @HFT
B1.1.18|ROADMAP||NSE index reconstitutions are announced weeks ahead and passive flows are growing; needs a history of announcements with dates.
B1.1.19|DISCARD||The Indian convertible market is tiny and illiquid; no data.
B1.1.20|DISCARD||Few Indian cash deals, long NCLT timelines and SEBI open offers; no deal database.
B1.1.21|ROADMAP||@FUND
B1.1.22|TESTED|st/factory.py:LOW_VOL|factory:LOW_VOL
B1.1.23|BUILT|ma/agents.py:class CalSpread|Near vs next-month futures against their cost-of-carry value.
B1.1.24|TESTED|st/factory.py:OVERNIGHT;st/factory.py:TOM;st/factory.py:PRE_HOLIDAY|factory:OVERNIGHT
B1.1.25|DISCARD||@CRYPTO
B1.2.1|BUILT|ts/test_factory.py:test_signals_are_point_in_time;st/factory.py:calendar_weights|Every factory signal is tested point in time; one session of implementation lag; the gap-reversal same-print fill was caught and disabled.
B1.2.2|ROADMAP||NOT met: the universe is today's F&O list. Needs F&O membership history (NSE circulars) and delisted prices. Every result states the caveat.
B1.2.3|BUILT|st/factory.py:calendar_weights;ma/lab.py:excess|Prices and the exchange calendar are point in time; fundamentals and index membership are not (roadmap).
B1.2.4|BUILT|ma/rl.py:def validate_gate;fl/catalog.py:"split.walk"|Walk-forward 70/30 validation for every learner; walk-forward splits in the studio.
B1.2.5|BUILT|fl/ops_features.py:def _embargo;fl/catalog.py:"split.walk"|Walk-forward folds with purging by the label horizon.
B1.2.6|BUILT|fl/ops_features.py:def _embargo|Embargo defaults to the label horizon.
B1.2.7|ROADMAP|ma/evidence.py:def pbo_cscv|CSCV (the same combinatorial split) is built and gates the factory through PBO; full CPCV backtest paths are worth adding once a model is worth selecting.
B1.2.8|BUILT|ma/evidence.py:def deflated_sharpe|Gates the factory with the trial count of the whole registry.
B1.2.9|BUILT|ma/evidence.py:def pbo_cscv|Per factory family.
B1.2.10|ADDED|ma/perf.py:def sign_flip_pvalue|Sign-flip permutation test of a mean return (no distribution assumed).
B1.2.11|BUILT|ts/test_factory.py:test_a_planted_momentum_edge_is_found|Synthetic panels with planted edges and pure noise check that the gates find the one and reject the other.
B1.2.12|BUILT|fl/catalog.py:"label.barrier"|Triple-barrier labels in the studio; every lab trade has a stop, a target and a time exit.
B1.2.13|TESTED|ma/ml.py:def train|Meta-label model: AUC 0.518, switched off for sizing.
B1.2.14|DISCARD||@TICKS Dollar bars rebuilt from 1-minute bars add little.
B1.2.15|DISCARD||Features are returns and ranks (already stationary); fractional differencing helps price-level features, and no representation fix creates IC from 0.01.
B1.2.16|BUILT|st/factory.py:def registry;ma/evidence.py:def hlz_hurdle|Every variant is registered and counted, including those without data; t hurdle = max(3, Bonferroni).
B1.2.17|BUILT|ma/rl.py:def context|Trend and VIX regime labels are context for the RL gate; defensive mode halves size after day losses.
B1.2.18|BUILT|ma/costs.py:def fill_price|Fills cross the quote when one exists, else pay the slippage schedule; stops pay extra.
B1.2.19|ADDED|ma/execution.py:def impact_bps;ma/costs.py:impact_bps|Square-root law (Y = 1, 20-day ADV, 60-day vol) on taker fills and in the pre-trade cost estimate; arbitrage edges are net of it.
B1.2.20|BUILT|ma/construct.py:shortable|Overnight shorts only through stock futures; cash shorts are intraday (MIS). @NOSHORT
B1.2.21|BUILT|nb/MASTER_AI_Colab.py:def total_return_adjust|Dhan candles are split/bonus adjusted, not dividend adjusted; the trainer applies a total-return adjustment, the factory states the bias.
B1.2.22|ADDED|ma/perf.py:def min_backtest_length|Years of data needed before N trials stop producing a lucky Sharpe ratio.
B1.2.23|ADDED|st/factory.py:FAMILIES|Each family is a parameter grid; family PBO measures how fragile the best cell is.
B1.2.24|ADDED|ma/quantlib.py:def synthetic_shift|Parity locks are now priced on one consistent snapshot; the old mix of live future and 25-s-old options created up to ₹590 a lot of fake lock.
B1.2.25|BUILT|ma/governor.py:SHADOW|Every agent starts in a shadow book; capital follows only an always-valid record.
B1.3.1|BUILT|ma/cio.py:def size|Risk per trade is set in R = stop distance (ATR-based), so size already falls as volatility rises.
B1.3.2|BUILT|ma/cio.py:def size;ma/construct.py:def erc_weights|Same mechanism as volatility targeting per trade; ERC as the book-level baseline.
B1.3.3|ADDED|ma/construct.py:def erc_weights|Equal risk contribution (not wired: no portfolio of validated signals to allocate between yet).
B1.3.4|ADDED|ma/construct.py:def hrp_weights|Hierarchical risk parity (not wired).
B1.3.5|ADDED|ma/construct.py:def long_short|max alpha'w - (lambda/2) w'Sigma w with dollar and beta neutrality, name caps and short-ability (not wired: no validated alphas to feed it).
B1.3.6|ADDED|ma/construct.py:def ledoit_wolf|Shrinkage covariance.
B1.3.7|DISCARD||Black-Litterman blends views with an equilibrium; the fund has no validated views and no market-cap equilibrium for a long/short F&O book. Revisit with two or more independent candidates.
B1.3.8|BUILT|ma/quantlib.py:def var_es_hist;ma/quantlib.py:def var_es_normal;ma/risk.py:def portfolio_var|Historical and parametric VaR with full option repricing; Monte Carlo VaR uses VIX shocks.
B1.3.9|BUILT|ma/quantlib.py:def var_es_hist|Expected shortfall beside VaR for all three methods on the Risk tab; the Euler split of ES by underlying was added in the review.
B1.3.10|ADDED|ma/perf.py:def cornish_fisher_var|Shown on the Risk tab for the stock book.
B1.3.11|ADDED|ma/perf.py:def sharpe|Fund tear sheet on the Evidence tab.
B1.3.12|ADDED|ma/perf.py:def sortino|
B1.3.13|ADDED|ma/perf.py:def calmar|
B1.3.14|ADDED|ma/perf.py:def drawdowns|Ulcer index with drawdown depth, duration and recovery.
B1.3.15|ADDED|ma/perf.py:def tail_ratio|
B1.3.16|ADDED|ma/construct.py:def long_short|Beta and dollar neutrality; Barra-style style factors need fundamentals (roadmap).
B1.3.17|BUILT|ma/fund.py:def _hedge;ma/construct.py:def long_short|The hedger keeps beta inside a band with index futures; the constructor solves both neutralities.
B1.3.18|BUILT|nx/indicators.py:def atr|Agents set stops in ATR multiples.
B1.3.19|BUILT|ma/fund.py:def _check_halts|Daily loss stop (2.5% of NAV) and a 15% drawdown halt; no broker kill switch (prohibited), the fund halts itself.
B1.3.20|BUILT|ma/risk.py:max_gross|Gross 4x NAV, margin use 80%.
B1.3.21|BUILT|ma/fund.py:def _concentration_cap|25% of NAV per underlying; sector gross now shown on the Risk tab.
B1.3.22|ADDED|ma/execution.py:def days_to_liquidate;ma/execution.py:def liquidity_cap|Entry capped at 2% of ADV; days to liquidate at 20% participation on the Risk tab.
B1.3.23|BUILT|ma/quantlib.py:def garch11_fit|Drives VRP_CONDOR and LONG_VOL; HAR-RV added beside it.
B1.3.24|DISCARD||With about 40 positions and daily data a fitted copula's tail parameter is mostly noise; crisis replay and empirical ES capture joint tails without a parametric copula.
B1.3.25|ADDED|ma/perf.py:def tearsheet|CAPM split of the fund's daily return into beta x NIFTY and alpha; P&L by agent. Brinson needs sector benchmark weights (roadmap).
B1.4.1|BUILT|nx/microstructure.py:def book_metrics;nx/depth.py:class DepthService|20-level depth on the board; not a signal for the fund.
B1.4.2|DISCARD||@TICKS
B1.4.3|BUILT|ma/execution.py:def traded_through|A resting paper order fills only when the market trades through it, the simplest honest model of adverse selection.
B1.4.4|DISCARD||@ALGO
B1.4.5|DISCARD||@ALGO
B1.4.6|BUILT|ma/execution.py:def shortfall_bps|Implementation shortfall is measured on every fill (the algo itself is @PAPER).
B1.4.7|BUILT|ma/execution.py:PCT_BAR_VOL|Participation cap of 10% of 5-minute volume.
B1.4.8|DISCARD||@ALGO
B1.4.9|DISCARD||@PAPER
B1.4.10|DISCARD||NSE has no dark pools (only a block-deal window).
B1.4.11|DISCARD||One venue matters for F&O (NSE). @PAPER
B1.4.12|DISCARD||NSE has no maker-taker rebates.
B1.4.13|DISCARD||@HFT
B1.4.14|BUILT|nx/microstructure.py:def imbalance|Displayed on the board; not a fund signal. @SECONDS
B1.4.15|DISCARD||@SECONDS
B1.4.16|DISCARD||@TICKS
B1.4.17|DISCARD||@SURV
B1.4.18|DISCARD||@PAPER
B1.4.19|DISCARD||@PAPER
B1.4.20|DISCARD||NSE equities have no closing auction: the close is the 30-minute VWAP (15:00-15:30). This matters for the factory: an "overnight" return from the official close includes that VWAP gap (mean 30 bp from the last trade).
B1.4.21|BUILT|ma/execution.py:def summarize_orders|Execution tab: shortfall by order kind.
B1.4.22|BUILT|ma/execution.py:def summarize_orders|Passive, taker and escalated fills are attributed separately.
B1.4.23|DISCARD||@HFT
B1.4.24|DISCARD||Market making needs exchange-grade latency and quote obligations. @HFT
B1.4.25|BUILT|ma/fund.py:def _risk_check;ma/governor.py:def gate|Margin, gross, concentration, VaR and vega checks before every paper order.
B2.1.1|BUILT|nb/MASTER_AI_Colab.py:xgboost;fl/catalog.py:"xgboost"|
B2.1.2|BUILT|nb/MASTER_AI_Colab.py:lightgbm;fl/catalog.py:"lightgbm"|
B2.1.3|DISCARD||A third GBM library adds nothing beside XGBoost and LightGBM. @SIGNAL
B2.1.4|BUILT|fl/catalog.py:"random_forest"|
B2.1.5|BUILT|fl/catalog.py:"lasso"|
B2.1.6|BUILT|fl/catalog.py:"ridge"|
B2.1.7|BUILT|fl/catalog.py:"elasticnet"|
B2.1.8|DISCARD||Kernel SVMs scale poorly to panels of 10^6 rows and are dominated by boosted trees on tabular data.
B2.1.9|DISCARD||Regime labels are only context; a filtered HMM state lags the same trend and VIX information, and no strategy's edge has been shown to depend on regime.
B2.1.10|DISCARD||Same reason as HMM regimes.
B2.1.11|ADDED|ma/construct.py:def hrp_weights|Single-linkage clustering inside HRP.
B2.1.12|ADDED|ma/risk.py:def correlation_eigen|Eigen-decomposition of the book's correlation: absorption ratio and effective number of bets (Risk tab).
B2.1.13|DISCARD||No use beyond PCA for this book.
B2.1.14|DISCARD|fl/catalog.py:"eval.importance"|Gain, coefficient and permutation importance are built; SHAP adds detail to models that have no edge.
B2.1.15|BUILT|fl/catalog.py:"eval.importance"|Permutation importance is MDA; gain is MDI.
B2.1.16|DISCARD||Selecting among features with IC near 0.01 selects noise; walk-forward permutation importance suffices.
B2.1.17|DISCARD|fl/catalog.py:"ml.automl"|Heavy hyperparameter search on a signal with IC near 0.01 overfits the validation block; the studio's AutoML ranks a small model zoo instead.
B2.1.18|ROADMAP||Overlapping H-day labels in the Colab trainer should be weighted by uniqueness; the evaluation already corrects with clustered and Newey-West t.
B2.1.19|DISCARD||Covered by Newey-West and session-clustered inference.
B2.1.20|BUILT|ma/ml.py:def reliability|Calibration curves and Brier score for the meta-label model.
B2.1.21|BUILT|ma/rl.py:class LinTS|Bayesian linear regression updated after every live and shadow trade.
B2.1.22|ADDED|ma/evidence.py:def always_valid_fail;ma/evidence.py:def cusum_down|Decay detection on live records: an always-valid losing bar retires an agent; CUSUM is shown as an early warning.
B2.1.23|BUILT|fl/catalog.py:"ml.ensemble"|
B2.1.24|DISCARD||Stops and targets come from ATR; return quantiles forecast with IC near 0.01 are noise.
B2.1.25|BUILT|fl/catalog.py:"prep.normalize"|Cross-sectional ranks in the studio and the factory.
B2.2.1|BUILT|fl/catalog.py:"nn.dense"|A studio node, not used by the fund. @DL
B2.2.2|BUILT|fl/catalog.py:"nn.conv1d"|A studio node, not used by the fund. @DL
B2.2.3|DISCARD||@DL
B2.2.4|BUILT|fl/catalog.py:"nn.lstm"|A studio node, not used by the fund. @DL
B2.2.5|BUILT|fl/catalog.py:"nn.gru"|A studio node, not used by the fund. @DL
B2.2.6|DISCARD||@DL
B2.2.7|DISCARD||@DL
B2.2.8|DISCARD||@DL
B2.2.9|DISCARD||@DL
B2.2.10|DISCARD||Needs tick-level order books. @HFT
B2.2.11|DISCARD||@DL
B2.2.12|DISCARD||@DL
B2.2.13|DISCARD||Synthetic market data from a GAN tests nothing a planted-edge panel does not; generated paths cannot validate an edge.
B2.2.14|DISCARD||Same as TimeGAN.
B2.2.15|DISCARD||@DL
B2.2.16|DISCARD||@DL
B2.2.17|DISCARD||Deep hedging pays for illiquid or exotic books; liquid index options with a 0.6-lot band hedger do not need it, and it needs a simulator calibrated to Indian option dynamics.
B2.2.18|DISCARD||@DL
B2.2.19|DISCARD||@DL
B2.2.20|DISCARD||@SIGNAL
B2.2.21|BUILT|fl/catalog.py:"nn.dropout"|Studio training hygiene.
B2.2.22|BUILT|fl/catalog.py:"nn.train"|Studio training hygiene.
B2.2.23|BUILT|fl/catalog.py:"nn.train"|Studio training hygiene.
B2.2.24|BUILT|fl/catalog.py:"nn.norm"|LayerNorm or BatchNorm in the studio.
B2.2.25|DISCARD||@DL
B2.3.1|BUILT|ma/rl.py:def learn_policy|The exit policy is an optimal-stopping MDP solved by Monte-Carlo policy iteration on logged paths.
B2.3.2|DISCARD||A few trades a day: tabular policy iteration is exact for stopping (prices do not depend on the action) and is validated out of sample; a deep Q-network would memorise noise.
B2.3.3|DISCARD||Same as DQN (and the US PPO notebook is not to be run).
B2.3.4|DISCARD||Same as DQN.
B2.3.5|DISCARD||Same as DQN.
B2.3.6|DISCARD||The agents do not interact through prices (a paper price-taker); multi-agent RL models strategic interaction that does not exist here.
B2.3.7|DISCARD||Rewards are net R after costs per trade; a differential Sharpe reward suits continuous position policies the fund does not run.
B2.3.8|BUILT|ma/rl.py:def train_validate|Learned offline from logged paths with exact counterfactual evaluation; conservative Q-learning solves a problem (extrapolation error) that exact evaluation avoids.
B2.3.9|DISCARD||No expert to infer a reward from.
B2.3.10|TESTED|fl/catalog.py:"nlp.sentiment"|FinBERT sentiment tested in NEXUS Alpha E28 and E29b: not kept (no out-of-sample gain).
B2.3.11|TESTED|ma/llm.py:class LlmCio|LLM-derived factors rejected in MAOIE H6; the LLM is used as a reviewer with read-only tools, never as a signal.
B2.3.12|BUILT|ma/rag.py:class BM25|BM25 retrieval over the fund's own journal and research for the LLM reviewer.
B2.3.13|BUILT|fl/catalog.py:"nlp.embed";fl/catalog.py:"nlp.event_study"|Studio nodes; tested null as an alpha source.
B2.3.14|DISCARD||@ALT
B2.3.15|DISCARD||Indian filings do not disclose major customers the way US 10-Ks do. @ALT
B2.3.16|DISCARD||@ALT
B2.3.17|DISCARD||@ALT
B2.3.18|DISCARD||@HFT
B2.3.19|DISCARD||The shadow book is the fund's counterfactual for its decisions (what a refused or licensed trade would have done); double ML adds nothing measurable at these sample sizes.
B2.3.20|DISCARD||Daily lead-lag among Indian stocks is weak, and intraday lead-lag is a latency game.
B2.3.21|DISCARD||Pattern matching with no out-of-sample evidence. @FOLK
B2.3.22|DISCARD||No evidence it adds to returns or risk measurement here.
B2.3.23|DISCARD||A smoothing transform; no source of signal.
B2.3.24|ADDED|ma/quantlib.py:def kalman_beta|Random-walk hedge ratio, filtered with data up to each day; beats a static beta out of sample on a drifting ratio (test). Not wired into the hedger until it beats the Blume-adjusted OLS beta on the fund's own book.
B2.3.25|DISCARD||Kalman is enough for linear-Gaussian hedge ratios.
B2.4.1|DISCARD||Dhan's WebSocket is the feed; ITCH/OUCH are exchange member protocols. @HFT
B2.4.2|DISCARD||No FIX access for retail on Dhan. @PAPER
B2.4.3|DISCARD||@SMALL
B2.4.4|DISCARD||Compressed numpy arrays load the 17-year export in under 2 s. @SMALL
B2.4.5|BUILT|st/factory.py:def backtest;st/sim.py:def replay_event|Vectorised factory for screening, event-driven replay (stops, targets, intraday exits) for the lab.
B2.4.6|DISCARD||@SMALL
B2.4.7|DISCARD||@SMALL
B2.4.8|BUILT|ma/lab.py:reg.before|Lab features join the market regime as of the day before each trade.
B2.4.9|DISCARD||@HFT
B2.4.10|DISCARD||@HFT
B2.4.11|DISCARD||@HFT
B2.4.12|DISCARD||@HFT
B2.4.13|DISCARD||@HFT
B2.4.14|DISCARD||@HFT
B2.4.15|DISCARD||Inference is not the bottleneck (a few predictions a minute).
B2.4.16|DISCARD||Same.
B2.4.17|DISCARD||Colab GPUs are enough for the trainer; the nightly retrain runs on CPU.
B2.4.18|BUILT|st/factory.py:def registry;ma/fund.py:def models_view|The trial registry and the lab and model views are the experiment record; MLflow adds no evidence.
B2.4.19|BUILT|sc/test.ps1:pytest|pytest, tsc, vitest, build, Playwright and the secret scan on every change; every formula has a test.
B2.4.20|BUILT|sc/ops/tt_watchdog.ps1:health|Health endpoint polled by the watchdog, logs in data/logs.
B2.4.21|BUILT|sc/ops/tt_watchdog.ps1:watchdog.log;ma/fund.py:def _check_halts|Task Scheduler watchdog restarts the gateway; the fund halts itself on loss limits.
B2.4.22|BUILT|ts/test_masterai_review.py:restart|Restart tests reload state from SQLite; ledger reconciliation now checks the state every day.
B2.4.23|DISCARD||One Windows host under Task Scheduler. @SMALL
B2.4.24|DISCARD||@HFT
B2.4.25|ADDED|ma/reconcile.py:def chain|SHA-256 chain over every fill; the head is sealed at each IST day roll, so a rewritten fill changes every later head.
S1.1.1|ROADMAP||@FUND
S1.1.2|ROADMAP||@FUND
S1.1.3|ROADMAP||Needs shares-outstanding history and buyback dates (corporate-action master).
S1.1.4|ROADMAP||India has no cash short-interest reporting; NSE publishes SLB and F&O open interest. FUT_OI uses live OI; the factory family OI_POSITIONING waits for OI history.
S1.1.5|ROADMAP||India's equivalent of Form 4 is the SEBI PIT Regulation 7 disclosure on NSE and BSE: needs a dated historical scrape.
S1.1.6|ROADMAP||Analyst estimates are paid data.
S1.1.7|ROADMAP||Needs a results calendar and estimates (as PEAD).
S1.1.8|DISCARD||Few Indian firms report R&D in usable detail; the universe of R&D-intensive names is tiny.
S1.1.9|ROADMAP||@FUND
S1.1.10|TESTED|st/factory.py:LOW_VOL;st/library.py:LOW_VOL|factory:LOW_VOL
S1.1.11|TESTED|st/factory.py:IVOL|factory:IVOL
S1.1.12|TESTED|st/factory.py:HIGH_52W;st/library.py:BREAKOUT_52W|factory:HIGH_52W
S1.1.13|TESTED|st/factory.py:IND_MOM;st/library.py:SECTOR_ROT|factory:IND_MOM
S1.1.14|DISCARD||@ALT
S1.1.15|DISCARD||No segment data. @ALT
S1.1.16|TESTED|st/factory.py:ST_REV|factory:ST_REV
S1.1.17|TESTED|st/factory.py:TOM|factory:TOM
S1.1.18|TESTED|st/factory.py:PRE_HOLIDAY|factory:PRE_HOLIDAY
S1.1.19|TESTED|st/factory.py:OVERNIGHT;st/factory.py:GAP_REV|factory:OVERNIGHT
S1.1.20|ROADMAP||13F is US-only; India's analogue is the monthly mutual-fund portfolio disclosure, which needs a dated scrape.
S1.1.21|DISCARD||Dividends are taxed at the slab rate in India since 2020, so dividend capture loses for a taxable fund; the ex-date drop is also a known bias in the (not dividend-adjusted) price data.
S1.1.22|DISCARD||About ten Indian demergers a year and no event database.
S1.1.23|DISCARD||Indian DVR shares are essentially gone (Tata Motors DVR was cancelled in 2024).
S1.1.24|DISCARD||ADRs are not two-way fungible for Indian stocks and the fund cannot trade US hours or FX.
S1.1.25|ROADMAP||Needs a corporate-action master with announcement dates.
S1.2.1|ROADMAP||@OPTHIST Live smiles are on the Options page.
S1.2.2|BUILT|ma/agents.py:class ParityArb;ma/quantlib.py:def parity_locks|Fixed in the review: locks priced on one consistent snapshot (synthetic_shift).
S1.2.3|DISCARD||A box is four option legs of charges for a rate the index future already implies; PARITY_ARB trades the same relation with three legs.
S1.2.4|DISCARD||@COST4
S1.2.5|ROADMAP||Needs a results calendar and stock-option IV history; Indian stock options are illiquid away from the money.
S1.2.6|DISCARD|ma/agents.py:class LongVol|@COST4 LONG_VOL's straddle already takes the same long-gamma bet with two legs instead of four.
S1.2.7|DISCARD||@COST4
S1.2.8|DISCARD||@COST4
S1.2.9|DISCARD||@COST4 A naked short put also carries SPAN-heavy tail risk.
S1.2.10|DISCARD||@COST4
S1.2.11|DISCARD||Long-dated Indian options are thin; a future is the cheaper delta.
S1.2.12|DISCARD||A skew bet without IV history. @OPTHIST
S1.2.13|DISCARD||An FX-exotics pricing method; listed index options are priced from their own quotes.
S1.2.14|ADDED|ma/quantlib.py:def variance_strip|Model-free implied variance from the chain (the India VIX formula), for measuring the variance risk premium; the swap itself does not trade in India.
S1.2.15|DISCARD||@NOINST
S1.2.16|DISCARD||SEBI's 2024 study found 9 in 10 retail F&O traders lose; expiry-day gamma books on a retail API pay STT and spreads every few minutes for a negative expectation.
S1.2.17|DISCARD||Pinning is weak at NSE index strikes and ITM options pay STT at settlement.
S1.2.18|DISCARD||@EURO
S1.2.19|DISCARD||@NOINST
S1.2.20|DISCARD||@NOINST
S1.2.21|DISCARD||@NOINST
S1.2.22|DISCARD||No leveraged volatility products trade in India.
S1.2.23|DISCARD||@COST4
S1.2.24|DISCARD||A synthetic long costs two option legs of STT and spread for the delta one future gives.
S1.2.25|DISCARD||@OPTHIST
S1.3.1|BUILT|ma/agents.py:class CarryArb;ma/quantlib.py:def fair_futures|Stock cash-and-carry with every charge priced at entry; an index basket of 50 stocks costs more than the basis pays.
S1.3.2|DISCARD||@NOSHORT
S1.3.3|BUILT|ma/agents.py:class CalSpread|Near vs next-month futures against their cost-of-carry value (CAL_SPREAD).
S1.3.4|DISCARD||@NOINST
S1.3.5|BUILT|ma/quantlib.py:def implied_carry|The futures basis implies the dividend and financing rate used by CARRY_ARB.
S1.3.6|ROADMAP||NIFTY against BANKNIFTY futures is testable on the 157 index series; a single pair adds a trial with a low prior.
S1.3.7|BUILT|st/library.py:SECTOR_ROT|Monthly sector rotation in stocks (India has few sector futures).
S1.3.8|DISCARD||@NOINST
S1.3.9|DISCARD||@NOINST
S1.3.10|BUILT|st/library.py:ORB|Opening-range breakout on stocks; lab verdict on the Lab tab.
S1.3.11|DISCARD||@FOLK
S1.3.12|DISCARD||@TICKS
S1.3.13|DISCARD||@FOLK
S1.3.14|DISCARD||GIFT Nifty trades through the night and is priced into NIFTY's opening print; no trade sits between the cause and the open.
S1.3.15|DISCARD||No closing auction in NSE equities (the close is the 30-minute VWAP).
S1.3.16|DISCARD||The US session is priced into the NIFTY open through GIFT Nifty.
S1.3.17|DISCARD||Creation and redemption are for authorised participants; Indian ETF premiums are small and the ETFs thin.
S1.3.18|DISCARD||Offshore country futures are out of scope.
S1.3.19|BUILT|ma/fund.py:def _hedge|The same index-futures overlay is used to set the book's beta.
S1.3.20|DISCARD||Portable alpha needs an alpha source; none passes the gates on liquid names today.
S1.3.21|BUILT|st/library.py:VWAP_REV|Lab verdict on the Lab tab.
S1.3.22|DISCARD||@FOLK
S1.3.23|DISCARD||@US
S1.3.24|DISCARD||@FOLK
S1.3.25|DISCARD||Donchian and Supertrend breakouts are time-series momentum with another filter (IDX_TSMOM, BREAKOUT_52W tested); variants only raise the trial count.
S1.4.1|BUILT|ma/fund.py:def _hedge|Delta band 0.6 lot.
S1.4.2|DISCARD|ma/risk.py:def greeks;ma/risk.py:max_short_vega|Gamma and vega are measured and capped (built); neutralising them would mean more option trades, each paying STT and spread, for a small listed book.
S1.4.3|DISCARD||Charm moves delta slowly and the band hedger catches it at the open; vanna matters for large vega books (capped at 0.4% of NAV per vol point).
S1.4.4|DISCARD||Second-order for a small listed-option book.
S1.4.5|DISCARD||@OPTHIST
S1.4.6|BUILT|ma/quantlib.py:def min_variance_hedge|Shown on the Risk tab against NIFTY and BANKNIFTY futures.
S1.4.7|BUILT|ma/quantlib.py:def beta_hedge_contracts|Stock books hedged with index futures through Blume-adjusted betas.
S1.4.8|DISCARD||@OPTHIST The drawdown halt and VaR limit cap tails without paying for puts.
S1.4.9|DISCARD||Same as the collar.
S1.4.10|ADDED|ma/quantlib.py:def kalman_beta|Estimator ready; not wired until it beats the static beta on the fund's own book.
S1.4.11|ADDED|ma/construct.py:def long_short|Beta-orthogonal weights; style factors need fundamentals.
S1.4.12|ROADMAP||Needs the NSE board-meeting calendar: no new entries into a stock on its results day.
S1.4.13|ROADMAP||A paper fill at a circuit limit should fail (no counterparty); needs the day's price band from the quote or master.
S1.4.14|ADDED|ma/execution.py:def impact_bps;ma/fund.py:lvar_extra_inr|Liquidity-adjusted VaR: VaR plus the impact cost of liquidating every stock leg (Risk tab).
S1.4.15|ADDED|ma/risk.py:def es_contributions|Euler split of ES by underlying (Risk tab).
S1.4.16|ADDED|ma/risk.py:def replay_episodes|Today's book through ten Indian episodes 2011-2024 (COVID 2020: NIFTY -37%); 1987/2000/2008 predate the 2010 export.
S1.4.17|DISCARD||India has no VVIX, and India VIX is missing from the long export.
S1.4.18|ADDED|ma/risk.py:def replay_episodes;ma/risk.py:def correlation_eigen|Replay moves every stock by beta x NIFTY (correlation one); the absorption ratio shows how much the book already moves as one.
S1.4.19|BUILT|ma/costs.py:def future_margin;ma/costs.py:def short_option_margin|SPAN-style margins; margin use capped at 80% of NAV.
S1.4.20|DISCARD||No SLB positions.
S1.4.21|BUILT|ma/governor.py:soft_stop;ma/governor.py:hard_stop|Day loss 0.75%: defensive; 1.25%: arbitrage only; 2.5%: halt; an agent stops after -1.5R in a day.
S1.4.22|BUILT|ma/risk.py:max_short_vega|Vega cap; delta held by the hedger.
S1.4.23|BUILT|ma/rl.py:def should_exit|No fixed trailing stop: the exit-policy learner (its state includes R given back from the best point) learns when to lock profit, and is adopted only when it beats the agent's own exits out of sample at the family hurdle.
S1.4.24|BUILT|ma/governor.py:PROBATION_RISK|Risk per trade by licence (0.1% of NAV on probation) and turnover budgets.
S1.4.25|ADDED|ma/risk.py:def es_contributions|ES split plus P&L by agent; Brinson needs a sector benchmark (roadmap).
S2.1.1|BUILT|nx/options.py:def bs_price|Closed form: a PDE solver is unnecessary for European options.
S2.1.2|DISCARD||@EURO
S2.1.3|DISCARD||Closed forms exist for every listed product the fund trades.
S2.1.4|DISCARD||No path-dependent products.
S2.1.5|DISCARD||No path-dependent products.
S2.1.6|DISCARD||No path-dependent products.
S2.1.7|DISCARD||@OPTHIST Each option is marked at its own implied vol (sticky strike), which listed quotes give directly.
S2.1.8|DISCARD||SVI is the one smile model worth adding (roadmap).
S2.1.9|DISCARD||Local vol prices exotics; the fund trades listed vanillas.
S2.1.10|ROADMAP||Fit a per-expiry SVI smile from the live chain to reprice strikes without quotes in stress tests; today each leg keeps its own IV.
S2.1.11|DISCARD||Per-expiry SVI is enough with two or three liquid expiries.
S2.1.12|DISCARD||No model needs Fourier pricing.
S2.1.13|DISCARD||Same.
S2.1.14|DISCARD||Greeks are analytic.
S2.1.15|DISCARD||@EURO
S2.1.16|DISCARD||Index options with a continuous yield; the fund does not trade stock options across ex-dates.
S2.1.17|BUILT|ma/quantlib.py:def implied_carry;ma/agents.py:class ParityArb|From the futures basis and from put-call parity.
S2.1.18|ADDED|ma/volest.py:def yang_zhang;ma/volest.py:def garman_klass;ma/volest.py:def parkinson|Range estimators beat close-to-close (test); NIFTY and BANKNIFTY on the Risk tab.
S2.1.19|ADDED|ma/volest.py:def har_rv|Daily, weekly, monthly realised-variance regression; beats a constant out of sample (test).
S2.1.20|DISCARD||A pricing model for exotics and VIX derivatives; no use here.
S2.1.21|DISCARD||Fat tails are handled in risk by Cornish-Fisher, historical ES and crisis replay; no exotic to price.
S2.1.22|DISCARD||Same as Heston.
S2.1.23|DISCARD||Same as Heston.
S2.1.24|ROADMAP||Check that call prices fall and are convex in strike before PARITY_ARB trusts a row: a bad quote looks like an arbitrage.
S2.1.25|DISCARD||Same as SVI.
S2.1.26|DISCARD||No Monte Carlo pricing.
S2.1.27|DISCARD||@EURO
S2.1.28|DISCARD||Dispersion is discarded.
S2.1.29|DISCARD||Pinning is weak at NSE index strikes.
S2.1.30|DISCARD||Closed-form pricing of a few hundred strikes takes milliseconds.
S2.2.1|DISCARD||@SIGNAL
S2.2.2|DISCARD|fl/catalog.py:"eval.ic"|IC is built as the studio's evaluation metric; as a training loss it does not create signal. @SIGNAL
S2.2.3|BUILT|ma/lab.py:excess|Lab verdicts use R in excess of NIFTY; the factory gates on beta.
S2.2.4|DISCARD||Thousands of generated formulas push the multiple-testing hurdle to t > 4-5; 17 years of Indian daily data cannot clear it honestly.
S2.2.5|DISCARD||@DL
S2.2.6|DISCARD||@DL
S2.2.7|DISCARD||@ALT
S2.2.8|DISCARD||@DL
S2.2.9|DISCARD||@DL Zero-shot forecasters have shown no out-of-sample skill at the sign of daily returns.
S2.2.10|DISCARD||@DL
S2.2.11|DISCARD||@DL
S2.2.12|ROADMAP||A cheap check for the Colab trainer: can a classifier tell the training window from the test window?
S2.2.13|DISCARD||@SIGNAL
S2.2.14|DISCARD||@DL
S2.2.15|DISCARD||Same as double ML above.
S2.2.16|ROADMAP||Useful for index-inclusion event studies once the announcement history exists.
S2.2.17|DISCARD||The AUC confidence interval and always-valid bounds already quantify the uncertainty that matters.
S2.2.18|DISCARD|ma/cio.py:def agent_posterior;ma/rl.py:class LinTS|@DL Bayesian uncertainty is already used where it matters: the agents' edge posteriors and the gate's Normal-Inverse-Gamma regression.
S2.2.19|DISCARD||@SIGNAL
S2.2.20|DISCARD||The exit policy already learns when to stop.
S2.2.21|DISCARD||@TICKS
S2.2.22|BUILT|fl/catalog.py:"nlp.to_panel"|Headlines mapped to instrument keys.
S2.2.23|DISCARD||@ALT
S2.2.24|DISCARD||@ALT
S2.2.25|DISCARD||@ALT
S2.2.26|DISCARD||@ALT
S2.2.27|DISCARD||@ALT
S2.2.28|ROADMAP||@OPTHIST Needs per-strike volume and OI history.
S2.2.29|BUILT|ma/rl.py:def gate_validated|The contextual-bandit gate acts only when validated walk-forward at the family hurdle.
S2.2.30|ADDED|ma/governor.py:def review;st/factory.py:last_days|Kill rule (always-valid losing bar), factory recency and last-two-years gates.
S2.3.1|DISCARD||@PAPER
S2.3.2|DISCARD||@ALGO
S2.3.3|DISCARD||@HFT
S2.3.4|DISCARD||The band hedger is adequate for a small listed book.
S2.3.5|DISCARD||Without validated alpha, an RL rebalancer learns to minimise costs, which no-trade bands already do.
S2.3.6|DISCARD||Same as DQN.
S2.3.7|DISCARD||Same as DQN.
S2.3.8|DISCARD||Same as DQN.
S2.3.9|DISCARD||No expert to imitate.
S2.3.10|DISCARD||@HFT
S2.3.11|DISCARD||@HFT
S2.3.12|DISCARD||@PAPER
S2.3.13|DISCARD||@PAPER
S2.3.14|DISCARD||No dark pools in India.
S2.3.15|DISCARD||@HFT
S2.3.16|DISCARD||@TICKS
S2.3.17|BUILT|ma/execution.py:def liquidity_cap|Size capped by ADV and 5-minute volume.
S2.3.18|DISCARD||No closing auction; the pre-open call auction is not used by any agent.
S2.3.19|DISCARD||@ALGO
S2.3.20|ADDED|ma/fund.py:def _est_cost|The pre-trade cost estimate now includes square-root impact and the gate rejects trades whose costs exceed the edge.
S2.3.21|ADDED|ma/quantlib.py:def synthetic_shift|Parity snapshot consistency; option quotes older than 5 minutes can no longer open a trade.
S2.3.22|BUILT|ma/fund.py:def _hedge|Beta through index futures, delta for option books.
S2.3.23|DISCARD||@HFT
S2.3.24|BUILT|ma/rl.py:def train_validate|Safe policy improvement in practice: adopted only if it beats the baseline out of sample at the family hurdle.
S2.3.25|DISCARD||Same as DQN.
S2.3.26|BUILT|ma/governor.py:def gate;ma/fund.py:def _risk_check|Licences, budgets and risk limits mask actions before any learner sees them.
S2.3.27|DISCARD||@HFT
S2.3.28|BUILT|ma/execution.py:PASSIVE_STRUCTURES|Passive limit or marketable order by structure, with escalation on timeout.
S2.3.29|BUILT|ma/execution.py:def summarize_orders|Missed passive fills are recorded beside the fills (what the fund gave up by waiting).
S2.3.30|BUILT|ma/cio.py:def thompson|Thompson-sampled capital multipliers each day.
S2.4.1|DISCARD||@HFT
S2.4.2|DISCARD||@HFT
S2.4.3|DISCARD||Paper fills use trade-through rules; a matching-engine simulator needs order-level data.
S2.4.4|ROADMAP||Symbology is built (Dhan master); corporate-action history is missing and biases dividends, splits and F&O membership.
S2.4.5|ROADMAP||@FUND
S2.4.6|DISCARD||@US
S2.4.7|BUILT|ma/fund.py:refresh_daily_if_behind|The history job catches daily bars Dhan publishes late and backfills gaps.
S2.4.8|DISCARD||@HFT
S2.4.9|DISCARD||@HFT
S2.4.10|DISCARD||@HFT
S2.4.11|DISCARD||@HFT
S2.4.12|DISCARD||@PAPER
S2.4.13|ADDED|ma/reconcile.py:def reconcile|No broker drop copy on paper: the fills table is replayed from the corpus and compared with the book every day.
S2.4.14|BUILT|nx/dhan/endpoints.py:def classify|Every Dhan call passes a read-only allowlist; order endpoints cannot be reached.
S2.4.15|DISCARD||Adding a broker kill-switch endpoint is prohibited. The fund halts itself (B1.3.19).
S2.4.16|DISCARD||@PAPER
S2.4.17|DISCARD||@NOSHORT
S2.4.18|BUILT|ma/risk.py:def greeks;ma/fund.py:def margin_used|Recomputed every risk cycle.
S2.4.19|DISCARD||80 factory trials on 17 years x 214 stocks run in under a minute on one CPU.
S2.4.20|BUILT|ts/test_factory.py:default_rng|Fixed seeds in every test; live Thompson draws are seeded by the date.
S2.4.21|ADDED|ma/risk.py:def data_quality|Flags (never deletes) OHLC inconsistencies, zero volume, 20% jumps and missing sessions (Risk tab).
S2.4.22|BUILT|fl/engine.py:def run|The studio's graph engine.
S2.4.23|DISCARD||Matters for restated fundamentals, which the fund does not have.
S2.4.24|BUILT|ma/governor.py:SHADOW|Shadow, probation, live: the licence ladder is a canary deployment for strategies.
S2.4.25|BUILT|sc/ops/masterai_morning.ps1:MASTER_AI_Colab|Weekday 07:05 retrain; decay triggers retire agents (kill rule).
S2.4.26|DISCARD||@HFT
S2.4.27|DISCARD||@HFT
S2.4.28|BUILT|nx/demo.py:demo|Demo provider and the 500-instrument soak (scripts/perf.ps1).
S2.4.29|DISCARD||@SURV
S2.4.30|ADDED|ma/book.py:def all_fills;ma/reconcile.py:def replay|Fills are an append-only event log; the book is replayed from it every day.
S2.5.1|ADDED|ma/construct.py:def long_short|SLSQP with linear constraints (scipy); a general convex solver is not needed at this size.
S2.5.2|ADDED|ma/construct.py:def round_to_lots|Greedy integer lot rounding within one lot of dollar neutrality, and the NAV needed for every name to get a lot.
S2.5.3|ADDED|ma/construct.py:def ledoit_wolf|Statistical shrinkage; a factor covariance needs fundamentals.
S2.5.4|DISCARD||One horizon (daily) for one book.
S2.5.5|BUILT|ma/risk.py:def portfolio_var;ma/risk.py:def stress|Recomputed off the event loop every risk cycle.
S2.5.6|BUILT|ma/agents.py:class PairsFut|Scans F&O pairs by Engle-Granger.
S2.5.7|DISCARD||The broker applies SPAN; hedge offsets are approximated in trade_margin.
S2.5.8|DISCARD||A paper fund; India has no wash-sale rule.
S2.5.9|ROADMAP||Same as the corporate-action master.
S2.5.10|DISCARD||The futures basis gives the implied dividend; no SLB.
S2.5.11|BUILT|ma/fund.py:def _liq_cap;ma/fund.py:def _impact_bps|ADV caps plus impact-aware costs.
S2.5.12|BUILT|ma/cio.py:def drawdown_scale|Size scales down in drawdown.
S2.5.13|BUILT|ma/governor.py:LICENCES;ma/cio.py:def thompson|23 agents as pods: licences, risk budgets and Thompson multipliers.
S2.5.14|ADDED|ma/risk.py:def correlation_eigen|Absorption ratio: high means diversification has collapsed.
S2.5.15|BUILT|ma/fund.py:def _hedge|
S2.5.16|BUILT|ma/agents.py:expiry_exit_min|Option structures close before expiry at 14:30; nothing is left to settle.
S2.5.17|BUILT|ma/fund.py:def execution_view|
S2.5.18|BUILT|ma/fund.py:def agents_view|Gross, charges and net by agent; the CAPM split is on the Evidence tab.
S2.5.19|BUILT|nx/options.py:def analyze_strategy;ma/agents.py:"PARITY"|Parity, calendar, condor, straddle, pair and basket structures.
S2.5.20|ROADMAP||Needs the NSE board-meeting calendar (as S1.4.12).
S2.5.21|ROADMAP||NSE price bands (circuits) instead of LULD: a paper fill at the band should fail. Needs the band per stock per day.
S2.5.22|BUILT|ma/book.py:def kv_set|All state in SQLite (WAL); restarts tested; ledgers reconciled daily.
S2.5.23|DISCARD||One paper fund.
S2.5.24|BUILT|ma/fund.py:def lab_view|Lab and Factory tabs.
S2.5.25|ROADMAP||PSI on the COLAB_NN features, live against training: worth adding when the model trades.
S2.5.26|BUILT|sc/test.ps1:pytest|Every financial formula has a test; real output is pasted into BUILD_STATUS.
S2.5.27|DISCARD||@HFT
S2.5.28|ADDED|ma/risk.py:def data_quality;ma/evidence.py:R_CLIP|Data-quality flags; R is winsorised before inference.
S2.5.29|ROADMAP||Calibrate the impact prefactor Y from the fund's own shortfall once about 200 taker fills per liquidity bucket exist.
S2.5.30|ADDED|ma/reconcile.py:def reconcile;ma/fund.py:def _seal_ledger|Daily replay of both ledgers with hash-chain seals (Evidence tab).
S3.1.1|BUILT|ma/quantlib.py:def kelly;ma/cio.py:def size|As B1.1.1.
S3.1.2|BUILT|ma/cio.py:def size|As B1.1.2.
S3.1.3|ADDED|ma/construct.py:def long_short|
S3.1.4|DISCARD||As B1.3.7.
S3.1.5|ADDED|ma/construct.py:def erc_weights|
S3.1.6|ADDED|ma/construct.py:def long_short|
S3.1.7|ADDED|ma/evidence.py:def beta_alpha;ma/perf.py:def treynor|Beta and alpha with Newey-West t for every record.
S3.1.8|ROADMAP||@FUND
S3.1.9|ROADMAP||@FUND
S3.1.10|ADDED|ma/construct.py:def hrp_weights|
S3.1.11|BUILT|ma/agents.py:class PairsFut;ma/quantlib.py:def engle_granger|
S3.1.12|TESTED|st/factory.py:RESID_REV;ma/agents.py:class ResidRev|factory:RESID_REV
S3.1.13|TESTED|st/factory.py:XS_MOM|factory:XS_MOM
S3.1.14|TESTED|st/factory.py:ST_REV|factory:ST_REV
S3.1.15|BUILT|ma/cio.py:def size|As B1.3.1.
S3.1.16|DISCARD||A valuation needs analyst inputs; not a systematic signal without point-in-time data.
S3.1.17|DISCARD||Same as DCF.
S3.1.18|DISCARD||As B1.1.20.
S3.1.19|DISCARD||As B1.1.19.
S3.1.20|DISCARD||@FI
S3.1.21|DISCARD|ma/risk.py:def greeks|Greeks are limited, not optimised: optimising them means more option trades and costs.
S3.1.22|BUILT|ma/agents.py:class VrpCondor;ma/volest.py:def yang_zhang|IV against GARCH in the vol agents; range-based realised vol added.
S3.1.23|DISCARD||@ALGO
S3.1.24|BUILT|ma/execution.py:def summarize_orders|
S3.1.25|ADDED|st/factory.py:last_days;ma/evidence.py:def always_valid_fail|Decay is gated in research and killed in live records.
S3.2.26|BUILT|ma/risk.py:def portfolio_var|
S3.2.27|BUILT|ma/quantlib.py:def var_es_hist|
S3.2.28|ADDED|ma/perf.py:def sharpe|
S3.2.29|ADDED|ma/perf.py:def sortino|
S3.2.30|ADDED|ma/perf.py:def calmar|
S3.2.31|ADDED|ma/perf.py:def treynor|None when |beta| < 0.1 (a market-neutral book has no meaningful Treynor ratio).
S3.2.32|ADDED|ma/perf.py:def information_ratio|Against NIFTY.
S3.2.33|ADDED|ma/perf.py:def omega|
S3.2.34|ADDED|ma/perf.py:def drawdowns|The 15% drawdown halt was already built.
S3.2.35|ADDED|ma/perf.py:def drawdowns|Recovery periods and the longest time under water.
S3.2.36|BUILT|ma/risk.py:def stress;ma/risk.py:def portfolio_var|Monte Carlo with VIX shocks; historical replay added (preferred: no assumed distribution).
S3.2.37|ADDED|ma/risk.py:def replay_episodes|
S3.2.38|ADDED|ma/fund.py:by_und_net;ma/risk.py:max_gross|Gross limit was built; net delta per underlying added.
S3.2.39|BUILT|ma/fund.py:def _hedge|Beta band with index futures.
S3.2.40|ADDED|ma/fund.py:by_sector|Gross by sector shown; the per-stock 25% cap is the binding limit.
S3.2.41|ADDED|ma/execution.py:def days_to_liquidate|
S3.2.42|DISCARD||Exchange-traded through NSE Clearing (a CCP); broker credit risk is outside a paper book.
S3.2.43|BUILT|ma/fund.py:def margin_used|Margin use capped at 80% of NAV.
S3.2.44|ADDED|ma/risk.py:def correlation_eigen|
S3.2.45|DISCARD||@OPTHIST The halt and VaR limit cap tails without paying for insurance.
S3.2.46|BUILT|ma/fund.py:def _check_halts|
S3.2.47|ADDED|ma/perf.py:def tearsheet|Market beta and alpha; style factors need fundamentals.
S3.2.48|ADDED|ma/perf.py:def tearsheet;ma/evidence.py:def moments|Skew and kurtosis enter PSR, DSR and Cornish-Fisher VaR.
S3.2.49|DISCARD||No short-interest data in India; futures OI is the proxy (FUT_OI).
"""


def _expand(where: str) -> list[tuple[str, str]]:
    out = []
    for w in filter(None, (x.strip() for x in where.split(";"))):
        path, _, sym = w.partition(":")
        for k, v in PREFIX.items():
            if path.startswith(k):
                path = v + path[len(k):]
                break
        out.append((path, sym))
    return out


@lru_cache(maxsize=1)
def _terms() -> dict[str, dict]:
    return {t["id"]: t for t in json.loads((HERE / "methods_terms.json").read_text(encoding="utf-8"))}


def factory_reference() -> dict | None:
    """The stored factory run (docs/strategies/factory_2026-12-18.json), or None when the file is missing."""
    try:
        return json.loads(FACTORY_REF.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def factory_summary(family: str, ref: dict | None = None) -> str | None:
    """One line per universe: the family's best variant after costs and how many variants passed every gate."""
    ref = ref if ref is not None else factory_reference()
    if not ref:
        return None
    parts = []
    for uni in ("fno", "all"):
        run = ref.get(uni) or {}
        rows = [r for r in run.get("rows", []) if r.get("family") == family]
        if not rows:
            continue
        av = [r for r in rows if r.get("available")]
        if not av:
            parts.append(f"{uni}: no data ({rows[0].get('needs', '')})")
            continue
        best = max(av, key=lambda r: r.get("t_nw") or -99)
        n_pass = sum(1 for r in av if r.get("verdict") == "SHADOW CANDIDATE")
        parts.append(f"{uni} ({run.get('n_stocks')} stocks, {run.get('first')}..{run.get('last')}): {n_pass}/{len(av)} pass; best "
                     f"{best['id']} net {best.get('mean_bps', 0):+.2f} bp/day, t {best.get('t_nw', 0):.2f}"
                     + ("" if best.get("verdict") == "SHADOW CANDIDATE" else f" -> {best.get('why', '')}"))
    return " | ".join(parts) or None


def catalog() -> list[dict]:
    terms = _terms()
    ref = factory_reference()
    out = []
    for line in VERDICTS.strip().splitlines():
        vid, status, where, why = (line.split("|", 3) + ["", "", ""])[:4]
        t = terms.get(vid, {})
        result = None
        if why.startswith("factory:"):
            result = factory_summary(why.split(":", 1)[1], ref)
            why = f"Tested in the strategy factory (family {why.split(':', 1)[1]})."
        elif why.startswith("@"):
            key, _, rest = why[1:].partition(" ")
            why = REASONS.get(key, why) + (" " + rest if rest else "")
        else:
            for key, text in REASONS.items():
                why = why.replace(f"@{key}", text)
        if not why.strip():
            why = {"BUILT": "In the code before the review (see where).", "ADDED": "Added in the review, with tests (see where)."}.get(status, "")
        out.append({"id": vid, "term": t.get("term", vid), "list": t.get("list"), "section": t.get("section"), "status": status,
                    "where": [f"{p}:{s}" if s else p for p, s in _expand(where)], "why": why.strip(), "result": result})
    return out


def methods_view() -> dict:
    rows = catalog()
    counts: dict[str, int] = {}
    for r in rows:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    ref = factory_reference()
    return {"n": len(rows), "counts": counts, "rows": rows, "statuses": list(STATUSES), "reasons": REASONS,
            "factory_ref": None if not ref else {"file": str(FACTORY_REF.relative_to(REPO)).replace("\\", "/"),
                                                 "ran": ref.get("ran"), "n_trials": (ref.get("fno") or {}).get("n_trials")}}
