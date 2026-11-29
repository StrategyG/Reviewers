"""Job / project subscriptions for MCP push notifications (P2).

Subscriptions are keyed by **user**, not by session: a client that
re-establishes its session (or lands on another MCP process after
one dies) keeps receiving events for what it subscribed to, without
re-subscribing. That is the adjusted P1 acceptance: the session
object itself cannot migrate between processes, but the
subscription and the event log survive in Redis.

Layout (Redis, same instance as the worker queues)
-------------------------------------------------
- ``mcp:subs:user:<user_id>:jobs`` — SET of job ids (forward set).
- ``mcp:subs:user:<user_id>:projects`` — SET of project ids.
- ``mcp:subs:job:<job_id>`` — SET of user ids (reverse set, fan-out).
- ``mcp:subs:project:<project_id>`` — SET of user ids (reverse set).

Membership is checked by the tool layer before calling here; the
fan-out loop re-checks membership at send time, so a user removed
from a project stops receiving its events even with a stale
subscription row.

When Redis is unavailable the subscribe/unsubscribe/list calls
fail loudly (``ToolError [service_unavailable]``): there is no
in-process fallback for delivery, and a subscription that silently
never fires would be worse than an explicit error. The fan-out
reader (:func:`subscriber_user_ids`) degrades to an empty set
instead — a missed push never breaks a job.
"""

from __future__ import annotations

import asyncio
import logging

from mcp.server.fastmcp.exceptions import ToolError

from app.services import job_queue

logger = logging.getLogger(__name__)

EVENT_CHANNEL = "gde:mcp:events"

_USER_JOBS = "mcp:subs:user:{user_id}:jobs"
_USER_PROJECTS = "mcp:subs:user:{user_id}:projects"
_JOB_SUBS = "mcp:subs:job:{job_id}"
_PROJECT_SUBS = "mcp:subs:project:{project_id}"


def _client():
    client = job_queue.get_redis_client()
    if client is None:
        raise ToolError(
            "[service_unavailable] subscriptions need Redis; the queue is "
            "unreachable, so push notifications cannot be registered right now"
        )
    return client


def subscribe_job(user_id: str, job_id: str) -> None:
    client = _client()
    client.sadd(_USER_JOBS.format(user_id=user_id), job_id)
    client.sadd(_JOB_SUBS.format(job_id=job_id), user_id)


def subscribe_project(user_id: str, project_id: str) -> None:
    client = _client()
    client.sadd(_USER_PROJECTS.format(user_id=user_id), project_id)
    client.sadd(_PROJECT_SUBS.format(project_id=project_id), user_id)


def unsubscribe_job(user_id: str, job_id: str) -> bool:
    client = _client()
    removed = client.srem(_USER_JOBS.format(user_id=user_id), job_id)
    client.srem(_JOB_SUBS.format(job_id=job_id), user_id)
    return removed > 0


def unsubscribe_project(user_id: str, project_id: str) -> bool:
    client = _client()
    removed = client.srem(_USER_PROJECTS.format(user_id=user_id), project_id)
    client.srem(_PROJECT_SUBS.format(project_id=project_id), user_id)
    return removed > 0


def list_subscriptions(user_id: str) -> dict:
    """Forward sets for one user: ``{"jobs": [...], "projects": [...]}``."""
    client = _client()
    return {
        "jobs": sorted(client.smembers(_USER_JOBS.format(user_id=user_id))),
        "projects": sorted(client.smembers(_USER_PROJECTS.format(user_id=user_id))),
    }


async def subscriber_user_ids(async_client, *, job_id: str, project_id: str) -> set[str]:
    """User ids subscribed to a job or its project (fan-out reader).

    Best-effort: any Redis error yields an empty set.
    """
    try:
        job_subs, project_subs = await asyncio.gather(
            async_client.smembers(_JOB_SUBS.format(job_id=job_id)),
            async_client.smembers(_PROJECT_SUBS.format(project_id=project_id)),
        )
        return set(job_subs) | set(project_subs)
    except Exception:
        logger.warning("mcp fan-out: could not read subscribers", exc_info=True)
        return set()
