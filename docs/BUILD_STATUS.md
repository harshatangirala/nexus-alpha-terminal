# Build status

**Last updated:** 2026-12-18 evening (CIO desk `#/cio` and three live data fixes, first section below) · 2026-12-18 early morning (dashboard + methods triage, section below) · 2026-12-17 late evening, branch `review/2026-12-17-audit` (chief-audit review, see the section below and `docs/REVIEW_2026-12-17.md`) · previously 2026-12-16 evening (Master AI v2: governor, shadow book, passive execution, RL; and AI Workflow Studio + Agentic Recommendations, see the Tangirala section) · Stages 0–4 note from 2026-12-03: **Stages 0–4 built and tested in DEMO mode.** Stage 5 (live order execution) is not
authorized and not built. **Nothing has been verified against live Dhan, FRED or Anthropic services**: that needs
the owner's own fresh credentials in `.env`.
**Environment:** Windows 11 · Python 3.12.10 (uv) · Node 24.16.0 · Microsoft Edge (Playwright channel `msedge`)
**Git:** `main` holds everything; each stage was built on its own branch (`stage-2`, `stage-2-complete`, `stage-3`,
`stage-4`) and fast-forwarded into `main`.

Legend: ✅ built and tested · 🟡 built, fixture-tested, not live-verified · ⛔ unavailable by design

## CIO desk `#/cio` (2026-12-18 evening, branch `nexus/quant-desk` at 50a8720, uncommitted)

The owner's 48-idea "Chief Investing Officer" list was triaged and the useful part built as research views on the paper
fund. Nothing here can place an order: `nexus/cio/` is test-enforced free of broker, HTTP and AI clients and of
`masterai.fund`. No edge is claimed; the views measure the fund, they do not trade.

