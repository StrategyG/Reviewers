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
raises an unexpected exception is retried with backoff and, after
its last attempt, dead-lettered (see below) — and the worker keeps
going. SIGINT/SIGTERM stop the loop cleanly after the current job
finishes. No worker → no problem: with Redis unreachable or
``REDIS_URL`` unset, batch creation falls back to synchronous
in-process runs and the API never blocks on the worker.

The worker needs the same ``DATABASE_URL`` as the API server. It
never approves anything: generated revisions are always DRAFT, like
every other generation path.

Redelivery (see ``app/services/redelivery.py``): a job whose worker
run raises an unexpected exception is NOT failed immediately. Its
attempt is recorded in PostgreSQL (``worker_attempts`` + last
error) and, while attempts remain (``worker_max_attempts``, default
3), it is parked as RETRY_QUEUED with a delayed entry in the Redis
retry sorted set (backoff 5/15/45s). Every loop pass promotes due
retries to the main queue; on startup the worker reconciles
RETRY_QUEUED rows back into the sorted set, so a job survives a
Redis loss or a worker restart. After the last attempt the job goes
to the dead-letter table — no automatic retry from there; only a
human requeues it (``python -m app.worker requeue <job-id>``).
``python -m app.worker list-dead`` lists dead-lettered jobs and
``python -m app.worker reconcile`` reports (``--apply`` handles)
RUNNING jobs orphaned by a dead worker.
"""

from __future__ import annotations

import argparse
import logging
import signal
import sys
import uuid

from app.core.config import settings
from app.core.logging import configure_json_logging
from app.infra.db.session import SessionLocal
from app.services import generation_service, job_queue, redelivery

logger = logging.getLogger("gde.worker")

_STOP = False


def _request_stop(*_args) -> None:
    global _STOP
    _STOP = True


def process_next(client, *, timeout: int = 5) -> bool:
    """Pop one job id and run it. Returns True when a job id was
    dequeued (even if it turned out to be paused/cancelled/missing),
    False on poll timeout. An unexpected exception does NOT fail the
    job outright: ``redelivery.handle_worker_failure`` records the
    attempt and either schedules a delayed retry (RETRY_QUEUED) or,
    after the last attempt, dead-letters the job — and the worker
    keeps going."""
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
        outcome = redelivery.handle_worker_failure(job_id, exc, client=client)
        logger.info("worker: job %s failure handled -> %s", job_id, outcome)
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


def _cmd_list_dead() -> int:
    """List dead-lettered jobs (newest first). Exit 0."""
    rows = redelivery.list_dead_letters()
    if not rows:
        print("no dead-lettered jobs")
        return 0
    for row in rows:
        error = (row.last_error or "")[:120]
        print(f"{row.job_id}  {row.state.value}  attempts={row.attempts}  "
              f"failed_at={row.failed_at}  {error}")
    return 0


def _cmd_requeue(job_id_text: str) -> int:
    """Manually requeue one dead-lettered job. Exit 0 on success, 1
    when the job cannot be requeued, 2 for a malformed job id."""
    try:
        job_id = uuid.UUID(job_id_text)
    except ValueError:
        print(f"worker: not a valid job id: {job_id_text}", file=sys.stderr)
        return 2
    try:
        job = redelivery.requeue_dead_letter(job_id)
    except Exception as exc:  # noqa: BLE001 - CLI reports and exits non-zero
        print(f"worker: cannot requeue {job_id}: {exc}", file=sys.stderr)
        return 1
    print(f"worker: job {job.id} requeued (status {job.status.value})")
    return 0


def _cmd_reconcile(*, stale_minutes: int | None, apply: bool) -> int:
    """Report RUNNING jobs orphaned by a dead worker. Without
    ``--apply`` this only lists what would happen; with ``--apply``
    each stale job is retried (backoff) or dead-lettered, exactly
    like a worker failure. Exit 0."""
    client = job_queue.get_redis_client()
    found = redelivery.reconcile_stale_running(
        older_than_minutes=stale_minutes, apply=apply, client=client
    )
    if not found:
        print("no stale RUNNING jobs")
        return 0
    for entry in found:
        print(f"{entry['job_id']}  attempts={entry['worker_attempts']}  "
              f"stale={entry['minutes_stale']} min  -> {entry['outcome']}")
    if not apply:
        print("(dry run — pass --apply to handle these jobs)")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("list-dead", help="list dead-lettered jobs")
    requeue_parser = sub.add_parser(
        "requeue", help="manually requeue one dead-lettered job")
    requeue_parser.add_argument("job_id", help="job id to requeue")
    reconcile_parser = sub.add_parser(
        "reconcile",
        help="report RUNNING jobs orphaned by a dead worker "
             "(--apply to handle them)")
    reconcile_parser.add_argument(
        "--stale-minutes", type=int, default=None,
        help="stale threshold in minutes "
             f"(default {settings.worker_stale_running_minutes})")
    reconcile_parser.add_argument(
        "--apply", action="store_true",
        help="actually retry/dead-letter the stale jobs (default: dry run)")
    parser.add_argument("--once", action="store_true",
                        help="process a single queued job, then exit")
    parser.add_argument("--timeout", type=int, default=5,
                        help="BLPOP poll timeout in seconds (default 5)")
    args = parser.parse_args(argv)
    # P5: structured JSON logs on stderr (same format as the API).
    configure_json_logging()
    if args.command == "list-dead":
        return _cmd_list_dead()
    if args.command == "requeue":
        return _cmd_requeue(args.job_id)
    if args.command == "reconcile":
        return _cmd_reconcile(stale_minutes=args.stale_minutes, apply=args.apply)
    try:
        client = connect_or_raise()
    except RuntimeError as exc:
        print(f"worker: {exc}", file=sys.stderr)
        return 2
    signal.signal(signal.SIGINT, _request_stop)
    signal.signal(signal.SIGTERM, _request_stop)
    logger.info("worker: listening on queue=%s", settings.redis_queue_key)
    redelivery.reconcile_retries(client=client)
    while not _STOP:
        # Promote due retries before every poll: a retry whose
        # eligibility time arrived while BLPOP was blocking must not
        # wait for the next queue event.
        job_queue.promote_due_retries(client)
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
