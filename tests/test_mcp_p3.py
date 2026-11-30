"""P3 timeouts + async-first single generation.

Covers, through the real MCP tools and the service layer:

- async-first ``generate_document`` (``run_async`` None/True):
  with a Redis queue the call returns the QUEUED one-node BATCH job
  immediately; the real worker completes it into a real revision.
- ``run_async=False`` without Redis: the old synchronous behaviour.
- the sync timeout guard: a provider that sleeps past
  ``mcp_sync_generation_timeout_seconds`` returns the still-RUNNING
  job (``backgrounded``) instead of blocking the caller, and the
  thread finishes it in-process (single + batch + resume paths).
- terminal push events for SINGLE jobs (``job.completed``).
- ``run_validation`` stays synchronous (returns the run, never a job).
- M4 ``BACKGROUNDED`` + re-run convergence; M7 backgrounded
  feedback application.
- REST ``POST /documents/{id}/generate`` answers 202 when backgrounded.

The provider is a test-only stub adapter that sleeps 3 s on every
call (never app code); no live provider call is made, so the
provider paths are NOT_VERIFIED (live) per the roadmap provider gate.
"""

from __future__ import annotations

import json
import re
import time
import uuid

import fakeredis
import pytest
from sqlalchemy import select

from app.core.config import settings
from app.domain.enums import AuditEventType, GenerationJobStatus
from app.infra.providers.base import BaseProviderAdapter, ProviderResponse
from app.infra.providers.registry import register_adapter
from app.mcp.subscriptions import EVENT_CHANNEL
from app.models.audit import AuditEvent
from app.models.document import Document, DocumentRevision
from app.models.job import GenerationJob
from app.services import job_queue
from app.worker import process_next
from tests.conftest import TestSessionLocal
from tests.test_mcp_batch import (
    _as_mcp_user, _call, _owner_email, _run, _session_body,
)
from tests.test_mcp_m4_m5 import (
    ORDERED, OUT_OF_ORDER, _audit_events, _doc_content, _mcp,
    _seed_siblings, _setup_mcp,
)
from tests.test_mcp_m6_m7 import (
    FeedbackStubAdapterTestOnly, _register_feedback_stub,
)
from tests.test_phase3_generation import _create_doc, _setup_approved
from tests.test_phase4_validation import _front_matter, _seed_revision
from tests.test_provider_semantic import _VALID_FINDINGS
from tests.test_worker_redelivery import _job_row, fake_redis, zero_backoff

__all__ = ["fake_redis", "zero_backoff"]

SLEEP_SECONDS = 3.0


class SleepStubAdapterTestOnly(BaseProviderAdapter):
    """TEST-ONLY stub: sleeps ``SLEEP_SECONDS`` on every call, then
    answers. A review prompt gets the canned findings JSON; any
    other prompt gets a fixed, well-formed whole document (sections
    in order, no placeholder) — enough for a repair to converge on
    re-validation. Registered under ``test-only-sleep``."""

    @property
    def provider_name(self) -> str:
        return "test-only-sleep"

    @property
    def model_name(self) -> str:
        return "test-only-sleep-model-1"

    def generate(self, prompt: str, *, parameters: dict | None = None) -> ProviderResponse:
        time.sleep(SLEEP_SECONDS)
        if "You are reviewing a document draft" in prompt:
            content = json.dumps(_VALID_FINDINGS)
        else:
            # Honour the prompt's REQUIRED_SECTIONS, exactly like
            # FeedbackStubAdapterTestOnly: the post-generation checks
            # (GEN-REQUIRED-SECTIONS) reject anything missing them.
            m_title = re.search(r"Document: (.+?) \(", prompt)
            title = m_title.group(1) if m_title else "User Guide"
            m_sections = re.search(r"REQUIRED_SECTIONS: (.+)", prompt)
            sections = (m_sections.group(1).split(" | ") if m_sections
                        else ["Purpose", "Content", "Summary"])
            m_doc = re.search(r"\((DOC-\d+)\)", prompt)
            doc_id = m_doc.group(1) if m_doc else "DOC-002"
            bodies = [f"## {s}\n\nMock provider content for {title}." for s in sections]
            content = (
                "---\n"
                f"document_id: {doc_id}\nproject_id: test-project\ntitle: {title}\nversion: 1\n"
                "status: DRAFT\nlanguage: en\nformat: markdown\ntemplate_id: test-template\n"
                "schema_version: 1\ncreated_at: 2026-01-01T00:00:00Z\nupdated_at: 2026-01-01T00:00:00Z\n"
                "source_refs: []\ndepends_on: []\nprovenance: mixed\ngeneration_mode: PROVIDER_DRAFT\n---\n\n"
                f"# {title}\n\n" + "\n\n".join(bodies) + "\n"
            )
        return ProviderResponse(
            content=content, provider_name=self.provider_name,
            model_name=self.model_name, provider_request_id="test-sleep-req-1")


