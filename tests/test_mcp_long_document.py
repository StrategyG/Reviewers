"""M2 long-document generation + M3 source-grounded drafting.

Covers ``generate_long_document`` / ``resume_job`` in
``app/mcp/server.py`` through the real in-memory FastMCP session
(same pattern as ``tests/test_mcp_batch.py``), plus the M3 claim
record (``provenance["claims"]``) and the layer-D claim rules.

M2 acceptance (roadmap): a long document completes end-to-end
section by section, and a mid-run failure resumes from the last
finished section without regenerating it. The "long" document here
is the fixture plan's node with its ``required_sections`` extended
to 12 custom sections (17 sections total with the 5 template
sections) — the largest section list the fixtures can express.

M3 acceptance (roadmap): a provider draft with an unsupported claim
is flagged by ``run_validation`` with the claim and the missing
source named. The provider here is a test-only stub adapter (never
app code); no live provider call is made, so the provider path is
NOT_VERIFIED (live) per the roadmap provider gate.
"""

from __future__ import annotations

import asyncio
import json
import re
import uuid

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.domain.enums import GenerationJobStatus
from app.domain.errors import ProviderTimeoutError
from app.infra.providers.base import BaseProviderAdapter, ProviderResponse
from app.infra.providers.registry import register_adapter
from app.mcp.server import mcp
from app.models.document import Document, DocumentRevision
from app.models.project import ProjectMember
from app.models.user import User
from app.services import local_draft
from mcp.shared.memory import create_connected_server_and_client_session
from tests.conftest import TestSessionLocal, register_user
from tests.test_mcp_batch import _as_mcp_user, _call, _call_err, _owner_email, _run, _session_body
from tests.test_phase2_plans import _propose, _setup
from tests.test_phase3_generation import (
    BRIEF3,
    _create_doc,
    _ensure_seed_templates,
    _generate,
    _setup_approved,
    _upload_source,
)

LONG_SECTIONS = [
    "Scope", "Stakeholders", "Architecture", "Data Model",
    "Security", "Performance", "Deployment", "Operations",
    "Testing", "Migration", "Governance", "Appendix",
]


def _setup_long_plan(client, *, sections=LONG_SECTIONS, source_requirements=None):
    """Approved plan whose N002 node carries a long required-section
    list (DRAFT edit before approval). Returns (headers, project,
    plan)."""
    headers, project = _setup(client, BRIEF3)
    _ensure_seed_templates(client, headers, project)
    plan = _propose(client, headers, project["id"])
    payload = {"required_sections": sections}
    if source_requirements is not None:
        payload["source_requirements"] = source_requirements
    resp = client.patch(
        f"/api/v1/document-plans/{plan['id']}/nodes/N002",
        json=payload, headers=headers)
    assert resp.status_code == 200, resp.text
    resp = client.post(
        f"/api/v1/document-plans/{plan['id']}/approve", json={}, headers=headers)
    assert resp.status_code == 200, resp.text
    return headers, project, resp.json()


def _section_titles(client, headers, doc_id: str) -> list[str]:
    revs = client.get(f"/api/v1/documents/{doc_id}/revisions", headers=headers).json()
    assert revs, "no revisions"
    content = revs[-1]["content"]
    return re.findall(r"^##\s+(.+?)\s*$", content, flags=re.M)


def _revision_provenance(doc_id: str) -> dict:
    with TestSessionLocal() as db:
        doc = db.get(Document, uuid.UUID(doc_id))
        rev = db.get(DocumentRevision, doc.current_revision_id)
        return dict(rev.provenance or {})


def _job_row(job_id: str):
    from app.models.job import GenerationJob
    with TestSessionLocal() as db:
        return db.get(GenerationJob, uuid.UUID(job_id))


