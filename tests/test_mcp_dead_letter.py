"""MCP tools for the dead-letter queue (R1.5, MCP only).

Covers the three tools in ``app/mcp/server.py`` — ``list_dead_letters``,
``requeue_dead_letter`` and ``reconcile_stale_running`` — through the
real in-memory FastMCP session (same pattern as
``tests/test_mcp_server.py``). Dead-lettered jobs are produced the
real way: a batch job whose worker run raises, driven to exhaustion
through ``process_next`` + ``promote_due_retries`` (fakeredis), exactly
like ``tests/test_worker_redelivery.py``. The MCP user is the API
project's owner (resolved from the DB), so the tools act on a project
they own; a REVIEWER member and a non-member cover the role checks.
"""

from __future__ import annotations

import asyncio
import json
import uuid

import fakeredis
import pytest
from sqlalchemy import select, text

from app.core.config import settings
from app.domain.enums import GenerationJobStatus, Role
from app.mcp.server import mcp
from app.models.job import GenerationJob
from app.models.project import ProjectMember
from app.models.user import User
from app.services import generation_service, job_queue
from app.worker import process_next
from mcp.shared.memory import create_connected_server_and_client_session
from tests.conftest import TestSessionLocal, auth_headers, register_user
from tests.test_phase3_generation import _setup_approved
from tests.test_worker_redelivery import (
    _flaky_run_batch_items,
    _job_row,
    fake_redis,
    zero_backoff,
)
from tests.test_worker_redis import _batch

__all__ = ["fake_redis", "zero_backoff"]


def _as_mcp_user(monkeypatch, email: str):
    monkeypatch.setattr(settings, "mcp_user_email", email)


async def _call(session, name: str, args: dict) -> dict:
    result = await session.call_tool(name, args)
    assert not result.isError, (
        f"tool {name} failed: {[c.text for c in result.content]}")
    assert result.content, f"tool {name} returned no content"
    return json.loads(result.content[0].text)


async def _call_err(session, name: str, args: dict) -> str:
    result = await session.call_tool(name, args)
    assert result.isError, f"tool {name} unexpectedly succeeded: {result.content}"
    return result.content[0].text


def _run(coro):
    return asyncio.run(coro)


async def _session_body(coro_fn):
    async with create_connected_server_and_client_session(mcp._mcp_server) as session:
        await session.initialize()
        return await coro_fn(session)


def _owner_email(project_id: str) -> str:
    with TestSessionLocal() as db:
        member = db.execute(
            select(ProjectMember).where(
                ProjectMember.project_id == uuid.UUID(project_id),
                ProjectMember.role == Role.OWNER,
            )
        ).scalar_one()
        return db.get(User, member.user_id).email


def _dead_letter_job(client, fake_redis, zero_backoff, monkeypatch):
    """Approved project + batch job driven to dead-letter (3 failed
    deliveries). Returns (headers, project, plan, job_id)."""
    headers, project, plan = _setup_approved(client)
    job = _batch(client, headers, plan)
    assert job["status"] == "QUEUED"
    flaky, _calls = _flaky_run_batch_items(99)
    monkeypatch.setattr(generation_service, "_run_batch_items", flaky)
    for _ in range(2):
        assert process_next(fake_redis, timeout=1) is True
        assert _job_row(job["id"]).status == GenerationJobStatus.RETRY_QUEUED
        assert job_queue.promote_due_retries(fake_redis) == 1
    assert process_next(fake_redis, timeout=1) is True
    row = _job_row(job["id"])
    assert row.status == GenerationJobStatus.FAILED
    assert row.error_code == "worker_attempts_exhausted"
    return headers, project, plan, job["id"]


def _add_member(client, headers, project_id: str, email: str, role: str):
    resp = client.post(
        f"/api/v1/projects/{project_id}/members",
        json={"email": email, "role": role}, headers=headers)
    assert resp.status_code in (200, 201), resp.text


