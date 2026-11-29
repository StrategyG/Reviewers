"""Live MCP session registry for this process (P2).

The SDK keeps each stateful session's ``ServerSession`` object
in-memory inside the process that accepted the connection; no other
process can send on it. This registry records, per user, the live
sessions currently held by *this* process so the Redis fan-out loop
(:mod:`app.mcp.fanout`) can push a job event to them.

Sessions are held in a :class:`weakref.WeakSet`: when a session
closes, its object is garbage-collected and drops out of the set
on its own — no explicit deregistration hook exists in the SDK.
Send failures prune entries eagerly as well (see ``fanout``).

Subscriptions themselves are NOT stored here: they live in Redis
(:mod:`app.mcp.subscriptions`), keyed by user, so they survive a
process death and a session re-establishment. This registry is only
the delivery-side half: "which live sessions, in this process,
belong to user X right now".
"""

from __future__ import annotations

import weakref
from collections import defaultdict

_registry: dict[str, weakref.WeakSet] = defaultdict(weakref.WeakSet)


def register(user_id: str, session) -> None:
    """Record a live session for ``user_id`` in this process."""
    _registry[user_id].add(session)


def sessions_for(user_id: str) -> list:
    """Live sessions this process currently holds for ``user_id``."""
    return list(_registry.get(user_id, ()))


def discard(user_id: str, session) -> None:
    """Drop a session from the registry (e.g. after a send failure)."""
    try:
        _registry[user_id].discard(session)
    except KeyError:
        pass


def clear() -> None:
    """Empty the whole registry (tests only)."""
    _registry.clear()
