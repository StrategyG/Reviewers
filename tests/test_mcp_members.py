"""MCP project-member tools — in-memory FastMCP client against ``gde_test``.

Same pattern as ``tests/test_mcp_server.py``: the real FastMCP server
object (``app.mcp.server.mcp``) through
``create_connected_server_and_client_session``. The configured MCP user
is switched per case via ``settings.mcp_user_email``. Assertions read
the database directly, so a passing test proves the tools really
changed state.
"""

from __future__ import annotations

import asyncio
import json
import uuid

from sqlalchemy import select

from app.core.config import settings
from app.domain.enums import Role
from app.mcp.server import mcp
from app.models.project import Project, ProjectMember
from app.schemas.auth import RegisterRequest
from app.schemas.project import ProjectCreate
from app.services import auth_service, project_service
from mcp.shared.memory import create_connected_server_and_client_session
from tests.conftest import TestSessionLocal

PASSWORD = "Password123!"


# --- helpers ---------------------------------------------------------------

def _register(db, email: str):
    return auth_service.register(db, RegisterRequest(email=email, password=PASSWORD))


def _setup_users_and_project(monkeypatch):
    """Register owner + reviewer + editor + outsider, create a project
    owned by the owner, add reviewer (REVIEWER) and editor (EDITOR).
    Returns plain values (emails/ids) — never detached ORM objects."""
    db = TestSessionLocal()
    try:
        owner = _register(db, "members-owner@example.com")
        reviewer = _register(db, "members-reviewer@example.com")
        editor = _register(db, "members-editor@example.com")
        outsider = _register(db, "members-outsider@example.com")
        project = project_service.create_project(
            db, owner=owner, payload=ProjectCreate(name="Members Test Project"))
        project_service.add_member(
            db, project=project, actor=owner, target=reviewer, role=Role.REVIEWER)
        project_service.add_member(
            db, project=project, actor=owner, target=editor, role=Role.EDITOR)
        return {
            "owner_email": owner.email,
            "owner_id": str(owner.id),
            "reviewer_email": reviewer.email,
            "reviewer_id": str(reviewer.id),
            "editor_email": editor.email,
            "editor_id": str(editor.id),
            "outsider_email": outsider.email,
            "outsider_id": str(outsider.id),
            "project_id": str(project.id),
        }
    finally:
        db.close()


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


async def _member_ids(session, project_id: str) -> dict:
    """email -> membership id, from list_project_members."""
    listed = await _call(session, "list_project_members", {"project_id": project_id})
    return {m["email"]: m["id"] for m in listed["members"]}


# --- tests -----------------------------------------------------------------

def test_add_member_as_owner_by_email(monkeypatch):
    ctx = _setup_users_and_project(monkeypatch)
    _as_mcp_user(monkeypatch, ctx["owner_email"])

    async def _body():
        async with create_connected_server_and_client_session(mcp._mcp_server) as session:
            await session.initialize()
            added = (await _call(session, "add_project_member", {
                "project_id": ctx["project_id"],
                "user_email": "members-outsider@example.com",
                "role": "VIEWER"}))["member"]
            assert added["role"] == "VIEWER"
            assert added["email"] == "members-outsider@example.com"
            assert added["user_id"] == ctx["outsider_id"]
            assert added["project_id"] == ctx["project_id"]
            db = TestSessionLocal()
            try:
                row = db.get(ProjectMember, uuid.UUID(added["id"]))
                assert row is not None and row.role == Role.VIEWER
            finally:
                db.close()

    _run(_body())


def test_add_member_by_user_id_and_role_change(monkeypatch):
    ctx = _setup_users_and_project(monkeypatch)
    _as_mcp_user(monkeypatch, ctx["owner_email"])

    async def _body():
        async with create_connected_server_and_client_session(mcp._mcp_server) as session:
            await session.initialize()
            # New member by user_id.
            added = (await _call(session, "add_project_member", {
                "project_id": ctx["project_id"],
                "user_id": ctx["outsider_id"],
                "role": "EDITOR"}))["member"]
            assert added["role"] == "EDITOR"
            assert added["email"] == "members-outsider@example.com"
            # Same member, different role: a role change, not a new row.
            changed = (await _call(session, "add_project_member", {
                "project_id": ctx["project_id"],
                "user_id": ctx["outsider_id"],
                "role": "VIEWER"}))["member"]
            assert changed["id"] == added["id"]
            assert changed["role"] == "VIEWER"

    _run(_body())


