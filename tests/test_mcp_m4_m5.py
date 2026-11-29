"""M4 self-validation loop + M5 plan glossary, via the real MCP tools.

Covers ``run_self_validation`` and the four glossary tools in
``app/mcp/server.py`` through the real in-memory FastMCP session
(same pattern as ``tests/test_mcp_batch.py``), with fixtures built
through the REST API and crafted revisions seeded through the test
DB session (the Fase 4 technique).

M4 acceptance (roadmap): a draft with deterministic findings
converges or escalates within 3 iterations; the escalation names
the exact findings. M5 acceptance: an introduced contradiction is
caught by validation with both documents named.

The provider path of the loop is tested against a test-only stub
adapter (never app code); no live provider call is made, so the
provider path is NOT_VERIFIED (live) per the roadmap provider gate.
"""

from __future__ import annotations

import re
import uuid

import pytest
from sqlalchemy import select

from app.domain.enums import AuditEventType, DocumentStatus
from app.infra.providers.base import BaseProviderAdapter, ProviderResponse
from app.infra.providers.registry import register_adapter
from app.mcp.server import mcp
from app.models.audit import AuditEvent
from app.models.document import Document, DocumentRevision
from app.models.review import Approval
from tests.conftest import TestSessionLocal
from tests.test_mcp_batch import _as_mcp_user, _call, _call_err, _owner_email, _run, _session_body
from tests.test_phase2_plans import _add_member
from tests.test_phase3_generation import (
    _create_doc,
    _setup_approved,
)
from tests.test_phase4_validation import (
    CLEAN_BRIEF,
    _front_matter,
    _seed_revision,
    _validate,
)


def _setup_mcp(client, monkeypatch, brief_payload=None):
    headers, project, plan = _setup_approved(client, brief_payload)
    _as_mcp_user(monkeypatch, _owner_email(project["id"]))
    return headers, project, plan


def _mcp(coro_fn):
    """Run an async MCP body to completion (sync wrapper — the
    coroutine MUST be awaited, or the body never runs at all)."""
    return _run(_session_body(coro_fn))


def _blocking(run):
    return [f for f in run.get("findings", [])
            if f["status"] == "FAIL" and f["severity"] in ("CRITICAL", "MAJOR")]


def _doc_content(doc_id: str) -> str:
    with TestSessionLocal() as db:
        doc = db.get(Document, uuid.UUID(doc_id))
        rev = db.get(DocumentRevision, doc.current_revision_id)
        return rev.content


def _doc_status(doc_id: str) -> str:
    with TestSessionLocal() as db:
        doc = db.get(Document, uuid.UUID(doc_id))
        return doc.status.value


def _audit_events(doc_id: str, event_type: AuditEventType) -> list:
    with TestSessionLocal() as db:
        return list(db.execute(
            select(AuditEvent).where(
                AuditEvent.entity_id == str(doc_id),
                AuditEvent.event_type == event_type,
            )
        ).scalars().all())


def _seed_clean_doc(client, headers, plan, node_id):
    """Create + seed a minimal clean revision for a node, so a
    mandatory dependency on it resolves (VAL-DEP-RESOLVES) and the
    target document's validation is not blocked by its siblings.
    The content carries no glossary terms, labelled dates, or
    numbers, so it cannot conflict with the target document."""
    doc = _create_doc(client, headers, plan, node_id)
    _seed_revision(doc, _front_matter(doc["document_id"], doc["title"]) + (
        f"# {doc['title']}\n\n## Purpose\n\nClean purpose.\n\n"
        "## Content\n\nClean content.\n\n## Summary\n\nDone.\n"
    ))
    return doc


def _seed_siblings(client, headers, plan, *exclude_node_ids):
    for node_id in ("N001", "N002", "N003"):
        if node_id not in exclude_node_ids:
            _seed_clean_doc(client, headers, plan, node_id)


ORDERED = (
    "# User Guide\n\n## Purpose\n\nWhy this exists.\n\n"
    "## Content\n\nThe widget API.\n\n## Summary\n\nDone.\n"
)
OUT_OF_ORDER = (
    "# User Guide\n\n## Purpose\n\nWhy this exists.\n\n"
    "## Summary\n\nDone.\n\n## Content\n\nThe widget API.\n"
)
WITH_PLACEHOLDER = (
    "# User Guide\n\n## Purpose\n\nWhy this exists.\n\n"
    "## Content\n\n[NEEDS_INPUT] The endpoint list is not in the brief yet.\n\n"
    "## Summary\n\nDone.\n"
)


