"""R2.5: revision tasks — failed batch nodes become persistent,
audited work items (``revision_tasks`` table), and a later
successful run of the node auto-resolves its task.

Failure injection reuses the test-only provider adapter from
``tests/test_phase3_generation.py`` (``MockProviderAdapterTestOnly``):
``fail_for_title`` fails one document deterministically; a healthy
adapter on resume proves the auto-resolve path end to end.
"""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from app.domain.enums import GenerationJobStatus
from app.domain.errors import ConflictError
from app.infra.providers.registry import register_adapter
from app.models.revision_task import RevisionTask
from app.services import revision_tasks
from tests.conftest import TestSessionLocal
from tests.test_phase3_generation import (
    MockProviderAdapterTestOnly,
    _setup_approved,
)
from tests.test_worker_redelivery import _job_row


def _tasks(project_id: str) -> list[dict]:
    """Plain task dicts for a project (fresh session, no detached
    ORM objects leak into the assertions)."""
    with TestSessionLocal() as db:
        rows = revision_tasks.list_tasks(db, project_id=uuid.UUID(project_id))
        return [revision_tasks.task_to_dict(t) for t in rows]


def _task_count(project_id: str) -> int:
    with TestSessionLocal() as db:
        return len(db.execute(
            select(RevisionTask).where(
                RevisionTask.project_id == uuid.UUID(project_id))
        ).scalars().all())


def _audit_events(project_id: str, entity_type: str) -> list[str]:
    from app.models.audit import AuditEvent

    with TestSessionLocal() as db:
        return [e.event_type.value for e in db.execute(
            select(AuditEvent).where(
                AuditEvent.project_id == uuid.UUID(project_id),
                AuditEvent.entity_type == entity_type)
        ).scalars().all()]


def _batch(client, headers, plan, *, engine="PROVIDER", provider="test-only-mock"):
    resp = client.post(
        f"/api/v1/document-plans/{plan['id']}/generate-batch",
        json={"engine": engine, "provider_name": provider}, headers=headers)
    assert resp.status_code == 201, resp.text
    return resp.json()


def _resume(client, headers, job_id: str) -> dict:
    resp = client.post(f"/api/v1/jobs/{job_id}/resume", json={}, headers=headers)
    assert resp.status_code == 200, resp.text
    return resp.json()


# --- creation ----------------------------------------------------------

def test_failed_node_creates_open_revision_task(client):
    """N003 ("API Reference") fails after its bounded provider
    attempts; N001/N002 succeed. Exactly one OPEN task exists, for
    N003, carrying the exact error — and the job still reports
    batch_partial_failure."""
    register_adapter("test-only-mock",
                     MockProviderAdapterTestOnly(fail_for_title="API Reference"))
    headers, project, plan = _setup_approved(client)
    job = _batch(client, headers, plan)
    assert job["status"] == "FAILED"
    assert job["error_code"] == "batch_partial_failure"
    assert {i["node_id"]: i["status"] for i in job["items"]} == {
        "N001": "SUCCEEDED", "N002": "SUCCEEDED", "N003": "FAILED"}
    tasks = _tasks(project["id"])
    assert len(tasks) == 1
    task = tasks[0]
    assert task["node_id"] == "N003"
    assert task["document_id"] == "DOC-003"
    assert task["plan_id"] == plan["id"]
    assert task["job_id"] == job["id"]
    assert task["status"] == "OPEN"
    assert task["resolution"] is None
    assert "provider_timeout" in (task["error"] or "")
    assert "simulated provider timeout for this document" in (task["error"] or "")
    assert task["error_code"] == "provider_timeout"
    assert task["attempts"] == 3  # bounded provider attempts, then give up
    assert "revision_task.created" in _audit_events(project["id"], "revision_task")


def test_skipped_dependents_get_no_task(client):
    """Failing N001 blocks N002/N003 (SKIPPED) — but only N001 gets
    a task. A node that never ran has nothing to revise; its
    upstream's task covers the work."""
    register_adapter("test-only-mock",
                     MockProviderAdapterTestOnly(fail_for_title="Project Overview"))
    headers, project, plan = _setup_approved(client)
    job = _batch(client, headers, plan)
    assert job["status"] == "FAILED"
    assert {i["node_id"]: i["status"] for i in job["items"]} == {
        "N001": "FAILED", "N002": "SKIPPED", "N003": "SKIPPED"}
    tasks = _tasks(project["id"])
    assert [t["node_id"] for t in tasks] == ["N001"]
    assert tasks[0]["status"] == "OPEN"


