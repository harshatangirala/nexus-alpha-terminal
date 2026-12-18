# LONG_VOL: Long straddle when IV is cheap

*Card generated 2026-12-17 from the live snapshot at 22:53 IST (GET only), the offline lab re-score and the factory run. Paper fund only; no live order path exists.*

| | |
|---|---|
| Style / instruments | options / NIFTY / BANKNIFTY at-the-money straddle (buy call + put) |
| Thesis | When implied volatility is well below the GARCH forecast, options are cheap relative to the moves expected. Buy the at-the-money straddle if the forecast probability of moving past the breakevens is high enough. |
| Source | Goyal & Saretto (2009) IV vs historical volatility; Hull ch 12, 23 |
| Licence now | **PROBATION**: backtest WARMING UP (avg +0.14R): small size until the live record proves it |
| Licence after this branch is merged (expected at the first review) | **SHADOW (lab evidence below clustered t 2.0)** |

## Economic rationale: who is on the other side

Who pays: option sellers when realised beats implied. The opposite side of VRP: negative carry by design; it is insurance, not alpha.

## Evidence

* **Lab (fund's own backtest, MODEL-PRICED: India VIX as IV, 30-day straddles held up to 18 sessions):** 10 trades, mean +0.140R, verdict WARMING UP, t 0.42 against hurdle 2.97.
* **Re-scored with independence by session (this review):** t per trade 0.70 -> clustered by entry day 0.70 over 10 days (by week 0.70); daily-P&L Sharpe 0.53/yr; deflated Sharpe with 18 trials 0.10, with 135 trials 0.02; beta to NIFTY -0.02; CAPM alpha +3.1%/yr on Rs 10 L (t 0.63).
* **Live paper record:** none.
* **Shadow record:** none.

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
