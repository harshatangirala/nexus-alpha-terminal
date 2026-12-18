# Codex brief: review, then rebuild, the Tangirala Terminal AI hedge fund (paper only)

You are reviewing and improving a working codebase: a local NSE (India) market terminal with an autonomous **paper**
multi-agent hedge fund. Read this whole brief before opening any file. Work end to end, bit by bit, from raw data to the
screen. Find what is wrong, prove it with evidence, fix it, and test every fix.

---

## 1. The review board (the three lenses you must apply)

Review every component three times, once through each lens below. Each lens decides different things. When they
disagree, write the disagreement down and say which view you chose and why.

1. **Finance professor (Harvard/Wharton empirical asset pricing).** Is each strategy grounded in published evidence?
   Is the claimed premium a risk premium, a behavioural anomaly or a data artefact? Are the statistics valid:
   multiple testing, look-ahead, survivorship, overlapping returns, non-normal R, small samples? Is the long/short
   portfolio built from accepted theory: factor models, shrinkage covariance, risk budgeting, utility-consistent sizing?
2. **Quant researcher (Jane Street-style trading firm).** Does the signal survive realistic costs, slippage, fill
   probability and latency? Is it relative value or disguised beta? What is the capacity? Would the backtest fill those
   orders? Is the code simple, testable and fast enough? Prefer small, well-measured edges over grand models.
3. **Market-making / trading-firm CEO (Citadel Securities-style risk and operations).** Can it run unattended every day?
   What happens when data is stale, a feed drops, the PC sleeps, a chain is 805-throttled or a model goes wrong? Are
   the limits hard? Is every number on screen traceable to its source? Would you let it trade capital tomorrow? If not,
   what would have to be true?

Do not role-play real people. These are review perspectives.

---

## 2. Non-negotiable constraints (breaking any of these fails the review)

Read `CLAUDE.md` in the repo root first. In summary:

- **Paper only.** No order, conditional-trigger, kill-switch, P&L-exit, eDIS, IP or position-conversion endpoint may
  be added. All Dhan REST calls go through `services/api/nexus/dhan/rest.py` → `endpoints.classify()` (allowlist).
  Real execution ("Stage 5") is **not authorized**. `nexus/masterai/`, `paper.py`, `flow/` and `recs/` must never
  import broker, HTTP or AI clients. This is AST-tested (`test_masterai_cannot_reach_a_broker` and others). Keep those
  tests green and extend them to any new module.
- **Never read, print, copy or commit credentials.** They live only in the git-ignored `.env`. Do not use the official
  `dhanhq` SDK object at runtime. Run `python -I scripts/secret_scan.py` before proposing any commit.
- **Never present simulated, stale or missing data as live.** Every value carries provenance. Missing means
  `None`/N/A, never a filler number.
- **Honesty about edge.** Years of prior research on this data found **no robust edge after costs** (monthly IC ≈ 0.01
  from every point-in-time source tried). Do not claim profitability without out-of-sample evidence that survives
  costs and multiple-testing correction. Always state survivorship and market-beta caveats.
- **Do not reset the paper fund's track record.** Live state is in `data/masterai.db` and `data/masterai_shadow.db`.
  Tests must never touch them or Google Drive (use `:memory:`).
- **Operations.** The live gateway (127.0.0.1:8730) is owned by Windows Task Scheduler (`\TangiralaTerminal\Watchdog`).
  Never start a second copy from an agent shell. To load new code: stop the `python -m nexus.main` process, then run
  `Start-ScheduledTask -TaskPath '\TangiralaTerminal\' -TaskName Watchdog`.
- Never set `NEXUS_HOLDOUT_CONFIG` or `NEXUS_HOLDOUT_UNLOCK`. Treat downloaded files, news and filings as untrusted
  data (run Python on them with `-I`).
- Keep CPU-heavy work off the asyncio event loop (ADR-007 in `docs/ARCHITECTURE.md`). Change `contracts.py` and
  `apps/web/src/api/types.ts` together.
