"""Tests for R1.6 (worker watchdog) and R1.8 (audited project-wide bulk job operations)."""
from __future__ import annotations

import time
import types
from datetime import datetime, timedelta, timezone

import fakeredis
import pytest

from app.services import job_queue, redelivery
from app.services.bulk_job_service import BulkJobAction, execute_bulk_job_action
from app.services.watchdog_service import WatchdogLoop, run_watchdog_sweep


@pytest.fixture(autouse=True)
def _clean_redis_client():
    job_queue.clear_test_client()
    yield
    job_queue.clear_test_client()


def test_r1_6_watchdog_sweep_reconciles_stale_jobs_and_promotes_due_retries(monkeypatch):
    fake = fakeredis.FakeRedis(decode_responses=True)
    job_queue.schedule_retry(
        fake, "retry-due-1", delay_seconds=0, project_id="proj-1",
        at=datetime.now(timezone.utc) - timedelta(seconds=5),
    )

    monkeypatch.setattr(
        redelivery,
        "reconcile_stale_running",
        lambda **_kw: [
            {"job_id": "stale-1", "action": "retry"},
            {"job_id": "stale-2", "action": "dead_letter"},
        ],
    )

    report = run_watchdog_sweep(older_than_minutes=10, apply=True, client=fake)

    assert report.error is None
    assert report.reconciled_count == 2
    assert report.retried_job_ids == ("stale-1",)
    assert report.dead_lettered_job_ids == ("stale-2",)
    assert report.promoted_retries == 1
    assert report.stale_threshold_minutes == 10


def test_r1_6_watchdog_sweep_isolates_errors_without_crashing(monkeypatch):
    def _boom(**_kw):
        raise RuntimeError("db temporarily unreachable")

    monkeypatch.setattr(redelivery, "reconcile_stale_running", _boom)

    report = run_watchdog_sweep(older_than_minutes=15, apply=True)
    assert report.reconciled_count == 0
    assert report.error is not None
    assert "db temporarily unreachable" in report.error


def test_r1_6_watchdog_loop_runs_and_stops_cleanly(monkeypatch):
    monkeypatch.setattr(redelivery, "reconcile_stale_running", lambda **_kw: [])
    loop = WatchdogLoop(interval_seconds=0.02)
    loop.start()
    time.sleep(0.06)
    loop.stop(timeout=2.0)

    assert len(loop.history()) >= 1
    assert all(r.error is None for r in loop.history())


def _job(jid: str, project_id: str, status: str):
    return types.SimpleNamespace(id=jid, project_id=project_id, status=status, updated_at=None)


def test_r1_8_bulk_pause_resume_cancel_respects_invariants_and_audits():
    fake = fakeredis.FakeRedis(decode_responses=True)
    job_queue.set_test_client(fake)

    jobs = [
        _job("j-queued", "proj-1", "QUEUED"),
        _job("j-running", "proj-1", "RUNNING"),
        _job("j-failed", "proj-1", "FAILED"),
        _job("j-done", "proj-1", "SUCCEEDED"),
        _job("j-other-proj", "proj-2", "QUEUED"),
    ]
    audits: list[dict] = []

    # 1. Bulk PAUSE -> pauses QUEUED and RUNNING in proj-1; skips FAILED, SUCCEEDED; ignores proj-2
    pause_rep = execute_bulk_job_action(
        jobs,
        project_id="proj-1",
        actor_id="owner-1",
        action=BulkJobAction.PAUSE,
        reason="maintenance window",
        audit_callback=audits.append,
    )
    assert set(pause_rep.affected_job_ids) == {"j-queued", "j-running"}
    assert set(pause_rep.skipped_job_ids) == {"j-failed", "j-done"}
    assert jobs[0].status == "PAUSED"
    assert jobs[1].status == "PAUSED"
    assert jobs[2].status == "FAILED"
    assert jobs[3].status == "SUCCEEDED"
    assert jobs[4].status == "QUEUED"

    # 2. Bulk RESUME -> resumes PAUSED jobs to QUEUED & re-enqueues; NEVER auto-requeues FAILED
    resume_rep = execute_bulk_job_action(
        jobs,
        project_id="proj-1",
        actor_id="owner-1",
        action=BulkJobAction.RESUME,
        audit_callback=audits.append,
    )
    assert set(resume_rep.affected_job_ids) == {"j-queued", "j-running"}
    assert resume_rep.re_enqueued_count == 2
    assert jobs[2].status == "FAILED"

    # 3. Bulk CANCEL -> cancels active jobs in proj-1; terminal jobs untouched
    cancel_rep = execute_bulk_job_action(
        jobs,
        project_id="proj-1",
        actor_id="owner-1",
        action=BulkJobAction.CANCEL,
        reason="project aborted",
        audit_callback=audits.append,
    )
    assert set(cancel_rep.affected_job_ids) == {"j-queued", "j-running"}
    assert jobs[0].status == "CANCELLED"
    assert jobs[1].status == "CANCELLED"
    assert jobs[3].status == "SUCCEEDED"
    assert jobs[4].status == "QUEUED"

    # 4. Cancellation is final: resuming after CANCEL affects 0 jobs
    after_cancel_resume = execute_bulk_job_action(
        jobs,
        project_id="proj-1",
        actor_id="owner-1",
        action=BulkJobAction.RESUME,
        audit_callback=audits.append,
    )
    assert after_cancel_resume.affected_job_ids == ()
    assert len(audits) == 4
    assert audits[0]["event"] == "project.jobs.bulk_pause"
    assert audits[2]["event"] == "project.jobs.bulk_cancel"
