"""PR #1 review-fix regression tests (M1, M2, M3 + minors m1–m9).

Each test names the finding it covers. Tests run against the
separate ``gde_test`` database via tests/conftest.py.
"""

from __future__ import annotations

import uuid

import pytest
from pydantic import ValidationError as PydanticValidationError
from sqlalchemy import select

from app.core.config import Settings
from app.models.template import Template
from app.services.template_service import GENERAL_REPORT_TEMPLATE
from tests.conftest import TestSessionLocal, make_project, make_user, register_user
from tests.test_phase2_plans import _add_member
from tests.test_phase3_generation import _setup_approved


# --- M1: production secret fail-fast ---------------------------------------

def test_m1_production_default_secret_refuses_settings():
    with pytest.raises(PydanticValidationError, match="production"):
        Settings(app_env="production", app_secret_key="change-me-in-env",
                 database_url="postgresql+psycopg://x@localhost:5432/gde_test")


def test_m1_production_short_secret_refuses_settings():
    with pytest.raises(PydanticValidationError, match="shorter than 32"):
        Settings(app_env="production", app_secret_key="too-short",
                 database_url="postgresql+psycopg://x@localhost:5432/gde_test")


def test_m1_production_long_secret_ok_and_dev_default_ok():
    s = Settings(app_env="production", app_secret_key="x" * 32,
                 database_url="postgresql+psycopg://x@localhost:5432/gde_test")
    assert s.jwt_key == "x" * 32
    dev = Settings(app_env="development", app_secret_key="change-me-in-env",
                   database_url="postgresql+psycopg://x@localhost:5432/gde_test")
    assert dev.app_secret_key == "change-me-in-env"


def test_m1_production_jwt_override_is_the_effective_key():
    # A long APP_SECRET_KEY does not save a short JWT_SECRET_KEY:
    # the effective jwt_key is what is checked.
    with pytest.raises(PydanticValidationError, match="shorter than 32"):
        Settings(app_env="production", app_secret_key="y" * 40, jwt_secret_key="short",
                 database_url="postgresql+psycopg://x@localhost:5432/gde_test")
    ok = Settings(app_env="production", app_secret_key="change-me-in-env",
                  jwt_secret_key="z" * 40,
                  database_url="postgresql+psycopg://x@localhost:5432/gde_test")
    assert ok.jwt_key == "z" * 40


# --- M2: last-OWNER demotion ------------------------------------------------

def _member_id(client, headers, project_id, email):
    members = client.get(f"/api/v1/projects/{project_id}/members", headers=headers).json()
    return next(m["id"] for m in members if m["email"] == email)


def test_m2_demote_last_owner_returns_409(client):
    _, headers = make_user(client)
    project = make_project(client, headers)
    owner_email = client.get("/api/v1/auth/me", headers=headers).json()["email"]
    member_id = _member_id(client, headers, project["id"], owner_email)
    resp = client.patch(
        f"/api/v1/projects/{project['id']}/members/{member_id}",
        json={"role": "EDITOR"}, headers=headers)
    assert resp.status_code == 409, resp.text
    # Still OWNER afterwards.
    members = client.get(f"/api/v1/projects/{project['id']}/members", headers=headers).json()
    assert members[0]["role"] == "OWNER"


def test_m2_demote_owner_ok_when_another_owner_exists(client):
    _, headers = make_user(client)
    project = make_project(client, headers)
    second, _ = register_user(client)
    resp = client.post(f"/api/v1/projects/{project['id']}/members",
                       json={"user_id": second["id"], "role": "OWNER"}, headers=headers)
    assert resp.status_code == 201, resp.text
    owner_email = client.get("/api/v1/auth/me", headers=headers).json()["email"]
    member_id = _member_id(client, headers, project["id"], owner_email)
    resp = client.patch(
        f"/api/v1/projects/{project['id']}/members/{member_id}",
        json={"role": "EDITOR"}, headers=headers)
    assert resp.status_code == 200, resp.text
    assert resp.json()["role"] == "EDITOR"


# --- M3: template scope isolation -------------------------------------------