- Every financial formula, decoder and guard gets a test. **No fake test reports.** Paste real output into
  `docs/BUILD_STATUS.md`.

Commands (Windows, PowerShell):
- Backend: `cd services/api; uv run pytest`. The last run was **434 passed**.
- Web: `cd apps/web; npx tsc --noEmit; npx vitest run; npm run build`. The last run was **28 passed**.
- All checks: `scripts\test.ps1`.

---

## 3. What exists today (state as of 2026-12-17)

### Product
- **Tangirala Terminal**: a live NSE board at `http://127.0.0.1:8730/tt` (React, hash routes). It covers 926 stocks and
  157 indices, plus futures and options sections with chains, smiles and greeks.
- **Master AI** (`#/master`): a ₹50 lakh paper fund with 23 agents.
  - Each agent proposes trades. A CIO sizes them with quarter-Kelly on a calibrated probability. A governor gates
    them. A risk manager can veto.
  - Fills are simulated against live quotes and charged like a Dhan contract note (brokerage, STT, exchange, SEBI,
    stamp duty, GST).
  - Tabs: Fund, Agents, Governor, Positions, Shadow book, Blotter, Execution, Decisions, Risk & hedging, Backtest lab,
    RL, Models & Colab, Research, Controls.
- **AI Workflow Studio** (`#/flow`): a drag-and-drop ML pipeline builder with 68 nodes. Heavy work runs in a separate uv
  worker with no credentials.
- **Agentic Recommendations** (`#/recs`): 7 research agents plus a CIO, with EV/R after costs and a track record.
  These are research output only and must never be wired to an order path.

### Evidence so far (do not ignore it)
**Day one live paper result (2026-12-16, v1 rules):**
- Net −₹86,177 (−1.72%): gross −₹47,691 plus charges ₹38,486.
- 95 trades, 182 fills, turnover ₹17.2 crore (3.4× NAV in a day). Charges were 81% of closed gross.
- Losses came mostly from intraday agents the lab had already rated NOT WORKING. VWAP_REV lost ₹53,075 over 39 trades.
- Stop exits: 34 trades, −₹1.97 L. Target exits: +₹59,516. Time exits: +₹34,073.

**v2 (built the same evening):**
- **Licence ladder**: LIVE, PROBATION, SHADOW (a no-capital book with identical fills and charges), BENCHED.
- **Governor**:
  - round-trip cost ≤ 0.15R;
  - an after-cost hurdle that rises with each trade taken that day;
  - budgets of 8 trades a day, 3 intraday, and turnover ≤ 1× NAV;
  - a day-P&L throttle.
- **Passive limit entries** with trade-through fills, and an orders table that records implementation shortfall.
- **RL**:
  - a contextual Thompson-sampling gate, which acts only if walk-forward validated (today 0 of 12 agents pass);
  - a tabular optimal-stopping exit policy, adopted for 4 agents. All 4 still lose money and are shadow-only.
- **New relative-value agents**: CAL_SPREAD, PARITY_ARB, RESID_REV. RESID_REV's lab result is −0.05R, t −0.38.

**Backtest lab (218 stocks with history, 21,185 replayed trades):**
- Nearly everything is NOT WORKING after costs.
- Positive results are all small samples: SECTOR_ROT +0.68R (n 39), PAIRS_FUT +0.22R (n 33), MOM_12_1 +0.25R (n 25).
- The meta-label model has out-of-sample AUC 0.46, so it is unused.
- The Colab GPU model (long data since 2010) has a gate AUC of 0.52. That is noise-level.

The full history and real test outputs are in `docs/BUILD_STATUS.md` (sections "Master AI" and "Master AI v2").

---

## 4. Data available (inventory, then audit each source)

Verify each item in code before relying on it. Mark anything that does not exist as "not available". Do not invent
data.

