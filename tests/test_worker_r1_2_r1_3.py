"""Tests for R1.2 (priority queues + starvation guard) and R1.3 (Job DAG executor)."""
from __future__ import annotations

import fakeredis
import pytest

from app.services.job_dag import (
    DagNode,
    DagNodeStatus,
    execute_dag,
    topological_order,
)
from app.services.priority_queue import (
    JobPriority,
    clear_test_client,
    dequeue_priority_job,
    enqueue_priority_job,
    priority_depths,
    reset_starvation_state,
    set_test_client,
)


@pytest.fixture(autouse=True)
def _clean_priority_queue():
    clear_test_client()
    reset_starvation_state()
    yield
    clear_test_client()
    reset_starvation_state()


def test_r1_2_priority_order_plan_over_batch_over_export():
    fake = fakeredis.FakeRedis(decode_responses=True)
    set_test_client(fake)

    assert enqueue_priority_job("exp-1", project_id="p1", priority=JobPriority.EXPORT) is True
    assert enqueue_priority_job("bat-1", project_id="p1", priority=JobPriority.BATCH) is True
    assert enqueue_priority_job("pln-1", project_id="p1", priority=JobPriority.PLAN_GENERATION) is True

    assert priority_depths(project_id="p1") == {"plan_generation": 1, "batch": 1, "export": 1}

    first = dequeue_priority_job(project_id="p1")
    second = dequeue_priority_job(project_id="p1")
    third = dequeue_priority_job(project_id="p1")
    fourth = dequeue_priority_job(project_id="p1")

    assert first == ("pln-1", JobPriority.PLAN_GENERATION)
    assert second == ("bat-1", JobPriority.BATCH)
    assert third == ("exp-1", JobPriority.EXPORT)
    assert fourth is None


def test_r1_2_starvation_guard_guarantees_lower_priority_progress():
    fake = fakeredis.FakeRedis(decode_responses=True)
    set_test_client(fake)

    for i in range(8):
        enqueue_priority_job(f"high-{i}", project_id="p1", priority=JobPriority.PLAN_GENERATION)
    enqueue_priority_job("batch-1", project_id="p1", priority=JobPriority.BATCH)
    enqueue_priority_job("export-1", project_id="p1", priority=JobPriority.EXPORT)

    order = []
    while True:
        item = dequeue_priority_job(project_id="p1", max_consecutive_high=3)
        if item is None:
            break
        order.append(item[0])

    # After 3 consecutive HIGH jobs, batch-1 must run; after 3 more, export-1 must run.
    assert order.index("batch-1") == 3
    assert order.index("export-1") == 7
    assert len(order) == 10


def test_r1_2_fifo_preserved_within_same_priority():
    fake = fakeredis.FakeRedis(decode_responses=True)
    set_test_client(fake)

    enqueue_priority_job("b1", project_id="p1", priority=JobPriority.BATCH)
    enqueue_priority_job("b2", project_id="p1", priority=JobPriority.BATCH)
    enqueue_priority_job("b3", project_id="p1", priority=JobPriority.BATCH)

    popped = [dequeue_priority_job(project_id="p1")[0] for _ in range(3)]
    assert popped == ["b1", "b2", "b3"]


def test_r1_2_priority_is_per_project_guard_does_not_leak():
    """Wiring decision (user, 1 Des 2026): priority per project.
    Project A's flood of plan jobs and its starvation counter must not
    delay project B's batch job, and depths are per project."""
    fake = fakeredis.FakeRedis(decode_responses=True)
    set_test_client(fake)

    for i in range(8):
        enqueue_priority_job(f"a-high-{i}", project_id="A", priority=JobPriority.PLAN_GENERATION)
    enqueue_priority_job("a-batch-1", project_id="A", priority=JobPriority.BATCH)
    enqueue_priority_job("b-batch-1", project_id="B", priority=JobPriority.BATCH)

    assert priority_depths(project_id="A") == {"plan_generation": 8, "batch": 1, "export": 0}
    assert priority_depths(project_id="B") == {"plan_generation": 0, "batch": 1, "export": 0}

    # A's guard (max 3) forces its batch job on the 4th A pop ...
    a_order = []
    for _ in range(4):
        a_order.append(dequeue_priority_job(project_id="A", max_consecutive_high=3)[0])
    assert a_order == ["a-high-0", "a-high-1", "a-high-2", "a-batch-1"]
    # ... while B's batch job pops immediately: B's guard is fresh and
    # A's counter never leaks across projects.
    assert dequeue_priority_job(project_id="B", max_consecutive_high=3) == ("b-batch-1", JobPriority.BATCH)


def test_r1_2_legacy_project_queue_drains_as_lowest_tier():
    """Payloads enqueued before the wiring sit in the old per-project
    queue; they drain after every priority tier of that project."""
    import json

    from app.services import job_queue

    fake = fakeredis.FakeRedis(decode_responses=True)
    set_test_client(fake)
    fake.rpush(
        job_queue.project_queue_key("p1"),
        json.dumps({"job_id": "legacy-1", "enqueued_at": "2026-11-30T00:00:00Z"}),
    )
    enqueue_priority_job("bat-1", project_id="p1", priority=JobPriority.BATCH)

    assert dequeue_priority_job(project_id="p1") == ("bat-1", JobPriority.BATCH)
    assert dequeue_priority_job(project_id="p1") == ("legacy-1", JobPriority.BATCH)
    assert dequeue_priority_job(project_id="p1") is None


def test_r1_3_topological_order_and_diamond_dag_success():
    nodes = [
        DagNode("D", depends_on=("B", "C")),
        DagNode("B", depends_on=("A",)),
        DagNode("C", depends_on=("A",)),
        DagNode("A"),
    ]
    executed = []
    report = execute_dag(nodes, lambda n: executed.append(n.node_id) or f"ok:{n.node_id}")

    assert report.execution_order == ("A", "B", "C", "D")
    assert executed == ["A", "B", "C", "D"]
    assert report.succeeded_ids == ("A", "B", "C", "D")
    assert report.failed_ids == ()
    assert report.blocked_ids == ()


def test_r1_3_failure_only_blocks_dependents_and_reports_exact_reason():
    nodes = [
        DagNode("A"),
        DagNode("B", depends_on=("A",)),
        DagNode("C", depends_on=("B",)),
        DagNode("X"),
        DagNode("Y", depends_on=("X",)),
    ]
    ran = []

    def _runner(node: DagNode):
        ran.append(node.node_id)
        if node.node_id == "A":
            raise RuntimeError("provider timeout")
        return f"done:{node.node_id}"

    report = execute_dag(nodes, _runner)

    # Independent branch X -> Y succeeds; B and C are never executed and marked BLOCKED.
    assert report.failed_ids == ("A",)
    assert report.blocked_ids == ("B", "C")
    assert report.succeeded_ids == ("X", "Y")
    assert "B" not in ran and "C" not in ran
    assert report.results["B"].status == DagNodeStatus.BLOCKED
    assert report.results["B"].blocked_by == ("A",)
    assert "provider timeout" in report.blocked_reasons["B"]
    assert report.results["C"].blocked_by == ("B",)


def test_r1_3_cycle_detection_fails_closed():
    nodes = [
        DagNode("A", depends_on=("B",)),
        DagNode("B", depends_on=("A",)),
    ]
    with pytest.raises(ValueError, match="cycle detected"):
        topological_order(nodes)


def test_r1_3_unknown_dependency_fails_closed():
    nodes = [DagNode("A", depends_on=("MISSING",))]
    with pytest.raises(ValueError, match="unknown dependency"):
        topological_order(nodes)