def _project_template(client, headers, project_id, name="secret-report"):
    resp = client.post("/api/v1/templates", json={
        "scope": "PROJECT", "project_id": project_id, "name": name,
        "document_type": "REPORT", "content": GENERAL_REPORT_TEMPLATE,
    }, headers=headers)
    assert resp.status_code == 201, resp.text
    return resp.json()


def test_m3_other_project_user_cannot_get_project_template(client):
    _, headers_a = make_user(client)
    project_a = make_project(client, headers_a)
    template = _project_template(client, headers_a, project_a["id"])
    _, headers_b = make_user(client)
    resp = client.get(f"/api/v1/templates/{template['id']}", headers=headers_b)
    assert resp.status_code == 404, resp.text
    # Same user, own template: readable.
    assert client.get(f"/api/v1/templates/{template['id']}", headers=headers_a).status_code == 200


def test_m3_other_project_user_cannot_list_project_template(client):
    _, headers_a = make_user(client)
    project_a = make_project(client, headers_a)
    template = _project_template(client, headers_a, project_a["id"])
    _, headers_b = make_user(client)
    listed = client.get("/api/v1/templates", headers=headers_b).json()
    assert all(t["id"] != template["id"] for t in listed)
    listed_a = client.get("/api/v1/templates", headers=headers_a).json()
    assert any(t["id"] == template["id"] for t in listed_a)


def test_m3_create_global_template_forbidden_but_seeded_global_readable(client):
    headers, project, _plan = _setup_approved(client)
    resp = client.post("/api/v1/templates", json={
        "scope": "GLOBAL", "name": "new-global", "document_type": "REPORT",
        "content": GENERAL_REPORT_TEMPLATE,
    }, headers=headers)
    assert resp.status_code == 403, resp.text
    assert "GLOBAL templates disabled" in resp.json()["error"]["message"]
    # The seeded GLOBAL template stays readable by everyone, including
    # a user from another project.
    with TestSessionLocal() as db:
        seeded = db.execute(select(Template).where(
            Template.name == "general-report")).scalars().first()
    assert seeded is not None
    _, headers_b = make_user(client)
    assert client.get(f"/api/v1/templates/{seeded.id}", headers=headers_b).status_code == 200


def test_m3_explicit_pin_of_other_project_template_fails_generation(client):
    # Pinning a foreign PROJECT template in a generate call must not
    # bypass isolation (resolve_template applies the same rule).
    _, headers_a = make_user(client)
    project_a = make_project(client, headers_a)
    foreign = _project_template(client, headers_a, project_a["id"])
    headers_b, project_b, plan_b = _setup_approved(client)
    from tests.test_phase3_generation import _create_doc
    doc = _create_doc(client, headers_b, plan_b, "N002")
    resp = client.post(f"/api/v1/documents/{doc['id']}/generate",
                       json={"template_id": foreign["id"]}, headers=headers_b)
    assert resp.status_code == 404, resp.text


# --- m1: chunked upload + MCP source limit ----------------------------------

def test_m1_upload_over_10mb_rejected(client):
    _, headers = make_user(client)
    project = make_project(client, headers)
    big = b"x" * (10 * 1024 * 1024 + 1)
    resp = client.post(
        f"/api/v1/projects/{project['id']}/sources/upload",
        files={"file": ("big.txt", big, "text/plain")},
        data={"title": "Big", "authority": "PRIMARY"}, headers=headers)
    assert resp.status_code == 422, resp.text


def test_m1_mcp_add_source_over_10mb_rejected(client, monkeypatch):
    import asyncio
    import json as _json

    from app.mcp.server import mcp as _mcp
    from mcp.shared.memory import create_connected_server_and_client_session
    from tests.test_mcp_server import _as_mcp_user, _setup_users_and_project

    info = _setup_users_and_project(monkeypatch)
    _as_mcp_user(monkeypatch, info["owner_email"])

    async def _run():
        async with create_connected_server_and_client_session(_mcp._mcp_server) as session:
            result = await session.call_tool("add_source", {
                "project_id": info["project_id"], "title": "Big",
                "authority": "PRIMARY", "content": "x" * (10 * 1024 * 1024 + 1),
            })
            assert result.isError, result.content
            return result.content[0].text

    text = asyncio.run(_run())
    assert "upload limit" in text, text


# --- m2: unified export/readiness gate ---------------------------------------

