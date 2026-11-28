"""Item B — plan validation persistence (closes D16).

Proves that a plan validation result (run + per-node findings) is
stored in PostgreSQL and can be read back without recomputation —
including through a brand-new SQLAlchemy engine/session (process
restart simulation) and through the REST + MCP surfaces. Also proves
the Alembic migration applies cleanly on a fresh database.
"""

import os
import subprocess
import sys

import pytest
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import ProgrammingError

from app.models.plan_validation import PlanValidationFinding, PlanValidationRun
from tests.conftest import TEST_ENGINE, make_project, make_user, register_user
from tests.test_mcp_server import (
    _as_mcp_user,
    _call,
    _run,
    _setup_users_and_project,
    create_connected_server_and_client_session,
    mcp,
)
from tests.test_phase2_plans import BRIEF, _propose, _save_brief

_REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _setup_plan(client, brief_payload=None):
    _, headers = make_user(client)
    project = make_project(client, headers)
    _save_brief(client, headers, project["id"], brief_payload)
    plan = _propose(client, headers, project["id"])
    return headers, project, plan


def _validate(client, headers, plan_id):
    resp = client.post(f"/api/v1/document-plans/{plan_id}/validate", headers=headers)
    assert resp.status_code == 200, resp.text
    return resp.json()


def _list_runs(client, headers, plan_id):
    resp = client.get(f"/api/v1/document-plans/{plan_id}/validations", headers=headers)
    assert resp.status_code == 200, resp.text
    return resp.json()


# --- Persistence via the REST API ------------------------------------------


def test_validate_persists_run_and_findings(client):
    headers, project, plan = _setup_plan(client)
    assert _list_runs(client, headers, plan["id"]) == []

    summary = _validate(client, headers, plan["id"])
    assert summary["valid"] is True
    assert summary["run_id"], "POST /validate must return the stored run id"

    runs = _list_runs(client, headers, plan["id"])
    assert len(runs) == 1
    run = runs[0]
    assert run["id"] == summary["run_id"]
    assert run["plan_id"] == plan["id"]
    assert run["plan_version"] == 1
    assert run["ruleset_version"] == "plan-ruleset-1.0"
    assert run["status"] == "PASS"
    assert run["finding_count"] == len(summary["findings"])
    assert run["summary"]["valid"] is True
    assert run["findings"] is None  # list endpoint: counts only

    detail_resp = client.get(
        f"/api/v1/document-plans/{plan['id']}/validations/{run['id']}", headers=headers
    )
    assert detail_resp.status_code == 200, detail_resp.text
    detail = detail_resp.json()
    assert detail["id"] == run["id"]
    assert len(detail["findings"]) == len(summary["findings"])
    # A fully valid plan yields no findings at all: the rule engine
    # only emits FAIL findings and PASS-status warnings, never a PASS
    # finding per passing check (pre-existing engine behaviour).
    assert detail["findings"] == []


def test_rerun_creates_new_run_and_history_is_preserved(client):
    headers, project, plan = _setup_plan(client)
    first = _validate(client, headers, plan["id"])
    second = _validate(client, headers, plan["id"])
    assert first["run_id"] != second["run_id"]

    runs = _list_runs(client, headers, plan["id"])
    assert len(runs) == 2
    assert runs[0]["id"] == second["run_id"]  # newest first
    assert runs[1]["id"] == first["run_id"]

    # Break the plan (empty purpose on N001) and re-validate: a third
    # run, FAIL, with a per-node finding targeting N001 — while the
    # two earlier PASS runs stay untouched.
    node = next(n for n in plan["nodes"] if n["node_id"] == "N001")
    resp = client.patch(
        f"/api/v1/document-plans/{plan['id']}/nodes/{node['node_id']}",
        json={"purpose": ""}, headers=headers,
    )
    assert resp.status_code == 200, resp.text
    third = _validate(client, headers, plan["id"])
    assert third["valid"] is False
    assert third["error_count"] >= 1
    assert any(f["target"] == "N001" and f["status"] == "FAIL"
               for f in third["findings"])

    runs = _list_runs(client, headers, plan["id"])
    assert len(runs) == 3
    assert runs[0]["status"] == "FAIL"
    assert runs[1]["status"] == "PASS" and runs[2]["status"] == "PASS"

    # Per-node findings survive in the stored FAIL run: every finding
    # keeps rule, target (node id / "plan"), severity, message, and
    # the evidence string round-trips as {"detail": <str>}.
    detail = client.get(
        f"/api/v1/document-plans/{plan['id']}/validations/{runs[0]['id']}",
        headers=headers,
    ).json()
    assert detail["findings"], "FAIL run must store its findings"
    assert {f["target"] for f in detail["findings"]} <= {
        n["node_id"] for n in plan["nodes"]} | {"plan"}
    assert all(set(f["evidence"]) == {"detail"} and isinstance(f["evidence"]["detail"], str)
               for f in detail["findings"])
    assert {(f["rule_id"], f["target"]) for f in detail["findings"]} == {
        (f["rule_id"], f["target"]) for f in third["findings"]}


