"""Generative Document Engine — MCP streamable-HTTP transport.

Mounts the SAME FastMCP server the stdio transport serves
(``app/mcp/server.py`` ``build_server()``) at ``/mcp`` on the FastAPI
app — no tool, resource, or prompt is defined twice. The stdio
entrypoint (``app/mcp_server.py``) is untouched.

Design decisions (see also the implementation report):

1. STATEFUL session manager (P1, ``stateless=False``) with a
   Redis-backed event store (``RedisEventStore``,
   ``app/mcp/event_store.py``) and SSE responses
   (``json_response=False``). A client initializes once, keeps the
   ``mcp-session-id``, and holds a GET SSE stream for
   server-initiated notifications (P2). The event store makes
   sessions resumable: a client that disconnects reconnects with
   ``Last-Event-ID`` and the transport replays missed events from
   Redis. The session *object* itself still lives in the memory of
   the process that accepted it — the stock SDK (``mcp==1.21.0``)
   has no pluggable session store, and the MCP spec treats session
   loss on server restart as expected client behaviour
   (re-initialize). What survives a process death is what matters
   for clients: subscriptions and events are keyed by user in
   Redis (see ``app/mcp/subscriptions.py``), so after
   re-initializing — on any process — the client keeps receiving
   its events without re-subscribing. That is the adjusted P1
   acceptance, agreed with the user.
   SSE is required for push, so the ``sse_starlette`` loop
   affinity noted in the old stateless design now applies: its
   module-global ``asyncio.Event`` binds to the first loop that
   waits on it. In production (uvicorn, one loop per process)
   that is harmless; in tests, ``tests/test_mcp_http.py`` resets
   ``AppStatus.should_exit_event`` before each SSE test (test-only
   workaround, documented there).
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
   Stateful sessions add a second check (P1): the middleware
   records ``mcp-session-id -> owner user id`` when a session is
   created (response header, process-local dict + Redis with TTL)
   and verifies every later request's token user against that
   owner — a stolen session id under another user's token is 401.
   An unknown session id is 401 ("re-initialize"). When Redis is
   down, only bindings created in this process can be verified;
   a session from another process is 401 until Redis returns.
   DELETE terminates the session and drops its binding.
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
   The Redis fan-out loop (P2, ``app.mcp.fanout``) is started once
   per loop alongside the manager, in both paths.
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
from app.mcp.auth import mcp_token_context, mcp_user_context
from app.mcp.event_store import RedisEventStore
from app.mcp.server import mcp as fastmcp_app
from app.models.user import User
from app.services import agent_token_service
from app.services.agent_token_service import TOKEN_PREFIX

logger = logging.getLogger(__name__)

# Session-owner bindings live 1 hour in Redis, refreshed on every
# verified request; the process-local dict is the fast path for
# sessions this process created (and the fallback when Redis is down).
OWNER_TTL_SECONDS = 3600
_OWNER_KEY = "mcp:session_owner:{session_id}"
_local_owners: dict[str, str] = {}
_owner_redis_client = None


# ---------------------------------------------------------------------------
# Session manager construction
# ---------------------------------------------------------------------------

def build_session_manager() -> StreamableHTTPSessionManager:
    """Build a STATEFUL session manager over the shared FastMCP server.

    ``stateless=False`` + ``json_response=False``: clients hold an
    SSE stream and receive server-initiated notifications (P2).
    ``event_store=RedisEventStore()``: resumability across client
    reconnects (P1). The SDK's DNS-rebinding protection stays on
    with the configured Host allowlist (see module docstring,
    point 3).
    """
    return StreamableHTTPSessionManager(
        app=fastmcp_app._mcp_server,
        event_store=RedisEventStore(),
        json_response=False,
        stateless=False,
        security_settings=TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=list(settings.mcp_allowed_hosts),
            allowed_origins=[],
        ),
    )


# ---------------------------------------------------------------------------
# Per-loop manager registry + fan-out task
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
_fanout_tasks: dict[asyncio.AbstractEventLoop, asyncio.Task] = {}


def _start_fanout_once() -> None:
    """Start the Redis fan-out loop for this loop, once (P2)."""
    loop = asyncio.get_running_loop()
    task = _fanout_tasks.get(loop)
    if task is not None and not task.done():
        return
    from app.mcp.fanout import fanout_loop

    _fanout_tasks[loop] = loop.create_task(fanout_loop())


def _stop_fanout() -> None:
    """Cancel the fan-out task for this loop (lifespan shutdown)."""
    loop = asyncio.get_running_loop()
    task = _fanout_tasks.pop(loop, None)
    if task is not None and not task.done():
        task.cancel()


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
            _start_fanout_once()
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
            _start_fanout_once()
            yield
    finally:
        _stop_fanout()
        store = getattr(manager, "event_store", None)
        if store is not None:
            await store.close()
        _registry.pop(loop)


# ---------------------------------------------------------------------------
# Session-owner binding (P1)
# ---------------------------------------------------------------------------

def _owner_redis():
    """Module-level sync Redis client for owner bindings (lazy).

    Best-effort: None when Redis is unset/unreachable; a failed
    command resets the cached client so the next request retries.
    The client is only used for GET/SETEX/DEL of small keys.
    """
    global _owner_redis_client
    if _owner_redis_client is not None:
        return _owner_redis_client
    if not settings.redis_url:
        return None
    try:
        import redis as redis_lib

        client = redis_lib.Redis.from_url(
            settings.redis_url, decode_responses=True,
            socket_connect_timeout=2, socket_timeout=5)
        client.ping()
        _owner_redis_client = client
        return client
    except Exception:
        logger.warning("mcp session binding: Redis unavailable", exc_info=True)
        return None


def _record_owner(session_id: str, user_id: str) -> None:
    _local_owners[session_id] = user_id
    client = _owner_redis()
    if client is not None:
        try:
            client.setex(_OWNER_KEY.format(session_id=session_id),
                         OWNER_TTL_SECONDS, user_id)
        except Exception:
            logger.warning("mcp session binding: record failed", exc_info=True)


def _lookup_owner(session_id: str) -> str | None:
    owner = _local_owners.get(session_id)
    if owner is not None:
        return owner
    client = _owner_redis()
    if client is None:
        return None
    try:
        return client.get(_OWNER_KEY.format(session_id=session_id))
    except Exception:
        logger.warning("mcp session binding: lookup failed", exc_info=True)
        return None


def _refresh_owner(session_id: str, user_id: str) -> None:
    client = _owner_redis()
    if client is not None:
        try:
            client.setex(_OWNER_KEY.format(session_id=session_id),
                         OWNER_TTL_SECONDS, user_id)
        except Exception:
            pass


def _drop_owner(session_id: str) -> None:
    _local_owners.pop(session_id, None)
    client = _owner_redis()
    if client is not None:
        try:
            client.delete(_OWNER_KEY.format(session_id=session_id))
        except Exception:
            pass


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
    """Pure-ASGI JWT auth for ``/mcp``, plus session-owner binding.

    Deliberately NOT ``BaseHTTPMiddleware``: that middleware reads
    the downstream response into memory, which breaks SSE streaming
    (the streamable-HTTP transport answers POSTs as
    ``text/event-stream``). This middleware only inspects the
    request, then passes control straight through.

    - No ``Authorization: Bearer <JWT>`` header, or a token that
      fails ``decode_access_token`` / names no user -> 401, before
      the request reaches the MCP transport. A bearer token with
      the ``gde_`` prefix (P6) is an AGENT TOKEN instead: it is
      looked up by its SHA-256 hash — unknown, revoked, or expired
      -> 401 — and authenticates as the token's owner, with the
      token's id bound alongside the user id so ``_session()`` can
      enforce its scopes per tool.
    - A request carrying an ``mcp-session-id`` is checked against
      the recorded owner of that session (see module docstring,
      point 2): unknown session -> 401 (re-initialize), owner
      mismatch -> 401. A request without a session id is an
      initialize; the session id is captured from the response
      header and the binding recorded.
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
        token_id: uuid.UUID | None = None
        if token.startswith(TOKEN_PREFIX):
            # P6: an agent token authenticates as its owner; the
            # token id is bound alongside the user id so _session()
            # can enforce the token's scopes per tool.
            db = SessionLocal()
            try:
                agent_token = agent_token_service.authenticate_token(
                    db, secret=token)
                if agent_token is None:
                    await _respond_json(
                        scope, send, 401, {"detail": "invalid agent token"})
                    return
                user_id = agent_token.user_id
                token_id = agent_token.id
                try:
                    agent_token_service.touch_token(db, token=agent_token)
                    db.commit()
                except Exception:
                    # last_used_at is best-effort: a failed touch
                    # must never break an authenticated request.
                    db.rollback()
                    logger.warning(
                        "mcp agent token: last_used_at update failed",
                        exc_info=True)
            finally:
                # Closed BEFORE dispatch, same as the JWT path: a
                # long-lived GET SSE stream must not hold a database
                # connection open for its whole lifetime.
                db.close()
        else:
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
            finally:
                # The session is closed BEFORE dispatch: a long-lived GET
                # SSE stream must not hold a database connection open for
                # its whole lifetime. Tools load their own user row; only
                # the id is needed from here on.
                db.close()
        user_id_str = str(user_id)
        session_id = headers.get(b"mcp-session-id")
        if session_id is not None:
            session_id_str = session_id.decode("latin-1")
            owner = _lookup_owner(session_id_str)
            if owner is None:
                await _respond_json(
                    scope, send, 401,
                    {"detail": "unknown mcp session; re-initialize"})
                return
            if owner != user_id_str:
                await _respond_json(
                    scope, send, 401,
                    {"detail": "mcp session belongs to another user"})
                return
            _refresh_owner(session_id_str, user_id_str)
            is_delete = scope.get("method") == "DELETE"
            with mcp_user_context(user_id), mcp_token_context(token_id):
                await self.app(scope, receive, send)
            if is_delete:
                _drop_owner(session_id_str)
            return
        # No session id: an initialize. Capture the id the
        # transport assigns from the response header.
        async def capturing_send(message):
            if message["type"] == "http.response.start":
                for name, value in message.get("headers", []):
                    if name.lower() == b"mcp-session-id":
                        _record_owner(value.decode("latin-1"), user_id_str)
            await send(message)

        with mcp_user_context(user_id), mcp_token_context(token_id):
            await self.app(scope, receive, capturing_send)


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
mcp_http_app = McpAuthMiddleware(_dispatch)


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
