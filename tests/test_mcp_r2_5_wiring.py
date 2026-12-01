"""R2.5 wiring: ``list_revision_tasks`` + ``resolve_revision_task``
through the real in-memory FastMCP session, plus the per-node
outcome table in ``get_job_dag``.

Failure injection is the same monkeypatched ``_generate_one`` used
by ``tests/test_mcp_r1_2_r1_3_wiring.py``: N002 raises a DomainError,
N001/N003 generate for real (TEMPLATE_DRAFT engine — no provider
needed).
"""
from __future__ import annotations

import uuid

import pytest

from app.domain.enums import GenerationJobStatus
from app.domain.errors import DomainError
from app.mcp.tool_versions import TOOL_VERSIONS
from app.services import generation_service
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
from tests.test_mcp_r1_2_r1_3_wiring import (
    _add_reviewer,
    _call_tool,
    _call_tool_err,
    _clean_queue_clients,
    _item_statuses,
)
from tests.test_mcp_server import EXPECTED_TOOLS
from tests.test_phase3_generation import _setup_approved
from tests.test_worker_redelivery import _job_row, fake_redis, zero_backoff

__all__ = ["fake_redis", "zero_backoff", "_clean_queue_clients"]

NODES = ("N001", "N002", "N003")


def _fail_node(monkeypatch, node_id: str, flag: dict):
    """Monkeypatch ``_generate_one`` to fail ``node_id`` while
    ``flag["fail"]`` is set; the flag lets a later resume run the
    same node healthy without unpatching."""
    orig = generation_service._generate_one

    def _patched(*args, **kwargs):
        node = kwargs.get("node") or (args[3] if len(args) > 3 else None)
        if flag["fail"] and node is not None and node.node_id == node_id:
            raise DomainError("simulated provider failure", code="provider_error")
        return orig(*args, **kwargs)

    monkeypatch.setattr(generation_service, "_generate_one", _patched)


def _run_failed_batch(client, fake_redis, monkeypatch):  # noqa: ARG001
    """A 3-node batch where N002 fails; returns (headers, project,
    plan, owner, job_id)."""
    headers, project, plan = _setup_approved(client)
    owner = _owner_email(project["id"])
    job_id = _batch_job_id(monkeypatch, project, plan)
    flag = {"fail": True}
    _fail_node(monkeypatch, "N002", flag)
    generation_service._run_batch_job_thread(uuid.UUID(job_id))
    job = _job_row(job_id)
    assert job.status == GenerationJobStatus.FAILED
    assert _item_statuses(job_id) == {
        "N001": "SUCCEEDED", "N002": "FAILED", "N003": "SUCCEEDED"}
    return headers, project, plan, owner, job_id, flag


def _list(monkeypatch, email, project_id, **filters):
    return _call_tool(monkeypatch, email, "list_revision_tasks",
                      {"project_id": project_id, **filters})


# --- inventory -------------------------------------------------------------

def test_mcp_inventory_tools_with_revision_tasks():
    """R2.5 adds 2 tools (64 -> 66): 1 write (resolve) + 1 read
    (list). Both are 1.0.0/stable. (Total is 70 since R2.6 added
    4 more; the total lives in test_mcp_prompt_engine_wiring.)"""
    assert len(EXPECTED_TOOLS) == 70
    assert "list_revision_tasks" in EXPECTED_TOOLS
    assert "resolve_revision_task" in EXPECTED_TOOLS
    for name in ("list_revision_tasks", "resolve_revision_task"):
        entry = TOOL_VERSIONS[name]
        assert entry["version"] == "1.0.0", name
        assert entry["status"] == "stable", name


# --- list_revision_tasks ---------------------------------------------------

def test_list_revision_tasks_filters_and_roles(client, fake_redis, monkeypatch):
    _, project, plan, owner, job_id, _ = _run_failed_batch(
        client, fake_redis, monkeypatch)

    out = _list(monkeypatch, owner, project["id"])
    assert out["summary"] == {"OPEN": 1, "RESOLVED": 0}
    assert len(out["tasks"]) == 1
    task = out["tasks"][0]
    assert task["node_id"] == "N002"
    assert task["document_id"] == "DOC-002"
    assert task["plan_id"] == plan["id"]
    assert task["job_id"] == job_id
    assert task["status"] == "OPEN"
    assert task["error"] == "provider_error: simulated provider failure"
    assert task["error_code"] == "provider_error"
    assert task["resolution"] is None

    # Filters: status + plan.
    assert _list(monkeypatch, owner, project["id"],
                 status="RESOLVED")["tasks"] == []
    assert len(_list(monkeypatch, owner, project["id"],
                     plan_id=plan["id"])["tasks"]) == 1
    # A plan that does not exist at all is a 404, like an unknown
    # project — while a real plan with no tasks lists empty.
    assert "not found" in _call_tool_err(
        monkeypatch, owner, "list_revision_tasks",
        {"project_id": project["id"], "plan_id": str(uuid.uuid4())})
    # Newest first (single task — trivially satisfied; the shape is
    # what matters here).
    assert out["tasks"][0]["created_at"] is not None

    # REVIEWER may read; unknown project is 404; bad status is a
    # validation error.
    reviewer = _add_reviewer(project["id"])
    assert len(_list(monkeypatch, reviewer, project["id"])["tasks"]) == 1
    assert "not found" in _call_tool_err(
        monkeypatch, owner, "list_revision_tasks",
        {"project_id": str(uuid.uuid4())})
    assert "invalid revision task status" in _call_tool_err(
        monkeypatch, owner, "list_revision_tasks",
        {"project_id": project["id"], "status": "BOGUS"})


