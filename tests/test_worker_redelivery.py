"""Worker redelivery + dead-letter queue.

Covers the worker-level complement to the provider-call retry:
a batch job whose worker run raises an unexpected exception is
retried with backoff (max ``worker_max_attempts`` deliveries) and,
after the last attempt, lands in the dead-letter table with no
automatic retry; only a manual requeue brings it back. Uses a
``fakeredis`` client (no live Redis needed) and the ``gde_test``
database, following the ``test_worker_redis.py`` pattern. The fault
is injected below the delivery counter by patching
``generation_service._run_batch_items`` — ``run_batch_job`` itself
still counts each delivery, exactly like the real worker path.
"""

from __future__ import annotations

import time
import uuid

import fakeredis
import pytest
from sqlalchemy import select, text

from app.core.config import settings
from app.domain.enums import DeadLetterState, DocumentStatus, GenerationJobStatus
from app.domain.errors import NotFoundError
from app.models.dead_letter import DeadLetterJob
from app.models.job import GenerationJob
from app.services import generation_service, job_queue, redelivery
from app.worker import main as worker_main
from app.worker import process_next
from tests.conftest import TestSessionLocal
from tests.test_phase3_generation import _setup_approved
from tests.test_worker_redis import _batch, _get_job, _revisions_for_job


@pytest.fixture()
def fake_redis():
    client = fakeredis.FakeRedis(decode_responses=True)
    job_queue.set_test_client(client)
    try:
        yield client
    finally:
        job_queue.clear_test_client()


@pytest.fixture()
def zero_backoff(monkeypatch):
    """Immediate retries (no waiting for the 5/15/45s backoff)."""
    monkeypatch.setattr(settings, "worker_backoff_seconds", "0,0,0")


def _job_row(job_id):
    with TestSessionLocal() as db:
        return db.get(GenerationJob, uuid.UUID(job_id))


def _dead_rows():
    with TestSessionLocal() as db:
        return list(db.execute(select(DeadLetterJob)).scalars().all())


def _flaky_run_batch_items(failures: int):
    """Patch target: raise RuntimeError ``failures`` times, then run
    the real batch items. Returns the monkeypatch target pair."""
    original = generation_service._run_batch_items
    calls = {"n": 0}

    def flaky(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] <= failures:
            raise RuntimeError("boom: simulated worker crash")
        return original(*args, **kwargs)

    return flaky, calls


def test_fail_twice_then_succeeds_on_third_attempt(client, fake_redis, zero_backoff, monkeypatch):
    headers, _project, plan = _setup_approved(client)
    job = _batch(client, headers, plan)
    assert job["status"] == "QUEUED"
    flaky, calls = _flaky_run_batch_items(2)
    monkeypatch.setattr(generation_service, "_run_batch_items", flaky)

    assert process_next(fake_redis, timeout=1) is True
    row = _job_row(job["id"])
    assert row.status == GenerationJobStatus.RETRY_QUEUED
    assert row.worker_attempts == 1
    assert row.error_code == "worker_error"
    assert "boom" in (row.error_message or "")
    assert row.next_retry_at is not None
    assert job_queue.retry_depth(fake_redis) == 1
    assert job_queue.queue_depth() == 0
    assert _dead_rows() == []

    assert job_queue.promote_due_retries(fake_redis) == 1
    assert job_queue.queue_depth() == 1

    assert process_next(fake_redis, timeout=1) is True
    row = _job_row(job["id"])
    assert row.status == GenerationJobStatus.RETRY_QUEUED
    assert row.worker_attempts == 2

    assert job_queue.promote_due_retries(fake_redis) == 1
    assert process_next(fake_redis, timeout=1) is True
    got = _get_job(client, headers, job["id"])
    assert got["status"] == "SUCCEEDED"
    row = _job_row(job["id"])
    assert row.worker_attempts == 3  # three deliveries started
    assert calls["n"] == 3
    assert _dead_rows() == []
    revisions = _revisions_for_job(job["id"])
    assert len(revisions) == 3
    assert all(r.status == DocumentStatus.DRAFT for r in revisions)


