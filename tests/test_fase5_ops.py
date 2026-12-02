"""Fase 5 operations (R3.1 / R3.4 / R3.5) — static + unit tests.

Covers only what Fase 5 added: the worker heartbeat (R3.1), the
systemd backup schedule + installer (R3.4), the release checklist
(R3.4) and the deployment-target docs (R3.5). The P8 artefacts
themselves (Dockerfile, Compose core stack, backup script,
runbook) are covered by tests/test_p8_deployment.py.

Nothing here touches a Docker daemon or the network: `docker
compose config -q` is client-side, the drill and the timer are
proven live by the Fase 5 smoke script, not by this file.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parent.parent


def _read(name: str) -> str:
    return (REPO / name).read_text()


# --- R3.1: worker heartbeat ---------------------------------------------


def test_heartbeat_write_and_freshness(tmp_path, monkeypatch):
    from app.worker import heartbeat_is_fresh, heartbeat_path, write_heartbeat

    target = tmp_path / "hb"
    monkeypatch.setattr("app.core.config.settings.worker_heartbeat_file",
                        str(target))
    assert heartbeat_path() == str(target)
    # Missing file is never fresh.
    assert heartbeat_is_fresh(max_age_seconds=180) is False
    written = write_heartbeat()
    assert written == str(target)
    assert float(target.read_text().strip()) <= time.time() + 0.01
    assert float(target.read_text().strip()) >= time.time() - 5
    assert heartbeat_is_fresh(max_age_seconds=180) is True
    # A stale file is not fresh, whatever the threshold says.
    old = time.time() - 1000
    os.utime(target, (old, old))
    assert heartbeat_is_fresh(max_age_seconds=180) is False
    assert heartbeat_is_fresh(max_age_seconds=10_000) is True


def test_heartbeat_thread_writes_until_stopped(tmp_path, monkeypatch):
    from app.worker import heartbeat_is_fresh, start_heartbeat_thread

    target = tmp_path / "hb"
    monkeypatch.setattr("app.core.config.settings.worker_heartbeat_file",
                        str(target))
    stop = threading.Event()
    thread = start_heartbeat_thread(stop, interval_seconds=0.05)
    try:
        deadline = time.time() + 5
        while not target.exists() and time.time() < deadline:
            time.sleep(0.02)
        assert target.exists(), "heartbeat thread never wrote"
        assert heartbeat_is_fresh(max_age_seconds=180) is True
        first_mtime = target.stat().st_mtime
        time.sleep(0.15)
        assert target.stat().st_mtime >= first_mtime
    finally:
        stop.set()
        thread.join(timeout=5)
    assert not thread.is_alive()


def test_compose_worker_healthcheck_is_heartbeat_not_http():
    compose = yaml.safe_load(_read("docker-compose.yml"))
    worker = compose["services"]["worker"]
    # R3.1: the image HEALTHCHECK (curl /health) can never pass in
    # the worker container — it runs no HTTP server — so Compose
    # must override it with the heartbeat check.
    health = worker["healthcheck"]
    test_cmd = " ".join(str(part) for part in health["test"])
    assert "heartbeat_is_fresh" in test_cmd
    assert "/health" not in test_cmd
    assert health["interval"] == "30s"
    assert health["retries"] == 3
    assert worker["environment"]["WORKER_HEARTBEAT_FILE"] == \
        "/tmp/gde-worker.heartbeat"


def test_frontend_dockerfile_has_healthcheck():
    dockerfile = _read("frontend/Dockerfile")
    assert "HEALTHCHECK" in dockerfile
    assert "127.0.0.1:3000" in dockerfile


# --- R3.4: scheduled backup ---------------------------------------------


def test_systemd_units_exist_and_render(tmp_path):
    service_src = REPO / "deploy/systemd/gde-backup.service"
    timer_src = REPO / "deploy/systemd/gde-backup.timer"
    assert service_src.is_file() and timer_src.is_file()
    dest = tmp_path / "units"
    result = subprocess.run(
        [str(REPO / "scripts/schedule_backup.sh"),
         "--dest-dir", str(dest), "--user", "hatch"],
        capture_output=True, text=True, cwd=REPO, check=False)
    assert result.returncode == 0, result.stderr
    service = (dest / "gde-backup.service").read_text()
    timer = (dest / "gde-backup.timer").read_text()
    assert "User=hatch" in service
    assert f"WorkingDirectory={REPO}" in service
    assert f"ExecStart={REPO}/scripts/backup_db.sh" in service
    assert "@REPO_DIR@" not in service and "@USER@" not in service
    assert "OnCalendar=daily" in timer
    assert "Persistent=true" in timer
    assert "Unit=gde-backup.service" in timer


def test_systemd_units_verify(tmp_path):
    if shutil.which("systemd-analyze") is None:
        pytest.skip("systemd-analyze not available")
    dest = tmp_path / "units"
    subprocess.run(
        [str(REPO / "scripts/schedule_backup.sh"),
         "--dest-dir", str(dest), "--user", "hatch"],
        capture_output=True, text=True, cwd=REPO, check=True)
    result = subprocess.run(
        ["systemd-analyze", "verify",
         str(dest / "gde-backup.service"), str(dest / "gde-backup.timer")],
        capture_output=True, text=True, check=False)
    # systemd-analyze also loads unrelated system timers; only our
    # units' own errors fail the test.
    own_errors = [line for line in result.stderr.splitlines()
                  if "gde-backup" in line]
    assert result.returncode == 0, result.stderr
    assert own_errors == []


def test_schedule_installer_dry_run_prints_units_without_installing():
    installed = Path("/etc/systemd/system/gde-backup.service")
    existed_before = installed.exists()
    result = subprocess.run(
        [str(REPO / "scripts/schedule_backup.sh"), "--dry-run"],
        capture_output=True, text=True, cwd=REPO, check=False)
    assert result.returncode == 0, result.stderr
    assert "gde-backup.service" in result.stdout
    assert "OnCalendar=daily" in result.stdout
    assert f"WorkingDirectory={REPO}" in result.stdout
    # A dry run installs nothing: the installed state is unchanged.
    assert installed.exists() == existed_before


def test_schedule_installer_rejects_unknown_flag():
    result = subprocess.run(
        [str(REPO / "scripts/schedule_backup.sh"), "--nope"],
        capture_output=True, text=True, cwd=REPO, check=False)
    assert result.returncode == 2


def test_ops_scripts_are_executable():
    for name in ("scripts/backup_db.sh", "scripts/setup_db.sh",
                 "scripts/docker-entrypoint.sh",
                 "scripts/schedule_backup.sh"):
        assert os.access(REPO / name, os.X_OK), f"{name} not executable"


def test_backup_succeeds_without_storage_dir(tmp_path, monkeypatch):
    """Regression (Fase 5): a backup with no storage/ directory must
    exit 0 — the DB backup succeeded, the missing snapshot is only a
    warning. Before the fix the trailing `[ -f ... ]` test made
    `set -e` fail the whole script, so the systemd timer reported
    FAILED on every run against a fresh checkout."""
    if shutil.which("pg_dump") is None:
        pytest.skip("pg_dump not available")
    db_url = os.environ.get("DATABASE_URL", "")
    assert db_url, "DATABASE_URL not set by the test environment"
    staged = tmp_path / "repo"
    (staged / "scripts").mkdir(parents=True)
    shutil.copy(REPO / "scripts/backup_db.sh",
                staged / "scripts/backup_db.sh")
    (staged / ".env").write_text(f"DATABASE_URL={db_url}\n")
    result = subprocess.run(
        ["bash", str(staged / "scripts/backup_db.sh")],
        capture_output=True, text=True, cwd=staged, check=False)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "Backup OK" in result.stdout
    # The missing-storage warning goes to stderr; the exit code is
    # what this test guards.
    assert "no storage/ directory" in result.stderr
    backups = sorted((staged / "backups").glob("gde-*.sql.gz"))
    assert len(backups) == 1
    assert Path(str(backups[0]) + ".sha256").is_file()


def test_release_checklist_gates_the_drill_and_the_merge():
    checklist = _read("docs/RELEASE_CHECKLIST.md")
    for needle in (
        "scripts/backup_db.sh --test-restore",
        "Restore test PASSED",
        "Full suite",
        "CI 4/4",
        "list_tools",
        "never refresh the connector to a\n      branch count",
        "Merge only on an explicit user order",
    ):
        assert needle in checklist, f"RELEASE_CHECKLIST.md missing: {needle}"


# --- R3.5: deployment targets --------------------------------------------


def test_deployment_doc_covers_three_targets_and_the_vm_limit():
    doc = _read("docs/DEPLOYMENT.md")
    for needle in (
        "Single VPS",
        "Cloud",
        "Local Docker",
        "reverse proxy",
        "scripts/schedule_backup.sh",
        # The verified sandbox limitation must stay documented —
        # it is what keeps a `docker compose up` claim honest.
        "Failed to create bridge docker0",
        "TLS handshake",
        "production.cloudfront.docker.com",
        "must be verified on a normal host",
        "No multi-host",
    ):
        assert needle in doc, f"DEPLOYMENT.md missing: {needle}"


def test_runbook_has_no_stale_tool_count():
    runbook = _read("docs/RUNBOOK.md")
    assert "47 tools" not in runbook
    assert "docs/DEPLOYMENT.md" in runbook


def test_env_example_documents_deployment_vars():
    example = _read(".env.example")
    for needle in ("GDE_API_PORT", "GDE_FRONTEND_PORT",
                   "POSTGRES_PASSWORD", "GDE_APP_PASSWORD"):
        assert needle in example, f".env.example missing: {needle}"


def test_roadmap_marks_r31_r34_r35_done():
    roadmap = _read("ROADMAP.md")
    for item in ("R3.1", "R3.4", "R3.5"):
        block = re.search(rf"\*\*{item}[^*]*\*\*.*?(?=\n- \*\*|\Z)",
                          roadmap, re.S)
        assert block, f"ROADMAP.md missing {item}"
        assert "Fase 5" in block.group(0), f"{item} not marked Fase 5"


def test_compose_config_validates():
    if shutil.which("docker") is None:
        pytest.skip("docker CLI not available")
    result = subprocess.run(
        ["docker", "compose", "config", "-q"],
        capture_output=True, text=True, cwd=REPO, check=False)
    assert result.returncode == 0, result.stderr
