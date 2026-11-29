"""Tests for P1: Redis-backed shared session store on MCP streamable-HTTP."""
from __future__ import annotations

import json

import fakeredis
import pytest
from starlette.testclient import TestClient

from app.main import app as fastapi_app
from app.mcp import session_store
from tests.conftest import auth_headers, make_project, register_user

MCP_ACCEPT = "application/json, text/event-stream"


def _rpc_payload(resp) -> dict:
    text = resp.text.strip()
    if text.startswith("data:"):
        payloads = [
            json.loads(line[len("data:"):].strip())
            for line in text.splitlines()
            if line.startswith("data:")
        ]
        assert payloads, f"no SSE payload in response: {resp.text!r}"
        return payloads[0]
    return resp.json()


def _init_body(rpc_id: int = 1) -> dict:
    return {
        "jsonrpc": "2.0",
        "id": rpc_id,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-03-26",
            "capabilities": {},
            "clientInfo": {"name": "p1-test-client", "version": "1.0"},
        },
    }


def _make_user_headers(client) -> dict:
    user, pw = register_user(client)
    return auth_headers(client, user["email"], pw)


@pytest.fixture
def fake_redis():
    client = fakeredis.FakeRedis(decode_responses=True)
    session_store.set_test_client(client)
    try:
        yield client
    finally:
        session_store.clear_test_client()


def test_multiprocess_session_survives_process_restart(client, fake_redis):
    """P1 acceptance: two independent MCP processes share one Redis session;
    shutting down process 1 mid-session does not drop the client session."""
    owner_auth = _make_user_headers(client)
    headers = {**owner_auth, "Accept": MCP_ACCEPT}
    proj = make_project(client, owner_auth)

    # Process 1 handles initialize and persists the session in Redis
    with TestClient(fastapi_app) as proc1:
        init_resp = proc1.post("/mcp", json=_init_body(), headers=headers)
        assert init_resp.status_code == 200, init_resp.text
        session_id = init_resp.headers.get("mcp-session-id")
        assert session_id, "expected mcp-session-id header on initialize"

    # Process 1 is now completely shut down; verify session remains in Redis
    stored = fake_redis.get(f"gde:mcp:session:{session_id}")
    assert stored is not None
    assert fake_redis.ttl(f"gde:mcp:session:{session_id}") > 0

    # Process 2 (fresh lifespan + StreamableHTTPSessionManager) serves the same session
    with TestClient(fastapi_app) as proc2:
        call_headers = {**headers, "mcp-session-id": session_id}
        call_resp = proc2.post(
            "/mcp",
            json={
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {"name": "list_projects", "arguments": {}},
            },
            headers=call_headers,
        )
        assert call_resp.status_code == 200, call_resp.text
        assert call_resp.headers.get("mcp-session-id") == session_id
        payload = _rpc_payload(call_resp)
        items = json.loads(payload["result"]["content"][0]["text"])["projects"]
        assert any(p["id"] == proj["id"] for p in items)


def test_cross_user_session_isolation(client, fake_redis):
    """Another user cannot use or delete User A's mcp-session-id."""
    auth_a = _make_user_headers(client)
    auth_b = _make_user_headers(client)

    init_resp = client.post(
        "/mcp",
        json=_init_body(),
        headers={**auth_a, "Accept": MCP_ACCEPT},
    )
    assert init_resp.status_code == 200, init_resp.text
    session_id = init_resp.headers["mcp-session-id"]

    # User B tries to use User A's session -> 404
    hijack_resp = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        headers={**auth_b, "Accept": MCP_ACCEPT, "mcp-session-id": session_id},
    )
    assert hijack_resp.status_code == 404

    # User B tries to terminate User A's session -> 404
    del_resp = client.delete(
        "/mcp",
        headers={**auth_b, "mcp-session-id": session_id},
    )
    assert del_resp.status_code == 404
    assert fake_redis.get(f"gde:mcp:session:{session_id}") is not None


def test_delete_terminates_session_across_processes(client, fake_redis):
    """DELETE /mcp with mcp-session-id removes the session from Redis."""
    owner_auth = _make_user_headers(client)
    headers = {**owner_auth, "Accept": MCP_ACCEPT}

    init_resp = client.post("/mcp", json=_init_body(), headers=headers)
    assert init_resp.status_code == 200
    session_id = init_resp.headers["mcp-session-id"]

    del_resp = client.delete(
        "/mcp", headers={**owner_auth, "mcp-session-id": session_id}
    )
    assert del_resp.status_code == 200
    assert del_resp.json()["status"] == "terminated"

    # Subsequent call with terminated session fails with 404
    after_resp = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 3, "method": "tools/list", "params": {}},
        headers={**headers, "mcp-session-id": session_id},
    )
    assert after_resp.status_code == 404


def test_unknown_session_returns_404(client, fake_redis):
    owner_auth = _make_user_headers(client)
    resp = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
        headers={
            **owner_auth,
            "Accept": MCP_ACCEPT,
            "mcp-session-id": "does-not-exist",
        },
    )
    assert resp.status_code == 404


def test_fail_closed_when_redis_unavailable(client):
    """If Redis raises during session validation, return 503 instead of bypassing."""
    class BrokenRedis:
        def get(self, _key):
            raise RuntimeError("redis connection lost")

    owner_auth = _make_user_headers(client)
    session_store.set_test_client(BrokenRedis())
    try:
        resp = client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
            headers={
                **owner_auth,
                "Accept": MCP_ACCEPT,
                "mcp-session-id": "some-session",
            },
        )
        assert resp.status_code == 503
    finally:
        session_store.clear_test_client()
