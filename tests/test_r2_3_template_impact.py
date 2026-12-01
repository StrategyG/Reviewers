"""R2.3 wiring: template-change impact — re-validate documents built
on a template when a new revision lands (automatic + manual).

Covers the service + worker layers (the MCP tools live in
``tests/test_mcp_r2_3_wiring.py``):

- discovery: only documents whose CURRENT revision pins the
  template (any version), across projects;
- validation override: ``run_validation(template_revision_id=...)``
  checks a revision against the NEW template (layer B front matter
  / tables / length + the schema part of layer A) and records the
  checked version in ``run.evidence["template_impact"]``; a
  compatible template change produces no new findings;
- automatic fan-out: ``create_template_revision`` enqueues ONE
  impact job per affected project on the BATCH tier (even a
  one-document job — the marker is checked before the shape rule);
  zero affected documents creates nothing;
- sync fallback: with no queue, the revision call runs the impact
  job in-process and the document's revision count is unchanged
  (re-validation never rewrites a document);
- impact driver: end-to-end run through ``run_batch_job``; a
  regression is an item SUCCEEDED with a FAIL validation run and
  the failing rule ids recorded — the job still SUCCEEDS; pause
  stops cleanly between documents; resume re-checks only
  PENDING/FAILED items and never re-validates a SUCCEEDED one.
"""
from __future__ import annotations

import uuid

import fakeredis
import pytest
from sqlalchemy import select

from app.domain.enums import GenerationJobStatus, JobPriority, Role, TemplateScope
from app.domain.errors import DomainError
from app.models.document import Document, DocumentRevision
from app.models.job import GenerationJob
from app.models.project import Project, ProjectMember
from app.models.template import Template
from app.models.user import User
from app.models.validation import ValidationRun, ValidationStatus
from app.services import (
    generation_service,
    job_queue,
    priority_queue,
    redelivery,
    template_impact,
    template_service,
    validation_service,
)
from app.services.template_service import GENERAL_REPORT_TEMPLATE
from tests.conftest import TestSessionLocal
from tests.test_mcp_batch import _owner_email
from tests.test_phase3_generation import _create_doc, _generate, _setup_approved
from tests.test_worker_redelivery import _job_row, fake_redis

__all__ = ["fake_redis"]


@pytest.fixture(autouse=True)
def _clean_queue_clients():
    job_queue.clear_test_client()
    priority_queue.clear_test_client()
    priority_queue.reset_starvation_state()
    yield
    job_queue.clear_test_client()
    priority_queue.clear_test_client()
    priority_queue.reset_starvation_state()


def _template_of_doc(document_id: str) -> tuple[uuid.UUID, int]:
    with TestSessionLocal() as db:
        doc = db.get(Document, uuid.UUID(document_id))
        rev = db.get(DocumentRevision, doc.current_revision_id)
        return rev.template_id, rev.template_version


def _setup_generated(client, node_ids=("N001", "N002")):
    """Approved project + generated docs (template engine, pinned to
    general-report v1). Returns (headers, project, plan, docs, template_id)."""
    headers, project, plan = _setup_approved(client)
    docs = {}
    for nid in node_ids:
        doc = _create_doc(client, headers, plan, nid)
        resp = _generate(client, headers, doc["id"])
        assert resp.status_code == 201, resp.text
        assert resp.json()["revision"]["status"] == "DRAFT"
        docs[nid] = doc
    template_id, version = _template_of_doc(docs[node_ids[0]]["id"])
    assert version == 1
    return headers, project, plan, docs, template_id


def _owner(project_id: str):
    with TestSessionLocal() as db:
        project = db.get(Project, uuid.UUID(project_id))
        return db.get(User, project.created_by_id)


def _make_revision(template_id, actor, *, extra_fm_field=None, instruction_suffix=None):
    """Create a v2 revision via the service (auto-enqueue fires).
    Returns plain data (the ORM row detaches when the session
    closes): {"id": str, "version": int}."""
    content = dict(GENERAL_REPORT_TEMPLATE)
    if extra_fm_field is not None:
        content = {**content,
                   "front_matter_required": list(content["front_matter_required"]) + [extra_fm_field]}
    if instruction_suffix is not None:
        sections = [dict(s) for s in content["sections"]]
        sections[0] = {**sections[0],
                       "instruction": sections[0]["instruction"] + instruction_suffix}
        content = {**content, "sections": sections}
    with TestSessionLocal() as db:
        template = db.get(Template, uuid.UUID(str(template_id)))
        rev = template_service.create_template_revision(
            db, template=template, actor=actor, content=content)
        return {"id": str(rev.id), "version": rev.version}


