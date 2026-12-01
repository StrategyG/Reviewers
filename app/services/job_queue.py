"""Redis-backed queue for batch generation jobs (Item A roadmap, R1.1).

The simplest reliable shape for this codebase: raw Redis LISTs
(``RPUSH`` / ``BLMPOP``) holding one JSON payload per job,
``{"job_id": "<uuid>"}`` — a true FIFO per project: the oldest
waiting job runs first. No RQ/Celery — the job row in PostgreSQL is
already the persistent checkpoint store (per-document items, status,
pause/cancel flags), so Redis only carries the wake-up signal; if a
payload is lost, the QUEUED row is still visible via the API and can
be resumed. The worker (``app/worker.py``) pops ids and hands them to
``generation_service.run_batch_job``, which reuses the exact same
``_run_batch_items`` the synchronous path uses — pause/resume/cancel
semantics are therefore identical in both modes.

Per-project queues (R1.1 fairness): one queue per project,
``{redis_queue_key}:{project_id}``, plus a SET of projects with
queued jobs (``{redis_queue_key}:projects``). The worker pops with
``BLMPOP`` over the project queues in round-robin order, so a project
flooding the queue cannot starve the others — each project gets its
turn. ``enqueue_job`` takes the project id; callers that do not know
it (tests, ad-hoc use) fall back to the legacy single queue
(``redis_queue_key``), which the worker still drains last — the same
key pre-R1.1 payloads already sit in, so a rolling deploy never
strands a queued job.

Per-project priority queues (R1.2, wired PR #21): within a project,
jobs ride one of three tier LISTs —
``{redis_queue_key}:{project_id}:priority:{plan_generation|batch|export}``
— popped highest-tier first with a per-project starvation guard
(``app.services.priority_queue``). The worker still round-robins
across projects, so priority never lets one project jump another.
Payloads enqueued before the wiring sit in the old per-project queue
and drain as the project's lowest tier; see ``priority_queue``.
``enqueue_job`` takes an optional ``priority`` (a ``JobPriority`` or
its value; default BATCH) and an optional ``client`` (tests inject a
fakeredis client; production callers omit it).

Fallback (by design, not an afterthought): every function here
returns ``None``/``False`` instead of raising when Redis is not
configured (``REDIS_URL`` unset) or unreachable, and the caller runs
the job synchronously in-process. Nothing in the request path ever
fails because Redis is down.

Test hook: ``set_test_client`` injects a client (``fakeredis`` in
tests) so the queue logic is exercised without a live Redis server.
Production code never calls it.
"""

from __future__ import annotations

import json
import logging
import threading
import uuid
from datetime import datetime, timezone

from app.core.config import settings

logger = logging.getLogger(__name__)

_TEST_CLIENT = None

# Round-robin cursor for the worker's project order. The primary
# cursor lives in Redis (``{queue_key}:cursor``, INCR — atomic, so
# rotation works across worker PROCESSES, not just threads in this
# one); the process-local counter below is only the fallback when
# the INCR fails. A process-local cursor alone would be wrong: every
# fresh ``--once`` process would start at the same project and the
# lexicographically-smallest project would always go first.
_dequeue_lock = threading.Lock()
_dequeue_cursor = 0


def set_test_client(client) -> None:
    """Inject a Redis-compatible client (tests only)."""
    global _TEST_CLIENT
    _TEST_CLIENT = client


def clear_test_client() -> None:
    """Remove a previously injected test client."""
    global _TEST_CLIENT
    _TEST_CLIENT = None


def get_redis_client():
    """Return a connected Redis client, or ``None`` when Redis is not
    configured or unreachable. Never raises: unavailability is a
    normal condition the caller handles by falling back to the
    in-process path."""
    if _TEST_CLIENT is not None:
        return _TEST_CLIENT
    url = settings.redis_url
    if not url:
        return None
    try:
        import redis as redis_lib

        client = redis_lib.Redis.from_url(
            url, decode_responses=True,
            # Must exceed every BLPOP timeout the worker uses
            # (default 5s, see dequeue_job_id): with socket_timeout
            # equal to the BLPOP timeout, an idle queue raced the two
            # timers and the worker exited 1 with a Redis
            # TimeoutError instead of polling again (found by the
            # P1+P2 live smoke, 29 Nov 2026). Keep --timeout below
            # this value.
            socket_connect_timeout=2, socket_timeout=30,
        )
        client.ping()
        return client
    except Exception as exc:  # Redis down, bad URL, DNS, auth, ...
        logger.warning("Redis unavailable (%s); falling back to in-process jobs", exc)
        return None


def queue_available() -> bool:
    """True when a Redis queue client can be obtained (ping ok)."""
    return get_redis_client() is not None


def project_queue_key(project_id) -> str:
    """Redis LIST holding one project's queued job payloads."""
    return f"{settings.redis_queue_key}:{project_id}"


