"""Redis-backed queue for batch generation jobs (Item A roadmap).

The simplest reliable shape for this codebase: a raw Redis LIST
(``LPUSH`` / ``BLPOP``) holding one JSON payload per job,
``{"job_id": "<uuid>"}``. No RQ/Celery — the job row in PostgreSQL is
already the persistent checkpoint store (per-document items, status,
pause/cancel flags), so Redis only carries the wake-up signal; if a
payload is lost, the QUEUED row is still visible via the API and can
be resumed. The worker (``app/worker.py``) pops ids and hands them to
``generation_service.run_batch_job``, which reuses the exact same
``_run_batch_items`` the synchronous path uses — pause/resume/cancel
semantics are therefore identical in both modes.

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
import uuid
from datetime import datetime, timezone

from app.core.config import settings

logger = logging.getLogger(__name__)

_TEST_CLIENT = None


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


def enqueue_job(job_id: uuid.UUID) -> bool:
    """Push a job id onto the queue. Returns False (never raises) when
    Redis is unavailable, so the caller can fall back to running the
    job synchronously."""
    client = get_redis_client()
    if client is None:
        return False
    try:
        payload = json.dumps({
            "job_id": str(job_id),
            "enqueued_at": datetime.now(timezone.utc).isoformat(),
        })
        client.lpush(settings.redis_queue_key, payload)
        return True
    except Exception as exc:
        logger.warning("Failed to enqueue job %s: %s", job_id, exc)
        return False


def queue_depth() -> int | None:
    """Number of payloads waiting on the queue, or None when Redis is
    unavailable."""
    client = get_redis_client()
    if client is None:
        return None
    try:
        return int(client.llen(settings.redis_queue_key))
    except Exception:
        return None


def schedule_retry(client, job_id: uuid.UUID, delay_seconds: float,
                   *, at: datetime | None = None) -> bool:
    """Park a job id in the retry sorted set (``redis_retry_key``) so
    it becomes eligible again after ``delay_seconds``. The score is
    the epoch second of eligibility. Returns False (never raises)
    when Redis is unavailable — the job row still carries
    ``status=RETRY_QUEUED`` + ``next_retry_at`` in PostgreSQL, so the
    worker's startup reconcile re-adds it once Redis is back."""
    try:
        when = at or datetime.now(timezone.utc)
        score = when.timestamp() + max(0.0, float(delay_seconds))
        client.zadd(settings.redis_retry_key, {str(job_id): score})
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


def promote_due_retries(client, now: datetime | None = None) -> int:
    """Move every retry whose eligibility time has arrived from the
    retry sorted set onto the main queue. Claims each entry with
    ``ZREM`` first, so two workers promoting concurrently can never
    enqueue the same job twice. Returns the number promoted; never
    raises (a Redis hiccup just delays the next promotion pass)."""
    try:
        when = now or datetime.now(timezone.utc)
        due = client.zrangebyscore(settings.redis_retry_key, "-inf", when.timestamp())
        promoted = 0
        for member in due:
            # ZREM returns 1 only to the worker that claimed it.
            if client.zrem(settings.redis_retry_key, member) != 1:
                continue
            payload = json.dumps({
                "job_id": member,
                "enqueued_at": when.isoformat(),
                "retry": True,
            })
            client.lpush(settings.redis_queue_key, payload)
            promoted += 1
        return promoted
    except Exception as exc:
        logger.warning("Failed to promote due retries: %s", exc)
        return 0


def dequeue_job_id(client, timeout: int = 5) -> uuid.UUID | None:
    """Blocking pop of one job id (``BLPOP``). Returns None on timeout
    or for a malformed payload (logged and skipped — a malformed
    payload can only come from a foreign writer to the same key).
    Raises only for a genuinely broken client (the worker treats that
    as fatal and exits so a supervisor can restart it)."""
    result = client.blpop(settings.redis_queue_key, timeout=timeout)
    if not result:
        return None
    _key, payload = result
    try:
        data = json.loads(payload)
        return uuid.UUID(data["job_id"])
    except (ValueError, KeyError, TypeError) as exc:
        logger.warning("Skipping malformed queue payload %r: %s", payload, exc)
        return None
