"""R2.5: revision tasks — failed batch nodes become persistent,
audited work items instead of disappearing into the job's
checkpoint list.

Roadmap (ROADMAP.md §R2.5): "`generate-batch` runs nodes in
dependency order, tolerates partial failure (failed nodes become
revision tasks, the rest proceed), and reports a per-node outcome
table."

Design (decided for this wiring; see IMPLEMENTATION_REPORT.md
addendum R2.5):

- A revision task is ONE row per (plan_id, node_id) while OPEN
  (partial unique index): a node that fails run after run is
  REFRESHED, not duplicated, and a later successful run of the same
  node resolves the one outstanding task. A resolved task is never
  reopened — a later failure creates a NEW task.
- Created when a batch run SETTLES with an item FAILED — normal
  completion, or a clean DagStop pause/cancel. Nothing will retry
  those items automatically: job-level redelivery
  (``redelivery.handle_worker_failure``) only re-runs a job whose
  run raised an UNEXPECTED exception; a batch that ends with FAILED
  items completes normally with status FAILED
  (``batch_partial_failure``). If the run itself raises
  unexpectedly, the sync point is never reached, so no task is
  created — and the redelivered run retries the FAILED items.
- Resolved automatically when a later run (resume or a fresh job)
  generates the node successfully (``resolution=
  "auto_resolved_on_success"``), or manually by a human through
  ``resolve_revision_task`` (``resolution="manual"``).
- NOT a revision task: BLOCKED/SKIPPED dependents (they never ran —
  the failed upstream's task covers the work), PENDING items, and
  M2 sectional section failures (a different entity; the sectional
  runner stops the run at the failed section and has no per-node
  item to attach a task to).

Fail-safe: task bookkeeping must never fail a generation run. Both
sync entry points catch every exception, roll back only their own
work, and log — the run's outcome is already decided by then.
"""
from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.domain.enums import AuditEventType, RevisionTaskStatus
from app.domain.errors import ConflictError, NotFoundError, ValidationError
from app.models.job import GenerationJob
from app.models.plan import DocumentPlan
from app.models.project import Project
from app.models.revision_task import RevisionTask
from app.models.user import User
from app.services import audit_service

logger = logging.getLogger(__name__)

RESOLUTION_AUTO = "auto_resolved_on_success"
RESOLUTION_MANUAL = "manual"
# R2.6: error_code of a revision task the QC loop opened. A batch
# success does NOT auto-resolve these — only a QC pass does (the
# task is about a verdict, not a generation failure).
ERROR_CODE_QC = "prompt_qc"


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _audit(db, *, event_type, actor, project_id, entity_type, entity_id, detail):
    audit_service.record_event(
        db, event_type=event_type, user_id=actor.id, project_id=project_id,
        entity_type=entity_type, entity_id=entity_id, detail=detail,
    )


def task_to_dict(task: RevisionTask) -> dict:
    return {
        "id": str(task.id),
        "project_id": str(task.project_id),
        "plan_id": str(task.plan_id),
        "node_id": task.node_id,
        "document_id": task.document_id,
        "job_id": str(task.job_id),
        "status": task.status.value,
        "error": task.error,
        "error_code": task.error_code,
        "attempts": task.attempts,
        "resolution": task.resolution,
        "resolution_note": task.resolution_note,
        "resolved_by_id": str(task.resolved_by_id) if task.resolved_by_id else None,
        "resolved_job_id": str(task.resolved_job_id) if task.resolved_job_id else None,
        "created_at": task.created_at.isoformat() if task.created_at else None,
        "updated_at": task.updated_at.isoformat() if task.updated_at else None,
        "resolved_at": task.resolved_at.isoformat() if task.resolved_at else None,
    }


def _split_error(error: str | None) -> tuple[str | None, str | None]:
    """Job items store "<code>: <message>"; split it back apart.
    Returns (error, error_code)."""
    if not error:
        return None, None
    if ": " in error:
        code, _sep, _msg = error.partition(": ")
        return error, (code or None)
    return error, None


def open_task_for_node(db, *, plan_id: uuid.UUID, node_id: str) -> RevisionTask | None:
    """The OPEN task for one plan node, if any."""
    return db.execute(
        select(RevisionTask).where(
            RevisionTask.plan_id == plan_id,
            RevisionTask.node_id == node_id,
            RevisionTask.status == RevisionTaskStatus.OPEN,
        )
    ).scalars().first()


