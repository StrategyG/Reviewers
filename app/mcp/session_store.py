"""Redis-backed shared session store for MCP streamable-HTTP (P1).

Allows multiple MCP HTTP worker processes behind one URL to serve the
same client session. Killing one process mid-session does not drop the
session because session state lives in Redis (reusing the same Redis
instance as ``app.services.job_queue``) with a sliding TTL.

When ``REDIS_URL`` is unset (and no test client is injected), the store
reports ``session_store_available() == False`` so ``app.mcp.http``
gracefully falls back to stateless mode with zero regressions.
"""
from __future__ import annotations

import json
import logging
import secrets
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any

from app.core.config import settings
from app.services import job_queue

logger = logging.getLogger(__name__)

_TEST_CLIENT: Any = None


class SessionStoreUnavailableError(RuntimeError):
    """Raised when Redis is configured/expected but a session operation fails."""


@dataclass(frozen=True)
class McpSession:
    session_id: str
    user_id: str
    created_at: str
    last_seen_at: str
    protocol_version: str | None = None
    client_name: str | None = None


def set_test_client(client: Any) -> None:
    """Inject a fake Redis client (e.g. ``fakeredis.FakeRedis``) for tests."""
    global _TEST_CLIENT
    _TEST_CLIENT = client


def clear_test_client() -> None:
    """Clear the injected test Redis client."""
    global _TEST_CLIENT
    _TEST_CLIENT = None


def get_session_redis_client() -> Any | None:
    """Return the shared Redis client, or ``None`` when Redis is unconfigured."""
    if _TEST_CLIENT is not None:
        return _TEST_CLIENT
    return job_queue.get_redis_client()


def session_store_available() -> bool:
    """Return ``True`` when a Redis client is available for shared MCP sessions."""
    return get_session_redis_client() is not None


def _session_key(session_id: str) -> str:
    return f"{settings.redis_mcp_session_prefix}{session_id}"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def create_session(
    *,
    user_id: str,
    protocol_version: str | None = None,
    client_name: str | None = None,
    ttl_seconds: int | None = None,
) -> McpSession:
    """Create and persist a new MCP session bound to ``user_id`` in Redis."""
    client = get_session_redis_client()
    if client is None:
        raise SessionStoreUnavailableError("Redis session store is not available")

    now = _now_iso()
    session = McpSession(
        session_id=secrets.token_urlsafe(32),
        user_id=str(user_id),
        created_at=now,
        last_seen_at=now,
        protocol_version=protocol_version,
        client_name=client_name,
    )
    ttl = ttl_seconds if ttl_seconds is not None else settings.mcp_session_ttl_seconds
    try:
        client.set(_session_key(session.session_id), json.dumps(asdict(session)), ex=ttl)
    except Exception as exc:
        logger.warning("Failed to persist MCP session in Redis: %s", exc)
        raise SessionStoreUnavailableError("Failed to persist MCP session") from exc
    return session


def get_and_touch_session(
    session_id: str,
    *,
    user_id: str,
    ttl_seconds: int | None = None,
) -> McpSession | None:
    """Load a session by id, verify ``user_id`` ownership, and refresh its TTL."""
    client = get_session_redis_client()
    if client is None:
        raise SessionStoreUnavailableError("Redis session store is not available")

    key = _session_key(session_id)
    try:
        raw = client.get(key)
    except Exception as exc:
        logger.warning("Failed to read MCP session %s from Redis: %s", session_id, exc)
        raise SessionStoreUnavailableError("Failed to read MCP session") from exc

    if not raw:
        return None
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8")

    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return None

    if data.get("user_id") != str(user_id):
        return None

    updated = McpSession(
        session_id=data["session_id"],
        user_id=data["user_id"],
        created_at=data["created_at"],
        last_seen_at=_now_iso(),
        protocol_version=data.get("protocol_version"),
        client_name=data.get("client_name"),
    )
    ttl = ttl_seconds if ttl_seconds is not None else settings.mcp_session_ttl_seconds
    try:
        client.set(key, json.dumps(asdict(updated)), ex=ttl)
    except Exception as exc:
        logger.warning("Failed to refresh MCP session %s TTL in Redis: %s", session_id, exc)
        raise SessionStoreUnavailableError("Failed to refresh MCP session") from exc
    return updated


def delete_session(session_id: str, *, user_id: str) -> bool:
    """Terminate a session in Redis if it exists and belongs to ``user_id``."""
    client = get_session_redis_client()
    if client is None:
        raise SessionStoreUnavailableError("Redis session store is not available")

    key = _session_key(session_id)
    try:
        raw = client.get(key)
    except Exception as exc:
        logger.warning("Failed to read MCP session %s for deletion: %s", session_id, exc)
        raise SessionStoreUnavailableError("Failed to read MCP session") from exc

    if not raw:
        return False
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8")

    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return False

    if data.get("user_id") != str(user_id):
        return False

    try:
        deleted = client.delete(key)
    except Exception as exc:
        logger.warning("Failed to delete MCP session %s from Redis: %s", session_id, exc)
        raise SessionStoreUnavailableError("Failed to delete MCP session") from exc
    return bool(deleted)
