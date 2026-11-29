"""Redis fan-out: deliver job events to subscribed MCP sessions (P2).

One instance of :func:`fanout_loop` runs in every MCP server
process (started from the HTTP lifespan / the lazy manager path).
It subscribes to the ``gde:mcp:events`` pub/sub channel that the
job publisher (:mod:`app.services.job_events`) writes to, and for
each event forwards it — as a standard ``notifications/message``
(``send_log_message``) with the event as structured ``data`` — to
the live sessions *this process* holds for the subscribed users
(see :mod:`app.mcp.live_sessions`).

Delivery is exactly the process-local half of P1: the session
object lives only in the process that accepted the connection, so
only that process can send on it. Every process runs the loop, so
whichever process holds a client's session delivers its events;
a process holding no matching session simply does nothing.

Membership is re-checked at send time (a user removed from a
project stops receiving its events even with a stale subscription
row). A client that is not subscribed receives nothing.

The loop never raises: a Redis disconnect triggers a reconnect
with backoff, and a delivery failure for one session only prunes
that session. When Redis is down, push silently stops — clients
can still poll ``get_job`` — and resumes on reconnect.
"""

from __future__ import annotations

import asyncio
import json
import logging
import uuid

from app.core.config import settings
from app.domain.enums import READ_ROLES
from app.domain.errors import DomainError
from app.infra.db.session import SessionLocal
from app.mcp.auth import require_membership
from app.mcp import live_sessions
from app.mcp.subscriptions import EVENT_CHANNEL, subscriber_user_ids
from app.models.user import User

logger = logging.getLogger(__name__)

_RECONNECT_DELAYS = (1.0, 2.0, 5.0, 10.0, 30.0)


def _event_payload(event: dict) -> dict:
    """The structured ``data`` a client receives for one job event."""
    return {
        "event": event.get("event"),
        "job_id": event.get("job_id"),
        "project_id": event.get("project_id"),
        "status": event.get("status"),
        "engine": event.get("engine"),
        "error_code": event.get("error_code"),
    }


async def deliver_event(event: dict, *, async_client=None) -> int:
    """Deliver one job event to every subscribed live session.

    Returns the number of sessions the event was sent to. Never
    raises: subscriber lookup, membership check, and per-session
    send failures are all handled here.
    """
    if async_client is None:
        if not settings.redis_url:
            return 0
        import redis.asyncio as aioredis

        async_client = aioredis.Redis.from_url(
            settings.redis_url, decode_responses=True)
        close_client = True
    else:
        close_client = False
    try:
        user_ids = await subscriber_user_ids(
            async_client, job_id=event.get("job_id", ""),
            project_id=event.get("project_id", ""))
        if not user_ids:
            return 0
        payload = _event_payload(event)
        try:
            project_uuid = uuid.UUID(event["project_id"])
        except (KeyError, ValueError, AttributeError, TypeError):
            return 0
        delivered = 0
        with SessionLocal() as db:
            for user_id in sorted(user_ids):
                try:
                    user = db.get(User, uuid.UUID(user_id))
                    if user is None:
                        continue
                    require_membership(db, project_id=project_uuid,
                                       user=user, allowed_roles=READ_ROLES)
                except DomainError:
                    continue
                for session in live_sessions.sessions_for(user_id):
                    try:
                        await session.send_log_message(
                            level="info", data=payload, logger="gde")
                        delivered += 1
                    except Exception:
                        logger.warning("mcp fan-out: dropping dead session for %s",
                                       user_id, exc_info=True)
                        live_sessions.discard(user_id, session)
        return delivered
    except Exception:
        logger.warning("mcp fan-out: delivery failed", exc_info=True)
        return 0
    finally:
        if close_client:
            try:
                await async_client.aclose()
            except Exception:
                pass


async def fanout_loop(redis_url: str | None = None) -> None:
    """Subscribe to the job-event channel and fan events out forever.

    Runs until cancelled (process / lifespan shutdown). Reconnects
    with backoff when Redis drops.
    """
    url = redis_url or settings.redis_url
    if not url:
        logger.warning("mcp fan-out: no REDIS_URL; push notifications disabled")
        return
    import redis.asyncio as aioredis

    delay_index = 0
    while True:
        try:
            client = aioredis.Redis.from_url(url, decode_responses=True)
            pubsub = client.pubsub()
            await pubsub.subscribe(EVENT_CHANNEL)
            logger.info("mcp fan-out: subscribed to %s", EVENT_CHANNEL)
            delay_index = 0
            async for message in pubsub.listen():
                if message.get("type") != "message":
                    continue
                try:
                    event = json.loads(message["data"])
                except (TypeError, ValueError):
                    logger.warning("mcp fan-out: skipping undecodable event")
                    continue
                await deliver_event(event, async_client=client)
        except asyncio.CancelledError:
            raise
        except Exception:
            delay = _RECONNECT_DELAYS[min(delay_index, len(_RECONNECT_DELAYS) - 1)]
            delay_index += 1
            logger.warning("mcp fan-out: disconnected, retrying in %.0fs", delay,
                           exc_info=True)
            await asyncio.sleep(delay)
        finally:
            try:
                await pubsub.unsubscribe(EVENT_CHANNEL)
                await pubsub.aclose()
            except Exception:
                pass
            try:
                await client.aclose()
            except Exception:
                pass
