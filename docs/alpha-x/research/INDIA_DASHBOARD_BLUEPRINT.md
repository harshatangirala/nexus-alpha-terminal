# India trading dashboard blueprint (Alpha X, 2026-12-03)

Companion to [INDIA_STRATEGY_RESEARCH.md](INDIA_STRATEGY_RESEARCH.md). Scope: Indian markets plus the global economy
as an input; US equities are shown only as global cues.

## Design rules

1. **Every number has a time and a source.** Each tile shows observed time, source and staleness (the terminal's
   envelope already carries `observed_at`, `source`, quality bits). Stale data is greyed out, never silently reused.
2. **Net of Indian costs, always.** Any expected return, edge or payoff is shown after the dated `IN-2026-12-03`
   fees and a slippage estimate, with the round-trip cost in basis points next to it.
3. **Risk before direction.** Our own history says volatility, tail risk and drawdown are forecastable and direction
   mostly is not. Panels lead with the risk state (overlay on/off, vol forecast, event proximity), then signals.
4. **Research status is visible.** A signal carries a badge: `RESEARCH` (not tested), `TESTING` (pre-registered,
   running), `PASSED DEV` (passed development data), `FORWARD` (in the forward test), `FAILED` (kept visible as a
   negative result). Nothing is shown as a recommendation; the terminal stays read-only with paper trading only.
5. **Explain the number.** Each model output opens a reason card: inputs, their values, the rule or model, its
   test record (haircut Sharpe, DSR, PBO, trial count) and the date it was last re-validated.
6. **Fast.** Stale-while-revalidate for every panel (already in place for quotes and chains); heavy models run in
   the background scheduler and publish results; the UI never waits on a model fit.

## Desks and panels

Existing rail codes are in brackets. "Extend" = existing panel gains features; "New" = new panel.

### 1. Morning brief (New, `MB`, opens first between 08:00 and 09:15 IST)
- Overnight global cues with the time each was observed: US close and futures, Asia opens, USD/INR, Brent, gold,
  US 10Y/2Y, US VIX, DXY; GIFT Nifty only if a licensed feed exists.
- Gap model (I1/M1): predicted NIFTY and BANKNIFTY open gap with an interval, and its forward-test record.
- Risk state: tail-risk overlay (O3), correlation stress (M5), India VIX level and term structure, event calendar for
  today and the expiry week, F&O ban list, results due today for watchlist names.
- Yesterday's archive health (gaps, reconnects) and FII/DII provisional flows once sourced.

### 2. India market [IN] (Extend)
- Breadth (advance/decline, % above 50/200-DMA) by NIFTY 50/200/500; sector relative strength with 1/3/6/12-month
  momentum (feeds S2); 52-week highs/lows; price-band hits; index contribution.
- Regime ribbon: macro regime (M2), overlay state (O3), stress meter (M5).

### 3. Swing desk (New, `SW`; uses Screener [SC], Chart [CH], Company [CO])
- Ranked lists for the selected programmes: sector dual momentum (S2), residual momentum (S1), multifactor (S4),
  each with its research badge, target weights, the no-trade band, and the turnover the band avoided.
- Per-name card: momentum, residual momentum, volatility, liquidity (ADV, participation of a Rs 10 lakh order),
  F&O eligibility (for the short leg), upcoming results date, distance to price band.
- Trade-EV calculator: entry, stop and target → probability of target-before-stop (first-passage model with the
  forecast volatility and a chosen drift), expected value after costs, breakeven win rate, expected holding days.

### 4. Intraday desk (New, `ID`; with Market depth [MS], Closing auction [AU])
- Opening dashboard: actual vs predicted gap, opening-range levels, first-30-minute return and the intraday-momentum
  signal for the last half hour (I2), VWAP and deviation, realised intraday volatility vs forecast.
- Order-book imbalance and microprice for depth-20 names (research only until AX-REC development data exists).
- Closing-auction monitor: indicative price vs last trade, imbalance history (I3).
- Cost strip: round-trip bps for the instrument and order size; time-of-day spread profile.