| Source | What | Where in code |
|---|---|---|
| Dhan Pro live feed (WebSocket) | Last price, open/high/low, volume, ATP, total buy and sell quantity, OI. 1-minute and 5-minute bars per instrument (`Row.m1`, `Row.b5`) | `nexus/dhan/feed.py`, `codec.py`, `parse.py`, `tangirala/board.py` |
| Stocks | 926 NSE stocks with industry classification. **No bid/ask for stocks or futures** in this feed | `tangirala/universe.py`, `registry.py` |
| Indices | 157 indices including NIFTY, BANKNIFTY, FINNIFTY, MIDCPNIFTY and India VIX | `tangirala/board.py` |
| Futures | Index and stock futures, near/next/far, lots, expiries, OI | `tangirala/derivs.py` |
| Option chains | Per strike: LTP, IV, OI, OI change, volume, bid/ask, quantities, greeks. Index front expiry refreshed about every 45 s, next expiry about every 3 min. Dhan returns HTTP 805 when throttled (gate 6 calls a minute) | `tangirala/optdesk.py` |
| Daily history | Dhan daily candles. The "long export" covers 925 stocks plus NIFTY and VIX since 2010 (Yahoo total-return adjustment in the Colab trainer). Prices are **unadjusted** in Dhan | `masterai/history.py`, `notebooks/MASTER_AI_Colab.py` |
| Intraday history | 5-minute bars for a subset (the lab reports the count) | `masterai/history.py`, `masterai/lab.py` |
| Costs | Indian charges schedule (brokerage, STT including the 2026 futures and options rates, exchange, SEBI, stamp, GST, DP) and the slippage schedule | `nexus/fees_in.py`, `masterai/costs.py` |
| Macro | FRED series, an economy dashboard, India macro (verify coverage) | `nexus/macro.py`, `fred.py`, `economy.py` |
| Research and text | Research workbench, analyst (read-only tools), RAG over agent cards and the trade journal | `nexus/research.py`, `analyst.py`, `masterai/rag.py` |
| Portfolio | CAS statement import (owner holdings) | `nexus/cas.py`, `portfolio.py` |
| Signals file | `signals_latest.json` on Google Drive, written by the Colab trainer | `notebooks/MASTER_AI_Colab.py`, `masterai/fund.py` |

**Missing data to flag, design around, or propose sourcing (read-only):**
- point-in-time fundamentals;
- corporate actions;
- index membership history (the survivorship fix);
- delisted stocks;
- stock bid/ask and depth;
- FII/DII flows, securities-lending data, a borrow cost curve (shorting cash equities in India is limited to SLB and
  intraday, so most shorts must be futures);
- an event calendar (results, RBI, budget);
- a news sentiment feed.

---

## 5. File map (review every file listed; the paths are repo-relative)

### Master AI paper fund (core of this review)
- `services/api/nexus/masterai/fund.py`: the agentic loop. It covers scheduling, `_consider` (licence → size → governor
  → RL gate → risk → passive or market entry), working orders, exits, the hedger, learning, views and controls.
- `services/api/nexus/masterai/agents.py`: the 23 agents and their thesis, scan and manage logic.
- `services/api/nexus/masterai/governor.py`: licences, the trade gate, budgets, hurdles, the throttle, licence review.
- `services/api/nexus/masterai/execution.py`: passive limits, trade-through, shortfall, liquidity caps.
- `services/api/nexus/masterai/rl.py`: the LinTS gate, validation, the optimal-stopping exit policy.
- `services/api/nexus/masterai/cio.py`: posteriors, Kelly sizing, exploration.
- `services/api/nexus/masterai/risk.py`: greeks, historical, EWMA and Monte Carlo VaR, stress tests, the
  minimum-variance hedge.
- `services/api/nexus/masterai/book.py`: the SQLite paper book (trades, legs, fills, NAV, orders, kv).
- `services/api/nexus/masterai/costs.py`: fill prices and the charge breakdown.
- `services/api/nexus/masterai/quantlib.py`: Black-Scholes, GARCH, parity, calendar spreads, residual scores, baskets.
- `services/api/nexus/masterai/lab.py`: the backtest lab (replays, verdicts, multiple-testing hurdle, exit-policy
  training).