def _register_sleep_stub(monkeypatch, *, as_default: bool = False):
    register_adapter("test-only-sleep", SleepStubAdapterTestOnly())
    if as_default:
        monkeypatch.setattr(settings, "ai_provider", "test-only-sleep")
    return True


def _timeout_1s(monkeypatch):
    """The guard timeout the tests race against (stub sleeps 3 s)."""
    monkeypatch.setattr(settings, "mcp_sync_generation_timeout_seconds", 1)


def _poll_job(job_id: str, *, timeout: float = 12.0) -> GenerationJob:
    deadline = time.monotonic() + timeout
    while True:
        row = _job_row(job_id)
        if row.status in (GenerationJobStatus.SUCCEEDED,
                          GenerationJobStatus.FAILED,
                          GenerationJobStatus.PAUSED,
                          GenerationJobStatus.CANCELLED):
            return row
        assert time.monotonic() < deadline, (
            f"job {job_id} still {row.status.value} after {timeout}s")
        time.sleep(0.25)


def _revision_count(doc_id: str) -> int:
    with TestSessionLocal() as db:
        return len(db.execute(
            select(DocumentRevision).where(
                DocumentRevision.document_id == uuid.UUID(doc_id))
        ).scalars().all())


# --- async-first single generation -------------------------------------------

def test_p3_async_single_queued_then_worker_completes(
    client, fake_redis, zero_backoff, monkeypatch
):
    headers, project, plan = _setup_approved(client)
    _as_mcp_user(monkeypatch, _owner_email(project["id"]))
    doc = _create_doc(client, headers, plan, "N001")

    async def body(session):
        out = await _call(session, "generate_document", {
            "document_id": doc["id"], "run_async": True})
        job = out["job"]
        assert job["status"] == "QUEUED"
        assert job["kind"] == "BATCH"  # a one-node BATCH job
        assert len(job["items"]) == 1
        assert out["revision"] is None
        assert out["background"] is False
        assert "queued" in out["note"].lower()
        return job["id"]

    job_id = _run(_session_body(body))
    row = _job_row(job_id)
    # The worker reconstructs the whole single call from parameters.
    assert row.parameters["mode"] == "CREATE"
    assert row.parameters["section"] is None
    assert row.parameters["target_revision_id"] is None
    assert row.parameters["provider_feedback"] is None
    assert process_next(fake_redis, timeout=1) is True
    assert _job_row(job_id).status == GenerationJobStatus.SUCCEEDED
    assert _revision_count(doc["id"]) == 1


def test_p3_run_async_false_stays_synchronous_without_redis(
    client, monkeypatch
):
    # No fake_redis fixture: no queue at all. run_async=False must
    # still produce the revision in the same call (old behaviour).
    headers, project, plan = _setup_approved(client)
    _as_mcp_user(monkeypatch, _owner_email(project["id"]))
    doc = _create_doc(client, headers, plan, "N001")

    async def body(session):
        out = await _call(session, "generate_document", {
            "document_id": doc["id"], "run_async": False})
        assert out["revision"] is not None
        assert out["job"]["status"] == "SUCCEEDED"
        return True

    assert _run(_session_body(body))


# --- sync timeout guard --------------------------------------------------------

