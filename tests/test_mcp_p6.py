"""P6 agent tokens (MCP-only credentials).

Covers the service layer (``app/services/agent_token_service.py``),
the tool inventory / scope classification in ``app/mcp/server.py``,
scope enforcement via the ``current_mcp_token_id`` ContextVar, and
the HTTP bearer path in ``app/mcp/http.py`` (raw JSON-RPC):

- create / list / revoke / rotate, hash-only storage, secret shown
  once, scope normalisation (``write`` implies ``read``);
- validation + conflict errors; authenticate refuses unknown /
  revoked / expired secrets and other users' tokens;
- inventory: WRITE_TOOLS is exactly the 41 write tools of the 70
  (R1.5-MCP added list_dead_letters [read] + requeue_dead_letter
  and reconcile_stale_running [write]; M8 added get_progress [read]
  + request_cancel [write]; R1.8 added bulk_job_action [write];
  R5 added 5 read + 2 write tools; R1.2+R1.3 added 2 read tools;
  R2.3 added revalidate_template_documents [write] +
  get_template_impact [read]).
- scope enforcement: a read-scoped token may call read tools but
  gets ``[forbidden]`` on write tools; a write-scoped token passes;
  a revoked token id gets ``[unauthorized]``.
- HTTP: unknown / revoked / expired ``gde_`` bearer -> 401 at the
  edge; a valid token initializes a session, calls read tools, is
  refused ``[forbidden]`` on write tools; rotation invalidates the
  old secret immediately; ``last_used_at`` advances on auth.

Tokens are MCP-HTTP only by design — no REST surface exists for
them, and these tests never touch the REST token endpoints (there
are none).
"""

from __future__ import annotations

import hashlib
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.domain.errors import ConflictError, NotFoundError, ValidationError
from app.mcp.auth import current_mcp_token_id, mcp_token_context
from app.mcp.server import WRITE_TOOLS
from app.models.agent_token import AgentToken
from app.models.document import Document
from app.models.user import User
from app.services import agent_token_service
from sse_starlette.sse import AppStatus
from tests.conftest import TestSessionLocal, auth_headers, register_user
from tests.test_mcp_batch import (
    _as_mcp_user, _call, _call_err, _owner_email, _run, _session_body,
)
from tests.test_mcp_http import (
    _call_tool, _call_tool_err, _initialize, _rpc, _rpc_payload, MCP_ACCEPT,
)
from tests.test_mcp_server import EXPECTED_TOOLS
from tests.test_phase3_generation import _create_doc, _setup_approved


@pytest.fixture(autouse=True)
def _reset_sse_exit_event():
    AppStatus.should_exit_event = None
    yield
    AppStatus.should_exit_event = None


def _load_user(email: str) -> User:
    with TestSessionLocal() as db:
        return db.execute(
            select(User).where(User.email == email)).scalar_one()


def _token_row(token_id: str) -> AgentToken:
    with TestSessionLocal() as db:
        return db.get(AgentToken, uuid.UUID(token_id))


def _setup_user(client):
    """Register a user; returns (email, password, User id)."""
    user, password = register_user(client)
    return user["email"], password, _load_user(user["email"]).id


def _user_in(db, user_id):
    return db.get(User, user_id)


# --- service: happy path ------------------------------------------------------

def test_p6_create_list_revoke_rotate_service(client):
    email, _pw, user_id = _setup_user(client)
    with TestSessionLocal() as db:
        user = _user_in(db, user_id)
        token, secret = agent_token_service.create_token(
            db, user=user, name="ci-nightly", scopes=["write"],
            expires_in_days=30)
        assert secret.startswith("gde_")
        assert len(secret) > 20
        # Only the hash is stored; the prefix is the secret's head.
        assert token.token_hash == hashlib.sha256(secret.encode()).hexdigest()
        assert token.token_hash != secret
        assert token.token_prefix == secret[:12]
        # write implies read, stored sorted.
        assert token.scopes == ["read", "write"]
        assert token.expires_at is not None
        assert token.last_used_at is None
        assert token.revoked_at is None
        db.commit()
        token_id = token.id

    with TestSessionLocal() as db:
        user = _user_in(db, user_id)
        tokens = agent_token_service.list_tokens(db, user=user)
        assert [t.id for t in tokens] == [token_id]
        # Authentication works with the secret, and only with it.
        assert agent_token_service.authenticate_token(db, secret=secret) is not None
        assert agent_token_service.authenticate_token(db, secret="gde_nope") is None
        # Rotation: same name / scopes / expiry, new secret; the old
        # secret dies immediately.
        new_token, new_secret = agent_token_service.rotate_token(
            db, user=user, token_id=token_id)
        assert new_secret != secret
        assert new_secret.startswith("gde_")
        assert new_token.name == "ci-nightly"
        assert new_token.scopes == ["read", "write"]
        assert new_token.expires_at == token.expires_at
        assert agent_token_service.authenticate_token(db, secret=secret) is None
        assert agent_token_service.authenticate_token(db, secret=new_secret) is not None
        db.commit()
        assert _token_row(str(token_id)).revoked_at is not None
        new_id = new_token.id

    with TestSessionLocal() as db:
        user = _user_in(db, user_id)
        agent_token_service.revoke_token(db, user=user, token_id=new_id)
        db.commit()
    assert _token_row(str(new_id)).revoked_at is not None
    with TestSessionLocal() as db:
        assert agent_token_service.authenticate_token(db, secret=new_secret) is None