def test_add_member_by_editor_forbidden(monkeypatch):
    ctx = _setup_users_and_project(monkeypatch)
    _as_mcp_user(monkeypatch, ctx["editor_email"])

    async def _body():
        async with create_connected_server_and_client_session(mcp._mcp_server) as session:
            await session.initialize()
            err = await _call_err(session, "add_project_member", {
                "project_id": ctx["project_id"],
                "user_email": "members-outsider@example.com",
                "role": "VIEWER"})
            assert "forbidden" in err

    _run(_body())


def test_add_member_non_member_project_not_found(monkeypatch):
    ctx = _setup_users_and_project(monkeypatch)
    _as_mcp_user(monkeypatch, ctx["outsider_email"])

    async def _body():
        async with create_connected_server_and_client_session(mcp._mcp_server) as session:
            await session.initialize()
            err = await _call_err(session, "add_project_member", {
                "project_id": ctx["project_id"],
                "user_email": "members-reviewer@example.com",
                "role": "VIEWER"})
            assert "not_found" in err

    _run(_body())


def test_add_member_unknown_user_not_found(monkeypatch):
    ctx = _setup_users_and_project(monkeypatch)
    _as_mcp_user(monkeypatch, ctx["owner_email"])

    async def _body():
        async with create_connected_server_and_client_session(mcp._mcp_server) as session:
            await session.initialize()
            err = await _call_err(session, "add_project_member", {
                "project_id": ctx["project_id"],
                "user_email": "ghost@example.com",
                "role": "VIEWER"})
            assert "not_found" in err
            err = await _call_err(session, "add_project_member", {
                "project_id": ctx["project_id"],
                "user_id": str(uuid.uuid4()),
                "role": "VIEWER"})
            assert "not_found" in err
            # Exactly one of user_email / user_id is required.
            err = await _call_err(session, "add_project_member", {
                "project_id": ctx["project_id"], "role": "VIEWER"})
            assert "validation_error" in err

    _run(_body())


def test_add_member_same_role_conflict(monkeypatch):
    ctx = _setup_users_and_project(monkeypatch)
    _as_mcp_user(monkeypatch, ctx["owner_email"])

    async def _body():
        async with create_connected_server_and_client_session(mcp._mcp_server) as session:
            await session.initialize()
            # The reviewer is already a REVIEWER (see _setup).
            err = await _call_err(session, "add_project_member", {
                "project_id": ctx["project_id"],
                "user_email": ctx["reviewer_email"],
                "role": "REVIEWER"})
            assert "conflict" in err

    _run(_body())


def test_add_member_demote_last_owner_conflict(monkeypatch):
    ctx = _setup_users_and_project(monkeypatch)
    _as_mcp_user(monkeypatch, ctx["owner_email"])

    async def _body():
        async with create_connected_server_and_client_session(mcp._mcp_server) as session:
            await session.initialize()
            # The owner is the project's only OWNER (guard M2).
            err = await _call_err(session, "add_project_member", {
                "project_id": ctx["project_id"],
                "user_email": ctx["owner_email"],
                "role": "EDITOR"})
            assert "conflict" in err

    _run(_body())


def test_add_member_demote_owner_when_another_owner_exists(monkeypatch):
    ctx = _setup_users_and_project(monkeypatch)
    _as_mcp_user(monkeypatch, ctx["owner_email"])

    async def _body():
        async with create_connected_server_and_client_session(mcp._mcp_server) as session:
            await session.initialize()
            await _call(session, "add_project_member", {
                "project_id": ctx["project_id"],
                "user_email": ctx["outsider_email"],
                "role": "OWNER"})
            demoted = (await _call(session, "add_project_member", {
                "project_id": ctx["project_id"],
                "user_email": ctx["owner_email"],
                "role": "EDITOR"}))["member"]
            assert demoted["role"] == "EDITOR"
            db = TestSessionLocal()
            try:
                owners = db.execute(select(ProjectMember).where(
                    ProjectMember.project_id == uuid.UUID(ctx["project_id"]),
                    ProjectMember.role == Role.OWNER)).scalars().all()
                assert len(owners) == 1
                assert str(owners[0].user_id) == ctx["outsider_id"]
            finally:
                db.close()

    _run(_body())