### 5. Options desk [OP] (Extend)
- Volatility cockpit: ATM IV, HAR/GARCH realised-volatility forecast to expiry, the VRP spread (IV − forecast) with
  its historical percentile, IV term structure across weekly/monthly, skew (25-delta risk reversal), put/call OI
  and max-pain as descriptive context only.
- VRP harvesting gate (O1): shows each condition (spread above margin, no event before expiry, term structure not
  inverted, overlay off) as pass/fail; the gate is advisory and labelled with the study's research badge.
- Payoff builder (exists) priced off the live chain, with fees per leg, margin estimate, max loss, breakevens,
  probability of profit under the forecast distribution, and stress under a 2-sigma and a 2020-style gap.
- Expiry-day panel: extra ELM on short options, time to expiry, gamma exposure around strikes.

### 6. Macro and global [MA, EC, FI, GL] (Extend)
- India: CPI headline/core and their spread, IIP, GDP, repo rate path, liquidity, INR trade-weighted trend, FPI flows.
- Global: US rates and curve, Fed path, Brent, DXY, China/Asia indicators; each with release time and next release.
- Event calendar with historical NIFTY reaction (mean and spread of the move on RBI, Budget, CPI, FOMC days).
- Macro regime classifier (M2) with its inputs shown.

### 7. Risk and portfolio [PF, RK] (Extend)
- Book volatility vs target (M4), exposure by sector/factor, beta to NIFTY, liquidity-adjusted exposure.
- Expected shortfall from the GARCH-EVT model; historical stress replays: 2008, March 2020, November 2016
  demonetisation, 4 June 2024 election-result day; overnight-gap scenarios from global shocks.
- Overlay log: when O3/M5 fired, what was cut, and the outcome.

### 8. Research lab [BT, QL] (Extend)
- GENESIS view: catalog of pre-registered India studies, their state (PROPOSED → … → CANDIDATE/REJECTED), trial
  counts, Sharpe haircut, DSR, PBO, and the evidence-register hash for every reported number.
- Backtest panel gains India costs, no-trade bands, PIT universe selection and the Harvey-Liu haircut line.

### 9. Data status [DA] (Extend)
- Feeds and token state (exists); archive lanes with rows per day, gaps and disk; data-rights status per source.

## Models behind the panels

| Model | Desk(s) | Status |
|---|---|---|
| HAR-RV and GARCH(1,1) volatility forecast | Options, Swing (sizing), Risk | signal code in `nexus_research.india.signals` |
| GARCH-EVT VaR-spread tail-risk overlay (O3) | all | signal code done; study GX-IN-O3 drafted |
| Correlation stress: largest-eigenvalue share and absorption ratio (M5) | Brief, Risk | signal code done |
| 12-1 and residual momentum (S1), sector dual momentum (S2) | Swing | signal code done; studies drafted |
| Volatility targeting + no-trade bands (M4) | Swing, Risk | code done |
| Global-cue gap model (I1/M1) | Brief, Intraday | as-of alignment helper done; model after locks are signed |
| First-passage trade EV with Indian costs | Swing, Intraday | `nexus_research.india.trade_ev` |
| LightGBM on the v3 technical features (carried over) | Swing (challenger) | reused from GX-R001 |
| Sentiment/NLP (Dhan news, FinBERT) | events only | challenger; not before the event calendar |

## Build order

1. Signals and calculators in the research package (this commit), with tests.
2. After the owner signs AX-IN-HIST/AX-IN-FWD: download India development data (≤ 2024-12-31), run GX-IN-O3, S2, S1,
   O1, I1/I2 in that order; record every result, including failures.
3. Publish the passing signals to the terminal through a read-only `/api/v1/signals` endpoint fed by the scheduler;
   build the Morning brief, Swing desk and the Options vol cockpit first, then the Intraday desk.
4. Forward-test anything that passed development data before it is labelled `FORWARD`.
