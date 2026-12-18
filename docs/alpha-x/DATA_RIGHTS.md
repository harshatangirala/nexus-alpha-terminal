# Data, model and code rights (G0)

What each source allows, as far as can be established today. "Verify" means the terms were not read in this pass.

## Market and reference data

| Source | Used for | Terms / constraint | Status |
|---|---|---|---|
| Dhan Data APIs (Pro plan, active to 2027-01-02) | India quotes, bars, depth, options, news, company info, technicals; US quotes | Dhan terms (https://dhan.co/download-centre-pdf/DhanHQ_terms_and_conditions.pdf): personal/research use by the account holder; no resale or redistribution | Verify the full terms before archiving beyond personal research. Recorder output stays local and git-ignored. |
| Vendor US bars in `nav3_bars_66.zip` (from TriFrame `final/`) | v3 reproduction, US development | v3.1 protocol: "licensed price data used for research only" | Research only; never redistributed (the v3 repo ships no data). |
| SPY extension (Yahoo, cached by v3) | v3 reproduction | Yahoo terms: personal use | Research only. |
| SEC EDGAR | US filings | Public; fair-access policy (declared user agent, ≤ 10 requests/s; v3 used ≤ 8/s) | OK with a declared user agent. |
| FRED / ALFRED | Macro | FRED terms of use; some series carry third-party copyright | Verify per series before republication. |
| HF `Brianferrell787/financial-news-multisource` | Legacy NLP | Non-commercial licence | Legacy research only; never in a commercial service. |
| Indian exchange announcements (NSE/BSE) | India events (planned) | Exchange website terms; scraping may be prohibited | Not used until an authorised source is chosen. |

## Model weights

| Model | Licence | Constraint |
|---|---|---|
| YOLOv8 (Ultralytics), used by v3 | AGPL-3.0 | Network use triggers source obligations; keep out of any Alpha X service. |
| FinGPT on Llama-2 | Llama 2 Community Licence | Gated; acceptable-use policy; no bundling. |
| FinBERT (ProsusAI) | repository Apache-2.0 (GitHub API) | Verify the weights' model card before redistribution. |
| timm ImageNet backbones | per-checkpoint licences | Verify each checkpoint before redistribution. |

## Code (GitHub API, 2026-12-03, `research/literature/sources.json`)

* Permissive (MIT / Apache-2.0 / BSD-3): RD-Agent, Qlib, FinRL, FinRL-Meta, Gymnasium, Stable-Baselines3, d3rlpy,
  Ray, Avalanche, River, Chronos, LEAN, DhanHQ-py, dhanhq-skills, MLflow, Optuna, tsai, FinBERT, Riskfolio-Lib,
  quantstats, Feast, timm. Can be used as dependencies; vendored files keep their notices.
* Copyleft: NautilusTrader **LGPL-3.0** (dependency use fine; modified library source must be shared).
* Custom or unclear (GitHub `NOASSERTION`): AI-Scientist v1 and v2 (Sakana's own source-code licence with use
  restrictions), Minari, ABIDES, vectorbt (Apache-2.0 with Commons Clause in recent versions), QuantLib (BSD-style).
  **Reference only until the licence text is reviewed.**
* **No licence (all rights reserved):** AlphaGen (`RL-MLDM/alphagen`, also reachable as `ICT-FinD-Lab/alphagen`) and
  the DeepLOB reference code. **Reference only**: GENESIS re-implements ideas from the papers, never copies code.
* Legacy NEXUS repositories: no licence file; owned by the owner.

## Rules for GENESIS

1. No data leaves the machine except to Google Drive for the owner's own Colab runs.
2. No restricted data or text is sent to an external LLM without a licence review.
3. Recorder output, caches and model weights are git-ignored and never published.
4. Any dependency added to a production path gets a licence entry here first.
