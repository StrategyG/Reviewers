"""M6 style & template controls + M7 provider drafting feedback,
via the real MCP tools.

Covers the ``style`` parameter on ``generate_document`` /
``revise_document`` / ``generate_batch`` / ``generate_long_document``
and the new ``revise_with_provider_feedback`` tool in
``app/mcp/server.py`` through the real in-memory FastMCP session
(same pattern as ``tests/test_mcp_batch.py``).

M6 acceptance (roadmap): the same plan with different style
parameters produces visibly different drafts; the template engine
stays deterministic for fixed parameters. M7 acceptance: a provider
finding appears in the next revision's provenance. The provider is
a test-only stub adapter (never app code); no live provider call is
made, so the provider paths are NOT_VERIFIED (live) per the roadmap
provider gate.
"""

from __future__ import annotations

import json
import re
import uuid

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.infra.providers.base import BaseProviderAdapter, ProviderResponse
from app.infra.providers.registry import register_adapter
from app.models.document import Document, DocumentRevision
from app.models.validation import ValidationRun
from tests.conftest import TestSessionLocal
from tests.test_mcp_batch import _as_mcp_user, _call, _call_err, _owner_email, _run, _session_body
from tests.test_mcp_long_document import _revision_provenance
from tests.test_phase2_plans import _add_member
from tests.test_phase3_generation import (
    _create_doc,
    _setup_approved,
    _upload_source,
)
from tests.test_phase4_validation import _validate
from tests.test_provider_semantic import _VALID_FINDINGS


def _setup_mcp(client, monkeypatch):
    headers, project, plan = _setup_approved(client)
    _as_mcp_user(monkeypatch, _owner_email(project["id"]))
    return headers, project, plan


def _mcp(coro_fn):
    """Run an async MCP body to completion (sync wrapper — the
    coroutine MUST be awaited, or the body never runs at all)."""
    return _run(_session_body(coro_fn))


def _revision_body(doc_id: str) -> str:
    with TestSessionLocal() as db:
        doc = db.get(Document, uuid.UUID(doc_id))
        rev = db.get(DocumentRevision, doc.current_revision_id)
        return rev.content or ""


def _revision_count(doc_id: str) -> int:
    with TestSessionLocal() as db:
        return len(db.execute(
            select(DocumentRevision).where(
                DocumentRevision.document_id == uuid.UUID(doc_id))
        ).scalars().all())


class FeedbackStubAdapterTestOnly(BaseProviderAdapter):
    """TEST-ONLY stub serving both M7 roles from one adapter: a
    review prompt (``You are reviewing a document draft``) gets the
    canned findings JSON; a generation prompt gets a clean whole
    document honouring REQUIRED_SECTIONS. Every call is recorded,
    so tests can prove the style rule and the feedback instruction
    actually reached the prompt."""

    def __init__(self, findings=None):
        self.findings = findings
        self.calls: list[dict] = []

    @property
    def provider_name(self) -> str:
        return "test-only-feedback"

    @property
    def model_name(self) -> str:
        return "test-only-feedback-model-1"

    def generate(self, prompt: str, *, parameters: dict | None = None) -> ProviderResponse:
        self.calls.append({"prompt": prompt, "parameters": parameters})
        if "You are reviewing a document draft" in prompt:
            payload = self.findings if self.findings is not None else _VALID_FINDINGS
            return ProviderResponse(
                content=json.dumps(payload), provider_name=self.provider_name,
                model_name=self.model_name, provider_request_id="test-feedback-req-1")
        title = re.search(r"Document: (.+?) \(", prompt).group(1)
        sections = re.search(r"REQUIRED_SECTIONS: (.+)", prompt).group(1).split(" | ")
        doc_id = re.search(r"\((DOC-\d+)\)", prompt).group(1)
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
            model_name=self.model_name, provider_request_id="test-feedback-req-1")


def _register_feedback_stub(monkeypatch, adapter):
    register_adapter("test-only-feedback", adapter)
    monkeypatch.setattr(settings, "ai_provider", "test-only-feedback")
    return adapter


# --- M6: tones -----------------------------------------------------------------