def _stale_running_job(client, headers, plan, *, hours: int = 1):
    """A second batch job left RUNNING and untouched for ``hours`` —
    the orphaned-worker shape reconcile looks for."""
    job = _batch(client, headers, plan)
    with TestSessionLocal() as db:
        row = db.get(GenerationJob, uuid.UUID(job["id"]))
        row.status = GenerationJobStatus.RUNNING
        row.worker_attempts = 1
        db.commit()
        db.execute(
            text("UPDATE generation_jobs SET updated_at = now() - interval "
                 f"'{hours} hour' WHERE id = :id"),
            {"id": row.id},
        )
        db.commit()
    return job["id"]


# --- list_dead_letters ------------------------------------------------------

def test_list_dead_letters_owner_and_state_filter(
    client, fake_redis, zero_backoff, monkeypatch
):
    _headers, project, _plan, job_id = _dead_letter_job(
        client, fake_redis, zero_backoff, monkeypatch)
    _as_mcp_user(monkeypatch, _owner_email(project["id"]))

    async def _body(session):
        out = await _call(session, "list_dead_letters",
                          {"project_id": project["id"]})
        assert out["project_id"] == project["id"]
        assert len(out["dead_letters"]) == 1
        row = out["dead_letters"][0]
        assert row["job_id"] == job_id
        assert row["state"] == "DEAD"
        assert row["attempts"] == 3
        assert row["last_error_code"] == "worker_attempts_exhausted"
        assert row["payload"]["engine"] in ("TEMPLATE", "PROVIDER")
        # State filters: REQUEUED is empty until someone requeues.
        out = await _call(session, "list_dead_letters",
                          {"project_id": project["id"], "state": "REQUEUED"})
        assert out["dead_letters"] == []
        out = await _call(session, "list_dead_letters",
                          {"project_id": project["id"], "state": "ALL"})
        assert len(out["dead_letters"]) == 1
        out = await _call(session, "list_dead_letters",
                          {"project_id": project["id"], "limit": 1})
        assert len(out["dead_letters"]) == 1
        err = await _call_err(session, "list_dead_letters",
                              {"project_id": project["id"], "state": "BOGUS"})
        assert "[validation_error]" in err

    _run(_session_body(_body))


def test_list_dead_letters_non_member_gets_404(
    client, fake_redis, zero_backoff, monkeypatch
):
    _headers, project, _plan, _job_id = _dead_letter_job(
        client, fake_redis, zero_backoff, monkeypatch)
    stranger, _pw = register_user(client)
    _as_mcp_user(monkeypatch, stranger["email"])

    async def _body(session):
        err = await _call_err(session, "list_dead_letters",
                              {"project_id": project["id"]})
        assert "[not_found]" in err

    _run(_session_body(_body))


def test_list_dead_letters_reviewer_may_read(
    client, fake_redis, zero_backoff, monkeypatch
):
    headers, project, _plan, job_id = _dead_letter_job(
        client, fake_redis, zero_backoff, monkeypatch)
    reviewer, _pw = register_user(client)
    _add_member(client, headers, project["id"], reviewer["email"], "REVIEWER")
    _as_mcp_user(monkeypatch, reviewer["email"])

    async def _body(session):
        out = await _call(session, "list_dead_letters",
                          {"project_id": project["id"]})
        assert [r["job_id"] for r in out["dead_letters"]] == [job_id]

    _run(_session_body(_body))


# --- requeue_dead_letter ----------------------------------------------------

def test_requeue_dead_letter_owner_then_second_requeue_rejected(
    client, fake_redis, zero_backoff, monkeypatch
):
    _headers, project, _plan, job_id = _dead_letter_job(
        client, fake_redis, zero_backoff, monkeypatch)
    _as_mcp_user(monkeypatch, _owner_email(project["id"]))

    async def _body(session):
        out = await _call(session, "requeue_dead_letter", {"job_id": job_id})
        assert out["requeued"] is True
        assert out["job"]["status"] == "QUEUED"
        assert out["job"]["attempts"] == 0  # fresh delivery count
        # The row stays as the audit trail, now REQUEUED.
        listed = await _call(session, "list_dead_letters",
                             {"project_id": project["id"], "state": "REQUEUED"})
        assert [r["job_id"] for r in listed["dead_letters"]] == [job_id]
        listed = await _call(session, "list_dead_letters",
                             {"project_id": project["id"]})
        assert listed["dead_letters"] == []
        # A second requeue of the same job is rejected.
        err = await _call_err(session, "requeue_dead_letter", {"job_id": job_id})
        assert "[not_found]" in err

    _run(_session_body(_body))
    # DB state agrees with the tool payload (checked outside the MCP
    # session so the assertion reads the persisted rows).
    assert _job_row(job_id).status == GenerationJobStatus.QUEUED


