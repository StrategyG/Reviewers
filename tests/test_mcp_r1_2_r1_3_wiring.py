"""R1.2+R1.3 wiring: per-project priority queues + Job DAG driver + MCP tools.

Covers the wiring on top of the unit-tested services
(``tests/test_worker_r1_2_r1_3.py``) through the real worker pop, the
real batch driver, and the real in-memory FastMCP session (same
pattern as ``tests/test_mcp_r1_4_r5_wiring.py``):

- R1.2 worker pop: round-robin fairness ACROSS projects is kept (a
  project flooding the queue with plan-tier jobs cannot delay another
  project's batch job past its turn); the starvation guard applies
  WITHIN one project (4 plan pops, then a batch pop);
- R1.2 enqueue mapping: a one-node BATCH job (the async-first single
  generation) and SINGLE-kind jobs ride the PLAN_GENERATION tier,
  multi-node BATCH jobs ride BATCH (via the MCP tools, with a
  fakeredis queue);
- R1.2 retry promotion keeps the original tier (the DB-backed
  resolver, not the BATCH default);
- R1.3 DAG driver: a failing node blocks only its dependents, with
  the exact reason, visible via ``get_job_dag``; a dependency cycle
  fails closed before any generation; a pause mid-DAG stops cleanly
  (remaining nodes stay PENDING, never BLOCKED);
- MCP tools: ``get_priority_queue_depths`` + ``get_job_dag`` are
  readable by OWNER and REVIEWER; unknown project/job is 404.
"""
from __future__ import annotations

import uuid

import fakeredis
import pytest

from app.core.config import settings
from app.domain.enums import (
    DependencyDirection,
    DependencyType,
    GenerationJobKind,
    GenerationJobStatus,
    JobPriority,
    Role,
)
from app.domain.errors import DomainError, ValidationError
from app.models.job import GenerationJob
from app.models.plan import Dependency
from app.models.project import ProjectMember
from app.models.user import User
from app.services import generation_service, job_dag, job_queue, priority_queue, redelivery
from tests.conftest import TestSessionLocal
from tests.test_mcp_batch import (
    _as_mcp_user,
    _call,
    _call_err,
    _owner_email,
    _run,
    _session_body,
)
from tests.test_mcp_m8_wiring import _batch_job_id
from tests.test_phase3_generation import _create_doc, _setup_approved
from tests.test_worker_redelivery import _job_row, fake_redis, zero_backoff

__all__ = ["fake_redis", "zero_backoff"]

NODES = ("N001", "N002", "N003")


@pytest.fixture(autouse=True)
def _clean_queue_clients():
    job_queue.clear_test_client()
    priority_queue.clear_test_client()
    priority_queue.reset_starvation_state()
    yield
    job_queue.clear_test_client()
    priority_queue.clear_test_client()
    priority_queue.reset_starvation_state()


def _call_tool(monkeypatch, email: str, name: str, args: dict) -> dict:
    _as_mcp_user(monkeypatch, email)

    async def _body(session):
        return await _call(session, name, args)

    return _run(_session_body(_body))


def _call_tool_err(monkeypatch, email: str, name: str, args: dict) -> str:
    _as_mcp_user(monkeypatch, email)

    async def _body(session):
        return await _call_err(session, name, args)

    return _run(_session_body(_body))


def _add_reviewer(project_id: str) -> str:
    """A REVIEWER member of the project; returns their email."""
    with TestSessionLocal() as db:
        user = User(email="reviewer-r12r13@example.com", password_hash="test")
        db.add(user)
        db.flush()
        db.add(ProjectMember(
            project_id=uuid.UUID(project_id), user_id=user.id,
            role=Role.REVIEWER))
        db.commit()
        return user.email


def _add_cycle_edge(plan_id: str) -> None:
    """Close a cycle with one edge: N001 depends on N002, while N002
    already depends on N001 (the plan's real edges, probed 1 Des
    2026: N002 -> N001 and N003 -> N001, both REQUIRES)."""
    with TestSessionLocal() as db:
        db.add(Dependency(
            plan_id=uuid.UUID(plan_id), source_node_id="N001",
            target_node_id="N002",
            direction=DependencyDirection.DEPENDS_ON,
            type=DependencyType.REQUIRES))
        db.commit()


def _item_statuses(job_id: str) -> dict[str, str]:
    return {it["node_id"]: it["status"] for it in _job_row(job_id).items}