import pytest
from starlette.testclient import TestClient

from app.main import app as fastapi_app
from app.mcp import session_store
from tests.conftest import auth_headers, make_project, register_user

MCP_ACCEPT = "application/json, text/event-stream"


def _rpc_payload(resp) -> dict:
    text = resp.text.strip()
    if text.startswith("data:"):
        payloads = [
            json.loads(line[len("data:"):].strip())
            for line in text.splitlines()
            if line.startswith("data:")
        ]
        assert payloads, f"no SSE payload in response: {resp.text!r}"
        return payloads[0]
    return resp.json()


def _init_body(rpc_id: int = 1) -> dict:
    return {
        "jsonrpc": "2.0",
        "id": rpc_id,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-03-26",
            "capabilities": {},
            "clientInfo": {"name": "p1-test-client", "version": "1.0"},
        },
    }


@pytest.fixture
def fake_redis():
    client = fakeredis.FakeRedis(decode_responses=True)
    session_store.set_test_client(client)
    try:
        yield client
    finally:
        session_store.clear_test_client()


def test_multiprocess_session_survives_process_restart(client, fake_redis):
    """P1 acceptance: two independent MCP processes share one Redis session;
    shutting down process 1 mid-session does not drop the client session."""
    token = register_user(client, "p1_owner@example.com")
    headers = {**auth_headers(token), "Accept": MCP_ACCEPT}
    proj = make_project(client, token, name="P1 Shared Session Project")

    # Process 1 handles initialize and persists the session in Redis
    with TestClient(fastapi_app) as proc1:
        init_resp = proc1.post("/mcp", json=_init_body(), headers=headers)
        assert init_resp.status_code == 200, init_resp.text
        session_id = init_resp.headers.get("mcp-session-id")
        assert session_id, "expected mcp-session-id header on initialize"

    # Process 1 is now completely shut down; verify session remains in Redis
    stored = fake_redis.get(f"gde:mcp:session:{session_id}")
    assert stored is not None
    assert fake_redis.ttl(f"gde:mcp:session:{session_id}") > 0

    # Process 2 (fresh lifespan + StreamableHTTPSessionManager) serves the same session
    with TestClient(fastapi_app) as proc2:
        call_headers = {**headers, "mcp-session-id": session_id}
        call_resp = proc2.post(
            "/mcp",
            json={
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {"name": "list_projects", "arguments": {}},
            },
            headers=call_headers,
        )
        assert call_resp.status_code == 200, call_resp.text
        assert call_resp.headers.get("mcp-session-id") == session_id
        payload = _rpc_payload(call_resp)
        items = json.loads(payload["result"]["content"][0]["text"])["projects"]
        assert any(p["id"] == proj["id"] for p in items)


def test_cross_user_session_isolation(client, fake_redis):
    """Another user cannot use or delete User A's mcp-session-id."""
    token_a = register_user(client, "p1_user_a@example.com")
    token_b = register_user(client, "p1_user_b@example.com")

    init_resp = client.post(
        "/mcp",
        json=_init_body(),
        headers={**auth_headers(token_a), "Accept": MCP_ACCEPT},
    )
    assert init_resp.status_code == 200, init_resp.text
    session_id = init_resp.headers["mcp-session-id"]

    # User B tries to use User A's session -> 404
    hijack_resp = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        headers={**auth_headers(token_b), "Accept": MCP_ACCEPT, "mcp-session-id": session_id},
    )
    assert hijack_resp.status_code == 404

    # User B tries to terminate User A's session -> 404
    del_resp = client.delete(
        "/mcp",
        headers={**auth_headers(token_b), "mcp-session-id": session_id},
    )
    assert del_resp.status_code == 404
    assert fake_redis.get(f"gde:mcp:session:{session_id}") is not None


def test_delete_terminates_session_across_processes(client, fake_redis):
    """DELETE /mcp with mcp-session-id removes the session from Redis."""
    token = register_user(client, "p1_delete@example.com")
    headers = {**auth_headers(token), "Accept": MCP_ACCEPT}

    init_resp = client.post("/mcp", json=_init_body(), headers=headers)
    assert init_resp.status_code == 200
    session_id = init_resp.headers["mcp-session-id"]

    del_resp = client.delete(
        "/mcp", headers={**auth_headers(token), "mcp-session-id": session_id}
    )
    assert del_resp.status_code == 200
    assert del_resp.json()["status"] == "terminated"

    # Subsequent call with terminated session fails with 404
    after_resp = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 3, "method": "tools/list", "params": {}},
        headers={**headers, "mcp-session-id": session_id},
    )
    assert after_resp.status_code == 404


def test_unknown_session_returns_404(client, fake_redis):
    token = register_user(client, "p1_unknown@example.com")
    resp = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
        headers={
            **auth_headers(token),
            "Accept": MCP_ACCEPT,
            "mcp-session-id": "does-not-exist",
        },
    )
    assert resp.status_code == 404


def test_fail_closed_when_redis_unavailable(client):
    """If Redis raises during session validation, return 503 instead of bypassing."""
    class BrokenRedis:
        def get(self, _key):
            raise RuntimeError("redis connection lost")

    token = register_user(client, "p1_broken@example.com")
    session_store.set_test_client(BrokenRedis())
    try:
        resp = client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
            headers={
                **auth_headers(token),
                "Accept": MCP_ACCEPT,
                "mcp-session-id": "some-session",
            },
        )
        assert resp.status_code == 503
    finally:
        session_store.clear_test_client()