def test_p6_create_validates_inputs(client):
    email, _pw, user_id = _setup_user(client)
    with TestSessionLocal() as db:
        user = _user_in(db, user_id)
        for bad in ({"name": ""}, {"name": "x", "scopes": []},
                    {"name": "x", "scopes": ["admin"]},
                    {"name": "x", "scopes": ["read"], "expires_in_days": 0},
                    {"name": "x", "scopes": ["read"], "expires_in_days": -1}):
            kwargs = {"name": bad.get("name", "x"),
                      "scopes": bad.get("scopes", ["read"])}
            if "expires_in_days" in bad:
                kwargs["expires_in_days"] = bad["expires_in_days"]
            with pytest.raises(ValidationError):
                agent_token_service.create_token(db, user=user, **kwargs)
            db.rollback()


def test_p6_revoke_twice_and_rotate_revoked_conflict(client):
    email, _pw, user_id = _setup_user(client)
    with TestSessionLocal() as db:
        user = _user_in(db, user_id)
        token, _secret = agent_token_service.create_token(
            db, user=user, name="t", scopes=["read"])
        db.commit()
        token_id = token.id
        agent_token_service.revoke_token(db, user=user, token_id=token_id)
        db.commit()
        with pytest.raises(ConflictError):
            agent_token_service.revoke_token(db, user=user, token_id=token_id)
        db.rollback()
        with pytest.raises(ConflictError):
            agent_token_service.rotate_token(db, user=user, token_id=token_id)
        db.rollback()


def test_p6_authenticate_refuses_expired_and_other_users_token(client):
    email, _pw, user_id = _setup_user(client)
    other_email, _opw, other_id = _setup_user(client)
    with TestSessionLocal() as db:
        user = _user_in(db, user_id)
        other = _user_in(db, other_id)
        token, secret = agent_token_service.create_token(
            db, user=user, name="t", scopes=["read"])
        db.commit()
        token_id = token.id
        # Another user's token id is a 404 for get / revoke.
        with pytest.raises(NotFoundError):
            agent_token_service.get_token(db, user=other, token_id=token_id)
        db.rollback()
        with pytest.raises(NotFoundError):
            agent_token_service.revoke_token(db, user=other, token_id=token_id)
        db.rollback()
        # Force expiry in the past: authentication refuses it.
        db.get(AgentToken, token_id).expires_at = (
            datetime.now(timezone.utc) - timedelta(days=1))
        db.commit()
        assert agent_token_service.authenticate_token(db, secret=secret) is None


# --- inventory -----------------------------------------------------------------

