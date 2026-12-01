"""R1.1 — multi-worker: atomic Postgres claiming, per-project
fairness, and in-process concurrency.

Covers the claim (one ``UPDATE ... RETURNING`` decides who runs a
job), the round-robin over per-project queues, the project-aware
retry routing, the legacy single-queue drain, and two jobs actually
running at once under ``--concurrency 2``. Everything here runs on
``fakeredis`` + the test Postgres database (no live Redis needed);
the two-real-processes race is the manual live smoke recorded in
the IMPLEMENTATION_REPORT addendum (CI has no Redis service).
"""

from __future__ import annotations

import json
import threading
import time
import types
import uuid

import fakeredis
import pytest

from app.core.config import settings
from app.domain.enums import GenerationJobStatus, JobPriority
from app.models.job import GenerationJob
from app.services import generation_service, job_queue
from app.worker import process_next, run_worker
from tests.conftest import TestSessionLocal
from tests.test_phase3_generation import _setup_approved
from tests.test_worker_redis import (
    _batch,
    _get_job,
    _revisions_for_job,
)


@pytest.fixture()
def fake_redis():
    client = fakeredis.FakeRedis(decode_responses=True)
    job_queue.set_test_client(client)
    try:
        yield client
    finally:
        job_queue.clear_test_client()


def _row(job_id):
    with TestSessionLocal() as db:
        job = db.get(GenerationJob, uuid.UUID(job_id))
        return (job.status, job.worker_attempts, job.next_retry_at,
                job.started_at)


def test_atomic_claim_duplicate_payload_runs_once(client, fake_redis):
    """The same job id enqueued twice runs exactly once: the second
    dequeue loses the claim and leaves the job untouched."""
    headers, project, plan = _setup_approved(client)
    job = _batch(client, headers, plan)
    assert job_queue.enqueue_job(uuid.UUID(job["id"]), uuid.UUID(project["id"]))
    assert job_queue.queue_depth() == 2

    assert process_next(fake_redis, timeout=1) is True
    assert _get_job(client, headers, job["id"])["status"] == "SUCCEEDED"
    assert process_next(fake_redis, timeout=1) is True
    assert job_queue.queue_depth() == 0

    got = _get_job(client, headers, job["id"])
    assert got["status"] == "SUCCEEDED"
    status, attempts, _next_retry, started_at = _row(job["id"])
    assert status == GenerationJobStatus.SUCCEEDED
    assert attempts == 1  # one delivery, not two
    assert started_at is not None
    assert len(_revisions_for_job(job["id"])) == 3  # no duplicate run


def test_claim_direct_two_sessions_and_refusals(client, fake_redis):
    """The claim itself: first session wins, second gets None; a
    RETRY_QUEUED job claims fine (and clears next_retry_at); a
    PAUSED job is never claimable."""
    headers, project, plan = _setup_approved(client)
    job = _batch(client, headers, plan)
    job_id = uuid.UUID(job["id"])

    with TestSessionLocal() as db:
        claimed = generation_service.claim_job_for_worker(db, job_id=job_id)
        assert claimed is not None
        assert claimed.status == GenerationJobStatus.RUNNING
        assert claimed.worker_attempts == 1
        assert claimed.started_at is not None
    with TestSessionLocal() as db:
        assert generation_service.claim_job_for_worker(db, job_id=job_id) is None
    status, attempts, _nr, _st = _row(job["id"])
    assert status == GenerationJobStatus.RUNNING and attempts == 1

    # RETRY_QUEUED claims: reset the row by hand, then claim again.
    with TestSessionLocal() as db:
        row = db.get(GenerationJob, job_id)
        row.status = GenerationJobStatus.RETRY_QUEUED
        from datetime import datetime, timezone
        row.next_retry_at = datetime.now(timezone.utc)
        row.worker_attempts = 1
        db.commit()
    with TestSessionLocal() as db:
        claimed = generation_service.claim_job_for_worker(db, job_id=job_id)
        assert claimed is not None
        assert claimed.worker_attempts == 2
        assert claimed.next_retry_at is None

    # PAUSED is never claimable, and the claim leaves it untouched.
    job2 = _batch(client, headers, plan)
    paused = client.post(f"/api/v1/jobs/{job2['id']}/pause", json={}, headers=headers)
    assert paused.status_code == 200, paused.text
    with TestSessionLocal() as db:
        assert generation_service.claim_job_for_worker(
            db, job_id=uuid.UUID(job2["id"])) is None
    assert _get_job(client, headers, job2["id"])["status"] == "PAUSED"


def test_fairness_round_robin_two_projects(client, fake_redis):
    """Three jobs from project A and one from project B: B's single
    job runs within the first two completions — it is not starved
    behind A's three. A-jobs still complete in their own order."""
    headers_a, project_a, plan_a = _setup_approved(client)
    headers_b, project_b, plan_b = _setup_approved(client)
    jobs_a = [_batch(client, headers_a, plan_a)["id"] for _ in range(3)]
    job_b = _batch(client, headers_b, plan_b)["id"]
    assert job_queue.queue_depth() == 4

    completed = []
    seen: set[str] = set()
    for _ in range(4):
        assert process_next(fake_redis, timeout=1) is True
        # Exactly one job completes per process_next call, so the
        # newly-SUCCEEDED job this round is the true processing order
        # (rebuilding the list in jobs_a+[job_b] order would hide it).
        for j in jobs_a + [job_b]:
            h = headers_a if j in jobs_a else headers_b
            if j not in seen and _get_job(client, h, j)["status"] == "SUCCEEDED":
                seen.add(j)
                completed.append(j)
    assert len(completed) == 4
    assert completed.index(job_b) <= 1  # B runs first or second, never last
    a_order = [j for j in completed if j in jobs_a]
    assert a_order == jobs_a  # A-jobs keep their own order


