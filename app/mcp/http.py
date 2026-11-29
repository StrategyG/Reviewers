"""Generative Document Engine — MCP streamable-HTTP transport.

Mounts the SAME FastMCP server the stdio transport serves
(``app/mcp/server.py`` ``build_server()``) at ``/mcp`` on the FastAPI
app — no tool, resource, or prompt is defined twice. The stdio
entrypoint (``app/mcp_server.py``) is untouched.

Design decisions (see also the implementation report):

1. STATELESS session manager (``stateless=True``). Every POST is a
   self-contained JSON-RPC exchange: no ``mcp-session-id``, no
   server-side session state, no resumability/event store. That is
   what makes per-request auth airtight — a session created under
   user A's token can never be reused under user B's token, because
   there is no session at all. Tradeoff, stated plainly: a client
   cannot hold a long-lived SSE stream for server-initiated messages
   (this server sends none), and DELETE has nothing to terminate
   (the SDK answers 405). For a tool-call API this is the right
   trade: the MCP spec explicitly blesses stateless servers.
   POSTs are answered as plain JSON (``json_response=True``), not
   SSE — the spec allows both, and SSE is avoided on purpose (see
   ``build_session_manager``): ``sse_starlette``'s loop-bound
   global event breaks responses across event loops.
2. AUTH IS PER-REQUEST, in a pure ASGI middleware (NOT
   ``BaseHTTPMiddleware`` — that middleware buffers the response
   body and breaks SSE streaming). The middleware validates the
   REST JWT (``decode_access_token``) and loads the User BEFORE the
   request reaches the MCP transport; missing/invalid token is 401
   at the edge. The resolved user id is bound to
   ``app.mcp.auth.current_mcp_user_id`` for the request only and
   reset in a ``finally``; ``_session()`` in ``app/mcp/server.py``
   reads it, so every tool in the request runs as THAT user and
   ``require_membership`` enforces their roles exactly like the
   REST API (non-member -> 404, insufficient role -> 403).
   The server task is spawned AFTER the var is set, and asyncio
   copies the context at spawn time, so the actor propagates into
   the tool task; the parent's ``reset()`` cannot touch the copy.
3. DNS-REBINDING PROTECTION STAYS ON. The SDK's
   ``TransportSecuritySettings`` is passed explicitly with
   ``enable_dns_rebinding_protection=True`` and the Host allowlist
   from ``settings.mcp_allowed_hosts`` (default: localhost,
   127.0.0.1, testserver — see ``app/core/config.py`` for why
   ``testserver`` is harmless). Non-browser clients send no Origin
   header, which the SDK accepts. Nothing about the protection is
   disabled for tests; the allowlist is what admits TestClient.
4. ONE MANAGER PER EVENT LOOP. ``StreamableHTTPSessionManager.run()``
   owns an anyio task group bound to one loop, and can only run
   once per instance. The FastAPI lifespan owns the manager on its
   loop (``mcp_http_lifespan``); ``httpx.ASGITransport`` runs the
   same app WITHOUT lifespan on the test's own loop, so requests
   there lazily start a manager on first use (``_ensure_manager``)
   that lives until that loop closes. The registry is keyed by loop
   object so a manager can never be used from the wrong loop.
"""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
from contextlib import asynccontextmanager
from typing import AsyncIterator

import anyio
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.server.transport_security import TransportSecuritySettings
from starlette.types import Receive, Scope, Send

from app.core.config import settings
from app.core.security import decode_access_token
from app.domain.errors import UnauthorizedError
from app.infra.db.session import SessionLocal
from app.mcp.auth import mcp_user_context
from app.mcp.server import mcp as fastmcp_app
from app.mcp import session_store
from app.models.user import User

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Session manager construction
# ---------------------------------------------------------------------------