- ✅ Triage (`cio/triage.py`, tab "48-idea triage"): built now 9 (#3, #23, #28, #40, #42, #43, #46, #47, #48) · already
  built 3 · capability 5 · deferred 8 · rejected 23, one reason each. The results calendar (#16/#18) waits for an owner
  decision on a point-in-time data source.
- ✅ Decision attribution and counterfactual replay (#42, `attrib.py`): every fund decision (taken, rejected, missed,
  capped) stored in `data/cio.db` with a proposal snapshot; after each complete session the rejected ideas are replayed
  on the agent's own plan at three entry prices, net of charges, one replay per opportunity (repeats count once).
  Gate verdicts need |t| ≥ 2 clustered by day over 5+ sessions. Options and multi-leg packages are N/A.
- ✅ Signal decay (#23): closed trades split into signal R, execution R and charges R, with markouts. Live, 60 days,
  112 trades: signal +0.114 R, execution −0.225 R, charges −0.099 R, net −0.210 R per trade (VWAP_REV live: execution
  −0.42 R against signal −0.02 R). t is withheld below 5 sessions (one-session groups showed 0.00, two showed 14.9).
- ✅ Thesis book (#46, #43): per position the invalidation rule (trend, breakout, RSI-2, arbitrage), levels in R, P&L
  split into NIFTY-beta market and residual, exit cost now and under a correlated-selling stress, days to exit at 20% ADV.
- ✅ Overlap allocator (#40): Ledoit-Wolf book risk, Euler contributions, same-bet clusters (ρ ≥ 0.6), effective bets;
  a verdict (veto / trim / add / n-a) on every sized proposal. Mode `off | shadow | enforce`, default **shadow** (owner
  switch on the tab; enforce asks for confirmation). Share rules need 4+ names after the trade. Live: book σ ₹10,599/day,
  6.3 effective bets, PERSISTENT + MPHASIS + HCLTECH = 39% of book risk.
- ✅ Hedge lab (#47): NIFTY futures, BANKNIFTY minimum-variance, ATM / 4% OTM puts, put spread and collar replayed on 7
  ordered stress paths with variation margin, sticky-strike option repricing and exit spreads.
- ✅ Data recall (#48, `lineage.py`): the 30 daily bars behind each new fill are fingerprinted (SHA-256) with stale
  flags; every history refresh re-checks them (OK / CORRECTED / ADJUSTED / MISSING). Trades opened before today have none.
- ✅ Stop lab (#28, `stoplab.py`): 11 stop rules (ATR multiples, percent, confirmed pivot known 3 bars late, 20-day low)
  compared on the symbol's own history with fees and gap fills.
- ✅ Surface and pricer (#3, `surface.py`): per-expiry SVI fit (Zeliade quasi-explicit + least squares) with the forward
  from put-call parity, Gatheral butterfly and calendar checks; packages priced at the touch (buy ask / sell bid) against
  mid and model, with charges and displayed size.
- ✅ Fund hooks (`masterai/fund.py`): decision id + snapshot, `on_decision`, `on_open` lineage, `_cio_allocate`; every
  hook is wrapped and cannot raise into the fund. Routes `GET /api/v1/cio/{state,triage,thesis,allocation,hedge,
  attribution,decay,recall,stops,surface,price}`; UI `apps/web/src/tt/pages/Cio.tsx`, top-bar button "CIO Desk".

Found on the live deploy and fixed (17:00–19:20 IST, market closed, gateway reloaded through the Watchdog task):

- ⚠️→✅ **Stock daily history was a session behind all day.** The 06:32 fetch got NIFTY's 17 Dec candle but no stock's;
  the half-hourly refresh only probes NIFTY, so it never refetched. Today's swing scans and the 15:35 close ran on frames
  without 17 Dec (cannot be redone). `masterai/history.py` now probes one lagging series (commonest last date, so not a
  suspended stock) when NIFTY is current, refetches the laggards once Dhan has the bar, at most 24 probes per date.
  Live 17:27: "History: Dhan published the 2026-12-17 daily bars"; all 226 series end 17 Dec; SUNPHARMA 2,075.0
  matches the NSE bhavcopy close.
- ✅ Board rows re-seeded after a restart carry no open: the desk takes the open from the first 5-minute bar, else the
  last price, and never replaces a published candle with that partial bar.
- ⚠️→✅ **Phantom delta in locked arbitrage.** Dhan's chain IVs are implied from spot, so the MIDCPNIFTY conversion's call
  and put at 14450 carry 7.35% and 16.6%; the legs' deltas showed +₹3.09 L net and 22.5% of book risk. The desk leaves
  PARITY and CARRY out of directional risk and lists them (`fund.exposure(exclude=...)`, default unchanged). The fund's
  own hedger already skips these structures. **Owner decision:** imply the fund's option vols with Black-76 on the
  same-expiry future (changes its delta hedge and VaR for every option book).
- ✅ Pages opened in a background tab waited a full poll interval (10 min on the triage tab): `usePoll` now fetches when
  the tab is shown. The hedge lab lists positions whose spot has not loaded yet instead of dropping them silently.

Test output (actual, 2026-12-18 evening):

```
cd services/api; uv run pytest -rN -p no:cacheprovider
648 passed in 87.8s        # CIO desk (50 new tests in tests/test_cio.py)
650 passed in 86.76s       # + history laggard catch-up, desk today-bar fallback
651 passed in 115.28s      # + locked-arbitrage exclusion, no-spot list, t withheld below 5 sessions

cd apps/web; npx tsc --noEmit        -> exit 0
cd apps/web; npx vitest run          -> Test Files 2 passed (2), Tests 28 passed (28)
cd apps/web; npx vite build          -> built in 427ms (Cio chunk 48.84 kB, gzip 11.76 kB)
python -I scripts/secret_scan.py     -> scanned 456 files: CLEAN
```

## Review 2026-12-18 (dashboard + methods triage, branch `review/2026-12-17-audit`)

- ✅ `masterai/methods.py` + `methods_terms.json`: one verdict for each of the owner's 499 vocabulary terms
  (BUILT 132 · ADDED 67 · TESTED 19 · ROADMAP 35 · DISCARD 246); `docs/METHODS_TRIAGE_2026-12-18.md` is generated from it.
- ✅ Fund views: `evidence_view` (per-agent always-valid bars, PSR, MinTRL, CUSUM; fund tear sheet vs NIFTY; ledger
  reconciliation and seals), `exposure` net and by sector, slower risk review every 10 min (liquidity and L-VaR,
  correlation eigen, Cornish-Fisher VaR, Christoffersen, data quality, range-based volatility), crisis replay and ES split.
- ✅ Routes `/api/v1/tt/master/{evidence,factory,methods}` (off the event loop); UI tabs Evidence, Factory, Methods and
  the Risk-tab review cards in `apps/web/src/tt/pages/Master.tsx`; the Governor note now states the always-valid rules.
- ✅ Factory run 2026-12-18 stored in `docs/strategies/factory_2026-12-18.json` (F&O: 3 VOL_SHOCK candidates; OVERNIGHT rejected).
- ✅ Found on the live deploy (06:00 IST, pre-market): after a restart the option legs of a PARITY_ARB conversion had no
  implied vol, so net exposure showed the future alone (₹17.2 L "net long" FINNIFTY). Option deltas now come from each
  leg's own price; when that is impossible the underlying's net is N/A. With no live spots the crisis replay and ES split
  are N/A instead of ₹0 rows, and the Risk tab says how many legs are unpriced. Merged into `nexus/quant-desk` and live.
- ⚠️ Found in the live log at 09:00 IST: the 07:05 morning job ran with no internet (DNS failures), fetched 0 of 928
  names and **overwrote the Drive long export with an empty file** (`daily_long.npz` 207 bytes, `meta_long.json` `{}`);
  the retrain then failed and yesterday's signals file stands (its gate AUC 0.518 keeps COLAB_NN from trading anyway).
  Fix: an export that returns 0 stocks, or under 90% of the previous export's stocks, keeps the previous files and
  raises a warning event. The emptied file itself must be rebuilt by a fresh export (tomorrow's 07:05 job does it).

Test output (actual, 2026-12-18 00:40 IST):

```
cd services/api; uv run pytest -p no:cacheprovider
594 passed in 97.83s (0:01:37)
# after the exposure / unpriced-risk fix (2026-12-18 06:10 IST):
596 passed in 86.47s (0:01:26)
# after the risk-refresh rule (risk every 2 min while legs are unpriced):
596 passed in 84.77s (0:01:24)
# after the long-export guard (2026-12-18 09:05 IST):
598 passed in 85.74s (0:01:25)

cd services/api; uv run pytest tests/test_master_views.py -q -p no:cacheprovider
.........                                                                [100%]   (9 passed; 11 after the fix)

cd apps/web; npx tsc --noEmit        -> exit 0
cd apps/web; npx vitest run          -> Test Files 2 passed (2), Tests 28 passed (28)
cd apps/web; npx vite build          -> built in 354ms, exit 0
```

## Review 2026-12-17 (branch `review/2026-12-17-audit`, not pushed, not merged)

Full review: `docs/REVIEW_2026-12-17.md`. Strategy cards: `docs/strategies/`. Built in the worktree
`<local>\NEXUS-TERMINAL-review`; the live gateway and `data/masterai*.db` were not touched.

- ✅ `masterai/evidence.py`: clustered (CR1) t, Newey-West t, PSR / deflated Sharpe, expected max Sharpe, PBO by CSCV,
  Harvey-Liu-Zhu hurdle, Hanley-McNeil AUC interval, CAPM alpha with HAC t, always-valid promotion boundary.
- ✅ Lab verdicts clustered by entry session with the HLZ hurdle; licences: probation needs clustered t ≥ 2.0,
  promotions use the always-valid test with family error budgets (0.20/23 to probation, 0.05/23 to live); licence basis.
- ✅ CIO sizes on evidence (shrunk lab + live mean), not on the agent's payoff claim.
- ✅ Restarts keep halts and give back the budget of resting orders exactly once.
- ✅ Replay-vs-live cost reconciliation tests; hedger trigger tests; AST isolation tests for the new modules.
- ✅ `strategies/factory.py`: 71 registered variants (13 without data, still counted); real-data run 2010-2026 in
  `docs/strategies/FACTORY_2026-12-17.md`.
- 🟡 `masterai/construct.py` (Ledoit-Wolf, ERC, HRP, constrained beta-neutral long/short, portfolio Kelly): tested,
  **not wired into the fund**.
- Merging demotes BREAKOUT_52W, MOM_12_1, SECTOR_ROT, PAIRS_FUT, VRP_CONDOR, LONG_VOL from PROBATION to SHADOW at the
  first licence review (expected from the rule; not run against the live database).

Test output (actual, 2026-12-17, `cd services/api; uv run pytest -p no:cacheprovider`):

```
538 passed in 88.44s (0:01:28)
pytest exit 0
```

Baseline on the same branch before the review changes: `434 passed`. Review test files alone
(`test_evidence.py test_factory.py test_construct.py test_masterai_review.py`): `104 passed in 24.21s`.
Isolation: `PASSED tests/test_masterai.py::test_masterai_cannot_reach_a_broker` and the three
`test_new_review_modules_cannot_reach_a_broker_network_or_ai_client[...]` cases.
Secret scan (`python -I scripts/secret_scan.py`): `scanned 432 files: CLEAN`.
Web (`tsc`, `vitest`, build, Playwright): **not run** on this branch; no web file changed and the worktree has no
`node_modules`.

## Tangirala Terminal (2026-12-14, branch `nexus/quant-desk`, uncommitted)
A separate live board at **http://127.0.0.1:8730/tt** (launcher `RUN_TANGIRALA.cmd`), verified on LIVE_READ_ONLY Dhan Pro
during market hours. Backend `services/api/nexus/tangirala/` (registry, universe, calc, board); endpoints
`/api/v1/tt/*` and `WS /ws/tt` in `app.py`; frontend `apps/web/src/tt/` (second Vite entry `tangirala.html`), charts by
the owner's MIT Tickframe engine vendored in `src/tt/vendor/tickframe/` (copied, unmodified).
- Universe: 925 NSE stocks (Large = Nifty 100, Mid = Midcap 150, Small = Smallcap 250, Micro = Microcap 250, plus other
  index members) and 156 NSE indices (broad, sectoral, strategy by family incl. Alpha/Momentum/Quality/Value/Low-vol,
  thematic, fixed income); 119 have a live Dhan index value, the rest show the equal-weighted change of their
  constituents (labelled). Constituents from niftyindices.com public CSVs, refreshed weekly into `data/cache/nse_indices/`.
- One India WebSocket, 1,044 subscriptions; 23 alert rules (descriptive, not advice), 16 auto-watchlists; alerts
  stored in `data/tangirala.db` (WAL, one transaction per scan, written from a worker thread).
- Scan cost: synthetic worst case (all 1,081 rows ticking every second, 5 days of 5-min bars each) was 170 ms/scan
  with one SQLite commit per alert; 37 ms after batching the writes off the event loop, computing session time once
  per second and refreshing 5-min RSI/EMA on a new bar or every 30 s (was 10 s).
- Tests: `tests/test_tangirala.py` 18 passed. Full backend `uv run pytest`: **255 passed in 45.65s**. Web
  `npx tsc --noEmit` clean, `npx vitest run` 8 passed, `npm run build` ok. `scripts\test.ps1` (Playwright e2e) not run.
- Fixed after live review: one Big-move alert per jump (was one per step crossed); cumulative volume no longer
  steps back on a stale REST snapshot (double-counted volume); volume-shock text says "not available" instead of
  +0.00% when no 5-minute history exists; mover lists truncate names instead of clipping prices.
- Limits: daily candles are unadjusted (a basis break cuts the history); RVOL uses an approximate intraday volume
  curve; 8 indices (ESG, Shariah, transport/logistics, dividend points) have no public constituent list; the shared
  Dhan data-API budget makes the first intraday seed take several minutes.

### Tangirala derivatives: Futures + Options sections (2026-12-15, uncommitted)
Owner request: separate Futures and Options sections, a robust futures board, an option chain for every F&O underlying and
a real-time volatility smile for stocks and the key indices (NIFTY, BANKNIFTY, SENSEX). Verified live (LIVE_READ_ONLY, Dhan
Pro) during market hours on 2026-12-15.
- **Instruments** (`tangirala/derivs.py`): F&O contracts parsed from the Dhan detailed master, which the board now
  re-downloads when it is older than 36 h. Result: 7 index underlyings (NIFTY, BANKNIFTY, FINNIFTY, MIDCPNIFTY, NIFTYNXT50
  on NSE; SENSEX, BANKEX on BSE) + 218 NSE stock underlyings, 672 futures (near/next/far). BSE stock derivatives and
  test scrips more than 400 days out are dropped; BANKEX added to the index registry (157 indices).
- **Futures** (`board.py`): all 672 contracts are on the one India WebSocket (subscriptions 1,044 → 1,718; BSE_FNO
  added to the stream segments; OI from code-5 packets). Per contract: basis, basis %, annualised carry
  ln(F/S)/T, OI change vs the previous session, buildup (long buildup / short buildup / short covering / long
  unwinding; needs |chg| ≥ 0.05% and |OI chg| ≥ 0.1%), contracts traded, turnover, rollover. New alert rules FUT_LB,
  FUT_SB, FUT_SC, FUT_LU (near month, 15-min OI and price move; index 2.5%/0.25%, stock 5%/0.5% with ≥ ₹10 Cr turnover).
  The scanner gains a Futures filter.
- **Previous OI**: Dhan's prev-close packet carries prev OI = 0 for F&O, so it is seeded from the previous session's
  last 60-min intraday candle with OI (3 parallel workers, cached in `data/cache/tangirala/futctx2_<date>.json`).
  Daily candles were tried first and rejected: Dhan's daily F&O series is spliced across expiries (OI collapses and
  jumps at every monthly expiry) and for IDEA reported OI of 6.39 B against 2.12 B intraday and on the stream.
- **Options** (`tangirala/optdesk.py`): Dhan `/optionchain` (IV, Greeks, OI, volume, top bid/ask per strike). Per
  chain: ATM IV, IV change vs the previous close (our Black-Scholes solve on ATM prices, approximate), 25Δ risk
  reversal and butterfly, PCR by OI and volume, max pain (O(n) prefix sums), ATM straddle and expected move,
  support/resistance (max put/call OI), the OTM smile, the first smile of the day, and intraday ATM IV.
  **Only options that traded today count** for ATM IV, the 25Δ strikes and the smile: untraded strikes carry stale
  prices (seen live: NIFTYNXT50 ATM put IV 81% next to a traded call at 13%, which gave a 47% "ATM IV").
- **Option-chain rate limit (measured live)**: Dhan answered error 805 ("Too many requests. Further requests may
  result in the user being blocked") after ~17 calls in 16 s (1.5 s spacing), ~19 in 57 s (3 s), ~11–13 in 35 s after
  each pause, ~15 in 90 s (6 s) and ~45 in 5.5 min (7.5 s, i.e. 8 a minute), although the documented 1 request / 3 s
  per underlying and 10 underlyings / 8 s held every time. So there is a burst limit and a longer one, neither
  documented. The gate (`dhan/ratelimit.py`) now spaces every option-chain call 10 s apart (6 a minute for the whole
  gateway; the NEXUS archive's NIFTY/BANKNIFTY snapshots, `NEXUS_ARCHIVE_OPTIONS`, take 2), pauses all of them on an 805
  (30 s, doubling to 600 s) with double spacing for the next 30 min, and `rest.py` never retries an 805. Desk targets:
  the chain being viewed ~20 s, index front expiries ~3 min; stock smiles fill the remaining slots slowly. Every chain,
  tile and term-structure point shows its age. The 10 s setting was applied at 15:25 IST and not yet observed for long.
- **UI** (`apps/web/src/tt/`): menu section "Derivatives"; search finds "<SYM> options" / "<SYM> futures".
  `#/futures/{all|index|stock}`: index-futures cards, buildup quadrants, 8 mover lists (OI lists only for contracts
  with ≥ ₹5 Cr OI), virtualised table with Near/Next/Far and buildup filters. `#/future/<SYM>`: term structure,
  calendar spreads, rollover bar, contract facts, daily buildup history (OI moves ≥ 25% marked "Expiry / roll"),
  intraday price + OI and daily close + OI charts. `#/options`: 7 index cards with mini smiles, a smile wall for all
  225 underlyings (or a sortable table: IV, IV change, skew, PCR, expected move). `#/options/<SYM>/<EXP>`: expiry tabs,
  10 stat tiles, smile chart (call/put IV dots, OTM curve, first-of-day overlay, other expiries), OI-by-strike chart
  with max pain, option chain (calls | strike | puts, ITM shading, OI bars, spot marker, Greeks and bid/ask toggles,
  ±8/15/30/all strikes; click a price to open that contract's Dhan chart), ATM IV term structure and intraday ATM IV.
  Futures and option contracts chart in the existing drawer (`/api/v1/tt/bars` accepts `inst`, returns OI).
- Tests: `tests/test_tangirala_derivs.py` **18 passed**: master parse, expiry time, max pain vs brute force, chain
  parse, summary (PCR, straddle, levels, 25Δ skew), traded-only ATM IV, smile, front expiry, desk scheduling (viewed >
  index > stock, back-off, after-close), gate spacing/penalty/reset, futures buildup (6 cases), basis/carry/OI change.
  Full backend `uv run pytest`: **273 passed in 53.27s** (255 before this work). Web `npx tsc --noEmit` clean,
  `npm run build` ok. Playwright screenshots of every new page: no page errors. `scripts\test.ps1` not run.
- Limits: option prices on the page are as of the chain fetch (option contracts are not on the stream). Through the
  option-chain API a live smile for all 218 stocks is not possible within Dhan's limits; it needs ATM ±N option
  contracts on the WebSocket (~3,280 free slots) and our own IV solve off the event loop (not built, offered);
  "first smile of the day" and intraday IV are in memory and reset on a gateway restart; IV change ignores exchange
  holidays; the rollover-day previous OI for a new near month comes from that contract's own hourly candles.

### Master AI: multi-agent PAPER fund, ₹50 lakh (2026-12-15/16, uncommitted)
Owner request: a "Master AI" window where agentic loops keep taking paper trades on a ₹50 L corpus across equities, futures
and options (buying and selling), trained by the backtest/strategy/hedging engines, sized on probabilities, with live
P&L net of Dhan-style charges; RAG where useful; Colab Pro+ for heavy models; methods inspired by Hull, *Options, Futures
and Other Derivatives* (own-words summaries only). **PAPER ONLY: `nexus/masterai/` has no broker, order or HTTP path
(AST-tested); fills are simulated against live quotes.**
- **Package** `services/api/nexus/masterai/`: `book.py` (SQLite ledger `data/masterai.db`: trades, legs, fills with an
  itemised contract note, NAV series, events, journal; NAV = corpus + gross − charges, test-enforced), `costs.py`
  (fills cross the bid/ask or pay slippage; SPAN-like margins), `quantlib.py` (cost of carry, minimum-variance and beta
  hedges, EWMA, GARCH(1,1) MLE + term structure, VaR/ES, Kupiec, Kelly, Engle-Granger, option payoffs), `agents.py`
  (20 agents: 14 strategy-library wrappers + futures TSMOM, futures OI buildup, cointegrated futures pairs, cash-futures
  carry, index iron condor on IV/GARCH ≥ 1.10, long straddle on IV/GARCH ≤ 0.85, Colab model), `cio.py` (probability =
  agent model 0.4 + Beta track-record posterior 0.4 + meta-label 0.2; quarter-Kelly capped at 0.75% of NAV per trade;
  Thompson skill multiplier; drawdown scaling), `risk.py` (margin ≤ 80% NAV, gross ≤ 4×, one stock ≤ 25%, VaR99 ≤ 4%,
  short-vega cap, daily loss stop 2.5%, drawdown halt 15%; VaR historical/EWMA-normal/Monte Carlo; 7 stress scenarios),
  `ml.py` (numpy logistic meta-label, used only if out-of-sample AUC ≥ 0.53 and Brier ≥ 1% better than the base rate),
  `rag.py` (BM25 over ~30 method cards, agent cards and the trade journal), `lab.py` (backtests reusing
  `strategies/sim.py`; options model-priced at India VIX), `history.py` (daily 1,100 d + 5-min 60 d cache, npz without
  pickle), `llm.py` (optional Claude CIO with read-only tools; can only lower risk or pause agents; off: the
  `ANTHROPIC_API_KEY` in `.env` is empty), `fund.py` (5 s loop, scheduling, exits, delta/beta hedging, after-close
  memo, owner controls, Colab export).
- **Probation**: until an agent has 25 live trades it trades 0.10% of NAV at risk (0.25% if its backtest-informed
  P(edge>0) ≥ 0.90), never full Kelly; after 25 trades a negative expected value is refused.
- **API**: `GET /api/v1/tt/master/{state,equity,agents,positions,blotter,decisions,risk,lab,models,research,events}`,
  `POST /api/v1/tt/master/control` (pause, resume, kill, flatten_intraday, close_trade, agent, settings, reset, lab,
  retrain, llm_review, export_colab; needs `X-Nexus-Client: web`).
- **UI** `#/master/<tab>` (`apps/web/src/tt/pages/Master.tsx`): Fund, Agents, Positions, Blotter (fills with the
  contract note), Decisions (every proposal with its probability pieces, Kelly size and the reason), Risk & hedging,
  Backtest lab, Models & Colab, Research, Controls. Menu entry, TopBar button (Shift-click or "⧉ New window" opens a
  separate window). The page does not wait for the board stream.
- **Colab**: `notebooks/MASTER_AI_Colab.py` (one file). Export (Models tab) writes `daily.npz`, `meta.json`,
  `trades.json`, `lab_rows.json` and the script to `G:\My Drive\antigravity_workspace\nexus_masterai`. On Colab:
  LightGBM + temporal CNN (PyTorch), walk-forward with purge, label = up > 0.3% from the next close to 5 sessions later;
  gate AUC = min(pooled, within-day). Writes `signals/signals_latest.json`; COLAB_NN trades it only if AUC ≥ 0.52 and the
  file is < 4 days old. Local self-test (`MASTER_AI_SELFTEST=1`, synthetic data, CPU), actual output: no planted effect →
  gate AUC 0.504, "agent will NOT trade this file"; planted effect (`MASTER_AI_SELFTEST_K=0.6`) → LightGBM 0.611–0.654,
  CNN 0.627–0.663, ensemble gate AUC 0.655; the terminal's `read_signals` accepted the file. Not yet run on Colab or on
  the real export.
- **Backtest lab, first real run** (2026-12-16 00:38 IST, 47.3 s, 218 F&O stocks, 746 daily sessions from 2023-12-12,
  ~40 sessions of 5-min bars, 21,030 replayed trades): every intraday agent NOT WORKING (ORB t −2.46, VWAP_REV −33.4,
  VOL_SPIKE −4.40, GAP_GO −2.04, GAP_FADE −1.35, PM_MOMO −20.6); swing RSI2_MR, TREND_PULLBACK, SQUEEZE, LOW_VOL and
  TSMOM_FUT (−5.61) NOT WORKING; PROMISING but below the Bonferroni hurdle t 2.97: BREAKOUT_52W (1.07), SECTOR_ROT
  (1.37, 39 trades), PAIRS_FUT (1.54, 33 trades); VRP_CONDOR (43, model-priced) and MOM_12_1 (25) unproven. Meta-label
  model on 20,839 lab trades: out-of-sample AUC 0.462, Brier 0.2365 vs base 0.2315 → **not used**. Same conclusion as
  the earlier research: no robust edge after costs. Survivorship (today's F&O list) and beta caveats apply.
- **Bugs found while verifying, fixed with regression tests**: (1) the lab's training rows held numpy `bool_`/`int64`,
  `json.dumps` failed and the background job died silently after "started" (rows now plain types, `kv_set` converts
  numpy, lab failures surface as events/errors); (2) PAIRS_FUT never traded in the lab: with 746 sessions the
  formation slice started at −4 and was empty (test fails on the old code, passes now); (3) the control endpoint's
  body model was defined inside `create_app`; with `from __future__ import annotations` FastAPI read it as a query
  parameter, so every control returned 422 (moved to module level); (4) the UI sent no `X-Nexus-Client` header (403);
  (5) API test clients opened the real `data/masterai.db` and Drive folder (now `:memory:` and no Drive when the app
  is built with an in-memory DB); (6) unproven agents could size to the full Kelly cap on a lucky Thompson draw
  (probation above).
- **Tests** (actual output): `tests/test_masterai.py` **84 passed**; full backend `uv run pytest`: **357 passed in
  45.12s** (273 before); `npx tsc --noEmit` clean; `npx vitest run` **8 passed**; `npm run build` ok; Playwright on Edge:
  all 10 tabs render with no console or page errors, and pause → resume through the UI round-trips;
  `python -I scripts/secret_scan.py`: **scanned 360 files: CLEAN**. `scripts\test.ps1` not run.
- **First real Colab run** (owner, GPU, 2026-12-16 00:57 IST, export of 218 stocks × 746 sessions to 2026-12-14):
  ensemble pooled AUC 0.537, **within-day AUC 0.495 → gate AUC 0.495**; IC −0.0009 (t −0.15); top-minus-bottom decile
  −0.11% per 5 sessions; LightGBM early-stopped at 1–9 rounds and the CNN at 1–4 epochs (nothing to learn). Highest
  p_up 0.52 (the agent needs ≥ 0.55). **COLAB_NN will not trade it.** A CPU dry run on the same export gave 0.489. The
  pooled AUC above 0.5 is market timing shared by all stocks, not stock picking. LightGBM meta-label on the lab trades:
  AUC 0.526 (logistic 0.462). More data (longer daily history, all 925 stocks) would be the next lever, not more compute.
- **Fixed after the Colab run** (tests added, 359 passed): the Models tab showed no signals file outside market hours
  (it was read only during scans); the history cache was filled only at gateway start, so a gateway running for days
  never rolled forward, and Dhan publishes a session's daily candle hours after the close (Tuesday's was still missing at
  00:20 IST Wednesday). `_hist_maintain` now runs every 30 min 07:00–15:30 IST on weekdays: new IST day → refetch; then
  one NIFTY probe, and only if Dhan has a newer bar are the series that are behind refetched (no probe when the cache
  already holds the previous weekday).
- **Long data (2026-12-16 01:10–01:50 IST)**. The owner chose to judge the 20 agents by live paper P&L for 1–2 weeks
  from 09:15 today, and to retrain the Colab model on far more data.
  - *Long export*: new control `export_long` (Models tab "Long export: all stocks since 2010"). It makes one Dhan daily
    request per instrument, with 2 workers, for NIFTY, India VIX and every board stock. It writes `data/daily_long.npz`
    and `meta_long.json` (with `fno`, `first`, `bars`) to Drive and copies the trainer.
  - *Long export run*: 928 series in ~9 min. The first requests stalled for ~4 min after midnight, then it ran at
    ~2/s. Result: **925 stocks; NIFTY and VIX from 2010-01-04 (4,205 sessions); median 3,021 sessions; 506 stocks with
    10+ years; 432 from 2010**. One failure: TATAINVEST "Invalid Token".
  - *Trainer v1.1, data*: long mode is chosen automatically when the long file exists.
    - Dhan's unadjusted candles are scaled by Yahoo total-return factors (5-session median), using the same method as
      the India engine.
    - Two-source bad-tick repair; traded value is kept.
    - Stocks without a Yahoo series are dropped.
    - The Yahoo cache on Drive is valid only while it reaches the export's last session (a stale one would silently
      drop new sessions).
    - Liquidity floor: 60-session median traded value ≥ ₹5 cr.
  - *Trainer v1.1, models and reporting*:
    - XGBoost on the GPU (LightGBM on CPU otherwise).
    - Each fold scores with its own early-stopped tree model; the CNN stops after 3 epochs without improvement.
    - Long data: 1,000-session first train, then one-year test blocks.
    - New: per-fold test dates, a `data` block in the report, and `fno`/`liquid` per signal.
    - New: an IC t-stat on non-overlapping days (the daily IC t on overlapping 5-day returns is inflated).
  - *Agent fix* (test fails on the old line): COLAB_NN took the top 10 signals *before* dropping names it cannot
    trade, so ~925-stock signals would have starved it. It now ranks only F&O names and skips `liquid: false`.
  - *Yahoo from this machine*: 922 of 925 stocks in ~80 s. The cache (28 MB) was copied to Drive so Colab need not
    call Yahoo, which often rate-limits cloud IPs.
  - *Adjustment result*: 775 stocks used (147 listed too recently, 3 without Yahoo). 1,954 Dhan days repaired from
    Yahoo. 358 sessions without a factor dropped. 65 one-day moves over 40% left in, which could be real crashes or
    bad split adjustments. 4 stocks have Dhan/Yahoo return correlation under 0.9.
  - *Local CPU dry run on the full long data* (LightGBM, 1 CNN epoch, 859 s, written to scratch only, never to Drive):
    - 1,298,392 labelled liquid rows; liquid names per day: 127 in 2010, 693 now.
    - 13 yearly folds 2014–2026, ensemble AUC 0.495–0.574; **the last three (2024–2026) are 0.511, 0.498, 0.495**.
    - OOS **pooled 0.516, within-day 0.520 → gate 0.516 (below 0.52, COLAB_NN would not trade)**.
    - IC 0.036: t 17.3 on overlapping days, **8.6 on non-overlapping days**. The CNN carries it (trees alone: IC
      0.017, t 3.7).
    - Top decile: +0.40% vs NIFTY per 5 sessions *before* the ~0.25% round trip, hit rate after cost 50.6%.
    - Top-minus-bottom decile 0.46% per 5 sessions; highest live p_up 0.48.
    - A rerun of the final file gave identical numbers (deterministic, 713 s).
    - What edge there is sits in the older years, which are also the most survivorship-biased (today's survivors
      carried back to 2010).
    - The owner's Colab GPU run (XGBoost, 10 CNN epochs) is the real number.
  - *Checks*:
    - Self-tests: LightGBM and XGBoost both find a strong planted effect (gate 0.643 / 0.637), and a weak one is
      refused (0.466).
    - 40-stock long smoke test: gate 0.509.
    - Meta-label: gradient-boosted 0.526 vs logistic 0.462, unchanged.
    - The terminal's `read_signals` accepts the long-mode file.
    - `tests/test_masterai.py` **89 passed**; full `uv run pytest` **362 passed in 51.07s**;
      `python -I scripts/secret_scan.py` **scanned 360 files: CLEAN**.
    - `Downloads\MASTER_AI_Colab.ipynb` regenerated with v1.1 embedded.
- **Owner's Colab GPU run on the long data (2026-12-16, finished 10:57 IST)**: XGBoost (GPU) + temporal CNN, 775
  stocks × 4,205 sessions.
  - OOS **pooled 0.5245, within-day 0.5209 → gate 0.5209**. That clears the 0.52 bar by 0.0009, which is within noise;
    the local CPU run gave 0.516.
  - IC 0.041: t 18.5 on overlapping days, **8.6 non-overlapping**. The CNN carries it (trees: IC 0.019, t 3.8).
  - Top decile +0.42% vs NIFTY per 5 sessions before costs; hit rate after cost 50.8%; payoff 1.32.
  - Folds 2014–2026 ensemble 0.500–0.574. **Most recent: 2025-26 0.506, 2026 0.500.** The CNN's best epoch was 1 in
    every fold.
  - Meta-label: XGBoost 0.522 vs logistic 0.462.
  - The terminal reads the file (oos_auc 0.5209, 693 signals, generated 2026-12-14, so stale after 2026-12-18).
  - **COLAB_NN passes the gate but proposes nothing**: the highest F&O p_up is 0.508 (KARURVYSYA) and the agent needs
    ≥ 0.55.
- **First live session (2026-12-16)**:
  - The gateway ran from 01:29 through the open and the fund traded.
  - The owner's internet dropped at ~10:16 IST (Dhan `ConnectError`, then DNS `getaddrinfo failed` on all feeds).
  - The gateway process then died at ~10:49 with no shutdown line. It had been started from a Claude Code session and
    went down with it. Restarted 10:59:32.
  - At 11:00: 13 open trades, NAV ₹49,95,552 (net −₹4,448 = gross +₹8,571 − charges ₹13,018; unrealised +₹16,621).
  - **Run the gateway from `RUN_TANGIRALA.cmd`, not from an agent session**, so it outlives the session. (Superseded at
    11:12 by the Task Scheduler watchdog below.)
- **Hedger churn fixed (2026-12-16 11:10)**:
  - The beta hedger had made 10 NIFTY futures trades in 85 minutes (09:36–10:59), alternating buy and sell.
  - Cause: it hedged the *intraday* (MIS) book, whose beta exposure swung between +₹27 L and −₹35 L within minutes.
    Each correction was a ₹19 L lot, and there was no minimum gap between adjustments.
  - Now: only the overnight book (CNC, stock futures) is hedged, and adjustments are at least 20 minutes apart unless
    the residual exceeds 2 bands.
  - Two regression tests, each verified to fail on the old code. Full `uv run pytest`: **364 passed in 63.28s**.
  - After the restart the hedger saw overnight exposure ₹0 (all 15 open trades intraday) and closed its last lot once.
- **Operations automation (2026-12-16 11:12, `scripts/ops/`, Task Scheduler, current user, no admin)**:
  - `\TangiralaTerminal\Watchdog`, every 5 min, hidden via `run_hidden.vbs`:
    - starts the gateway when nothing listens on 8730;
    - restarts it after 3 failed `/health` checks, and only if the port holder is `python -m nexus.main`.
  - `\TangiralaTerminal\MasterAI-Morning`, weekdays 07:05 (Dhan's previous-day bars were published by 07:01 today):
    - long export, then the trainer on CPU (XGBoost + CNN, below-normal priority);
    - then it checks that `signals_latest.json` was rewritten, and logs the gate AUC.
  - Both tasks run on battery and catch up when missed (StartWhenAvailable). Undo with `uninstall_tasks.ps1`.
  - Verified:
    - both scripts parse under Windows PowerShell 5.1;
    - the watchdog is a no-op while healthy;
    - morning-job smoke test through the real launcher (20 stocks, 1 epoch, scratch folder): 2 min, gate 0.506,
      verification line written;
    - switch-over: stopped the session-owned gateway, triggered the task; healthy after ~14 s; the process chain is
      `cmd → uv → python`, with the launcher already exited (no session parent); task result 0; fund `running` again
      at 11:13, NAV ₹49,98,338.
  - Not covered: the PC sleeping or shutting down (nothing runs then; the watchdog restarts the gateway within 5 min of
    logon/wake).
- **Not yet verified**: a full uninterrupted live session; the LLM CIO (needs `ANTHROPIC_API_KEY`). Option legs are marked from
  the stream once subscribed, else the last chain (< 5 min), else Black-Scholes (shown as "model" in Positions).

### Master AI v2: governor, licences, shadow book, passive execution, RL, relative-value desks (2026-12-16 evening, uncommitted)
Owner request: the fund lost too much on day one, takes far too many trades, and should trade only in line with strategy and P&L,
execute like a professional desk, use reinforcement learning, and add more Jane Street-style strategies.

**Day-one diagnosis (live paper, 2026-12-16)**:
- Result: NAV ₹49,13,823, net −₹86,177 (−1.72%) = gross −₹47,691 + charges ₹38,486.
- Activity: 95 trades, 182 fills, turnover ₹17.2 crore (3.4× NAV). EQ_MIS: 79 trades, −₹84,143.
- By agent: VWAP_REV 39 trades −₹53,075 (charges ₹18,727); ORB −₹19,017; PM_MOMO −₹14,644.
- By exit: stops 34 trades −₹1,96,561; targets 11 +₹59,516; time exits 23 +₹34,073.
- Root cause: the lab already rated these intraday agents NOT WORKING (VWAP_REV −0.57R, t −33.4, n 4,961). The v1 CIO
  still let every agent trade at exploration size until it had 25 live trades. Tight stops meant about ₹9.5 L notional
  per trade, so charges were about 25% of the risk.

**What changed** (`nexus/masterai/`):
- **`governor.py`: licences.** LIVE (quarter-Kelly), PROBATION (0.1% NAV risk, 1 trade a day), SHADOW (a separate
  no-capital book, `masterai_shadow.db`, with the same fills and charges) and BENCHED (owner only).
  - Starting licences follow the lab: NOT WORKING or no backtest → SHADOW; PROMISING or positive UNPROVEN → PROBATION;
    arbitrage → PROBATION.
  - Promotion and demotion use a decayed NIG posterior of net R. SHADOW → PROBATION needs 30 trades (60 if lab
    t ≤ −3) with P(edge > 0) ≥ 0.8 and mean ≥ 0.05R. PROBATION → LIVE needs 25 trades.
  - Demotion: on a low posterior, −5R on probation, or an 8R drawdown when LIVE.
- **`governor.py`: the gate on every proposal**, checked in this order:
  1. Round-trip cost ≤ 0.15R.
  2. Expected R after costs ≥ a hurdle (LIVE 0.05R, PROBATION 0.02R) that rises 0.02R with each trade already taken
     that day.
  3. Budgets: 8 trades a day, 3 intraday, per-agent caps by licence, turnover ≤ 1× NAV (arbitrage exempt, hedged
     legs count half).
  4. Timing: no MIS entries in the first 15 minutes or after 14:45.
  5. Cooldown on a symbol after a stop; an agent stops for the day at −1.5R.
  6. Day P&L throttle: defensive at −0.75% (LIVE only, half size, +0.05R hurdle); arbitrage only at −1.25%.
  - Shadow trades skip the hurdle but not the cost check; up to 3 a day per agent.
  - Every setting is bounded and editable on the Governor tab.
- **`execution.py` + `orders` table**:
  - Single-leg stock and futures entries rest one tick inside the last price. They fill only if the market trades
    through the limit; a touch is not a fill, since no queue priority is assumed.
  - After 150 s intraday (420 s swing), an order crosses the spread only if the price is still within 0.25R of the
    decision; otherwise it is recorded as missed and its budget is returned.
  - Profit targets rest as limits and fill at the target.
  - Size caps: 10% of 5-minute bar volume intraday, 2% of 20-day ADV for swings.
  - Implementation shortfall is recorded per order. Multi-leg structures still cross at once.
- **`rl.py`**:
  - Contextual Thompson-sampling trade gate (Bayesian linear model of net R on 9 context features; lab rows weigh 0.2).
    It may refuse trades only after passing a walk-forward check: t ≥ 2, kept trades beat all trades, ≥ 20% kept.
  - Tabular optimal-stopping exit policy (Monte-Carlo policy iteration over 72 states of unrealised net R, time held and
    give-back). It is learned on replayed lab paths and adopted only if, on the newest 30%, it beats the agent's own
    exits by ≥ 0.03R with t ≥ 2 on ≥ 80 trades.
- **New agents (20 → 23)**:
  - `CAL_SPREAD`: NIFTY and BANKNIFTY futures calendar vs cost of carry, net of carry band and charges.
  - `PARITY_ARB`: put-call-futures parity conversions and reversals. Uses chains under 25 s old with the index within
    3 bp of the snapshot; needs ≥ ₹587 a lot after open-and-close charges.
  - `RESID_REV`: market- and industry-neutral 5-day residual reversal basket in stock futures, with a lab replay.
- **UI** (`#/master`): new Governor, Shadow book, Execution and RL tabs. Licence and shadow columns on Agents, the
  governor check (cost R, net E[R], hurdle) on Decisions, and budget and shadow stats plus a shadow curve on the Fund tab.
- **Fixes found on the way**:
  - `summarize_orders` double-counted missed orders as passive attempts.
  - A stored day-start charge of 0.0 was read as missing, so the post-restart memo said "Rs 0 charges".
  - The after-close job (memo, licence review) re-ran on every restart after 15:35; `post_day` is now persisted.
  - The RL gate acted without out-of-sample validation (found on the live lab output; now learning-only until
    validated).

**Verified (real output)**:
- `uv run pytest tests/test_masterai_v2.py`: **25 passed in 2.41s**.
- Full `uv run pytest`: **434 passed in 68.70s**.
- Web: `npx tsc --noEmit` clean, `npx vitest run` **28 passed**, `npm run build` ✓. `python -I scripts/secret_scan.py`:
  **scanned 398 files: CLEAN**.
- Tests that caught real issues:
  - a planted parity gap of 30 points nets ~₹440 a lot and is correctly refused (futures STT alone is ₹979 a lot);
  - a planted mean-reverting world must earn in the `RESID_REV` replay, and a random walk must not;
  - an exit policy must be adopted on planted give-back and not on a martingale.
- Gateway restarted through the Watchdog (database backed up to `data/backup_masterai_v1_20261216/`). Licences
  assigned: 9 PROBATION, 14 SHADOW. 13 open v1 trades carried over.
- Lab rerun on the live gateway (97.8 s, 21,185 replayed trades, 218 stocks):
  - `RESID_REV` 128 baskets, −0.05R, t −0.38 → NOT WORKING (stays in shadow).
  - Exit policies adopted for 4 of 11 agents (VWAP_REV −0.54 → −0.42R, VOL_SPIKE, GAP_GO −0.34 → −0.16R, PM_MOMO).
    All four stay negative and are shadow-only.
  - RL gate: 0 of 12 ready gates pass walk-forward; all are learning only.
- Chrome: Governor, RL, Execution and Fund tabs render. Execution shows day one as 182 fills, ₹1,720 L notional,
  charges ₹38,486 = 81% of closed gross. The only console errors come from a browser-extension message channel.

**Honest limits**:
- No edge is proven. The only positive lab rows are small samples (SECTOR_ROT n 39, PAIRS_FUT n 33, MOM_12_1 n 25),
  survivorship-biased (218 current stocks) and partly market beta.
- Jane Street's edge (market making, latency, balance sheet, internalised flow) is not available to a retail paper book.
  What was adopted is the discipline: relative value, after-cost hurdles, passive execution, measurement and risk limits.
- There are no bid/ask quotes for stocks or futures, so passive fills are judged on last prices and 1-minute bars.
- `PARITY_ARB` and `CAL_SPREAD` will rarely trade, and parity uses chain snapshots up to 25 s old.
- Expect far fewer trades. Every agent behind day one's 79 intraday trades is now SHADOW, so they trade no capital.
  Day one was not replayed through the new gate.

### AI Workflow Studio + Agentic Recommendations (2026-12-16, uncommitted)
Owner request (2026-12-16): an n8n/Dataiku-style drag-and-drop **AI Workflow** section (backtests, workflow prep, ML training
and testing, neural networks, pretrained CV and NLP, a data dashboard) as the main feature, then an **agentic
recommendation** system (what to buy/sell and how much, futures and option strategies with probabilities, options to
sell, news, indices, whole market, risk management). Both are research/paper only: no order path exists.

**AI Workflow Studio** (`services/api/nexus/flow/`, UI `apps/web/src/tt/flow/` + `pages/Flow.tsx`, route `#/flow`)
- 68 node types in 13 categories (data sources, prep, features, labels, ML, AutoML, neural nets, pretrained CV, NLP,
  backtests, options strategies, evaluation, publish). The catalog drives both the UI and server-side validation.
- Engine: typed ports, cycle check, per-node signature-hash cache (a re-run after an edit recomputes only downstream
  nodes), run-to-node, error isolation (failed node → downstream skipped).
- Heavy work runs in `flow/worker.py`, a separate low-priority uv process (torch 2.15 CPU, torchvision, transformers,
  LightGBM, XGBoost, scikit-learn) talking JSON lines. The environment is stripped of DHAN*/ANTHROPIC*/NEXUS_HOLDOUT*.
  `flow/` imports no broker/HTTP/AI client (test-enforced).
- 10 templates. Real-data runs (one-shot worker): momentum 4.3 s (CAGR 23.6%, Sharpe 1.09, MaxDD −21.8%);
  LightGBM 21 s (OOS AUC 0.532, IC −0.000); AutoML (logistic) AUC 0.539, within-date AUC 0.497, IC −0.025; LSTM 43 s
  AUC 0.533; Transformer 150 s AUC 0.537; ResNet18 chart-image CNN 68 s AUC 0.485; FinBERT 34 s (863 headlines, event
  study 300 events); iron condor 840 trades, win 85%. **No template shows a cross-sectional edge after the leak fixes**
  (within-date AUC ≈ 0.50); portfolio returns are mostly market beta and survivorship-biased.
- Fixed while testing: `hold` (holding period: future information) leaked into features (AUC 0.798 → 0.539 after
  adding it to RESERVED); the barrier label counted timeouts as 0 (now "sign" by default, de Prado); AutoML now selects
  on within-date AUC; pandas 3 datetime units broke `astype(int64)//1e9` (new `epoch_s`); read-only array writes.
- UI: palette (search, drag or click-to-add with auto-connect), React Flow canvas with typed handles, undo/redo,
  copy/paste, shortcuts, inspector (settings/results/logs; tables, charts, heatmaps, images), run polling, Colab export,
  data explorer `#/flow/data` (3-year cache, long export since 2010, news, published signals).

**Agentic Recommendations** (`services/api/nexus/recs/`, UI `pages/Recs.tsx`, route `#/recs`)
- Agents (pure functions in `agents.py`, maths in `quant.py`): market strategist (stance, exposure cap, hedge ratio),
  equity analyst (six daily factors + news + model votes + tape), futures desk (score + OI buildup, lots and margin),
  options strategist (IV vs GARCH/RV regime × view → condors/credit/debit spreads/straddles on the live chain; max P/L,
  breakevens, margin, fees, POP market-implied and historical; options-to-sell list; fills at bid/ask and every EV is
  per lot **after round-trip fees**), index analyst, news analyst, risk manager (risk per idea, VIX cut, gross cap,
  sector cap, basket VaR/ES, beta hedge in NIFTY lots, Master AI book alerts) and a CIO (positive-expectancy ideas that
  fit the sizing, at most 2 stocks per sector, allocation split). The CIO gives each asset class its own slots (6 stocks,
  3 futures, 3 options; spare slots go to the next-best idea of any class) because the R figures are not comparable:
  stock/futures R is the calibrated decile result, option R a replay of the underlying's own moves. Without the slots
  the live list was 12 options out of 12.
- Probabilities are calibrated on stored history: the same barrier rule (2 ATR stop, 3 ATR target, 10 sessions,
  0.25% cost) by score decile, Wilson 95% intervals. Real data (708 stocks, 2023-07 → 2026-11, 97,814 cases): top decile
  ended in profit after costs **49.9% (48.9–50.9%) vs 47.6%** for all stocks, average **+0.056 R vs +0.005 R**. Small, and
  inflated by survivorship (today's stock list); shown with that caveat everywhere.
- `desk.py`: snapshot from the live board/option desk/Master AI in the event loop, agents in a worker thread (first
  cycle 3.7 s incl. history load + calibration, then **0.58 s** with 220 chains), every 60 s in session or while the
  board is still seeding, 15 min otherwise, and at once when seeding finishes (before that, entries fall back to the
  last stored close and the UI says so). History = Master AI 3-year cache + long export (identical on all 220
  overlapping stocks); symbols with more than 6 "split" repairs are dropped as bad data (AQYLON had 881). Model votes
  count only when fresh and with OOS AUC ≥ 0.52: the Colab XGBoost + temporal-CNN signals file (OOS AUC **0.521**)
  qualifies, barely; the 0.506 seen earlier was the 20-stock smoke run of the morning job, not the production model.
- Track record (`data/recs/recs.db`): every CIO idea listed during market hours, marked each minute (stop wins a
  same-bar tie; entry day uses last prices only), options settled on the underlying after expiry; results in R **after
  costs** (round-trip cost % in R for stocks/futures, estimated fees for options: the same basis as the calibration);
  hit rates with Wilson intervals and predicted-vs-realised calibration.
- Routes: `GET /api/v1/recs/state`, `GET /api/v1/recs/track`, `POST /api/v1/recs/settings` (validated),
  `POST /api/v1/recs/refresh`.

**Tests**: `tests/test_flow.py` 23 passed (incl. the run starting before a cold worker is ready, and cancel during
start-up); `tests/test_recs.py` 22 passed (barrier formula vs scale function and Monte Carlo, reflection principle,
Wilson, sizing caps/lots, condor/spread P&L and breakevens, risk-neutral POP fairness, VaR/ES, planted-edge
calibration, end-to-end desk on a synthetic snapshot with strict JSON and net-of-fee EVs, CIO class slots, track-record
marking after costs, recompute when the board finishes seeding, settings validation, routes, import guard).
Full backend: `uv run pytest` **409 passed in 60.01s**. Web: `npx tsc --noEmit` clean, `npx vitest run` 8 passed,
`npm run build` ok (Flow chunk 302 KB / 102 KB gzip, Recs 53 KB / 14 KB gzip, both lazy).
`python -I scripts/secret_scan.py`: scanned 392 files: CLEAN.

**Live verification (2026-12-16, Dhan LIVE_READ_ONLY, gateway restarted by the Watchdog at 14:01, 19:26 and 19:37)**
- 14:02 first live cycle: 932 history symbols (AQYLON dropped), 225 futures, 648 news items, 1 model source (Colab,
  OOS AUC 0.521, used), no agent failures, 5.8 s. By 19:21 the desk had run 102 cycles and the track record held 35
  open ideas (26 option structures, 9 stocks), all marked against live prices; none has closed yet (10-session
  horizon / expiry), so there is no realised hit rate yet.
- Found on the live data and fixed in the evening: (1) the CIO list was 12 options out of 12 (option replay R is larger
  than calibrated stock R) → per-class slots; (2) option EV ignored fees → net of fees (on the 13:46 snapshot most
  structures turned negative; only one straddle stayed positive); (3) track-record R was before costs for
  stocks/futures → after costs, matching the calibration (the 9 stock ideas recorded before the change get the default
  0.25% round trip; the 26 option ideas recorded before it carry no fee estimate and settle gross); (4) after a restart the first cycle priced entries off the
  previous close while the board seeded (stance read RISK-ON +1.2 against live NIFTY −1.0%) and the next cycle was 15 min
  away → 60 s cycles while seeding plus an immediate recompute; with live prices the stance is neutral +0.81
  (breadth 273 up / 601 down); (5) `POST /api/v1/flow/run` held the request ~30 s while a cold worker started → the
  run id returns at once and the editor warms the engine when it opens.
- Option desk: after every restart the chains rebuild at 6 calls/min (1 → 4 → … of 225), so the options tab is thin
  for the first ~40 min after a restart.
- Browser (Chrome, `#/recs/*` and `#/flow`): every recs tab renders (overview, stocks, futures, options, indices, news,
  risk, track record, method & settings); no app console errors. The RSI template ran from the editor in 5.4 s (218 stocks
  × 747 sessions, 131 trades, win 53%, +0.07 R; portfolio CAGR 4.8%, Sharpe 0.48, MaxDD −10.6%); the same graph through
  the API took 7.1 s of compute on a cold worker (import 4.5 s).
- Master AI kept running across the restarts: NAV ₹49,13,231 at 19:39 (−1.7% on day one, ₹38.5 k of it charges),
  13 open trades, no errors.

**Guided building in the AI Workflow editor (2026-12-16 evening, web only, uncommitted)**
- A "+" after every loose end of the graph, none after result steps (🏁: every output is a report, or there is no
  output: backtests, evaluations, tables, event study). Amber "+" on required inputs that are still empty.
- The "+" opens a next-step menu: ★ recommended steps for that output (with the reason), links to steps already on the
  canvas, then every compatible step; search ranks name matches first, Enter adds the top match. The menu never covers
  its step: beside the "+", else below/above it, else the canvas slides so it fits.
- Coach line above the canvas (one tip at a time, `n/m ›` to cycle) with a one-click action: start with data, connect a
  missing input, insert a missing target / signal / field producer **before** the step that needs it (e.g. the Rule
  builder's default rule uses `sma_200_dist`, so Daily → Technical → Rule builder now asks to insert Moving averages
  instead of failing at run time), add a result step, run, open results. A run error `has no field 'x'` becomes the
  same insert action, then "Run again" once the producer is upstream.
- Numbered run order on every step, a stages strip (Data › Features › Target › Model/signal › Result) and a clickable
  run-order strip at the bottom with live status (running / done / cached / error); wires into a running step animate.
- Logic is pure and tested in `apps/web/src/tt/flow/guide.ts` (`analyse`, `coach`, `suggestNext/suggestFeed`,
  `insertionEdge`, `fieldRefs/producerOf`, `placeMenu`).
- Checks: `npx tsc --noEmit` clean; `npx vitest run` **28 passed** (8 old + 20 `guide.test.ts`); a one-off test against
  the live catalog (68 nodes) confirmed all 10 templates are clean (no loose ends, no missing inputs, no needs, coach
  "Ready") and that the real Rule builder defaults trigger the Moving-averages insert (test deleted after); `npm run
  build` ok (Flow chunk 330 KB / 112 KB gzip); `python -I scripts/secret_scan.py`: scanned 394 files: CLEAN.
  Backend unchanged (409 passed above).
- Browser (Chrome, 1536×674): empty canvas → "+" → Technical indicators → Rule builder → coach "Insert Moving averages"
  → "+" → Trade backtest → "Ready: 5 steps … → 1 output" → Run: done in 8.3 s, all run-order chips ✓, coach "Done …
  Open results" (155 trades, win 53%, +0.07 R: a demo run, no edge claimed). LightGBM template: 0 "+", 17 numbered
  steps, 5 outputs, "Ready". No console errors.

## Workspaces (all 25 rail entries)
| # | Workspace | State | Evidence |
|---|---|---|---|
| 1 | Global Command Centre | ✅ | e2e `terminal.spec` (8 cases) |
| 2–4 | India / US markets, Global assets | ✅ demo / 🟡 live | `test_markets.py`; e2e `markets.spec` |
| 5–6 | Chart Lab, Heatmaps | ✅ demo / 🟡 live | e2e `terminal.spec` |
| 7 | Screener (curated + full catalog from the local store) | ✅ demo / 🟡 live | `test_backfill.py`; e2e `research.spec`, `store.spec` |
| 8 | Company intelligence + technicals | ✅ demo / 🟡 live | `test_research.py`; e2e `research.spec` |
| 9 | Options Lab | ✅ demo / 🟡 live | `test_options.py`; e2e `options.spec` |
| 10 | Futures Lab (basis, carry, fair value, calendar spreads) | ✅ demo / 🟡 live | `test_markets.py`; e2e `markets.spec` |
| 11 | Microstructure (20/200 depth) | ✅ demo / 🟡 live | `test_depth.py`; e2e `depth.spec` |
| 12 | Closing auction monitor | ✅ demo / 🟡 live | `test_streams.py`; e2e `auction.spec` |
| 13–15 | Macro Lab, Economic calendar, Fixed income (FRED/ALFRED) | ✅ demo / 🟡 live | `test_macro.py`; e2e `macro.spec` |
| 16 | News intelligence | ✅ demo / 🟡 live | API tests |
| 17 | Institutional holdings (quarterly FII/DII changes) | ✅ demo / 🟡 live | `test_markets.py`; e2e `markets.spec` |
| 18 | Portfolio (manual, multi-currency, XIRR/TWR; read-only broker view) | ✅ demo / 🟡 live broker | `test_workbench.py`; e2e `workbench.spec` |
| 19 | Risk (VaR/ES, contributions, beta, stresses) | ✅ | `test_workbench.py`; e2e `workbench.spec` |
| 20 | Quant lab (correlation, PCA, cointegration with FDR) | ✅ | `test_workbench.py`; e2e `workbench.spec` |
| 21 | Backtesting studio (next-open fills, costs, walk-forward) | ✅ | `test_workbench.py` (look-ahead test); e2e `workbench.spec` |
| 22 | AI analyst (opt-in, read-only tools) | ✅ with a scripted client / 🟡 live API | `test_stage4.py`; e2e `stage4.spec` |
| 23 | Alerts + signal rules + email/Telegram channels | ✅ / 🟡 channels | `test_alerts.py`, `test_stage4.py`; e2e |
| 24 | Paper trading + journal | ✅ | `test_stage4.py`; e2e `stage4.spec` |
| 25 | Data administration (capabilities, sockets, store, backfills, recorder) | ✅ | API tests; e2e `store.spec` |
| — | Tick recording and replay (opt-in) | ✅ | `test_markets.py`; e2e `markets.spec` |
| — | Live order execution | ⛔ not authorized | allowlist + tests; no order route exists |

## Test results (actual output, final run of `scripts\test.ps1`, 2026-12-03)
```
=== backend pytest ===          179 passed in 12.03s
=== web typecheck ===           tsc 7.0.2: exit 0
=== web unit tests ===          Test Files 1 passed (1) · Tests 8 passed (8)
=== web build ===               dist: 960 kB JS / 262 kB gzip, 165 kB CSS
=== e2e (Edge) ===              17 passed (1.0m)
=== secret scan ===             scanned 151 files: CLEAN
ALL CHECKS PASSED
```

## Performance (`scripts\perf.ps1`, DEMO, 2026-12-03)
- Hub, 500 instruments × 3 sockets: poll median 16 ms (first 263 ms), flush median 8 ms.
- Browser, 500 streaming watchlist symbols, 30 s: 60.1 fps, worst frame 17 ms, 0 long tasks, main thread 44 ms/s,
  34 of 500 rows in the DOM (windowed), heap 7.7 → 8.4 MB after GC, first quote 0.6 s after navigation.
- Full NSE backfill (3,225 equities, DEMO generator, real master): 56 s, worst event-loop gap 26 ms, 965k bars, 82 MB.
  Full-catalog screen over it: 2.1 s in a worker thread, then cached until the store changes.
- Screener (curated, DEMO): longest event-loop stall 126 ms on first load (was 2.6 s before ADR-007).
Before/after history: the watchlist went from 24 long tasks and 117 ms hitches to none by windowing; the backfill went
from 146 s and a 1,033 ms stall to 56 s / 26 ms by writing each chunk in one transaction from a worker thread.

## Bugs found and fixed by tests during Stages 2–4
- Live quotes would stop above 1,000 subscribed instruments (oversized request) → split and paced.
- Command palette kept a stale query on fast reopen and late results could steal Enter → fresh dialog, exact command first.
- Demo closing auction leaked the close of a session still in progress → uses the last completed session.
- Six WebSockets possible against Dhan's limit of five → shared socket budget, idle sockets released.
- TWR valued period ends after the boundary transaction → valued before the flow.
- Backtest added the overnight gap and the intraday move instead of compounding them → (1+gap)(1+intraday)−1.

## Owner actions (blocking live use)
1. **Rotate the Dhan credentials** (the old file was exposed) and put fresh values in `.env`; then run LIVE_READ_ONLY
   and watch Data admin turn capabilities `verified`. Record any payload differences in DHAN_CAPABILITIES.
2. Optional keys: `FRED_API_KEY` (macro, calendar, curve, live ribbon/macro values), `ANTHROPIC_API_KEY` (analyst),
   SMTP / Telegram settings (alert channels), `NEXUS_DHAN_US_STREAM=1` only after confirming the Global Stocks entitlement.
3. Check whether your data subscriptions allow local storage before enabling tick recording or backfills.

## Known limitations
- Exchange holiday calendars are not loaded (weekdays assumed; labelled). Option/future expiries come from the master when cached.
- Demo data is a toy generator: every demo value is labelled SIMULATED and must not be used as research evidence.
- Index options/futures only; paper trading is INR, long-only; portfolios value USD at the current USD/INR (also inside TWR).
- Depth: displayed depth only, at most 50 instruments at 20 levels and 2 at 200 levels within the 5-socket budget.
- Daily FII/DII exchange flows have no licensed source; the holdings page shows quarterly shareholding changes instead.
- The data-quota counter is in memory; the JS bundle (960 kB) is not code-split; `api/types.ts` is mirrored by hand.