def test_retry_member_routes_to_project_queue(client, fake_redis):
    """Retry members carry the project: promotion lands the payload
    in that project's queue (not the legacy one). A legacy bare
    member is routed through the resolver; without one it is dropped
    (the row stays RETRY_QUEUED for the next startup reconcile)."""
    headers, project, plan = _setup_approved(client)
    job = _batch(client, headers, plan)
    job_id = uuid.UUID(job["id"])
    project_id = uuid.UUID(project["id"])
    # Drop the job's original enqueue so the retry is counted alone.
    # (BATCH jobs enqueue on the project's BATCH tier, R1.2.)
    assert fake_redis.rpop(
        job_queue.project_priority_queue_key(project_id, JobPriority.BATCH)
    ) is not None
    assert job_queue.queue_depth() == 0

    assert job_queue.schedule_retry(fake_redis, job_id, 0, project_id=project_id)
    assert job_queue.promote_due_retries(fake_redis) == 1
    assert fake_redis.llen(
        job_queue.project_priority_queue_key(project_id, JobPriority.BATCH)
    ) == 1
    assert fake_redis.llen(settings.redis_queue_key) == 0
    assert job_queue.queue_depth() == 1

    # Legacy bare member + resolver.
    job2 = _batch(client, headers, plan)
    assert fake_redis.rpop(
        job_queue.project_priority_queue_key(project_id, JobPriority.BATCH)
    ) is not None
    assert job_queue.schedule_retry(fake_redis, uuid.UUID(job2["id"]), 0)
    assert job_queue.promote_due_retries(
        fake_redis, resolve_project=lambda jid: project_id) == 1
    assert fake_redis.llen(
        job_queue.project_priority_queue_key(project_id, JobPriority.BATCH)
    ) == 2

    # Legacy bare member, no resolver: dropped, not promoted.
    job3 = _batch(client, headers, plan)
    assert fake_redis.rpop(
        job_queue.project_priority_queue_key(project_id, JobPriority.BATCH)
    ) is not None
    assert job_queue.schedule_retry(fake_redis, uuid.UUID(job3["id"]), 0)
    assert job_queue.promote_due_retries(fake_redis) == 0
    assert job_queue.retry_depth(fake_redis) == 0


def test_legacy_queue_still_drains(client, fake_redis):
    """A payload sitting in the pre-R1.1 single queue is still
    processed (rolling-deploy drain)."""
    headers, project, plan = _setup_approved(client)
    job = _batch(client, headers, plan)
    # Move the payload to the legacy key by hand: drop the project
    # queue entry (the BATCH tier, R1.2) and re-push it under the old key.
    assert job_queue.queue_depth() == 1
    payload = fake_redis.rpop(
        job_queue.project_priority_queue_key(project["id"], JobPriority.BATCH))
    assert payload is not None
    fake_redis.lpush(settings.redis_queue_key, payload)
    assert job_queue.queue_depth() == 1

    assert process_next(fake_redis, timeout=1) is True
    assert _get_job(client, headers, job["id"])["status"] == "SUCCEEDED"


def test_concurrency_two_jobs_run_together(client, fake_redis, monkeypatch):
    """With concurrency=2, two slow jobs overlap: the second starts
    before the first finishes. Proves the slots genuinely run in
    parallel (not just one after another)."""
    headers, project, plan = _setup_approved(client)
    job_a = _batch(client, headers, plan)
    job_b = _batch(client, headers, plan)
    assert job_queue.queue_depth() == 2

    started: list[tuple[str, float]] = []
    finished: list[tuple[str, float]] = []
    both_started = threading.Event()
    lock = threading.Lock()

    def slow_run(db, *, job_id):
        with lock:
            started.append((str(job_id), time.monotonic()))
            if len(started) == 2:
                both_started.set()
        time.sleep(0.5)
        with lock:
            finished.append((str(job_id), time.monotonic()))
        return types.SimpleNamespace(id=job_id, status=GenerationJobStatus.SUCCEEDED)

    monkeypatch.setattr(generation_service, "run_batch_job", slow_run)

    stop_event = threading.Event()
    worker_thread = threading.Thread(
        target=lambda: run_worker(fake_redis, timeout=1, concurrency=2,
                                  stop_event=stop_event),
        daemon=True)
    worker_thread.start()
    assert both_started.wait(timeout=10), "both jobs never started together"
    stop_event.set()
    worker_thread.join(timeout=10)
    assert not worker_thread.is_alive()

    assert {jid for jid, _ in started} == {job_a["id"], job_b["id"]}
    assert {jid for jid, _ in finished} == {job_a["id"], job_b["id"]}
    starts = dict(started)
    ends = dict(finished)
    # Overlap: the later start precedes the earlier finish.
    assert max(starts.values()) < min(ends.values())
