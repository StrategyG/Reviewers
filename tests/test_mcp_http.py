"""MCP streamable-HTTP transport tests — real HTTP JSON-RPC over /mcp.

Stateful transport (P1): a client initializes once, keeps the
``mcp-session-id`` from the response header, and sends it on every
later request; GET opens the long-lived SSE stream for
server-initiated notifications (P2). POST responses are SSE
(``json_response=False``), parsed by ``_rpc_payload``.

Runs against ``gde_test`` through the ``client`` fixture (TestClient
with lifespan, so the session manager is owned by the lifespan).
Two call styles are covered:

- raw JSON-RPC POSTs via TestClient, session-aware;
- the REAL MCP client (``mcp.client.streamable_http`` +
  ``httpx.ASGITransport``), which runs the app without lifespan and
  therefore exercises the lazily-started session manager.

Push delivery over HTTP (a job event reaching a subscribed
client's SSE stream) is covered by the live smoke script
(``/tmp/gde-p1p2-live-smoke.py`` — two real uvicorn processes +
real Redis), not here: the test env has no Redis, so the event
store and the fan-out loop degrade by design. The delivery path
itself is covered at the session level in
``tests/test_mcp_subscriptions.py``. The GET SSE stream itself is
also covered by the live smoke: neither Starlette's TestClient
nor httpx's ASGITransport can hold an infinite SSE response open
in-process — both await the ASGI app's return — so a pytest GET
test would block forever (verified 29 Nov 2026).

``sse_starlette`` keeps a module-global ``asyncio.Event``
(``AppStatus.should_exit_event``) bound to the first event loop
that waits on it; TestClient creates a fresh portal loop per
client, so the autouse fixture below resets it before every test.
Test-only workaround; production (uvicorn, one loop per process)
never hits it.
"""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest
from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamablehttp_client
from sse_starlette.sse import AppStatus

from app.main import app as fastapi_app
from tests.conftest import auth_headers, make_project, register_user

# The SDK rejects a POST whose Accept header lacks BOTH media types.
MCP_ACCEPT = "application/json, text/event-stream"


@pytest.fixture(autouse=True)
def _reset_sse_exit_event():
    """Clear sse_starlette's loop-bound global event (see docstring)."""
    AppStatus.should_exit_event = None
    yield
    AppStatus.should_exit_event = None


# --- helpers ---------------------------------------------------------------

def _rpc_payload(resp) -> dict:
    """The single JSON-RPC object the transport answers a POST with.

    POSTs are answered as SSE (``json_response=False``): the body is
    ``id: ...`` / ``event: ...`` / ``data: {...}`` lines; the first
    data line is the response. A plain JSON body (auth errors) is
    parsed as JSON.
    """
    if resp.headers.get("content-type", "").startswith("text/event-stream"):
        payloads = [
            json.loads(line[len("data:"):].strip())
            for line in resp.text.splitlines() if line.startswith("data:")
        ]
        assert payloads, f"no SSE payload in response: {resp.text!r}"
        return payloads[0]
    return resp.json()


def _rpc(client, body: dict, headers: dict | None = None,
         session_id: str | None = None):
    hdrs = {"Accept": MCP_ACCEPT}
    if headers:
        hdrs.update(headers)
    if session_id is not None:
        hdrs["mcp-session-id"] = session_id
    return client.post("/mcp", json=body, headers=hdrs)


def _initialize(client, headers: dict) -> str:
    """Raw initialize; returns the session id from the response header."""
    resp = _rpc(client, {
        "jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": "2025-03-26", "capabilities": {},
                   "clientInfo": {"name": "test", "version": "0"}}}, headers)
    assert resp.status_code == 200, resp.text
    assert _rpc_payload(resp)["result"]["protocolVersion"] == "2025-03-26"
    session_id = resp.headers.get("mcp-session-id")
    assert session_id, f"no mcp-session-id in initialize response: {resp.headers!r}"
    return session_id


def _tool_result(client, headers: dict, session_id: str, name: str,
                 args: dict, rpc_id: int = 1) -> dict:
    resp = _rpc(client, {
        "jsonrpc": "2.0", "id": rpc_id, "method": "tools/call",
        "params": {"name": name, "arguments": args},
    }, headers, session_id=session_id)
    assert resp.status_code == 200, resp.text
    payload = _rpc_payload(resp)
    assert "result" in payload, f"no result in payload: {payload!r}"
    return payload["result"]


def _call_tool(client, headers: dict, session_id: str, name: str, args: dict) -> dict:
    result = _tool_result(client, headers, session_id, name, args)
    assert result.get("isError") is False, result
    assert result["content"], result
    return json.loads(result["content"][0]["text"])


def _call_tool_err(client, headers: dict, session_id: str, name: str, args: dict) -> str:
    result = _tool_result(client, headers, session_id, name, args)
    assert result.get("isError") is True, result
    assert result["content"], result
    return result["content"][0]["text"]