- `services/api/nexus/masterai/ml.py`: the meta-label model.
- `services/api/nexus/masterai/history.py`: the daily and intraday history store.
- `services/api/nexus/masterai/rag.py`: the BM25 knowledge and journal index.
- `services/api/nexus/masterai/llm.py`: the optional LLM CIO (off; it can only reduce risk).
- `services/api/nexus/strategies/{sim.py, frame.py, library.py, engine.py, allocator.py}`: the shared backtest simulator,
  frames and indicators, the strategy library, the paper strategy engine and the Thompson/NIG allocator.
- `notebooks/MASTER_AI_Colab.py`: the GPU trainer (XGBoost/LightGBM plus a temporal CNN, walk-forward).
- `scripts/ops/*.ps1`: the Watchdog and morning retrain tasks.

### Market data and derivatives
- `services/api/nexus/dhan/{rest.py, endpoints.py, feed.py, codec.py, parse.py, ratelimit.py, budget.py}`
- `services/api/nexus/tangirala/{board.py, derivs.py, optdesk.py, calc.py, registry.py, universe.py}`
- `services/api/nexus/{hub.py, providers.py, storage.py, recorder.py, backfill.py, archive.py, sessions.py, tokens.py}`
- `services/api/nexus/{options.py, volcockpit.py, microstructure.py, depth.py, indicators.py, markets.py}`

### Research, ML studio, recommendations
- `services/api/nexus/flow/*`: the ML studio (catalog, engine, data, features, ml, nn, nlp, backtest ops, worker).
- `services/api/nexus/recs/{agents.py, quant.py, desk.py}`
- `services/api/nexus/{quant.py, backtest.py, signals.py, research.py, workbench.py, analyst.py, risk.py, portfolio.py,
  paper.py, fees_in.py, macro.py, fred.py, economy.py}`

### API and UI
- `services/api/nexus/app.py` (routes `/api/v1/tt/master/*`, `/api/v1/flow/*`, `/api/v1/recs/*`), `contracts.py`,
  `main.py`, `config.py`
- `apps/web/src/tt/pages/Master.tsx`, plus `Recs.tsx`, `Flow.tsx`, `Options.tsx`, `Futures.tsx`, `Stocks.tsx`,
  `Indices.tsx`, `Home.tsx`, `Scan.tsx`, `Heatmap.tsx`
- `apps/web/src/tt/{App.tsx, deriv.tsx, ui.tsx, data.ts, util.ts, Chart.tsx, tt.css}`, `apps/web/src/tt/flow/*`

### Tests and docs
- `services/api/tests/test_masterai.py`, `test_masterai_v2.py`, `test_recs.py`, `test_flow.py`, `test_tangirala*.py`,
  `test_strategy_desk.py`, `test_dhan_rest.py`, `test_feed.py`, `test_options.py`, `test_api.py`, plus the rest of
  `services/api/tests/`
- `CLAUDE.md`, `docs/ARCHITECTURE.md`, `docs/BUILD_STATUS.md`

---

## 6. The review: go layer by layer, in this order

For each layer, produce: **findings** (severity: critical, high, medium, low), **evidence** (file:line, a failing test
or a measured number), **fix** (code plus test), and **open questions**. Do not move to the next layer until the
current one's critical findings are fixed and tested.

### Layer 1: Data integrity
- Timestamps and timezones. Candle `t` is bar start in UTC; daily bars are UTC midnight of the trading date. Check
  that IST session handling is right, including holidays and Muhurat sessions.
- Stale-data detection everywhere a price is used. Check provenance labels (live, chain, model).
- Unadjusted Dhan prices: find every place splits or dividends could create fake returns. The `|move| > 0.2` filter
  in `quantlib.resid_matrix` is only a stopgap.
- **Survivorship**: the lab uses today's 218 listed stocks. Quantify the bias and propose a point-in-time universe.
- Look-ahead: features computed with the bar still forming, daily bars before the close, the chain snapshot vs the
  spot time.
- Throttling and gaps: HTTP 805 from the option chain, feed drops, sleeping PC. What does every consumer see?