class FixedContentStubAdapterTestOnly(BaseProviderAdapter):
    """TEST-ONLY stub for the loop's provider path. Returns the same
    out-of-order document on every call, so the loop can never
    converge through the provider — the escalation bound is what is
    under test. Registered under ``test-only-fixed``."""

    def __init__(self):
        self.calls = 0

    @property
    def provider_name(self) -> str:
        return "test-only-fixed"

    @property
    def model_name(self) -> str:
        return "test-only-fixed-model-1"

    def generate(self, prompt: str, *, parameters: dict | None = None) -> ProviderResponse:
        self.calls += 1
        content = (
            "---\ndocument_id: DOC-002\nproject_id: test-project\ntitle: User Guide\n"
            "version: 1\nstatus: DRAFT\nlanguage: en\nformat: markdown\ntemplate_id: test-template\n"
            "schema_version: 1\ncreated_at: 2026-01-01T00:00:00Z\nupdated_at: 2026-01-01T00:00:00Z\n"
            "source_refs: []\ndepends_on: []\nprovenance: mixed\ngeneration_mode: PROVIDER_DRAFT\n---\n\n"
            + OUT_OF_ORDER
        )
        return ProviderResponse(content=content, provider_name=self.provider_name,
                                model_name=self.model_name, provider_request_id="test-fixed-req-1")


# --- M5: glossary tools -------------------------------------------------------


def test_glossary_crud_via_mcp(client, monkeypatch):
    _headers, project, plan = _setup_mcp(client, monkeypatch)

    async def body(session):
        added = await _call(session, "add_glossary_term", {
            "plan_id": plan["id"], "term": "API rate limit",
            "definition": "The maximum number of API requests per minute.",
            "canonical_value": "100 requests per minute",
        })
        term_id = added["term"]["id"]
        assert added["term"]["canonical_value"] == "100 requests per minute"
        listed = await _call(session, "list_glossary_terms", {"plan_id": plan["id"]})
        assert [t["term"] for t in listed["terms"]] == ["API rate limit"]
        err = await _call_err(session, "add_glossary_term", {
            "plan_id": plan["id"], "term": "api RATE limit",
            "definition": "A duplicate, differently cased.",
        })
        assert "already exists" in err
        updated = await _call(session, "update_glossary_term", {
            "term_id": term_id, "definition": "The maximum API requests per minute, enforced.",
        })
        assert updated["term"]["definition"].endswith("enforced.")
        assert updated["term"]["canonical_value"] == "100 requests per minute"
        removed = await _call(session, "remove_glossary_term", {"term_id": term_id})
        assert removed["removed_term_id"] == term_id
        listed = await _call(session, "list_glossary_terms", {"plan_id": plan["id"]})
        assert listed["terms"] == []
        return True

    assert _mcp(body)


def test_glossary_write_requires_editor_role(client, monkeypatch):
    headers, project, plan = _setup_mcp(client, monkeypatch)
    reviewer = _add_member(client, headers, project["id"], "REVIEWER")
    _as_mcp_user(monkeypatch, reviewer["email"])

    async def body(session):
        err = await _call_err(session, "add_glossary_term", {
            "plan_id": plan["id"], "term": "Widget", "definition": "A device.",
        })
        assert "forbidden" in err
        # Reading is still allowed for the reviewer.
        listed = await _call(session, "list_glossary_terms", {"plan_id": plan["id"]})
        assert listed["terms"] == []
        return True

    assert _mcp(body)


# --- M5: validation catches the contradiction ---------------------------------


def _seed_contradiction(client, headers, plan):
    _seed_clean_doc(client, headers, plan, "N001")
    doc_a = _create_doc(client, headers, plan, "N002")
    doc_b = _create_doc(client, headers, plan, "N003")
    _seed_revision(doc_a, _front_matter("DOC-002", "User Guide") + (
        "# User Guide\n\n## Purpose\n\nGuide purpose.\n\n"
        "## Content\n\nThe API rate limit is 100 requests per minute.\n\n"
        "## Summary\n\nDone.\n\n## Definitions\n\n- Widget: a small device that reports status.\n"
    ))
    _seed_revision(doc_b, _front_matter("DOC-003", "API Reference") + (
        "# API Reference\n\n## Purpose\n\nReference purpose.\n\n"
        "## Content\n\nThe API rate limit is 200 requests per minute.\n\n"
        "## Summary\n\nDone.\n\n## Definitions\n\n- Widget: a large machine that controls the factory.\n"
    ))
    return doc_a, doc_b