def test_p6_write_tools_inventory():
    # P7 added one READ tool (get_tool_versions): 46 -> 47 total,
    # write tools unchanged at 31, read tools 15 -> 16.
    # R1.5-MCP added 3 tools (47 -> 50): 1 read + 2 write,
    # so write tools are 33 and read tools 17.
    # M8 added 2 tools (50 -> 52): 1 read (get_progress) + 1 write
    # (request_cancel), so write tools are 34 and read tools 18.
    # R1.8 added 1 write tool (52 -> 53): bulk_job_action, so write
    # tools are 35 and read tools stay 18.
    # R5 added 7 tools (53 -> 60): 5 read (finding analytics,
    # approval latency, audit export, template lifecycle,
    # migration guide) + 2 write (deprecate, retire), so write
    # tools are 37 and read tools 23.
    # R1.2+R1.3 added 2 read tools (60 -> 62): priority queue
    # depths + job DAG report, so write tools stay 37 and read
    # tools are 25.
    # R2.3 added 2 tools (62 -> 64): 1 write
    # (revalidate_template_documents) + 1 read
    # (get_template_impact), so write tools are 38 and read
    # tools are 26.
    # R2.5 added 2 tools (64 -> 66): 1 write
    # (resolve_revision_task) + 1 read
    # (list_revision_tasks), so write tools are 39 and read
    # tools are 27.
    # R2.6 added 4 tools (66 -> 70): 2 write (render_prompt,
    # submit_prompt_qc) + 2 read (list/get_prompt_variant), so
    # write tools are 41 and read tools are 29.
    assert len(EXPECTED_TOOLS) == 70
    assert WRITE_TOOLS <= EXPECTED_TOOLS
    assert len(WRITE_TOOLS) == 41
    assert len(EXPECTED_TOOLS - WRITE_TOOLS) == 29
    # Spot checks both ways.
    for name in ("create_agent_token", "revoke_agent_token",
                 "rotate_agent_token", "generate_document", "run_validation",
                 "subscribe_to_job", "create_export", "submit_review",
                 "requeue_dead_letter", "reconcile_stale_running",
                 "request_cancel", "bulk_job_action",
                 "deprecate_template_version", "retire_template_version"):
        assert name in WRITE_TOOLS, name
    for name in ("list_agent_tokens", "get_job", "list_projects",
                 "get_document", "list_subscriptions", "list_findings",
                 "list_dead_letters", "get_progress",
                 "get_finding_analytics", "get_approval_latency",
                 "export_audit_trail", "get_template_lifecycle",
                 "get_template_migration_guide"):
        assert name not in WRITE_TOOLS, name


# --- scope enforcement via the ContextVar (in-memory MCP) ----------------------

def _make_token(client, monkeypatch, *, scopes, owner_email=None):
    """Create a token for the project owner via the MCP tool; returns
    (token_id, secret)."""
    headers, project, plan = _setup_approved(client)
    owner = owner_email or _owner_email(project["id"])
    _as_mcp_user(monkeypatch, owner)

    async def body(session):
        out = await _call(session, "create_agent_token", {
            "name": "test-token", "scopes": scopes})
        assert out["secret"].startswith("gde_")
        assert "secret" not in out["agent_token"]
        assert "token_hash" not in out["agent_token"]
        return out["agent_token"]["id"], out["secret"]

    token_id, secret = _run(_session_body(body))
    return project, plan, token_id, secret


def test_p6_mcp_token_tools_crud(client, monkeypatch):
    project, plan, token_id, secret = _make_token(
        client, monkeypatch, scopes=["read"])

    async def body(session):
        out = await _call(session, "list_agent_tokens", {})
        assert [t["id"] for t in out["agent_tokens"]] == [token_id]
        out = await _call(session, "revoke_agent_token", {"token_id": token_id})
        assert out["agent_token"]["revoked_at"] is not None
        # A second revoke is a conflict.
        err = await _call_err(session, "revoke_agent_token", {"token_id": token_id})
        assert "[conflict]" in err
        return True

    assert _run(_session_body(body))
    with TestSessionLocal() as db:
        assert agent_token_service.authenticate_token(db, secret=secret) is None


def test_p6_read_token_can_read_but_not_write(client, monkeypatch):
    project, plan, token_id, secret = _make_token(
        client, monkeypatch, scopes=["read"])
    doc = _create_doc(client, _setup_headers(client, project), plan, "N001")

    async def body(session):
        # Read tools pass under a read-scoped token.
        out = await _call(session, "list_projects", {})
        assert any(p["id"] == project["id"] for p in out["projects"])
        # A write tool is refused before the service runs.
        err = await _call_err(session, "generate_document", {
            "document_id": doc["id"]})
        assert "[forbidden]" in err
        assert "read-only" in err
        return True

    with mcp_token_context(uuid.UUID(token_id)):
        assert _run(_session_body(body))
    # No revision was created by the refused call.
    with TestSessionLocal() as db:
        assert db.get(Document, uuid.UUID(doc["id"])).current_revision_id is None


def test_p6_write_token_can_write(client, monkeypatch):
    project, plan, token_id, secret = _make_token(
        client, monkeypatch, scopes=["write"])
    headers = _setup_headers(client, project)
    doc = _create_doc(client, headers, plan, "N001")

    async def body(session):
        out = await _call(session, "generate_document", {
            "document_id": doc["id"], "run_async": False})
        assert out["revision"] is not None
        return True

    with mcp_token_context(uuid.UUID(token_id)):
        assert _run(_session_body(body))