def _setup_two_users(client):
    """Register owner + outsider, owner creates a project. Returns
    (owner, owner_headers, outsider, outsider_headers, project)."""
    owner, owner_pw = register_user(client)
    owner_headers = auth_headers(client, owner["email"], owner_pw)
    outsider, outsider_pw = register_user(client)
    outsider_headers = auth_headers(client, outsider["email"], outsider_pw)
    project = make_project(client, owner_headers)
    return owner, owner_headers, outsider, outsider_headers, project


# --- tests -----------------------------------------------------------------

def test_no_token_401(client):
    resp = _rpc(client, {
        "jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": "2025-03-26", "capabilities": {},
                   "clientInfo": {"name": "test", "version": "0"}}})
    assert resp.status_code == 401, resp.text
    assert resp.json()["detail"] == "missing bearer token"


def test_invalid_token_401(client):
    resp = _rpc(client, {
        "jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": "2025-03-26", "capabilities": {},
                   "clientInfo": {"name": "test", "version": "0"}}},
        {"Authorization": "Bearer not-a-real-token"})
    assert resp.status_code == 401, resp.text
    assert resp.json()["detail"] == "invalid access token"


def test_get_without_token_401(client):
    resp = client.get("/mcp", headers={"Accept": "text/event-stream"})
    assert resp.status_code == 401, resp.text


def test_list_projects_via_raw_rpc_as_jwt_user(client):
    _owner, owner_headers, _outsider, outsider_headers, project = _setup_two_users(client)
    session_id = _initialize(client, owner_headers)
    data = _call_tool(client, owner_headers, session_id, "list_projects", {})
    ids = [p["id"] for p in data["projects"]]
    assert project["id"] in ids
    # The actor is the JWT user: get_project on their own project works.
    got = _call_tool(client, owner_headers, session_id, "get_project",
                     {"project_id": project["id"]})
    assert got["project"]["name"] == project["name"]


def test_isolation_second_user_gets_not_found(client):
    _owner, owner_headers, outsider, outsider_headers, project = _setup_two_users(client)
    owner_session = _initialize(client, owner_headers)
    outsider_session = _initialize(client, outsider_headers)
    # The outsider is not a member: 404, and no project data leaks.
    err = _call_tool_err(client, outsider_headers, outsider_session, "get_project",
                         {"project_id": project["id"]})
    assert "not_found" in err
    assert project["id"] not in err
    # ... and the outsider's own project list is empty.
    data = _call_tool(client, outsider_headers, outsider_session, "list_projects", {})
    assert data["projects"] == []
    # The owner still sees their project (per-request actor, no leak
    # from the outsider's request into the next one).
    data = _call_tool(client, owner_headers, owner_session, "list_projects", {})
    assert [p["id"] for p in data["projects"]] == [project["id"]]


def test_member_tools_over_http_enforce_roles(client):
    _owner, owner_headers, outsider, outsider_headers, project = _setup_two_users(client)
    session_id = _initialize(client, owner_headers)
    outsider_session = _initialize(client, outsider_headers)
    # Owner adds the outsider as VIEWER over HTTP...
    added = _call_tool(client, owner_headers, session_id, "add_project_member", {
        "project_id": project["id"],
        "user_email": outsider["email"],
        "role": "VIEWER"})
    assert added["member"]["role"] == "VIEWER"
    # ...so the outsider can now read, but still cannot manage members.
    got = _call_tool(client, outsider_headers, outsider_session, "get_project",
                     {"project_id": project["id"]})
    assert got["project"]["id"] == project["id"]
    err = _call_tool_err(client, outsider_headers, outsider_session, "add_project_member", {
        "project_id": project["id"], "user_email": "x@example.com", "role": "VIEWER"})
    assert "forbidden" in err


def test_session_owner_binding(client):
    """A session id is bound to the user who created it (P1): another
    user's token cannot use it, and a made-up session id is rejected."""
    _owner, owner_headers, outsider, outsider_headers, project = _setup_two_users(client)
    owner_session = _initialize(client, owner_headers)
    # Outsider presents the owner's session id with their own token.
    resp = _rpc(client, {
        "jsonrpc": "2.0", "id": 2, "method": "tools/call",
        "params": {"name": "list_projects", "arguments": {}}},
        outsider_headers, session_id=owner_session)
    assert resp.status_code == 401, resp.text
    assert resp.json()["detail"] == "mcp session belongs to another user"
    # A session id that was never created is 401 too.
    resp = _rpc(client, {
        "jsonrpc": "2.0", "id": 3, "method": "tools/call",
        "params": {"name": "list_projects", "arguments": {}}},
        owner_headers, session_id="0" * 32)
    assert resp.status_code == 401, resp.text
    assert resp.json()["detail"] == "unknown mcp session; re-initialize"
    # The owner's own session still works afterwards.
    data = _call_tool(client, owner_headers, owner_session, "list_projects", {})
    assert [p["id"] for p in data["projects"]] == [project["id"]]