def test_m6_tones_produce_visibly_different_drafts(client, monkeypatch):
    _headers, _project, plan = _setup_mcp(client, monkeypatch)
    docs = {nid: _create_doc(client, _headers, plan, nid)
            for nid in ("N001", "N002", "N003")}

    async def body(session):
        await _call(session, "generate_document", {
            "document_id": docs["N001"]["id"],
            "style": {"tone": "formal"}})
        await _call(session, "generate_document", {
            "document_id": docs["N002"]["id"],
            "style": {"tone": "plain"}})
        await _call(session, "generate_document", {
            "document_id": docs["N003"]["id"],
            "style": {"tone": "concise"}})
        # No style at all == the formal default: a second revision of
        # N001 must render byte-identically (modulo front matter).
        await _call(session, "generate_document", {
            "document_id": docs["N001"]["id"]})
        return True

    assert _mcp(body)
    formal = _revision_body(docs["N001"]["id"])
    # v2 (no style) is current; v1 (explicit formal) is the previous
    # revision — compare their bodies after stripping front matter
    # and the per-job id in the Provenance section.
    with TestSessionLocal() as db:
        revs = db.execute(
            select(DocumentRevision).where(
                DocumentRevision.document_id == uuid.UUID(docs["N001"]["id"]))
            .order_by(DocumentRevision.version)
        ).scalars().all()
        from app.services import local_draft
        bodies = [
            re.sub(r"Generation job: [0-9a-f-]+", "Generation job: X",
                   local_draft.split_front_matter(r.content or "")[1])
            for r in revs
        ]
    assert bodies[0] == bodies[1]
    assert "Purpose of this document:" in formal
    assert "What this document is for:" in _revision_body(docs["N002"]["id"])
    concise = _revision_body(docs["N003"]["id"])
    assert "[USER_REQUIREMENT] Purpose:" in concise
    assert "Purpose of this document:" not in concise


def test_m6_heading_depth_groups_and_validates(client, monkeypatch):
    headers, project, plan = _setup_mcp(client, monkeypatch)
    _upload_source(client, headers, project["id"],
                   "The widget status endpoint returns the current state.")
    doc = _create_doc(client, headers, plan, "N002")

    async def body(session):
        await _call(session, "generate_document", {
            "document_id": doc["id"], "style": {"heading_depth": 2}})
        return True

    assert _mcp(body)
    content = _revision_body(doc["id"])
    assert "### Requirements" in content
    assert "### Sources" in content
    assert "## Overview" in content  # section titles stay ##
    # The grouped draft still validates: ### sub-headings are not
    # sections, so the required-section checks still see ## titles.
    run = _validate(client, headers, doc["id"])
    with TestSessionLocal() as db:
        from app.domain.enums import ValidationStatus
        from app.models.validation import ValidationFinding
        bad = db.execute(
            select(ValidationFinding).where(
                ValidationFinding.run_id == uuid.UUID(run["id"]),
                ValidationFinding.rule_id == "VAL-REQUIRED-SECTIONS",
                ValidationFinding.status == ValidationStatus.FAIL,
            )
        ).scalars().all()
        assert bad == []
    # Depth 3 adds a #### heading per source fact.
    doc3 = _create_doc(client, headers, plan, "N003")

    async def body3(session):
        await _call(session, "generate_document", {
            "document_id": doc3["id"], "style": {"heading_depth": 3}})
        return True

    assert _mcp(body3)
    assert "#### Source: Acme Notes" in _revision_body(doc3["id"])


def test_m6_style_recorded_in_provenance(client, monkeypatch):
    _headers, _project, plan = _setup_mcp(client, monkeypatch)
    doc = _create_doc(client, _headers, plan, "N001")

    async def body(session):
        await _call(session, "generate_document", {
            "document_id": doc["id"],
            "style": {"tone": "plain", "heading_depth": 2}})
        return True

    assert _mcp(body)
    prov = _revision_provenance(doc["id"])
    assert prov["style"] == {"tone": "plain", "heading_depth": 2}
    assert prov["provider_feedback"] == []


def test_m6_invalid_style_rejected(client, monkeypatch):
    _headers, _project, plan = _setup_mcp(client, monkeypatch)
    doc = _create_doc(client, _headers, plan, "N001")

    async def body(session):
        for bad in ({"tone": "flowery"}, {"heading_depth": 0},
                    {"heading_depth": 4}, {"unknown": 1}):
            err = await _call_err(session, "generate_document", {
                "document_id": doc["id"], "style": bad})
            assert "validation_error" in err, err
        return True

    assert _mcp(body)
    assert _revision_count(doc["id"]) == 0  # no revision was created


