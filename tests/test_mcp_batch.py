"""MCP tool for batch generation (M1).

Covers ``generate_batch`` in ``app/mcp/server.py`` through the real
in-memory FastMCP session (same pattern as
``tests/test_mcp_server.py``). The job is created by the MCP tool and
then run by the real worker path (``process_next`` over fakeredis),
so a passing test proves the MCP tool produces a job the worker
actually completes — not just a plausible payload. The MCP user is
the API project's owner (resolved from the DB); a REVIEWER member
and a non-member cover the role checks.
"""

from __future__ import annotations

import asyncio
import json
import uuid

import fakeredis
import pytest
from sqlalchemy import select

from app.core.config import settings
from app.domain.enums import DocumentStatus, GenerationJobStatus, Role
from app.mcp.server import mcp
from app.models.document import DocumentRevision
from app.models.project import ProjectMember
from app.models.user import User
from app.services import job_queue
from app.worker import process_next
from mcp.shared.memory import create_connected_server_and_client_session
from tests.conftest import TestSessionLocal, register_user
from tests.test_phase2_plans import _propose, _setup
from tests.test_phase3_generation import BRIEF3, _ensure_seed_templates, _setup_approved
from tests.test_worker_redelivery import (
    _job_row,
    fake_redis,
    zero_backoff,
)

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


def _revisions_for_job(job_id: str):
    with TestSessionLocal() as db:
        return list(db.execute(
            select(DocumentRevision).where(
                DocumentRevision.generation_job_id == uuid.UUID(job_id))
        ).scalars().all())


def _add_member(client, headers, project_id: str, email: str, role: str):
    resp = client.post(
        f"/api/v1/projects/{project_id}/members",
        json={"email": email, "role": role}, headers=headers)
    assert resp.status_code in (200, 201), resp.text


# --- happy path --------------------------------------------------------------

def test_generate_batch_via_mcp_then_worker_completes(
    client, fake_redis, zero_backoff, monkeypatch
):
    _headers, project, plan = _setup_approved(client)
    _as_mcp_user(monkeypatch, _owner_email(project["id"]))

    async def _body(session):
        out = await _call(session, "generate_batch", {"plan_id": plan["id"]})
        job = out["job"]
        assert job["status"] == "QUEUED"
        assert job["kind"] == "BATCH"
        assert job["engine"] == "TEMPLATE"
        assert len(job["items"]) == 3
        assert {it["node_id"] for it in job["items"]} == {
            n["node_id"] for n in plan["nodes"]}
        return job["id"]

    job_id = _run(_session_body(_body))
    assert process_next(fake_redis, timeout=1) is True
    row = _job_row(job_id)
    assert row.status == GenerationJobStatus.SUCCEEDED
    revisions = _revisions_for_job(job_id)
    assert len(revisions) == 3
    assert all(r.status == DocumentStatus.DRAFT for r in revisions)


def test_generate_batch_subset_nodes(
    client, fake_redis, zero_backoff, monkeypatch
):
    _headers, project, plan = _setup_approved(client)
    _as_mcp_user(monkeypatch, _owner_email(project["id"]))
    first_node = plan["nodes"][0]["node_id"]

    async def _body(session):
        out = await _call(session, "generate_batch", {
            "plan_id": plan["id"], "node_ids": [first_node]})
        assert [it["node_id"] for it in out["job"]["items"]] == [first_node]
        return out["job"]["id"]

    job_id = _run(_session_body(_body))
    assert process_next(fake_redis, timeout=1) is True
    assert _job_row(job_id).status == GenerationJobStatus.SUCCEEDED
    assert len(_revisions_for_job(job_id)) == 1


