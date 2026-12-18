# RSI2_MR: RSI-2 pullback in uptrend

*Card generated 2026-12-17 from the live snapshot at 22:53 IST (GET only), the offline lab re-score and the factory run. Paper fund only; no live order path exists.*

| | |
|---|---|
| Style / instruments | swing / F&O stocks, delivery (CNC), long only |
| Thesis | Short-term overreaction inside a long-term uptrend reverses within days (liquidity provision). |
| Source | Connors & Alvarez (2008); short-term reversal (Jegadeesh 1990); 151 Strategies s3.9 |
| Licence now | **SHADOW**: backtest NOT WORKING (avg -0.01R, t -1.4): shadow trades only, no capital, until its shadow record turns positive |
| Licence after this branch is merged (expected at the first review) | **SHADOW** |

## Economic rationale: who is on the other side

Who pays: short-horizon liquidity demanders (Connors-style mean reversion). Cost-sensitive; the lab is flat to negative after charges.

## Evidence

* **Lab (fund's own backtest, daily bars; R in excess of NIFTY is the verdict measure (long-only books earn beta)):** 2777 trades, mean -0.012R, verdict NOT WORKING, t -1.39 against hurdle 2.97.
* **Re-scored with independence by session (this review):** t per trade -1.27 -> clustered by entry day -0.93 over 439 days (by week -0.85); daily-P&L Sharpe -1.13/yr; deflated Sharpe with 18 trials 0.00, with 135 trials 0.00; beta to NIFTY 0.58; CAPM alpha -26.5%/yr on Rs 10 L (t -1.50).
* **Live paper record:** 1 trades, net Rs 1,296 (charges Rs 146), mean +0.26R.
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