# --- R1.2: worker pop ------------------------------------------------------

def test_worker_pop_keeps_round_robin_fairness_across_projects():
    """Per-project decision (user, 1 Des 2026): project A flooding
    the queue with plan-tier jobs must NOT delay project B's batch
    job past its turn — B is served within the first two pops."""
    fake = fakeredis.FakeRedis(decode_responses=True)
    job_queue.set_test_client(fake)
    priority_queue.set_test_client(fake)
    a_jobs = [str(uuid.uuid4()) for _ in range(5)]
    b_job = str(uuid.uuid4())
    for jid in a_jobs:
        assert job_queue.enqueue_job(
            jid, "proj-a", priority=JobPriority.PLAN_GENERATION)
    assert job_queue.enqueue_job(b_job, "proj-b", priority=JobPriority.BATCH)

    popped = [str(job_queue.dequeue_job_id(fake, timeout=0)) for _ in range(6)]
    assert set(popped) == set(a_jobs) | {b_job}
    assert popped.index(b_job) <= 1  # B served on its turn, not after A's flood
    assert [j for j in popped if j in a_jobs] == a_jobs  # A keeps FIFO
    assert job_queue.dequeue_job_id(fake, timeout=0) is None


def test_worker_pop_guard_applies_within_one_project():
    """One project, 5 plan + 1 batch: the guard (default 4) forces
    the batch job out after 4 consecutive plan pops."""
    fake = fakeredis.FakeRedis(decode_responses=True)
    job_queue.set_test_client(fake)
    priority_queue.set_test_client(fake)
    plan_jobs = [str(uuid.uuid4()) for _ in range(5)]
    batch_job = str(uuid.uuid4())
    for jid in plan_jobs:
        job_queue.enqueue_job(jid, "proj-a", priority=JobPriority.PLAN_GENERATION)
    job_queue.enqueue_job(batch_job, "proj-a", priority=JobPriority.BATCH)

    popped = [str(job_queue.dequeue_job_id(fake, timeout=0)) for _ in range(6)]
    assert popped == plan_jobs[:4] + [batch_job, plan_jobs[4]]
    assert job_queue.dequeue_job_id(fake, timeout=0) is None


# --- R1.2: enqueue mapping + retry promotion -------------------------------

def test_enqueue_mapping_single_plan_batch_tiers(client, fake_redis, monkeypatch):
    """A BATCH job lands on the project's BATCH tier; a SINGLE job
    lands on PLAN_GENERATION; nothing lands on the legacy queue."""
    headers, project, plan = _setup_approved(client)
    owner = _owner_email(project["id"])
    _batch_job_id(monkeypatch, project, plan)

    doc = _create_doc(client, headers, plan, "N001")
    _as_mcp_user(monkeypatch, owner)

    async def _single(session):
        return await _call(session, "generate_document", {
            "document_id": doc["id"], "run_async": True})

    out = _run(_session_body(_single))
    # P3 async-first: a single generation is a ONE-NODE BATCH job, not
    # a SINGLE row — the tier mapping keys on that shape (1 node).
    row = _job_row(out["job"]["id"])
    assert row.kind == GenerationJobKind.BATCH
    assert len(row.node_ids) == 1
    assert out["job"]["status"] == "QUEUED"

    pid = project["id"]
    assert fake_redis.llen(
        job_queue.project_priority_queue_key(pid, JobPriority.BATCH)) == 1
    assert fake_redis.llen(
        job_queue.project_priority_queue_key(pid, JobPriority.PLAN_GENERATION)) == 1
    assert fake_redis.llen(
        job_queue.project_priority_queue_key(pid, JobPriority.EXPORT)) == 0
    assert fake_redis.llen(job_queue.project_queue_key(pid)) == 0
    assert fake_redis.llen(settings.redis_queue_key) == 0
    assert job_queue.queue_depth() == 2

    depths = _call_tool(monkeypatch, owner, "get_priority_queue_depths",
                        {"project_id": pid})
    assert depths["tiers"] == {
        "plan_generation": 1, "batch": 1, "export": 0}
    assert depths["legacy_project_queue"] == 0
    assert depths["total"] == 2