def build_session_manager() -> StreamableHTTPSessionManager:
    """Build a STATELESS session manager over the shared FastMCP server.

    ``json_response=True``: POSTs are answered with a single JSON
    object, not an SSE stream. The MCP spec explicitly allows both;
    JSON is chosen deliberately here because ``sse_starlette`` keeps
    a module-global ``asyncio.Event`` (``AppStatus.should_exit_event``)
    that binds to the first event loop that waits on it — under
    Starlette's TestClient (a fresh portal loop per client) and any
    other multi-loop embedding, later SSE responses die with
    "Event is bound to a different event loop" and the tool-call
    response comes back empty (observed flaky failures). JSON has
    no such loop affinity, and this server sends no server-initiated
    messages anyway (stateless). The SDK's DNS-rebinding protection
    is enabled with the configured Host allowlist (see module
    docstring, point 3).
    """
    return StreamableHTTPSessionManager(
        app=fastmcp_app._mcp_server,
        event_store=None,
        json_response=True,
        stateless=True,
        security_settings=TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=list(settings.mcp_allowed_hosts),
            allowed_origins=[],
        ),
    )


# ---------------------------------------------------------------------------
# Per-loop manager registry
# ---------------------------------------------------------------------------

class _ManagerRegistry:
    """Holds the running session manager for each event loop.

    A manager's task group belongs to exactly one loop, and
    ``run()`` may only be entered once per instance — so managers
    are tracked per loop, never shared across loops. The lifespan
    path registers its manager; the lazy path (no lifespan, e.g.
    ``httpx.ASGITransport``) registers the manager its background
    task runs.
    """

    def __init__(self) -> None:
        self._by_loop: dict[asyncio.AbstractEventLoop, StreamableHTTPSessionManager] = {}
        self._lazy_tasks: dict[asyncio.AbstractEventLoop, asyncio.Task] = {}
        # Serialises first-use creation on a loop. anyio locks are not
        # bound to one event loop, so one lock may guard all loops.
        self._create_lock = anyio.Lock()

    def get(self, loop: asyncio.AbstractEventLoop) -> StreamableHTTPSessionManager | None:
        return self._by_loop.get(loop)

    def set(self, loop: asyncio.AbstractEventLoop,
            manager: StreamableHTTPSessionManager,
            lazy_task: asyncio.Task | None = None) -> None:
        self._by_loop[loop] = manager
        if lazy_task is not None:
            self._lazy_tasks[loop] = lazy_task

    def pop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._by_loop.pop(loop, None)
        self._lazy_tasks.pop(loop, None)


_registry = _ManagerRegistry()


async def _run_manager_forever(
    manager: StreamableHTTPSessionManager, started: anyio.Event
) -> None:
    """Run a lazily-started manager until its loop shuts down.

    Entered in a background task by ``_ensure_manager``; the task is
    cancelled when the owning loop closes, which exits ``run()``
    cleanly. Only used when no lifespan owns a manager on this loop.
    """
    try:
        async with manager.run():
            started.set()
            await anyio.sleep_forever()
    except asyncio.CancelledError:
        raise
    except Exception:
        logger.exception("lazily-started MCP session manager crashed")
        raise


async def _ensure_manager() -> StreamableHTTPSessionManager:
    """Return the running manager for this loop, starting one lazily
    if the app lifespan did not (ASGI transports without lifespan).
    """
    loop = asyncio.get_running_loop()
    manager = _registry.get(loop)
    if manager is not None:
        return manager
    async with _registry._create_lock:
        manager = _registry.get(loop)
        if manager is not None:
            return manager
        manager = build_session_manager()
        started = anyio.Event()
        task = loop.create_task(_run_manager_forever(manager, started))
        try:
            with anyio.move_on_after(10):
                await started.wait()
        except asyncio.CancelledError:
            task.cancel()
            raise
        if not started.is_set():
            task.cancel()
            raise RuntimeError("MCP session manager did not start in time")
        _registry.set(loop, manager, lazy_task=task)
        return manager


@asynccontextmanager
async def mcp_http_lifespan() -> AsyncIterator[None]:
    """Own the session manager for the application's lifespan.

    Wired into ``app/main.py``'s lifespan. If a manager is already
    running on this loop (lazily started by an earlier request), it
    is left alone — the lifespan does not own it and must not stop
    it. A fresh manager is built per lifespan entry because
    ``run()`` can only be entered once per instance (TestClient
    cycles lifespan on every ``with``).
    """
    loop = asyncio.get_running_loop()
    if _registry.get(loop) is not None:
        yield
        return
    manager = build_session_manager()
    _registry.set(loop, manager)
    try:
        async with manager.run():
            yield
    finally:
        _registry.pop(loop)


