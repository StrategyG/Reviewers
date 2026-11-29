"""MCP push subscriptions (P2) + job-event delivery.

Covers ``subscribe_to_job`` / ``subscribe_to_project`` /
``unsubscribe`` / ``list_subscriptions`` through the real in-memory
FastMCP session, and the fan-out delivery path at the session
level: after subscribing, a job event is delivered to the
subscribing client's ``logging_callback`` as a
``notifications/message`` — and NOT to a client that never
subscribed, or to a user removed from the project since.

The sync fakeredis client (injected into ``job_queue`` so the
tools see it) and the async fakeredis client (handed to
``deliver_event``) share one ``FakeServer``, so subscription rows
written by the tools are visible to the fan-out reader — exactly
like the real Redis instance shared by the MCP server and the
worker in production.
"""

from __future__ import annotations

import asyncio
import json
import uuid

import fakeredis
import fakeredis.aioredis
import pytest
from sqlalchemy import delete, select

from app.domain.enums import Role
from app.mcp import live_sessions
from app.mcp.fanout import deliver_event
from app.mcp.server import mcp
from app.models.project import ProjectMember
from app.models.user import User
from app.services import job_queue
from mcp.shared.memory import create_connected_server_and_client_session
from tests.conftest import TestSessionLocal, register_user
from tests.test_mcp_batch import (
    _as_mcp_user,
    _call,
    _call_err,
    _owner_email,
    _run,
)
from tests.test_phase2_plans import _add_member
from tests.test_phase3_generation import _setup_approved


@pytest.fixture()
def shared_redis():
    server = fakeredis.FakeServer()
    sync = fakeredis.FakeRedis(server=server, decode_responses=True)
    job_queue.set_test_client(sync)
    async_client = fakeredis.aioredis.FakeRedis(server=server, decode_responses=True)
    try:
        yield sync, async_client
    finally:
        job_queue.clear_test_client()
        live_sessions.clear()


async def _session_with_log(log: list):
    """Open an in-memory MCP session capturing notifications/message."""

    async def _logging(params):
        log.append(params)

    session_cm = create_connected_server_and_client_session(
        mcp._mcp_server, logging_callback=_logging)
    session = await session_cm.__aenter__()
    await session.initialize()
    return session_cm, session


async def _queued_job_id(session, plan_id: str) -> str:
    result = await _call(session, "generate_batch", {"plan_id": plan_id})
    assert result["job"]["status"] == "QUEUED", result
    return result["job"]["id"]


def _event(job_id: str, project_id: str, event="job.completed",
           status="SUCCEEDED") -> dict:
    return {"event": event, "job_id": job_id, "project_id": project_id,
            "status": status, "engine": "template", "error_code": None}


def test_subscribe_job_list_unsubscribe(client, shared_redis, monkeypatch):
    _headers, project, plan = _setup_approved(client)
    _as_mcp_user(monkeypatch, _owner_email(project["id"]))

    async def _main():
        owner_log: list = []
        cm, session = await _session_with_log(owner_log)
        try:
            job_id = await _queued_job_id(session, plan["id"])
            sub = await _call(session, "subscribe_to_job", {"job_id": job_id})
            assert sub["subscribed"]["job_id"] == job_id
            assert sub["subscribed"]["status"] == "QUEUED"
            listed = await _call(session, "list_subscriptions", {})
            assert listed["jobs"] == [{"job_id": job_id,
                                       "project_id": project["id"],
                                       "status": "QUEUED"}]
            assert listed["projects"] == []
            removed = await _call(session, "unsubscribe", {"job_id": job_id})
            assert removed["unsubscribed"] == {"job_id": True}
            removed = await _call(session, "unsubscribe", {"job_id": job_id})
            assert removed["unsubscribed"] == {"job_id": False}
            listed = await _call(session, "list_subscriptions", {})
            assert listed["jobs"] == []
            err = await _call_err(session, "unsubscribe", {})
            assert "validation_error" in err
        finally:
            await cm.__aexit__(None, None, None)

    _run(_main())


def test_subscribe_project(client, shared_redis, monkeypatch):
    headers, project, plan = _setup_approved(client)
    _as_mcp_user(monkeypatch, _owner_email(project["id"]))

    async def _main():
        cm, session = await _session_with_log([])
        try:
            sub = await _call(session, "subscribe_to_project",
                              {"project_id": project["id"]})
            assert sub["subscribed"] == {"project_id": project["id"]}
            listed = await _call(session, "list_subscriptions", {})
            assert listed["projects"] == [project["id"]]
            assert listed["jobs"] == []
        finally:
            await cm.__aexit__(None, None, None)

    _run(_main())


def test_subscribe_role_checks(client, shared_redis, monkeypatch):
    headers, project, plan = _setup_approved(client)
    reviewer = _add_member(client, headers, project["id"], Role.REVIEWER.value)
    outsider_email = "outsider-sub@example.com"
    register_user(client, email=outsider_email)
    _as_mcp_user(monkeypatch, _owner_email(project["id"]))

    async def _main():
        cm, session = await _session_with_log([])
        try:
            job_id = await _queued_job_id(session, plan["id"])
            # REVIEWER is a member: may subscribe (read-only).
            _as_mcp_user(monkeypatch, reviewer["email"])
            sub = await _call(session, "subscribe_to_job", {"job_id": job_id})
            assert sub["subscribed"]["job_id"] == job_id
            # Non-member: 404, same as get_job.
            _as_mcp_user(monkeypatch, outsider_email)
            err = await _call_err(session, "subscribe_to_job", {"job_id": job_id})
            assert "not_found" in err
            err = await _call_err(session, "subscribe_to_project",
                                  {"project_id": project["id"]})
            assert "not_found" in err
            # Unknown job: 404.
            err = await _call_err(session, "subscribe_to_job",
                                  {"job_id": str(uuid.uuid4())})
            assert "not_found" in err
        finally:
            await cm.__aexit__(None, None, None)

    _run(_main())


