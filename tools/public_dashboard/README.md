# Public dashboard refresh

`docs/index.html` is a static snapshot built by `build_dash.py` from JSON saved from the local gateway
(run on the author's machine after a session; the public page never calls the gateway).

1. Save `/api/v1/tt/master/{state,equity}` as `snap/m_*.json` and `/api/v1/cio/{triage,thesis,allocation,decay}` as `snap/cio_*.json`.
2. `python -I build_dash.py ../../docs/index.html`
3. Commit and push; GitHub Pages serves `/docs`.

Only derived paper results go public. Never include credentials or a raw price feed.
