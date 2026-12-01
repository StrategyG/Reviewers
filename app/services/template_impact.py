"""R2.3: template-change impact — re-validate every document built on
a template when a new revision of that template lands.

Roadmap (ROADMAP.md §R2.3): "When a template revision lands, the
engine autonomously re-validates every document built on it.
Regressions are flagged per document with the failing rule."

Design (user decision, 1 Des 2026): AUTOMATIC + MANUAL.

- Automatic: ``template_service.create_template_revision`` calls
  ``enqueue_impact_jobs`` after the revision commits. One impact job
  per affected PROJECT (the R1.2 queues are per project; a GLOBAL
  template can touch many projects). Zero affected documents means
  no job at all. An enqueue failure falls back to a synchronous
  in-process run behind the P3 timeout guard — the same pattern as
  ``generate_batch`` / ``generate_single`` — so a revision never
  fails because Redis is down.
- Manual: the ``revalidate_template_documents`` MCP tool calls the
  same ``create_impact_jobs``; ``get_template_impact`` reads the
  per-document report of a job.

Job shape (no new enum value, no new table): kind=BATCH with the
marker ``parameters["template_impact"]``. ``items`` is one entry per
affected document (document_id, the current revision that was
checked, status PENDING/SUCCEEDED/FAILED, the failing rule ids, the
validation run id). The worker entry point
``generation_service.run_batch_job`` checks the marker FIRST and
dispatches here — an impact job has no plan, so the normal batch
path (which requires one) never sees it.

What a regression is: the validation RUN for a document may FAIL
(findings against the new template) while the impact ITEM still
SUCCEEDS — finding the regression IS the job. An item FAILS only
when the validation itself could not run (document/revision gone,
validation error). The job SUCCEEDS when every item was validated;
it FAILS (``template_impact_partial_failure``) only when an item
could not be validated. Nothing here changes a document's status:
generated content stays DRAFT until a human approves it.

Pause/cancel follow the DAG driver's semantics (PR #21): the check
happens BETWEEN documents, never from a second session mid-item —
pausing from inside a validation call would deadlock the same way
the first R1.3 pause test did (the run holds the job row in an open
transaction). A paused job resumes through the existing resume path
(``generation_service.resume_job``): only PENDING/FAILED items are
re-checked, SUCCEEDED items are never re-validated.
"""
from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone

from sqlalchemy import select

from app.core.config import settings
from app.domain.enums import (
    AuditEventType,
    GenerationEngine,
    GenerationJobKind,
    GenerationJobStatus,
    GenerationMode,
    ProjectState,
)
from app.domain.errors import DomainError, NotFoundError, ValidationError
from app.infra.db.session import SessionLocal
from app.models.document import Document, DocumentRevision
from app.models.job import GenerationJob
from app.models.project import Project
from app.models.template import Template, TemplateRevision
from app.models.user import User
from app.models.validation import ValidationStatus
from app.services import audit_service, job_events, job_queue, priority_queue, validation_service

logger = logging.getLogger(__name__)

# Marker key in ``GenerationJob.parameters``. Any job carrying it is
# a template-impact job (kind BATCH, no plan); see module docstring.
TEMPLATE_IMPACT_KEY = "template_impact"


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _audit(db, *, event_type, actor, project_id, entity_type, entity_id, detail):
    audit_service.record_event(
        db, event_type=event_type, user_id=actor.id, project_id=project_id,
        entity_type=entity_type, entity_id=entity_id, detail=detail,
    )


def is_template_impact_job(job) -> bool:
    """True when a job row (or a job-like object) is an R2.3 impact
    job: kind BATCH carrying the ``template_impact`` marker."""
    params = getattr(job, "parameters", None) or {}
    return isinstance(params, dict) and bool(params.get(TEMPLATE_IMPACT_KEY))


def _impact_marker(job) -> dict:
    params = getattr(job, "parameters", None) or {}
    marker = params.get(TEMPLATE_IMPACT_KEY) or {}
    return marker if isinstance(marker, dict) else {}


def discover_affected_documents(db, *, template_id: uuid.UUID) -> list[dict]:
    """Every document whose CURRENT revision pins this template (any
    version), with that revision. Documents with no current revision
    have nothing to validate and are excluded. Ordered by document
    id so the fan-out is deterministic."""
    rows = db.execute(
        select(Document)
        .where(Document.current_revision_id.in_(
            select(DocumentRevision.id).where(
                DocumentRevision.template_id == template_id
            )
        ))
        .order_by(Document.document_id)
    ).scalars().all()
    affected = []
    for doc in rows:
        rev = db.get(DocumentRevision, doc.current_revision_id)
        if rev is None or rev.template_id != template_id:
            continue
        affected.append({"document": doc, "revision": rev})
    return affected