def tasks_by_node_for_plan(db, *, plan_id: uuid.UUID) -> dict[str, dict]:
    """Latest task per node of a plan (OPEN preferred over RESOLVED),
    for the per-node outcome table (``get_job_dag``)."""
    rows = db.execute(
        select(RevisionTask).where(RevisionTask.plan_id == plan_id)
        .order_by(RevisionTask.created_at.desc())
    ).scalars().all()
    by_node: dict[str, dict] = {}
    for task in rows:
        current = by_node.get(task.node_id)
        if current is None:
            by_node[task.node_id] = task_to_dict(task)
        elif (current["status"] != RevisionTaskStatus.OPEN.value
                and task.status == RevisionTaskStatus.OPEN):
            by_node[task.node_id] = task_to_dict(task)
    return by_node


def list_tasks(
    db, *, project_id: uuid.UUID, plan_id: uuid.UUID | None = None,
    status: RevisionTaskStatus | None = None,
) -> list[RevisionTask]:
    """Tasks of a project (newest first), optionally filtered by
    plan and status."""
    stmt = (
        select(RevisionTask)
        .where(RevisionTask.project_id == project_id)
        .order_by(RevisionTask.created_at.desc())
    )
    if plan_id is not None:
        stmt = stmt.where(RevisionTask.plan_id == plan_id)
    if status is not None:
        stmt = stmt.where(RevisionTask.status == status)
    return list(db.execute(stmt).scalars().all())


def get_task(db, *, task_id: uuid.UUID) -> RevisionTask:
    task = db.get(RevisionTask, task_id)
    if task is None:
        raise NotFoundError("revision task not found")
    return task


def _upsert_open_task(db, *, job: GenerationJob, plan: DocumentPlan,
                      project: Project, actor: User, item: dict) -> RevisionTask | None:
    """Create (or refresh) the OPEN task for one FAILED item. The
    SELECT-first check keeps the common case free of constraint
    violations; the IntegrityError path covers two workers racing
    the same plan node (partial unique index)."""
    node_id = item["node_id"]
    error, error_code = _split_error(item.get("error"))
    attempts = item.get("attempts") or 0
    existing = open_task_for_node(db, plan_id=plan.id, node_id=node_id)
    if existing is not None:
        existing.error = error
        existing.error_code = error_code
        existing.attempts = attempts
        existing.job_id = job.id
        existing.document_id = item.get("document_id") or existing.document_id
        db.commit()
        return existing
    task = RevisionTask(
        project_id=project.id, plan_id=plan.id, node_id=node_id,
        document_id=item.get("document_id"), job_id=job.id,
        error=error, error_code=error_code, attempts=attempts,
        status=RevisionTaskStatus.OPEN,
    )
    db.add(task)
    try:
        db.flush()
    except IntegrityError:
        # Lost the race: another worker created the OPEN task after
        # our SELECT. Roll back only this insert and refresh theirs.
        db.rollback()
        existing = open_task_for_node(db, plan_id=plan.id, node_id=node_id)
        if existing is None:
            raise
        existing.error = error
        existing.error_code = error_code
        existing.attempts = attempts
        existing.job_id = job.id
        existing.document_id = item.get("document_id") or existing.document_id
        db.commit()
        return existing
    _audit(db, event_type=AuditEventType.REVISION_TASK_CREATED, actor=actor,
           project_id=project.id, entity_type="revision_task", entity_id=task.id,
           detail={"node_id": node_id, "document_id": task.document_id,
                   "job_id": str(job.id), "error_code": error_code})
    db.commit()
    return task


def open_qc_task(db, *, job: GenerationJob, plan: DocumentPlan,
                 project: Project, actor: User, node_id: str,
                 document_id: str | None, error: str,
                 attempts: int) -> RevisionTask | None:
    """R2.6 creation point: a QC verdict that failed opens (or
    refreshes) the OPEN task for its node, with error_code
    ``prompt_qc``. Same one-OPEN-task-per-node rule as batch
    failures (via _upsert_open_task) — a node that fails QC run
    after run is refreshed, not duplicated. Returns None only when
    the fail-safe path in _upsert_open_task could not create it
    (the caller treats that as "no task", never as a crash)."""
    item = {"node_id": node_id, "document_id": document_id,
            "error": error, "attempts": attempts}
    try:
        return _upsert_open_task(
            db, job=job, plan=plan, project=project, actor=actor, item=item)
    except Exception:  # noqa: BLE001 - fail-safe bookkeeping
        logger.exception(
            "QC revision-task sync failed for job %s node %s",
            job.id, node_id)
        try:
            db.rollback()
        except Exception:  # noqa: BLE001 - already failing
            pass
        return None


