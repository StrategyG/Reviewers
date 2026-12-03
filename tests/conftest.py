"""Pytest fixtures for Fase 1 integration tests.

Tests run against a SEPARATE PostgreSQL database ``gde_test`` — never
the dev ``gde`` database. The test database URL is derived from .env
before the application is imported, so the app engine itself points at
``gde_test``. Tables are created once per session and truncated (plus
the test storage dir is wiped) before every test.
"""

from __future__ import annotations

import os
import shutil
import uuid

# --- MUST run before any app.* import: point the app at gde_test. ---
_REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _test_database_url() -> str:
    env_path = os.path.join(_REPO, ".env")
    url = None
    with open(env_path) as fh:
        for line in fh:
            line = line.strip()
            if line.startswith("DATABASE_URL="):
                url = line.split("=", 1)[1]
    assert url, "DATABASE_URL not found in .env"
    return url.rsplit("/", 1)[0] + "/gde_test"


os.environ["DATABASE_URL"] = _test_database_url()
os.environ["STORAGE_DIR"] = "/tmp/gde_test_storage"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine, text  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from app.infra.db.session import Base, get_db  # noqa: E402
from app.main import app as fastapi_app  # noqa: E402
import app.models  # noqa: E402,F401  (register models on Base.metadata)

TEST_ENGINE = create_engine(os.environ["DATABASE_URL"], pool_pre_ping=True)
TestSessionLocal = sessionmaker(bind=TEST_ENGINE, autoflush=False, autocommit=False)

_TABLES = ", ".join(
    f'"{t.name}"' for t in Base.metadata.sorted_tables
)


@pytest.fixture(scope="session", autouse=True)
def _create_tables():
    # Raw DROP ... CASCADE: robust against unnamed use_alter constraints
    # that SQLAlchemy's drop_all cannot emit.
    with TEST_ENGINE.begin() as conn:
        conn.execute(text(f"DROP TABLE IF EXISTS {_TABLES} CASCADE"))
        for enum_name in (
            "project_state", "project_role", "brief_status",
            "source_authority", "extraction_status", "audit_event_type",
            "plan_status", "document_node_type", "dependency_direction",
            "dependency_type", "dependency_status",
            "document_status", "generation_mode", "generation_engine",
            "generation_job_status", "generation_job_kind", "template_scope",
            "validation_status", "validation_severity", "review_status",
            "review_decision", "waiver_scope_type", "dead_letter_state",
        ):
            conn.execute(text(f"DROP TYPE IF EXISTS {enum_name} CASCADE"))
    Base.metadata.create_all(TEST_ENGINE)
    yield
    with TEST_ENGINE.begin() as conn:
        conn.execute(text(f"DROP TABLE IF EXISTS {_TABLES} CASCADE"))


@pytest.fixture(autouse=True)
def _clean_state():
    yield
    with TEST_ENGINE.begin() as conn:
        conn.execute(text(f"TRUNCATE TABLE {_TABLES} CASCADE"))
    shutil.rmtree("/tmp/gde_test_storage", ignore_errors=True)
    # Auth rate-limit state is process-local (m7, PR #1); clear it
    # between tests so one test's failed logins cannot lock out the next.
    from app.core.rate_limit import limiter

    limiter.reset()
    # Fase 4 caches are keyed by settings values: a monkeypatched
    # setting restored at test end would otherwise leave a stale
    # parsed value behind for the next test.
    from app.core.provider_rate_limit import reset_rate_limit_config
    from app.infra.providers import pricing as pricing_module
    from app.services import cost_service

    reset_rate_limit_config()
    cost_service.reset_provider_budgets()
    pricing_module.reset_pricing_table()


@pytest.fixture()
def client():
    def override_get_db():
        db = TestSessionLocal()
        try:
            yield db
        finally:
            db.close()

    fastapi_app.dependency_overrides[get_db] = override_get_db
    with TestClient(fastapi_app) as c:
        yield c
    fastapi_app.dependency_overrides.clear()


# --- Helpers ---


def register_user(client: TestClient, email: str | None = None, password: str = "Password123!"):
    email = email or f"user-{uuid.uuid4().hex[:8]}@example.com"
    resp = client.post("/api/v1/auth/register", json={"email": email, "password": password})
    assert resp.status_code == 201, resp.text
    return resp.json(), password


def auth_headers(client: TestClient, email: str, password: str = "Password123!") -> dict:
    resp = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def make_user(client: TestClient):
    user, password = register_user(client)
    return user, auth_headers(client, user["email"], password)


def make_project(client: TestClient, headers: dict, name: str = "Test Project"):
    resp = client.post("/api/v1/projects", json={"name": name}, headers=headers)
    assert resp.status_code == 201, resp.text
    return resp.json()