def create_impact_jobs(
    db, *, template: Template, template_revision: TemplateRevision,
    actor: User, semantic_mode: str = "advisory", enqueue: bool = True,
) -> list[GenerationJob]:
    """Fan-out: one BATCH impact job per project that has affected
    documents. Returns the jobs (QUEUED, or already terminal when
    the sync fallback ran). Zero affected documents returns [] and
    creates nothing — the caller reports that plainly.

    Each job row is committed on creation (like
    ``_create_batch_job``) and audited GENERATION_STARTED, and its
    project is marked GENERATING until the driver restores it. With
    ``enqueue=True`` every job is pushed to its project's queue
    (tier BATCH — see ``priority_queue.priority_for_job``); an
    enqueue failure runs that job synchronously in-process behind
    the P3 timeout guard instead.
    """
    if semantic_mode not in ("advisory", "provider"):
        raise ValidationError("semantic_mode must be 'advisory' or 'provider'")
    affected = discover_affected_documents(db, template_id=template.id)
    if not affected:
        return []
    by_project: dict[uuid.UUID, list[dict]] = {}
    for entry in affected:
        by_project.setdefault(entry["document"].project_id, []).append(entry)
    jobs: list[GenerationJob] = []
    for project_id in sorted(by_project):
        project = db.get(Project, project_id)
        if project is None:
            continue
        entries = by_project[project_id]
        previous_state = project.state
        marker = {
            "template_id": str(template.id),
            "template_version": template_revision.version,
            "template_revision_id": str(template_revision.id),
            "semantic_mode": semantic_mode,
            "previous_state": previous_state.value,
        }
        job = GenerationJob(
            project_id=project.id, kind=GenerationJobKind.BATCH,
            mode=GenerationMode.CREATE, status=GenerationJobStatus.QUEUED,
            engine=GenerationEngine.TEMPLATE, plan_id=None,
            node_ids=[str(e["document"].id) for e in entries],
            items=[{
                "document_id": str(e["document"].id),
                "revision_id": str(e["revision"].id),
                "revision_version": e["revision"].version,
                "status": "PENDING", "validation_run_id": None,
                "validation_status": None, "failing_rules": [],
                "error": None, "attempts": 0,
            } for e in entries],
            parameters={TEMPLATE_IMPACT_KEY: marker},
            attempts=0, max_attempts=settings.generation_max_attempts,
            created_by_id=actor.id, started_at=_utcnow(),
        )
        db.add(job)
        db.flush()
        _audit(db, event_type=AuditEventType.GENERATION_STARTED, actor=actor,
               project_id=project.id, entity_type="generation_job", entity_id=job.id,
               detail={"kind": "BATCH", "template_impact": marker,
                       "document_ids": [str(e["document"].id) for e in entries]})
        if project.state != ProjectState.ARCHIVED:
            project.state = ProjectState.GENERATING
        db.commit()
        jobs.append(job)
    if enqueue:
        for job in jobs:
            if job_queue.enqueue_job(
                job.id, job.project_id,
                priority=priority_queue.priority_for_job(job),
            ):
                db.refresh(job)
                continue
            # No queue (or the enqueue failed): run in-process behind
            # the P3 timeout guard — the same fallback generate_batch
            # uses, so the impact is never lost because Redis is down.
            from app.services import generation_service

            db.refresh(job)
            generation_service._run_batch_sync_guarded(db, job=job)
            db.refresh(job)
    return jobs


def enqueue_impact_jobs(
    db, *, template: Template, template_revision: TemplateRevision,
    actor: User,
) -> list[GenerationJob]:
    """Automatic path (R2.3): a new template revision re-validates
    its documents. Always advisory — an automatic trigger must never
    make provider calls or spend budget."""
    return create_impact_jobs(
        db, template=template, template_revision=template_revision,
        actor=actor, semantic_mode="advisory", enqueue=True,
    )


def _resolve_template_revision(db, marker: dict) -> TemplateRevision | None:
    rev_id = marker.get("template_revision_id")
    if rev_id is not None:
        try:
            return db.get(TemplateRevision, uuid.UUID(str(rev_id)))
        except (ValueError, TypeError):
            return None
    template_id = marker.get("template_id")
    version = marker.get("template_version")
    if template_id is None or version is None:
        return None
    try:
        tid = uuid.UUID(str(template_id))
    except (ValueError, TypeError):
        return None
    return db.execute(
        select(TemplateRevision).where(
            TemplateRevision.template_id == tid,
            TemplateRevision.version == int(version),
        )
    ).scalar_one_or_none()