def test_m5_validation_flags_glossary_contradiction(client, monkeypatch):
    _headers, project, plan = _setup_mcp(client, monkeypatch)
    doc_a, doc_b = _seed_contradiction(client, _headers, plan)

    async def body(session):
        await _call(session, "add_glossary_term", {
            "plan_id": plan["id"], "term": "Widget",
            "definition": "a small device that reports status.",
        })
        await _call(session, "add_glossary_term", {
            "plan_id": plan["id"], "term": "API rate limit",
            "definition": "The maximum number of API requests per minute.",
            "canonical_value": "100 requests per minute",
        })
        out = await _call(session, "run_validation", {"document_id": doc_b["id"]})
        findings = out["run"]["findings"]
        term = [f for f in findings if f["rule_id"] == "VAL-TERM-CONFLICT"
                and f["status"] == "FAIL"
                and f["evidence"].get("glossary_term_id")]
        assert term, findings
        assert "plan glossary" in term[0]["message"]
        assert term[0]["evidence"]["glossary_term_id"]
        # The sibling conflict is flagged too, naming both documents.
        sibling = [f for f in findings if f["rule_id"] == "VAL-TERM-CONFLICT"
                   and f["status"] == "FAIL"
                   and f["evidence"].get("other_document") == "DOC-002"]
        assert sibling, findings
        assert "User Guide" in sibling[0]["message"]
        number = [f for f in findings if f["rule_id"] == "VAL-NUMBER-CONFLICT"
                  and f["status"] == "FAIL"]
        assert len(number) == 2, findings
        # Both documents are named: the sibling by title in the
        # message, and by id in the evidence.
        sib_num = [f for f in number if f["evidence"].get("other_document") == "DOC-002"]
        assert sib_num, findings
        assert "User Guide" in sib_num[0]["message"]
        assert sib_num[0]["evidence"]["this_value"] == "200"
        assert sib_num[0]["evidence"]["other_value"] == "100"
        # The same contradiction is also flagged against the plan glossary.
        glos_num = [f for f in number if f["evidence"].get("glossary_term_id")]
        assert glos_num, findings
        assert "plan glossary" in glos_num[0]["message"]
        return True

    assert _mcp(body)


# --- M4: convergence ------------------------------------------------------------


def test_m4_converges_on_section_order(client, monkeypatch):
    headers, project, plan = _setup_mcp(client, monkeypatch)
    _seed_siblings(client, headers, plan, "N002")
    doc = _create_doc(client, headers, plan, "N002")
    _seed_revision(doc, _front_matter("DOC-002", "User Guide") + OUT_OF_ORDER)

    async def body(session):
        out = await _call(session, "run_self_validation", {"document_id": doc["id"]})
        result = out["self_validation"]
        assert result["outcome"] == "CONVERGED", result
        assert result["escalated_findings"] == []
        assert len(result["iterations"]) == 2  # validate + 1 repair
        assert result["iterations"][0]["blocking_findings"]
        assert "VAL-SECTION-ORDER" in [
            f["rule_id"] for f in result["iterations"][0]["blocking_findings"]]
        assert result["iterations"][1]["blocking_findings"] == []
        assert result["final_revision_version"] == 2
        return True

    assert _mcp(body)
    titles = re.findall(r"^##\s+(.+?)\s*$", _doc_content(doc["id"]), flags=re.M)
    assert titles == ["Purpose", "Content", "Summary"]
    assert _doc_status(doc["id"]) == "DRAFT"
    assert _audit_events(doc["id"], AuditEventType.SELF_VALIDATION_CONVERGED)
    with TestSessionLocal() as db:
        assert db.execute(
            select(Approval).where(Approval.document_id == uuid.UUID(doc["id"]))
        ).scalars().all() == []


def test_m4_converges_on_missing_section(client, monkeypatch):
    headers, project, plan = _setup_mcp(client, monkeypatch, CLEAN_BRIEF)
    _seed_siblings(client, headers, plan, "N002")
    doc = _create_doc(client, headers, plan, "N002")
    _seed_revision(doc, _front_matter("DOC-002", "User Guide") + (
        "# User Guide\n\n## Purpose\n\nWhy this exists.\n\n"
        "## Content\n\nThe widget API.\n"
    ))

    async def body(session):
        out = await _call(session, "run_self_validation", {"document_id": doc["id"]})
        result = out["self_validation"]
        assert result["outcome"] == "CONVERGED", result
        assert result["final_revision_version"] == 2
        return True

    assert _mcp(body)
    content = _doc_content(doc["id"])
    assert "## Summary" in content
    assert "[NEEDS_INPUT]" not in content


