# SECTOR_ROT: Sector rotation (monthly)

*Card generated 2026-12-17 from the live snapshot at 22:53 IST (GET only), the offline lab re-score and the factory run. Paper fund only; no live order path exists.*

| | |
|---|---|
| Style / instruments | swing / F&O stocks, delivery (CNC) basket, monthly |
| Thesis | Sector momentum persists; holding leaders of the two strongest sectors, in cash when the market trend is down. |
| Source | Moskowitz & Grinblatt (1999) industry momentum; 151 Strategies s4.1.1-4.1.2; INDIA_STRATEGY_RESEARCH S2 |
| Licence now | **PROBATION**: backtest PROMISING (avg +0.66R): small size until the live record proves it |
| Licence after this branch is merged (expected at the first review) | **SHADOW (lab evidence below clustered t 2.0)** |

## Economic rationale: who is on the other side

Who pays: slow-moving sector allocation. 35 lab trades over 11 sessions is one bet repeated, not 35 observations.

## Evidence

* **Lab (fund's own backtest, daily bars; R in excess of NIFTY is the verdict measure (long-only books earn beta)):** 39 trades, mean +0.676R, verdict PROMISING, t 1.41 against hurdle 2.97.
* **Re-scored with independence by session (this review):** t per trade 1.18 -> clustered by entry day 1.09 over 11 days (by week 1.09); daily-P&L Sharpe 0.43/yr; deflated Sharpe with 18 trials 0.05, with 135 trials 0.00; beta to NIFTY 0.18; CAPM alpha +10.7%/yr on Rs 10 L (t 0.63).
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