def test_generate_batch_stop_after_then_resume(
    client, fake_redis, zero_backoff, monkeypatch
):
    headers, project, plan = _setup_approved(client)
    _as_mcp_user(monkeypatch, _owner_email(project["id"]))

    async def _body(session):
        out = await _call(session, "generate_batch", {
            "plan_id": plan["id"], "stop_after": 1})
        assert len(out["job"]["items"]) == 3
        return out["job"]["id"]

    stop_job_id = _run(_session_body(_body))
    # The worker pauses the job after one document.
    assert process_next(fake_redis, timeout=1) is True
    row = _job_row(stop_job_id)
    assert row.status == GenerationJobStatus.PAUSED
    assert sum(1 for it in (row.items or [])
               if it.get("status") == "SUCCEEDED") == 1
    # Resume via the HTTP endpoint, then the worker finishes it.
    resp = client.post(f"/api/v1/jobs/{stop_job_id}/resume", headers=headers)
    assert resp.status_code == 200, resp.text
    assert process_next(fake_redis, timeout=1) is True
    assert _job_row(stop_job_id).status == GenerationJobStatus.SUCCEEDED
    assert len(_revisions_for_job(stop_job_id)) == 3


def test_generate_batch_pollable_via_get_job(
    client, fake_redis, zero_backoff, monkeypatch
):
    _headers, project, plan = _setup_approved(client)
    _as_mcp_user(monkeypatch, _owner_email(project["id"]))

    async def _body(session):
        created = await _call(session, "generate_batch", {"plan_id": plan["id"]})
        polled = await _call(session, "get_job", {"job_id": created["job"]["id"]})
        assert polled["job"]["id"] == created["job"]["id"]
        assert polled["job"]["status"] == "QUEUED"
        return created["job"]["id"]

    job_id = _run(_session_body(_body))
    assert process_next(fake_redis, timeout=1) is True
    assert _job_row(job_id).status == GenerationJobStatus.SUCCEEDED


# --- roles + validation -------------------------------------------------------

def test_generate_batch_reviewer_forbidden_non_member_404(
    client, fake_redis, zero_backoff, monkeypatch
):
    headers, project, plan = _setup_approved(client)
    reviewer, _pw = register_user(client)
    _add_member(client, headers, project["id"], reviewer["email"], "REVIEWER")
    stranger, _pw = register_user(client)

    async def _body(session):
        err = await _call_err(session, "generate_batch", {"plan_id": plan["id"]})
        assert "[forbidden]" in err

    _as_mcp_user(monkeypatch, reviewer["email"])
    _run(_session_body(_body))

    async def _body2(session):
        err = await _call_err(session, "generate_batch", {"plan_id": plan["id"]})
        assert "[not_found]" in err

    _as_mcp_user(monkeypatch, stranger["email"])
    _run(_session_body(_body2))


def test_generate_batch_unapproved_plan_conflict_then_allowed(
    client, fake_redis, zero_backoff, monkeypatch
):
    headers, project = _setup(client, BRIEF3)
    _ensure_seed_templates(client, headers, project)
    plan = _propose(client, headers, project["id"])  # DRAFT, not approved
    _as_mcp_user(monkeypatch, _owner_email(project["id"]))

    async def _body(session):
        err = await _call_err(session, "generate_batch", {"plan_id": plan["id"]})
        assert "[conflict]" in err
        out = await _call(session, "generate_batch", {
            "plan_id": plan["id"], "allow_unapproved_plan": True})
        assert out["job"]["status"] == "QUEUED"
        return out["job"]["id"]

    job_id = _run(_session_body(_body))
    assert process_next(fake_redis, timeout=1) is True
    assert _job_row(job_id).status == GenerationJobStatus.SUCCEEDED


def test_generate_batch_unknown_node_and_bad_args(
    client, fake_redis, zero_backoff, monkeypatch
):
    _headers, project, plan = _setup_approved(client)
    _as_mcp_user(monkeypatch, _owner_email(project["id"]))

    async def _body(session):
        err = await _call_err(session, "generate_batch", {
            "plan_id": plan["id"], "node_ids": ["NOPE"]})
        assert "[not_found]" in err
        err = await _call_err(session, "generate_batch", {
            "plan_id": plan["id"], "engine": "BOGUS"})
        assert "[validation_error]" in err
        err = await _call_err(session, "generate_batch", {
            "plan_id": plan["id"], "stop_after": 0})
        assert "[validation_error]" in err
        err = await _call_err(session, "generate_batch",
                              {"plan_id": str(uuid.uuid4())})
        assert "[not_found]" in err

    _run(_session_body(_body))
