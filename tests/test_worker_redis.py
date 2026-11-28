"""Item A — Redis worker for batch/generate jobs.

Covers the enqueue -> worker-process -> job-status flow with a
``fakeredis`` client (no live Redis needed), pause/resume/cancel
consistency across the queue, ``stop_after`` pausing inside the
worker, and the in-process fallback when Redis is not configured or
unreachable. The pre-existing Fase 3 batch tests still cover the
synchronous path end to end; these tests cover the queue layer on
top of it.
"""

from __future__ import annotations

import uuid

import fakeredis
import pytest
from sqlalchemy import select

from app.core.config import settings
from app.domain.enums import DocumentStatus, ProjectState
from app.models.document import DocumentRevision
from app.models.project import Project
from app.services import job_queue
from app.worker import main as worker_main
from app.worker import process_next
from tests.conftest import TestSessionLocal
from tests.test_phase3_generation import _setup_approved


@pytest.fixture()
def fake_redis():
    client = fakeredis.FakeRedis(decode_responses=True)
    job_queue.set_test_client(client)
    try:
        yield client
    finally:
        job_queue.clear_test_client()


def _batch(client, headers, plan, payload=None):
    resp = client.post(f"/api/v1/document-plans/{plan['id']}/generate-batch",
                       json=payload or {}, headers=headers)
    assert resp.status_code == 201, resp.text
    return resp.json()


def _get_job(client, headers, job_id):
    resp = client.get(f"/api/v1/jobs/{job_id}", headers=headers)
    assert resp.status_code == 200, resp.text
    return resp.json()


def _revisions_for_job(job_id):
    with TestSessionLocal() as db:
        return list(db.execute(select(DocumentRevision).where(
            DocumentRevision.generation_job_id == uuid.UUID(job_id)
        )).scalars().all())


def test_batch_enqueues_and_worker_processes_to_succeeded(client, fake_redis):
    headers, project, plan = _setup_approved(client)
    job = _batch(client, headers, plan)
    assert job["status"] == "QUEUED"
    assert len(job["items"]) == 3
    assert all(i["status"] == "PENDING" for i in job["items"])
    assert job_queue.queue_depth() == 1
    # No revision exists yet: the job has not run.
    assert _revisions_for_job(job["id"]) == []
    # Ops status sees the Redis queue while the test client is injected.
    ops = client.get("/api/v1/ops/status", headers=headers).json()
    assert ops["queue_mode"] == "redis"
    assert ops["redis_queue_depth"] == 1

    assert process_next(fake_redis, timeout=1) is True
    assert job_queue.queue_depth() == 0

    got = _get_job(client, headers, job["id"])
    assert got["status"] == "SUCCEEDED"
    assert all(i["status"] == "SUCCEEDED" for i in got["items"])
    assert all(i["revision_id"] for i in got["items"])
    # Every generated revision is DRAFT (never auto-approved).
    revisions = _revisions_for_job(job["id"])
    assert len(revisions) == 3
    assert all(r.status == DocumentStatus.DRAFT for r in revisions)
    # Project state is restored after the run.
    with TestSessionLocal() as db:
        assert db.get(Project, uuid.UUID(project["id"])).state == ProjectState.PLAN_APPROVED


def test_pause_queued_job_worker_skips_then_resume_completes(client, fake_redis):
    headers, _project, plan = _setup_approved(client)
    job = _batch(client, headers, plan)
    paused = client.post(f"/api/v1/jobs/{job['id']}/pause", json={}, headers=headers)
    assert paused.status_code == 200, paused.text
    assert paused.json()["status"] == "PAUSED"

    # The worker dequeues the stale payload but must NOT run a paused job.
    assert process_next(fake_redis, timeout=1) is True
    got = _get_job(client, headers, job["id"])
    assert got["status"] == "PAUSED"
    assert all(i["status"] == "PENDING" for i in got["items"])
    assert _revisions_for_job(job["id"]) == []

    resumed = client.post(f"/api/v1/jobs/{job['id']}/resume", json={}, headers=headers)
    assert resumed.status_code == 200, resumed.text
    assert resumed.json()["status"] == "QUEUED"  # re-enqueued, not run inline
    assert job_queue.queue_depth() == 1
    assert process_next(fake_redis, timeout=1) is True
    got = _get_job(client, headers, job["id"])
    assert got["status"] == "SUCCEEDED"
    assert all(i["status"] == "SUCCEEDED" for i in got["items"])


