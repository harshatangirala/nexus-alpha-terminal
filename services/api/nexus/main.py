"""Entry point: ``uv run python -m nexus.main`` (from services/api)."""
from __future__ import annotations

import logging

import uvicorn

from .app import create_app
from .config import load_settings
from .logsetup import configure_logging


def main() -> None:
    settings = load_settings()
    configure_logging(settings.secrets)
    log = logging.getLogger("nexus")
    if settings.mode.value == "LIVE_READ_ONLY" and not settings.dhan_configured:
        log.warning("LIVE_READ_ONLY without DHAN_CLIENT_ID/DHAN_ACCESS_TOKEN: Dhan panels will show UNAVAILABLE.")
    app = create_app(settings)
    log.info("Serving on http://%s:%s (loopback only)", settings.host, settings.port)
    uvicorn.run(app, host=settings.host, port=settings.port, log_config=None, access_log=False)


if __name__ == "__main__":
    main()