# --- get_job_dag outcome table ---------------------------------------------

def test_get_job_dag_includes_revision_task(client, fake_redis, monkeypatch):
    _, project, plan, owner, job_id, _ = _run_failed_batch(
        client, fake_redis, monkeypatch)
    task_id = _list(monkeypatch, owner, project["id"])["tasks"][0]["id"]

    dag = _call_tool(monkeypatch, owner, "get_job_dag", {"job_id": job_id})
    results = dag["dag"]["results"]
    assert results["N002"]["status"] == "FAILED"
    assert results["N002"]["revision_task"] is not None
    assert results["N002"]["revision_task"]["id"] == task_id
    assert results["N002"]["revision_task"]["status"] == "OPEN"
    # Nodes that never failed carry no task.
    assert results["N001"]["revision_task"] is None
    assert results["N003"]["revision_task"] is None
    assert dag["dag"]["failed_ids"] == ["N002"]


# --- resolve_revision_task ---------------------------------------------------

def test_resolve_revision_task_manual_and_conflict(
    client, fake_redis, monkeypatch
):
    _, project, plan, owner, job_id, _ = _run_failed_batch(
        client, fake_redis, monkeypatch)
    task_id = _list(monkeypatch, owner, project["id"])["tasks"][0]["id"]

    # REVIEWER may not resolve (write tool, OWNER/ADMIN/EDITOR only).
    reviewer = _add_reviewer(project["id"])
    assert "not allowed" in _call_tool_err(
        monkeypatch, reviewer, "resolve_revision_task",
        {"task_id": task_id})

    resolved = _call_tool(monkeypatch, owner, "resolve_revision_task",
                          {"task_id": task_id,
                           "note": "fixed the source upstream"})["task"]
    assert resolved["status"] == "RESOLVED"
    assert resolved["resolution"] == "manual"
    assert resolved["resolution_note"] == "fixed the source upstream"
    assert resolved["resolved_at"] is not None

    # RESOLVED is terminal: a second resolve is a conflict.
    assert "already RESOLVED" in _call_tool_err(
        monkeypatch, owner, "resolve_revision_task", {"task_id": task_id})
    # Unknown task is 404.
    assert "not found" in _call_tool_err(
        monkeypatch, owner, "resolve_revision_task",
        {"task_id": str(uuid.uuid4())})

    # The DAG now shows the resolved task on the failed node.
    dag = _call_tool(monkeypatch, owner, "get_job_dag", {"job_id": job_id})
    assert dag["dag"]["results"]["N002"]["revision_task"]["status"] == "RESOLVED"
    assert dag["dag"]["results"]["N002"]["revision_task"]["resolution"] == "manual"


# --- auto-resolve on resume ---------------------------------------------------

def test_resume_success_auto_resolves_task_via_mcp(
    client, fake_redis, monkeypatch
):
    _, project, plan, owner, job_id, flag = _run_failed_batch(
        client, fake_redis, monkeypatch)
    task_id = _list(monkeypatch, owner, project["id"])["tasks"][0]["id"]

    # N002 is healthy again; resume through the MCP tool, then drive
    # the queued run with the real worker entry point.
    flag["fail"] = False
    resumed = _call_tool(monkeypatch, owner, "resume_job", {"job_id": job_id})
    assert resumed["job"]["status"] == "QUEUED"
    generation_service._run_batch_job_thread(uuid.UUID(job_id))

    job = _job_row(job_id)
    assert job.status == GenerationJobStatus.SUCCEEDED
    assert _item_statuses(job_id) == {
        "N001": "SUCCEEDED", "N002": "SUCCEEDED", "N003": "SUCCEEDED"}
    out = _list(monkeypatch, owner, project["id"])
    assert out["summary"] == {"OPEN": 0, "RESOLVED": 1}
    task = out["tasks"][0]
    assert task["id"] == task_id
    assert task["status"] == "RESOLVED"
    assert task["resolution"] == "auto_resolved_on_success"
    assert task["resolved_job_id"] == job_id

    dag = _call_tool(monkeypatch, owner, "get_job_dag", {"job_id": job_id})
    rt = dag["dag"]["results"]["N002"]["revision_task"]
    assert rt["id"] == task_id
    assert rt["status"] == "RESOLVED"
