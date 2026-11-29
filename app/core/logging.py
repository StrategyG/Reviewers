"""Structured JSON logging + request-id propagation (P5).

One JSON object per log line on stderr: ``ts`` (UTC ISO), ``level``,
``logger``, ``message`` and the active ``request_id`` (when one is
set). Nothing else is ever added to a log line: no user content, no
source text, no secrets.

The request id is carried in a :class:`contextvars.ContextVar` so it
flows through the async task that serves one request and into the
audit trail (``AuditEvent.detail["request_id"]``). It is set:

- per MCP tool call, in ``app.mcp.server._session`` (stdio has no
  HTTP request to carry one in);
- per HTTP request, in ``RequestIdMiddleware`` (reads the incoming
  ``X-Request-ID`` header when present, else generates one, and
  echoes it back on the response).

``configure_json_logging`` replaces the root handler (and un-hooks
uvicorn's own loggers so their records flow to the same JSON
handler). Call it once from each entrypoint (``app.main`` lifespan,
``app.worker`` main, ``app.mcp_server`` main) — never on import, so
tests keep pytest's default logging.
"""

from __future__ import annotations

import json
import logging
import sys
import uuid
from contextvars import ContextVar
from datetime import datetime, timezone

REQUEST_ID: ContextVar[str | None] = ContextVar("gde_request_id", default=None)


def new_request_id() -> str:
    """Generate a request id and bind it to the current context."""
    rid = uuid.uuid4().hex
    REQUEST_ID.set(rid)
    return rid


def get_request_id() -> str | None:
    """The request id bound to the current context, if any."""
    return REQUEST_ID.get()


def reset_request_id(token) -> None:
    """Restore the request id that was bound before this call."""
    REQUEST_ID.reset(token)


class JsonFormatter(logging.Formatter):
    """One JSON object per record. Never logs record args beyond the
    formatted message; extras a caller passed via ``extra={}`` are
    included only when they are plain JSON values under known keys
    (``event``, ``tool``, ``status``) — anything else is dropped
    rather than leaked into the log stream."""

    _EXTRA_KEYS = ("event", "tool", "status", "code")

    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "request_id": get_request_id(),
        }
        for key in self._EXTRA_KEYS:
            value = getattr(record, key, None)
            if value is not None:
                payload[key] = value
        if record.exc_info:
            payload["exc_info"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str, ensure_ascii=False)


def configure_json_logging(level: int = logging.INFO) -> None:
    """Replace the process log handlers with one JSON handler on
    stderr. Safe to call more than once (idempotent)."""
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(level)
    # uvicorn installs its own handlers with propagate off; un-hook
    # them so uvicorn records reach the same JSON handler.
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        logger = logging.getLogger(name)
        logger.handlers = []
        logger.propagate = True


class RequestIdMiddleware:
    """Pure-ASGI middleware: bind one request id per HTTP request.

    Reads ``X-Request-ID`` when the client sent one, else generates
    a fresh id; echoes it back as the ``x-request-id`` response
    header. Pure ASGI (no body buffering) so SSE streams pass
    through untouched — the same reason ``McpAuthMiddleware`` avoids
    ``BaseHTTPMiddleware``.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = dict(scope.get("headers") or [])
        raw = headers.get(b"x-request-id", b"").decode("latin-1").strip()
        request_id = raw or uuid.uuid4().hex
        token = REQUEST_ID.set(request_id)

        async def send_with_id(message):
            if message["type"] == "http.response.start":
                headers_out = list(message.get("headers") or [])
                headers_out.append(
                    (b"x-request-id", request_id.encode("latin-1"))
                )
                message = {**message, "headers": headers_out}
            await send(message)

        try:
            await self.app(scope, receive, send_with_id)
        finally:
            REQUEST_ID.reset(token)
