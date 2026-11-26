"""Shared fixtures: an isolated instance dir + fresh seeded SQLite DB per test session.

Usage in tests:
    def test_x(client, login):
        c = login("archofc")          # TestClient with session cookie + CSRF header
        r = c.get("/api/v1/auth/me")
"""
from __future__ import annotations

import io
import os
import shutil
import tempfile

import pytest

_TMP = tempfile.mkdtemp(prefix="eims-test-")
os.environ["EIMS_INSTANCE_DIR"] = _TMP
os.environ["EIMS_MFA_ENFORCE"] = "false"
os.environ["EIMS_SCHEDULER_ENABLED"] = "false"
os.environ["EIMS_DEMO_PASSWORD"] = "Test-Passw0rd!x"
os.environ.pop("EIMS_DATABASE_URL", None)

from fastapi.testclient import TestClient  # noqa: E402

from app.core.audit import install_append_only_triggers  # noqa: E402
from app.db import engine  # noqa: E402
from app.models import Base  # noqa: E402

DEMO_PASSWORD = os.environ["EIMS_DEMO_PASSWORD"]


@pytest.fixture(scope="session", autouse=True)
def _db():
    Base.metadata.create_all(engine)
    install_append_only_triggers()
    from app.seed import run
    run(demo=True)
    yield
    engine.dispose()
    shutil.rmtree(_TMP, ignore_errors=True)


@pytest.fixture(scope="session")
def app():
    from app.main import app as _app
    return _app


@pytest.fixture
def client(app):
    return TestClient(app)


@pytest.fixture
def login(app):
    def _login(username: str, password: str = DEMO_PASSWORD) -> TestClient:
        from app.core.security import rate_limiter
        rate_limiter.reset("login-ip:testclient")  # the whole suite logs in from one address
        rate_limiter.reset(f"login-user:{username}")
        c = TestClient(app)
        r = c.post("/api/v1/auth/login", json={"username": username, "password": password})
        assert r.status_code == 200, r.text
        c.headers["X-CSRF-Token"] = r.json()["csrf_token"]
        return c
    return _login


def make_pdf(text: str = "Demo document", pages: int = 1) -> bytes:
    import pymupdf
    d = pymupdf.open()
    for i in range(pages):
        p = d.new_page()
        p.insert_text((72, 72), f"{text} - page {i + 1}", fontsize=14)
    data = d.tobytes()
    d.close()
    return data


@pytest.fixture
def pdf_bytes():
    return make_pdf


def file_tuple(name: str = "doc.pdf", data: bytes | None = None, mime: str = "application/pdf"):
    return (name, io.BytesIO(data if data is not None else make_pdf()), mime)
