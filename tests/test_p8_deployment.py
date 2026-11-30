"""Deployment + recovery (P8) — static validation, no Docker needed.

These tests prove the deployment artefacts are present, well-formed
and consistent with each other. Actually building/running the stack
is proven separately: `docker compose config` + `docker build` in
the CI `docker` job, the live backup/restore drill
(`scripts/backup_db.sh --test-restore`), and the fresh-checkout
drill in docs/RUNBOOK.md §4. A test that needs a Docker daemon
would fail in CI-less environments and on this VM when Docker is
absent, so none of these tests touch the daemon.
"""

from __future__ import annotations

import re
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parent.parent


def _read(name: str) -> str:
    return (REPO / name).read_text()


def test_compose_file_is_valid_and_complete():
    compose = yaml.safe_load(_read("docker-compose.yml"))
    services = compose["services"]
    # Core stack (P8): api, worker, postgres, redis. Frontend is an
    # opt-in profile, not a default service.
    assert {"api", "worker", "postgres", "redis"} <= set(services)
    assert services["postgres"]["image"] == "postgres:16"
    assert services["redis"]["image"] == "redis:7"
    for name in ("postgres", "redis"):
        assert "healthcheck" in services[name], f"{name} needs a healthcheck"
    # The API is the MCP endpoint: it serves /mcp (streamable HTTP).
    api = services["api"]
    assert api["build"] == "."
    env = api["environment"]
    assert "DATABASE_URL" in env and "postgres" in env["DATABASE_URL"]
    assert env.get("REDIS_URL") == "redis://redis:6379/0"
    assert api["depends_on"]["postgres"]["condition"] == "service_healthy"
    assert api["depends_on"]["redis"]["condition"] == "service_healthy"
    # Worker runs the same image with the worker entrypoint.
    worker = services["worker"]
    assert worker["build"] == "."
    assert worker["command"] == ["worker"]
    assert worker["depends_on"]["postgres"]["condition"] == "service_healthy"
    # Frontend is profile-gated and opt-in.
    frontend = services["frontend"]
    assert "frontend" in frontend["profiles"]
    # No service pins an unversioned `latest` image.
    for name, svc in services.items():
        image = svc.get("image", "")
        assert not image.endswith(":latest"), f"{name} uses :latest"
    # Named volumes for all state (nothing stateful in the image).
    assert {"gde-postgres", "gde-redis", "gde-storage", "gde-backups"} <= set(
        compose["volumes"])


def test_dockerfile_is_production_shaped():
    dockerfile = _read("Dockerfile")
    assert re.search(r"^FROM python:3\.12-slim", dockerfile, re.M)
    assert "HEALTHCHECK" in dockerfile
    assert "http://127.0.0.1:8000/health" in dockerfile
    assert re.search(r"^USER gde", dockerfile, re.M), "must run non-root"
    # The default command is the entrypoint's `api` mode (uvicorn
    # itself is invoked by the entrypoint, asserted below).
    assert 'CMD ["api"]' in dockerfile
    # No secrets baked into the image.
    assert "APP_SECRET_KEY=" not in dockerfile
    assert "postgres:postgres" not in dockerfile
    assert "GDE_APP_PASSWORD=" not in dockerfile
    # Entrypoint migrates before starting (fresh volume self-migrates).
    assert "docker-entrypoint.sh" in dockerfile
    entrypoint = _read("scripts/docker-entrypoint.sh")
    assert "alembic upgrade head" in entrypoint
    assert "uvicorn app.main:app" in entrypoint
    assert "python -m app.worker" in entrypoint


def test_dockerignore_keeps_secrets_and_state_out():
    ignore = _read(".dockerignore")
    for entry in (".env", ".venv/", "backups/", "storage/", ".git/"):
        assert entry in ignore, f".dockerignore missing {entry}"


def test_postgres_init_creates_app_role():
    init = _read("docker/postgres-init/01-create-app-role.sh")
    assert "CREATE ROLE" in init
    assert "gde_test" in init
    # Dev-only defaults must be labelled as such (never presented
    # as production credentials).
    assert "LOCAL-DEV ONLY" in init


def test_backup_script_covers_storage_and_retention():
    script = _read("scripts/backup_db.sh")
    assert "storage-" in script and "tar -czf" in script
    assert "prune_old" in script
    # Retention: keep the last 7 of each kind.
    assert re.search(r"prune_old.*7", script)
    # Restore drill verifies the storage snapshot too.
    assert "storage snapshot" in script
    assert "Restore test PASSED" in script
    setup = _read("scripts/setup_db.sh")
    assert "CREATE ROLE" in setup
    assert "gde_test" in setup
    assert "alembic upgrade head" in setup


def test_runbook_covers_fresh_machine_backup_restore_drill():
    runbook = _read("docs/RUNBOOK.md")
    for needle in (
        "Docker Compose",
        "bare metal",
        "scripts/setup_db.sh",
        "alembic upgrade head",
        "seed_admin",
        "scripts/backup_db.sh --test-restore",
        "Restore drill",
        "Restore test PASSED",
        "/mcp",
        "Common failures",
        "Rollback",
    ):
        assert needle in runbook, f"RUNBOOK.md missing: {needle}"
    # The 30 Nov VM-replacement lesson must be in the runbook, or
    # the next fresh machine will hit the same missing-password trap.
    assert "ALTER USER postgres PASSWORD" in runbook


def test_compose_and_docs_agree_on_mcp_endpoint():
    compose = yaml.safe_load(_read("docker-compose.yml"))
    assert compose["services"]["api"]["ports"] == ["${GDE_API_PORT:-8000}:8000"]
    runbook = _read("docs/RUNBOOK.md")
    assert "http://<host>:8000/mcp" in runbook or "localhost:8000/mcp" in runbook