def test_m4_converges_on_glossary_conflicts(client, monkeypatch):
    headers, project, plan = _setup_mcp(client, monkeypatch)
    doc_a, doc_b = _seed_contradiction(client, headers, plan)

    async def body(session):
        await _call(session, "add_glossary_term", {
            "plan_id": plan["id"], "term": "Widget",
            "definition": "a small device that reports status.",
        })
        await _call(session, "add_glossary_term", {
            "plan_id": plan["id"], "term": "API rate limit",
            "definition": "The maximum number of API requests per minute.",
            "canonical_value": "100 requests per minute",
        })
        out = await _call(session, "run_self_validation", {"document_id": doc_b["id"]})
        result = out["self_validation"]
        assert result["outcome"] == "CONVERGED", result
        repaired = {a["rule_id"] for it in result["iterations"] for a in it["repairs_applied"]}
        assert {"VAL-TERM-CONFLICT", "VAL-NUMBER-CONFLICT"} <= repaired
        return True

    assert _mcp(body)
    content = _doc_content(doc_b["id"])
    assert "- Widget: a small device that reports status." in content
    assert "The API rate limit is 100 requests per minute." in content
    # The sibling is untouched by the loop: still on its first revision.
    with TestSessionLocal() as db:
        sib = db.get(Document, uuid.UUID(doc_a["id"]))
        sib_rev = db.get(DocumentRevision, sib.current_revision_id)
        assert sib_rev.version == 1
    run = _validate(client, headers, doc_b["id"])
    assert _blocking(run) == []


# --- M4: escalation ---------------------------------------------------------------


def test_m4_escalates_on_placeholder(client, monkeypatch):
    headers, project, plan = _setup_mcp(client, monkeypatch)
    _seed_siblings(client, headers, plan, "N002")
    doc = _create_doc(client, headers, plan, "N002")
    _seed_revision(doc, _front_matter("DOC-002", "User Guide") + WITH_PLACEHOLDER)

    async def body(session):
        out = await _call(session, "run_self_validation", {"document_id": doc["id"]})
        result = out["self_validation"]
        assert result["outcome"] == "ESCALATED", result
        assert "no repairable" in result["escalation_reason"]
        assert len(result["iterations"]) == 1  # no repair attempted
        assert result["final_revision_version"] == 1
        escalated = result["escalated_findings"]
        assert len(escalated) == 1 and escalated[0]["rule_id"] == "VAL-PLACEHOLDER"
        return True

    assert _mcp(body)
    assert _audit_events(doc["id"], AuditEventType.SELF_VALIDATION_ESCALATED)


def test_m4_escalates_after_three_provider_attempts(client, monkeypatch):
    headers, project, plan = _setup_mcp(client, monkeypatch)
    _seed_siblings(client, headers, plan, "N002")
    doc = _create_doc(client, headers, plan, "N002")
    _seed_revision(doc, _front_matter("DOC-002", "User Guide") + OUT_OF_ORDER)
    stub = FixedContentStubAdapterTestOnly()
    register_adapter("test-only-fixed", stub)

    async def body(session):
        out = await _call(session, "run_self_validation", {
            "document_id": doc["id"], "engine": "provider",
            "provider_name": "test-only-fixed",
        })
        result = out["self_validation"]
        assert result["outcome"] == "ESCALATED", result
        assert len(result["iterations"]) == 4  # validate + 3 repairs
        assert "3 repair iteration(s)" in result["escalation_reason"]
        assert result["escalated_findings"][0]["rule_id"] == "VAL-SECTION-ORDER"
        return True

    assert _mcp(body)
    assert stub.calls == 3  # bounded: never more than 3 provider calls
    assert _doc_status(doc["id"]) == "DRAFT"


def test_m4_rejects_bad_params_and_missing_revision(client, monkeypatch):
    headers, project, plan = _setup_mcp(client, monkeypatch)
    doc = _create_doc(client, headers, plan, "N002")
    _seed_revision(doc, _front_matter("DOC-002", "User Guide") + ORDERED)

    async def body(session):
        err = await _call_err(session, "run_self_validation", {
            "document_id": doc["id"], "max_iterations": 0})
        assert "max_iterations" in err
        err = await _call_err(session, "run_self_validation", {
            "document_id": doc["id"], "max_iterations": 4})
        assert "max_iterations" in err
        err = await _call_err(session, "run_self_validation", {
            "document_id": doc["id"], "engine": "bogus"})
        assert "engine" in err
        return True

    assert _mcp(body)

    # A document with no revision cannot enter the loop.
    empty = _create_doc(client, headers, plan, "N003")

    async def body2(session):
        err = await _call_err(session, "run_self_validation", {"document_id": empty["id"]})
        assert "no revision" in err
        return True

    assert _mcp(body2)
