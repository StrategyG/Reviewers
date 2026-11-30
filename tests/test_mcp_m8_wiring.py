"""M8 wiring: get_progress / request_cancel tools, worker hook, export guard.

Covers the wiring on top of the unit-tested tracker
(``tests/test_mcp_m8.py``) through the real in-memory FastMCP session
(same pattern as ``tests/test_mcp_batch.py``) and the real worker
path (``process_next`` over fakeredis):

- a completed batch reports SUCCEEDED / 100% with all documents and
  revision ids through ``get_progress``;
- ``request_cancel`` marks a queued job CANCELLED (and a terminal job
  is 409, an unknown job 404);
- the worker observes a tracker-only cancel between documents and
  stops without generating anything;
- a failed batch marks its progress FAILED;
- a long-document job reports per-section progress to SUCCEEDED;
- the export guard blocks a required document left unfinished by a
  cancelled job, and excludes it when it is optional.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from app.domain.enums import GenerationJobKind, GenerationJobStatus, Role
from app.mcp.progress import (
    clear_test_client,
    progress_tracker,
    set_test_client,
)
from app.models.job import GenerationJob
from app.models.plan import DocumentNode
from app.models.project import ProjectMember
from app.worker import process_next
from tests.conftest import TestSessionLocal
from tests.test_mcp_batch import (
    _as_mcp_user,
    _call,
    _call_err,
    _owner_email,
    _run,
    _session_body,
)
from tests.test_mcp_long_document import LONG_SECTIONS, _setup_long_plan
from tests.test_phase3_generation import _setup_approved
from tests.test_phase5_export import _setup_ready
from tests.test_worker_redelivery import _job_row, fake_redis, zero_backoff

__all__ = ["fake_redis", "zero_backoff"]

NODES = ("N001", "N002", "N003")


@pytest.fixture(autouse=True)
def _m8_tracker_state():
    """Fresh tracker for every test (module-level state is shared by
    the MCP tools and the worker, both in-process here)."""
    progress_tracker.reset()
    clear_test_client()
    try:
        yield
    finally:
        progress_tracker.reset()
        clear_test_client()


@pytest.fixture()
def _m8_redis(fake_redis):
    """Share one fakeredis between the tracker and the job queue."""
    set_test_client(fake_redis)
    yield fake_redis


def _owner_id(project_id: str) -> str:
    with TestSessionLocal() as db:
        member = db.execute(
            select(ProjectMember).where(
                ProjectMember.project_id == uuid.UUID(project_id),
                ProjectMember.role == Role.OWNER,
            )
        ).scalar_one()
        return str(member.user_id)


def _batch_job_id(monkeypatch, project, plan) -> str:
    """Create a QUEUED batch job via the MCP tool and return its id."""
    _as_mcp_user(monkeypatch, _owner_email(project["id"]))

    async def _body(session):
        out = await _call(session, "generate_batch", {"plan_id": plan["id"]})
        assert out["job"]["status"] == "QUEUED"
        assert len(out["job"]["items"]) == 3
        return out["job"]["id"]

    return _run(_session_body(_body))


def _cancelled_snapshot(job_id: str, *, finished=(), unfinished=NODES):
    """A tracker snapshot as if a batch ran then was cancelled."""
    progress_tracker.start_job(job_id, document_ids=list(NODES))
    done = 0
    for node_id in finished:
        done += 1
        progress_tracker.report_progress(
            job_id, completed_units=done, finished_document_id=node_id,
            finished_revision_id=f"rev-{node_id}")
    return progress_tracker.request_cancel(
        job_id, actor_id="user-1", reason="test stop")


def _bare_job_row(project_id: str, plan_id: str, owner_id: str) -> str:
    """A QUEUED batch job row (no worker run) for export-guard tests."""
    with TestSessionLocal() as db:
        job = GenerationJob(
            project_id=uuid.UUID(project_id),
            plan_id=uuid.UUID(plan_id),
            created_by_id=uuid.UUID(owner_id),
            kind=GenerationJobKind.BATCH,
            status=GenerationJobStatus.QUEUED,
            node_ids=list(NODES),
            items=[{"node_id": n, "status": "PENDING"} for n in NODES],
        )
        db.add(job)
        db.commit()
        return str(job.id)


# --- get_progress ------------------------------------------------------------

def test_get_progress_tracks_completed_batch(
    client, _m8_redis, zero_backoff, monkeypatch
):
    _headers, project, plan = _setup_approved(client)
    job_id = _batch_job_id(monkeypatch, project, plan)
    assert process_next(_m8_redis, timeout=1) is True
    assert _job_row(job_id).status == GenerationJobStatus.SUCCEEDED

    async def _body(session):
        return await _call(session, "get_progress", {"job_id": job_id})

    out = _run(_session_body(_body))
    assert out["job_id"] == job_id
    progress = out["progress"]
    assert progress["status"] == "SUCCEEDED"
    assert progress["percent"] == 100.0
    assert progress["total_units"] == 3
    assert progress["completed_units"] == 3
    assert set(progress["completed_document_ids"]) == set(NODES)
    assert len(progress["completed_revision_ids"]) == 3
    assert progress["unfinished_document_ids"] == []
    assert progress["cancelled"] is False


def test_get_progress_404_for_untracked_job(
    client, _m8_redis, zero_backoff, monkeypatch
):
    _headers, project, plan = _setup_approved(client)
    job_id = _batch_job_id(monkeypatch, project, plan)

    async def _body(session):
        return await _call_err(session, "get_progress", {"job_id": job_id})

    err = _run(_session_body(_body))
    assert "[not_found]" in err


def test_get_progress_404_for_unknown_job(client, monkeypatch):
    _headers, project, plan = _setup_approved(client)
    _as_mcp_user(monkeypatch, _owner_email(project["id"]))

    async def _body(session):
        return await _call_err(
            session, "get_progress", {"job_id": str(uuid.uuid4())})

    err = _run(_session_body(_body))
    assert "[not_found]" in err


# --- request_cancel ----------------------------------------------------------

def test_request_cancel_on_queued_job(
    client, _m8_redis, zero_backoff, monkeypatch
):
    _headers, project, plan = _setup_approved(client)
    job_id = _batch_job_id(monkeypatch, project, plan)

    async def _body(session):
        out = await _call(session, "request_cancel", {"job_id": job_id})
        assert out["cancelled"] is True
        assert out["already_cancelled"] is False
        # Never tracked (worker never ran): no snapshot to return.
        assert out["progress"] is None
        job = await _call(session, "get_job", {"job_id": job_id})
        return job["job"]["status"]

    assert _run(_session_body(_body)) == "CANCELLED"
    # The worker has nothing left to claim for this job.
    assert _job_row(job_id).status == GenerationJobStatus.CANCELLED


def test_worker_observes_tracker_cancel_before_first_document(
    client, _m8_redis, zero_backoff, monkeypatch
):
    _headers, project, plan = _setup_approved(client)
    job_id = _batch_job_id(monkeypatch, project, plan)
    # Cancel through the tracker only (no DB flag): the worker must
    # still stop at its between-documents check.
    snap = _cancelled_snapshot(job_id)
    assert snap.cancelled is True
    assert process_next(_m8_redis, timeout=1) is True
    row = _job_row(job_id)
    assert row.status == GenerationJobStatus.CANCELLED
    # Nothing was attempted: every item is still PENDING.
    assert [it.get("status") for it in row.items] == ["PENDING"] * 3
    with TestSessionLocal() as db:
        from app.models.document import DocumentRevision
        revs = list(db.execute(
            select(DocumentRevision).where(
                DocumentRevision.generation_job_id == uuid.UUID(job_id))
        ).scalars().all())
    assert revs == []


def test_request_cancel_409_for_terminal_job(
    client, _m8_redis, zero_backoff, monkeypatch
):
    _headers, project, plan = _setup_approved(client)
    job_id = _batch_job_id(monkeypatch, project, plan)
    assert process_next(_m8_redis, timeout=1) is True
    assert _job_row(job_id).status == GenerationJobStatus.SUCCEEDED

    async def _body(session):
        return await _call_err(session, "request_cancel", {"job_id": job_id})

    err = _run(_session_body(_body))
    assert "[conflict]" in err


def test_request_cancel_404_for_unknown_job(client, monkeypatch):
    _headers, project, plan = _setup_approved(client)
    _as_mcp_user(monkeypatch, _owner_email(project["id"]))

    async def _body(session):
        return await _call_err(
            session, "request_cancel", {"job_id": str(uuid.uuid4())})

    err = _run(_session_body(_body))
    assert "[not_found]" in err


def test_request_cancel_twice_is_idempotent(
    client, _m8_redis, zero_backoff, monkeypatch
):
    _headers, project, plan = _setup_approved(client)
    job_id = _batch_job_id(monkeypatch, project, plan)
    _cancelled_snapshot(job_id)

    async def _body(session):
        first = await _call(session, "request_cancel", {"job_id": job_id})
        # The first call sees the tracker snapshot already CANCELLED
        # and reports it without touching the DB job row again.
        assert first["cancelled"] is True
        assert first["already_cancelled"] is True
        assert first["progress"]["cancelled"] is True
        return first

    _run(_session_body(_body))
    # The DB job itself is still QUEUED (tracker-only cancel so far);
    # the worker observes it and marks it CANCELLED.
    assert process_next(_m8_redis, timeout=1) is True
    assert _job_row(job_id).status == GenerationJobStatus.CANCELLED


# --- failed batch + long document --------------------------------------------

def test_failed_batch_marks_progress_failed(
    client, _m8_redis, zero_backoff, monkeypatch
):
    _headers, project, plan = _setup_approved(client)
    _as_mcp_user(monkeypatch, _owner_email(project["id"]))

    async def _body(session):
        out = await _call(session, "generate_batch",
                          {"plan_id": plan["id"], "engine": "provider"})
        return out["job"]["id"]

    job_id = _run(_session_body(_body))
    assert process_next(_m8_redis, timeout=1) is True
    assert _job_row(job_id).status == GenerationJobStatus.FAILED

    async def _progress(session):
        return await _call(session, "get_progress", {"job_id": job_id})

    progress = _run(_session_body(_progress))["progress"]
    assert progress["status"] == "FAILED"
    assert progress["percent"] == 0.0
    assert progress["unfinished_document_ids"] == list(NODES)


def test_sectional_progress_tracks_long_document(
    client, _m8_redis, zero_backoff, monkeypatch
):
    _headers, project, plan = _setup_long_plan(client)
    _as_mcp_user(monkeypatch, _owner_email(project["id"]))

    async def _body(session):
        out = await _call(session, "generate_long_document",
                          {"plan_id": plan["id"], "node_id": "N002"})
        return out["job"]["id"]

    job_id = _run(_session_body(_body))
    assert process_next(_m8_redis, timeout=1) is True
    assert _job_row(job_id).status == GenerationJobStatus.SUCCEEDED

    async def _progress(session):
        return await _call(session, "get_progress", {"job_id": job_id})

    progress = _run(_session_body(_progress))["progress"]
    assert progress["status"] == "SUCCEEDED"
    assert progress["percent"] == 100.0
    # 5 template sections + 12 node-required sections.
    assert progress["total_units"] == 5 + len(LONG_SECTIONS)
    assert progress["completed_units"] == 5 + len(LONG_SECTIONS)
    assert progress["completed_document_ids"] == ["N002"]
    assert progress["unfinished_document_ids"] == []
    assert progress["current_section"] is None


# --- export guard ------------------------------------------------------------

def test_export_guard_blocks_required_unfinished_doc(client, monkeypatch):
    _headers, project, plan, docs = _setup_ready(client)
    _as_mcp_user(monkeypatch, _owner_email(project["id"]))
    job_id = _bare_job_row(project["id"], plan["id"], _owner_id(project["id"]))
    _cancelled_snapshot(job_id, finished=("N001", "N002"))

    async def _body(session):
        return await _call_err(
            session, "create_export", {"project_id": project["id"]})

    err = _run(_session_body(_body))
    assert "[conflict]" in err
    assert "cancelled" in err.lower()
    assert docs["N003"]["title"] in err


def test_export_guard_excludes_optional_unfinished_doc(client, monkeypatch):
    _headers, project, plan, docs = _setup_ready(client)
    _as_mcp_user(monkeypatch, _owner_email(project["id"]))
    job_id = _bare_job_row(project["id"], plan["id"], _owner_id(project["id"]))
    _cancelled_snapshot(job_id, finished=("N001", "N002"))
    # Make N003 optional so the guard excludes (rather than blocks).
    with TestSessionLocal() as db:
        node = db.execute(
            select(DocumentNode).where(
                DocumentNode.plan_id == uuid.UUID(plan["id"]),
                DocumentNode.node_id == "N003",
            )
        ).scalar_one()
        node.required = False
        db.commit()

    async def _body(session):
        return await _call(
            session, "create_export", {"project_id": project["id"]})

    out = _run(_session_body(_body))
    excluded = out["excluded_documents"]
    assert len(excluded) == 1
    assert excluded[0]["node_id"] == "N003"
    assert excluded[0]["reason"].startswith("cancelled_job_unfinished")
    assert out["package"]["version"] == 1


def test_export_guard_ignores_other_projects_cancelled_jobs(client, monkeypatch):
    """A cancelled job of project A never excludes documents of
    project B, even for the same node ids."""
    _headers, project, plan, docs = _setup_ready(client)
    _headers2, project2, plan2, docs2 = _setup_ready(client)
    job_id = _bare_job_row(project["id"], plan["id"], _owner_id(project["id"]))
    _cancelled_snapshot(job_id, finished=("N001", "N002"))
    # The MCP user must own project B to export it.
    _as_mcp_user(monkeypatch, _owner_email(project2["id"]))

    async def _body(session):
        # Project B's export must succeed untouched: its own nodes
        # were never part of project A's cancelled job.
        return await _call(
            session, "create_export", {"project_id": project2["id"]})

    out = _run(_session_body(_body))
    assert out["excluded_documents"] == []
    assert out["package"]["version"] == 1


# --- tracker filter semantics ------------------------------------------------

def test_filter_only_applies_when_cancelled(_m8_redis):
    job_id = str(uuid.uuid4())
    progress_tracker.start_job(job_id, document_ids=list(NODES))
    progress_tracker.report_progress(
        job_id, completed_units=1, finished_document_id="N001")
    # RUNNING: unfinished documents are not finished yet, not excluded.
    assert progress_tracker.filter_exportable_documents(
        job_id, ["N001", "N002", "N003"]) == ["N001", "N002", "N003"]
    progress_tracker.request_cancel(job_id, actor_id="user-1")
    assert progress_tracker.filter_exportable_documents(
        job_id, ["N001", "N002", "N003"]) == ["N001"]