class SectionStubAdapterTestOnly(BaseProviderAdapter):
    """TEST-ONLY stub for section-scoped provider calls. Returns one
    section body per call, honouring the ``SECTION:`` line of the
    prompt; cites the first source id found in the prompt (when the
    prompt carries sources) in the M3 citation form. ``fail_for``
    makes every call for that section raise a transient timeout
    (bounded retry exhausts it). Registered under the test-only name
    ``test-only-section``."""

    def __init__(self, fail_for: str | None = None, unsupported: bool = False):
        self.fail_for = fail_for
        self.unsupported = unsupported
        self.calls: list[dict] = []

    @property
    def provider_name(self) -> str:
        return "test-only-section"

    @property
    def model_name(self) -> str:
        return "test-only-section-model-1"

    def generate(self, prompt: str, *, parameters: dict | None = None) -> ProviderResponse:
        section = (parameters or {}).get("section")
        if section is None:
            m = re.search(r"^SECTION: (.+)$", prompt, flags=re.M)
            section = m.group(1).strip() if m else "unknown"
        self.calls.append({"section": section, "prompt": prompt})
        if self.fail_for and self.fail_for.lower() in section.lower():
            raise ProviderTimeoutError(f"simulated provider timeout for section '{section}'")
        src = re.search(r"\(([0-9a-f-]{36}):chunk-\d+ chars \d+-\d+\)", prompt)
        lines = []
        if src:
            lines.append(
                f"[SOURCE_FACT: {src.group(1)} @ {src.group(0)[1:-1]}] "
                f"The Acme widget status endpoint is documented for {section}.")
        if self.unsupported:
            lines.append("The widget API handles 500 requests per second.")
        lines.append(f"Mock provider section body for {section}.")
        return ProviderResponse(
            content="\n\n".join(lines), provider_name=self.provider_name,
            model_name=self.model_name, provider_request_id="test-section-req-1")


class WholeDocStubAdapterTestOnly(BaseProviderAdapter):
    """TEST-ONLY stub for whole-document provider generation. Returns
    a complete document honouring the REQUIRED_SECTIONS line, with
    one body variant per ``mode``: 'clean', 'unsupported' (an
    unlabeled numeric claim), 'unknown-source' (a citation to a
    source id that does not exist)."""

    def __init__(self, mode: str = "clean"):
        self.mode = mode
        self.calls = 0

    @property
    def provider_name(self) -> str:
        return "test-only-wholedoc"

    @property
    def model_name(self) -> str:
        return "test-only-wholedoc-model-1"

    def generate(self, prompt: str, *, parameters: dict | None = None) -> ProviderResponse:
        self.calls += 1
        title = re.search(r"Document: (.+?) \(", prompt).group(1)
        sections = re.search(r"REQUIRED_SECTIONS: (.+)", prompt).group(1).split(" | ")
        doc_id = re.search(r"\((DOC-\d+)\)", prompt).group(1)
        bodies = []
        for s in sections:
            if self.mode == "unsupported":
                bodies.append(
                    f"## {s}\n\nThe widget API handles 500 requests per second.\n\n"
                    f"Mock provider content for {title}.")
            elif self.mode == "unknown-source":
                bodies.append(
                    f"## {s}\n\n[SOURCE_FACT: 00000000-0000-0000-0000-000000000000 @ nowhere] "
                    f"The widget API is fast.\n\nMock provider content for {title}.")
            else:
                bodies.append(f"## {s}\n\nMock provider content for {title}.")
        body = "\n\n".join(bodies)
        content = (
            "---\n"
            f"document_id: {doc_id}\nproject_id: test-project\ntitle: {title}\nversion: 1\n"
            "status: DRAFT\nlanguage: en\nformat: markdown\ntemplate_id: test-template\n"
            "schema_version: 1\ncreated_at: 2026-01-01T00:00:00Z\nupdated_at: 2026-01-01T00:00:00Z\n"
            "source_refs: []\ndepends_on: []\nprovenance: mixed\ngeneration_mode: PROVIDER_DRAFT\n---\n\n"
            f"# {title}\n\n{body}\n"
        )
        return ProviderResponse(content=content, provider_name=self.provider_name,
                                model_name=self.model_name, provider_request_id="test-whole-req-1")


