"""R1.6/R1.8 wiring: bulk_job_action MCP tool + worker watchdog loop.

Covers the wiring on top of the unit-tested services
(``tests/test_worker_r1_6_r1_8.py``) through the real in-memory
FastMCP session (same pattern as ``tests/test_mcp_m8_wiring.py``)
and the real watchdog path (``start_watchdog_loop`` + the real
``redelivery.reconcile_stale_running`` over fakeredis):

- bulk pause/resume/cancel across a project's jobs, with terminal
  jobs skipped, other projects untouched, and one audit event per
  operation (operation_id in the detail);
- bulk resume re-enqueues on the project's queue (R1.1 fairness),
  never the legacy queue; a cancelled job can never be resumed;
- bulk cancel sets ``cancel_requested`` (mirror of
  ``cancel_job``) so an in-flight batch stops after its current
  document;
- roles/errors: REVIEWER is forbidden, unknown action is a
  validation error, unknown project is 404;
- the watchdog loop started by the worker reconciles a stale
  RUNNING job on its own (no manual ``reconcile`` call) and keeps
  running when a sweep fails.
"""

from __future__ import annotations

import time
import uuid

import pytest
from sqlalchemy import select, text

from app.domain.enums import (
    AuditEventType,
    GenerationJobStatus,
    JobPriority,
    Role,
)
from app.models.audit import AuditEvent
from app.models.job import GenerationJob
from app.models.project import ProjectMember
from app.models.user import User
from app.services import job_queue
from app.worker import start_watchdog_loop
from tests.conftest import TestSessionLocal
from tests.test_mcp_batch import (
    _as_mcp_user,
    _call,
    _call_err,
    _owner_email,
    _run,
    _session_body,
)
from tests.test_mcp_m8_wiring import _batch_job_id
from tests.test_phase3_generation import _setup_approved
from tests.test_worker_redelivery import _job_row, fake_redis, zero_backoff

__all__ = ["fake_redis", "zero_backoff"]


@pytest.fixture(autouse=True)
def _clean_redis_client():
    job_queue.clear_test_client()
    yield
    job_queue.clear_test_client()


def _set_status(job_id: str, status: GenerationJobStatus) -> None:
    with TestSessionLocal() as db:
        row = db.get(GenerationJob, uuid.UUID(job_id))
        row.status = status
        db.commit()


def _audit_events(project_id: str) -> list[AuditEvent]:
    with TestSessionLocal() as db:
        return list(db.execute(
            select(AuditEvent).where(
                AuditEvent.project_id == uuid.UUID(project_id))
        ).scalars().all())


def _add_reviewer(project_id: str) -> str:
    """A REVIEWER member of the project; returns their email."""
    with TestSessionLocal() as db:
        user = User(email="reviewer-r18@example.com", password_hash="test")
        db.add(user)
        db.flush()
        db.add(ProjectMember(
            project_id=uuid.UUID(project_id), user_id=user.id,
            role=Role.REVIEWER))
        db.commit()
        return user.email


def _call_bulk(monkeypatch, email: str, project_id: str,
               action: str, reason: str = "") -> dict:
    _as_mcp_user(monkeypatch, email)

    async def _body(session):
        return await _call(session, "bulk_job_action", {
            "project_id": project_id, "action": action, "reason": reason,
        })

    return _run(_session_body(_body))


# --- bulk_job_action ---------------------------------------------------------

def test_bulk_pause_resume_cancel_via_tool(
    client, fake_redis, zero_backoff, monkeypatch
):
    _headers, project, plan = _setup_approved(client)
    owner = _owner_email(project["id"])
    job_ids = [_batch_job_id(monkeypatch, project, plan) for _ in range(3)]
    _set_status(job_ids[1], GenerationJobStatus.SUCCEEDED)
    _set_status(job_ids[2], GenerationJobStatus.FAILED)
    # A second project whose jobs must never be touched.
    _headers2, project2, plan2 = _setup_approved(client)
    other_job = _batch_job_id(monkeypatch, project2, plan2)

    # 1. PAUSE: only the QUEUED job is affected; terminal jobs skipped.
    out = _call_bulk(monkeypatch, owner, project["id"], "pause",
                     reason="maintenance window")
    assert set(out["affected_job_ids"]) == {job_ids[0]}
    assert set(out["skipped_job_ids"]) == {job_ids[1], job_ids[2]}
    assert out["action"] == "pause"
    assert out["reason"] == "maintenance window"
    assert _job_row(job_ids[0]).status == GenerationJobStatus.PAUSED
    assert _job_row(other_job).status == GenerationJobStatus.QUEUED
    events = [e for e in _audit_events(project["id"])
              if e.event_type == AuditEventType.JOB_PAUSED]
    assert len(events) == 1
    assert events[0].entity_type == "project"
    assert events[0].detail["operation_id"] == out["operation_id"]
    assert events[0].detail["affected_job_ids"] == [job_ids[0]]

    # 2. RESUME: PAUSED -> QUEUED, re-enqueued on the PROJECT queue.
    # (The queue already holds the 3 creation payloads, on the BATCH
    # tier; the resume must add exactly one more, on the project
    # queue — not legacy.)
    queue_before = fake_redis.llen(
        job_queue.project_priority_queue_key(project["id"], JobPriority.BATCH))
    out = _call_bulk(monkeypatch, owner, project["id"], "resume")
    assert out["affected_job_ids"] == [job_ids[0]]
    assert out["re_enqueued_count"] == 1
    assert _job_row(job_ids[0]).status == GenerationJobStatus.QUEUED
    assert fake_redis.llen(
        job_queue.project_priority_queue_key(project["id"], JobPriority.BATCH)) == queue_before + 1
    assert fake_redis.llen("gde:jobs:queue") == 0  # not the legacy queue

    # 3. CANCEL: terminal jobs untouched; cancel_requested mirrors cancel_job.
    out = _call_bulk(monkeypatch, owner, project["id"], "cancel",
                     reason="project aborted")
    assert set(out["affected_job_ids"]) == {job_ids[0]}
    row = _job_row(job_ids[0])
    assert row.status == GenerationJobStatus.CANCELLED
    assert row.cancel_requested is True
    assert _job_row(job_ids[1]).status == GenerationJobStatus.SUCCEEDED
    assert _job_row(job_ids[2]).status == GenerationJobStatus.FAILED
    assert _job_row(other_job).status == GenerationJobStatus.QUEUED
    # One audit event per bulk operation (pause, resume, cancel).
    bulk_types = {AuditEventType.JOB_PAUSED, AuditEventType.JOB_RESUMED,
                  AuditEventType.JOB_CANCELLED}
    assert len([e for e in _audit_events(project["id"])
                if e.event_type in bulk_types]) == 3

    # 4. Cancellation is final: resume after cancel affects 0 jobs
    # (but is still audited).
    out = _call_bulk(monkeypatch, owner, project["id"], "resume")
    assert out["affected_job_ids"] == []
    assert out["re_enqueued_count"] == 0
    assert len([e for e in _audit_events(project["id"])
                if e.event_type in bulk_types]) == 4


