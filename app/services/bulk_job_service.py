"""R1.8: Audited project-wide bulk job operations (pause, resume, cancel).

Hard invariants enforced:
- Cancellation is final and audited; terminal jobs (SUCCEEDED, FAILED, CANCELLED)
  are never mutated by bulk operations.
- Bulk resume only resumes PAUSED jobs and NEVER auto-requeues dead-letter / FAILED jobs.
"""
from __future__ import annotations

import uuid
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Iterable

from app.services import job_queue, priority_queue


class BulkJobAction(str, Enum):
    PAUSE = "pause"
    RESUME = "resume"
    CANCEL = "cancel"


_TERMINAL_STATUSES: frozenset[str] = frozenset({"SUCCEEDED", "FAILED", "CANCELLED"})
_PAUSABLE_STATUSES: frozenset[str] = frozenset({"QUEUED", "RUNNING", "RETRY_QUEUED"})
_RESUMABLE_STATUSES: frozenset[str] = frozenset({"PAUSED"})
_CANCELLABLE_STATUSES: frozenset[str] = frozenset({"QUEUED", "RUNNING", "RETRY_QUEUED", "PAUSED"})


@dataclass(frozen=True)
class BulkJobOperationReport:
    operation_id: str
    project_id: str
    actor_id: str
    action: BulkJobAction
    reason: str
    executed_at: str
    affected_job_ids: tuple[str, ...]
    skipped_job_ids: tuple[str, ...]
    re_enqueued_count: int

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["action"] = self.action.value
        data["affected_job_ids"] = list(self.affected_job_ids)
        data["skipped_job_ids"] = list(self.skipped_job_ids)
        return data


def _status_str(job: Any) -> str:
    raw = getattr(job, "status", "")
    return raw.value if hasattr(raw, "value") else str(raw)


def _set_status(job: Any, target: str) -> None:
    current = getattr(job, "status", None)
    if hasattr(current, "__class__") and hasattr(current.__class__, target):
        job.status = getattr(current.__class__, target)
    else:
        job.status = target


def execute_bulk_job_action(
    jobs: Iterable[Any],
    *,
    project_id: str,
    actor_id: str,
    action: BulkJobAction | str,
    reason: str = "",
    audit_callback: Any = None,
    enqueue_on_resume: bool = True,
) -> BulkJobOperationReport:
    """Apply pause/resume/cancel across a project's jobs as one audited operation."""
    act = action if isinstance(action, BulkJobAction) else BulkJobAction(str(action).strip().lower())
    pid = str(project_id)
    op_id = str(uuid.uuid4())
    now = datetime.now(timezone.utc)

    affected: list[str] = []
    skipped: list[str] = []
    re_enqueued = 0

    for job in jobs:
        if str(getattr(job, "project_id", "")) != pid:
            continue
        jid = str(getattr(job, "id", ""))
        st = _status_str(job)

        if st in _TERMINAL_STATUSES:
            skipped.append(jid)
            continue

        if act == BulkJobAction.PAUSE:
            if st in _PAUSABLE_STATUSES:
                _set_status(job, "PAUSED")
                if hasattr(job, "updated_at"):
                    job.updated_at = now
                affected.append(jid)
            else:
                skipped.append(jid)
        elif act == BulkJobAction.RESUME:
            if st in _RESUMABLE_STATUSES:
                _set_status(job, "QUEUED")
                if hasattr(job, "updated_at"):
                    job.updated_at = now
                affected.append(jid)
                # Enqueue on the project's queue (R1.1 fairness): the
                # legacy single queue is only a fallback for callers
                # that do not know the project. The tier follows the
                # job kind (R1.2); fakes without a kind default to BATCH.
                if enqueue_on_resume and job_queue.enqueue_job(
                    jid, project_id=pid,
                    priority=priority_queue.priority_for_job(job),
                ):
                    re_enqueued += 1
            else:
                skipped.append(jid)
        elif act == BulkJobAction.CANCEL:
            if st in _CANCELLABLE_STATUSES:
                _set_status(job, "CANCELLED")
                # Mirror generation_service.cancel_job: the worker
                # loop checks this flag (as well as the status)
                # between documents, so an in-flight job stops too.
                if hasattr(job, "cancel_requested"):
                    job.cancel_requested = True
                if hasattr(job, "updated_at"):
                    job.updated_at = now
                affected.append(jid)
            else:
                skipped.append(jid)

    report = BulkJobOperationReport(
        operation_id=op_id,
        project_id=pid,
        actor_id=str(actor_id),
        action=act,
        reason=reason.strip() or f"bulk {act.value} by operator",
        executed_at=now.isoformat(),
        affected_job_ids=tuple(affected),
        skipped_job_ids=tuple(skipped),
        re_enqueued_count=re_enqueued,
    )

    if callable(audit_callback):
        audit_callback(
            {
                "event": f"project.jobs.bulk_{act.value}",
                "operation_id": report.operation_id,
                "project_id": report.project_id,
                "actor_id": report.actor_id,
                "reason": report.reason,
                "affected_job_ids": list(report.affected_job_ids),
                "skipped_job_ids": list(report.skipped_job_ids),
                "executed_at": report.executed_at,
            }
        )

    return report
