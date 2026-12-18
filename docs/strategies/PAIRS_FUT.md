# PAIRS_FUT: Cointegrated pairs (futures)

*Card generated 2026-12-17 from the live snapshot at 22:53 IST (GET only), the offline lab re-score and the factory run. Paper fund only; no live order path exists.*

| | |
|---|---|
| Style / instruments | swing / Two stock futures in the same industry: long the cheap leg, short the rich one |
| Thesis | Stocks in the same industry that are cointegrated drift apart and come back. Enter when the spread is 2 standard deviations out, exit near the mean, stop at 3.5. |
| Source | Gatev, Goetzmann & Rouwenhorst (2006); Engle & Granger (1987); Vidyamurthy (2004) |
| Licence now | **PROBATION**: backtest PROMISING (avg +0.22R): small size until the live record proves it |
| Licence after this branch is merged (expected at the first review) | **SHADOW (lab evidence below clustered t 2.0)** |

## Economic rationale: who is on the other side

Who pays: liquidity demanders in one leg of a co-moving pair (Gatev, Goetzmann & Rouwenhorst 2006). Edge decayed in US data after 2000; 33 lab trades.

## Evidence

* **Lab (fund's own backtest, pairs chosen on sessions -750..-250, traded on the last 250; futures charges, 1 bp slippage a side):** 33 trades, mean +0.221R, verdict PROMISING, t 1.56 against hurdle 2.97.
* **Re-scored with independence by session (this review):** t per trade 1.57 -> clustered by entry day 1.60 over 33 days (by week 1.64); daily-P&L Sharpe 1.40/yr; deflated Sharpe with 18 trials 0.30, with 135 trials 0.08; beta to NIFTY 0.14; CAPM alpha +59.1%/yr on Rs 10 L (t 1.40).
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