# ---------------------------------------------------------------------------
# Per-request JWT auth (pure ASGI middleware)
# ---------------------------------------------------------------------------

async def _respond_json(scope: Scope, send: Send, status: int, payload: dict) -> None:
    body = json.dumps(payload).encode("utf-8")
    await send({
        "type": "http.response.start",
        "status": status,
        "headers": [
            (b"content-type", b"application/json"),
            (b"content-length", str(len(body)).encode("ascii")),
        ],
    })
    await send({"type": "http.response.body", "body": body})


class McpAuthMiddleware:
    """Pure-ASGI JWT auth for ``/mcp``.

    Deliberately NOT ``BaseHTTPMiddleware``: that middleware reads
    the downstream response into memory, which breaks SSE streaming
    (the streamable-HTTP transport answers POSTs as
    ``text/event-stream``). This middleware only inspects the
    request, then passes control straight through.

    - No ``Authorization: Bearer <JWT>`` header, or a token that
      fails ``decode_access_token`` / names no user -> 401, before
      the request reaches the MCP transport.
    - Valid token -> the user's id is bound to
      ``current_mcp_user_id`` for exactly this request (reset in the
      ``finally`` of the context manager), and the request proceeds.
      The user row is loaded in a throwaway session here; tools load
      their own row in their own session, so no detached ORM
      instance crosses the boundary.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = dict(scope.get("headers") or [])
        token: str | None = None
        raw = headers.get(b"authorization")
        if raw:
            scheme, _, credentials = raw.decode("latin-1").partition(" ")
            if scheme.lower() == "bearer" and credentials:
                token = credentials
        if token is None:
            await _respond_json(
                scope, send, 401, {"detail": "missing bearer token"})
            return
        try:
            payload = decode_access_token(token)
            user_id = uuid.UUID(payload["sub"])
        except (UnauthorizedError, KeyError, ValueError, AttributeError):
            await _respond_json(
                scope, send, 401, {"detail": "invalid access token"})
            return
        db = SessionLocal()
        try:
            user = db.get(User, user_id)
            if user is None:
                await _respond_json(
                    scope, send, 401, {"detail": "invalid access token"})
                return
            authed_scope = {**scope, "mcp_user_id": str(user.id)}
            with mcp_user_context(user.id):
                await self.app(authed_scope, receive, send)
        finally:
            db.close()


class McpSessionMiddleware:
    """Pure-ASGI Redis-backed shared session middleware for ``/mcp`` (P1)."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not session_store.session_store_available():
            await self.app(scope, receive, send)
            return

        method = (scope.get("method") or "").upper()
        user_id = scope.get("mcp_user_id")
        raw_headers = list(scope.get("headers") or [])
        incoming_session_id: str | None = None
        for k, v in raw_headers:
            if k.lower() == b"mcp-session-id":
                incoming_session_id = v.decode("latin-1").strip() or None
                break

        if method == "DELETE":
            if not incoming_session_id:
                await self.app(scope, receive, send)
                return
            try:
                deleted = session_store.delete_session(
                    incoming_session_id, user_id=str(user_id)
                )
            except session_store.SessionStoreUnavailableError:
                await _respond_json(
                    scope, send, 503, {"detail": "mcp session store unavailable"}
                )
                return
            if not deleted:
                await _respond_json(
                    scope, send, 404, {"detail": "mcp session not found"}
                )
                return
            await _respond_json(
                scope,
                send,
                200,
                {"status": "terminated", "session_id": incoming_session_id},
            )
            return

        if method != "POST":
            await self.app(scope, receive, send)
            return

        if incoming_session_id is not None:
            try:
                existing = session_store.get_and_touch_session(
                    incoming_session_id, user_id=str(user_id)
                )
            except session_store.SessionStoreUnavailableError:
                await _respond_json(
                    scope, send, 503, {"detail": "mcp session store unavailable"}
                )
                return
            if existing is None:
                await _respond_json(
                    scope, send, 404, {"detail": "mcp session not found"}
                )
                return

            filtered_headers = [
                (k, v) for (k, v) in raw_headers if k.lower() != b"mcp-session-id"
            ]
            downstream_scope = {**scope, "headers": filtered_headers}

            async def send_with_existing_session(message):
                if message["type"] == "http.response.start":
                    hdrs = list(message.get("headers") or [])
                    if not any(k.lower() == b"mcp-session-id" for k, _ in hdrs):
                        hdrs.append(
                            (b"mcp-session-id", incoming_session_id.encode("ascii"))
                        )
                    message = {**message, "headers": hdrs}
                await send(message)

            await self.app(downstream_scope, receive, send_with_existing_session)
            return

        body_chunks: list[bytes] = []
        while True:
            msg = await receive()
            if msg["type"] == "http.request":
                body_chunks.append(msg.get("body", b""))
                if not msg.get("more_body", False):
                    break
            elif msg["type"] == "http.disconnect":
                return
        raw_body = b"".join(body_chunks)

        is_initialize = False
        protocol_version: str | None = None
        client_name: str | None = None
        try:
            payload = json.loads(raw_body.decode("utf-8"))
            if isinstance(payload, dict) and payload.get("method") == "initialize":
                is_initialize = True
                params = payload.get("params") or {}
                if isinstance(params, dict):
                    pv = params.get("protocolVersion")
                    if isinstance(pv, str):
                        protocol_version = pv
                    ci = params.get("clientInfo")
                    if isinstance(ci, dict) and isinstance(ci.get("name"), str):
                        client_name = ci["name"]
        except (UnicodeDecodeError, json.JSONDecodeError):
            pass

        body_sent = False

        async def replay_receive():
            nonlocal body_sent
            if not body_sent:
                body_sent = True
                return {"type": "http.request", "body": raw_body, "more_body": False}
            return await receive()

        if not is_initialize:
            await self.app(scope, replay_receive, send)
            return

        async def send_with_new_session(message):
            if (
                message["type"] == "http.response.start"
                and 200 <= int(message.get("status", 500)) < 300
            ):
                try:
                    created = session_store.create_session(
                        user_id=str(user_id),
                        protocol_version=protocol_version,
                        client_name=client_name,
                    )
                    hdrs = list(message.get("headers") or [])
                    if not any(k.lower() == b"mcp-session-id" for k, _ in hdrs):
                        hdrs.append(
                            (b"mcp-session-id", created.session_id.encode("ascii"))
                        )
                    message = {**message, "headers": hdrs}
                except session_store.SessionStoreUnavailableError:
                    pass
            await send(message)

        await self.app(scope, replay_receive, send_with_new_session)