def test_persisted_run_survives_fresh_engine_reload(client):
    """Process-restart simulation: after POST /validate, read the run
    back through a brand-new engine/session (no shared identity map,
    no TestClient state) and compare it with the API response. The
    plan is broken first so the stored run carries real per-node
    findings to compare."""
    headers, project, plan = _setup_plan(client)
    node = next(n for n in plan["nodes"] if n["node_id"] == "N001")
    resp = client.patch(
        f"/api/v1/document-plans/{plan['id']}/nodes/{node['node_id']}",
        json={"purpose": ""}, headers=headers,
    )
    assert resp.status_code == 200, resp.text
    summary = _validate(client, headers, plan["id"])
    assert summary["valid"] is False and summary["findings"]

    fresh_engine = create_engine(
        TEST_ENGINE.url.render_as_string(hide_password=False), pool_pre_ping=True
    )
    try:
        from sqlalchemy.orm import Session

        with Session(fresh_engine) as db:
            run = db.get(PlanValidationRun, summary["run_id"])
            assert run is not None, "run must survive a fresh engine reload"
            assert str(run.plan_id) == plan["id"]
            assert run.plan_version == 1
            assert run.status.value == "FAIL"
            assert run.summary["valid"] is False
            findings = (
                db.execute(
                    text("SELECT rule_id, target, status FROM plan_validation_findings "
                         "WHERE run_id = :run_id ORDER BY created_at"),
                    {"run_id": str(run.id)},
                ).fetchall()
            )
            assert len(findings) == len(summary["findings"])
            assert {(f[0], f[1]) for f in findings} == {
                (f["rule_id"], f["target"]) for f in summary["findings"]
            }
            # The ORM relationship round-trips too.
            assert len(run.findings) == len(summary["findings"])
            assert all(isinstance(f, PlanValidationFinding) for f in run.findings)
    finally:
        fresh_engine.dispose()


def test_validations_are_project_isolated(client):
    headers, project, plan = _setup_plan(client)
    _validate(client, headers, plan["id"])
    _, other_headers = make_user(client)
    resp = client.get(f"/api/v1/document-plans/{plan['id']}/validations", headers=other_headers)
    assert resp.status_code == 404
    resp = client.get(
        f"/api/v1/document-plans/{plan['id']}/validations/{_list_runs(client, headers, plan['id'])[0]['id']}",
        headers=other_headers,
    )
    assert resp.status_code == 404


# --- Approval evidence -------------------------------------------------------


def test_approve_persists_validation_run(client):
    headers, project, plan = _setup_plan(client)
    resp = client.post(f"/api/v1/document-plans/{plan['id']}/approve", json={}, headers=headers)
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "APPROVED"

    runs = _list_runs(client, headers, plan["id"])
    assert len(runs) == 1
    assert runs[0]["status"] == "PASS"
    assert runs[0]["summary"]["valid"] is True

    # The approval itself references the stored run (audit + change log).
    history = client.get(f"/api/v1/document-plans/{plan['id']}/history", headers=headers)
    assert history.status_code == 200, history.text
    approved = [e for e in history.json() if e["action"] == "plan.approved"]
    assert approved, "plan.approved must be in the change log"
    assert approved[0]["detail"]["plan_validation_run_id"] == runs[0]["id"]


