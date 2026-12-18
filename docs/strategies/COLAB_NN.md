# COLAB_NN: Colab neural / boosted-tree model

*Card generated 2026-12-17 from the live snapshot at 22:53 IST (GET only), the offline lab re-score and the factory run. Paper fund only; no live order path exists.*

| | |
|---|---|
| Style / instruments | ml / F&O stocks, delivery (CNC), long only |
| Thesis | A model trained on Google Colab (LightGBM + a temporal CNN, walk-forward, purged) writes next-days probabilities to Google Drive; the agent buys the most confident names when the file is fresh and the model's out-of-sample AUC beats 0.52. |
| Source | Gu, Kelly & Xiu (2020) Empirical asset pricing via machine learning; Lopez de Prado (2018) purged CV |
| Licence now | **PROBATION**: trades only when its out-of-sample AUC gate passes |
| Licence after this branch is merged (expected at the first review) | **PROBATION (rule: external AUC gate)** |

## Economic rationale: who is on the other side

Who pays: unclear. A gradient model on price features; within-day AUC 0.518 on 1.17 M rows is statistically, not economically, different from a coin (top-decile hit after cost 0.502).

## Evidence

* **Lab (fund's own backtest, evaluated out of sample on Colab (model card)):** 0 trades, mean N/AR, verdict NO BACKTEST, t N/A against hurdle N/A.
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