def test_transient_failure_that_recovers_creates_no_task(client):
    """A provider that times out once then succeeds: the job
    SUCCEEDS after its bounded retry, and no revision task is ever
    created — a failure the engine recovers from on its own is not
    revision work."""
    register_adapter("test-only-mock", MockProviderAdapterTestOnly(fail_times=1))
    headers, project, plan = _setup_approved(client)
    job = _batch(client, headers, plan)
    assert job["status"] == "SUCCEEDED"
    assert _task_count(project["id"]) == 0


# --- auto-resolve on a later successful run ----------------------------

def test_resume_success_auto_resolves_task(client):
    """N003 fails -> OPEN task. Resume with a healthy adapter:
    only N003 re-runs, succeeds, the job SUCCEEDS — and the task is
    RESOLVED with resolution auto_resolved_on_success, naming the
    resolving run."""
    register_adapter("test-only-mock",
                     MockProviderAdapterTestOnly(fail_for_title="API Reference"))
    headers, project, plan = _setup_approved(client)
    job = _batch(client, headers, plan)
    assert job["status"] == "FAILED"
    assert len(_tasks(project["id"])) == 1

    register_adapter("test-only-mock", MockProviderAdapterTestOnly(fail_times=0))
    resumed = _resume(client, headers, job["id"])
    assert resumed["status"] == "SUCCEEDED"
    assert {i["node_id"]: i["status"] for i in resumed["items"]} == {
        "N001": "SUCCEEDED", "N002": "SUCCEEDED", "N003": "SUCCEEDED"}
    tasks = _tasks(project["id"])
    assert len(tasks) == 1
    task = tasks[0]
    assert task["status"] == "RESOLVED"
    assert task["resolution"] == "auto_resolved_on_success"
    assert task["resolved_job_id"] == job["id"]
    assert task["resolved_at"] is not None
    assert "revision_task.resolved" in _audit_events(project["id"], "revision_task")


def test_repeated_failure_refreshes_open_task_not_duplicate(client):
    """The same node failing in a second, fresh job does NOT create
    a second OPEN task: the one outstanding task is refreshed with
    the latest error and the new surfacing job."""
    register_adapter("test-only-mock",
                     MockProviderAdapterTestOnly(fail_for_title="API Reference"))
    headers, project, plan = _setup_approved(client)
    job1 = _batch(client, headers, plan)
    assert job1["status"] == "FAILED"
    job2 = _batch(client, headers, plan)
    assert job2["status"] == "FAILED"
    tasks = _tasks(project["id"])
    assert len(tasks) == 1
    assert tasks[0]["node_id"] == "N003"
    assert tasks[0]["status"] == "OPEN"
    assert tasks[0]["job_id"] == job2["id"]  # refreshed to the latest run
    assert _audit_events(project["id"], "revision_task").count(
        "revision_task.created") == 1  # no second CREATED event


def test_resolved_task_is_not_reopened_by_later_failure(client):
    """A resolved task stays resolved: when the same node fails
    again later, a NEW task is created (the partial unique index
    only guards the OPEN one)."""
    register_adapter("test-only-mock",
                     MockProviderAdapterTestOnly(fail_for_title="API Reference"))
    headers, project, plan = _setup_approved(client)
    job1 = _batch(client, headers, plan)
    register_adapter("test-only-mock", MockProviderAdapterTestOnly(fail_times=0))
    _resume(client, headers, job1["id"])
    assert _tasks(project["id"])[0]["status"] == "RESOLVED"

    register_adapter("test-only-mock",
                     MockProviderAdapterTestOnly(fail_for_title="API Reference"))
    job2 = _batch(client, headers, plan)
    assert job2["status"] == "FAILED"
    tasks = _tasks(project["id"])
    assert len(tasks) == 2
    by_status = {t["status"] for t in tasks}
    assert by_status == {"OPEN", "RESOLVED"}
    open_task = next(t for t in tasks if t["status"] == "OPEN")
    assert open_task["job_id"] == job2["id"]


# --- manual resolve ----------------------------------------------------

