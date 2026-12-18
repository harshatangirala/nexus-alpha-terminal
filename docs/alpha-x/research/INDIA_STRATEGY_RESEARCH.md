# India strategy research: 14-paper deep dive and strategy selection (Alpha X, 2026-12-03)

Scope change (owner, 2026-12-03): **Indian markets and global economics only; US equities paused.** US work stays as
legacy reproduction (GX-R001) and is not extended.

Per-paper notes with page-level detail: [paper_notes.md](paper_notes.md). Costs below are computed with the dated
schedule `IN-2026-12-03` (`nexus_research.costs.india`, broker-printed rates; NSE's own page not yet confirmed).

---

## 1. What the 14 papers actually establish

Graded by the evidence they contain, not by their titles. A = credible empirical evidence (large sample, costs,
out-of-sample or robustness); B = useful evidence with known gaps; C = method or design guidance, no new evidence;
D = no evidence (primer, payoff tables); F = evidence present but invalid.

| SSRN | Paper | Market / data | Grade | What it gives us |
|---|---|---|---|---|
| 2474755 | Harvey & Liu (2014), Evaluating trading strategies | method | **C (essential)** | Sharpe haircuts for multiple testing (BHY, Holm, Bonferroni); t = SR·√years; OOS caveats |
| 2614233 | Rad, Low & Faff (2016), Pairs trading: distance, cointegration, copula | US CRSP 1962-2014, costs | **A** | 91/85/43 bps/month gross → 38/33/5 net; decay after 2009; works best in crises |
| 384500 | Bushee & Raedy (2005), Implementability of trading strategies | US, impact model | **A** | Momentum, earnings drift, cash-flow value survive real constraints; size and short-term reversal die |
| 2702275 | Packham et al. (2016), Tail-risk protection | DAX futures 2004-2015 OOS | **B+** | GARCH-EVT VaR-spread slope de-risking; lower drawdowns; ~40 bps/yr certainty-equivalent |
| 298092 | Fehle & Zdorovtsov, Large price declines, intraday | US 2000-01, bid/ask | **B** | Average crash reversal < spread; no-news, liquid, very large drops reverse (+1.1% overnight) |
| 3801873 | Bian, Da, He, Lou, Shue & Zhou (2021), Margin trading | China 2015 accounts | **A (mechanism)** | Leverage fire sales, price-limit contagion, downturn-only predictability reverting in ~1 month |
| 1509811 | Duran & Bommarito (2009), Profitable despite costs | US survivors | **F→C** | Survivorship and tuned thresholds invalidate the claim; the correlation-eigenvalue stress screen is a useful idea |
| 4714721 | Cesari & Marzo, Rebalancing | theory | **C** | Optimal rebalancing = no-trade bands; calendar rebalancing wastes costs |
| 3247865 | Kakushadze & Serur (2018), 151 Trading Strategies | catalogue | **C** | The menu: formulas and literature for stocks, ETFs, indexes, volatility, futures, macro |
| 4718616 | Srivastava, Risk management mastery (Indian practitioner) | none | **D/F** | ATR and buffer stops; its probability maths contains errors; no data |
| 4838381 | Prajwal et al., Decision trees for intraday (NIFTY 50) | India 1-min 2022-24 | **F** | No costs, interpolated (future) prices, test-set tuning; Sharpe 5.81 is an artefact |
| 4420232 | Burgess (2023), Arbitrage strategies primer | none | **D** | Vocabulary only; several errors |
| 4894363 | Li (2024), 151 strategies in Python | none | **D** | Payoff formulas for option structures |
| 4896867 | Li & Le Floch (2024), Options in Python | none | **D** | Same, with Black-Scholes calendar valuation |

**Honest bottom line.** The only paper on Indian data is methodologically invalid. No paper in the set
demonstrates an edge in Indian markets. Strategy choice therefore has to rest on (i) mechanisms with strong evidence
elsewhere (momentum, earnings drift, volatility risk premium, tail-risk timing, liquidity provision after forced
selling), (ii) Indian market structure and **Indian costs**, and (iii) our own pre-registered tests on the locked
India data (AX-IN-HIST 2025-01..2026-11, then forward). Harvey & Liu sets the bar: with the number of variants we
will try, a backtest t-statistic below ~3 after costs is not a discovery.

---

## 2. Indian market structure that decides what can work

| Fact | Consequence |
|---|---|
| Delivery round trip ≈ **22-24 bps** in fees (0.1% STT each side + stamp + exchange + DP) before spread | Swing strategies must hold weeks, rebalance with no-trade bands, and clear ~50 bps/round trip including spread and impact in mid caps |
| Intraday equity ≈ **4-8 bps** round trip in fees (0.025% STT on sells; Rs 20/order) | Intraday needs > 10 bps gross per trade in liquid names; minute-level flipping is dead on arrival |
| Index/stock futures ≈ **6 bps** round trip (0.05% sell-side STT dominates) | Futures are the cheapest leveraged and shortable instrument; the only practical short leg |
| Options fees ≈ **72 bps of premium** (ATM, 1 lot) to **3.9%** (Rs 20 wing), mostly Rs 20/order brokerage; sell-side STT 0.15% of premium | Prefer few, fat legs, monthly over weekly, multi-lot orders, few adjustments; cheap far wings are expensive insurance in fee terms |
| No overnight short selling in cash (SLBM is thin) | Long-short equity uses single-stock futures (~200 names) or is long-only |
| SEBI F&O measures (from Nov 2024): one weekly index expiry per exchange, minimum contract value Rs 15 lakh, upfront premium collection, extra 2% ELM on expiry-day short options | Capital per idea is large (one NIFTY lot ≈ Rs 17 lakh notional); expiry-day selling is costlier; fewer weekly products |
| Retail F&O losses: SEBI's 2024 study reported that about 93% of individual F&O traders lost money over FY22-FY24 (figure as widely reported; verify against the SEBI document) | Option buying by retail is the counterparty of the volatility risk premium; option selling carries crash risk, which is why it is paid |
| Stock price bands (2/5/10/20%), index circuit breakers, F&O ban lists (MWPL > 95%), T+1 settlement | Fills can be impossible at limits; contagion via locked names (Bian et al.); bans block new F&O positions |
| Pre-open 09:00-09:15, continuous 09:15-15:30, closing auction session | The open (global overnight news) and the close (auction imbalance) are distinct microstructure events |
| Overnight gaps carry global information (US close, Asia, crude, USD/INR, US yields) | Global economics is a first-class input for Indian intraday and options risk |

---

## 3. Strategy candidates by desk

Every candidate lists source → mechanism → Indian implementation → cost hurdle → data → test → kill rule. Scores
(1-5) on Evidence, Mechanism durability, Data available now, Cost survivability, Capital fit, Simplicity, Tail
safety; total out of 35.

### 3.1 Equity swing (days to months, long-only delivery unless stated)

| ID | Strategy | Source | Mechanism | Implementation | Data now | Score |
|---|---|---|---|---|---|---|
| **S1** | Residual / price momentum 12-1, monthly, top-quintile long-only, volatility-scaled, no-trade bands | 151 §3.1, §3.7; Bushee-Raedy (survives); Cesari-Marzo (bands) | Under-reaction, slow information diffusion | NIFTY 200 point-in-time universe; weights ∝ 1/σ; rebalance only if weight drift > band; benchmark: NIFTY 200 and NSE's Momentum 30 index | Dhan daily history ✔; PIT index membership ✘ (needs NSE constituent history) | E5 M4 D3 C4 K4 S4 T3 = **27** |
| **S2** | Sector rotation with dual momentum (sector index momentum 6-12 m, broad-market 100-200-day MA filter, else liquid/gilt fund) | 151 §4.1.1-4.1.2 | Sector momentum, crash avoidance | NSE sectoral indices or sector baskets; 1-3 m hold | Dhan index history ✔ | E4 M4 D5 C5 K5 S5 T4 = **32** |
| **S3** | Earnings drift (SUE from quarterly results, announcement-time aware) | 151 §3.2; Bushee-Raedy (survives) | Under-reaction to earnings | Long top SUE decile after results, 1-3 m | Results history ✘ (Dhan company info is a snapshot only) | E5 M4 D1 C4 K4 S3 T4 = **25** |
| **S4** | Multifactor long-only (momentum + low volatility + quality/value ranks averaged) | 151 §3.6, §3.4 | Diversified premia | Rank-average, monthly, bands | Price-based factors ✔; fundamentals ✘ | E4 M4 D3 C4 K4 S4 T4 = **27** |
| **S5** | No-news large-drop reversal in liquid names (buy into the close, exit next 1-5 sessions) | Fehle-Zdorovtsov | Overreaction + liquidity provision | NIFTY 200 names falling > 5-8% without news | Daily bars ✔; news first-seen times only from the archive (forward) | E3 M3 D2 C2 K4 S3 T3 = **20** |
| **S6** | Fire-sale reversal (names hit by leverage-driven selling: high MTF exposure, co-held with lower-circuit names) | Bian et al. | Forced selling, ~1-month reversal | Buy after stress, hold ~1 month | MTF / circuit files ✘ (public NSE downloads; rights review) | E4 M4 D1 C3 K4 S2 T2 = **20** |
| **S7** | Same-sector pairs via stock futures (distance + cointegration, 2-σ entry, convergence or 20-day exit) | Rad-Low-Faff; 151 §3.8-3.10 | Liquidity provision; crisis premium | Both legs in single-stock futures; ban/roll aware | Futures history via Dhan (expired contracts limited) ✘/partial | E4 M3 D2 C3 K2 S3 T3 = **20** |

**Selected swing picks: S2 (sector dual momentum) as the robust core, S1 (residual momentum) as the stock-level
engine, S4 as the diversified challenger. S3/S6 wait for data sources; S5/S7 are exploratory.**

### 3.2 Intraday (index futures and liquid stocks; flat by 15:20)

| ID | Strategy | Source | Mechanism | Implementation | Data now | Score |
|---|---|---|---|---|---|---|
| **I1** | Global-cue gap model: predict NIFTY/BANKNIFTY open gap and first-hour direction from overnight US close, S&P futures, Asia, USD/INR, Brent, US 10Y, US VIX; trade only large predicted moves, conditional continuation vs fade | 151 §19 (macro), Packham (overnight returns matter) | Information transmission across time zones; overnight risk premium | NIFTY futures, entry after 09:20, time/vol stops, flat by 15:20 | Dhan intraday 5 y ✔; FRED/global daily ✔ (US close timing must be point-in-time) | E3 M4 D4 C4 K4 S4 T3 = **26** |
| **I2** | Intraday momentum: first 30-minute return predicts last 30-minute return, conditioned on volatility and volume | outside the 14 papers (intraday momentum literature) - **to verify before relying on it** | Late informed / hedging flow | NIFTY futures, 14:30-15:20 window | Dhan 5-min ✔ | E3 M3 D5 C4 K4 S5 T4 = **28** |
| **I3** | Closing-auction imbalance: indicative price vs last trade and imbalance → close/next-open drift | NSE closing auction (new) | Order imbalance price pressure | Stocks in the auction | CAS feed recording only (forward) | E2 M4 D1 C3 K4 S3 T4 = **21** |
| **I4** | Order-book imbalance / microprice signals for liquid NIFTY names (seconds-minutes) | DeepLOB literature; 151 §3.19 | Short-horizon price pressure | Depth-20 on ≤ 50 names | Recording only (AX-REC dev until 2027-02) | E3 M3 D1 C2 K4 S2 T4 = **19** |
| **I5** | Per-stock shallow decision trees on intraday state features (rebuilt correctly) | Prajwal et al. (as a challenger) | none established | 15-min bars, costs, walk-forward | Dhan intraday ✔ | E1 M1 D5 C1 K4 S4 T3 = **19** (kept as a control expected to fail) |

**Selected intraday picks: I1 (global-cue gap model) and I2 (intraday momentum window) on NIFTY futures; I3/I4
built on the archive as data matures. I5 runs once as a pre-registered negative control.**

### 3.3 Options (NIFTY monthly/weekly, BANKNIFTY monthly, SENSEX weekly on BSE; stock options later)

| ID | Strategy | Source | Mechanism | Implementation | Data now | Score |
|---|---|---|---|---|---|---|
| **O1** | Defined-risk volatility-risk-premium harvesting: sell ATM straddle/strangle WITH protective wings (iron butterfly/condor) only when implied vol exceeds a HAR/GARCH realised-vol forecast by a margin, term structure is not inverted, no scheduled event inside the expiry, and the tail-risk overlay (O3) is off | 151 §7.4, §2.44-2.51; payoff refs 4894363/4896867 | Insurance premium paid by hedgers and option buyers (SEBI data: retail buyers lose) | Monthly expiry preferred (fees ~72 bps of premium per leg; weeklies double the fee drag); size by max loss ≤ x% capital; no adjustments except stop | Dhan expired-options rolling data (5 y, ATM-relative OHLC/IV/OI) ✔ for backtests; live chain ✔ | E5 M5 D4 C3 K3 S3 T2 = **25** |
| **O2** | Event-volatility trades: calendar spreads / pre-event long vol around Union Budget, RBI MPC, elections, results; post-event IV crush | 151 §2.18-2.21; Burgess (vocabulary) | Event uncertainty pricing | Calendars across weekly/monthly; event calendar | Option history ✔ partial; event calendar ✔ (to build) | E3 M3 D3 C3 K3 S3 T3 = **21** |
| **O3** | Tail-risk overlay: GARCH-EVT VaR-spread slope on NIFTY close-to-close + overnight returns; when on, close short-vol positions and hedge equity books with NIFTY futures | Packham et al.; Duran-Bommarito eigenvalue screen; Bian et al. leverage stress | Risk build-up precedes many crashes | Daily signal, used by every desk | NIFTY daily ✔ | E4 M4 D5 C5 K5 S4 T5 = **32** |
| **O4** | Dispersion (short index vol, long constituent vol) | 151 §6.3 | Implied-correlation premium | NIFTY/BANKNIFTY vs top constituents | Stock option history ✘ partial | E4 M4 D2 C1 K1 S1 T2 = **15** (research only) |
| **O5** | Covered calls on the S1/S2 long book | 151 §2.2 | Premium on owned stock | Monthly OTM calls on F&O names held | Stock options live ✔ | E3 M3 D3 C2 K2 S4 T3 = **20** |
| **O6** | Directional option buying on model signals | - | Pays the VRP | - | - | control only (expected negative) |

**Selected options picks: O3 (tail-risk overlay, which also protects every other desk) and O1 (defined-risk
VRP harvesting, monthly first, gated by O3 and the event calendar). O2 is the third, after the event calendar
exists.**

### 3.4 Global economics and macro overlays (feed every desk)

| ID | Overlay | Source | Inputs | Use |
|---|---|---|---|---|
| **M1** | Overnight global-cue model | 151 §19; I1 | US equity close/futures, Asia opens, USD/INR, Brent, US 10Y/2Y, US VIX, DXY (FRED/ALFRED with release times) | Gap forecast, intraday bias, options risk |
| **M2** | Indian macro regime (fundamental macro momentum) | 151 §19.2-19.3 | 1-yr changes of GDP/IIP growth and CPI, RBI repo trend, INR trade-weighted trend, NIFTY 12-m excess return, headline-core CPI spread | Equity exposure, sector tilts (S2), duration of hedges |
| **M3** | Event calendar with historical reactions | 151 §19.5 | RBI MPC, Union Budget, GDP/CPI releases, FOMC (overnight for India), US CPI/NFP, index rebalances, expiry days | O1 gating, O2, position limits around events |
| **M4** | Volatility targeting of each book | 151 §6.5; Cesari-Marzo | Book volatility forecast | w = σ*/σ with thresholded rebalancing |
| **M5** | Market-stress meters: correlation eigenvalue / absorption ratio, India VIX term structure, MTF growth, FPI flows | Duran-Bommarito, Bian et al. | NIFTY 100 returns, VIX, exchange files | De-risking with O3 |

---

## 4. The selected programme (pre-registration drafts; nothing runs on India data until the locks are signed)

Development data: India information dates ≤ 2024-12-31 (AX-IN-HIST locks 2025-01..2026-11). Options history:
Dhan rolling expired options (5 years ⇒ about 2021-12..2024-12 for development). Every study: costs from
`IN-2026-12-03` at 1x/2x/3x, Harvey-Liu haircut with the ledger's trial count, DSR, PBO, block bootstrap by month.

| Priority | Study | Hypothesis | Primary metric | Baseline | Kill rule |
|---|---|---|---|---|---|
| 1 | **GX-IN-O3** tail-risk overlay | De-risking on a rising GARCH-EVT VaR spread lowers drawdown and expected shortfall of a NIFTY futures book without giving up > 25% of return | ΔES(5%), Δmax drawdown, SSD test | buy-and-hold NIFTY; India-VIX-threshold rule; 200-DMA rule | no ES improvement vs the simpler rules |
| 2 | **GX-IN-S2** sector dual momentum | Long top-3 NSE sectors by 6-12 m momentum, gated by NIFTY > 200-DMA, beats equal-weight sectors net of costs | net excess return, haircut Sharpe | equal-weight sectors; NIFTY 50 | haircut t < 3 or negative at 2x costs |
| 3 | **GX-IN-S1** residual momentum | 12-1 residual momentum top quintile (PIT NIFTY 200), vol-scaled, banded, beats the universe net | net excess, IC | NIFTY 200 EW; NSE Momentum 30 | same; plus turnover-adjusted capacity < Rs 5 crore |
| 4 | **GX-IN-O1** defined-risk VRP | Monthly NIFTY iron butterflies entered only when IV − HAR forecast > m and O3 off earn positive net returns with ES within budget | net return per unit max loss, ES, worst month | always-on iron butterfly; no-trade | ES > budget or net ≤ 0 at 2x fees |
| 5 | **GX-IN-I1/I2** global-cue gap + intraday momentum | Large predicted gaps and first-30-minute moves predict NIFTY futures returns net of 6 bps | net bps per trade, hit rate vs cost-implied breakeven | no-trade; naive gap-continuation; naive fade | net ≤ 0 or t < 3 |
| 6 | **GX-IN-CTRL** decision-tree intraday control | Per-stock depth-4 trees on 15-min features have no net edge (negative control) | net bps | - | if it "wins", audit for leakage before believing it |

Archive-dependent studies (I3 closing auction, I4 order book, O2 event vol, S5 no-news reversal) are registered
when 3+ months of recorded data exist (AX-REC development period ends 2027-02-28).

---

## 5. How the earlier NEXUS Alpha work carries over to India

| Earlier finding | Consequence for the India build |
|---|---|
| v3: numbers beat images; charts add ~0 once indicators are present; direction skill ≈ chance; volatility and drawdown are forecastable | Forecast **risk** (volatility, tail, drawdown) well and use it for sizing, VRP gating and overlays; do not build direction-from-images models first |
| v3: text adds volatility information mostly through the filing calendar | Build the Indian event calendar (results, RBI, budget) before any NLP; Dhan news sentiment is a feature, not truth |
| V1: rank IC 0.02-0.03 but no profit after costs; v3 tech_gbm reproduced exactly (GX-R001) | Reuse the 20 technical features, HAR-RV and LightGBM baselines as Indian baselines; demand net-of-cost evidence |
| GX-E001/E002: US signals and searched factors fail after costs; genetic search = random search | Expect most Indian candidates to fail too; count every trial; prefer few, mechanism-based strategies |
| GX-E003: equal weight is a hard benchmark | Every Indian book is compared with equal weight and with NSE's own factor indices |
| Kronos/Chronos-style zero-shot failed (V1 E24) | Foundation models only as challengers on India with verified pretraining cutoffs |

---

## 6. Data plan for India (what exists, what must be recorded or sourced)

| Data | Source | Status |
|---|---|---|
| Daily OHLCV since listing (NIFTY 500, indices incl. India VIX) | Dhan `/charts/historical` | available; download within development window |
| Intraday 1-60 min, 5 years | Dhan `/charts/intraday` (90-day chunks) | available |
| Expired options, ATM-relative, 5 years (OHLC, IV, OI) | Dhan `/charts/rollingoption` | available; adapter to build |
| Live chain, depth 20/200, closing auction, news first-seen | Dhan feeds → market archive | recording since 2026-12-03 |
| Point-in-time index membership | NSE index constituent histories | **to source** (rights review) |
| Quarterly results with announcement timestamps | NSE/BSE corporate filings | **to source** (rights review) |
| FII/DII flows, participant-wise OI, MTF, ban lists, price bands | NSE public reports | **to source** (rights review; archive daily) |
| Global markets and macro (US equities as a *signal*, FX, crude, yields, VIX) | FRED/ALFRED (key configured), Dhan US feed (live only) | available (timestamps must be point-in-time) |
| Indian macro (CPI, IIP, GDP, repo) | RBI DBIE, MoSPI; FRED mirrors some monthly series | partial (FRED); RBI/MoSPI to source |

---

## 7. Computed appendix (produced by the code, 2026-12-03)

### 7.1 Indian fees per round trip, schedule IN-2026-12-03 (fees only; spread and impact excluded)

| Trade | Buy fees (Rs) | Sell fees (Rs) | Round trip (Rs) | Round trip (bps of notional/premium) |
|---|---|---|---|---|
| Delivery, Rs 1 lakh (100 x 1,000) | 118.74 | 118.49 | 237.23 | 23.7 |
| Delivery, Rs 10 lakh (1,000 x 1,000) | 1,187.41 | 1,052.16 | 2,239.57 | 22.4 |
| Intraday equity, Rs 1 lakh | 30.34 | 52.34 | 82.68 | 8.3 |
| Intraday equity, Rs 10 lakh | 91.01 | 311.01 | 402.02 | 4.0 |
| NIFTY future, 1 lot (65 x 26,000 = Rs 16.9 lakh) | 96.09 | 907.09 | 1,003.18 | 5.9 |
| Stock future, Rs 15 lakh contract | 87.76 | 807.76 | 895.52 | 6.0 |
| NIFTY ATM option, 1 lot, premium Rs 150 (Rs 9,750) | 27.69 | 42.69 | 70.38 | 72.2 |
| NIFTY OTM wing, 1 lot, premium Rs 20 (Rs 1,300) | 24.14 | 26.14 | 50.28 | 386.8 |

### 7.2 Bracketed trades: what a stop/target plan is worth after costs (`nexus_research.india.trade_ev`)

GBM first-passage model; slippage 5/2/1 bps per side and stop gaps 20/2/5 bps for swing/intraday/futures.
"Drift 0" means no edge, so the net value is minus the costs: the honest default.

| Case | P(target first) | Breakeven P | Exp. days | Net EV (Rs) | Net EV (bps) | Cost drag |
|---|---|---|---|---|---|---|
| Swing, delivery: Rs 1,000 stock x100, target +8%, stop -4%, vol 30%, drift 0 | 0.333 | 0.372 | 8.7 | -465 | -46.5 | Rs 465 |
| Same, with a +15%/yr drift view | 0.378 | 0.372 | 8.9 | 80 | +8.0 | Rs 457 |
| Intraday, Rs 10 lakh: target +0.6%, stop -0.4%, vol 25%, drift 0 | 0.400 | 0.490 | 0.1 | -921 | -9.2 | Rs 921 |
| NIFTY future short, 1 lot: target -1.2%, stop +0.6%, vol 14%, drift 0 | 0.333 | 0.394 | 0.9 | -1,908 | -11.3 | Rs 1,908 |

Reading: a 2:1 reward-to-risk bracket does not create an edge; it only changes the hit rate. The swing trade
needs a genuine drift of about +15% a year over its holding period just to clear costs. This is why the
programme looks for mechanisms (momentum, VRP, tail timing) rather than chart setups.

### 7.3 Harvey-Liu haircut of a Sharpe 1.0 strategy with 10 years of data (Bonferroni)

| Strategies tried | t hurdle (5%) | Haircut Sharpe | Haircut |
|---|---|---|---|
| 1 | 1.96 | 1.00 | 0% |
| 10 | 2.81 | 0.76 | 24% |
| 50 | 3.29 | 0.56 | 44% |
| 200 | 3.66 | 0.32 | 68% |
| 1,000 | 4.06 | 0.00 | 100% |

### 7.4 Code delivered for this programme

| Module | Contents | Tests |
|---|---|---|
| `nexus_research.evaluators.stats` | `benjamini_hochberg_yekutieli`, `sharpe_haircut` (Bonferroni/Holm/BHY), `multiple_test_t_hurdle`, `haircut_from_pvalue` | reproduces the paper's worked example (SR 0.92, t 2.91, hurdle 3.66, 0.08) |
| `nexus_research.india.trade_ev` | first-passage probability, expected exit time, net trade EV with Indian fees, breakeven win rate | Monte Carlo check; martingale (zero gross EV) check |
| `nexus_research.india.signals` | momentum, residual momentum, sector dual momentum, EWMA vol targeting, no-trade bands, Garman-Klass, HAR-RV, VRP spread and gate, GARCH(1,1), GARCH-EVT VaR spread, tail-risk flag, max-eigenvalue share, absorption ratio, as-of alignment for global cues, overnight gap, intraday momentum features | point-in-time tests (changing the future never changes the past), synthetic recovery tests |
| `research/protocols/india/preregistration_drafts.json` | six DRAFT studies (O3, S2, S1, O1, I1, CTRL) with grids, baselines and kill rules | the orchestrator rejects every DRAFT (tested) |