def test_requeue_dead_letter_reviewer_forbidden(
    client, fake_redis, zero_backoff, monkeypatch
):
    headers, project, _plan, job_id = _dead_letter_job(
        client, fake_redis, zero_backoff, monkeypatch)
    reviewer, _pw = register_user(client)
    _add_member(client, headers, project["id"], reviewer["email"], "REVIEWER")
    _as_mcp_user(monkeypatch, reviewer["email"])

    async def _body(session):
        err = await _call_err(session, "requeue_dead_letter", {"job_id": job_id})
        assert "[forbidden]" in err

    _run(_session_body(_body))
    assert _job_row(job_id).status == GenerationJobStatus.FAILED


def test_requeue_dead_letter_never_dead_lettered_gets_404(
    client, fake_redis, zero_backoff, monkeypatch
):
    headers, project, plan = _setup_approved(client)
    job = _batch(client, headers, plan)  # QUEUED, never failed
    _as_mcp_user(monkeypatch, _owner_email(project["id"]))

    async def _body(session):
        err = await _call_err(session, "requeue_dead_letter", {"job_id": job["id"]})
        assert "[not_found]" in err

    _run(_session_body(_body))


# --- reconcile_stale_running -------------------------------------------------

def test_reconcile_stale_running_dry_run_then_apply(
    client, fake_redis, zero_backoff, monkeypatch
):
    headers, project, plan = _setup_approved(client)
    job_id = _stale_running_job(client, headers, plan)
    _as_mcp_user(monkeypatch, _owner_email(project["id"]))

    async def _body(session):
        # Dry-run (default): reports, changes nothing.
        out = await _call(session, "reconcile_stale_running",
                          {"project_id": project["id"]})
        assert out["applied"] is False
        assert len(out["stale_jobs"]) == 1
        assert out["stale_jobs"][0]["job_id"] == job_id
        assert out["stale_jobs"][0]["outcome"] == "would_retry"

        # Apply: the stale job goes back to the retry queue.
        out = await _call(session, "reconcile_stale_running",
                          {"project_id": project["id"], "apply": True})
        assert out["applied"] is True
        assert out["stale_jobs"][0]["outcome"] == "retry"
        # Nothing left to reconcile.
        out = await _call(session, "reconcile_stale_running",
                          {"project_id": project["id"]})
        assert out["stale_jobs"] == []

    _run(_session_body(_body))
    assert _job_row(job_id).status == GenerationJobStatus.RETRY_QUEUED


def test_reconcile_is_scoped_to_one_project(
    client, fake_redis, zero_backoff, monkeypatch
):
    headers, project_a, plan_a = _setup_approved(client)
    stale_a = _stale_running_job(client, headers, plan_a)
    # A second project, owned by the same user, with its own stale job.
    _headers_b, project_b, plan_b = _setup_approved(client)
    stale_b = _stale_running_job(client, _headers_b, plan_b)
    _as_mcp_user(monkeypatch, _owner_email(project_a["id"]))

    async def _body(session):
        out = await _call(session, "reconcile_stale_running",
                          {"project_id": project_a["id"], "apply": True})
        assert [j["job_id"] for j in out["stale_jobs"]] == [stale_a]

    _run(_session_body(_body))
    assert _job_row(stale_a).status == GenerationJobStatus.RETRY_QUEUED
    assert _job_row(stale_b).status == GenerationJobStatus.RUNNING


def test_reconcile_reviewer_forbidden(
    client, fake_redis, zero_backoff, monkeypatch
):
    headers, project, plan = _setup_approved(client)
    _stale = _stale_running_job(client, headers, plan)
    reviewer, _pw = register_user(client)
    _add_member(client, headers, project["id"], reviewer["email"], "REVIEWER")
    _as_mcp_user(monkeypatch, reviewer["email"])

    async def _body(session):
        err = await _call_err(session, "reconcile_stale_running",
                              {"project_id": project["id"], "apply": True})
        assert "[forbidden]" in err

    _run(_session_body(_body))