def _validation_run(document_id: str):
    with TestSessionLocal() as db:
        return db.execute(
            select(ValidationRun)
            .where(ValidationRun.document_id == uuid.UUID(document_id))
            .order_by(ValidationRun.created_at.desc())
        ).scalars().first()


def _revision_count(document_id: str) -> int:
    with TestSessionLocal() as db:
        return len(db.execute(
            select(DocumentRevision).where(
                DocumentRevision.document_id == uuid.UUID(document_id))
        ).scalars().all())


# --- Validation override ---------------------------------------------------

def test_override_flags_new_front_matter_field(client, fake_redis, monkeypatch):
    """A v2 that requires a new front-matter field fails the old
    revision on VAL-FRONT-MATTER — checked against v2, while the
    pin stays v1, and the run records both versions."""
    _headers, project, _plan, docs, template_id = _setup_generated(client)
    owner = _owner(project["id"])
    doc_id = docs["N001"]["id"]
    v2 = _make_revision(template_id, owner, extra_fm_field="reviewer")
    assert v2["version"] == 2

    with TestSessionLocal() as db:
        doc = db.get(Document, uuid.UUID(doc_id))
        run = validation_service.run_validation(
            db, document=doc, actor=owner, template_revision_id=uuid.UUID(v2["id"]))
        db.commit()
        assert run.status == ValidationStatus.FAIL
        assert run.evidence["template_impact"] == {
            "template_id": str(template_id), "checked_version": 2, "pinned_version": 1}
        fm_fails = [f for f in run.findings
                    if f.rule_id == "VAL-FRONT-MATTER" and f.status == ValidationStatus.FAIL]
        assert len(fm_fails) == 1
        assert "reviewer" in fm_fails[0].message


def test_override_compatible_change_no_new_findings(client, fake_redis):
    """A v2 that only rewords a section instruction changes nothing:
    the override run's FAIL rule ids equal the v1 run's."""
    _headers, project, _plan, docs, template_id = _setup_generated(client)
    owner = _owner(project["id"])
    doc_id = docs["N001"]["id"]

    def _fail_rules(run):
        return sorted({f.rule_id for f in run.findings
                       if f.status == ValidationStatus.FAIL})

    with TestSessionLocal() as db:
        doc = db.get(Document, uuid.UUID(doc_id))
        baseline = validation_service.run_validation(db, document=doc, actor=owner)
        db.commit()
        baseline_fails = _fail_rules(baseline)
    v2 = _make_revision(template_id, owner, instruction_suffix=" (Revised wording.)")
    with TestSessionLocal() as db:
        doc = db.get(Document, uuid.UUID(doc_id))
        run = validation_service.run_validation(
            db, document=doc, actor=owner, template_revision_id=uuid.UUID(v2["id"]))
        db.commit()
        assert _fail_rules(run) == baseline_fails
        assert run.evidence["template_impact"]["checked_version"] == 2


def test_override_unknown_revision_is_404(client):
    """An override against a revision id that does not exist fails
    before any run is persisted."""
    _headers, project, _plan, docs, _template_id = _setup_generated(client)
    owner = _owner(project["id"])
    with TestSessionLocal() as db:
        doc = db.get(Document, uuid.UUID(docs["N001"]["id"]))
        with pytest.raises(Exception, match="not found"):
            validation_service.run_validation(
                db, document=doc, actor=owner,
                template_revision_id=uuid.uuid4())


# --- Discovery -------------------------------------------------------------