def test_remove_last_owner_conflict(monkeypatch):
    ctx = _setup_users_and_project(monkeypatch)
    _as_mcp_user(monkeypatch, ctx["owner_email"])

    async def _body():
        async with create_connected_server_and_client_session(mcp._mcp_server) as session:
            await session.initialize()
            ids = await _member_ids(session, ctx["project_id"])
            err = await _call_err(session, "remove_project_member", {
                "project_id": ctx["project_id"],
                "member_id": ids[ctx["owner_email"]]})
            assert "conflict" in err

    _run(_body())


def test_remove_regular_member_ok(monkeypatch):
    ctx = _setup_users_and_project(monkeypatch)
    _as_mcp_user(monkeypatch, ctx["owner_email"])

    async def _body():
        async with create_connected_server_and_client_session(mcp._mcp_server) as session:
            await session.initialize()
            ids = await _member_ids(session, ctx["project_id"])
            removed = await _call(session, "remove_project_member", {
                "project_id": ctx["project_id"],
                "member_id": ids[ctx["reviewer_email"]]})
            assert removed["removed_member_id"] == ids[ctx["reviewer_email"]]
            db = TestSessionLocal()
            try:
                assert db.get(ProjectMember, uuid.UUID(ids[ctx["reviewer_email"]])) is None
                # The project still has its owner.
                assert db.get(Project, uuid.UUID(ctx["project_id"])) is not None
            finally:
                db.close()
            # Removing the same membership again is 404.
            err = await _call_err(session, "remove_project_member", {
                "project_id": ctx["project_id"],
                "member_id": ids[ctx["reviewer_email"]]})
            assert "not_found" in err

    _run(_body())


def test_remove_member_by_editor_forbidden_and_non_member_not_found(monkeypatch):
    ctx = _setup_users_and_project(monkeypatch)

    async def _body():
        async with create_connected_server_and_client_session(mcp._mcp_server) as session:
            await session.initialize()
            _as_mcp_user(monkeypatch, ctx["editor_email"])
            ids = await _member_ids(session, ctx["project_id"])
            err = await _call_err(session, "remove_project_member", {
                "project_id": ctx["project_id"],
                "member_id": ids[ctx["reviewer_email"]]})
            assert "forbidden" in err
            # A non-member cannot even learn the project exists.
            _as_mcp_user(monkeypatch, ctx["outsider_email"])
            err = await _call_err(session, "remove_project_member", {
                "project_id": ctx["project_id"],
                "member_id": ids[ctx["reviewer_email"]]})
            assert "not_found" in err

    _run(_body())


def test_list_members_returns_emails_and_roles(monkeypatch):
    ctx = _setup_users_and_project(monkeypatch)
    _as_mcp_user(monkeypatch, ctx["editor_email"])  # any member may read

    async def _body():
        async with create_connected_server_and_client_session(mcp._mcp_server) as session:
            await session.initialize()
            listed = (await _call(session, "list_project_members", {
                "project_id": ctx["project_id"]}))["members"]
            by_email = {m["email"]: m["role"] for m in listed}
            assert by_email == {
                ctx["owner_email"]: "OWNER",
                ctx["reviewer_email"]: "REVIEWER",
                ctx["editor_email"]: "EDITOR",
            }
            assert all(m["user_id"] and m["project_id"] == ctx["project_id"]
                       for m in listed)

    _run(_body())


def test_list_members_non_member_not_found(monkeypatch):
    ctx = _setup_users_and_project(monkeypatch)
    _as_mcp_user(monkeypatch, ctx["outsider_email"])

    async def _body():
        async with create_connected_server_and_client_session(mcp._mcp_server) as session:
            await session.initialize()
            err = await _call_err(session, "list_project_members", {
                "project_id": ctx["project_id"]})
            assert "not_found" in err

    _run(_body())
