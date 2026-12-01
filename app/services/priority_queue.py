"""R1.2: Priority job queues, PER PROJECT (plan_generation > batch > export),
with a per-project starvation guard.

Wiring decision (user, 1 Des 2026): PRIORITY PER PROJECT. Each project
has its own set of priority queues (``{queue_key}:{project_id}:priority:{tier}``);
the worker keeps round-robin fairness ACROSS projects (R1.1) and priority
applies WITHIN each project. The branch (PR #21) built GLOBAL tier queues
(one set for all projects, no project dimension); wired as-is, one busy
project could monopolize the worker, so the keys gained a project
dimension and the starvation counter became per-project.

Tier mapping (``priority_for_job``): the interactive work the caller
waits on rides PLAN_GENERATION; bulk multi-document work rides
BATCH. The discriminator is the job SHAPE, not just the kind: a
SINGLE-kind job is interactive, and so is a one-node BATCH job —
``generate_single`` in async mode (P3) creates a one-node BATCH job
for the one document, not a SINGLE row, so kind alone would leave
the top tier permanently empty and every queued single generation
on the bulk tier. Multi-node BATCH jobs are bulk work. EXPORT is
reserved: exports are built synchronously today (``create_export``
creates no job), so the tier is normally empty — a future export job
would land here without a queue redesign. Unknown shapes default to
BATCH, never to the top tier.

Starvation guard: after ``max_consecutive_high`` consecutive
PLAN_GENERATION pops FOR THE SAME PROJECT, the next pop is forced
from a lower tier of that project. The counter is per worker
PROCESS per project (in-memory dict, like the branch's global
counter): with several workers the guard is approximate across
processes and exact within one — the same approximation the branch
accepted, now scoped per project.

Drain tier: payloads enqueued BEFORE this wiring sit in the old
per-project queue (``{queue_key}:{project_id}``). They are drained
as the lowest tier of their project (after EXPORT), so a rolling
deploy never strands a queued job. The legacy single queue
(``{queue_key}``) is still drained last, globally (see
``job_queue.dequeue_job_id``).
"""
from __future__ import annotations

import json
import logging
import threading
import time
from typing import Any

from app.domain.enums import GenerationJobKind, JobPriority
from app.services import job_queue

logger = logging.getLogger(__name__)

# Re-export: the branch defined JobPriority here; tests import it from
# this module.
__all__ = [
    "DEFAULT_MAX_CONSECUTIVE_HIGH",
    "JobPriority",
    "clear_test_client",
    "dequeue_priority_job",
    "enqueue_priority_job",
    "priority_depths",
    "priority_for_job",
    "queue_key_for_priority",
    "reset_starvation_state",
    "set_test_client",
]

DEFAULT_MAX_CONSECUTIVE_HIGH = 4
_TEST_CLIENT: Any = None
_LOCK = threading.Lock()
# Consecutive PLAN_GENERATION pops per project (str(project_id) -> count).
_CONSECUTIVE_HIGH: dict[str, int] = {}

_PRIORITY_ORDER: tuple[JobPriority, ...] = (
    JobPriority.PLAN_GENERATION,
    JobPriority.BATCH,
    JobPriority.EXPORT,
)

_LOWER_PRIORITIES: tuple[JobPriority, ...] = (
    JobPriority.BATCH,
    JobPriority.EXPORT,
)


def set_test_client(client: Any) -> None:
    global _TEST_CLIENT
    _TEST_CLIENT = client


def clear_test_client() -> None:
    global _TEST_CLIENT
    _TEST_CLIENT = None


def reset_starvation_state(project_id: Any = None) -> None:
    """Reset the starvation counter for one project, or all of them."""
    with _LOCK:
        if project_id is None:
            _CONSECUTIVE_HIGH.clear()
        else:
            _CONSECUTIVE_HIGH.pop(str(project_id), None)


def _get_redis(client: Any = None) -> Any | None:
    if client is not None:
        return client
    if _TEST_CLIENT is not None:
        return _TEST_CLIENT
    return job_queue.get_redis_client()


def queue_key_for_priority(project_id: Any, priority: JobPriority) -> str:
    """Redis LIST for one project's one priority tier."""
    return job_queue.project_priority_queue_key(project_id, priority)


def priority_for_job(job: Any) -> JobPriority:
    """Queue tier for a job row (see module docstring for the mapping).

    R2.3 impact jobs ride BATCH — checked FIRST, before the shape
    rules: a one-document impact job must not fall into
    PLAN_GENERATION (its single node is a document, not an
    interactive single generation). SINGLE-kind jobs and one-node
    BATCH jobs (the async-first single generation) are interactive:
    PLAN_GENERATION. Multi-node BATCH jobs are bulk work: BATCH.
    Unknown shapes default to BATCH.
    """
    params = getattr(job, "parameters", None) or {}
    if isinstance(params, dict) and params.get("template_impact"):
        return JobPriority.BATCH
    kind = getattr(job, "kind", None)
    try:
        kind = kind if isinstance(kind, GenerationJobKind) else GenerationJobKind(str(kind))
    except (ValueError, TypeError):
        return JobPriority.BATCH
    if kind == GenerationJobKind.SINGLE:
        return JobPriority.PLAN_GENERATION
    node_ids = getattr(job, "node_ids", None) or []
    if len(node_ids) == 1:
        return JobPriority.PLAN_GENERATION
    return JobPriority.BATCH


