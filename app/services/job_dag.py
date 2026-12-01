"""R1.3: Topological Job DAG execution with isolated downstream failure blocking."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import asdict, dataclass
from enum import Enum
from typing import Any, Callable, Iterable


class DagNodeStatus(str, Enum):
    PENDING = "PENDING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    BLOCKED = "BLOCKED"


class DagStop(Exception):
    """Raised by a DAG runner to stop the whole execution cleanly
    (pause / cancel / stop_after in the batch driver). It is NOT a
    node failure: ``execute_dag`` lets it propagate instead of
    marking the node FAILED, and the driver leaves the remaining
    nodes PENDING so a later resume can pick them up. Added during
    the R1.3 wiring (PR #21) — the branch's executor had no
    early-stop signal, so a pause mid-DAG would have been recorded
    as a node failure."""

    pass


@dataclass(frozen=True)
class DagNode:
    node_id: str
    depends_on: tuple[str, ...] = ()


@dataclass(frozen=True)
class DagNodeResult:
    node_id: str
    status: DagNodeStatus
    output: Any = None
    error: str | None = None
    blocked_by: tuple[str, ...] = ()
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["status"] = self.status.value
        data["blocked_by"] = list(self.blocked_by)
        return data


@dataclass(frozen=True)
class DagExecutionReport:
    execution_order: tuple[str, ...]
    results: dict[str, DagNodeResult]
    succeeded_ids: tuple[str, ...]
    failed_ids: tuple[str, ...]
    blocked_ids: tuple[str, ...]
    blocked_reasons: dict[str, str]

    def to_dict(self) -> dict[str, Any]:
        return {
            "execution_order": list(self.execution_order),
            "succeeded_ids": list(self.succeeded_ids),
            "failed_ids": list(self.failed_ids),
            "blocked_ids": list(self.blocked_ids),
            "blocked_reasons": dict(self.blocked_reasons),
            "results": {k: v.to_dict() for k, v in self.results.items()},
        }


def topological_order(nodes: Iterable[DagNode]) -> list[DagNode]:
    """Return nodes in deterministic topological order; fail closed on missing deps or cycles."""
    node_map: dict[str, DagNode] = {}
    for n in nodes:
        if n.node_id in node_map:
            raise ValueError(f"duplicate node_id in job DAG: {n.node_id}")
        node_map[n.node_id] = n

    indegree: dict[str, int] = {nid: 0 for nid in node_map}
    dependents: dict[str, list[str]] = defaultdict(list)

    for nid, node in node_map.items():
        for dep in node.depends_on:
            if dep not in node_map:
                raise ValueError(f"unknown dependency '{dep}' referenced by node '{nid}'")
            dependents[dep].append(nid)
            indegree[nid] += 1

    ready = sorted(nid for nid, deg in indegree.items() if deg == 0)
    ordered: list[DagNode] = []

    while ready:
        current = ready.pop(0)
        ordered.append(node_map[current])
        for nxt in dependents[current]:
            indegree[nxt] -= 1
            if indegree[nxt] == 0:
                ready.append(nxt)
                ready.sort()

    if len(ordered) != len(node_map):
        remaining = sorted(nid for nid, deg in indegree.items() if deg > 0)
        raise ValueError(f"cycle detected in job DAG involving: {', '.join(remaining)}")

    return ordered


def execute_dag(
    nodes: Iterable[DagNode],
    runner: Callable[[DagNode], Any],
) -> DagExecutionReport:
    """Execute a DAG in topological order; failures block only their dependents."""
    ordered = topological_order(nodes)
    results: dict[str, DagNodeResult] = {}

    for node in ordered:
        failing_deps = [
            dep
            for dep in node.depends_on
            if results[dep].status in (DagNodeStatus.FAILED, DagNodeStatus.BLOCKED)
        ]
        if failing_deps:
            causes = []
            for dep in failing_deps:
                dep_res = results[dep]
                detail = dep_res.error or dep_res.reason or dep_res.status.value
                causes.append(f"{dep} ({detail})")
            reason = f"Blocked by upstream dependency failure: {'; '.join(causes)}"
            results[node.node_id] = DagNodeResult(
                node_id=node.node_id,
                status=DagNodeStatus.BLOCKED,
                blocked_by=tuple(failing_deps),
                reason=reason,
            )
            continue

        try:
            out = runner(node)
            results[node.node_id] = DagNodeResult(
                node_id=node.node_id,
                status=DagNodeStatus.SUCCEEDED,
                output=out,
            )
        except DagStop:
            # Clean stop (pause/cancel/stop_after): propagate, do not
            # mark the node FAILED and do not touch the remaining
            # nodes — they stay PENDING for a later resume.
            raise
        except Exception as exc:
            results[node.node_id] = DagNodeResult(
                node_id=node.node_id,
                status=DagNodeStatus.FAILED,
                error=str(exc),
                reason=f"Execution failed: {exc}",
            )

    order_ids = tuple(n.node_id for n in ordered)
    succeeded = tuple(nid for nid in order_ids if results[nid].status == DagNodeStatus.SUCCEEDED)
    failed = tuple(nid for nid in order_ids if results[nid].status == DagNodeStatus.FAILED)
    blocked = tuple(nid for nid in order_ids if results[nid].status == DagNodeStatus.BLOCKED)
    blocked_reasons = {nid: results[nid].reason for nid in blocked}

    return DagExecutionReport(
        execution_order=order_ids,
        results=results,
        succeeded_ids=succeeded,
        failed_ids=failed,
        blocked_ids=blocked,
        blocked_reasons=blocked_reasons,
    )
