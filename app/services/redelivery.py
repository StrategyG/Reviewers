"""Worker redelivery + dead-letter queue.

This is the worker-level complement to the provider-call retry in
``generation_service._call_provider_with_retry`` (which only covers
transient provider errors *inside* one delivery, bounded by
``generation_max_attempts``). A batch job whose worker run itself
raises an unexpected exception — database error, worker crash, bug —
used to be marked FAILED immediately with no retry. Here it is
retried at the job level instead:

* ``handle_worker_failure`` records the error in PostgreSQL (the
  delivery itself was already counted at entry by ``run_batch_job``
  as ``worker_attempts``) and, while attempts remain, parks the job
  as ``RETRY_QUEUED`` with ``next_retry_at`` and a delayed entry in
  the Redis retry sorted set (score = eligibility epoch). The worker
  promotes due entries to the main queue on every loop pass.
  PostgreSQL is the source of truth: if Redis or the worker
  restarts, the startup reconcile re-adds RETRY_QUEUED jobs to the
  sorted set, so no job is lost.
* After the last attempt (``worker_max_attempts``, default 3) the
  job goes to the dead-letter table (``DeadLetterJob``) with a
  payload snapshot and the job row ends FAILED with
  ``error_code="worker_attempts_exhausted"``. There is NO automatic
  retry out of the dead-letter queue: ``requeue_dead_letter`` is a
  human decision (worker CLI ``requeue``), consistent with the
  project's never-auto-release rule.
* ``reconcile_stale_running`` covers the remaining loss mode: a job
  left RUNNING because its worker died mid-run (its Redis payload is
  already consumed, so nothing will ever requeue it). It is MANUAL
  only — a legitimately long-running batch must never be double-run
  by an automatic pass.

Backoff (``worker_backoff_seconds``, default ``5,15,45``): the delay
after failure #k (1-based, k < max attempts) is backoff[k-1], so
with the defaults the 1st failure waits 5s and the 2nd waits 15s;
the 45s entry applies if ``worker_max_attempts`` is raised above 3.

Invariants: redelivery never approves anything (retried jobs resume
from their checkpoints and still produce DRAFT revisions); a
dead-lettered job never runs again without a human requeue.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.core.config import settings
from app.domain.enums import AuditEventType, DeadLetterState, GenerationJobStatus
from app.domain.errors import ConflictError, NotFoundError
from app.infra.db.session import SessionLocal
from app.models.dead_letter import DeadLetterJob
from app.models.job import GenerationJob
from app.services import audit_service, job_events, job_queue, priority_queue

logger = logging.getLogger(__name__)

# Error code on the job row when its delivery attempts are exhausted.
WORKER_ATTEMPTS_EXHAUSTED = "worker_attempts_exhausted"


def resolve_job_priority(job_id):
    """Queue tier for a job id (R1.2) — used at retry promotion so a
    retried job keeps its original tier instead of dropping to the
    default. Returns a ``JobPriority`` or None (the caller defaults
    to BATCH). Never raises. One canonical resolver: the worker loop
    and the watchdog sweep both use it."""
    import uuid as _uuid

    try:
        job_uuid = job_id if isinstance(job_id, _uuid.UUID) else _uuid.UUID(str(job_id))
    except (ValueError, TypeError):
        return None
    try:
        with SessionLocal() as db:
            job = db.get(GenerationJob, job_uuid)
            return priority_queue.priority_for_job(job) if job is not None else None
    except Exception:
        logger.exception("could not resolve priority for job %s", job_id)
        return None


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def retry_delay_seconds(attempt: int) -> float:
    """Backoff delay after failure #``attempt`` (1-based).

    ``worker_backoff_seconds`` is a comma list; the delay after
    failure #k is backoff[k-1], clamped to the last entry so a longer
    list is never needed when ``worker_max_attempts`` grows.
    """
    backoff = settings.worker_backoff
    index = min(max(attempt - 1, 0), len(backoff) - 1)
    return float(backoff[index])


def _audit(db, *, event_type, job, detail: dict) -> None:
    """Best-effort audit event as the job's creator (skipped silently
    when the creator row is gone — the state change matters more)."""
    try:
        from app.models.user import User

        actor = db.get(User, job.created_by_id)
        if actor is None:
            return
        audit_service.record_event(
            db, event_type=event_type, user_id=actor.id, project_id=job.project_id,
            entity_type="generation_job", entity_id=job.id, detail=detail,
        )
    except Exception:  # noqa: BLE001 - audit must never break redelivery
        logger.exception("could not audit redelivery event for job %s", job.id)


def _dead_letter(db, *, job: GenerationJob, error: Exception | str, now: datetime) -> DeadLetterJob:
    """Insert the dead-letter row and end the job FAILED. Caller
    commits."""
    if isinstance(error, Exception):
        error_code = "worker_error"
        error_message = f"{type(error).__name__}: {error}"
    else:
        error_code = "worker_error"
        error_message = error
    row = DeadLetterJob(
        job_id=job.id,
        project_id=job.project_id,
        kind=job.kind.value,
        payload={
            "parameters": job.parameters or {},
            "node_ids": list(job.node_ids or []),
            "items": list(job.items or []),
            "engine": job.engine.value,
            "provider_name": job.provider_name,
            "instruction": job.instruction,
        },
        attempts=job.worker_attempts,
        last_error_code=WORKER_ATTEMPTS_EXHAUSTED,
        last_error=error_message,
        state=DeadLetterState.DEAD,
        failed_at=now,
    )
    db.add(row)
    job.status = GenerationJobStatus.FAILED
    job.error_code = WORKER_ATTEMPTS_EXHAUSTED
    job.error_message = error_message
    job.finished_at = now
    job.next_retry_at = None
    return row


def _record_failure(db, *, job: GenerationJob, error: Exception | str,
                    client=None) -> str:
    """Record one worker-side failure for ``job`` (already loaded in
    this session). The delivery was already counted at entry by
    ``run_batch_job`` (``worker_attempts`` = deliveries started), so
    this only records the error and decides: retry while attempts
    remain, dead-letter on the last one. Returns ``"retry"``,
    ``"dead_letter"`` or ``"terminal"`` (job was already in a terminal
    state — nothing done). Caller commits."""
    if job.status in (GenerationJobStatus.SUCCEEDED, GenerationJobStatus.FAILED,
                      GenerationJobStatus.CANCELLED):
        return "terminal"
    now = _utcnow()
    if isinstance(error, Exception):
        job.error_code = "worker_error"
        job.error_message = f"{type(error).__name__}: {error}"
    else:
        job.error_code = "worker_error"
        job.error_message = error
    if job.worker_attempts < settings.worker_max_attempts:
        delay = retry_delay_seconds(job.worker_attempts)
        job.status = GenerationJobStatus.RETRY_QUEUED
        job.next_retry_at = now + timedelta(seconds=delay)
        job.finished_at = None
        _audit(db, event_type=AuditEventType.JOB_RETRIED, job=job, detail={
            "attempt": job.worker_attempts,
            "max_attempts": settings.worker_max_attempts,
            "retry_in_seconds": delay,
            "next_retry_at": job.next_retry_at.isoformat(),
            "error": job.error_message,
        })
        db.flush()
        if client is not None:
            job_queue.schedule_retry(client, job.id, delay, at=now,
                                     project_id=job.project_id)
        return "retry"
    row = _dead_letter(db, job=job, error=error, now=now)
    _audit(db, event_type=AuditEventType.JOB_DEAD_LETTERED, job=job, detail={
        "attempts": job.worker_attempts,
        "dead_letter_id": str(row.id),
        "error": job.error_message,
    })
    return "dead_letter"


def record_sync_retry(db, *, job: GenerationJob, attempt: int,
                      delay_seconds: float, error: Exception | str,
                      reset_status: bool = True) -> str:
    """Record one sync-path failure for ``job`` (R1.4).

    The same bookkeeping as the retry branch of ``_record_failure``,
    minus the Redis ``schedule_retry``: the sync fallback has no queue
    — the caller (the sync thread) sleeps ``delay_seconds`` itself and
    re-invokes the job body in-process. Returns ``"retry"`` or
    ``"terminal"`` (job is no longer RUNNING / RETRY_QUEUED — it was
    cancelled, paused or finished mid-run — so the retry must NOT
    resurrect it; the next attempt then sees the terminal/paused row
    and ends). Caller commits.

    ``reset_status=False`` keeps the job RUNNING (status, error and
    ``next_retry_at`` are still recorded): single jobs are never
    claimed by the worker, so parking one as RETRY_QUEUED would strand
    it — nothing would ever promote it back.
    """
    if job.status not in (GenerationJobStatus.RUNNING,
                          GenerationJobStatus.RETRY_QUEUED):
        return "terminal"
    now = _utcnow()
    if isinstance(error, Exception):
        job.error_code = "worker_error"
        job.error_message = f"{type(error).__name__}: {error}"
    else:
        job.error_code = "worker_error"
        job.error_message = error
    if reset_status:
        job.status = GenerationJobStatus.RETRY_QUEUED
    job.next_retry_at = now + timedelta(seconds=delay_seconds)
    job.finished_at = None
    _audit(db, event_type=AuditEventType.JOB_RETRIED, job=job, detail={
        "attempt": attempt,
        "max_attempts": settings.worker_max_attempts,
        "retry_in_seconds": delay_seconds,
        "next_retry_at": job.next_retry_at.isoformat(),
        "error": job.error_message,
    })
    db.flush()
    return "retry"


def dead_letter_job_now(db, *, job: GenerationJob,
                        error: Exception | str) -> DeadLetterJob | None:
    """Dead-letter ``job`` immediately (R1.4 sync path).

    The sync fallback has no Redis queue, so on the last attempt there
    is nothing to schedule a retry through — the job is dead-lettered
    directly, with the same row + ``WORKER_ATTEMPTS_EXHAUSTED`` code +
    ``JOB_DEAD_LETTERED`` audit the worker path produces. Returns the
    row, or None when the job is already terminal or PAUSED (a paused
    job is an operator decision, never a failure). Caller commits.
    """
    if job.status in (GenerationJobStatus.SUCCEEDED, GenerationJobStatus.FAILED,
                      GenerationJobStatus.CANCELLED, GenerationJobStatus.PAUSED):
        return None
    now = _utcnow()
    row = _dead_letter(db, job=job, error=error, now=now)
    _audit(db, event_type=AuditEventType.JOB_DEAD_LETTERED, job=job, detail={
        "attempts": job.worker_attempts,
        "dead_letter_id": str(row.id),
        "error": job.error_message,
    })
    return row


def handle_worker_failure(job_id: uuid.UUID, error: Exception | str,
                          *, client=None) -> str:
    """Handle an unexpected worker-side exception for ``job_id``.

    Opens its own session (the worker's session may be broken after
    the exception) and either schedules a delayed retry or
    dead-letters the job. Returns ``"retry"``, ``"dead_letter"``,
    ``"unknown"`` (no such job row) or ``"terminal"``. Never raises:
    when even the bookkeeping DB is down, the failure is only logged
    — the job stays RUNNING in PostgreSQL and the manual
    ``reconcile`` command can recover it later.
    """
    try:
        with SessionLocal() as db:
            job = db.get(GenerationJob, job_id)
            if job is None:
                logger.warning("worker failure for unknown job %s; skipping", job_id)
                return "unknown"
            outcome = _record_failure(db, job=job, error=error, client=client)
            db.commit()
            if outcome == "dead_letter":
                # P2 push: subscribers learn the job will never run again.
                job_events.publish_job_event("job.dead_lettered", job)
            logger.info("worker: job %s failure #%d -> %s",
                        job_id, job.worker_attempts, outcome)
            return outcome
    except Exception:  # noqa: BLE001 - bookkeeping must not kill the worker
        logger.exception("could not record worker failure for job %s", job_id)
        return "unknown"


def reconcile_retries(*, client=None) -> int:
    """Worker-startup reconcile: re-add every RETRY_QUEUED job to the
    Redis retry sorted set with its stored ``next_retry_at`` (or now
    when unset). This is what makes a job survive a Redis loss or a
    worker restart — PostgreSQL already knows it is waiting, Redis
    only needs the timer back. Returns the number re-added; never
    raises."""
    if client is None:
        client = job_queue.get_redis_client()
    if client is None:
        logger.warning("reconcile: Redis unavailable; RETRY_QUEUED jobs stay parked in PostgreSQL")
        return 0
    try:
        with SessionLocal() as db:
            jobs = list(db.execute(
                select(GenerationJob).where(
                    GenerationJob.status == GenerationJobStatus.RETRY_QUEUED
                )
            ).scalars().all())
            count = 0
            for job in jobs:
                at = job.next_retry_at or _utcnow()
                delay = max(0.0, (at - _utcnow()).total_seconds())
                if job_queue.schedule_retry(client, job.id, delay, at=_utcnow(),
                                            project_id=job.project_id):
                    count += 1
            if count:
                logger.info("reconcile: re-added %d RETRY_QUEUED job(s) to the retry set", count)
            return count
    except Exception:  # noqa: BLE001 - reconcile must not block worker start
        logger.exception("reconcile: could not read RETRY_QUEUED jobs")
        return 0


def reconcile_stale_running(*, older_than_minutes: int | None = None,
                            apply: bool = False, client=None,
                            project_id: uuid.UUID | None = None) -> list[dict]:
    """Find RUNNING jobs untouched for longer than the threshold —
    presumed orphaned by a worker that died mid-run (their Redis
    payload is already consumed, so nothing will ever requeue them).

    Without ``apply`` this only reports what would happen. With
    ``apply`` each stale job is handled exactly like a worker
    failure (retry with backoff, or dead-letter when its attempts
    are exhausted). A legitimately long-running batch is never
    double-run: its job row is touched every checkpoint, so it is
    never stale.
    ``project_id`` scopes the search to one project (the MCP tool
    passes the project it checked membership for; the CLI leaves it
    unset and sees everything). Returns one dict per stale job
    (job_id, worker_attempts, minutes_stale, outcome or
    "would_retry"/"would_dead_letter").

    Automatic runs: the R1.6 watchdog loop (``WatchdogLoop`` in the
    worker process) calls this periodically with ``apply=True``;
    the staleness threshold is the guard — a legitimately
    long-running batch touches its job row every checkpoint, so it
    is never stale and never double-run. The MCP tool and the CLI
    expose the same sweep on demand (dry-run by default).
    """
    threshold = older_than_minutes if older_than_minutes is not None \
        else settings.worker_stale_running_minutes
    cutoff = _utcnow() - timedelta(minutes=threshold)
    found: list[dict] = []
    try:
        with SessionLocal() as db:
            conditions = [
                GenerationJob.status == GenerationJobStatus.RUNNING,
                GenerationJob.updated_at < cutoff,
            ]
            if project_id is not None:
                conditions.append(GenerationJob.project_id == project_id)
            jobs = list(db.execute(
                select(GenerationJob).where(*conditions)
            ).scalars().all())
            for job in jobs:
                minutes = (datetime.now(timezone.utc) - (job.updated_at or job.created_at)).total_seconds() / 60
                entry = {
                    "job_id": str(job.id),
                    "worker_attempts": job.worker_attempts or 0,
                    "minutes_stale": round(minutes, 1),
                }
                if not apply:
                    entry["outcome"] = (
                        "would_dead_letter"
                        if (job.worker_attempts or 0) >= settings.worker_max_attempts
                        else "would_retry"
                    )
                else:
                    entry["outcome"] = _record_failure(
                        db, job=job,
                        error=f"presumed worker death: no update for {minutes:.1f} minutes",
                        client=client,
                    )
                found.append(entry)
            if apply:
                db.commit()
    except Exception:  # noqa: BLE001 - report what we can
        logger.exception("reconcile: could not inspect RUNNING jobs")
    return found


def list_dead_letters() -> list[DeadLetterJob]:
    """All dead-letter rows, newest first."""
    with SessionLocal() as db:
        return list(db.execute(
            select(DeadLetterJob).order_by(DeadLetterJob.failed_at.desc())
        ).scalars().all())


def list_dead_letters_for_project(db, *, project_id: uuid.UUID,
                                  state: DeadLetterState | None = None,
                                  limit: int = 10) -> list[DeadLetterJob]:
    """Dead-letter rows of one project, newest first (``failed_at``
    desc). ``state`` filters to DEAD or REQUEUED rows; None returns
    both. ``limit`` is clamped to 1–100. The caller passes its own
    session (the MCP tool) so the rows stay attached for
    serialization; the caller commits nothing here (read-only)."""
    limit = max(1, min(int(limit), 100))
    conditions = [DeadLetterJob.project_id == project_id]
    if state is not None:
        conditions.append(DeadLetterJob.state == state)
    return list(db.execute(
        select(DeadLetterJob).where(*conditions)
        .order_by(DeadLetterJob.failed_at.desc())
        .limit(limit)
    ).scalars().all())


def get_dead_letter_by_job_id(db, *, job_id: uuid.UUID) -> DeadLetterJob:
    """Newest dead-letter row for a job, in any state (DEAD or
    REQUEUED). Raises NotFoundError when the job was never
    dead-lettered. The caller passes its own session so it can check
    project membership on the row before acting on it (the MCP
    requeue tool); the state check itself stays in
    ``requeue_dead_letter``."""
    row = db.execute(
        select(DeadLetterJob).where(
            DeadLetterJob.job_id == job_id,
        ).order_by(DeadLetterJob.failed_at.desc())
    ).scalars().first()
    if row is None:
        raise NotFoundError(f"no dead-letter row for job {job_id}")
    return row


def requeue_dead_letter(job_id: uuid.UUID, *, client=None) -> GenerationJob:
    """Manually requeue a DEAD dead-lettered job (human decision only).

    Resets the job to QUEUED with a fresh delivery-attempt count and
    its FAILED/SKIPPED/RUNNING items back to PENDING (SUCCEEDED items
    are never regenerated), marks the dead-letter row REQUEUED, and
    enqueues the job id. Raises NotFoundError (no DEAD row for the
    job) or ConflictError (already requeued, or the job is no longer
    FAILED). When Redis is unavailable the job stays QUEUED and waits
    for a worker — the caller is told so via the log, not an error.
    """
    with SessionLocal() as db:
        row = db.execute(
            select(DeadLetterJob).where(
                DeadLetterJob.job_id == job_id,
                DeadLetterJob.state == DeadLetterState.DEAD,
            ).order_by(DeadLetterJob.failed_at.desc())
        ).scalars().first()
        if row is None:
            raise NotFoundError(f"no dead-lettered job {job_id} (already requeued or never dead-lettered)")
        job = db.get(GenerationJob, job_id)
        if job is None:
            raise NotFoundError(f"generation job {job_id} no longer exists")
        if job.status != GenerationJobStatus.FAILED:
            raise ConflictError(
                f"job {job_id} is {job.status.value}, not FAILED; refusing to requeue from dead-letter"
            )
        job.status = GenerationJobStatus.QUEUED
        job.worker_attempts = 0
        job.next_retry_at = None
        job.error_code = None
        job.error_message = None
        job.finished_at = None
        job.items = [
            {**it, "status": "PENDING", "error": None}
            if it.get("status") in ("FAILED", "SKIPPED", "RUNNING") else it
            for it in (job.items or [])
        ]
        row.state = DeadLetterState.REQUEUED
        row.requeued_at = _utcnow()
        _audit(db, event_type=AuditEventType.JOB_RESUMED, job=job, detail={
            "from": "dead_letter",
            "dead_letter_id": str(row.id),
        })
        db.commit()
        db.refresh(job)
        if client is None:
            client = job_queue.get_redis_client()
        enqueued = (
            job_queue.enqueue_job(
                job.id, job.project_id,
                priority=priority_queue.priority_for_job(job),
            )
            if client is not None else False
        )
        if not enqueued:
            logger.warning(
                "requeued job %s is QUEUED but Redis is unavailable; "
                "it will wait for a worker", job_id
            )
        return job
