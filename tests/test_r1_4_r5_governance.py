"""Tests for R1.4 (sync-path redelivery) and R5 (learning & governance)."""
from __future__ import annotations

import csv
import io
import json
from datetime import datetime, timedelta, timezone

import pytest

from app.services.governance_service import (
    TemplateLifecycleRegistry,
    TemplateLifecycleState,
    analyze_findings_and_waivers,
    compute_approval_latency,
    export_audit_trail_csv,
    export_audit_trail_json,
)
from app.services.sync_redelivery import execute_sync_with_redelivery


def test_r1_4_sync_redelivery_retries_transient_error_and_succeeds():
    attempts = 0
    sleeps: list[float] = []
    retries: list[tuple[int, float]] = []

    def _flaky():
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            raise RuntimeError(f"transient failure #{attempts}")
        return {"ok": True}

    res = execute_sync_with_redelivery(
        _flaky,
        job_id="sync-job-1",
        max_attempts=3,
        backoff_seconds=(5, 15, 45),
        sleep_fn=sleeps.append,
        on_retry=lambda att, delay, _exc: retries.append((att, delay)),
    )

    assert res.status == "SUCCEEDED"
    assert res.dead_lettered is False
    assert res.attempts == 3
    assert res.result == {"ok": True}
    assert sleeps == [5.0, 15.0]
    assert retries == [(1, 5.0), (2, 15.0)]


def test_r1_4_sync_redelivery_dead_letters_after_exhaustion():
    dead_letters: list[tuple[str, int, str]] = []
    sleeps: list[float] = []

    def _always_fails():
        raise RuntimeError("provider unavailable")

    res = execute_sync_with_redelivery(
        _always_fails,
        job_id="sync-job-dead",
        max_attempts=3,
        backoff_seconds=(5, 15, 45),
        sleep_fn=sleeps.append,
        on_dead_letter=lambda jid, att, exc: dead_letters.append((jid, att, str(exc))),
    )

    assert res.status == "DEAD_LETTERED"
    assert res.dead_lettered is True
    assert res.attempts == 3
    assert "provider unavailable" in (res.last_error or "")
    assert sleeps == [5.0, 15.0]
    assert dead_letters == [("sync-job-dead", 3, "provider unavailable")]


def test_r5_1_finding_and_waiver_analytics_are_strictly_advisory():
    findings = [
        {"rule_id": "CIT-001", "section": "Evidence"},
        {"rule_id": "CIT-001", "section": "Evidence"},
        {"rule_id": "FMT-002", "section": "Summary"},
    ]
    waivers = [
        {"rule_id": "LEN-010", "section": "Appendix"},
        {"rule_id": "LEN-010", "section": "Appendix"},
    ]

    report = analyze_findings_and_waivers(findings, waivers, recurrence_threshold=2)

    assert report["advisory_only"] is True
    assert report["auto_applied"] is False
    assert report["total_findings"] == 3
    assert report["total_waivers"] == 2
    rules = {s["rule_id"] for s in report["suggestions"]}
    assert rules == {"CIT-001", "LEN-010"}
    assert all(s["advisory_only"] is True and s["auto_applied"] is False for s in report["suggestions"])


def test_r5_2_approval_latency_escalates_stuck_reviews_without_auto_approving():
    now = datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)
    reviews = [
        {
            "document_id": "doc-fast",
            "project_id": "proj-1",
            "owner_id": "owner-1",
            "submitted_at": now - timedelta(hours=10),
            "decided_at": now - timedelta(hours=2),
            "status": "APPROVED",
        },
        {
            "document_id": "doc-stuck",
            "project_id": "proj-1",
            "owner_id": "owner-1",
            "submitted_at": now - timedelta(hours=60),
            "decided_at": None,
        },
    ]

    report = compute_approval_latency(reviews, sla_hours=48.0, now=now)

    assert report["average_completed_hours"] == 8.0
    assert report["pending_count"] == 1
    assert report["escalation_count"] == 1
    esc = report["escalations"][0]
    assert esc["document_id"] == "doc-stuck"
    assert esc["escalated_to_owner_id"] == "owner-1"
    assert esc["auto_approved"] is False
    assert esc["hours_pending"] == 60.0


def test_r5_3_audit_export_json_and_csv():
    events = [
        {
            "event_id": "ev-1",
            "timestamp": "2026-11-30T00:00:00Z",
            "event_type": "DOCUMENT_REVISION_CREATED",
            "actor_id": "user-1",
            "entity_type": "document",
            "entity_id": "doc-1",
            "detail": {"version": 1},
        },
        {
            "event_id": "ev-2",
            "timestamp": "2026-11-30T01:00:00Z",
            "event_type": "JOB_DEAD_LETTERED",
            "actor_id": "worker",
            "entity_type": "generation_job",
            "entity_id": "job-9",
            "detail": {"attempts": 3},
        },
    ]

    raw_json = export_audit_trail_json("proj-audit", events)
    parsed = json.loads(raw_json)
    assert parsed["project_id"] == "proj-audit"
    assert parsed["event_count"] == 2

    raw_csv = export_audit_trail_csv(events)
    rows = list(csv.DictReader(io.StringIO(raw_csv)))
    assert len(rows) == 2
    assert rows[0]["event_id"] == "ev-1"
    assert rows[1]["event_type"] == "JOB_DEAD_LETTERED"


def test_r5_4_template_lifecycle_enforces_deprecation_and_migration_guide():
    reg = TemplateLifecycleRegistry()
    v1 = reg.register_version("prd-standard", "1.0.0")
    reg.register_version("prd-standard", "2.0.0")
    assert v1.state == TemplateLifecycleState.ACTIVE

    # Cannot retire before deprecating
    with pytest.raises(ValueError, match="DEPRECATED"):
        reg.retire_version("prd-standard", "1.0.0")

    # Cannot deprecate without migration guide
    with pytest.raises(ValueError, match="migration_guide"):
        reg.deprecate_version("prd-standard", "1.0.0", replaced_by_version="2.0.0", migration_guide="")

    dep = reg.deprecate_version(
        "prd-standard",
        "1.0.0",
        replaced_by_version="2.0.0",
        migration_guide="Add Risk Matrix section before upgrading.",
    )
    assert dep.state == TemplateLifecycleState.DEPRECATED
    guide = reg.get_migration_guide("prd-standard", "1.0.0")
    assert guide["replaced_by_version"] == "2.0.0"
    assert "Risk Matrix" in guide["migration_guide"]

    retired = reg.retire_version("prd-standard", "1.0.0")
    assert retired.state == TemplateLifecycleState.RETIRED
