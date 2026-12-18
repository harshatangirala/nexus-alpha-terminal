# Security

## Immediate owner actions
1. **Rotate the Dhan credentials.** The `Dhan_Pro_API` file (access token, API key, API secret) was uploaded to
   another AI assistant, so treat it as exposed. On web.dhan.co, regenerate the API key and secret. The old
   access token expires 2026-12-03 15:06 IST, but do not use it. NEXUS has never read those values into code,
   docs or git.
2. Put only fresh values in the git-ignored `.env`, typed locally. Never paste them into chat, code or docs.

## Threat model (single user, local machine)
| Threat | Control |
|---|---|
| Accidental trading (bug, AI, alert, palette, strategy builder) | Dhan REST allowlist checked before any I/O (`ReadOnlyViolation`). No order endpoints in the local API. The palette refuses order words. Alerts are notification-only. The options strategy builder (`POST /api/v1/options/strategy`) is a pure calculation and has no broker path. Slippage figures are estimates from displayed depth, not order previews. 21 blocked paths are covered by tests |
| Credential leak via logs, errors or UI | `Secret` wrapper (no repr). `RedactingFormatter` scrubs JWTs, `token=`-style pairs and configured secrets from fully formatted log lines and tracebacks. Feed errors are redacted. Tokens never reach the browser. The WS upstream URL is built only in the backend |
| Credential leak via git | `.gitignore` written first (`.env*`, `**/Dhan_Pro_API*`, `data/`). `scripts/secret_scan.py` runs in `scripts/test.ps1` (currently CLEAN) |
| Remote access to the local API | Binds 127.0.0.1 only. A non-loopback `NEXUS_HOST` is refused at startup |
| DNS rebinding | `Host` header must be `127.0.0.1:<port>` or `localhost:<port>` |
| Cross-site WebSocket hijacking / CSRF | `Origin`, when present, must be the app's own origin or the Vite dev origin. State-changing HTTP requires `X-Nexus-Client: web`. CORS is not enabled |
| Injection | Pydantic-validated inputs, parameterised SQLite, typed alert rules (no eval), length caps on queries and keys |
| Supply chain | Exact pins and lockfiles (`uv.lock`, `package-lock.json`), npm `ignore-scripts`, licence audit (REPO_AUDIT). The OpenBB redirect is on hold pending provenance |
| Untrusted content (news, CSVs, repos) | Parsed as data only. Downloaded CSVs go to their own folder and are parsed with `csv`. Python helpers run with `-I`. The future AI analyst gets an allowlisted, read-only toolset |
| Auth-error retry storms | First auth failure stops REST calls. Feed stops on disconnect codes 805–810. Retries are bounded with jitter, and `Retry-After` is honoured |
| Paper trading mistaken for real trading | Separate engine with no broker, HTTP or AI imports (test-enforced); every view says PAPER; no `/orders` route exists |
| AI analyst misuse / prompt injection | Off unless a key is set and the owner enables it; fixed read-only tool allowlist (no order, alert, file or broker tools; no broker MCP); third-party text wrapped as `<untrusted>`; system prompt treats tool output as data; step cap; audit entries; errors redacted. Data sent: the question and the tool results used |
| Notification channels leaking secrets or data | SMTP/Telegram/WhatsApp (CallMeBot, a third party that sees the number and alert text) off unless configured and switched on; credentials only from `.env`, never returned by the API; errors redacted; messages carry the alert text only |
| Exceeding Dhan's 5-WebSocket limit (oldest socket dropped, 805) | One shared socket budget across all feeds; refusals shown in the panels; idle sockets released |
| Storing licensed data without permission | Tick recording and backfills are opt-in and retention-limited; DATA_SOURCES asks the owner to check the subscription terms |
| Supply chain (new deps) | `statsmodels` 0.15.0 and `anthropic` 2.16.0 pinned exactly in `pyproject.toml` and `uv.lock` |

## Not yet done
TLS and session auth for any non-loopback use (refused instead). Secret scanning in CI (no CI yet). OS secret-store
integration. Encrypted backups. Formal dependency vulnerability scan (`npm audit` is disabled in `.npmrc` to keep
installs offline-friendly; run it manually).