def test_discovery_only_current_revisions_pinning_template(client, fake_redis):
    """N003 was never generated (no current revision) and is
    excluded; the two generated docs are included. A second
    project's generated doc on the same GLOBAL template is included
    too — discovery spans projects."""
    _h1, p1, _pl1, docs1, template_id = _setup_generated(client)
    _h2, _p2, _pl2, docs2, template_id2 = _setup_generated(
        client, node_ids=("N001",))
    assert template_id2 == template_id
    with TestSessionLocal() as db:
        found = template_impact.discover_affected_documents(db, template_id=template_id)
    found_ids = {str(e["document"].id) for e in found}
    assert found_ids == {docs1["N001"]["id"], docs1["N002"]["id"], docs2["N001"]["id"]}
    assert all(e["revision"].template_id == template_id for e in found)
    assert all(e["revision"].template_version == 1 for e in found)


def test_discovery_empty_template_has_no_affected(client):
    """A template nobody built on discovers nothing."""
    _headers, project, _plan = _setup_approved(client)
    owner = _owner(project["id"])
    with TestSessionLocal() as db:
        template = template_service.create_template(
            db, actor=owner, scope=TemplateScope.GLOBAL, name="unused-report",
            document_type="REPORT", content=dict(GENERAL_REPORT_TEMPLATE))
        found = template_impact.discover_affected_documents(db, template_id=template.id)
    assert found == []


# --- Automatic fan-out -----------------------------------------------------

def test_auto_enqueue_fan_out_per_project_on_batch_tier(client, fake_redis):
    """One impact job per affected project, on the BATCH tier, with
    the marker and one PENDING item per document. The v2 revision
    itself is what triggers the fan-out."""
    _h1, p1, _pl1, docs1, template_id = _setup_generated(client)
    _h2, p2, _pl2, docs2, _t2 = _setup_generated(client, node_ids=("N001",))
    owner1 = _owner(p1["id"])
    v2 = _make_revision(template_id, owner1, extra_fm_field="reviewer")
    assert v2["version"] == 2

    with TestSessionLocal() as db:
        jobs = db.execute(
            select(GenerationJob).where(
                GenerationJob.kind == "BATCH")
        ).scalars().all()
        impact = [j for j in jobs if template_impact.is_template_impact_job(j)]
    assert len(impact) == 2
    by_project = {str(j.project_id): j for j in impact}
    assert set(by_project) == {p1["id"], p2["id"]}
    assert len(by_project[p1["id"]].items) == 2
    assert len(by_project[p2["id"]].items) == 1
    for job in impact:
        assert job.status == GenerationJobStatus.QUEUED
        assert job.plan_id is None
        marker = job.parameters["template_impact"]
        assert marker["template_id"] == str(template_id)
        assert marker["template_version"] == 2
        assert marker["semantic_mode"] == "advisory"
        assert all(it["status"] == "PENDING" for it in job.items)
        assert priority_queue.priority_for_job(job) == JobPriority.BATCH
    # Queue depth: one BATCH payload per project, nothing elsewhere.
    assert fake_redis.llen(
        job_queue.project_priority_queue_key(p1["id"], JobPriority.BATCH)) == 1
    assert fake_redis.llen(
        job_queue.project_priority_queue_key(p2["id"], JobPriority.BATCH)) == 1
    assert fake_redis.llen(
        job_queue.project_priority_queue_key(p1["id"], JobPriority.PLAN_GENERATION)) == 0


def test_auto_enqueue_zero_affected_creates_nothing(client, fake_redis):
    """A revision of a template nobody built on creates no job and
    enqueues nothing — and the call still returns the revision."""
    _headers, project, _plan = _setup_approved(client)
    owner = _owner(project["id"])
    with TestSessionLocal() as db:
        template = template_service.create_template(
            db, actor=owner, scope=TemplateScope.GLOBAL, name="unused-report",
            document_type="REPORT", content=dict(GENERAL_REPORT_TEMPLATE))
    rev = _make_revision(template.id, owner, extra_fm_field="reviewer")
    assert rev["version"] == 2
    with TestSessionLocal() as db:
        jobs = db.execute(select(GenerationJob)).scalars().all()
    assert jobs == []
    assert job_queue.queue_depth() == 0


