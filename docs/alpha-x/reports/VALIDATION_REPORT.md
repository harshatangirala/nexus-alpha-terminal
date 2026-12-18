# Independent validation report (G0-G4 software, 2026-12-03)

What has been checked independently of the code under test, and how. "Independent" here means a different
implementation, a published value, a hand calculation or an exact legacy result, not the same code twice.

| Component | Validation | Result |
|---|---|---|
| Reproduction pipeline | Exact match to frozen v3 tables (72 scores) | max diff 6e-7 |
| Claims in the specs | Recomputed from v3 tables | 13 MATCH, 5 QUALIFIED, 0 mismatch |
| AUC, macro-F1, R² | scikit-learn | identical to 1e-12 |
| BH | `scipy.stats.false_discovery_control` | identical |
| Holm, BH | hand-computed example | exact |
| Expected max Sharpe (DSR benchmark) | Monte Carlo of 100 normal maxima (20,000 sims) | within 0.05 |
| PBO | pure-noise configurations (≈0.5) and one planted edge (≈0) | 0.2-0.8 and < 0.05 |
| Block bootstrap | identical models (p = 1) and a known shift (exact estimate, p < 0.01), seed determinism | pass |
| Rank IC (vectorised) | `scipy.stats.spearmanr` per row | identical |
| Splits | explicit overlap/embargo assertion on every fold; a deliberately leaky fold is caught | pass |
| PIT store | future rows (later bars, backdated corrections, late history) cannot change a past as-of snapshot | pass |
| Indian fees | hand-computed contract note (₹1 lakh delivery buy 118.74, sell 118.49) | exact |
| Simulator | next-open fill equals the hand value; costs/stress monotone; participation cap; no fill at missing price | pass |
| RL environment | Gymnasium `check_env`; projection valid for NaN/negative/huge actions; equal weight equals hand value | pass |
| Factor DSL | 30+ random expressions recomputed on data truncated at t (causality); planted reversal found | pass |
| Vault | 109 protected files re-hashed against the pinned clone; windows refuse label-crossing rows | pass |
| Evidence register | hash chain; tampering with an entry or an artifact is detected | pass |
| Archive → replay | terminal-written Parquet replayed by the research package with equal stream hashes | pass |

Test counts at this commit: research package 63, terminal backend 204, web unit 8, browser 17.

**Not yet independently validated:** Colab cross-platform reproduction (notebook ready), NSE transaction charges from
the exchange's own page (timed out; broker-printed values used), live Dhan behaviour after the token reset, PPO
results (not run), the CV/NLP pipelines.