def test_p3_guard_backgrounds_slow_provider_single(client, monkeypatch):
    _register_sleep_stub(monkeypatch)
    _timeout_1s(monkeypatch)
    headers, project, plan = _setup_approved(client)
    _as_mcp_user(monkeypatch, _owner_email(project["id"]))
    doc = _create_doc(client, headers, plan, "N001")

    started = time.monotonic()

    async def body(session):
        out = await _call(session, "generate_document", {
            "document_id": doc["id"], "engine": "provider",
            "provider_name": "test-only-sleep", "run_async": False})
        assert out["revision"] is None
        assert out["job"]["status"] == "RUNNING"
        assert out["background"] is True
        assert "timeout" in out["note"].lower()
        return out["job"]["id"]

    job_id = _run(_session_body(body))
    # The call returned after ~1 s, not after the provider's 3 s.
    assert time.monotonic() - started < SLEEP_SECONDS
    assert _job_row(job_id).parameters.get("backgrounded") is True
    # The thread finishes the job in-process: poll to SUCCEEDED.
    assert _poll_job(job_id).status == GenerationJobStatus.SUCCEEDED
    assert _revision_count(doc["id"]) == 1


def test_p3_guard_fallback_backgrounds_slow_batch(client, monkeypatch):
    _register_sleep_stub(monkeypatch)
    _timeout_1s(monkeypatch)
    headers, project, plan = _setup_approved(client)
    _as_mcp_user(monkeypatch, _owner_email(project["id"]))
    doc = _create_doc(client, headers, plan, "N001")

    async def body(session):
        out = await _call(session, "generate_batch", {
            "plan_id": plan["id"], "node_ids": ["N001"],
            "engine": "provider", "provider_name": "test-only-sleep"})
        assert out["job"]["status"] == "RUNNING"
        assert out["background"] is True
        return out["job"]["id"]

    job_id = _run(_session_body(body))
    assert _poll_job(job_id).status == GenerationJobStatus.SUCCEEDED
    assert _revision_count(doc["id"]) == 1


# --- terminal event for SINGLE jobs ------------------------------------------

def test_p3_single_job_publishes_terminal_event(client, fake_redis, monkeypatch):
    headers, project, plan = _setup_approved(client)
    _as_mcp_user(monkeypatch, _owner_email(project["id"]))
    doc = _create_doc(client, headers, plan, "N001")
    pubsub = fake_redis.pubsub()
    pubsub.subscribe(EVENT_CHANNEL)

    async def body(session):
        out = await _call(session, "generate_document", {
            "document_id": doc["id"], "run_async": False})
        assert out["job"]["status"] == "SUCCEEDED"
        return out["job"]["id"]

    job_id = _run(_session_body(body))
    deadline = time.monotonic() + 5
    seen = None
    while time.monotonic() < deadline:
        msg = pubsub.get_message(timeout=1)
        if msg and msg.get("type") == "message":
            seen = json.loads(msg["data"])
            if seen.get("job_id") == job_id:
                break
    assert seen is not None, "no terminal event arrived for the single job"
    assert seen["event"] == "job.completed"
    assert seen["status"] == "SUCCEEDED"


# --- run_validation stays synchronous -----------------------------------------

def test_p3_run_validation_stays_synchronous(client, monkeypatch):
    _register_sleep_stub(monkeypatch, as_default=True)
    headers, project, plan = _setup_approved(client)
    _as_mcp_user(monkeypatch, _owner_email(project["id"]))
    doc = _create_doc(client, headers, plan, "N002")
    _seed_revision(doc, _front_matter(doc["document_id"], doc["title"]) + ORDERED)

    started = time.monotonic()

    async def body(session):
        out = await _call(session, "run_validation", {
            "document_id": doc["id"], "semantic_mode": "provider"})
        # The run itself — not a job, not a background flag.
        assert "run" in out and "job" not in out and "background" not in out
        assert out["run"]["findings"], out["run"]
        return True

    assert _run(_session_body(body))
    # It waited out the provider call (3 s) instead of returning early.
    assert time.monotonic() - started >= SLEEP_SECONDS - 0.5