def project_priority_queue_key(project_id, priority) -> str:
    """Redis LIST for one project's one priority tier (R1.2).

    ``priority`` is a ``JobPriority`` or its value string.
    """
    from app.domain.enums import JobPriority

    tier = priority.value if isinstance(priority, JobPriority) else str(priority)
    return f"{settings.redis_queue_key}:{project_id}:priority:{tier}"


def projects_set_key() -> str:
    """Redis SET of project ids that currently have queued jobs."""
    return f"{settings.redis_queue_key}:projects"


def enqueue_job(job_id: uuid.UUID, project_id=None, priority=None, client=None) -> bool:
    """Push a job id onto its project's queue (and record the project
    in the projects set, atomically via a pipeline). With no
    ``project_id`` the payload goes to the legacy single queue
    (``redis_queue_key``) — the fallback for callers that do not know
    the project, and where pre-R1.1 payloads already sit. With a
    project, the payload goes to that project's priority tier
    (``priority``; default BATCH) — see ``priority_queue``. Returns
    False (never raises) when Redis is unavailable, so the caller can
    fall back to running the job synchronously."""
    if client is None:
        client = get_redis_client()
    if client is None:
        return False
    try:
        if priority is None:
            from app.domain.enums import JobPriority

            priority = JobPriority.BATCH
        payload = json.dumps({
            "job_id": str(job_id),
            "enqueued_at": datetime.now(timezone.utc).isoformat(),
        })
        if project_id is None:
            client.rpush(settings.redis_queue_key, payload)
            return True
        pipe = client.pipeline()
        pipe.rpush(project_priority_queue_key(project_id, priority), payload)
        pipe.sadd(projects_set_key(), str(project_id))
        pipe.execute()
        return True
    except Exception as exc:
        logger.warning("Failed to enqueue job %s: %s", job_id, exc)
        return False


def queue_depth() -> int | None:
    """Number of payloads waiting across all project queues (priority
    tiers + the pre-wiring per-project queue) plus the legacy queue,
    or None when Redis is unavailable."""
    from app.domain.enums import JobPriority

    client = get_redis_client()
    if client is None:
        return None
    try:
        total = int(client.llen(settings.redis_queue_key))
        for member in client.smembers(projects_set_key()):
            total += int(client.llen(project_queue_key(member)))
            for tier in JobPriority:
                total += int(client.llen(
                    project_priority_queue_key(member, tier)))
        return total
    except Exception:
        return None


def schedule_retry(client, job_id: uuid.UUID, delay_seconds: float,
                   *, project_id=None, at: datetime | None = None) -> bool:
    """Park a job id in the retry sorted set (``redis_retry_key``) so
    it becomes eligible again after ``delay_seconds``. The score is
    the epoch second of eligibility; the member carries the project
    (``"<project_id>:<job_id>"``) so promotion can route it to the
    right project queue — a bare job id (no project) is the legacy
    form, resolved from PostgreSQL at promotion time. Returns False
    (never raises) when Redis is unavailable — the job row still
    carries ``status=RETRY_QUEUED`` + ``next_retry_at`` in
    PostgreSQL, so the worker's startup reconcile re-adds it once
    Redis is back."""
    try:
        when = at or datetime.now(timezone.utc)
        score = when.timestamp() + max(0.0, float(delay_seconds))
        member = f"{project_id}:{job_id}" if project_id is not None else str(job_id)
        client.zadd(settings.redis_retry_key, {member: score})
        return True
    except Exception as exc:
        logger.warning("Failed to schedule retry for job %s: %s", job_id, exc)
        return False


def retry_depth(client=None) -> int | None:
    """Number of jobs parked in the retry sorted set, or None when
    Redis is unavailable."""
    if client is None:
        client = get_redis_client()
    if client is None:
        return None
    try:
        return int(client.zcard(settings.redis_retry_key))
    except Exception:
        return None


def promote_due_retries(client, now: datetime | None = None,
                        *, resolve_project=None, resolve_priority=None) -> int:
    """Move every retry whose eligibility time has arrived from the
    retry sorted set onto its project's queue. Claims each entry with
    ``ZREM`` first, so two workers promoting concurrently can never
    enqueue the same job twice. A member without a project (legacy
    bare job id, from before R1.1) is resolved through
    ``resolve_project(job_id)`` when given; without a resolver the
    member is claimed and dropped with a warning — the RETRY_QUEUED
    row in PostgreSQL is the source of truth, and the next worker
    startup reconcile re-adds it in the new format, so the job is
    never lost. The tier is resolved through
    ``resolve_priority(job_id)`` when given (a ``JobPriority`` or its
    value; default BATCH when the resolver is absent or returns
    None), so a retried job keeps its original tier instead of
    dropping to the default. Returns the number promoted; never
    raises (a Redis hiccup just delays the next promotion pass)."""
    try:
        when = now or datetime.now(timezone.utc)
        due = client.zrangebyscore(settings.redis_retry_key, "-inf", when.timestamp())
        promoted = 0
        for member in due:
            # ZREM returns 1 only to the worker that claimed it.
            if client.zrem(settings.redis_retry_key, member) != 1:
                continue
            if ":" in member:
                project_id_text, job_id_text = member.split(":", 1)
            else:
                job_id_text = member
                project_id_text = resolve_project(member) if resolve_project else None
                if project_id_text is None:
                    logger.warning(
                        "retry member %s has no project and no resolver; "
                        "left for the next startup reconcile", member)
                    continue
            priority = None
            if resolve_priority is not None:
                try:
                    priority = resolve_priority(job_id_text)
                except Exception:
                    logger.warning(
                        "priority resolver failed for retry %s; using BATCH",
                        job_id_text)
                    priority = None
            payload = json.dumps({
                "job_id": job_id_text,
                "enqueued_at": when.isoformat(),
                "retry": True,
            })
            pipe = client.pipeline()
            pipe.rpush(
                project_priority_queue_key(project_id_text, priority or "batch"),
                payload,
            )
            pipe.sadd(projects_set_key(), str(project_id_text))
            pipe.execute()
            promoted += 1
        return promoted
    except Exception as exc:
        logger.warning("Failed to promote due retries: %s", exc)
        return 0