def test_auto_enqueue_sync_fallback_without_queue(client):
    """No Redis client: creating the revision runs the impact job
    synchronously in-process (P3 guard) instead of failing — and
    the document gains no new revision (re-validation never
    rewrites)."""
    _headers, project, _plan, docs, template_id = _setup_generated(client)
    owner = _owner(project["id"])
    doc_id = docs["N001"]["id"]
    assert _revision_count(doc_id) == 1
    _make_revision(template_id, owner, extra_fm_field="reviewer")
    assert _revision_count(doc_id) == 1
    with TestSessionLocal() as db:
        jobs = db.execute(select(GenerationJob)).scalars().all()
        impact = [j for j in jobs if template_impact.is_template_impact_job(j)]
        assert len(impact) == 1
        job_id = str(impact[0].id)
    job = _job_row(job_id)
    assert job.status == GenerationJobStatus.SUCCEEDED
    assert len(job.items) == 2
    item = next(it for it in job.items if it["document_id"] == doc_id)
    assert item["status"] == "SUCCEEDED"
# The template-generated fixture already fails VAL-PLACEHOLDER at
    # baseline v1 (its content carries a placeholder token); the
    # regression the new template adds is VAL-FRONT-MATTER.
    assert "VAL-FRONT-MATTER" in item["failing_rules"]
    assert item["validation_run_id"] is not None
    run = _validation_run(doc_id)
    assert run is not None and run.status == ValidationStatus.FAIL
    assert run.evidence["template_impact"]["checked_version"] == 2


# --- Priority + resolver ---------------------------------------------------

def test_impact_tier_is_batch_even_for_one_document(client, fake_redis):
    """A one-document impact job must NOT ride PLAN_GENERATION: the
    marker is checked before the shape rule, and the retry resolver
    keeps the tier."""
    _headers, project, _plan, docs, template_id = _setup_generated(
        client, node_ids=("N001",))
    owner = _owner(project["id"])
    with TestSessionLocal() as db:
        template = db.get(Template, template_id)
        trev = template_service.get_template_revision(db, template=template, version=1)
        jobs = template_impact.create_impact_jobs(
            db, template=template, template_revision=trev, actor=owner,
            enqueue=False)
        assert len(jobs) == 1
        job_id = str(jobs[0].id)
    job = _job_row(job_id)
    assert len(job.node_ids) == 1  # shape rule alone would say PLAN_GENERATION
    assert priority_queue.priority_for_job(job) == JobPriority.BATCH
    assert redelivery.resolve_job_priority(job.id) == JobPriority.BATCH


# --- Impact driver: end-to-end, pause, resume ------------------------------

def _impact_job_id(project_id: str) -> str:
    """The template-impact job for a project (the project also has
    SINGLE generation jobs from _generate — never take the first
    job row)."""
    with TestSessionLocal() as db:
        jobs = db.execute(
            select(GenerationJob).where(
                GenerationJob.project_id == uuid.UUID(project_id))
        ).scalars().all()
        impact = [j for j in jobs if template_impact.is_template_impact_job(j)]
        assert len(impact) == 1, [str(j.id) for j in jobs]
        return str(impact[0].id)


def _run_thread(job_id: str) -> None:
    generation_service._run_batch_job_thread(uuid.UUID(job_id))


def test_impact_driver_regression_is_item_success_job_success(
    client, fake_redis
):
    """End-to-end through run_batch_job: the regression is found
    (item SUCCEEDED, run FAIL, rule recorded) and the JOB still
    SUCCEEDS — finding a regression is the job, not a failure."""
    _headers, project, _plan, docs, template_id = _setup_generated(client)
    owner = _owner(project["id"])
    v2 = _make_revision(template_id, owner, extra_fm_field="reviewer")
    job_id = _impact_job_id(project["id"])
    _run_thread(job_id)
    job = _job_row(job_id)
    assert job.status == GenerationJobStatus.SUCCEEDED
    assert job.error_code is None
    for it in job.items:
        assert it["status"] == "SUCCEEDED"
# The template-generated fixture already fails VAL-PLACEHOLDER at
    # baseline v1 (its content carries a placeholder token); the
    # regression the new template adds is VAL-FRONT-MATTER.
        assert "VAL-FRONT-MATTER" in it["failing_rules"]
        assert it["validation_status"] == "FAIL"
    report = template_impact.impact_report(job)
    assert report["template_version"] == 2
    assert sorted(report["regressed_document_ids"]) == sorted(
        d["id"] for d in docs.values())
    assert report["summary"] == {"SUCCEEDED": 2}