def run_impact_job(db, *, job: GenerationJob) -> GenerationJob:
    """Worker driver for one impact job: re-validate each affected
    document's current revision against the NEW template revision,
    one document at a time, with a checkpoint commit after each.
    Only PENDING/FAILED items are (re-)checked — SUCCEEDED items
    are never re-validated, so a resume continues where the run
    stopped. See the module docstring for pause/cancel semantics
    and for what a regression means (item SUCCEEDED, run FAIL)."""
    # M8 hooks live in generation_service; import lazily (it imports
    # this module lazily from run_batch_job — a top-level import
    # would be circular).
    from app.services import generation_service

    project = db.get(Project, job.project_id)
    actor = db.get(User, job.created_by_id)
    if project is None or actor is None:
        job.status = GenerationJobStatus.FAILED
        job.error_code = "worker_error"
        job.error_message = "impact job's project or creator no longer exists"
        job.finished_at = _utcnow()
        db.commit()
        db.refresh(job)
        job_events.publish_terminal_event(job)
        return job
    marker = _impact_marker(job)
    trev = _resolve_template_revision(db, marker)
    if trev is None:
        job.status = GenerationJobStatus.FAILED
        job.error_code = "template_impact_error"
        job.error_message = (
            "template revision "
            f"{marker.get('template_id')} v{marker.get('template_version')} "
            "no longer exists"
        )
        job.finished_at = _utcnow()
        _audit(db, event_type=AuditEventType.GENERATION_FAILED, actor=actor,
               project_id=project.id, entity_type="generation_job", entity_id=job.id,
               detail={"template_impact": marker, "succeeded": 0, "failed": 0})
        db.commit()
        db.refresh(job)
        job_events.publish_terminal_event(job)
        return job
    try:
        previous_state = ProjectState(marker.get("previous_state"))
    except (ValueError, TypeError):
        previous_state = ProjectState.PLAN_DRAFT
    semantic_mode = marker.get("semantic_mode", "advisory")
    # ONE canonical items list for the whole run (same discipline as
    # _run_batch_items: mutated in place, assigned back before every
    # commit, re-synced from the row after a rollback).
    items: list[dict] = [dict(it) for it in (job.items or [])]
    processed = sum(1 for it in items if it.get("status") == "SUCCEEDED")
    generation_service._m8_start_or_resume(
        job.id, [it["document_id"] for it in items], total_units=len(items))
    for it in items:
        if it.get("status") == "SUCCEEDED":
            generation_service._m8_report(
                job.id, completed_units=processed,
                finished_document_id=it["document_id"],
                finished_revision_id=it.get("validation_run_id"))

    def _find_item(document_id: str) -> dict:
        return next(it for it in items if it["document_id"] == document_id)

    def _restore_project_state() -> None:
        if project.state == ProjectState.GENERATING:
            project.state = previous_state
            db.commit()

    stopped: str | None = None
    for it in list(items):
        if it.get("status") == "SUCCEEDED":
            continue
        # Pause / cancel is checked BETWEEN documents (the job row is
        # free: the previous document's checkpoint is committed). A
        # second session's UPDATE on the row can never deadlock here.
        db.refresh(job)
        if (job.cancel_requested or job.status == GenerationJobStatus.CANCELLED
                or generation_service._m8_is_cancelled(job.id)):
            job.status = GenerationJobStatus.CANCELLED
            job.finished_at = _utcnow()
            job.items = items
            _audit(db, event_type=AuditEventType.GENERATION_CANCELLED, actor=actor,
                   project_id=project.id, entity_type="generation_job", entity_id=job.id,
                   detail={"template_impact": marker, "processed": processed})
            db.commit()
            _restore_project_state()
            stopped = "cancelled"
            break
        if job.status == GenerationJobStatus.PAUSED:
            job.items = items
            db.commit()
            _restore_project_state()
            stopped = "paused"
            break
        document_id = it["document_id"]
        it["status"] = "RUNNING"
        job.items = items
        job.status = GenerationJobStatus.RUNNING
        db.commit()
        try:
            doc = db.get(Document, uuid.UUID(document_id))
            rev = (db.get(DocumentRevision, uuid.UUID(it["revision_id"]))
                   if it.get("revision_id") else None)
            if doc is None or rev is None:
                raise NotFoundError("document or revision no longer exists")
            run = validation_service.run_validation(
                db, document=doc, actor=actor, revision_id=rev.id,
                semantic_mode=semantic_mode, template_revision_id=trev.id,
            )
        except DomainError as exc:
            db.rollback()
            job = db.get(GenerationJob, job.id)
            items[:] = [dict(x) for x in (job.items or [])]
            it = _find_item(document_id)
            it["status"] = "FAILED"
            it["error"] = f"{exc.code}: {exc.message}"
            it["attempts"] = job.attempts
            job.items = items
            db.commit()
            continue
        it["status"] = "SUCCEEDED"
        it["validation_run_id"] = str(run.id)
        it["validation_status"] = run.status.value
        it["failing_rules"] = sorted(
            {f.rule_id for f in run.findings if f.status == ValidationStatus.FAIL})
        it["error"] = None
        it["attempts"] = job.attempts
        job.items = items
        processed += 1
        db.commit()  # checkpoint after every document
        generation_service._m8_report(
            job.id, completed_units=processed,
            finished_document_id=document_id,
            finished_revision_id=str(run.id),
        )
    items = list(job.items or [])
    if stopped == "cancelled":
        pass  # already CANCELLED with checkpoints committed
    elif stopped == "paused":
        pass  # already PAUSED with checkpoints committed
    elif any(it.get("status") == "FAILED" for it in items):
        job.status = GenerationJobStatus.FAILED
        generation_service._m8_mark_failed(job.id)
        job.error_code = "template_impact_partial_failure"
        job.error_message = "; ".join(
            f"{it['document_id']}: {it.get('error') or it['status']}"
            for it in items if it.get("status") == "FAILED")
        job.finished_at = _utcnow()
        _audit(db, event_type=AuditEventType.GENERATION_FAILED, actor=actor,
               project_id=project.id, entity_type="generation_job", entity_id=job.id,
               detail={"template_impact": marker,
                       "succeeded": sum(1 for it in items if it.get("status") == "SUCCEEDED"),
                       "failed": sum(1 for it in items if it.get("status") == "FAILED")})
        db.commit()
        _restore_project_state()
    else:
        job.status = GenerationJobStatus.SUCCEEDED
        job.finished_at = _utcnow()
        _audit(db, event_type=AuditEventType.GENERATION_SUCCEEDED, actor=actor,
               project_id=project.id, entity_type="generation_job", entity_id=job.id,
               detail={"template_impact": marker,
                       "succeeded": sum(1 for it in items if it.get("status") == "SUCCEEDED"),
                       "failed": 0})
        db.commit()
        _restore_project_state()
    db.refresh(job)
    job_events.publish_terminal_event(job)
    return job