def test_failed_approval_still_persists_run(client):
    headers, project, plan = _setup_plan(client)
    node = next(n for n in plan["nodes"] if n["node_id"] == "N001")
    resp = client.patch(
        f"/api/v1/document-plans/{plan['id']}/nodes/{node['node_id']}",
        json={"purpose": ""}, headers=headers,
    )
    assert resp.status_code == 200, resp.text

    resp = client.post(f"/api/v1/document-plans/{plan['id']}/approve", json={}, headers=headers)
    assert resp.status_code == 422, resp.text
    assert "validation failed" in resp.json()["error"]["message"]

    runs = _list_runs(client, headers, plan["id"])
    assert len(runs) == 1, "the refused approval must leave its validation run behind"
    assert runs[0]["status"] == "FAIL"
    detail = client.get(
        f"/api/v1/document-plans/{plan['id']}/validations/{runs[0]['id']}", headers=headers
    ).json()
    assert any(f["target"] == "N001" and f["status"] == "FAIL" for f in detail["findings"])


# --- MCP surface ---------------------------------------------------------------


def test_mcp_list_plan_validations(monkeypatch, client):
    ctx = _setup_users_and_project(monkeypatch)
    _as_mcp_user(monkeypatch, ctx["owner_email"])

    async def _body():
        async with create_connected_server_and_client_session(mcp._mcp_server) as session:
            await session.initialize()
            pid = ctx["project_id"]
            await _call(session, "update_brief", {
                "project_id": pid, "purpose": "MCP plan validation",
                "audience": "developers", "scope": "Item B MCP check",
                "required_deliverables": ["User Guide"], "formats": ["markdown"],
                "project_name": "MCP Test Project",
            })
            plan = (await _call(session, "propose_plan", {"project_id": pid}))["plan"]
            # Propose alone persists nothing: live summary only.
            listed = await _call(session, "list_plan_validations", {"plan_id": plan["id"]})
            assert listed["validations"] == []
            # Approve persists the validation run as approval evidence.
            # A fully valid plan yields zero findings (the rule engine
            # only emits FAIL findings and PASS-status warnings).
            plan = (await _call(session, "approve_plan", {"plan_id": plan["id"]}))["plan"]
            assert plan["status"] == "APPROVED"
            listed = await _call(session, "list_plan_validations", {"plan_id": plan["id"]})
            assert len(listed["validations"]) == 1
            run = listed["validations"][0]
            assert run["status"] == "PASS"
            assert run["plan_version"] == 1
            assert run["findings"] == []

    _run(_body())

    # Per-node findings through the MCP read path: break the plan via
    # REST (MCP has no node-edit tool), validate via REST, then read
    # the stored FAIL run back through MCP.
    _, headers = make_user(client)
    project = make_project(client, headers)
    _save_brief(client, headers, project["id"])
    plan = _propose(client, headers, project["id"])
    resp = client.patch(
        f"/api/v1/document-plans/{plan['id']}/nodes/N001",
        json={"purpose": ""}, headers=headers,
    )
    assert resp.status_code == 200, resp.text
    summary = _validate(client, headers, plan["id"])
    assert summary["valid"] is False

    _as_mcp_user(monkeypatch, _email_of(client, headers))

    async def _body2():
        async with create_connected_server_and_client_session(mcp._mcp_server) as session:
            await session.initialize()
            listed = await _call(session, "list_plan_validations", {"plan_id": plan["id"]})
            assert len(listed["validations"]) == 1
            run = listed["validations"][0]
            assert run["status"] == "FAIL"
            assert run["id"] == summary["run_id"]
            assert any(f["target"] == "N001" and f["status"] == "FAIL"
                       for f in run["findings"]), \
                "newest run carries full per-node findings"

    _run(_body2())


def _email_of(client, headers):
    resp = client.get("/api/v1/auth/me", headers=headers)
    assert resp.status_code == 200, resp.text
    return resp.json()["email"]


# --- Migration -----------------------------------------------------------------


_MIGRATION_DB = "gde_migration_test"