def test_impact_driver_item_failure_is_isolated_and_resumable(
    client, fake_redis
):
    """One document's validation raising fails ONLY that item (the
    other still validates); the job ends FAILED; resume re-checks
    only the failed item and never re-validates the SUCCEEDED one."""
    _headers, project, _plan, docs, template_id = _setup_generated(client)
    owner = _owner(project["id"])
    _make_revision(template_id, owner, extra_fm_field="reviewer")
    job_id = _impact_job_id(project["id"])
    failing_doc = docs["N002"]["id"]

    orig_validate = validation_service.run_validation

    def _fail_n002(*args, **kwargs):
        doc = kwargs.get("document")
        if doc is not None and str(doc.id) == failing_doc:
            raise DomainError("simulated validation failure", code="validation_error")
        return orig_validate(*args, **kwargs)

    import app.services.template_impact as ti_mod

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(ti_mod.validation_service, "run_validation", _fail_n002)
        _run_thread(job_id)
    job = _job_row(job_id)
    assert job.status == GenerationJobStatus.FAILED
    assert job.error_code == "template_impact_partial_failure"
    items = {it["document_id"]: it for it in job.items}
    assert items[docs["N001"]["id"]]["status"] == "SUCCEEDED"
    assert items[failing_doc]["status"] == "FAILED"
    assert "simulated validation failure" in items[failing_doc]["error"]
    first_run_id = items[docs["N001"]["id"]]["validation_run_id"]

    with TestSessionLocal() as db:
        row = db.get(GenerationJob, uuid.UUID(job_id))
        generation_service.resume_job(db, job=row, actor=owner)
        db.commit()
    # Resume re-enqueued (fake_redis): drive it through the worker entry.
    _run_thread(job_id)
    job = _job_row(job_id)
    assert job.status == GenerationJobStatus.SUCCEEDED
    items = {it["document_id"]: it for it in job.items}
    assert items[docs["N001"]["id"]]["status"] == "SUCCEEDED"
    assert items[docs["N001"]["id"]]["validation_run_id"] == first_run_id
    assert items[failing_doc]["status"] == "SUCCEEDED"
    assert "VAL-FRONT-MATTER" in items[failing_doc]["failing_rules"]


def test_impact_driver_pause_stops_cleanly_between_documents(
    client, fake_redis
):
    """Pausing after the first document stops the driver cleanly:
    the second document stays PENDING — never FAILED. The pause is
    applied at the ITEM boundary (after the first validation
    returns), never from inside a validation call: the run holds
    the job row in an open transaction, so a second session's
    UPDATE on that row would deadlock (PR #21 lesson)."""
    _headers, project, _plan, docs, template_id = _setup_generated(client)
    owner = _owner(project["id"])
    _make_revision(template_id, owner, extra_fm_field="reviewer")
    job_id = _impact_job_id(project["id"])

    import app.services.template_impact as ti_mod

    orig_validate = validation_service.run_validation
    paused = {"done": False}

    def _validate_then_pause(*args, **kwargs):
        run = orig_validate(*args, **kwargs)
        if not paused["done"]:
            paused["done"] = True
            with TestSessionLocal() as db2:
                row = db2.get(GenerationJob, uuid.UUID(job_id))
                row.status = GenerationJobStatus.PAUSED
                db2.commit()
        return run

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(ti_mod.validation_service, "run_validation", _validate_then_pause)
        _run_thread(job_id)
    job = _job_row(job_id)
    assert job.status == GenerationJobStatus.PAUSED
    items = {it["document_id"]: it for it in job.items}
    assert items[docs["N001"]["id"]]["status"] == "SUCCEEDED"
    assert items[docs["N002"]["id"]]["status"] == "PENDING"

    with TestSessionLocal() as db:
        row = db.get(GenerationJob, uuid.UUID(job_id))
        generation_service.resume_job(db, job=row, actor=owner)
        db.commit()
    _run_thread(job_id)
    job = _job_row(job_id)
    assert job.status == GenerationJobStatus.SUCCEEDED
    assert all(it["status"] == "SUCCEEDED" for it in job.items)