def test_bulk_action_roles_and_errors(
    client, fake_redis, zero_backoff, monkeypatch
):
    _headers, project, plan = _setup_approved(client)
    owner = _owner_email(project["id"])
    job_id = _batch_job_id(monkeypatch, project, plan)
    reviewer = _add_reviewer(project["id"])

    # REVIEWER may read but not bulk-operate.
    _as_mcp_user(monkeypatch, reviewer)

    async def _forbidden(session):
        return await _call_err(session, "bulk_job_action", {
            "project_id": project["id"], "action": "pause"})

    err = _run(_session_body(_forbidden))
    assert "forbidden" in err
    assert _job_row(job_id).status == GenerationJobStatus.QUEUED

    # Unknown action is a validation error; unknown project is 404.
    _as_mcp_user(monkeypatch, owner)

    async def _bad_action(session):
        return await _call_err(session, "bulk_job_action", {
            "project_id": project["id"], "action": "explode"})

    assert "validation_error" in _run(_session_body(_bad_action))

    async def _unknown_project(session):
        return await _call_err(session, "bulk_job_action", {
            "project_id": str(uuid.uuid4()), "action": "pause"})

    assert "not_found" in _run(_session_body(_unknown_project))


# --- watchdog loop (R1.6) ---------------------------------------------------

def test_watchdog_loop_reconciles_stale_job_on_its_own(
    client, fake_redis, zero_backoff, monkeypatch
):
    _headers, project, plan = _setup_approved(client)
    job_id = _batch_job_id(monkeypatch, project, plan)
    # Simulate a worker that died mid-run: RUNNING, untouched for an hour.
    with TestSessionLocal() as db:
        row = db.get(GenerationJob, uuid.UUID(job_id))
        row.status = GenerationJobStatus.RUNNING
        row.worker_attempts = 1
        db.commit()
        db.execute(
            text("UPDATE generation_jobs SET updated_at = now() - interval '1 hour' "
                 "WHERE id = :id"),
            {"id": row.id},
        )
        db.commit()

    # The queue already holds the creation payload (BATCH tier); the
    # sweep must add exactly one more (the promoted retry).
    queue_before = fake_redis.llen(
        job_queue.project_priority_queue_key(project["id"], JobPriority.BATCH))
    loop = start_watchdog_loop(client=fake_redis, interval_seconds=0.05)
    try:
        time.sleep(0.35)
    finally:
        loop.stop(timeout=2.0)

    history = loop.history()
    assert len(history) >= 1
    assert all(r.error is None for r in history)
    assert any(r.reconciled_count >= 1 for r in history)
    row = _job_row(job_id)
    assert row.status == GenerationJobStatus.RETRY_QUEUED
    # The sweep also promotes due retries: with zero backoff the
    # retry is immediately due, so it left the retry set and sits
    # on the project's queue, ready for the worker.
    assert job_queue.retry_depth(fake_redis) == 0
    assert fake_redis.llen(
        job_queue.project_priority_queue_key(project["id"], JobPriority.BATCH)) == queue_before + 1


def test_watchdog_loop_keeps_running_when_a_sweep_fails(monkeypatch):
    from app.services import redelivery

    def _boom(**_kw):
        raise RuntimeError("db temporarily unreachable")

    monkeypatch.setattr(redelivery, "reconcile_stale_running", _boom)
    loop = start_watchdog_loop(client=None, interval_seconds=0.02)
    try:
        time.sleep(0.08)
    finally:
        loop.stop(timeout=2.0)

    history = loop.history()
    assert len(history) >= 1
    assert all(r.error is not None for r in history)