def test_retry_promotion_keeps_single_tier(client, fake_redis, zero_backoff, monkeypatch):
    """A SINGLE job's retry is promoted back onto the PLAN_GENERATION
    tier (the DB-backed resolver), not the BATCH default."""
    headers, project, plan = _setup_approved(client)
    owner = _owner_email(project["id"])
    doc = _create_doc(client, headers, plan, "N001")
    _as_mcp_user(monkeypatch, owner)

    async def _single(session):
        return await _call(session, "generate_document", {
            "document_id": doc["id"], "run_async": True})

    out = _run(_session_body(_single))
    job_id = uuid.UUID(out["job"]["id"])
    pid = uuid.UUID(project["id"])
    plan_key = job_queue.project_priority_queue_key(pid, JobPriority.PLAN_GENERATION)
    assert fake_redis.rpop(plan_key) is not None
    assert job_queue.queue_depth() == 0

    assert job_queue.schedule_retry(fake_redis, job_id, 0, project_id=pid)
    assert job_queue.promote_due_retries(
        fake_redis, resolve_priority=redelivery.resolve_job_priority) == 1
    assert fake_redis.llen(plan_key) == 1
    assert fake_redis.llen(
        job_queue.project_priority_queue_key(pid, JobPriority.BATCH)) == 0


# --- R1.3: DAG driver ------------------------------------------------------

def test_dag_failure_blocks_only_dependents_with_exact_reason(
    client, fake_redis, monkeypatch
):
    """The plan's real edges (probed 1 Des 2026): N002 and N003 both
    REQUIRE N001. Failing N001 blocks both dependents with the exact
    reason, visible via ``get_job_dag``."""
    headers, project, plan = _setup_approved(client)
    owner = _owner_email(project["id"])
    job_id = _batch_job_id(monkeypatch, project, plan)

    orig = generation_service._generate_one

    def _fail_n001(*args, **kwargs):
        node = kwargs.get("node") or (args[3] if len(args) > 3 else None)
        if node is not None and node.node_id == "N001":
            raise DomainError("simulated provider failure", code="provider_error")
        return orig(*args, **kwargs)

    monkeypatch.setattr(generation_service, "_generate_one", _fail_n001)
    generation_service._run_batch_job_thread(uuid.UUID(job_id))

    job = _job_row(job_id)
    assert job.status == GenerationJobStatus.FAILED
    assert job.error_code == "batch_partial_failure"
    assert _item_statuses(job_id) == {
        "N001": "FAILED", "N002": "SKIPPED", "N003": "SKIPPED"}
    for node_id in ("N002", "N003"):
        skipped = next(it for it in job.items if it["node_id"] == node_id)
        assert "Blocked by upstream dependency failure" in skipped["error"]
        assert "N001" in skipped["error"]
        assert "simulated provider failure" in skipped["error"]

    dag = _call_tool(monkeypatch, owner, "get_job_dag", {"job_id": job_id})
    assert dag["job_id"] == job_id
    assert dag["kind"] == GenerationJobKind.BATCH.value
    assert dag["dag"]["execution_order"] == ["N001", "N002", "N003"]
    assert dag["dag"]["succeeded_ids"] == []
    assert dag["dag"]["failed_ids"] == ["N001"]
    assert dag["dag"]["blocked_ids"] == ["N002", "N003"]
    assert dag["dag"]["results"]["N002"]["blocked_by"] == ["N001"]
    assert dag["dag"]["results"]["N003"]["blocked_by"] == ["N001"]
    assert "simulated provider failure" in dag["dag"]["blocked_reasons"]["N002"]

    # REVIEWER may read the DAG too.
    reviewer = _add_reviewer(project["id"])
    dag_r = _call_tool(monkeypatch, reviewer, "get_job_dag", {"job_id": job_id})
    assert dag_r["dag"]["blocked_ids"] == ["N002", "N003"]
    assert "not found" in _call_tool_err(
        monkeypatch, owner, "get_job_dag", {"job_id": str(uuid.uuid4())})