def enqueue_priority_job(
    job_id: str,
    *,
    project_id: Any,
    priority: JobPriority | str = JobPriority.BATCH,
    client: Any = None,
) -> bool:
    """Push a job onto its project's priority FIFO queue (RPUSH).

    Delegates to ``job_queue.enqueue_job`` so the project is recorded
    in the projects set (the worker's rotation reads it) exactly once.
    The client is resolved here first — a test client injected via
    ``set_test_client`` must reach ``job_queue`` too, which keeps its
    own (empty) test-client slot.
    """
    r = _get_redis(client)
    if r is None:
        return False
    return job_queue.enqueue_job(
        job_id, project_id, priority=priority, client=r,
    )


def priority_depths(*, project_id: Any, client: Any = None) -> dict[str, int]:
    """Return current queue depth for each priority tier of a project."""
    r = _get_redis(client)
    if r is None:
        return {p.value: 0 for p in _PRIORITY_ORDER}
    return {
        p.value: int(r.llen(queue_key_for_priority(project_id, p)))
        for p in _PRIORITY_ORDER
    }


def _pop_from(
    r: Any, project_id: Any, priority: JobPriority,
) -> tuple[str, JobPriority] | None:
    raw = r.lpop(queue_key_for_priority(project_id, priority))
    if not raw:
        return None
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8")
    try:
        data = json.loads(raw)
        return str(data["job_id"]), priority
    except (ValueError, KeyError, TypeError) as exc:
        # The payload is already consumed (LPOP removed it); log and
        # move on instead of failing the whole pop — same "skipped"
        # semantics as job_queue.dequeue_job_id for malformed payloads.
        logger.warning("Skipping malformed priority payload %r: %s", raw, exc)
        return None


def _pop_legacy_project_queue(
    r: Any, project_id: Any,
) -> tuple[str, JobPriority] | None:
    """Drain one payload from the pre-wiring per-project queue.

    The payload carries no tier, so it reports as BATCH (neutral) and
    counts as a lower-tier pop for the starvation guard.
    """
    raw = r.lpop(job_queue.project_queue_key(project_id))
    if not raw:
        return None
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8")
    try:
        data = json.loads(raw)
        return str(data["job_id"]), JobPriority.BATCH
    except (ValueError, KeyError, TypeError) as exc:
        logger.warning("Skipping malformed queue payload %r: %s", raw, exc)
        return None


def dequeue_priority_job(
    *,
    project_id: Any,
    client: Any = None,
    max_consecutive_high: int = DEFAULT_MAX_CONSECUTIVE_HIGH,
) -> tuple[str, JobPriority] | None:
    """Dequeue one job from a project, honoring priority order while
    preventing lower-tier starvation WITHIN that project.

    Order: PLAN_GENERATION, then BATCH, then EXPORT, then the
    pre-wiring per-project queue (drain tier). After
    ``max_consecutive_high`` PLAN_GENERATION pops in a row for this
    project, lower tiers are tried first; if they are all empty the
    guard falls through to the normal order (a lone high-priority job
    is never delayed by an empty lower tier).
    """
    r = _get_redis(client)
    if r is None:
        return None
    if max_consecutive_high < 1:
        raise ValueError("max_consecutive_high must be >= 1")

    key = str(project_id)
    with _LOCK:
        force_lower = _CONSECUTIVE_HIGH.get(key, 0) >= max_consecutive_high

    if force_lower:
        for prio in _LOWER_PRIORITIES:
            popped = _pop_from(r, project_id, prio)
            if popped is not None:
                with _LOCK:
                    _CONSECUTIVE_HIGH[key] = 0
                return popped
        drained = _pop_legacy_project_queue(r, project_id)
        if drained is not None:
            with _LOCK:
                _CONSECUTIVE_HIGH[key] = 0
            return drained

    for prio in _PRIORITY_ORDER:
        popped = _pop_from(r, project_id, prio)
        if popped is not None:
            with _LOCK:
                if prio == JobPriority.PLAN_GENERATION:
                    _CONSECUTIVE_HIGH[key] = _CONSECUTIVE_HIGH.get(key, 0) + 1
                else:
                    _CONSECUTIVE_HIGH[key] = 0
            return popped
    drained = _pop_legacy_project_queue(r, project_id)
    if drained is not None:
        with _LOCK:
            _CONSECUTIVE_HIGH[key] = 0
        return drained

    return None
