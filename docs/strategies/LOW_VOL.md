# LOW_VOL: Low-volatility leaders (monthly)

*Card generated 2026-12-17 from the live snapshot at 22:53 IST (GET only), the offline lab re-score and the factory run. Paper fund only; no live order path exists.*

| | |
|---|---|
| Style / instruments | swing / F&O stocks, delivery (CNC) basket, monthly |
| Thesis | Low-volatility stocks earn similar returns with less risk (leverage constraints push investors to high beta). |
| Source | Frazzini & Pedersen (2014); Blitz & van Vliet (2007); 151 Strategies s3.4 |
| Licence now | **SHADOW**: backtest NOT WORKING (avg -0.01R, t -0.1): shadow trades only, no capital, until its shadow record turns positive |
| Licence after this branch is merged (expected at the first review) | **SHADOW** |

## Economic rationale: who is on the other side

Who pays: leverage-constrained investors who overpay for volatile stocks (Frazzini & Pedersen 2014). On this survivor-only panel the sign is reversed (t -5): volatile stocks that survived to today did well, which is the survivorship bias, not evidence.

## Evidence

* **Lab (fund's own backtest, daily bars; R in excess of NIFTY is the verdict measure (long-only books earn beta)):** 68 trades, mean +0.002R, verdict UNPROVEN, t 0.01 against hurdle 2.97.
* **Re-scored with independence by session (this review):** t per trade -0.01 -> clustered by entry day -0.00 over 25 days (by week -0.00); daily-P&L Sharpe 0.07/yr; deflated Sharpe with 18 trials 0.04, with 135 trials 0.01; beta to NIFTY -0.04; CAPM alpha +1.1%/yr on Rs 10 L (t 0.12).
* **Strategy factory (independent long/short re-implementation):** best of 6 variants on 214 F&O stocks 2010-2026: LOW_VOL(hold=21,q=0.2,win=126) net -6.60 bp/day, Newey-West t -4.94 (hurdle 3.39), latest-half t -2.51, DSR 0.00, family PBO 0.5: **REJECTED**.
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
