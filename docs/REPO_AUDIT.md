# Repository audit (2026-12-02, new rows 2026-12-03, via GitHub API)

| Repository | Licence | Last push | Latest release | Decision |
|---|---|---|---|---|
| dhan-oss/DhanHQ-py | MIT | 2026-11-26 | v2.3.0 (main 2.4.0rc1) | **reference only**: payload shapes mirrored; not imported at runtime (ARCHITECTURE ADR-002) |
| dhan-oss/dhanhq-skills | MIT | 2026-06-30 | v1.0.1 | not installed. Useful read-only reference; its order-placing scripts are out of scope |
| OpenBB-finance/OpenBB | repo licence file says Apache-2.0 (API reports NOASSERTION) | 2026-11-29 | "ODP" 2026-09-30 | **hold: provenance check needed.** The URL now redirects to `openbq-org/OpenBB`, an organisation created 2026-09-11 with no name, website or verification, whose name resembles "openbb". Do not install from it until OpenBB confirms the move on an official channel |
| Fincept-Corporation/FinceptTerminal | AGPL-3.0 | 2026-11-19 | v4.5.3 | workflow inspiration only; no code reuse (network-use copyleft) |
| tradingview/lightweight-charts | Apache-2.0 | 2026-11-27 | v5.3.0 | **used** (5.3.0); attribution logo enabled as the licence requires |
| dockview/dockview (was mathuo/dockview) | per-package: `dockview`, `dockview-core`, `dockview-react` MIT | 2026-12-02 | v8.11.0 | **used** (`dockview-react` 8.11.0). `dockview-enterprise` is separately licensed: **do not install** |
| numpy/numpy | `LICENSE.txt` is BSD-3-Clause (API reports NOASSERTION) | 2026-12-02 | v2.5.5 (2026-11-15) | **used** (2.5.5, locked in `uv.lock`) by the demo generator only; no analytics depend on it |
| statsmodels/statsmodels | BSD-3-Clause | 2026-12-02 | 0.15.0 (PyPI) | **used** (pinned) for Engle-Granger cointegration and Benjamini-Hochberg; brings scipy, pandas, patsy |
| anthropics/anthropic-sdk-python | Apache-2.0 | 2026-12-01 | 2.16.0 (PyPI) | **used** (pinned) by the opt-in AI analyst only; brings httpx2 |
| TanStack/table | MIT | 2026-12-02 | (monorepo tags) | not needed so far: a small in-house windowing hook handles the 500-row watchlist (measured, BUILD_STATUS) |
| apache/echarts | Apache-2.0 | 2026-11-25 | 6.1.0 | deferred to Stage 3 (yield curves, risk, macro); Stage 2 charts are hand-written SVG/canvas |
| polakowo/vectorbt | Apache-2.0 + Commons Clause (no selling) | 2026-11-28 | v1.2.2 | optional Stage 3 engine, validated against an in-house baseline; fine for personal use |
| ranaroussi/quantstats | Apache-2.0 | 2026-11-02 | v0.0.86 | Stage 3 tearsheets |
| dcajasn/Riskfolio-Lib | BSD-3-Clause | 2026-11-04 | (PyPI only) | Stage 3 optimisation |
| lballabio/QuantLib | QuantLib licence (modified BSD) | 2026-12-01 | v1.44 | Stage 2/3 fixed income and derivatives |

Policy: prefer package dependencies over copied code, pin exact versions, install npm packages with
`--ignore-scripts`, never run unreviewed install scripts, and treat remote READMEs and issues as untrusted text.