def test_m2_project_readiness_uses_latest_approved_plan_not_draft(client):
    from tests.test_phase2_plans import _propose

    headers, project, plan_v1 = _setup_approved(client)
    _propose(client, headers, project["id"])  # v2, still DRAFT
    resp = client.get(f"/api/v1/projects/{project['id']}/readiness", headers=headers)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["plan_version"] == plan_v1["version"] == 1
    assert body["plan_id"] == plan_v1["id"]


def test_m2_export_without_approval_when_node_does_not_require_it(client):
    from tests.test_phase2_plans import _propose, _setup
    from tests.test_phase3_generation import _create_doc, _ensure_seed_templates, _generate
    from tests.test_phase4_validation import CLEAN_BRIEF, _validate

    headers, project = _setup(client, CLEAN_BRIEF)
    _ensure_seed_templates(client, headers, project)
    plan = _propose(client, headers, project["id"])
    # Node N002 does not require approval: flip it while the plan is
    # still a draft (approved plans are immutable).
    resp = client.patch(
        f"/api/v1/document-plans/{plan['id']}/nodes/N002",
        json={"approval_required": False}, headers=headers)
    assert resp.status_code == 200, resp.text
    resp = client.post(f"/api/v1/document-plans/{plan['id']}/approve",
                       json={}, headers=headers)
    assert resp.status_code == 200, resp.text
    plan = resp.json()
    # N002 has a mandatory dependency on N001: generate N001 first so
    # the dependency resolves (it needs no approval for this test).
    upstream = _create_doc(client, headers, plan, "N001")
    assert _generate(client, headers, upstream["id"]).status_code == 201
    doc = _create_doc(client, headers, plan, "N002")
    assert _generate(client, headers, doc["id"]).status_code == 201
    _validate(client, headers, doc["id"])
    resp = client.post(f"/api/v1/documents/{doc['id']}/ready-for-export", headers=headers)
    assert resp.status_code == 200, resp.text
    resp = client.post(f"/api/v1/projects/{project['id']}/exports",
                       json={"document_ids": [doc["id"]]}, headers=headers)
    assert resp.status_code == 201, resp.text


# --- m3: self-approval ---------------------------------------------------------

def _submit_review(client, headers, doc_id, reviewer_id):
    resp = client.post(f"/api/v1/documents/{doc_id}/submit-review",
                       json={"reviewer_id": reviewer_id}, headers=headers)
    assert resp.status_code == 201, resp.text
    return resp.json()


def test_m3_non_owner_cannot_approve_own_revision(client):
    from app.models.document import Document, DocumentRevision
    from tests.test_phase3_generation import _create_doc, _generate
    from tests.test_phase4_validation import _reviewer

    headers, project, plan = _setup_approved(client)
    reviewer, reviewer_headers = _reviewer(client, headers, project["id"])
    doc = _create_doc(client, headers, plan, "N002")
    assert _generate(client, headers, doc["id"]).status_code == 201
    # Rewrite v1 so the REVIEWER is its creator (service-level seed,
    # same technique as Fase 4 defect seeding).
    with TestSessionLocal() as db:
        document = db.get(Document, uuid.UUID(doc["id"]))
        revision = db.get(DocumentRevision, document.current_revision_id)
        revision.created_by_id = uuid.UUID(reviewer["id"])
        db.commit()
    review = _submit_review(client, headers, doc["id"], reviewer["id"])
    resp = client.post(f"/api/v1/reviews/{review['id']}/decision",
                       json={"decision": "APPROVE"}, headers=reviewer_headers)
    assert resp.status_code == 403, resp.text
    assert "own revision" in resp.json()["error"]["message"]


def test_m3_owner_approving_own_revision_is_allowed_and_audited(client):
    from tests.test_phase3_generation import _create_doc, _generate

    headers, project, plan = _setup_approved(client)
    doc = _create_doc(client, headers, plan, "N002")
    assert _generate(client, headers, doc["id"]).status_code == 201
    owner = client.get("/api/v1/auth/me", headers=headers).json()
    review = _submit_review(client, headers, doc["id"], owner["id"])
    resp = client.post(f"/api/v1/reviews/{review['id']}/decision",
                       json={"decision": "APPROVE"}, headers=headers)
    assert resp.status_code == 200, resp.text
    audit = client.get(f"/api/v1/projects/{project['id']}/audit",
                       headers=headers).json()
    assert any(
        (e.get("detail") or {}).get("self_approval_override") is True
        for e in audit
    ), audit