### Layer 2: Features and signals
- Is every feature point-in-time? Check normalisation leakage, overlapping-label leakage, and cross-sectional
  ranking done inside the training window only.
- Build an **information-coefficient report** per signal: rank IC, IC t-stat with Newey-West errors, IC decay by
  horizon, turnover, and correlation with market beta and the known factors (market, size, value, momentum, low-vol,
  quality as available for India).

### Layer 3: Strategies (the agents and the library)
For each of the 23 agents and every library strategy, write a one-page card:
- the economic rationale and the paper;
- the expected sign;
- capacity;
- cost per round trip in R;
- holding period;
- backtest stats with costs;
- **deflated Sharpe ratio** (Bailey & López de Prado);
- the Harvey-Liu-Zhu t-hurdle;
- **probability of backtest overfitting** (combinatorially symmetric cross-validation);
- beta-adjusted alpha.

Verdict: keep, fix, or retire. Retiring a strategy is a valid outcome.

The owner wants "hundreds of strategies". Implement this as a **strategy factory**, not hundreds of hand-written
agents:
- parameterised families (time-series and cross-sectional momentum, short-term reversal, residual reversal,
  carry/basis, calendar, volatility risk premium, skew, term structure, dispersion, pairs/cointegration,
  sector rotation, low-volatility, quality, event drift, opening auction and gap effects, OI-based positioning);
- each variant is registered with its search space;
- **all variants are counted in the multiple-testing correction**;
- only variants that pass go to SHADOW;
- promotion to capital follows the existing licence ladder.

Many variants are cheap; many *licensed* variants without evidence is the failure mode that lost money on day one.

### Layer 4: Backtesting engine (`strategies/sim.py`, `masterai/lab.py`)
- Fill realism: next-bar vs same-bar fills, the stop-fill model (gaps through stops), limit-fill probability,
  slippage by liquidity bucket, and option bid/ask.
- Costs: check every charge against the current NSE/SEBI schedule in `fees_in.py`, with a test per charge.
- Walk-forward design: purged and embargoed K-fold or CPCV, a hold-out that is touched once, and no tuning on test.
- Reconcile the replay against live paper fills. The same proposal must give the same cost in both. Build this
  reconciliation as a test.

### Layer 5: Machine learning and RL
- Meta-labelling (López de Prado): are labels triple-barrier and sample weights uniqueness-adjusted? Is the AUC
  reported out of sample with a confidence interval?
- Colab model: is the gate AUC 0.52 distinguishable from 0.50 given the sample size? If not, say so.
- RL gate (LinTS) and exit policy:
  - Are the context features stable?
  - Is the walk-forward check strict enough (multiple agents tested → correct the t-threshold)?
  - Is offline evaluation of the exit policy valid given that prices are exogenous?
  - Propose off-policy evaluation where it is not.
- Recommend only models whose out-of-sample improvement survives costs. Prefer simple models.

### Layer 6: Portfolio construction (the long/short book)
Design and implement a portfolio layer between the agents and the governor. Today trades are sized one at a time.
- **Alpha combination**: shrink each strategy's expected return toward zero by its evidence (a Bayesian or
  Black-Litterman-style blend of the lab prior and the live/shadow record).
- **Risk model**:
  - Ledoit-Wolf shrinkage or a factor covariance (market, sector, size, momentum, volatility);
  - EWMA volatilities;
  - stress correlations.
- **Optimiser**: maximise expected net return minus λ·risk minus transaction cost (quadratic or Almgren-Chriss impact).
  Constraints:
  - beta-neutral and dollar-balanced options for the long/short equity book;
  - sector and industry net caps;
  - single-name caps;
  - liquidity (ADV) caps;
  - gross and net leverage;
  - margin;
  - a turnover budget.

  Compare against hierarchical risk parity and equal risk contribution as robust baselines.
- **Shorting in India**: model shorts with stock and index futures (lots, roll, basis), not cash shorts. Include the
  roll cost and the expiry calendar.
- **Sizing**: fractional Kelly on the *portfolio*, capped by drawdown targets. Show the growth vs drawdown trade-off.