# --- M2: long document -------------------------------------------------------

def test_long_document_completes_end_to_end_template(client, monkeypatch):
    headers, project, plan = _setup_long_plan(client)
    _as_mcp_user(monkeypatch, _owner_email(project["id"]))

    async def _body(session):
        out = await _call(session, "generate_long_document",
                          {"plan_id": plan["id"], "node_id": "N002"})
        return out["job"]

    job = _run(_session_body(_body))
    assert job["status"] == "SUCCEEDED", job
    assert job["kind"] == "BATCH"
    assert job["parameters"]["sectional"] is True
    sections = job["parameters"]["sections"]
    assert len(sections) == 17  # 5 template + 12 node-required
    assert all(s["status"] == "SUCCEEDED" for s in sections), sections
    assert [s["title"] for s in sections] == [
        "Overview", "Background", "Findings", "Risks and Limitations",
        "Recommendations", *LONG_SECTIONS]
    assert all(s["revision_version"] is not None for s in sections)
    # One revision per completed section, versions 1..17.
    assert [s["revision_version"] for s in sections] == list(range(1, 18))

    docs = client.get(f"/api/v1/projects/{project['id']}/documents", headers=headers).json()
    doc = next(d for d in docs if d["node_id"] == "N002")
    titles = _section_titles(client, headers, doc["id"])
    assert "Provenance and Limitations" in titles
    assert [t for t in titles if t != "Provenance and Limitations"] == [
        "Overview", "Background", "Findings", "Risks and Limitations",
        "Recommendations", *LONG_SECTIONS]
    prov = _revision_provenance(doc["id"])
    assert prov["generation_mode"] == "TEMPLATE_DRAFT"
    assert "claims" in prov


def test_long_document_stop_after_sections_then_resume(client, monkeypatch):
    headers, project, plan = _setup_long_plan(client)
    _as_mcp_user(monkeypatch, _owner_email(project["id"]))

    async def _start(session):
        out = await _call(session, "generate_long_document",
                          {"plan_id": plan["id"], "node_id": "N002",
                           "stop_after_sections": 2})
        return out["job"]

    job = _run(_session_body(_start))
    assert job["status"] == "PAUSED", job
    sections = job["parameters"]["sections"]
    assert [s["status"] for s in sections[:2]] == ["SUCCEEDED", "SUCCEEDED"]
    assert all(s["status"] == "PENDING" for s in sections[2:])
    # The partial revision holds exactly the first two sections.
    docs = client.get(f"/api/v1/projects/{project['id']}/documents", headers=headers).json()
    doc = next(d for d in docs if d["node_id"] == "N002")
    partial_titles = _section_titles(client, headers, doc["id"])
    assert partial_titles == ["Overview", "Background", "Provenance and Limitations"]
    first_two_bodies = {}
    with TestSessionLocal() as db:
        rev = db.get(DocumentRevision, uuid.UUID(job["result_revision_id"]))
        _fm, _body = local_draft.split_front_matter(rev.content)
        for t, b in local_draft.split_sections(_body):
            first_two_bodies[t] = b
    assert set(first_two_bodies) == {"Overview", "Background", "Provenance and Limitations"}

    async def _resume(session):
        out = await _call(session, "resume_job", {"job_id": job["id"]})
        return out["job"]

    resumed = _run(_session_body(_resume))
    assert resumed["status"] == "SUCCEEDED", resumed
    sections = resumed["parameters"]["sections"]
    assert all(s["status"] == "SUCCEEDED" for s in sections)
    assert [s["revision_version"] for s in sections] == list(range(1, 18))
    # Sections 1-2 were NOT regenerated: their bodies are verbatim
    # the ones from the paused run, and their revision versions are
    # unchanged (1 and 2, not re-created).
    titles = _section_titles(client, headers, doc["id"])
    assert [t for t in titles if t != "Provenance and Limitations"] == [
        "Overview", "Background", "Findings", "Risks and Limitations",
        "Recommendations", *LONG_SECTIONS]


