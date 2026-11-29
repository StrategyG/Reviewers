"""Tests for P3 (tool timeouts + async fallback) and P6 (scoped MCP agent credentials)."""
from __future__ import annotations

import time
import uuid

import fakeredis
import pytest

from app.domain.errors import ForbiddenError, UnauthorizedError
from app.mcp.credentials import (
    AgentScope,
    clear_test_client,
    credential_store,
    require_tool_scope,
    set_test_client,
)
from app.mcp.timeouts import (
    McpToolTimeoutError,
    run_generation_with_async_fallback,
    run_with_timeout,
)


@pytest.fixture(autouse=True)
def _clean_credentials_state():
    credential_store.reset()
    clear_test_client()
    yield
    credential_store.reset()
    clear_test_client()


def test_p3_tool_timeout_does_not_block_past_limit():
    start = time.monotonic()
    with pytest.raises(McpToolTimeoutError) as exc_info:
        run_with_timeout(
            time.sleep, 0.5, timeout_seconds=0.05, tool_name="generate_document"
        )
    elapsed = time.monotonic() - start
    assert exc_info.value.code == "tool_timeout"
    assert elapsed < 0.35


def test_p3_timed_out_generation_falls_back_to_recoverable_async_job():
    enqueued_job_id = str(uuid.uuid4())
    fallback_called = False

    def _enqueue_batch():
        nonlocal fallback_called
        fallback_called = True
        return {"id": enqueued_job_id, "status": "QUEUED"}

    outcome = run_generation_with_async_fallback(
        lambda: time.sleep(0.5),
        on_timeout_enqueue=_enqueue_batch,
        timeout_seconds=0.05,
        tool_name="generate_document",
    )

    assert fallback_called is True
    assert outcome["mode"] == "async_fallback"
    assert outcome["timed_out"] is True
    assert outcome["recoverable"] is True
    assert outcome["job_id"] == enqueued_job_id
    assert outcome["job"]["status"] == "QUEUED"


def test_p3_fast_generation_completes_synchronously():
    fallback_called = False

    def _enqueue_batch():
        nonlocal fallback_called
        fallback_called = True
        return {"id": "should-not-be-used"}

    outcome = run_generation_with_async_fallback(
        lambda: {"revision": {"version": 1}},
        on_timeout_enqueue=_enqueue_batch,
        timeout_seconds=1.0,
    )

    assert fallback_called is False
    assert outcome["mode"] == "sync"
    assert outcome["timed_out"] is False
    assert outcome["result"]["revision"]["version"] == 1


def test_p6_read_scoped_token_allowed_for_reads_and_blocked_for_writes():
    issued = credential_store.issue_agent_token(
        user_id=str(uuid.uuid4()),
        agent_id="researcher-agent-1",
        scopes=[AgentScope.READ],
    )
    claims = credential_store.verify_agent_token(issued.token)
    assert claims.agent_id == "researcher-agent-1"

    # Read tools allowed
    require_tool_scope(claims, "list_projects")
    require_tool_scope(claims, "get_document")
    require_tool_scope(claims, "check_plan_consistency")

    # Write and admin tools denied
    for write_tool in ("generate_document", "revise_document", "create_project", "add_project_member"):
        with pytest.raises(ForbiddenError):
            require_tool_scope(claims, write_tool)


def test_p6_revoked_token_gets_unauthorized_with_fakeredis():
    fake = fakeredis.FakeRedis(decode_responses=True)
    set_test_client(fake)

    issued = credential_store.issue_agent_token(
        user_id=str(uuid.uuid4()),
        agent_id="writer-agent-1",
        scopes=[AgentScope.WRITE],
    )
    claims = credential_store.verify_agent_token(issued.token)
    assert claims.jti == issued.claims.jti

    assert credential_store.revoke_token(issued.claims.jti, reason="compromised") is True
    assert fake.get(f"gde:mcp:revoked:{issued.claims.jti}") == "compromised"

    with pytest.raises(UnauthorizedError, match="revoked"):
        credential_store.verify_agent_token(issued.token)


def test_p6_rotate_agent_token_revokes_old_and_activates_new():
    uid = str(uuid.uuid4())
    first = credential_store.issue_agent_token(
        user_id=uid,
        agent_id="reviewer-agent-1",
        scopes=[AgentScope.READ],
    )
    rotated = credential_store.rotate_agent_token(
        first.claims.jti,
        user_id=uid,
        agent_id="reviewer-agent-1",
    )

    assert rotated.claims.jti != first.claims.jti
    with pytest.raises(UnauthorizedError, match="revoked"):
        credential_store.verify_agent_token(first.token)

    verified = credential_store.verify_agent_token(rotated.token)
    assert verified.agent_id == "reviewer-agent-1"
    assert verified.scopes == (AgentScope.READ,)


def test_p6_explicit_allowed_tools_enforces_least_privilege():
    issued = credential_store.issue_agent_token(
        user_id=str(uuid.uuid4()),
        agent_id="narrow-agent",
        scopes=[AgentScope.WRITE],
        allowed_tools=["list_projects", "get_job"],
    )
    claims = credential_store.verify_agent_token(issued.token)
    require_tool_scope(claims, "list_projects")
    require_tool_scope(claims, "get_job")
    with pytest.raises(ForbiddenError):
        require_tool_scope(claims, "generate_document")
