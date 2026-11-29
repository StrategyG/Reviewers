"""Redis-backed event store for MCP streamable-HTTP resumability (P1).

Implements the SDK's ``EventStore`` ABC (``mcp.server.streamable_http``)
on top of the same Redis instance as the worker queues
(``settings.redis_url``). The transport calls ``store_event`` for
every SSE message it sends on a stateful session (responses and
server-initiated notifications); a client that disconnects can
reconnect with ``Last-Event-ID`` and the transport replays the
missed messages from here via ``replay_events_after``.

Layout
-------
- One Redis Stream per MCP stream: ``mcp:events:stream:<stream_id>``,
  capped at ~1000 entries (``MAXLEN ~``). Field ``payload`` holds the
  JSON-RPC message as JSON.
- Event ids are ``<stream_id>:<entry_id>`` where ``<entry_id>`` is the
  Redis Stream entry id (``<ms>-<seq>``, naturally ordered). The
  stream id is encoded in the event id because ``replay_events_after``
  receives only the last event id, not the stream id.

Availability
------------
Best-effort, never fatal: when Redis is unset or unreachable,
``store_event`` returns a synthetic id (the message is delivered
live but not stored for replay) and ``replay_events_after`` returns
``None`` (nothing to replay). A batch job or a tool call must never
fail because the event store is down — the transport keeps working,
only resumability degrades. Failures are logged at warning level.

The store is deliberately dumb about sessions: it knows streams,
not sessions. Session ownership (which user may resume which
session) is enforced by the auth middleware in ``app/mcp/http.py``,
not here.
"""

from __future__ import annotations

import logging
import uuid

from mcp.server.streamable_http import (
    EventCallback,
    EventId,
    EventMessage,
    EventStore,
    StreamId,
)
from mcp.types import JSONRPCMessage

from app.core.config import settings

logger = logging.getLogger(__name__)

KEY_PREFIX = "mcp:events:stream:"
MAX_EVENTS_PER_STREAM = 1000


def _stream_key(stream_id: str) -> str:
    return f"{KEY_PREFIX}{stream_id}"


class RedisEventStore(EventStore):
    """Event store on Redis Streams (see module docstring)."""

    def __init__(self, redis_url: str | None = None, max_events: int = MAX_EVENTS_PER_STREAM):
        self._redis_url = redis_url if redis_url is not None else settings.redis_url
        self._max_events = max_events
        self._client = None

    async def _get_client(self):
        """Lazily create the async Redis client (needs a running loop)."""
        if self._client is None:
            if not self._redis_url:
                return None
            import redis.asyncio as aioredis

            self._client = aioredis.Redis.from_url(
                self._redis_url, decode_responses=True)
        return self._client

    async def store_event(self, stream_id: StreamId, message: JSONRPCMessage) -> EventId:
        client = await self._get_client()
        if client is None:
            return EventId(f"{stream_id}:local-{uuid.uuid4().hex}")
        try:
            entry_id = await client.xadd(
                _stream_key(stream_id),
                {"payload": message.model_dump_json()},
                maxlen=self._max_events,
                approximate=False,  # exact cap: replay must never see unbounded growth
            )
            return EventId(f"{stream_id}:{entry_id}")
        except Exception:
            logger.warning("mcp event store: store failed, event not persisted",
                           exc_info=True)
            return EventId(f"{stream_id}:local-{uuid.uuid4().hex}")

    async def replay_events_after(
        self, last_event_id: EventId, send_callback: EventCallback
    ) -> StreamId | None:
        try:
            stream_id, _, entry_id = str(last_event_id).rpartition(":")
            if not stream_id or not entry_id or entry_id.startswith("local-"):
                return None
        except ValueError:
            return None
        client = await self._get_client()
        if client is None:
            return None
        try:
            entries = await client.xrange(
                _stream_key(stream_id), min=f"({entry_id}", max="+")
        except Exception:
            logger.warning("mcp event store: replay failed", exc_info=True)
            return None
        if not entries:
            return None
        for _entry_id, fields in entries:
            try:
                message = JSONRPCMessage.model_validate_json(fields["payload"])
            except Exception:
                logger.warning("mcp event store: skipping undecodable event %s",
                               _entry_id, exc_info=True)
                continue
            # The SDK's callback takes an EventMessage (message +
            # original event id), NOT a bare JSONRPCMessage: the
            # transport's _create_event_data reads .message and .event_id.
            # Passing the bare message raised AttributeError inside
            # the SDK's replay sender, which swallowed it and sent
            # nothing (found by the P1+P2 live smoke, 29 Nov 2026).
            await send_callback(EventMessage(
                message=message, event_id=f"{stream_id}:{_entry_id}"))
        return StreamId(stream_id)

    async def close(self) -> None:
        """Close the underlying client (best-effort; called on shutdown)."""
        if self._client is not None:
            try:
                await self._client.aclose()
            except Exception:
                pass
            self._client = None
