"""Tests for P8: production Dockerfile, docker-compose stack, restore drill, and runbook."""
from __future__ import annotations

import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_p8_dockerfile_has_non_root_user_and_healthcheck():
    dockerfile = ROOT / "Dockerfile"
    assert dockerfile.is_file(), "Dockerfile must exist at repository root"
    text = dockerfile.read_text(encoding="utf-8")
    assert "FROM python:3.12" in text
    assert "USER gde" in text
    assert "EXPOSE 8000" in text
    assert "HEALTHCHECK" in text
    assert "uvicorn" in text and "app.main:app" in text


def test_p8_docker_compose_defines_full_mcp_stack():
    compose = ROOT / "docker-compose.yml"
    assert compose.is_file(), "docker-compose.yml must exist at repository root"
    text = compose.read_text(encoding="utf-8")
    for required in ("postgres:", "redis:", "api:", "worker:", "healthcheck:", "alembic upgrade head", "app.worker"):
        assert required in text, f"docker-compose.yml missing required entry: {required}"
    assert "change-me-in-env" not in text


def test_p8_restore_drill_script_valid_bash_and_verifies_backup():
    script = ROOT / "scripts" / "restore_drill.sh"
    assert script.is_file(), "scripts/restore_drill.sh must exist"
    text = script.read_text(encoding="utf-8")
    for token in ("set -euo pipefail", "pg_dump", "pg_restore", "sha256sum", "alembic_version", "trap cleanup EXIT", "RESTORE DRILL PASS"):
        assert token in text, f"restore_drill.sh missing {token}"
    res = subprocess.run(["bash", "-n", str(script)], capture_output=True, text=True, check=False)
    assert res.returncode == 0, f"bash syntax check failed: {res.stderr}"


def test_p8_deployment_runbook_covers_fresh_vm_restore_drill_and_triage():
    runbook = ROOT / "docs" / "DEPLOYMENT_RUNBOOK.md"
    assert runbook.is_file(), "docs/DEPLOYMENT_RUNBOOK.md must exist"
    text = runbook.read_text(encoding="utf-8")
    for heading in (
        "Fresh VM Deployment",
        "Backup and Restore Drill",
        "Common Failures",
        "Release Checklist",
        "scripts/restore_drill.sh",
        "/mcp",
        "MCP_ALLOWED_HOSTS",
    ):
        assert heading in text, f"DEPLOYMENT_RUNBOOK.md missing section/reference: {heading}"
