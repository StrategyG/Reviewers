"""R1.4+R5 wiring: sync-path redelivery + governance MCP tools.

Covers the wiring on top of the unit-tested services
(``tests/test_r1_4_r5_governance.py``) through the real sync threads
and the real in-memory FastMCP session (same pattern as
``tests/test_mcp_r1_6_r1_8_wiring.py``):

- R1.4 batch sync thread: a transient failure retries in-process and
  succeeds (2 JOB_RETRIED audits, 3 deliveries, no dead-letter);
  a permanent failure exhausts into the dead-letter table
  (FAILED + ``worker_attempts_exhausted`` + DeadLetterJob row +
  JOB_DEAD_LETTERED audit); the redelivery guards never resurrect
  a cancelled/paused/terminal job;
- R1.4 single sync thread: a transient failure retries with the job
  staying RUNNING (singles are never claimed by the worker, so
  RETRY_QUEUED would strand them);
- R5.1 finding analytics: recurring rule suggested, advisory-only,
  waivers map by scope (RULE / FINDING / DOCUMENT);
- R5.2 approval latency: a 50h-pending review escalates to the
  project owner without auto-approving; decided reviews feed the
  average;
- R5.3 audit export: JSON + CSV round-trip the project's events;
- R5.4 template lifecycle: deprecate/retire persist in the database
  (a row in ``template_lifecycle``, not in-memory), transitions are
  enforced (retire needs DEPRECATED, deprecate needs a replacement
  + guide), every change is audited; roles/errors: REVIEWER is
  forbidden on writes, unknown template/version is 404.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.domain.enums import (
    AuditEventType,
    GenerationJobKind,
    GenerationJobStatus,
    ReviewDecision,
    ReviewStatus,
    Role,
    ValidationSeverity,
    ValidationStatus,
    WaiverScopeType,
)
from app.models.audit import AuditEvent
from app.models.dead_letter import DeadLetterJob
from app.models.document import Document
from app.models.job import GenerationJob
from app.models.project import ProjectMember
from app.models.review import Review, Waiver
from app.models.template import Template, TemplateLifecycle, TemplateRevision
from app.models.user import User
from app.models.validation import ValidationFinding, ValidationRun
from app.services import generation_service, job_queue, redelivery
from tests.conftest import TestSessionLocal
from tests.test_mcp_batch import (
    _as_mcp_user,
    _call,
    _call_err,
    _owner_email,
    _run,
    _session_body,
)
from tests.test_mcp_m8_wiring import _batch_job_id
from tests.test_phase3_generation import (
    _create_doc,
    _generate,
    _setup_approved,
)
from tests.test_worker_redelivery import _dead_rows, _job_row, fake_redis, zero_backoff

__all__ = ["fake_redis", "zero_backoff"]


@pytest.fixture(autouse=True)
def _clean_redis_client():
    job_queue.clear_test_client()
    yield
    job_queue.clear_test_client()


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _audit_events(project_id: str, event_type=None) -> list[AuditEvent]:
    with TestSessionLocal() as db:
        stmt = select(AuditEvent).where(
            AuditEvent.project_id == uuid.UUID(project_id))
        if event_type is not None:
            stmt = stmt.where(AuditEvent.event_type == event_type)
        return list(db.execute(stmt).scalars().all())


def _call_tool(monkeypatch, email: str, name: str, args: dict) -> dict:
    _as_mcp_user(monkeypatch, email)

    async def _body(session):
        return await _call(session, name, args)

    return _run(_session_body(_body))


def _call_tool_err(monkeypatch, email: str, name: str, args: dict) -> str:
    _as_mcp_user(monkeypatch, email)

    async def _body(session):
        return await _call_err(session, name, args)

    return _run(_session_body(_body))


def _add_reviewer(project_id: str) -> str:
    """A REVIEWER member of the project; returns their email."""
    with TestSessionLocal() as db:
        user = User(email="reviewer-r14r5@example.com", password_hash="test")
        db.add(user)
        db.flush()
        db.add(ProjectMember(
            project_id=uuid.UUID(project_id), user_id=user.id,
            role=Role.REVIEWER))
        db.commit()
        return user.email


def _flaky_run_batch(fail_times: int, calls: list[int]):
    """Fake ``run_batch_job``: claim the job, raise ``fail_times``
    times, then succeed. Mimics the real claim (RUNNING +
    ``worker_attempts``) so the retry bookkeeping sees a real job."""
    def _fake(db, *, job_id):
        job = db.get(GenerationJob, job_id)
        job.status = GenerationJobStatus.RUNNING
        job.worker_attempts += 1
        db.commit()
        calls.append(1)
        if len(calls) <= fail_times:
            raise RuntimeError("transient sync failure")
        job.status = GenerationJobStatus.SUCCEEDED
        job.finished_at = _utcnow()
        db.commit()
        return job

    return _fake


# --- R1.4: sync-path redelivery --------------------------------------------

def test_sync_batch_retries_transient_then_succeeds(
    client, fake_redis, zero_backoff, monkeypatch
):
    _headers, project, plan = _setup_approved(client)
    job_id = _batch_job_id(monkeypatch, project, plan)
    calls: list[int] = []
    monkeypatch.setattr(
        generation_service, "run_batch_job", _flaky_run_batch(2, calls))

    generation_service._run_batch_job_thread(uuid.UUID(job_id))

    assert len(calls) == 3
    job = _job_row(job_id)
    assert job.status == GenerationJobStatus.SUCCEEDED
    assert job.worker_attempts == 3
    assert len(_audit_events(
        project["id"], AuditEventType.JOB_RETRIED)) == 2
    assert _dead_rows() == []


def test_sync_batch_exhausts_into_dead_letter(
    client, fake_redis, zero_backoff, monkeypatch
):
    _headers, project, plan = _setup_approved(client)
    job_id = _batch_job_id(monkeypatch, project, plan)
    calls: list[int] = []
    monkeypatch.setattr(
        generation_service, "run_batch_job", _flaky_run_batch(99, calls))

    generation_service._run_batch_job_thread(uuid.UUID(job_id))

    assert len(calls) == 3  # worker_max_attempts
    job = _job_row(job_id)
    assert job.status == GenerationJobStatus.FAILED
    assert job.error_code == "worker_attempts_exhausted"
    rows = _dead_rows()
    assert len(rows) == 1
    assert rows[0].job_id == uuid.UUID(job_id)
    assert rows[0].attempts == 3
    assert len(_audit_events(
        project["id"], AuditEventType.JOB_RETRIED)) == 2
    dead = _audit_events(project["id"], AuditEventType.JOB_DEAD_LETTERED)
    assert len(dead) == 1
    assert dead[0].detail["attempts"] == 3


def test_sync_redelivery_never_resurrects_terminal_or_paused(client):
    _headers, project, _plan = _setup_approved(client)
    with TestSessionLocal() as db:
        for status in (GenerationJobStatus.CANCELLED,
                       GenerationJobStatus.PAUSED,
                       GenerationJobStatus.SUCCEEDED):
            job = GenerationJob(
                project_id=uuid.UUID(project["id"]),
                plan_id=None, kind=GenerationJobKind.BATCH, status=status,
                created_by_id=uuid.UUID(project["created_by_id"]),
            )
            db.add(job)
            db.flush()
            assert redelivery.record_sync_retry(
                db, job=job, attempt=1, delay_seconds=5,
                error=RuntimeError("boom")) == "terminal"
            assert job.status == status
            assert redelivery.dead_letter_job_now(
                db, job=job, error=RuntimeError("boom")) is None
            db.rollback()


def test_sync_single_retries_keeping_job_running(
    client, zero_backoff, monkeypatch
):
    _headers, project, plan = _setup_approved(client)
    doc = _create_doc(client, _headers, plan, plan["nodes"][0]["node_id"])
    statuses: list[str] = []
    real_run_single = generation_service._run_single_job
    calls: list[int] = []

    def _flaky(*args, **kwargs):
        job = kwargs["job"]
        statuses.append(job.status.value)
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("transient single failure")
        return real_run_single(*args, **kwargs)

    monkeypatch.setattr(generation_service, "_run_single_job", _flaky)
    resp = _generate(client, _headers, doc["id"])
    assert resp.status_code == 201, resp.text
    job_id = resp.json()["job"]["id"]

    assert len(calls) == 2
    # Both attempts saw the job RUNNING — never RETRY_QUEUED, which
    # would strand a single job (the worker never claims singles).
    assert statuses == ["RUNNING", "RUNNING"]
    job = _job_row(job_id)
    assert job.status == GenerationJobStatus.SUCCEEDED
    # The stale error of the failed attempt is cleared on success.
    assert job.error_code is None and job.error_message is None
    assert len(_audit_events(
        project["id"], AuditEventType.JOB_RETRIED)) == 1


# --- R5.1: finding analytics ------------------------------------------------

def _seed_findings_waivers(project_id: str, doc_id: str, revision_id: str,
                           owner_id: str) -> None:
    with TestSessionLocal() as db:
        run = ValidationRun(
            project_id=uuid.UUID(project_id),
            document_id=uuid.UUID(doc_id),
            target_revision_id=uuid.UUID(revision_id),
            target_revision_version=1,
            status=ValidationStatus.PASS,
            created_by_id=uuid.UUID(owner_id),
        )
        db.add(run)
        db.flush()
        for i in range(2):
            db.add(ValidationFinding(
                run_id=run.id, project_id=uuid.UUID(project_id),
                document_id=uuid.UUID(doc_id),
                target_revision_id=uuid.UUID(revision_id),
                section="Introduction", rule_id="B-REQUIRED-SECTION",
                layer="A", severity=ValidationSeverity.MAJOR,
                status=ValidationStatus.FAIL,
                message="Required section is missing.",
            ))
        db.add(ValidationFinding(
            run_id=run.id, project_id=uuid.UUID(project_id),
            document_id=uuid.UUID(doc_id),
            target_revision_id=uuid.UUID(revision_id),
            section="Summary", rule_id="X-OTHER", layer="A",
            severity=ValidationSeverity.MINOR,
            status=ValidationStatus.FAIL,
            message="Unexpected content in summary.",
        ))
        for _ in range(2):
            db.add(Waiver(
                project_id=uuid.UUID(project_id),
                scope_type=WaiverScopeType.RULE,
                scope_rule_id="B-REQUIRED-SECTION",
                scope={"rule_id": "B-REQUIRED-SECTION"},
                reason="known template gap", approver_id=uuid.UUID(owner_id),
            ))
        db.commit()


def test_finding_analytics_advisory_only(client, monkeypatch):
    headers, project, plan = _setup_approved(client)
    doc = _create_doc(client, headers, plan, plan["nodes"][0]["node_id"])
    _generate(client, headers, doc["id"])
    with TestSessionLocal() as db:
        doc_row = db.get(Document, uuid.UUID(doc["id"]))
        revision_id = str(doc_row.current_revision_id)
    owner_id = project["created_by_id"]
    _seed_findings_waivers(project["id"], doc["id"], revision_id, owner_id)

    out = _call_tool(monkeypatch, _owner_email(project["id"]),
                     "get_finding_analytics",
                     {"project_id": project["id"]})

    assert out["project_id"] == project["id"]
    # Findings and RULE waivers key by different sections: findings
    # carry their document section, a RULE waiver covers the rule
    # everywhere ("general") — so the rule appears twice.
    by_key = {(s["rule_id"], s["section"]): s for s in out["suggestions"]}
    assert ("B-REQUIRED-SECTION", "Introduction") in by_key
    sugg = by_key[("B-REQUIRED-SECTION", "Introduction")]
    assert sugg["finding_count"] == 2
    assert sugg["waiver_count"] == 0
    assert sugg["advisory_only"] is True
    assert sugg["auto_applied"] is False
    assert ("B-REQUIRED-SECTION", "general") in by_key
    assert by_key[("B-REQUIRED-SECTION", "general")]["waiver_count"] == 2
    assert all(s["rule_id"] != "X-OTHER" for s in out["suggestions"])


# --- R5.2: approval latency --------------------------------------------------

def _seed_reviews(project_id: str, doc_id: str, revision_id: str,
                  owner_id: str, reviewer_id: str) -> None:
    with TestSessionLocal() as db:
        now = _utcnow()
        db.add(Review(
            project_id=uuid.UUID(project_id),
            document_id=uuid.UUID(doc_id),
            revision_id=uuid.UUID(revision_id), revision_version=1,
            reviewer_id=uuid.UUID(reviewer_id),
            assigned_by_id=uuid.UUID(owner_id),
            status=ReviewStatus.PENDING,
            created_at=now - timedelta(hours=50),
        ))
        db.add(Review(
            project_id=uuid.UUID(project_id),
            document_id=uuid.UUID(doc_id),
            revision_id=uuid.UUID(revision_id), revision_version=1,
            reviewer_id=uuid.UUID(reviewer_id),
            assigned_by_id=uuid.UUID(owner_id),
            status=ReviewStatus.DECIDED, decision=ReviewDecision.APPROVE,
            decided_by_id=uuid.UUID(reviewer_id),
            decided_at=now - timedelta(hours=20),
            created_at=now - timedelta(hours=44),
        ))
        db.commit()


def test_approval_latency_escalates_without_auto_approving(
    client, monkeypatch
):
    headers, project, plan = _setup_approved(client)
    doc = _create_doc(client, headers, plan, plan["nodes"][0]["node_id"])
    _generate(client, headers, doc["id"])
    with TestSessionLocal() as db:
        doc_row = db.get(Document, uuid.UUID(doc["id"]))
        revision_id = str(doc_row.current_revision_id)
        owner = db.get(User, uuid.UUID(project["created_by_id"]))
        reviewer = User(email="reviewer-latency@example.com",
                        password_hash="test")
        db.add(reviewer)
        db.flush()
        reviewer_id = str(reviewer.id)
        db.commit()
    _seed_reviews(project["id"], doc["id"], revision_id,
                  project["created_by_id"], reviewer_id)

    out = _call_tool(monkeypatch, _owner_email(project["id"]),
                     "get_approval_latency",
                     {"project_id": project["id"], "sla_hours": 48.0})

    assert out["sla_hours"] == 48.0
    assert out["pending_count"] == 1
    assert out["escalation_count"] == 1
    esc = out["escalations"][0]
    assert esc["escalated_to_owner_id"] == project["created_by_id"]
    assert esc["auto_approved"] is False
    assert esc["hours_pending"] == pytest.approx(50.0, abs=1.0)
    # The decided review took 24h.
    assert out["average_completed_hours"] == pytest.approx(24.0, abs=1.0)


# --- R5.3: audit export -------------------------------------------------------

def test_audit_export_json_and_csv(client, monkeypatch):
    headers, project, _plan = _setup_approved(client)
    owner_id = project["created_by_id"]
    # The setup already wrote audit events for this project; the
    # export must contain the two seeded ones on top of those.
    before = len(_audit_events(project["id"]))
    with TestSessionLocal() as db:
        db.add(AuditEvent(
            project_id=uuid.UUID(project["id"]),
            user_id=uuid.UUID(owner_id),
            event_type=AuditEventType.BRIEF_COMPLETED,
            entity_type="project", entity_id=project["id"],
            detail={"step": "brief"},
        ))
        db.add(AuditEvent(
            project_id=uuid.UUID(project["id"]),
            user_id=uuid.UUID(owner_id),
            event_type=AuditEventType.JOB_RETRIED,
            entity_type="generation_job", entity_id=str(uuid.uuid4()),
            detail={"attempt": 1},
        ))
        db.commit()

    owner = _owner_email(project["id"])
    out = _call_tool(monkeypatch, owner, "export_audit_trail",
                     {"project_id": project["id"], "format": "json"})
    assert out["event_count"] == before + 2
    assert out["format"] == "json"
    import json
    payload = json.loads(out["export"])
    assert payload["event_count"] == before + 2
    assert payload["project_id"] == project["id"]
    assert {"brief.completed", "job.retried"} <= {
        e["event_type"] for e in payload["events"]}

    out = _call_tool(monkeypatch, owner, "export_audit_trail",
                     {"project_id": project["id"], "format": "csv"})
    assert out["event_count"] == before + 2
    lines = out["export"].strip().splitlines()
    assert lines[0] == "event_id,timestamp,event_type,actor_id,entity_type,entity_id,detail"
    assert len(lines) == before + 3
    assert "brief.completed" in out["export"]
    assert "job.retried" in out["export"]

    err = _call_tool_err(monkeypatch, owner, "export_audit_trail",
                         {"project_id": project["id"], "format": "xml"})
    assert "json" in err and "csv" in err


# --- R5.4: template lifecycle -------------------------------------------------

def _seed_template_v2(owner_id: str) -> tuple[str, int, int]:
    """The seeded 'general-report' template (v1) + a v2 revision row.
    Returns (template_id, v1, v2)."""
    with TestSessionLocal() as db:
        template = db.execute(select(Template).where(
            Template.name == "general-report")).scalars().first()
        assert template is not None
        db.add(TemplateRevision(
            template_id=template.id, version=2, content={},
            author_id=uuid.UUID(owner_id),
        ))
        db.commit()
        return str(template.id), 1, 2


def _lifecycle_row(template_id: str, version: int):
    with TestSessionLocal() as db:
        return db.execute(select(TemplateLifecycle).where(
            TemplateLifecycle.template_id == uuid.UUID(template_id),
            TemplateLifecycle.version == version,
        )).scalars().first()


def test_template_lifecycle_persists_and_enforces_transitions(
    client, monkeypatch
):
    _headers, project, _plan = _setup_approved(client)
    owner = _owner_email(project["id"])
    template_id, v1, v2 = _seed_template_v2(project["created_by_id"])

    out = _call_tool(monkeypatch, owner, "get_template_lifecycle",
                     {"template_id": template_id})
    assert [v["version"] for v in out["versions"]] == ["1", "2"]
    assert all(v["state"] == "ACTIVE" for v in out["versions"])
    assert _lifecycle_row(template_id, 1) is None  # no row yet: ACTIVE

    # Deprecate v1 in one call, read it back in a SEPARATE call.
    out = _call_tool(monkeypatch, owner, "deprecate_template_version", {
        "template_id": template_id, "version": v1,
        "replaced_by_version": v2,
        "migration_guide": "Use v2: sections renamed.",
    })
    assert out["state"] == "DEPRECATED"
    assert out["replaced_by_version"] == "2"
    row = _lifecycle_row(template_id, 1)
    assert row is not None and row.state.value == "DEPRECATED"
    assert row.migration_guide == "Use v2: sections renamed."
    assert row.updated_by_id is not None

    out = _call_tool(monkeypatch, owner, "get_template_migration_guide",
                     {"template_id": template_id, "version": v1})
    assert out["state"] == "DEPRECATED"
    assert out["migration_guide"] == "Use v2: sections renamed."
    assert out["replaced_by_version"] == "2"

    out = _call_tool(monkeypatch, owner, "retire_template_version",
                     {"template_id": template_id, "version": v1})
    assert out["state"] == "RETIRED"
    assert _lifecycle_row(template_id, 1).state.value == "RETIRED"

    # Template audit events carry the template's project (None for the
    # global seed template), so look them up directly instead.
    with TestSessionLocal() as db:
        dep = db.execute(select(AuditEvent).where(
            AuditEvent.event_type == AuditEventType.TEMPLATE_DEPRECATED,
            AuditEvent.entity_id == template_id)).scalars().all()
        ret = db.execute(select(AuditEvent).where(
            AuditEvent.event_type == AuditEventType.TEMPLATE_RETIRED,
            AuditEvent.entity_id == template_id)).scalars().all()
    assert len(dep) == 1 and dep[0].detail["version"] == 1
    assert len(ret) == 1 and ret[0].detail["version"] == 1

    # Retire needs DEPRECATED first; v2 was never deprecated.
    err = _call_tool_err(monkeypatch, owner, "retire_template_version",
                         {"template_id": template_id, "version": v2})
    assert "DEPRECATED" in err
    # Deprecate needs an existing replacement + a guide.
    err = _call_tool_err(monkeypatch, owner, "deprecate_template_version", {
        "template_id": template_id, "version": v2,
        "replaced_by_version": 99, "migration_guide": "x",
    })
    assert "not found" in err.lower()
    err = _call_tool_err(monkeypatch, owner, "deprecate_template_version", {
        "template_id": template_id, "version": v2,
        "replaced_by_version": v1, "migration_guide": "   ",
    })
    assert "migration_guide" in err
    # Unknown template / version is 404.
    err = _call_tool_err(monkeypatch, owner, "get_template_migration_guide",
                         {"template_id": template_id, "version": 99})
    assert "not found" in err.lower()
    err = _call_tool_err(monkeypatch, owner, "get_template_lifecycle",
                         {"template_id": str(uuid.uuid4())})
    assert "not found" in err.lower()


def _seed_project_template(project_id: str, owner_id: str) -> tuple[str, int, int]:
    """A PROJECT-scoped template (v1 + v2) owned by the project.
    Returns (template_id, v1, v2)."""
    from app.domain.enums import TemplateScope

    with TestSessionLocal() as db:
        template = Template(
            scope=TemplateScope.PROJECT,
            project_id=uuid.UUID(project_id),
            name="project-report", document_type="REPORT",
            created_by_id=uuid.UUID(owner_id),
        )
        db.add(template)
        db.flush()
        for version in (1, 2):
            db.add(TemplateRevision(
                template_id=template.id, version=version, content={},
                author_id=uuid.UUID(owner_id),
            ))
        db.commit()
        return str(template.id), 1, 2


def test_template_lifecycle_reviewer_forbidden(client, monkeypatch):
    _headers, project, _plan = _setup_approved(client)
    reviewer = _add_reviewer(project["id"])
    template_id, v1, v2 = _seed_project_template(
        project["id"], project["created_by_id"])
    # REVIEWER may read a project template but not deprecate it.
    err = _call_tool_err(monkeypatch, reviewer, "deprecate_template_version", {
        "template_id": template_id, "version": v1,
        "replaced_by_version": v2, "migration_guide": "Use v2.",
    })
    assert "forbidden" in err
    out = _call_tool(monkeypatch, reviewer, "get_template_lifecycle",
                     {"template_id": template_id})
    assert len(out["versions"]) == 2
    # The OWNER can deprecate the project template.
    out = _call_tool(monkeypatch, _owner_email(project["id"]),
                     "deprecate_template_version", {
                         "template_id": template_id, "version": v1,
                         "replaced_by_version": v2,
                         "migration_guide": "Use v2.",
                     })
    assert out["state"] == "DEPRECATED"