# --- m4: revision-bound waiver -------------------------------------------------

def test_m4_waiver_on_v1_does_not_waive_same_finding_on_v2(client):
    from tests.test_phase3_generation import _create_doc, _generate
    from tests.test_phase4_validation import _validate

    headers, project, plan = _setup_approved(client)  # BRIEF3: placeholders fail
    doc = _create_doc(client, headers, plan, "N002")
    gen = _generate(client, headers, doc["id"])
    assert gen.status_code == 201, gen.text
    v1_id = gen.json()["revision"]["id"]
    run_v1 = _validate(client, headers, doc["id"])
    failing = [f for f in run_v1["findings"]
               if f["rule_id"] == "VAL-PLACEHOLDER" and f["status"] == "FAIL"]
    assert failing, run_v1["findings"]
    resp = client.post(f"/api/v1/projects/{project['id']}/waivers", json={
        "scope_type": "RULE", "scope_rule_id": "VAL-PLACEHOLDER",
        "reason": "placeholder accepted for v1 only",
        "target_revision_id": v1_id,
    }, headers=headers)
    assert resp.status_code == 201, resp.text
    assert resp.json()["target_revision_id"] == v1_id
    # Re-validating v1: the finding is waived.
    rerun = _validate(client, headers, doc["id"])
    waived = [f for f in rerun["findings"]
              if f["rule_id"] == "VAL-PLACEHOLDER" and f["status"] == "FAIL"]
    assert waived and waived[0]["waived_by_waiver_id"] is not None, rerun["findings"]
    # New revision v2, same finding: NOT waived.
    gen2 = _generate(client, headers, doc["id"])
    assert gen2.status_code == 201, gen2.text
    assert gen2.json()["revision"]["version"] == 2
    run_v2 = _validate(client, headers, doc["id"])
    failing_v2 = [f for f in run_v2["findings"]
                  if f["rule_id"] == "VAL-PLACEHOLDER" and f["status"] == "FAIL"]
    assert failing_v2, run_v2["findings"]
    assert all(f["waived_by_waiver_id"] is None for f in failing_v2), run_v2["findings"]


# --- m5: stale-revision decision leaves the review untouched -------------------

def test_m5_stale_revision_decision_does_not_mutate_review(client):
    from tests.test_phase3_generation import _create_doc, _generate
    from tests.test_phase4_validation import _reviewer

    headers, project, plan = _setup_approved(client)
    reviewer, reviewer_headers = _reviewer(client, headers, project["id"])
    doc = _create_doc(client, headers, plan, "N002")
    assert _generate(client, headers, doc["id"]).status_code == 201
    review = _submit_review(client, headers, doc["id"], reviewer["id"])
    assert _generate(client, headers, doc["id"]).status_code == 201  # v2 supersedes v1
    resp = client.post(f"/api/v1/reviews/{review['id']}/decision",
                       json={"decision": "APPROVE"}, headers=reviewer_headers)
    assert resp.status_code == 409, resp.text
    got = client.get(f"/api/v1/reviews/{review['id']}", headers=headers).json()
    assert got["status"] == "PENDING", got
    assert got["decision"] is None


# --- m6: seed_admin password goes to a 0600 file, never stdout -----------------

def _gde_test_url():
    import os
    repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with open(os.path.join(repo, ".env")) as fh:
        for line in fh:
            if line.startswith("DATABASE_URL="):
                url = line.split("=", 1)[1].strip()
                return url.rsplit("/", 1)[0] + "/gde_test"
    raise AssertionError("DATABASE_URL not found in .env")


def _run_seed_admin(tmp_path, env_overrides):
    import os
    import subprocess
    import sys

    repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    env = dict(os.environ)
    env.update({
        "DATABASE_URL": _gde_test_url(),
        "PYTHONPATH": repo,
        "GDE_ADMIN_PASSWORD_FILE": "admin-password.txt",
    })
    env.pop("GDE_ADMIN_PASSWORD", None)
    env.update(env_overrides)
    return subprocess.run(
        [os.path.join(repo, ".venv", "bin", "python"), "-m", "app.scripts.seed_admin"],
        cwd=tmp_path, env=env, capture_output=True, text=True, timeout=60,
    )