def test_manual_resolve_and_double_resolve_conflict(client):
    """A human resolves the OPEN task with a note; resolving the
    same task again is a conflict (RESOLVED is terminal)."""
    register_adapter("test-only-mock",
                     MockProviderAdapterTestOnly(fail_for_title="API Reference"))
    headers, project, plan = _setup_approved(client)
    job = _batch(client, headers, plan)
    assert job["status"] == "FAILED"
    task_id = _tasks(project["id"])[0]["id"]

    with TestSessionLocal() as db:
        from app.models.user import User

        actor = db.execute(
            select(User).where(User.email == "owner@example.com")
        ).scalars().first()
        if actor is None:  # _setup_approved registers owner@example.com
            actor = db.execute(select(User)).scalars().first()
        task = revision_tasks.get_task(db, task_id=uuid.UUID(task_id))
        resolved = revision_tasks.resolve_task(
            db, task=task, actor=actor, note="fixed the source upstream")
        assert resolved.status.value == "RESOLVED"
        assert resolved.resolution == "manual"
        assert resolved.resolution_note == "fixed the source upstream"
        assert resolved.resolved_by_id == actor.id
        with pytest.raises(ConflictError, match="already RESOLVED"):
            revision_tasks.resolve_task(db, task=task, actor=actor)

    assert _tasks(project["id"])[0]["status"] == "RESOLVED"


# --- creation on a clean pause (DagStop) ---------------------------------

def test_pause_after_failed_node_still_creates_task(client, monkeypatch):
    """The batch is paused AFTER N002 failed but before N003 runs:
    the run settles via DagStop (job PAUSED, N003 PENDING) — and the
    task for N002 is still created, because the node failed terminally
    for this run. Resuming with a healthy adapter then succeeds and
    auto-resolves it.

    The pause is applied at the NODE boundary (wrapping
    ``job_dag.execute_dag``'s runner, after N002 raises): pausing from
    inside ``_generate_one`` deadlocks — the batch session holds the
    job row in an open transaction across the generation call, so a
    second session's UPDATE on that row waits forever (verified 1 Des
    2026: the R1.3 pause test). The probe runs on a FRESH batch: a
    resume would find N003 already SUCCEEDED, leaving no PENDING node
    for the pause check to stop on."""
    from app.models.job import GenerationJob
    from app.services import generation_service, job_dag

    register_adapter("test-only-mock",
                     MockProviderAdapterTestOnly(fail_for_title="User Guide"))
    headers, project, plan = _setup_approved(client)
    job1 = _batch(client, headers, plan)
    assert job1["status"] == "FAILED"  # first batch proves the failure
    assert _tasks(project["id"])[0]["node_id"] == "N002"

    # Resolve that task manually, so the DagStop path below can be
    # observed creating a NEW one.
    with TestSessionLocal() as db:
        from app.models.user import User

        actor = db.execute(select(User)).scalars().first()
        task = revision_tasks.open_task_for_node(
            db, plan_id=uuid.UUID(plan["id"]), node_id="N002")
        revision_tasks.resolve_task(db, task=task, actor=actor,
                                    note="cleared for the pause probe")
    assert _tasks(project["id"])[0]["status"] == "RESOLVED"

    # Fresh batch, paused right after N002 fails (N003 still PENDING).
    # The job id is only known AFTER the API call returns, while the
    # wrapper needs it DURING the run — so the wrapper pauses the
    # newest batch job of this plan (job2, created by the call below).
    orig_execute = job_dag.execute_dag
    paused = {"done": False}

    def _pause_newest_batch():
        with TestSessionLocal() as db:
            row = db.execute(
                select(GenerationJob).where(
                    GenerationJob.plan_id == uuid.UUID(plan["id"]))
                .order_by(GenerationJob.created_at.desc())
            ).scalars().first()
            row.status = GenerationJobStatus.PAUSED
            db.commit()

    def _execute_with_pause(nodes, runner):
        def _runner(node):
            try:
                return runner(node)
            except Exception:
                if node.node_id == "N002" and not paused["done"]:
                    paused["done"] = True
                    _pause_newest_batch()
                raise

        return orig_execute(nodes, _runner)

    monkeypatch.setattr(job_dag, "execute_dag", _execute_with_pause)
    job2 = _batch(client, headers, plan)
    assert job2["status"] == "PAUSED"
    assert {i["node_id"]: i["status"] for i in job2["items"]} == {
        "N001": "SUCCEEDED", "N002": "FAILED", "N003": "PENDING"}
    tasks = _tasks(project["id"])
    assert len(tasks) == 2
    open_task = next(t for t in tasks if t["status"] == "OPEN")
    assert open_task["node_id"] == "N002"
    assert open_task["job_id"] == job2["id"]

    # Healthy resume: N002 + N003 succeed, job SUCCEEDED, task auto-resolved.
    monkeypatch.undo()
    register_adapter("test-only-mock", MockProviderAdapterTestOnly(fail_times=0))
    resumed2 = _resume(client, headers, job2["id"])
    assert resumed2["status"] == "SUCCEEDED"
    tasks = _tasks(project["id"])
    assert {t["status"] for t in tasks} == {"RESOLVED"}
    assert next(t for t in tasks
                if t["resolution"] == "auto_resolved_on_success")["resolved_job_id"] == job2["id"]


