"""Job-event publisher for MCP push notifications (P2).

The single choke point where batch-job lifecycle transitions
become pushable events: :func:`publish_job_event` writes one JSON
message to the ``gde:mcp:events`` Redis pub/sub channel, which the
fan-out loop in each MCP server process
(:mod:`app.mcp.fanout`) reads and forwards to subscribed sessions.

Call sites (all in the service layer, never in the MCP tools):
``_run_batch_sync`` (terminal status after a sync run, a worker
run, or a resume — all funnel through it), ``cancel_job``, and
``redelivery.handle_worker_failure`` (dead-letter branch).

Publishing is best-effort and never raises: a job whose event
cannot be published is still SUCCEEDED/FAILED — the client can
always poll ``get_job``. When Redis is down the event is only
logged, not queued.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone

from app.mcp.subscriptions import EVENT_CHANNEL
from app.services import job_queue

logger = logging.getLogger(__name__)

# status value -> event name
TERMINAL_EVENTS = {
    "SUCCEEDED": "job.completed",
    "FAILED": "job.failed",
    "PAUSED": "job.paused",
    "CANCELLED": "job.cancelled",
}


def publish_job_event(event: str, job, *, error_code: str | None = None) -> bool:
    """Publish one job event. Returns True when it reached Redis."""
    client = job_queue.get_redis_client()
    if client is None:
        logger.warning("job event %s for %s not published: Redis unavailable",
                       event, getattr(job, "id", "?"))
        return False
    payload = {
        "event": event,
        "job_id": str(job.id),
        "project_id": str(job.project_id),
        "status": getattr(job.status, "value", str(job.status)),
        "engine": getattr(getattr(job, "engine", None), "value", None),
        "error_code": error_code or getattr(job, "error_code", None),
        "at": datetime.now(timezone.utc).isoformat(),
    }
    try:
        client.publish(EVENT_CHANNEL, json.dumps(payload))
        return True
    except Exception:
        logger.warning("job event %s for %s not published", event, job.id,
                       exc_info=True)
        return False


def publish_terminal_event(job) -> bool:
    """Publish the event matching a job's terminal status, if any."""
    event = TERMINAL_EVENTS.get(getattr(job.status, "value", ""))
    if event is None:
        return False
    return publish_job_event(event, job)