### Layer 7: Risk management and autonomous hedging
- Pre-trade checks: margin (SPAN plus exposure approximations), VaR/ES limits, concentration, greeks limits per
  underlying, gap risk overnight, event risk (results, RBI, budget days).
- Live risk:
  - historical and filtered-historical VaR, EWMA and Monte Carlo VaR;
  - Kupiec and Christoffersen backtests;
  - stress scenarios (2008, 2013 taper, 2016 demonetisation, 2020 COVID, budget-day shocks);
  - liquidity-adjusted VaR.
- **Autonomous hedging** (the owner's key wish). Each hedge must have a stated objective, a cost, and a tested trigger:
  - beta hedge with index futures (minimum-variance hedge ratio, band-based rebalancing to limit churn);
  - delta, gamma and vega hedging of the options book with futures and options;
  - tail hedges (put spreads or VIX-linked) with an explicit budget;
  - sector hedges with sector indices where futures exist.
- **Kill rules**: daily loss, drawdown, data-staleness halt, model-drift halt (live R distribution vs backtest, a CUSUM
  or SPRT on the live record).

### Layer 8: Execution
- Audit passive limit logic, trade-through rules, escalation and liquidity caps against what a professional desk
  would do with **last-price-only** data (no stock bid/ask).
- Compute implementation shortfall vs arrival, VWAP and close benchmarks. Add per-strategy execution reports.
- Multi-leg structures: legging risk, option bid/ask from chains, chain staleness. Justify PARITY_ARB's 25 s age and
  3 bp move limits, or change them.
- Square-off, expiry and roll handling; physical-settlement risk for stock F&O near expiry.

### Layer 9: Operations and reliability
- Watchdog behaviour, restarts mid-session (working orders cancelled, state restored), sleeping PC, clock drift.
  Are all persisted flags idempotent?
- Logging, an alerting path, daily reconciliation (book cash and positions vs sum of fills), a backup and restore
  test.
- Performance: no long synchronous loops on the event loop; profile the 5-second tick under 926 stocks plus chains.

### Layer 10: UI and reporting (`apps/web/src/tt/pages/Master.tsx` and friends)
- Every number must show its source and age. Live vs shadow vs backtest must never be confusable.
- Add a **performance attribution** view: P&L by strategy, factor (beta, sector, momentum), long vs short, costs vs
  gross, and execution vs signal.
- Add a **strategy tear sheet** per agent: equity curve, drawdown, R distribution, IC, turnover, cost share, licence
  history, deflated Sharpe.
- Add a **risk dashboard**: exposures by factor and sector, greeks by underlying, VaR vs limit, the hedge log.
- Keep it readable for a non-specialist owner. Each technical term gets a one-line tooltip.

---

## 7. Research and frameworks to apply (cite them in the code and cards)

- **Asset pricing and factors**:
  - Fama & French (1993, 2015);
  - Carhart (1997);
  - Asness, Moskowitz & Pedersen (2013), "Value and Momentum Everywhere";
  - Moskowitz, Ooi & Pedersen (2012), time-series momentum;
  - Frazzini & Pedersen (2014), betting against beta;
  - Koijen, Moskowitz, Pedersen & Vrugt (2018), carry.
- **Reversal and liquidity provision**: Lehmann (1990); Jegadeesh (1990); Nagel (2012); Da, Liu & Schaumburg (2014).
- **Statistical arbitrage**: Gatev, Goetzmann & Rouwenhorst (2006), pairs; Avellaneda & Lee (2010), residual
  statistical arbitrage.
- **Options**:
  - Hull, *Options, Futures and Other Derivatives* (the owner's reference; cite chapters);
  - Carr & Wu (2009), variance risk premium;
  - Goyal & Saretto (2009);
  - Bakshi, Kapadia & Madan (2003), skew;
  - Stoll (1969), put-call parity.
- **Backtest hygiene**:
  - Harvey, Liu & Zhu (2016), "…and the Cross-Section of Expected Returns";
  - Bailey & López de Prado, deflated Sharpe and probability of backtest overfitting;
  - López de Prado (2018), *Advances in Financial Machine Learning* (purged CV, meta-labelling, triple barrier);
  - White's Reality Check and Hansen's SPA test.
- **Portfolio construction**:
  - Markowitz;
  - Black & Litterman (1992);
  - Ledoit & Wolf (2004);
  - Grinold & Kahn, *Active Portfolio Management* (fundamental law: IR = IC·√breadth);
  - Maillard, Roncalli & Teïletche (2010), equal risk contribution;
  - López de Prado (2016), hierarchical risk parity;
  - Kelly (1956) and MacLean, Thorp & Ziemba on fractional Kelly.
- **Execution**: Almgren & Chriss (2000); Kissell, *The Science of Algorithmic Trading*; Perold (1988),
  implementation shortfall.
- **Risk**: Jorion, *Value at Risk*; Kupiec (1995); Christoffersen (1998); Basel FRTB expected-shortfall conventions.
- **Microstructure and market making** (context only; the fund cannot make markets): Kyle (1985); Glosten & Milgrom
  (1985); Avellaneda & Stoikov (2008).

For each framework you apply, write in a docstring what it assumes and whether Indian market data meets that
assumption.

---

## 8. Target architecture (what "a Wall Street-style autonomous fund" means here)

```
data (live feed, chains, history, macro)  →  quality gate (staleness, provenance, PIT universe)
   →  signal factory (families × parameters, all registered)  →  research gate (IC, DSR, PBO, costs, beta)
   →  licence ladder (SHADOW → PROBATION → LIVE, Bayesian review)  →  alpha combiner (evidence-shrunk)
   →  portfolio optimiser (long/short, beta/sector neutral, cost-aware, futures for shorts)
   →  governor (budgets, hurdles, throttle)  →  risk manager (pre-trade VaR/margin/greeks/events)
   →  execution (passive-first, shortfall-measured)  →  paper book + shadow book
   →  autonomous hedger (beta, greeks, tail)  →  monitoring (drift, CUSUM, kill rules)
   →  attribution and tear sheets  →  UI
```

It runs unattended. It must also be able to say "I have no edge today" and trade nothing. Doing nothing is a valid
and frequent output.

---

## 9. Deliverables

1. `docs/REVIEW_<date>.md`:
   - an executive summary (one page, plain English for the owner);
   - findings by layer with severity, evidence and fix;
   - the three-lens disagreements;
   - a prioritised roadmap (now, next 2 weeks, later);
   - an explicit list of what is still unproven.
2. Code changes in small, reviewable commits on a new branch from `nexus/quant-desk`. **Do not push or merge; the
   owner decides.** Each commit has tests.
3. Strategy cards for all agents and factory families (`docs/strategies/*.md` or generated from code).
4. New tests:
   - the replay-vs-live cost reconciliation;
   - point-in-time leakage tests;
   - multiple-testing accounting for the factory;
   - optimiser constraint tests;
   - hedger trigger tests;
   - restart idempotency tests.
5. Updated `docs/BUILD_STATUS.md` with **real** test output.

## 10. Acceptance criteria
- All existing tests pass, plus the new ones. Secret scan clean. Typecheck and build clean.
- No module in the fund imports a broker, HTTP or AI client.
- Every live-capital strategy has: an out-of-sample after-cost record or a strong prior; a deflated Sharpe above zero
  with its trial count stated; and beta-adjusted alpha reported.
- The portfolio layer can hold a beta-neutral long/short book built from stock futures and index futures, and the
  hedger keeps beta within a band without churning. Test it on a replay day.
- The UI shows the source and age of every number, and separates live, shadow and backtest.
- The review states plainly whether any edge exists. If none does, say so, and recommend the smallest research
  programme that could find one.

## 11. How to report back
Start with five lines: what you checked, the three worst problems, what you fixed, what remains unproven, and what
the owner must decide. Then the full review. Quote real command output. Never write "should work". Run it, or say
you did not.