def test_always_failing_job_dead_letters_after_three_attempts(
    client, fake_redis, zero_backoff, monkeypatch
):
    headers, _project, plan = _setup_approved(client)
    job = _batch(client, headers, plan)
    flaky, _calls = _flaky_run_batch_items(99)
    monkeypatch.setattr(generation_service, "_run_batch_items", flaky)

    for attempt in (1, 2):
        assert process_next(fake_redis, timeout=1) is True
        row = _job_row(job["id"])
        assert row.status == GenerationJobStatus.RETRY_QUEUED
        assert row.worker_attempts == attempt
        assert job_queue.promote_due_retries(fake_redis) == 1

    assert process_next(fake_redis, timeout=1) is True
    row = _job_row(job["id"])
    assert row.status == GenerationJobStatus.FAILED
    assert row.worker_attempts == 3
    assert row.error_code == "worker_attempts_exhausted"
    assert job_queue.retry_depth(fake_redis) == 0
    assert job_queue.queue_depth() == 0

    dead = _dead_rows()
    assert len(dead) == 1
    assert dead[0].state == DeadLetterState.DEAD
    assert dead[0].job_id == uuid.UUID(job["id"])
    assert dead[0].attempts == 3
    assert "boom" in (dead[0].last_error or "")
    assert dead[0].payload["node_ids"] == [i["node_id"] for i in job["items"]]
    assert dead[0].payload["engine"] == "TEMPLATE"

    # No automatic retry from dead-letter: nothing is ever promoted
    # or processed again, and the normal resume path refuses it.
    assert job_queue.promote_due_retries(fake_redis) == 0
    assert process_next(fake_redis, timeout=1) is False
    assert len(_dead_rows()) == 1
    assert client.post(f"/api/v1/jobs/{job['id']}/resume", json={}, headers=headers).status_code == 409


def test_manual_requeue_from_dead_letter_runs_to_completion(
    client, fake_redis, zero_backoff, monkeypatch
):
    headers, _project, plan = _setup_approved(client)
    job = _batch(client, headers, plan)
    flaky, _calls = _flaky_run_batch_items(3)
    monkeypatch.setattr(generation_service, "_run_batch_items", flaky)
    for _ in range(2):
        assert process_next(fake_redis, timeout=1) is True
        assert job_queue.promote_due_retries(fake_redis) == 1
    assert process_next(fake_redis, timeout=1) is True
    assert _job_row(job["id"]).status == GenerationJobStatus.FAILED
    assert len(_dead_rows()) == 1

    requeued = redelivery.requeue_dead_letter(uuid.UUID(job["id"]), client=fake_redis)
    assert requeued.status == GenerationJobStatus.QUEUED
    assert requeued.worker_attempts == 0
    assert requeued.next_retry_at is None
    assert requeued.error_code is None
    dead = _dead_rows()
    assert len(dead) == 1
    assert dead[0].state == DeadLetterState.REQUEUED
    assert dead[0].requeued_at is not None
    assert job_queue.queue_depth() == 1

    # A second requeue is refused: the row is no longer DEAD.
    with pytest.raises(NotFoundError):
        redelivery.requeue_dead_letter(uuid.UUID(job["id"]), client=fake_redis)

    # The requeued delivery (4th call) runs the real items.
    assert process_next(fake_redis, timeout=1) is True
    got = _get_job(client, headers, job["id"])
    assert got["status"] == "SUCCEEDED"
    assert all(i["status"] == "SUCCEEDED" for i in got["items"])
    assert len(_revisions_for_job(job["id"])) == 3


def test_retry_backoff_schedule_uses_configured_delays(
    client, fake_redis, monkeypatch
):
    monkeypatch.setattr(settings, "worker_backoff_seconds", "5,15,45")
    headers, project, plan = _setup_approved(client)
    job = _batch(client, headers, plan)
    flaky, _calls = _flaky_run_batch_items(1)
    monkeypatch.setattr(generation_service, "_run_batch_items", flaky)

    assert process_next(fake_redis, timeout=1) is True
    row = _job_row(job["id"])
    assert row.status == GenerationJobStatus.RETRY_QUEUED
    # Retry members carry the project (R1.1): "<project_id>:<job_id>".
    score = fake_redis.zscore(
        settings.redis_retry_key, f"{project['id']}:{job['id']}")
    assert score is not None
    # First failure waits ~5s (the first backoff entry).
    assert 4.0 <= score - time.time() <= 6.0
    # Not due yet: promotion moves nothing.
    assert job_queue.promote_due_retries(fake_redis) == 0
    assert job_queue.queue_depth() == 0

    assert redelivery.retry_delay_seconds(1) == 5.0
    assert redelivery.retry_delay_seconds(2) == 15.0
    assert redelivery.retry_delay_seconds(3) == 45.0
    assert redelivery.retry_delay_seconds(9) == 45.0  # clamped to last entry