def test_dag_failure_leaves_independent_branch_running(
    client, fake_redis, monkeypatch
):
    """Failing N002 blocks nothing: N003 depends only on N001, so it
    still succeeds — the failure is isolated to the failed node's own
    dependents (here: none)."""
    _headers, project, plan = _setup_approved(client)
    job_id = _batch_job_id(monkeypatch, project, plan)

    orig = generation_service._generate_one

    def _fail_n002(*args, **kwargs):
        node = kwargs.get("node") or (args[3] if len(args) > 3 else None)
        if node is not None and node.node_id == "N002":
            raise DomainError("simulated provider failure", code="provider_error")
        return orig(*args, **kwargs)

    monkeypatch.setattr(generation_service, "_generate_one", _fail_n002)
    generation_service._run_batch_job_thread(uuid.UUID(job_id))

    job = _job_row(job_id)
    assert job.status == GenerationJobStatus.FAILED
    assert _item_statuses(job_id) == {
        "N001": "SUCCEEDED", "N002": "FAILED", "N003": "SUCCEEDED"}

    owner = _owner_email(project["id"])
    dag = _call_tool(monkeypatch, owner, "get_job_dag", {"job_id": job_id})
    assert dag["dag"]["succeeded_ids"] == ["N001", "N003"]
    assert dag["dag"]["failed_ids"] == ["N002"]
    assert dag["dag"]["blocked_ids"] == []


def test_dag_cycle_fails_closed_before_generation(
    client, fake_redis, monkeypatch
):
    """A dependency cycle (added after the job was created, so
    creation could not reject it) raises ValidationError from the
    run itself, before any document is generated."""
    _headers, project, plan = _setup_approved(client)
    job_id = _batch_job_id(monkeypatch, project, plan)
    _add_cycle_edge(plan["id"])

    with TestSessionLocal() as db:
        with pytest.raises(ValidationError, match="cycle detected"):
            generation_service.run_batch_job(db, job_id=uuid.UUID(job_id))

    assert _item_statuses(job_id) == {
        "N001": "PENDING", "N002": "PENDING", "N003": "PENDING"}


def test_dag_pause_stops_cleanly_leaving_pending(
    client, fake_redis, monkeypatch
):
    """Pausing after the first document stops the DAG cleanly: the
    remaining nodes stay PENDING — never FAILED, never BLOCKED.

    The pause is applied at the NODE boundary (wrapping
    ``job_dag.execute_dag``'s runner, after the first node returns):
    pausing from inside ``_generate_one`` deadlocks — the batch
    session holds the job row in an open transaction across the
    generation call, so a second session's UPDATE on that row waits
    forever (verified 1 Des 2026: pg_stat_activity showed the pause
    UPDATE blocked on a transaction lock held by the idle-in-
    transaction batch session). After a node returns, its checkpoint
    is committed and the row is free."""
    _headers, project, plan = _setup_approved(client)
    job_id = _batch_job_id(monkeypatch, project, plan)

    orig_execute = job_dag.execute_dag
    paused = {"done": False}

    def _execute_with_pause(nodes, runner):
        def _runner(node):
            out = runner(node)
            if not paused["done"]:
                paused["done"] = True
                with TestSessionLocal() as db:
                    row = db.get(GenerationJob, uuid.UUID(job_id))
                    row.status = GenerationJobStatus.PAUSED
                    db.commit()
            return out

        return orig_execute(nodes, _runner)

    monkeypatch.setattr(job_dag, "execute_dag", _execute_with_pause)
    generation_service._run_batch_job_thread(uuid.UUID(job_id))

    job = _job_row(job_id)
    assert job.status == GenerationJobStatus.PAUSED
    assert _item_statuses(job_id) == {
        "N001": "SUCCEEDED", "N002": "PENDING", "N003": "PENDING"}

    owner = _owner_email(project["id"])
    dag = _call_tool(monkeypatch, owner, "get_job_dag", {"job_id": job_id})
    assert dag["dag"]["succeeded_ids"] == ["N001"]
    assert dag["dag"]["blocked_ids"] == []
    assert dag["dag"]["results"]["N002"]["status"] == "PENDING"
    assert dag["dag"]["results"]["N003"]["status"] == "PENDING"


def test_get_priority_queue_depths_roles_and_404(client, fake_redis, monkeypatch):
    """Depths are readable by OWNER and REVIEWER; unknown project 404s."""
    _headers, project, _plan = _setup_approved(client)
    owner = _owner_email(project["id"])
    reviewer = _add_reviewer(project["id"])

    out = _call_tool(monkeypatch, reviewer, "get_priority_queue_depths",
                     {"project_id": project["id"]})
    assert out["tiers"] == {"plan_generation": 0, "batch": 0, "export": 0}
    assert out["total"] == 0
    assert "not found" in _call_tool_err(
        monkeypatch, owner, "get_priority_queue_depths",
        {"project_id": str(uuid.uuid4())})