def test_m6_style_and_instruction_reach_provider_prompt(client, monkeypatch):
    _headers, _project, plan = _setup_mcp(client, monkeypatch)
    adapter = _register_feedback_stub(monkeypatch, FeedbackStubAdapterTestOnly())
    doc = _create_doc(client, _headers, plan, "N001")

    async def body(session):
        await _call(session, "generate_document", {
            "document_id": doc["id"], "engine": "provider",
            "provider_name": "test-only-feedback",
            "instruction": "Please emphasise safety.",
            "style": {"tone": "plain", "heading_depth": 2}})
        return True

    assert _mcp(body)
    assert len(adapter.calls) == 1
    prompt = adapter.calls[0]["prompt"]
    assert "Style rule (M6): tone 'plain', heading depth 2." in prompt
    assert "Additional instruction: Please emphasise safety." in prompt


def test_m6_batch_and_long_document_keep_style(client, monkeypatch):
    _headers, _project, plan = _setup_mcp(client, monkeypatch)

    async def body(session):
        # Long document FIRST: its section runner reconciles against
        # the current revision, so a batch-created revision would
        # leave it nothing to generate.
        long_job = await _call(session, "generate_long_document", {
            "plan_id": plan["id"], "node_id": "N002",
            "style": {"heading_depth": 2}})
        assert long_job["job"]["status"] == "SUCCEEDED"
        job = await _call(session, "generate_batch", {
            "plan_id": plan["id"], "node_ids": ["N001", "N003"],
            "style": {"tone": "plain"}})
        assert job["job"]["status"] == "SUCCEEDED"
        assert job["job"]["parameters"]["style"] == {"tone": "plain"}
        return True

    assert _mcp(body)
    with TestSessionLocal() as db:
        docs = db.execute(
            select(Document).where(
                Document.plan_id == uuid.UUID(plan["id"]))
        ).scalars().all()
        for doc in docs:
            rev = db.get(DocumentRevision, doc.current_revision_id)
            assert rev is not None
    # The batch wrote plain labels; the long document grouped sections.
    n001 = next(d for d in docs if d.node_id == "N001")
    assert "What this document is for:" in _revision_body(str(n001.id))
    n002 = next(d for d in docs if d.node_id == "N002")
    assert "### Requirements" in _revision_body(str(n002.id))


def test_m6_revise_keeps_style_when_omitted(client, monkeypatch):
    _headers, _project, plan = _setup_mcp(client, monkeypatch)
    doc = _create_doc(client, _headers, plan, "N002")

    async def body(session):
        await _call(session, "generate_document", {
            "document_id": doc["id"], "style": {"tone": "plain"}})
        # No style on the revise: the new revision keeps plain.
        await _call(session, "revise_document", {
            "document_id": doc["id"],
            "instruction": "Revise the Purpose section for clarity."})
        # An explicit style overrides it.
        await _call(session, "revise_document", {
            "document_id": doc["id"],
            "instruction": "Revise the Purpose section again.",
            "style": {"tone": "formal"}})
        return True

    assert _mcp(body)
    with TestSessionLocal() as db:
        revs = db.execute(
            select(DocumentRevision).where(
                DocumentRevision.document_id == uuid.UUID(doc["id"]))
            .order_by(DocumentRevision.version)
        ).scalars().all()
        assert len(revs) == 3
        assert revs[1].provenance["style"] == {"tone": "plain", "heading_depth": 1}
        assert revs[2].provenance["style"] == {"tone": "formal", "heading_depth": 1}
    assert "Purpose of this document:" in _revision_body(doc["id"])


# --- M7: provider drafting feedback ---------------------------------------------