# ---------------------------------------------------------------------------
# The mounted ASGI app
# ---------------------------------------------------------------------------

async def _dispatch(scope: Scope, receive: Receive, send: Send) -> None:
    """Route one request to the session manager for this loop."""
    if scope["type"] != "http":
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1002})
        return
    manager = await _ensure_manager()
    await manager.handle_request(scope, receive, send)


# Mounted at /mcp in app/main.py. Auth runs before dispatch, so an
# unauthenticated request never reaches the MCP transport.
mcp_http_app = McpAuthMiddleware(McpSessionMiddleware(_dispatch))


class McpExactPathEndpoint:
    """Class-based Starlette endpoint for the exact path ``/mcp``.

    Why this exists: ``app.mount("/mcp", ...)`` only matches paths
    with a trailing slash — a request to bare ``/mcp`` never reaches
    the mount; Starlette's ``redirect_slashes`` answers 307 to
    ``/mcp/`` instead. Clients that do not follow redirects (the
    real MCP client) then fail, and clients that do follow them get
    a broken SSE body (observed: empty response + an
    ``sse_starlette`` task-group error). Starlette treats a *class*
    endpoint as raw ASGI (``Route.__init__``: "Endpoint is a class.
    Treat it as ASGI"), so this class routes bare ``/mcp`` straight
    to the same middleware + dispatch as the mount, with no
    redirect. ``/mcp/`` keeps working through the mount.
    """

    def __init__(self, scope: Scope, receive: Receive, send: Send):
        self.scope, self.receive, self.send = scope, receive, send

    def __await__(self):
        return self._dispatch().__await__()

    async def _dispatch(self) -> None:
        await mcp_http_app(self.scope, self.receive, self.send)