def test_template_poison_fails_two_nodes_then_fix_and_resume_resolves_both(client):
    """A different failure mode, with no provider involved: a PROJECT
    template (document_type OTHER — shared by N002 and N003) with
    duplicate section titles makes both nodes fail the
    post-generation check (GEN-DUPLICATE-SECTION) while N001
    succeeds. Two OPEN tasks are created; fixing the template with a
    new revision and resuming auto-resolves both."""
    headers, project, plan = _setup_approved(client)
    nodes = {n["node_id"]: n for n in plan["nodes"]}
    assert nodes["N002"]["node_type"] == nodes["N003"]["node_type"] == "OTHER"
    assert nodes["N001"]["node_type"] == "OVERVIEW"

    r = client.get("/api/v1/templates?scope=GLOBAL", headers=headers)
    assert r.status_code == 200, r.text
    glob = next(t for t in r.json() if t["name"] == "general-report")
    r = client.get(f"/api/v1/templates/{glob['id']}/revisions/1", headers=headers)
    assert r.status_code == 200, r.text
    content = dict(r.json()["content"])
    content["sections"] = [
        {"title": "Overview", "instruction": "x", "required": True},
        {"title": "Overview", "instruction": "x", "required": True},
    ]
    r = client.post("/api/v1/templates", json={
        "scope": "PROJECT", "project_id": project["id"],
        "name": "poison-spec", "document_type": "OTHER",
        "content": content}, headers=headers)
    assert r.status_code == 201, r.text
    poison_id = r.json()["id"]

    resp = client.post(
        f"/api/v1/document-plans/{plan['id']}/generate-batch",
        json={"engine": "TEMPLATE"}, headers=headers)
    assert resp.status_code == 201, resp.text
    job = resp.json()
    assert job["status"] == "FAILED"
    assert {i["node_id"]: i["status"] for i in job["items"]} == {
        "N001": "SUCCEEDED", "N002": "FAILED", "N003": "FAILED"}
    for node_id in ("N002", "N003"):
        err = next(i["error"] for i in job["items"] if i["node_id"] == node_id)
        assert "GEN-DUPLICATE-SECTION" in err, err
    tasks = _tasks(project["id"])
    assert len(tasks) == 2
    assert {t["node_id"] for t in tasks} == {"N002", "N003"}
    assert all(t["status"] == "OPEN" for t in tasks)
    assert all(t["error_code"] == "validation_error" for t in tasks)

    # Fix the cause, not the node: a new template revision with the
    # duplicate removed. The resume re-resolves the template per node.
    content["sections"] = [
        {"title": "Overview", "instruction": "x", "required": True},
    ]
    r = client.post(f"/api/v1/templates/{poison_id}/revisions",
                    json={"content": content}, headers=headers)
    assert r.status_code == 201, r.text
    resumed = _resume(client, headers, job["id"])
    assert resumed["status"] == "SUCCEEDED"
    assert {i["node_id"]: i["status"] for i in resumed["items"]} == {
        "N001": "SUCCEEDED", "N002": "SUCCEEDED", "N003": "SUCCEEDED"}
    tasks = _tasks(project["id"])
    assert len(tasks) == 2
    assert all(t["status"] == "RESOLVED" for t in tasks)
    assert all(t["resolution"] == "auto_resolved_on_success" for t in tasks)
    assert all(t["resolved_job_id"] == job["id"] for t in tasks)


def test_get_task_404_and_list_filters(client):
    """Unknown task id is a 404; list filters by plan and status."""
    register_adapter("test-only-mock",
                     MockProviderAdapterTestOnly(fail_for_title="API Reference"))
    headers, project, plan = _setup_approved(client)
    job = _batch(client, headers, plan)
    assert job["status"] == "FAILED"

    with TestSessionLocal() as db:
        with pytest.raises(Exception, match="not found"):
            revision_tasks.get_task(db, task_id=uuid.uuid4())
        opened = revision_tasks.list_tasks(
            db, project_id=uuid.UUID(project["id"]),
            status=revision_tasks.parse_status("OPEN"))
        assert len(opened) == 1
        resolved = revision_tasks.list_tasks(
            db, project_id=uuid.UUID(project["id"]),
            status=revision_tasks.parse_status("RESOLVED"))
        assert resolved == []
        other_plan = revision_tasks.list_tasks(
            db, project_id=uuid.UUID(project["id"]),
            plan_id=uuid.uuid4())
        assert other_plan == []
        with pytest.raises(Exception, match="invalid revision task status"):
            revision_tasks.parse_status("BOGUS")
