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

Multi-worker (R1.1): run several worker processes, or one process
with ``--concurrency N`` (``WORKER_CONCURRENCY``), and jobs are
still never double-run: a worker claims its job atomically in
PostgreSQL (``generation_service.claim_job_for_worker`` — one
``UPDATE ... WHERE status IN (QUEUED, RETRY_QUEUED) RETURNING``),
so two workers racing for the same job id get exactly one row back.
Queues are per-project (``{queue_key}:{project_id}``) and the worker
pops them round-robin with ``BLMPOP``, so no project starves
another. SIGINT/SIGTERM stop the loop cleanly after the in-flight
jobs finish.

Watchdog (R1.6): the long-running worker also runs a
``WatchdogLoop`` in a daemon thread — every
``WORKER_WATCHDOG_INTERVAL_SECONDS`` (default 60s) it sweeps for
RUNNING jobs untouched longer than
``worker_stale_running_minutes`` (default 15 min) and reconciles
them exactly like a worker failure (retry with backoff, or
dead-letter when attempts are exhausted), and promotes due
retries. The staleness threshold is the guard: a legitimately
long-running batch is never double-run — its job row is touched
every checkpoint, so it is never stale. The loop never raises: a
failed sweep is logged and reported in the loop history. The
manual ``python -m app.worker reconcile`` command does the same
sweep on demand (dry-run by default).
"""

from __future__ import annotations

import argparse
import concurrent.futures
import logging
import os
import signal
import sys
import tempfile
import threading
import time
import uuid

from app.core.config import settings
from app.core.logging import configure_json_logging
from app.infra.db.session import SessionLocal
from app.models.job import GenerationJob
from app.services import generation_service, job_queue, redelivery
from app.services.watchdog_service import WatchdogLoop

logger = logging.getLogger("gde.worker")


# --- Worker heartbeat (R3.1, Fase 5) -------------------------------------
# The Compose worker healthcheck needs a liveness signal the HTTP
# /health endpoint cannot give: the worker container runs no HTTP
# server, so the image HEALTHCHECK (curl /health) could never pass
# there. Instead the long-running worker writes its liveness to a
# file every few seconds from a daemon thread, and the healthcheck
# reads that file. The writer thread is independent of the job
# slots: a slot blocked inside a long generation must not make the
# process look dead.


def heartbeat_path() -> str:
    """Path of the worker liveness file."""
    configured = (settings.worker_heartbeat_file or "").strip()
    if configured:
        return configured
    return os.path.join(tempfile.gettempdir(), "gde-worker.heartbeat")


def write_heartbeat(path: str | None = None) -> str:
    """Write the current epoch seconds to the heartbeat file.

    Best-effort: a failure is logged at debug and never raises — a
    liveness probe must not kill the worker it watches. Returns the
    path written (or attempted)."""
    target = path or heartbeat_path()
    try:
        with open(target, "w", encoding="utf-8") as fh:
            fh.write(f"{time.time():.3f}\n")
    except OSError as exc:
        logger.debug("worker: heartbeat write failed (%s): %s", target, exc)
    return target


def heartbeat_is_fresh(path: str | None = None, *,
                       max_age_seconds: float | None = None) -> bool:
    """True when the heartbeat file exists and is younger than
    ``max_age_seconds`` (default
    ``settings.worker_heartbeat_max_age_seconds``). Used by the
    Compose worker healthcheck (``python -c`` imports this module
    and calls it — a broken import already means the worker cannot
    run, so failing the healthcheck then is correct)."""
    target = path or heartbeat_path()
    limit = (settings.worker_heartbeat_max_age_seconds
             if max_age_seconds is None else max_age_seconds)
    try:
        return (time.time() - os.path.getmtime(target)) < limit
    except OSError:
        return False


def start_heartbeat_thread(stop_event: threading.Event, *,
                           interval_seconds: float | None = None
                           ) -> threading.Thread:
    """Start a daemon thread writing the heartbeat every
    ``interval_seconds`` (default
    ``settings.worker_heartbeat_interval_seconds``) until
    ``stop_event`` is set. The caller owns ``stop_event`` (``main``
    passes its SIGINT/SIGTERM event); the thread is a daemon, so it
    never blocks process exit."""
    interval = (settings.worker_heartbeat_interval_seconds
                if interval_seconds is None else interval_seconds)

    def _loop() -> None:
        while not stop_event.is_set():
            write_heartbeat()
            stop_event.wait(interval)

    thread = threading.Thread(target=_loop, name="gde-worker-heartbeat",
                              daemon=True)
    thread.start()
    logger.info("worker: heartbeat thread started (interval=%.1fs, file=%s)",
                interval, heartbeat_path())
    return thread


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


def _resolve_project(job_id) -> uuid.UUID | None:
    """Project id for a job id — used only to route legacy retry
    members (bare job ids, from before R1.1) at promotion time.
    Never raises: None means "cannot route", and the caller leaves
    the member for the next startup reconcile."""
    try:
        job_uuid = job_id if isinstance(job_id, uuid.UUID) else uuid.UUID(str(job_id))
    except (ValueError, TypeError):
        return None
    try:
        with SessionLocal() as db:
            job = db.get(GenerationJob, job_uuid)
            return job.project_id if job is not None else None
    except Exception:
        logger.exception("could not resolve project for job %s", job_id)
        return None


def _resolve_job_priority(job_id):
    """Queue tier for a job id (R1.2) — used at retry promotion so a
    retried job keeps its original tier instead of dropping to the
    default. Delegates to the one canonical resolver in redelivery
    (the watchdog sweep uses the same one)."""
    return redelivery.resolve_job_priority(job_id)


def start_watchdog_loop(
    *, client=None, interval_seconds: float | None = None,
) -> WatchdogLoop:
    """Start the R1.6 watchdog loop in a daemon thread and return it.

    The loop sweeps for stale RUNNING jobs (worker died mid-run)
    every ``interval_seconds`` (default
    ``WORKER_WATCHDOG_INTERVAL_SECONDS``) and reconciles them like
    a worker failure. The caller stops the loop (``loop.stop()``)
    when the worker shuts down. A sweep never raises — a failure is
    logged and recorded in the loop's history.
    """
    loop = WatchdogLoop(
        interval_seconds=(
            settings.worker_watchdog_interval_seconds
            if interval_seconds is None else interval_seconds
        ),
        client=client,
    )
    loop.start()
    logger.info(
        "worker: watchdog loop started (interval=%.1fs, stale threshold=%d min)",
        loop.interval_seconds, settings.worker_stale_running_minutes)
    return loop


def _slot_loop(client, *, timeout: int, stop_event: threading.Event) -> int:
    """One worker slot: promote due retries, then process jobs until
    the stop event is set. Returns 0 on a clean stop, 1 when the
    Redis client breaks (fatal — the supervisor should restart the
    process). A slot never dies on one bad job: ``process_next``
    handles worker failures through redelivery and keeps going."""
    while not stop_event.is_set():
        try:
            # Promote due retries before every poll: a retry whose
            # eligibility time arrived while BLMPOP was blocking must
            # not wait for the next queue event.
            job_queue.promote_due_retries(client, resolve_project=_resolve_project, resolve_priority=_resolve_job_priority)
            process_next(client, timeout=timeout)
        except Exception:  # noqa: BLE001 - a broken Redis client is fatal; exit for the supervisor
            logger.exception("worker: Redis client failed; exiting")
            return 1
    return 0


def run_worker(client, *, timeout: int = 5, concurrency: int = 1,
               stop_event: threading.Event | None = None) -> int:
    """Run ``concurrency`` worker slots until ``stop_event`` is set
    (a fresh event is created when none is given, so the call then
    runs until a slot dies — pass an event to stop it). Returns 0
    when every slot stopped cleanly, 1 when a slot died on a broken
    Redis client (the rest are stopped and the in-flight jobs are
    allowed to finish first). With ``concurrency=1`` this is exactly
    the historical single-job loop."""
    concurrency = max(1, int(concurrency))
    stop = stop_event or threading.Event()
    with concurrent.futures.ThreadPoolExecutor(
            max_workers=concurrency, thread_name_prefix="gde-worker") as pool:
        slots = [pool.submit(_slot_loop, client, timeout=timeout, stop_event=stop)
                 for _ in range(concurrency)]
        while not stop.is_set():
            done, _ = concurrent.futures.wait(
                slots, timeout=0.2,
                return_when=concurrent.futures.FIRST_COMPLETED)
            if done:
                # A slot died on a broken Redis client: stop the rest.
                stop.set()
                results = [f.result() for f in done]
                return 1 if any(r != 0 for r in results) else 0
    return 0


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
    parser.add_argument("--concurrency", type=int, default=None,
                        help="jobs to run at once in this process "
                             f"(default WORKER_CONCURRENCY={settings.worker_concurrency})")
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
    concurrency = max(1, args.concurrency if args.concurrency is not None
                      else settings.worker_concurrency)
    stop_event = threading.Event()

    def _request_stop(*_args) -> None:
        stop_event.set()

    signal.signal(signal.SIGINT, _request_stop)
    signal.signal(signal.SIGTERM, _request_stop)
    logger.info("worker: listening on queue=%s concurrency=%d",
                settings.redis_queue_key, concurrency)
    redelivery.reconcile_retries(client=client)
    if args.once:
        job_queue.promote_due_retries(client, resolve_project=_resolve_project, resolve_priority=_resolve_job_priority)
        try:
            process_next(client, timeout=args.timeout)
        except Exception:  # noqa: BLE001 - a broken Redis client is fatal; exit for the supervisor
            logger.exception("worker: Redis client failed; exiting")
            return 1
        return 0
    # R1.6: the watchdog loop runs beside the job slots (not in
    # --once mode, which exits after one job). It is stopped in the
    # finally below so a clean shutdown never leaves it sweeping.
    watchdog = start_watchdog_loop(client=client)
    # R3.1 (Fase 5): the heartbeat thread writes the liveness file
    # the Compose worker healthcheck reads. It shares the main
    # stop event: SIGINT/SIGTERM stops the heartbeat together with
    # the slots (the process is exiting then anyway), and the thread
    # is a daemon, so it never blocks exit.
    start_heartbeat_thread(stop_event)
    try:
        rc = run_worker(client, timeout=args.timeout, concurrency=concurrency,
                        stop_event=stop_event)
    finally:
        watchdog.stop()
        logger.info("worker: watchdog loop stopped")
    logger.info("worker: stopping")
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