def _db_url_str():
    # str(URL) masks the password ("***"); the full string is needed
    # for a fresh engine / subprocess.
    return TEST_ENGINE.url.render_as_string(hide_password=False)


def _maintenance_url():
    return _db_url_str().rsplit("/", 1)[0] + "/postgres"


def _scratch_url():
    return _db_url_str().rsplit("/", 1)[0] + f"/{_MIGRATION_DB}"


def _alembic(*args):
    env = dict(os.environ, DATABASE_URL=_scratch_url())
    return subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=_REPO, env=env, capture_output=True, text=True, timeout=300,
    )


def test_migration_upgrade_head_creates_plan_validation_tables():
    """Fresh scratch database -> `alembic upgrade head` -> both new
    tables exist and `alembic check` reports models in sync. Skipped
    when the test DB user cannot CREATE DATABASE (e.g. a least-
    privilege app role); the migration is still exercised by the
    manual `alembic upgrade head` on the dev DB (see report)."""
    maint = create_engine(_maintenance_url(), isolation_level="AUTOCOMMIT")
    created_here = False
    try:
        with maint.connect() as conn:
            exists = conn.execute(
                text("SELECT 1 FROM pg_database WHERE datname = :name"),
                {"name": _MIGRATION_DB},
            ).scalar_one_or_none()
            if exists:
                # Reuse a pre-created scratch DB (e.g. created by a
                # superuser for a least-privilege test user): empty it
                # instead of dropping + recreating it.
                scratch = create_engine(_scratch_url(), isolation_level="AUTOCOMMIT")
                try:
                    with scratch.connect() as sconn:
                        tables = sconn.execute(text(
                            "SELECT tablename FROM pg_tables WHERE schemaname = 'public'"
                        )).scalars().all()
                        for t in tables:
                            sconn.execute(text(f'DROP TABLE IF EXISTS "{t}" CASCADE'))
                        types = sconn.execute(text(
                            "SELECT typname FROM pg_type t JOIN pg_namespace n "
                            "ON n.oid = t.typnamespace WHERE t.typtype = 'e' "
                            "AND n.nspname = 'public'"
                        )).scalars().all()
                        for ty in types:
                            sconn.execute(text(f'DROP TYPE IF EXISTS "{ty}" CASCADE'))
                finally:
                    scratch.dispose()
            else:
                try:
                    conn.execute(text(f'CREATE DATABASE "{_MIGRATION_DB}"'))
                    created_here = True
                except ProgrammingError as exc:
                    if "permission denied" in str(exc.orig):
                        pytest.skip("test DB user cannot CREATE DATABASE; "
                                    "migration verified manually on dev DB")
                    raise
    finally:
        maint.dispose()

    try:
        upgraded = _alembic("upgrade", "head")
        assert upgraded.returncode == 0, upgraded.stdout + upgraded.stderr

        engine = create_engine(_scratch_url(), pool_pre_ping=True)
        try:
            insp = inspect(engine)
            assert insp.has_table("plan_validation_runs")
            assert insp.has_table("plan_validation_findings")
            cols = {c["name"] for c in insp.get_columns("plan_validation_runs")}
            assert {"plan_id", "plan_version", "ruleset_version", "status",
                    "summary", "evidence", "created_by_id"} <= cols
            fcols = {c["name"] for c in insp.get_columns("plan_validation_findings")}
            assert {"run_id", "target", "rule_id", "severity", "status",
                    "level", "message", "evidence"} <= fcols
        finally:
            engine.dispose()

        checked = _alembic("check")
        assert checked.returncode == 0, checked.stdout + checked.stderr
    finally:
        # Only drop a scratch DB this test created; a pre-created one
        # (e.g. by a superuser for a least-privilege test user) is
        # left behind, emptied, for the next run.
        if created_here:
            maint = create_engine(_maintenance_url(), isolation_level="AUTOCOMMIT")
            try:
                with maint.connect() as conn:
                    conn.execute(text(
                        "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                        "WHERE datname = :name AND pid <> pg_backend_pid()"),
                        {"name": _MIGRATION_DB},
                    )
                    conn.execute(text(f'DROP DATABASE IF EXISTS "{_MIGRATION_DB}"'))
            finally:
                maint.dispose()