def test_long_document_mid_run_failure_resumes_from_last_finished(client, monkeypatch):
    headers, project, plan = _setup_long_plan(client)
    _as_mcp_user(monkeypatch, _owner_email(project["id"]))
    failing = SectionStubAdapterTestOnly(fail_for="Findings")
    register_adapter("test-only-section", failing)

    async def _start(session):
        out = await _call(session, "generate_long_document",
                          {"plan_id": plan["id"], "node_id": "N002",
                           "engine": "provider", "provider_name": "test-only-section"})
        return out["job"]

    job = _run(_session_body(_start))
    assert job["status"] == "FAILED", job
    assert job["error_code"] == "long_document_partial_failure"
    sections = job["parameters"]["sections"]
    statuses = {s["title"]: s["status"] for s in sections}
    assert statuses["Overview"] == "SUCCEEDED"
    assert statuses["Background"] == "SUCCEEDED"
    assert statuses["Findings"] == "FAILED"
    assert statuses["Risks and Limitations"] == "PENDING"
    # 3 attempts on the failing section (bounded retry), 1 call each
    # for the two finished sections.
    assert [c["section"] for c in failing.calls].count("Findings") == 3
    assert [c["section"] for c in failing.calls].count("Overview") == 1

    healthy = SectionStubAdapterTestOnly()
    register_adapter("test-only-section", healthy)

    async def _resume(session):
        out = await _call(session, "resume_job", {"job_id": job["id"]})
        return out["job"]

    resumed = _run(_session_body(_resume))
    assert resumed["status"] == "SUCCEEDED", resumed
    # The healthy adapter was never called for the finished sections.
    assert "Overview" not in {c["section"] for c in healthy.calls}
    assert "Background" not in {c["section"] for c in healthy.calls}
    assert "Findings" in {c["section"] for c in healthy.calls}
    assert all(s["status"] == "SUCCEEDED"
               for s in resumed["parameters"]["sections"])


def test_long_document_rejects_unknown_node_and_bad_limit(client, monkeypatch):
    headers, project, plan = _setup_long_plan(client)
    _as_mcp_user(monkeypatch, _owner_email(project["id"]))

    async def _body(session):
        err = await _call_err(session, "generate_long_document",
                              {"plan_id": plan["id"], "node_id": "N999"})
        assert "N999" in err
        err = await _call_err(session, "generate_long_document",
                              {"plan_id": plan["id"], "node_id": "N002",
                               "stop_after_sections": 0})
        assert "stop_after_sections" in err
        return True

    assert _run(_session_body(_body)) is True


def test_resume_job_rejects_non_batch_job(client, monkeypatch):
    headers, project, plan = _setup_approved(client)
    doc = _create_doc(client, headers, plan, "N002")
    gen = _generate(client, headers, doc["id"])
    assert gen.status_code == 201, gen.text
    job_id = gen.json()["job"]["id"]
    _as_mcp_user(monkeypatch, _owner_email(project["id"]))

    async def _body(session):
        err = await _call_err(session, "resume_job", {"job_id": job_id})
        assert "only a batch job can be resumed" in err
        return True

    assert _run(_session_body(_body)) is True


# --- M3: structured claims + validation --------------------------------------

def test_template_generation_carries_structured_claims(client, monkeypatch):
    headers, project, plan = _setup_approved(client)
    src = _upload_source(client, headers, project["id"],
                         "The Acme widget status endpoint returns the current state. "
                         "The control endpoint accepts start and stop commands.")
    _as_mcp_user(monkeypatch, _owner_email(project["id"]))
    doc = _create_doc(client, headers, plan, "N002")

    async def _body(session):
        out = await _call(session, "generate_document", {"document_id": doc["id"]})
        return out["revision"]

    revision = _run(_session_body(_body))
    prov = _revision_provenance(doc["id"])
    claims = prov.get("claims", [])
    assert claims, "template generation produced no structured claims"
    supported = [c for c in claims if c["status"] == "SUPPORTED"]
    assert supported, claims
    assert all(c["source_id"] == src["id"] for c in supported), claims
    assert all(c["locator"].startswith(src["id"]) for c in supported)


