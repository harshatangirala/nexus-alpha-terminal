# Protected research boundary (Alpha X / GENESIS)

Machine-readable source of truth: `research/protocols/protected_boundary.json` (built by
`tools/alpha_x/build_boundary.py`; every pinned file carries its SHA-256). Enforced in code by
`nexus_research.vault` (tests: `packages/research/tests/test_vault.py`).

## Locks

| Lock | Study | Status | Market / lanes | Protected | Rule |
|---|---|---|---|---|---|
| **V31-FWD** | NEXUS Alpha v3.1 | ACTIVE | US, bars + recorded | information dates from **2026-12-01**, open-ended (protocol: at least to 2027-08-31) | No GENESIS search, tuning, selection or report may use a US price, label or outcome with information date ≥ 2026-12-01. Protocol `v31_protocol.md`, SHA-256 `601eff4e1b8c33ac9f18addad9481daa13b0cf23ca98436e624b3802bfbf5840`, registered 2026-11-22T12:29:26Z. |
| **V1-FWD** | NEXUS Alpha V1 forward shadow test | ACTIVE | US, files | 100 files under `shadow/` and `scripts/shadow/` at commit `03d4a3e` | Never read for tuning or selection, never modified, never re-run. Hash verification only (forecasts immutable, chains append-only). |
| **V1-FROZEN** | V1 frozen model records | ACTIVE | files | `registry/frozen_models/*` | Never re-frozen or edited under the same name. |
| **V1-SEALED** | V1 sealed 2023-2026 evaluation | ACTIVE | scorer | `src/nexus_alpha/sealed/*`, `scripts/sealed/*` | Owner-run only. GENESIS never executes it, writes its config or sets `NEXUS_HOLDOUT_*`. The period is not virgin (V1 LIMITATIONS item 17). |
| V2P-SEALED | V2-project (MAAI, superseded) | INFO | US | 2023-01-03 to 2026-10-02 | Never opened, but the market period is already exposed by V1/TriFrame and v3. Not enforced unless the owner revives the V2-project. |
| **AX-IN-HIST** | Alpha X / GENESIS | PROPOSED | India, bars | information dates 2025-01-01 to 2026-11-30 | Historical vault locked **before any India research**. Development uses information dates ≤ 2024-12-31. Opened once, by the owner, after the G5 design freeze. |
| **AX-IN-FWD** | Alpha X / GENESIS | PROPOSED | India, bars | from 2026-12-01, open-ended | Forward evidence for frozen candidates (G5). |
| **AX-REC** | Alpha X / GENESIS | PROPOSED | India + US, recorded lanes | from 2027-03-01, open-ended | Recorder-only lanes (depth, option-chain snapshots, news, auction) have no history: recordings before 2027-03-01 are development, later recordings are locked. Adjust before the first LOB study is registered. |

PROPOSED locks are enforced exactly like ACTIVE ones from today (pre-commitment). The owner signs them, or changes
the dates, before any India research starts; a change after any India data has been analysed must be logged as a
deviation.

## What "information date" means

`information date = max(decision date, label end date)`. A 40-session label decided on 2026-11-20 matures in
January 2027, inside V31-FWD, so that row is protected even though its decision date is not. `Vault.check_frame`
and `Vault.clip_frame` apply this rule; `Vault.last_development_date("US")` is 2026-11-30 and
`Vault.last_development_date("IN")` is 2024-12-31 (bars) / 2027-02-28 (recorded lanes).

## Consequences for the research plan

* **US (Track A):** all history to 2026-11-30 is *development and replication only*. Every US period has been
  seen by at least one earlier study (V1 test 2020-22, TriFrame/SEC 2023-26, v3 test 2024-26). There is no clean
  US historical test left. US confirmatory evidence for Alpha X can only come from forward data **after v3.1
  closes**, or from a separately pre-registered universe the owner explicitly carves out of V31-FWD.
* **India (Track B):** no earlier study touched Indian data, so AX-IN-HIST gives a genuinely unseen historical test
  (23 months) plus forward data (AX-IN-FWD). India is therefore the natural home of Alpha X confirmatory claims.
* **Recorded lanes:** microstructure, option-chain and news-timing studies develop on the first months of
  recording and confirm on later months (AX-REC).

## Exposure risks (documented, not solved)

* NEXUS Terminal shows live US and Indian prices to the owner. Operational viewing is allowed; it is not a research
  input, but it means the owner is not blind to market outcomes inside the windows.
* The owner and any AI assistant know the broad 2025-26 Indian market path from news. Automated search cannot read
  the vault, but human-chosen hypotheses may be influenced. Mitigation: hypotheses for the India vault are
  pre-registered with rationale before the vault opens; the registry records the order of events.
* On a single-user PC the vault is a procedural control: GENESIS jobs run without an interactive terminal and the
  research package refuses protected rows and files, but the owner's account can read anything. Opening a lock
  requires `python -m nexus_research.vault open <id>` in an interactive terminal with a typed confirmation, and is
  recorded in `research/protocols/unlocks/` and the evidence register.

## Verification

* `python -m nexus_research.vault verify C:/Users/harsh/alpha-x-legacy/nexus-alpha` re-hashes all 109 protected
  files (G0: 109/109 match the pinned commit).
* `tools/alpha_x/build_boundary.py` refuses to rebuild if the v3.1 protocol hash ever changes.