def test_startup_reconcile_restores_retry_after_redis_loss(
    client, fake_redis, zero_backoff, monkeypatch
):
    headers, _project, plan = _setup_approved(client)
    job = _batch(client, headers, plan)
    flaky, _calls = _flaky_run_batch_items(1)
    monkeypatch.setattr(generation_service, "_run_batch_items", flaky)
    assert process_next(fake_redis, timeout=1) is True
    assert _job_row(job["id"]).status == GenerationJobStatus.RETRY_QUEUED
    assert job_queue.retry_depth(fake_redis) == 1

    fake_redis.delete(settings.redis_retry_key)  # simulate Redis loss/restart
    assert job_queue.retry_depth(fake_redis) == 0

    assert redelivery.reconcile_retries(client=fake_redis) == 1
    assert job_queue.retry_depth(fake_redis) == 1
    assert job_queue.promote_due_retries(fake_redis) == 1
    assert process_next(fake_redis, timeout=1) is True
    assert _get_job(client, headers, job["id"])["status"] == "SUCCEEDED"


def test_reconcile_stale_running_dry_run_then_apply(
    client, fake_redis, zero_backoff, monkeypatch
):
    headers, _project, plan = _setup_approved(client)
    job = _batch(client, headers, plan)
    # Simulate a worker that died mid-run: RUNNING, untouched for an hour.
    with TestSessionLocal() as db:
        row = db.get(GenerationJob, uuid.UUID(job["id"]))
        row.status = GenerationJobStatus.RUNNING
        row.worker_attempts = 1
        db.commit()
        db.execute(
            text("UPDATE generation_jobs SET updated_at = now() - interval '1 hour' "
                 "WHERE id = :id"),
            {"id": row.id},
        )
        db.commit()

    found = redelivery.reconcile_stale_running(apply=False)
    assert len(found) == 1
    assert found[0]["job_id"] == job["id"]
    assert found[0]["outcome"] == "would_retry"
    # Dry run changes nothing.
    assert _job_row(job["id"]).status == GenerationJobStatus.RUNNING

    found = redelivery.reconcile_stale_running(apply=True, client=fake_redis)
    assert found[0]["outcome"] == "retry"
    row = _job_row(job["id"])
    assert row.status == GenerationJobStatus.RETRY_QUEUED
    assert row.worker_attempts == 1  # the dead delivery was already counted
    assert job_queue.retry_depth(fake_redis) == 1


def test_worker_cli_list_dead_requeue_reconcile(
    client, fake_redis, zero_backoff, monkeypatch
):
    headers, _project, plan = _setup_approved(client)
    job = _batch(client, headers, plan)
    flaky, _calls = _flaky_run_batch_items(99)
    monkeypatch.setattr(generation_service, "_run_batch_items", flaky)
    for _ in range(2):
        assert process_next(fake_redis, timeout=1) is True
        assert job_queue.promote_due_retries(fake_redis) == 1
    assert process_next(fake_redis, timeout=1) is True
    assert len(_dead_rows()) == 1

    assert worker_main(["list-dead"]) == 0
    assert worker_main(["requeue", "not-a-uuid"]) == 2
    assert worker_main(["requeue", str(uuid.uuid4())]) == 1
    assert worker_main(["requeue", job["id"]]) == 0
    assert _job_row(job["id"]).status == GenerationJobStatus.QUEUED
    assert worker_main(["requeue", job["id"]]) == 1  # already requeued
    assert worker_main(["reconcile"]) == 0  # dry run, nothing stale