def test_m7_feedback_revises_document(client, monkeypatch):
    headers, _project, plan = _setup_mcp(client, monkeypatch)
    _register_feedback_stub(monkeypatch, FeedbackStubAdapterTestOnly())
    doc = _create_doc(client, headers, plan, "N002")

    async def body(session):
        await _call(session, "generate_document", {"document_id": doc["id"]})
        out = await _call(session, "revise_with_provider_feedback", {
            "document_id": doc["id"]})
        return out

    out = _mcp(body)["provider_feedback"]
    assert out["feedback_applied"] is True
    assert out["revision_version"] == 2
    rule_ids = [f["rule_id"] for f in out["findings"]]
    assert rule_ids == ["E-PROVIDER-UNCLEAR", "E-PROVIDER-MISSING"]
    # Advisory only: the findings keep NOT_VERIFIED in the outcome.
    assert {f["status"] for f in out["findings"]} == {"NOT_VERIFIED"}
    # Acceptance: a provider finding appears in the next revision's provenance.
    prov = _revision_provenance(doc["id"])
    assert [f["rule_id"] for f in prov["provider_feedback"]] == rule_ids
    # The review run itself is persisted, provider-mode.
    with TestSessionLocal() as db:
        run = db.get(ValidationRun, uuid.UUID(out["validation_run_id"]))
        assert run.semantic_mode == "provider"
    # The new revision is DRAFT — never approved by the loop.
    with TestSessionLocal() as db:
        doc_row = db.get(Document, uuid.UUID(doc["id"]))
        assert doc_row.status.value == "DRAFT"


def test_m7_provider_engine_feeds_findings_into_prompt(client, monkeypatch):
    headers, _project, plan = _setup_mcp(client, monkeypatch)
    adapter = _register_feedback_stub(monkeypatch, FeedbackStubAdapterTestOnly())
    doc = _create_doc(client, headers, plan, "N002")

    async def body(session):
        await _call(session, "generate_document", {"document_id": doc["id"]})
        out = await _call(session, "revise_with_provider_feedback", {
            "document_id": doc["id"], "engine": "provider",
            "provider_name": "test-only-feedback"})
        return out

    out = _mcp(body)["provider_feedback"]
    assert out["feedback_applied"] is True
    # The generation call (not the review call) carried the findings
    # as its instruction — the M4 provider-path prompt gap, fixed.
    gen_prompts = [c["prompt"] for c in adapter.calls
                   if "You are reviewing a document draft" not in c["prompt"]]
    assert len(gen_prompts) == 1
    assert "E-PROVIDER-UNCLEAR" in gen_prompts[0]
    assert "Additional instruction: Provider semantic review" in gen_prompts[0]
    assert [f["rule_id"] for f in _revision_provenance(doc["id"])["provider_feedback"]] == [
        "E-PROVIDER-UNCLEAR", "E-PROVIDER-MISSING"]


def test_m7_no_findings_creates_no_revision(client, monkeypatch):
    headers, _project, plan = _setup_mcp(client, monkeypatch)
    _register_feedback_stub(
        monkeypatch, FeedbackStubAdapterTestOnly(findings={"findings": []}))
    doc = _create_doc(client, headers, plan, "N002")

    async def body(session):
        await _call(session, "generate_document", {"document_id": doc["id"]})
        out = await _call(session, "revise_with_provider_feedback", {
            "document_id": doc["id"]})
        return out

    out = _mcp(body)["provider_feedback"]
    assert out["feedback_applied"] is False
    assert out["findings"] == []
    assert "no findings" in out["reason"]
    assert _revision_count(doc["id"]) == 1


def test_m7_no_provider_configured(client, monkeypatch):
    _headers, _project, plan = _setup_mcp(client, monkeypatch)
    doc = _create_doc(client, _headers, plan, "N002")

    async def body(session):
        await _call(session, "generate_document", {"document_id": doc["id"]})
        err = await _call_err(session, "revise_with_provider_feedback", {
            "document_id": doc["id"]})
        assert "provider_not_configured" in err
        return True

    assert _mcp(body)
    assert _revision_count(doc["id"]) == 1


def test_m7_write_requires_editor_role(client, monkeypatch):
    headers, project, plan = _setup_mcp(client, monkeypatch)
    reviewer = _add_member(client, headers, project["id"], "REVIEWER")
    _as_mcp_user(monkeypatch, reviewer["email"])
    doc = _create_doc(client, headers, plan, "N002")

    async def body(session):
        err = await _call_err(session, "revise_with_provider_feedback", {
            "document_id": doc["id"]})
        assert "forbidden" in err
        return True

    assert _mcp(body)