def _rotated_projects(client) -> list[str]:
    """Project ids in round-robin order, starting at the rotating
    cursor, so no project is always first. The cursor is a shared
    atomic counter in Redis (``{queue_key}:cursor``, INCR), so
    rotation works across worker PROCESSES, not just threads in this
    one; the process-local counter below is only the fallback when
    the INCR fails. A process-local cursor alone would be wrong:
    every fresh ``--once`` process would start at the same project
    and the lexicographically-smallest project would always go
    first."""
    global _dequeue_cursor
    try:
        members = sorted(client.smembers(projects_set_key()))
    except Exception:
        members = []
    if members:
        try:
            # Shared atomic counter in Redis: consecutive dequeues —
            # even from different worker processes — start at
            # different projects, so no project is always first.
            start = int(client.incr(f"{settings.redis_queue_key}:cursor")) % len(members)
        except Exception:
            with _dequeue_lock:
                start = _dequeue_cursor % len(members)
                _dequeue_cursor += 1
        members = members[start:] + members[:start]
    return members


def _project_drained(client, project_id) -> bool:
    """True when a project has nothing left in any of its queues
    (priority tiers + the pre-wiring per-project queue)."""
    from app.domain.enums import JobPriority

    try:
        if client.llen(project_queue_key(project_id)):
            return False
        for tier in JobPriority:
            if client.llen(project_priority_queue_key(project_id, tier)):
                return False
        return True
    except Exception:
        return False


def _pop_legacy_queue(client) -> uuid.UUID | None:
    """One job id from the legacy single queue (pre-R1.1 payloads),
    or None when it is empty. A malformed payload is logged and
    skipped (it was already consumed by the LPOP)."""
    try:
        raw = client.lpop(settings.redis_queue_key)
    except Exception:
        return None
    if not raw:
        return None
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8")
    try:
        return uuid.UUID(json.loads(raw)["job_id"])
    except (ValueError, KeyError, TypeError) as exc:
        logger.warning("Skipping malformed queue payload %r: %s", raw, exc)
        return None


def dequeue_job_id(client, timeout: int = 5) -> uuid.UUID | None:
    """Pop one job id: round-robin across projects, priority tiers
    within each project (R1.2), legacy queue last.

    A single BLMPOP cannot express this — the starvation guard needs
    the pop order to depend on per-project state — so the pop polls:
    each pass scans the projects in rotated order, trying each
    project's guarded tier pop (LPOPs); when nothing is waiting it
    sleeps briefly and retries until ``timeout`` seconds elapse, then
    returns None. The rotation is computed once per call (one Redis
    INCR, as before); a project that enqueues mid-call is picked up
    on the next call, at most ``timeout`` seconds later. The wait and
    the return contract are unchanged (None on timeout; a malformed
    payload is logged and skipped — a malformed payload can only come
    from a foreign writer to the same key). Raises only for a
    genuinely broken client (the worker treats that as fatal and
    exits so a supervisor can restart it)."""
    import time

    from app.services import priority_queue

    projects = _rotated_projects(client)
    deadline = time.monotonic() + max(0, timeout)
    while True:
        for project_id in projects:
            popped = priority_queue.dequeue_priority_job(
                project_id=project_id, client=client)
            if popped is None:
                continue
            job_id_text, _tier = popped
            # Best-effort cleanup: a project whose queues just drained
            # leaves the projects set so the next rotation stays short.
            try:
                if _project_drained(client, project_id):
                    client.srem(projects_set_key(), str(project_id))
            except Exception:
                pass
            try:
                return uuid.UUID(job_id_text)
            except (ValueError, TypeError) as exc:
                logger.warning("Skipping malformed job id %r: %s", job_id_text, exc)
                continue
        legacy = _pop_legacy_queue(client)
        if legacy is not None:
            return legacy
        if time.monotonic() >= deadline:
            return None
        time.sleep(0.05)