def test_p6_revoked_token_id_is_unauthorized(client, monkeypatch):
    project, plan, token_id, secret = _make_token(
        client, monkeypatch, scopes=["write"])
    with TestSessionLocal() as db:
        user = _user_in(db, _load_user(_owner_email(project["id"])).id)
        agent_token_service.revoke_token(db, user=user, token_id=uuid.UUID(token_id))
        db.commit()

    async def body(session):
        err = await _call_err(session, "list_projects", {})
        assert "[unauthorized]" in err
        return True

    with mcp_token_context(uuid.UUID(token_id)):
        assert _run(_session_body(body))


def _setup_headers(client, project):
    """REST headers for the project's owner (used to seed docs)."""
    owner_email = _owner_email(project["id"])
    return auth_headers(client, owner_email, "Password123!")


# --- HTTP bearer path (raw JSON-RPC) -------------------------------------------

def _http_token_headers(secret: str) -> dict:
    return {"Authorization": f"Bearer {secret}"}


def test_p6_http_unknown_token_401(client, monkeypatch):
    resp = _rpc(client, {
        "jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": "2025-03-26", "capabilities": {},
                   "clientInfo": {"name": "test", "version": "0"}}},
        _http_token_headers("gde_this-token-does-not-exist"))
    assert resp.status_code == 401, resp.text
    assert resp.json()["detail"] == "invalid agent token"


def test_p6_http_token_flow_read_ok_write_forbidden(client, monkeypatch):
    project, plan, token_id, secret = _make_token(
        client, monkeypatch, scopes=["read"])
    headers = _http_token_headers(secret)
    session_id = _initialize(client, headers)
    out = _call_tool(client, headers, session_id, "list_projects", {})
    assert any(p["id"] == project["id"] for p in out["projects"])
    doc = _create_doc(client, _setup_headers(client, project), plan, "N001")
    err = _call_tool_err(client, headers, session_id, "generate_document",
                         {"document_id": doc["id"]})
    assert "[forbidden]" in err
    # last_used_at advanced on the authenticated requests.
    assert _token_row(token_id).last_used_at is not None


def test_p6_http_write_token_can_generate(client, monkeypatch):
    project, plan, token_id, secret = _make_token(
        client, monkeypatch, scopes=["write"])
    headers = _http_token_headers(secret)
    session_id = _initialize(client, headers)
    doc = _create_doc(client, _setup_headers(client, project), plan, "N001")
    out = _call_tool(client, headers, session_id, "generate_document",
                     {"document_id": doc["id"], "run_async": False})
    assert out["revision"] is not None


def test_p6_http_revoke_then_401_and_rotate(client, monkeypatch):
    project, plan, token_id, secret = _make_token(
        client, monkeypatch, scopes=["read"])
    # Revoke via the MCP tool, then the bearer is refused at the edge.
    _as_mcp_user(monkeypatch, _owner_email(project["id"]))

    async def revoke(session):
        await _call(session, "revoke_agent_token", {"token_id": token_id})
        return True

    assert _run(_session_body(revoke))
    resp = _rpc(client, {
        "jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": "2025-03-26", "capabilities": {},
                   "clientInfo": {"name": "test", "version": "0"}}},
        _http_token_headers(secret))
    assert resp.status_code == 401, resp.text

    # Rotating the revoked token must fail with a conflict.
    async def rotate_revoked(session):
        err = await _call_err(session, "rotate_agent_token", {"token_id": token_id})
        assert "[conflict]" in err
        return True

    assert _run(_session_body(rotate_revoked))
    _project2, _plan2, token2_id, secret2 = _make_token(
        client, monkeypatch, scopes=["read"])

    async def rotate2(session):
        out = await _call(session, "rotate_agent_token", {"token_id": token2_id})
        return out["secret"]

    new_secret = _run(_session_body(rotate2))
    assert new_secret != secret2
    resp = _rpc(client, {
        "jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": "2025-03-26", "capabilities": {},
                   "clientInfo": {"name": "test", "version": "0"}}},
        _http_token_headers(secret2))
    assert resp.status_code == 401, resp.text
    session_id = _initialize(client, _http_token_headers(new_secret))
    out = _call_tool(client, _http_token_headers(new_secret), session_id,
                     "list_projects", {})
    assert out["projects"], out


def test_p6_http_expired_token_401(client, monkeypatch):
    project, plan, token_id, secret = _make_token(
        client, monkeypatch, scopes=["read"], )
    with TestSessionLocal() as db:
        db.get(AgentToken, uuid.UUID(token_id)).expires_at = (
            datetime.now(timezone.utc) - timedelta(days=1))
        db.commit()
    resp = _rpc(client, {
        "jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": "2025-03-26", "capabilities": {},
                   "clientInfo": {"name": "test", "version": "0"}}},
        _http_token_headers(secret))
    assert resp.status_code == 401, resp.text
