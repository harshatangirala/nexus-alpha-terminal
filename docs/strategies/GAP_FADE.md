# GAP_FADE: Gap fade

*Card generated 2026-12-17 from the live snapshot at 22:53 IST (GET only), the offline lab re-score and the factory run. Paper fund only; no live order path exists.*

| | |
|---|---|
| Style / instruments | intraday / F&O stocks, intraday (MIS), long and short |
| Thesis | Large gaps that fail in the first 15 minutes partially fill toward the previous close. |
| Source | Gap-fill studies; competes directly with GAP_GO: the scoreboard decides |
| Licence now | **SHADOW**: backtest NOT WORKING (avg -0.08R, t -1.3): shadow trades only, no capital, until its shadow record turns positive |
| Licence after this branch is merged (expected at the first review) | **SHADOW** |

## Economic rationale: who is on the other side

Who pays: overnight uninformed flow (Lou, Polk & Skouras 2019). Plausible, but on daily bars the open print is both signal and fill; needs 5-minute entry.

## Evidence

* **Lab (fund's own backtest, 5-minute bars, about 40 sessions):** 266 trades, mean -0.083R, verdict NOT WORKING, t -1.35 against hurdle 2.97.
* **Re-scored with independence by session (this review):** t per trade -1.40 -> clustered by entry day -0.83 over 38 days (by week -0.98); daily-P&L Sharpe -1.40/yr; deflated Sharpe with 18 trials 0.00, with 135 trials 0.00; beta to NIFTY -0.37; CAPM alpha -17.6%/yr on Rs 10 L (t -0.28).
* **Strategy factory (independent long/short re-implementation):** not testable on daily bars (see FACTORY_2026-12-17.md).
* **Live paper record:** 4 trades, net Rs -2,863 (charges Rs 1,436), mean -0.12R.
* **Shadow record:** 3 trades, mean +0.16R.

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