def test_m6_generated_password_written_to_0600_file_not_stdout(client, tmp_path):
    import stat

    email = f"seed-{uuid.uuid4().hex[:8]}@example.com"
    proc = _run_seed_admin(tmp_path, {
        "APP_ENV": "development", "GDE_ADMIN_EMAIL": email,
    })
    assert proc.returncode == 0, proc.stdout + proc.stderr
    pw_file = tmp_path / "admin-password.txt"
    assert pw_file.exists()
    assert stat.S_IMODE(pw_file.stat().st_mode) == 0o600
    password = pw_file.read_text().strip()
    assert len(password) >= 16
    assert password not in proc.stdout
    assert "admin-password.txt" in proc.stdout
    # The password in the file really logs in (user lives in gde_test).
    resp = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert resp.status_code == 200, resp.text


def test_m6_production_requires_explicit_admin_password(client, tmp_path):
    email = f"seed-prod-{uuid.uuid4().hex[:8]}@example.com"
    # A long APP_SECRET_KEY so the M1 production fail-fast passes and
    # the seed script's own check is what refuses (with the default
    # key, importing the app already refuses to start — also correct).
    proc = _run_seed_admin(tmp_path, {
        "APP_ENV": "production", "GDE_ADMIN_EMAIL": email,
        "APP_SECRET_KEY": "k" * 40,
    })
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert "GDE_ADMIN_PASSWORD" in proc.stdout
    assert not (tmp_path / "admin-password.txt").exists()


# --- m7: auth rate limiting ------------------------------------------------------

def test_m7_login_lockout_after_repeated_failures(client):
    user, password = register_user(client)
    for _ in range(5):
        resp = client.post("/api/v1/auth/login",
                           json={"email": user["email"], "password": "WrongPass123!"})
        assert resp.status_code == 401, resp.text
    resp = client.post("/api/v1/auth/login",
                       json={"email": user["email"], "password": "WrongPass123!"})
    assert resp.status_code == 429, resp.text
    # Even the correct password is locked out during the lockout.
    resp = client.post("/api/v1/auth/login",
                       json={"email": user["email"], "password": password})
    assert resp.status_code == 429, resp.text


def test_m7_register_capped_per_ip(client):
    for i in range(20):
        resp = client.post("/api/v1/auth/register", json={
            "email": f"rl-{i}-{uuid.uuid4().hex[:6]}@example.com",
            "password": "Password123!",
        })
        assert resp.status_code == 201, resp.text
    resp = client.post("/api/v1/auth/register", json={
        "email": f"rl-20-{uuid.uuid4().hex[:6]}@example.com",
        "password": "Password123!",
    })
    assert resp.status_code == 429, resp.text


# --- m8: backup script never puts the DB password on a command line --------------

def test_m8_backup_script_uses_pgpassword_not_url():
    import subprocess

    repo = __file__.rsplit("/tests/", 1)[0]
    text = open(f"{repo}/scripts/backup_db.sh").read()
    assert "PGPASSWORD" in text
    assert '"$DATABASE_URL"' not in text
    assert '"$restore_url"' not in text
    assert "restore_url=" not in text
    proc = subprocess.run(["bash", "-n", f"{repo}/scripts/backup_db.sh"],
                          capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr


# --- m9: dead expression removed, brief revision still recorded -------------------

def test_m9_generated_revision_records_brief_revision_id(client):
    from app.models.document import DocumentRevision
    from app.models.plan import DocumentPlan
    from tests.test_phase3_generation import _create_doc, _generate

    headers, project, plan = _setup_approved(client)
    doc = _create_doc(client, headers, plan, "N002")
    gen = _generate(client, headers, doc["id"])
    assert gen.status_code == 201, gen.text
    with TestSessionLocal() as db:
        revision = db.get(DocumentRevision, uuid.UUID(gen.json()["revision"]["id"]))
        plan_row = db.get(DocumentPlan, uuid.UUID(plan["id"]))
        assert revision.brief_revision_id is not None
        assert revision.brief_revision_id == plan_row.brief_revision_id
