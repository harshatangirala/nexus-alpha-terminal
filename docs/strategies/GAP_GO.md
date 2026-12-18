# GAP_GO: Gap and go

*Card generated 2026-12-17 from the live snapshot at 22:53 IST (GET only), the offline lab re-score and the factory run. Paper fund only; no live order path exists.*

| | |
|---|---|
| Style / instruments | intraday / F&O stocks, intraday (MIS), long and short |
| Thesis | Overnight news gaps that hold for the first 15 minutes keep trending (global cues priced in late). |
| Source | Overnight-return literature; INDIA_STRATEGY_RESEARCH I1 |
| Licence now | **SHADOW**: backtest NOT WORKING (avg -0.11R, t -2.0): shadow trades only, no capital, until its shadow record turns positive |
| Licence after this branch is merged (expected at the first review) | **SHADOW** |

## Economic rationale: who is on the other side

Who pays: traders who fade overnight news. Gap continuation competes with the auction's own price discovery.

## Evidence

* **Lab (fund's own backtest, 5-minute bars, about 40 sessions):** 414 trades, mean -0.108R, verdict NOT WORKING, t -2.04 against hurdle 2.97.
* **Re-scored with independence by session (this review):** t per trade -1.79 -> clustered by entry day -0.69 over 38 days (by week -0.85); daily-P&L Sharpe -1.78/yr; deflated Sharpe with 18 trials 0.01, with 135 trials 0.00; beta to NIFTY -0.02; CAPM alpha -114.3%/yr on Rs 10 L (t -0.82).
* **Live paper record:** 5 trades, net Rs 6,475 (charges Rs 1,016), mean +0.53R.
* **Shadow record:** 2 trades, mean -0.66R.

## Assumptions and whether Indian data meets them

* Universe = today's listed / F&O stocks: **survivorship not met** (delisted and demoted names are missing).
* Daily candles split/bonus adjusted (verified on BAJFINANCE, HDFCBANK, NESTLEIND, IOC), **not dividend adjusted** in the Dhan cache.
* Lab sample about 3 years of daily bars and about 40 sessions of 5-minute bars: one regime.
* Market beta: the lab's R is raw, not beta-adjusted, unless the agent has an excess-return measure.

## Kill and promotion rules (after this branch)

* SHADOW -> PROBATION: at least 30 shadow trades (60 after a strongly negative lab) and the always-valid boundary at family error 0.20/23 with mean >= +0.05R; or the lab reaching clustered t >= 2.0.
* PROBATION -> LIVE: at least 25 probation trades clearing the always-valid boundary at family error 0.05/23.
* PROBATION -> SHADOW: P(edge > 0) < 25% after 12 trades, a cumulative loss of 5R, a lab at t <= -3, or (lab-granted licences only) a lab below the probation bar with no live record that clears it.
* LIVE -> SHADOW: a drawdown of 8R or P(edge > 0) < 20% over the last 60 trades (15 at least); LIVE -> PROBATION below 35%.