# --- M4 BACKGROUNDED, then re-run converges -----------------------------------

def test_p3_m4_backgrounded_then_rerun_converges(client, monkeypatch):
    _register_sleep_stub(monkeypatch, as_default=True)
    _timeout_1s(monkeypatch)
    headers, project, plan = _setup_mcp(client, monkeypatch)
    _seed_siblings(client, headers, plan, "N002")
    doc = _create_doc(client, headers, plan, "N002")
    _seed_revision(doc, _front_matter("DOC-002", "User Guide") + OUT_OF_ORDER)

    async def body(session):
        out = await _call(session, "run_self_validation", {
            "document_id": doc["id"], "engine": "provider"})
        result = out["self_validation"]
        assert result["outcome"] == "BACKGROUNDED", result
        assert result["job_id"], result
        # No repair revision was created yet.
        assert result["final_revision_version"] == 1
        return result["job_id"]

    job_id = _mcp(body)
    # BACKGROUNDED is neither convergence nor escalation: no
    # loop-outcome audit event exists for it.
    assert _audit_events(doc["id"], AuditEventType.SELF_VALIDATION_CONVERGED) == []
    assert _audit_events(doc["id"], AuditEventType.SELF_VALIDATION_ESCALATED) == []
    # The background job finishes the repair in-process.
    assert _poll_job(job_id).status == GenerationJobStatus.SUCCEEDED

    async def rerun(session):
        out = await _call(session, "run_self_validation", {
            "document_id": doc["id"], "engine": "provider"})
        result = out["self_validation"]
        assert result["outcome"] == "CONVERGED", result
        assert result["final_revision_version"] == 2
        return True

    assert _mcp(rerun)
    assert "## Summary" in _doc_content(doc["id"])


# --- M7 backgrounded ----------------------------------------------------------

def test_p3_m7_backgrounded_when_revision_times_out(client, monkeypatch):
    _register_sleep_stub(monkeypatch)
    _register_feedback_stub(monkeypatch, FeedbackStubAdapterTestOnly())
    _timeout_1s(monkeypatch)
    headers, project, plan = _setup_mcp(client, monkeypatch)
    doc = _create_doc(client, headers, plan, "N002")
    _seed_revision(doc, _front_matter(doc["document_id"], doc["title"]) + ORDERED)

    async def body(session):
        out = await _call(session, "revise_with_provider_feedback", {
            "document_id": doc["id"], "engine": "provider",
            "provider_name": "test-only-sleep"})
        result = out["provider_feedback"]
        assert result["feedback_applied"] is False
        assert result["background"] is True
        assert result["job_id"], result
        return result["job_id"]

    job_id = _mcp(body)
    assert _poll_job(job_id).status == GenerationJobStatus.SUCCEEDED
    # The backgrounded revision landed afterwards.
    assert _revision_count(doc["id"]) == 2
    with TestSessionLocal() as db:
        doc_row = db.get(Document, uuid.UUID(doc["id"]))
        rev = db.get(DocumentRevision, doc_row.current_revision_id)
        assert (rev.provenance or {}).get("provider_feedback")


# --- REST 202 ------------------------------------------------------------------

def test_p3_rest_generate_returns_202_when_backgrounded(client, monkeypatch):
    _register_sleep_stub(monkeypatch)
    _timeout_1s(monkeypatch)
    headers, project, plan = _setup_approved(client)
    doc = _create_doc(client, headers, plan, "N001")

    resp = client.post(
        f"/api/v1/documents/{doc['id']}/generate",
        json={"engine": "PROVIDER", "provider_name": "test-only-sleep"},
        headers=headers)
    assert resp.status_code == 202, resp.text
    body = resp.json()
    assert body["background"] is True
    job_id = body["job"]["id"]
    assert body["job"]["status"] == "RUNNING"
    assert _poll_job(job_id).status == GenerationJobStatus.SUCCEEDED
    resp = client.get(f"/api/v1/jobs/{job_id}", headers=headers)
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "SUCCEEDED"
    assert _revision_count(doc["id"]) == 1
