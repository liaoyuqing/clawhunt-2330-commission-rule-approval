"""Pytest fixtures: disposable PostgreSQL schema, frozen clock, API client."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

TESTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TESTS_DIR.parent
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

from support import DEFAULT_NOW, FrozenClock  # noqa: E402


@pytest.fixture(scope="session")
def database_url() -> str:
    url = os.environ.get("TEST_DATABASE_URL", "").strip()
    if not url:
        raise RuntimeError(
            "TEST_DATABASE_URL must point at a disposable PostgreSQL 16 database; "
            "the suite creates tables through Alembic and truncates them between tests"
        )
    return url


@pytest.fixture(scope="session")
def engine(database_url: str):
    env = dict(os.environ)
    env["ALEMBIC_DATABASE_URL"] = database_url
    completed = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
    )
    if completed.returncode != 0:
        raise RuntimeError("alembic upgrade head failed:\n" + completed.stdout + completed.stderr)
    engine = create_engine(
        database_url,
        pool_pre_ping=True,
        future=True,
        connect_args={"options": "-c timezone=UTC"},
    )
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture()
def session_factory(engine):
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)


@pytest.fixture()
def app_client(session_factory, engine):
    from app.db import get_session
    from app.main import app

    with engine.begin() as connection:
        connection.execute(
            text("TRUNCATE commission_rule_line, commission_rule_version, audit_log, notification")
        )

    def _session_override():
        session = session_factory()
        try:
            yield session
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    app.dependency_overrides[get_session] = _session_override
    with TestClient(app) as client:
        yield client
    app.dependency_overrides.clear()


@pytest.fixture()
def clock(app_client):
    from app.clock import get_now
    from app.main import app

    frozen = FrozenClock(DEFAULT_NOW)
    app.dependency_overrides[get_now] = frozen
    try:
        yield frozen
    finally:
        app.dependency_overrides.pop(get_now, None)


@pytest.fixture()
def client(app_client, clock):
    return app_client


@pytest.fixture(autouse=True)
def _stub_iam(monkeypatch):
    """Every API test runs against the header stub, never the fail-closed mode."""
    monkeypatch.setenv("IAM_MODE", "stub")
    from app.integrations import iam

    iam.reset_scope_members()
    yield
    iam.reset_scope_members()