def test_delete_terminates_session(client):
    _owner, owner_headers, _outsider, _outsider_headers, _project = _setup_two_users(client)
    session_id = _initialize(client, owner_headers)
    resp = client.delete("/mcp", headers={**owner_headers,
                                          "mcp-session-id": session_id})
    assert resp.status_code in (200, 202, 204), resp.text
    # The session id is unusable afterwards (binding dropped, session
    # terminated): the client must re-initialize.
    resp = _rpc(client, {
        "jsonrpc": "2.0", "id": 2, "method": "tools/call",
        "params": {"name": "list_projects", "arguments": {}}},
        owner_headers, session_id=session_id)
    assert resp.status_code == 401, resp.text
    assert resp.json()["detail"] == "unknown mcp session; re-initialize"
    # And re-initializing works fine.
    _initialize(client, owner_headers)


def test_real_mcp_client_initialize_and_call_tool(client):
    owner, owner_pw = register_user(client)
    owner_headers = auth_headers(client, owner["email"], owner_pw)
    project = make_project(client, owner_headers)
    token = owner_headers["Authorization"].split(" ", 1)[1]

    async def _body():
        def _factory(headers, timeout, auth):
            # httpx.ASGITransport runs the app WITHOUT lifespan, so
            # this exercises the lazily-started session manager.
            return httpx.AsyncClient(
                transport=httpx.ASGITransport(app=fastapi_app),
                base_url="http://testserver",
                headers=headers, timeout=timeout, auth=auth,
            )

        async with streamablehttp_client(
            "http://testserver/mcp",
            headers={"Authorization": f"Bearer {token}"},
            httpx_client_factory=_factory,
        ) as (read_stream, write_stream, get_session_id):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                assert get_session_id() is not None
                result = await session.call_tool("list_projects", {})
                assert not result.isError, result.content
                data = json.loads(result.content[0].text)
                assert any(p["id"] == project["id"] for p in data["projects"])
                # Tools added in the same change are visible over HTTP.
                tools = await session.list_tools()
                names = {t.name for t in tools.tools}
                assert {"add_project_member", "list_project_members",
                        "remove_project_member"} <= names
                assert {"subscribe_to_job", "subscribe_to_project",
                        "unsubscribe", "list_subscriptions"} <= names

    asyncio.run(_body())


def test_real_mcp_client_without_token_401(client):
    """Without a token the real client cannot even initialize — and the
    same ASGI path (no lifespan, lazily-started manager) answers a
    raw POST with a precise 401."""

    async def _body():
        def _factory(headers, timeout, auth):
            return httpx.AsyncClient(
                transport=httpx.ASGITransport(app=fastapi_app),
                base_url="http://testserver",
                headers=headers, timeout=timeout, auth=auth,
            )

        # Precise check on the same ASGI path: 401, JSON detail.
        async with _factory(None, httpx.Timeout(30.0), None) as raw:
            resp = await raw.post("/mcp", json={
                "jsonrpc": "2.0", "id": 1, "method": "initialize",
                "params": {"protocolVersion": "2025-03-26", "capabilities": {},
                           "clientInfo": {"name": "test", "version": "0"}}},
                headers={"Accept": MCP_ACCEPT})
            assert resp.status_code == 401, resp.text
            assert resp.json()["detail"] == "missing bearer token"

        # The real client surfaces the rejection as a failed
        # initialize (exact exception type depends on the task-group
        # teardown, so only the failure itself is asserted here).
        with pytest.raises(Exception):
            async with streamablehttp_client(
                "http://testserver/mcp",
                httpx_client_factory=_factory,
            ) as (read_stream, write_stream, _get_session_id):
                async with ClientSession(read_stream, write_stream) as session:
                    await session.initialize()

    asyncio.run(_body())


def test_host_with_port_is_allowed(client):
    """Regression: live clients send Host WITH a port (127.0.0.1:8123).
    The SDK's DNS-rebinding check compares the Host header exactly, so
    a bare-host allowlist rejected every real client with 421
    Misdirected Request (found by the live smoke test, 29 Nov 2026);
    the default allowlist now carries the wildcard-port entries."""
    _owner, owner_headers, _outsider, _outsider_headers, _project = _setup_two_users(client)
    resp = _rpc(client, {
        "jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": "2025-03-26", "capabilities": {},
                   "clientInfo": {"name": "test", "version": "0"}}},
        {**owner_headers, "Host": "127.0.0.1:8123"})
    assert resp.status_code == 200, resp.text
    assert _rpc_payload(resp)["result"]["protocolVersion"] == "2025-03-26"