def test_reconnect_reregisters_live_session(client, shared_redis, monkeypatch):
    """Regression (live smoke, 29 Nov 2026): a client that
    re-initializes on a NEW process has a new session object; the
    Redis subscription survives, but delivery needs the live session
    registered. Any tool call — here the natural ``list_subscriptions``
    catch-up — must re-register it, so the next event is delivered
    without a fresh subscribe call."""
    _headers, project, plan = _setup_approved(client)
    _as_mcp_user(monkeypatch, _owner_email(project["id"]))
    _sync, async_redis = shared_redis
    with TestSessionLocal() as db:
        owner_id = str(db.execute(
            select(User).where(User.email == _owner_email(project["id"]))
        ).scalar_one().id)

    async def _main():
        owner_log: list = []
        cm, session = await _session_with_log(owner_log)
        try:
            job_id = await _queued_job_id(session, plan["id"])
            await _call(session, "subscribe_to_job", {"job_id": job_id})
            assert live_sessions.sessions_for(owner_id) != []
            # Simulate the process dying and the client
            # re-initializing elsewhere: the registry is empty, the
            # Redis subscription is untouched.
            live_sessions.clear()
            assert live_sessions.sessions_for(owner_id) == []
            # The catch-up call re-registers the live session...
            subs = await _call(session, "list_subscriptions", {})
            assert any(j["job_id"] == job_id for j in subs["jobs"])
            assert live_sessions.sessions_for(owner_id) != []
            # ...so the next event is actually delivered to it.
            delivered = await deliver_event(
                _event(job_id, project["id"]),
                async_client=async_redis)
            assert delivered == 1
            await asyncio.sleep(0.3)
            assert len(owner_log) == 1
            assert owner_log[0].data["event"] == "job.completed"
        finally:
            await cm.__aexit__(None, None, None)

    _run(_main())


def test_subscribe_without_redis_fails(client, monkeypatch):
    """No Redis at all (no test client injected, no REDIS_URL in the
    test env): subscribing fails loudly instead of silently
    registering a subscription that can never fire."""
    _headers, project, plan = _setup_approved(client)
    _as_mcp_user(monkeypatch, _owner_email(project["id"]))

    async def _main():
        cm, session = await _session_with_log([])
        try:
            result = await _call(session, "generate_batch", {"plan_id": plan["id"]})
            job_id = result["job"]["id"]
            err = await _call_err(session, "subscribe_to_job", {"job_id": job_id})
            assert "service_unavailable" in err
        finally:
            await cm.__aexit__(None, None, None)

    _run(_main())


def test_push_delivery_only_to_subscribers(client, shared_redis, monkeypatch):
    headers, project, plan = _setup_approved(client)
    reviewer = _add_member(client, headers, project["id"], Role.REVIEWER.value)
    _as_mcp_user(monkeypatch, _owner_email(project["id"]))
    _sync, async_redis = shared_redis

    async def _main():
        owner_log: list = []
        reviewer_log: list = []
        cm_owner, owner = await _session_with_log(owner_log)
        cm_reviewer, reviewer_session = await _session_with_log(reviewer_log)
        try:
            job_id = await _queued_job_id(owner, plan["id"])
            await _call(owner, "subscribe_to_job", {"job_id": job_id})
            # Reviewer opens a session but never subscribes.
            _as_mcp_user(monkeypatch, reviewer["email"])
            await _call(reviewer_session, "get_job", {"job_id": job_id})

            delivered = await deliver_event(
                _event(job_id, project["id"]), async_client=async_redis)
            assert delivered == 1
            # The send completes when the message is written to the
            # stream; the client's receive loop needs a turn to run.
            await asyncio.sleep(0.3)
            assert len(owner_log) == 1
            assert owner_log[0].level == "info"
            assert owner_log[0].logger == "gde"
            assert owner_log[0].data["event"] == "job.completed"
            assert owner_log[0].data["job_id"] == job_id
            assert owner_log[0].data["project_id"] == project["id"]
            assert reviewer_log == []

            # An event for a job nobody subscribed to reaches nobody.
            delivered = await deliver_event(
                _event(str(uuid.uuid4()), project["id"]),
                async_client=async_redis)
            assert delivered == 0
            assert len(owner_log) == 1
            assert reviewer_log == []
        finally:
            await cm_reviewer.__aexit__(None, None, None)
            await cm_owner.__aexit__(None, None, None)

    _run(_main())


def test_push_skips_removed_member(client, shared_redis, monkeypatch):
    """Membership is re-checked at send time: a user removed from
    the project after subscribing stops receiving its events."""
    headers, project, plan = _setup_approved(client)
    _as_mcp_user(monkeypatch, _owner_email(project["id"]))
    _sync, async_redis = shared_redis

    async def _main():
        owner_log: list = []
        cm, session = await _session_with_log(owner_log)
        try:
            job_id = await _queued_job_id(session, plan["id"])
            await _call(session, "subscribe_to_job", {"job_id": job_id})
            # Remove the owner from the project directly.
            with TestSessionLocal() as db:
                owner = db.execute(
                    select(User).where(User.email == _owner_email(project["id"]))
                ).scalar_one()
                db.execute(delete(ProjectMember).where(
                    ProjectMember.project_id == uuid.UUID(project["id"]),
                    ProjectMember.user_id == owner.id))
                db.commit()
            delivered = await deliver_event(
                _event(job_id, project["id"]), async_client=async_redis)
            assert delivered == 0
            assert owner_log == []
        finally:
            await cm.__aexit__(None, None, None)

    _run(_main())