def sync_tasks_for_failed_items(db, *, job: GenerationJob, plan: DocumentPlan,
                                project: Project, actor: User,
                                items: list[dict]) -> list[RevisionTask]:
    """R2.5 creation point: for every item FAILED when a batch run
    settles, create (or refresh) its OPEN revision task. SKIPPED
    dependents get no task — they never ran. Fail-safe: bookkeeping
    must never fail the run (see module docstring)."""
    created: list[RevisionTask] = []
    for item in items:
        if item.get("status") != "FAILED":
            continue
        try:
            task = _upsert_open_task(
                db, job=job, plan=plan, project=project, actor=actor, item=item)
        except Exception:  # noqa: BLE001 - fail-safe bookkeeping
            logger.exception(
                "revision-task sync failed for job %s node %s",
                job.id, item.get("node_id"))
            try:
                db.rollback()
            except Exception:  # noqa: BLE001 - already failing
                pass
            continue
        if task is not None:
            created.append(task)
    return created


def resolve_tasks_for_succeeded_nodes(db, *, job: GenerationJob,
                                      plan: DocumentPlan, project: Project,
                                      actor: User,
                                      node_ids: list[str]) -> list[RevisionTask]:
    """R2.5 auto-resolve point: a node that SUCCEEDED in this run
    closes its OPEN task (if any) with resolution
    "auto_resolved_on_success". Fail-safe, like the creation point."""
    resolved: list[RevisionTask] = []
    for node_id in node_ids:
        try:
            task = open_task_for_node(db, plan_id=plan.id, node_id=node_id)
            if task is None:
                continue
            # R2.6: a QC task is about a verdict, not a generation —
            # a successful run does not clear it; only a QC pass
            # does (see prompt_engine.submit_qc).
            if task.error_code == ERROR_CODE_QC:
                continue
            task.status = RevisionTaskStatus.RESOLVED
            task.resolution = RESOLUTION_AUTO
            task.resolved_by_id = None
            task.resolved_job_id = job.id
            task.resolved_at = _utcnow()
            _audit(db, event_type=AuditEventType.REVISION_TASK_RESOLVED, actor=actor,
                   project_id=project.id, entity_type="revision_task", entity_id=task.id,
                   detail={"node_id": node_id, "resolution": RESOLUTION_AUTO,
                           "job_id": str(job.id)})
            db.commit()
            resolved.append(task)
        except Exception:  # noqa: BLE001 - fail-safe bookkeeping
            logger.exception(
                "revision-task auto-resolve failed for job %s node %s",
                job.id, node_id)
            try:
                db.rollback()
            except Exception:  # noqa: BLE001 - already failing
                pass
            continue
    return resolved


def resolve_task(db, *, task: RevisionTask, actor: User,
                 note: str | None = None,
                 resolution: str = RESOLUTION_MANUAL) -> RevisionTask:
    """Manual resolve (human decision): the node still needs a human
    revision, and the human says it is done — e.g. the node was
    fixed outside the engine, or the failure was superseded by a
    plan change. Refuses an already-RESOLVED task. ``resolution``
    records how it was resolved (``manual`` by default; the QC loop
    passes ``auto_resolved_on_qc_pass`` when a QC pass closes a QC
    task)."""
    if task.status != RevisionTaskStatus.OPEN:
        raise ConflictError(
            f"revision task {task.id} is already {task.status.value}")
    task.status = RevisionTaskStatus.RESOLVED
    task.resolution = resolution
    task.resolution_note = note
    task.resolved_by_id = actor.id
    task.resolved_job_id = None
    task.resolved_at = _utcnow()
    _audit(db, event_type=AuditEventType.REVISION_TASK_RESOLVED, actor=actor,
           project_id=task.project_id, entity_type="revision_task", entity_id=task.id,
           detail={"node_id": task.node_id, "resolution": resolution,
                   "note": note})
    db.commit()
    db.refresh(task)
    return task


def parse_status(value: str | None) -> RevisionTaskStatus | None:
    """Parse a status filter ("OPEN"/"RESOLVED", case-insensitive);
    None passes through. Raises ValidationError on anything else."""
    if value is None:
        return None
    try:
        return RevisionTaskStatus(value.strip().upper())
    except ValueError:
        raise ValidationError(
            f"invalid revision task status: {value!r} "
            "(expected 'OPEN' or 'RESOLVED')") from None