def test_cancel_queued_job_worker_skips(client, fake_redis):
    headers, _project, plan = _setup_approved(client)
    job = _batch(client, headers, plan)
    cancelled = client.post(f"/api/v1/jobs/{job['id']}/cancel", json={}, headers=headers)
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["status"] == "CANCELLED"

    assert process_next(fake_redis, timeout=1) is True
    got = _get_job(client, headers, job["id"])
    assert got["status"] == "CANCELLED"
    assert _revisions_for_job(job["id"]) == []
    # A cancelled job cannot be resumed.
    assert client.post(f"/api/v1/jobs/{job['id']}/resume", json={}, headers=headers).status_code == 409


def test_stop_after_pauses_in_worker_and_resume_does_not_repeat_successes(client, fake_redis):
    headers, _project, plan = _setup_approved(client)
    job = _batch(client, headers, plan, payload={"stop_after": 1})
    assert job["status"] == "QUEUED"
    assert process_next(fake_redis, timeout=1) is True
    got = _get_job(client, headers, job["id"])
    assert got["status"] == "PAUSED"
    succeeded = [i for i in got["items"] if i["status"] == "SUCCEEDED"]
    assert len(succeeded) == 1
    first_revision_id = succeeded[0]["revision_id"]

    resumed = client.post(f"/api/v1/jobs/{job['id']}/resume", json={}, headers=headers)
    assert resumed.status_code == 200, resumed.text
    assert resumed.json()["status"] == "QUEUED"
    assert process_next(fake_redis, timeout=1) is True
    got = _get_job(client, headers, job["id"])
    assert got["status"] == "SUCCEEDED"
    assert all(i["status"] == "SUCCEEDED" for i in got["items"])
    # The first document was NOT regenerated on resume.
    first = next(i for i in got["items"] if i["node_id"] == succeeded[0]["node_id"])
    assert first["revision_id"] == first_revision_id
    assert len(_revisions_for_job(job["id"])) == 3


def test_fallback_in_process_when_redis_unavailable(client, monkeypatch):
    # No REDIS_URL in the test environment and no injected client.
    assert settings.redis_url is None
    assert job_queue.queue_available() is False
    assert job_queue.enqueue_job(uuid.uuid4()) is False
    assert job_queue.queue_depth() is None

    headers, _project, plan = _setup_approved(client)
    job = _batch(client, headers, plan)
    # Falls back to the synchronous run: already SUCCEEDED on return.
    assert job["status"] == "SUCCEEDED"
    assert all(i["status"] == "SUCCEEDED" for i in job["items"])
    ops = client.get("/api/v1/ops/status", headers=headers).json()
    assert ops["queue_mode"] == "in-process"
    assert ops["redis_queue_depth"] is None

    # A configured-but-dead Redis URL also falls back (never raises).
    monkeypatch.setattr(settings, "redis_url", "redis://127.0.0.1:6399/0")
    assert job_queue.queue_available() is False
    job2 = _batch(client, headers, plan)
    assert job2["status"] == "SUCCEEDED"
    assert all(i["status"] == "SUCCEEDED" for i in job2["items"])


def test_worker_skips_unknown_job_and_malformed_payload(client, fake_redis):
    assert job_queue.enqueue_job(uuid.uuid4()) is True
    assert job_queue.queue_depth() == 1
    # Unknown job id: dequeued, logged, skipped — no crash.
    assert process_next(fake_redis, timeout=1) is True
    assert job_queue.queue_depth() == 0

    fake_redis.lpush(settings.redis_queue_key, "not-json")
    assert job_queue.queue_depth() == 1
    # Malformed payload: consumed and skipped, reported as no job.
    assert process_next(fake_redis, timeout=1) is False
    assert job_queue.queue_depth() == 0


def test_worker_main_refuses_without_reachable_redis(monkeypatch):
    assert settings.redis_url is None
    assert worker_main(["--once"]) == 2
    monkeypatch.setattr(settings, "redis_url", "redis://127.0.0.1:6399/0")
    assert worker_main(["--once"]) == 2