def impact_report(job: GenerationJob) -> dict:
    """Per-document impact report for a job, rebuilt from its
    persisted items — the read shape for ``get_template_impact``.
    A regression is an item whose validation run FAILED: the item
    itself SUCCEEDED (the check ran) and ``failing_rules`` names the
    rules the new template broke."""
    marker = _impact_marker(job)
    items = []
    for it in (job.items or []):
        items.append({
            "document_id": it.get("document_id"),
            "status": it.get("status"),
            "failing_rules": list(it.get("failing_rules") or []),
            "validation_run_id": it.get("validation_run_id"),
            "validation_status": it.get("validation_status"),
            "checked_template_version": marker.get("template_version"),
            "error": it.get("error"),
        })
    summary: dict[str, int] = {}
    for it in items:
        summary[it["status"]] = summary.get(it["status"], 0) + 1
    return {
        "template_id": marker.get("template_id"),
        "template_version": marker.get("template_version"),
        "semantic_mode": marker.get("semantic_mode", "advisory"),
        "summary": summary,
        "regressed_document_ids": [
            it["document_id"] for it in items if it.get("validation_status") == "FAIL"
        ],
        "items": items,
    }


def get_impact_job(db, *, job_id: uuid.UUID) -> GenerationJob:
    """Load a job and require it to be a template-impact job, with a
    clear error otherwise (``get_template_impact`` / ``get_job_dag``
    share this gate)."""
    from app.services import generation_service

    job = generation_service.get_job(db, job_id=job_id)
    if not is_template_impact_job(job):
        raise ValidationError(
            f"job {job.id} is not a template-impact job "
            "(no template_impact marker in its parameters)"
        )
    return job
