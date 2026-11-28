"""Background worker for batch generation jobs (Item A roadmap).

Run as a separate process::

    REDIS_URL=redis://127.0.0.1:6379/0 python -m app.worker
    python -m app.worker --once          # process one queued job, then exit

The worker pops job ids from the Redis list (``REDIS_QUEUE_KEY``,
default ``gde:jobs:queue``) and runs each one through
``generation_service.run_batch_job`` — the same checkpointed batch
runner the synchronous path uses, so pause/resume/cancel, dependency
order, skip-on-upstream-failure, and bounded provider retry behave
identically. One job at a time, one DB session per job; a job that
raises an unexpected exception is marked FAILED (``worker_error``)
and the worker keeps going. SIGINT/SIGTERM stop the loop cleanly
after the current job finishes. No worker → no problem: with Redis
unreachable or ``REDIS_URL`` unset, batch creation falls back to
synchronous in-process runs and the API never blocks on the worker.

The worker needs the same ``DATABASE_URL`` as the API server. It
never approves anything: generated revisions are always DRAFT, like
every other generation path.
"""

from __future__ import annotations

import argparse
import logging
import signal
import sys
import uuid

from app.core.config import settings
from app.infra.db.session import SessionLocal
from app.services import generation_service, job_queue

logger = logging.getLogger("gde.worker")

_STOP = False


def _request_stop(*_args) -> None:
    global _STOP
    _STOP = True


def _mark_worker_error(job_id: uuid.UUID, error: Exception) -> None:
    """Best-effort: mark a job FAILED after an unexpected worker-side
    exception. Never raises (a broken DB must not kill the loop)."""
    try:
        from datetime import datetime, timezone

        from app.domain.enums import GenerationJobStatus
        from app.models.job import GenerationJob

        with SessionLocal() as db:
            job = db.get(GenerationJob, job_id)
            if job is None or job.status in (
                GenerationJobStatus.SUCCEEDED, GenerationJobStatus.FAILED,
                GenerationJobStatus.CANCELLED,
            ):
                return
            job.status = GenerationJobStatus.FAILED
            job.error_code = "worker_error"
            job.error_message = f"{type(error).__name__}: {error}"
            job.finished_at = datetime.now(timezone.utc)
            db.commit()
    except Exception:  # noqa: BLE001 - best-effort bookkeeping only
        logger.exception("could not mark job %s FAILED after worker error", job_id)


def process_next(client, *, timeout: int = 5) -> bool:
    """Pop one job id and run it. Returns True when a job id was
    dequeued (even if it turned out to be paused/cancelled/missing),
    False on poll timeout. Unexpected exceptions are caught and
    logged, the job is marked FAILED (``worker_error``), and the
    worker keeps going."""
    job_id = job_queue.dequeue_job_id(client, timeout=timeout)
    if job_id is None:
        return False
    logger.info("worker: picked up job %s", job_id)
    try:
        with SessionLocal() as db:
            job = generation_service.run_batch_job(db, job_id=job_id)
        if job is None:
            logger.warning("worker: job %s no longer exists; skipping", job_id)
        else:
            logger.info("worker: job %s -> %s", job_id, job.status.value)
    except Exception as exc:  # noqa: BLE001 - one bad job must not kill the worker
        logger.exception("worker: job %s raised", job_id)
        _mark_worker_error(job_id, exc)
    return True


def connect_or_raise():
    """Connect to Redis or raise RuntimeError with a clear message.
    ``REDIS_URL`` unset → explain the fallback instead of crashing
    with a bare connection error."""
    if not settings.redis_url:
        raise RuntimeError(
            "REDIS_URL is not set; the worker has no queue to read. "
            "Set REDIS_URL (e.g. redis://127.0.0.1:6379/0) or run batch "
            "jobs synchronously in-process (the default without Redis)."
        )
    client = job_queue.get_redis_client()
    if client is None:
        raise RuntimeError(
            f"cannot reach Redis at {settings.redis_url}; refusing to start. "
            "Fix Redis or leave the worker stopped — batch jobs fall back "
            "to synchronous in-process runs."
        )
    return client


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true",
                        help="process a single queued job, then exit")
    parser.add_argument("--timeout", type=int, default=5,
                        help="BLPOP poll timeout in seconds (default 5)")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    try:
        client = connect_or_raise()
    except RuntimeError as exc:
        print(f"worker: {exc}", file=sys.stderr)
        return 2
    signal.signal(signal.SIGINT, _request_stop)
    signal.signal(signal.SIGTERM, _request_stop)
    logger.info("worker: listening on queue=%s", settings.redis_queue_key)
    while not _STOP:
        try:
            processed = process_next(client, timeout=args.timeout)
        except Exception:  # noqa: BLE001 - a broken Redis client is fatal; exit for the supervisor
            logger.exception("worker: Redis client failed; exiting")
            return 1
        if args.once:
            return 0
        if not processed:
            continue
    logger.info("worker: stopping")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
