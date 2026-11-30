"""Tests for M8 (progress + cancellation)."""
from __future__ import annotations

import fakeredis
import pytest

from app.mcp.progress import (
    clear_test_client,
    progress_tracker,
    set_test_client,
)
@pytest.fixture(autouse=True)
def _clean_progress_state():
    progress_tracker.reset()
    clear_test_client()
    yield
    progress_tracker.reset()
    clear_test_client()


def test_m8_mid_batch_cancel_marks_cancelled_and_excludes_unfinished_from_export():
    fake = fakeredis.FakeRedis(decode_responses=True)
    set_test_client(fake)

    job_id = "job-m8-001"
    progress_tracker.start_job(job_id, document_ids=["doc-1", "doc-2", "doc-3"])

    # Finish doc-1 as DRAFT, start doc-2
    snap1 = progress_tracker.report_progress(
        job_id,
        completed_units=1,
        current_document_id="doc-2",
        current_section="Section 1",
        finished_document_id="doc-1",
        finished_revision_id="rev-1",
    )
    assert snap1.status == "RUNNING"
    assert snap1.completed_document_ids == ("doc-1",)
    assert snap1.unfinished_document_ids == ("doc-2", "doc-3")

    # Cancel mid-batch
    cancelled = progress_tracker.request_cancel(
        job_id, actor_id="user-1", reason="operator stopped batch"
    )
    assert cancelled.status == "CANCELLED"
    assert cancelled.cancelled is True
    assert progress_tracker.is_cancelled(job_id) is True
    assert fake.get(f"gde:mcp:cancel:{job_id}") == "operator stopped batch"

    # Finished revision stays tracked; unfinished documents are excluded from any export
    assert cancelled.completed_revision_ids == ("rev-1",)
    assert cancelled.unfinished_document_ids == ("doc-2", "doc-3")
    exportable = progress_tracker.filter_exportable_documents(
        job_id, ["doc-1", "doc-2", "doc-3"]
    )
    assert exportable == ["doc-1"]
    assert "doc-2" not in exportable
    assert "doc-3" not in exportable


def test_m8_cancelled_job_cannot_be_overwritten_by_late_progress():
    job_id = "job-m8-late"
    progress_tracker.start_job(job_id, document_ids=["doc-a", "doc-b"])
    progress_tracker.request_cancel(job_id, actor_id="user-1")

    after = progress_tracker.report_progress(
        job_id,
        completed_units=2,
        finished_document_id="doc-a",
        finished_revision_id="rev-a",
    )
    assert after.status == "CANCELLED"
    assert after.cancelled is True


def test_m8_section_level_progress_tracking():
    job_id = "job-m8-sections"
    progress_tracker.start_job(job_id, document_ids=["doc-long"], total_units=4)

    s1 = progress_tracker.report_progress(
        job_id, completed_units=1, current_document_id="doc-long", current_section="Intro"
    )
    s2 = progress_tracker.report_progress(
        job_id, completed_units=2, current_document_id="doc-long", current_section="Body"
    )
    assert s1.percent == 25.0
    assert s2.percent == 50.0
    assert s2.current_section == "Body"
