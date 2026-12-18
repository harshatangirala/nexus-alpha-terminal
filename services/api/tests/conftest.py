from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from nexus.app import create_app
from nexus.config import load_settings

FIXED = datetime(2026, 12, 2, 6, 0, 7, tzinfo=timezone.utc)   # Wed 11:30:07 IST
NO_ENV = Path("/nonexistent/.env")


def make_settings(**env):
    base = {"NEXUS_MODE": "DEMO"}
    base.update(env)
    return load_settings(environ=base, env_file=NO_ENV)


@pytest.fixture
def clock():
    return lambda: FIXED


@pytest.fixture
def demo_client(clock):
    app = create_app(make_settings(), clock=clock, db_path=":memory:", load_masters=False,
                     run_background=False, serve_web=False)
    with TestClient(app) as c:
        c.headers.update({"X-Nexus-Client": "web"})
        yield c


@pytest.fixture
def live_client_unconfigured(clock):
    app = create_app(make_settings(NEXUS_MODE="LIVE_READ_ONLY"), clock=clock, db_path=":memory:",
                     load_masters=False, run_background=False, serve_web=False)
    with TestClient(app) as c:
        c.headers.update({"X-Nexus-Client": "web"})
        yield c