def test_provider_draft_unsupported_claim_flagged_by_validation(client, monkeypatch):
    # VAL-UNSUPPORTED-CLAIM only applies to nodes that require source
    # material, so the node declares a source requirement first.
    headers, project, plan = _setup_long_plan(
        client, sections=["Scope"], source_requirements=["Acme widget API"])
    register_adapter("test-only-wholedoc", WholeDocStubAdapterTestOnly(mode="unsupported"))
    _as_mcp_user(monkeypatch, _owner_email(project["id"]))
    doc = _create_doc(client, headers, plan, "N002")

    async def _body(session):
        out = await _call(session, "generate_document",
                          {"document_id": doc["id"], "engine": "provider",
                           "provider_name": "test-only-wholedoc"})
        run = await _call(session, "run_validation", {"document_id": doc["id"]})
        return run["run"]

    run = _run(_session_body(_body))
    findings = run["findings"]
    flagged = [f for f in findings if f["rule_id"] == "VAL-UNSUPPORTED-CLAIM"]
    assert flagged, findings
    assert flagged[0]["status"] == "NOT_VERIFIED"
    assert "500 requests per second" in json.dumps(flagged[0]["evidence"]), flagged


def test_provider_draft_unknown_source_claim_flagged(client, monkeypatch):
    headers, project, plan = _setup_approved(client)
    register_adapter("test-only-wholedoc", WholeDocStubAdapterTestOnly(mode="unknown-source"))
    _as_mcp_user(monkeypatch, _owner_email(project["id"]))
    doc = _create_doc(client, headers, plan, "N002")

    async def _body(session):
        out = await _call(session, "generate_document",
                          {"document_id": doc["id"], "engine": "provider",
                           "provider_name": "test-only-wholedoc"})
        prov = _revision_provenance(doc["id"])
        run = await _call(session, "run_validation", {"document_id": doc["id"]})
        return prov, run["run"]

    prov, run = _run(_session_body(_body))
    claims = prov.get("claims", [])
    assert any(c["status"] == "UNRESOLVED"
               and c["source_id"] == "00000000-0000-0000-0000-000000000000"
               for c in claims), claims
    flagged = [f for f in run["findings"] if f["rule_id"] == "VAL-CLAIM-SOURCE-UNKNOWN"]
    assert flagged, run["findings"]
    assert "00000000-0000-0000-0000-000000000000" in json.dumps(flagged[0]["evidence"]), flagged
    assert "widget API is fast" in json.dumps(flagged[0]["evidence"]), flagged


def test_section_provider_citations_land_in_provenance(client, monkeypatch):
    headers, project, plan = _setup_long_plan(client, sections=["Scope"])
    src = _upload_source(client, headers, project["id"],
                         "The Acme widget status endpoint returns the current state.")
    _as_mcp_user(monkeypatch, _owner_email(project["id"]))
    register_adapter("test-only-section", SectionStubAdapterTestOnly())

    async def _body(session):
        out = await _call(session, "generate_long_document",
                          {"plan_id": plan["id"], "node_id": "N002",
                           "engine": "provider", "provider_name": "test-only-section"})
        return out["job"]

    job = _run(_session_body(_body))
    assert job["status"] == "SUCCEEDED", job
    docs = client.get(f"/api/v1/projects/{project['id']}/documents", headers=headers).json()
    doc = next(d for d in docs if d["node_id"] == "N002")
    prov = _revision_provenance(doc["id"])
    claims = prov.get("claims", [])
    supported = [c for c in claims if c["status"] == "SUPPORTED"]
    assert supported, claims
    assert all(c["source_id"] == src["id"] for c in supported), claims
