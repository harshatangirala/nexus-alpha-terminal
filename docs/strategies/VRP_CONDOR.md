# VRP_CONDOR: Index iron condor (volatility risk premium)

*Card generated 2026-12-17 from the live snapshot at 22:53 IST (GET only), the offline lab re-score and the factory run. Paper fund only; no live order path exists.*

| | |
|---|---|
| Style / instruments | options / NIFTY / BANKNIFTY weekly or monthly options: short strangle with long wings; delta-hedged with futures |
| Thesis | Index implied volatility usually exceeds the volatility that follows (a premium for insurance). Sell it when at-the-money IV is at least 10% above the GARCH(1,1) forecast for the same horizon, with defined risk. |
| Source | Carr & Wu (2009) variance risk premia; Bakshi & Kapadia (2003); Hull ch 12, 19, 23 |
| Licence now | **PROBATION**: backtest UNPROVEN (avg +0.01R): small size until the live record proves it |
| Licence after this branch is merged (expected at the first review) | **SHADOW (lab evidence below clustered t 2.0)** |

## Economic rationale: who is on the other side

Who pays: hedgers who overpay for index options (variance risk premium, Carr & Wu 2009). Real premium, but a short-volatility book: small gains, rare large losses that a 3-year sample rarely contains.

## Evidence

* **Lab (fund's own backtest, MODEL-PRICED: India VIX as every strike's IV (no skew), 7-day expiries, Rs 0.5 spread a leg):** 43 trades, mean +0.006R, verdict UNPROVEN, t 0.08 against hurdle 2.97.
* **Re-scored with independence by session (this review):** t per trade 0.51 -> clustered by entry day 0.51 over 38 days (by week 0.51); daily-P&L Sharpe 0.23/yr; deflated Sharpe with 18 trials 0.07, with 135 trials 0.01; beta to NIFTY 0.02; CAPM alpha +0.7%/yr on Rs 10 L (t 0.28).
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
