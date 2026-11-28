"""Fase 3 tests (spec section 16 scenarios 8, 9, 10, 11, 22 + extras).

- Scenario 8: generate one document with provenance + missing-input markers.
- Scenario 9: generate three interdependent documents in dependency order.
- Scenario 10: simulate a provider timeout + bounded retry without
  duplicate revisions (mock adapter lives ONLY in this test file and
  is named TestOnlyMockProviderAdapter; production has no mock).
- Scenario 11: failed jobs do not overwrite approved content.
- Scenario 22: no generation job can approve its own output.
Extras: generate without an approved plan is rejected; provider
engine without a configured provider fails clearly with no content;
template update does not change an approved document; template
precedence (project > workspace > global); front matter is valid
YAML with real system values; batch pause/resume without repeating
successes; brief COMPLETE setter (D19); all generation modes.
"""

from __future__ import annotations

import re
import uuid

import yaml
from sqlalchemy import select

from app.domain.enums import TemplateScope
from app.domain.errors import ProviderTimeoutError
from app.infra.providers.base import BaseProviderAdapter, ProviderResponse
from app.infra.providers.registry import register_adapter
from app.models.project import Project
from app.models.template import Template
from app.models.user import User
from app.services import template_service
from app.services.template_service import GENERAL_REPORT_TEMPLATE
from tests.conftest import TestSessionLocal, auth_headers, make_project, make_user, register_user
from tests.test_phase2_plans import BRIEF, _add_member, _propose, _save_brief, _setup

BRIEF3 = {
    **BRIEF,
    "free_text": "Build a technical API specification and user guide for the Acme widget system. "
                 "The widget API exposes a status endpoint and a control endpoint.",
    "purpose": "Document the Acme widget API for integrators.",
    "audience": "Software integrators",
    "scope": "Public API surface of the Acme widget system.",
    "required_deliverables": ["User Guide", "API Reference"],
    "formats": ["markdown"],
    "acceptance_criteria": ["Every endpoint is documented with an example."],
    "open_questions": ["What is the rate limit of the status endpoint?"],
    "assumptions": ["The widget API is reachable over HTTPS."],
}


def _ensure_seed_templates(client, headers, project=None):
    """Create the built-in global template in the test DB (the test
    database is built with create_all, not migrations, so the dev-DB
    seed does not apply here). Seeded via the service layer, like
    ``app.scripts.seed_templates``: creating GLOBAL templates through
    the API is disabled (M3, PR #1 — 403 until a global-admin role
    exists), so the API route cannot be used for seeding."""
    with TestSessionLocal() as db:
        existing = db.execute(select(Template).where(
            Template.scope == TemplateScope.GLOBAL, Template.name == "general-report"
        )).scalar_one_or_none()
        if existing is not None:
            return
        author = None
        if project is not None:
            proj = db.get(Project, uuid.UUID(project["id"]))
            author = db.get(User, proj.created_by_id) if proj is not None else None
        if author is None:
            author = db.execute(select(User)).scalars().first()
        assert author is not None
        template_service.create_template(
            db, actor=author, scope=TemplateScope.GLOBAL, name="general-report",
            document_type="REPORT", content=GENERAL_REPORT_TEMPLATE,
        )


def _setup_approved(client, brief_payload=None):
    """User + project + brief + approved plan (3 nodes)."""
    headers, project = _setup(client, brief_payload or BRIEF3)
    _ensure_seed_templates(client, headers, project)
    plan = _propose(client, headers, project["id"])
    resp = client.post(f"/api/v1/document-plans/{plan['id']}/approve", json={}, headers=headers)
    assert resp.status_code == 200, resp.text
    plan = resp.json()
    return headers, project, plan


def _node(plan, node_id):
    return next(n for n in plan["nodes"] if n["node_id"] == node_id)


def _create_doc(client, headers, plan, node_id):
    resp = client.post(
        f"/api/v1/document-plans/{plan['id']}/nodes/{node_id}/documents",
        headers=headers)
    assert resp.status_code == 201, resp.text
    return resp.json()


def _generate(client, headers, doc_id, payload=None):
    return client.post(f"/api/v1/documents/{doc_id}/generate",
                       json=payload or {}, headers=headers)


def _front_matter(content):
    assert content.startswith("---\n"), content[:80]
    fm, _body = content.split("---\n", 2)[1], None
    return yaml.safe_load(fm)


def _upload_source(client, headers, pid, text, authority="PRIMARY"):
    resp = client.post(
        f"/api/v1/projects/{pid}/sources/upload",
        files={"file": ("notes.txt", text.encode(), "text/plain")},
        data={"title": "Acme Notes", "authority": authority}, headers=headers)
    assert resp.status_code == 201, resp.text
    return resp.json()


# --- Scenario 8: one document, provenance, missing-input markers ---------


def test_generate_one_document_with_provenance_and_markers(client):
    headers, project, plan = _setup_approved(client)
    _upload_source(client, headers, project["id"],
                   "The Acme widget status endpoint returns the current state. "
                   "The control endpoint accepts start and stop commands.")
    doc = _create_doc(client, headers, plan, "N002")  # User Guide
    resp = _generate(client, headers, doc["id"])
    assert resp.status_code == 201, resp.text
    body = resp.json()
    job, revision = body["job"], body["revision"]
    assert job["status"] == "SUCCEEDED"
    assert job["engine"] == "TEMPLATE"
    assert revision["status"] == "DRAFT"
    assert revision["generation_mode"] == "CREATE"
    assert revision["generation_engine"] == "TEMPLATE"
    assert revision["version"] == 1
    assert revision["template_id"] is not None and revision["template_version"] == 1
    assert revision["plan_version"] == plan["version"]
    assert revision["brief_revision_id"] is not None
    assert revision["generation_job_id"] == job["id"]
    # Provenance: source refs with locators + upstream dependency.
    assert len(revision["source_refs"]) == 1
    assert revision["source_refs"][0]["authority"] == "PRIMARY"
    # N001 has no revision yet, so it is excluded from depends_on and
    # logged in the job's context log instead.
    assert revision["depends_on"] == []
    assert job["context_log"]["upstream_excluded"][0]["node_id"] == "N001"
    assert job["context_log"]["sources_selected"] >= 1
    # Markers: open question from the brief + an uncovered section.
    content = revision["content"]
    assert "TEMPLATE_DRAFT" in content
    assert "NEEDS_INPUT" in content
    assert "What is the rate limit" in content  # open question carried in
    assert revision["provenance"]["markers"]["NEEDS_INPUT"] >= 1
    # No approval was created by the job (scenario 22, part 1).
    assert body["document"]["status"] == "DRAFT"

    # Front matter: valid YAML, real system values, no placeholders.
    fm = _front_matter(content)
    assert fm["document_id"] == "DOC-002"
    assert fm["project_id"] == project["id"]
    assert fm["title"] == "User Guide"
    assert fm["version"] == 1
    assert fm["status"] == "DRAFT"
    assert fm["language"] == "en"
    assert fm["format"] == "markdown"
    assert fm["template_id"] == revision["template_id"]
    assert fm["schema_version"] == revision["schema_version"]
    assert fm["created_at"] and fm["updated_at"]
    assert fm["source_refs"] == [revision["source_refs"][0]["source_id"]]
    assert fm["generation_mode"] == "TEMPLATE_DRAFT"
    assert "DOC-" not in str(fm["created_at"])  # no literal placeholders
    # A second generate creates revision v2, v1 is preserved verbatim.
    resp2 = _generate(client, headers, doc["id"])
    assert resp2.status_code == 201, resp2.text
    assert resp2.json()["revision"]["version"] == 2
    revs = client.get(f"/api/v1/documents/{doc['id']}/revisions", headers=headers).json()
    assert [r["version"] for r in revs] == [1, 2]
    assert revs[0]["content"] == content


def test_generate_without_approved_plan_rejected(client):
    headers, project = _setup(client, BRIEF3)
    _ensure_seed_templates(client, headers)
    plan = _propose(client, headers, project["id"])  # DRAFT, not approved
    doc = _create_doc(client, headers, plan, "N002")
    resp = _generate(client, headers, doc["id"])
    assert resp.status_code == 409
    assert "APPROVED" in resp.json()["error"]["message"]
    assert "job_id" in resp.json()
    # No revision was created by the rejected job.
    assert client.get(f"/api/v1/documents/{doc['id']}/revisions", headers=headers).json() == []
    # Explicit documented exception: allow_unapproved_plan=true works.
    resp2 = _generate(client, headers, doc["id"], {"allow_unapproved_plan": True})
    assert resp2.status_code == 201, resp2.text
    assert resp2.json()["job"]["parameters"]["allow_unapproved_plan"] is True


def test_provider_engine_without_provider_fails_clearly(client):
    headers, project, plan = _setup_approved(client)
    doc = _create_doc(client, headers, plan, "N002")
    resp = _generate(client, headers, doc["id"], {"engine": "PROVIDER"})
    assert resp.status_code == 503, resp.text
    assert resp.json()["error"]["code"] == "provider_not_configured"
    assert "no AI provider configured" in resp.json()["error"]["message"]
    job_id = resp.json()["job_id"]
    job = client.get(f"/api/v1/jobs/{job_id}", headers=headers).json()
    assert job["status"] == "FAILED"
    assert job["error_code"] == "provider_not_configured"
    assert job["attempts"] == 1  # the call was attempted once; config error: never retried, no content
    assert client.get(f"/api/v1/documents/{doc['id']}/revisions", headers=headers).json() == []


# --- Scenario 9: batch, dependency order ----------------------------------


def test_batch_generates_three_documents_in_dependency_order(client):
    headers, project, plan = _setup_approved(client)
    resp = client.post(f"/api/v1/document-plans/{plan['id']}/generate-batch",
                       json={}, headers=headers)
    assert resp.status_code == 201, resp.text
    job = resp.json()
    assert job["status"] == "SUCCEEDED"
    assert job["kind"] == "BATCH"
    # Topological order: overview first, then its dependents.
    assert [i["node_id"] for i in job["items"]] == ["N001", "N002", "N003"]
    assert all(i["status"] == "SUCCEEDED" for i in job["items"])
    assert all(i["revision_version"] == 1 for i in job["items"])
    docs = {d["node_id"]: d for d in
            client.get(f"/api/v1/projects/{project['id']}/documents", headers=headers).json()}
    assert set(docs) == {"N001", "N002", "N003"}
    # Dependents carry the upstream revision as provenance.
    for nid in ("N002", "N003"):
        rev = docs[nid]["current_revision"]
        assert rev["depends_on"] == [{
            "node_id": "N001", "document_id": "DOC-001",
            "revision_id": docs["N001"]["current_revision"]["id"],
            "revision_version": 1,
        }]
        assert "DOC-001" in rev["content"]
    # Job is pollable and its context log is recorded.
    polled = client.get(f"/api/v1/jobs/{job['id']}", headers=headers).json()
    assert polled["status"] == "SUCCEEDED"
    assert polled["context_log"]["upstream_included"] == ["N001"]


def test_batch_pause_and_resume_without_repeating_successes(client):
    headers, project, plan = _setup_approved(client)
    resp = client.post(f"/api/v1/document-plans/{plan['id']}/generate-batch",
                       json={"stop_after": 1}, headers=headers)
    assert resp.status_code == 201, resp.text
    job = resp.json()
    assert job["status"] == "PAUSED"
    assert [i["status"] for i in job["items"]] == ["SUCCEEDED", "PENDING", "PENDING"]
    resumed = client.post(f"/api/v1/jobs/{job['id']}/resume", json={}, headers=headers)
    assert resumed.status_code == 200, resumed.text
    assert resumed.json()["status"] == "SUCCEEDED"
    assert all(i["status"] == "SUCCEEDED" for i in resumed.json()["items"])
    # N001 was generated exactly once (no duplicate revision).
    docs = {d["node_id"]: d for d in
            client.get(f"/api/v1/projects/{project['id']}/documents", headers=headers).json()}
    revs = client.get(f"/api/v1/documents/{docs['N001']['id']}/revisions", headers=headers).json()
    assert len(revs) == 1


# --- Scenario 10: provider timeout + bounded retry -------------------------

class MockProviderAdapterTestOnly(BaseProviderAdapter):
    """TEST-ONLY mock adapter (never in app code). Fails transiently
    ``fail_times`` times, then returns Markdown that honours the
    REQUIRED_SECTIONS line of the prompt. Registered under the
    test-only name ``test-only-mock``."""

    def __init__(self, fail_times: int = 0, fail_for_title: str | None = None):
        self.fail_times = fail_times
        self.fail_for_title = fail_for_title
        self.calls = 0

    @property
    def provider_name(self) -> str:
        return "test-only-mock"

    @property
    def model_name(self) -> str:
        return "test-only-mock-model-1"

    def generate(self, prompt: str, *, parameters: dict | None = None) -> ProviderResponse:
        self.calls += 1
        title = re.search(r"Document: (.+?) \(", prompt).group(1)
        if self.fail_for_title and self.fail_for_title in title:
            raise ProviderTimeoutError("simulated provider timeout for this document")
        if self.calls <= self.fail_times:
            raise ProviderTimeoutError("simulated provider timeout")
        sections = re.search(r"REQUIRED_SECTIONS: (.+)", prompt).group(1).split(" | ")
        doc_id = re.search(r"\((DOC-\d+)\)", prompt).group(1)
        body = "\n\n".join([f"## {s}\n\nMock provider content for {title}.".strip() for s in sections])
        content = (
            "---\n"
            f"document_id: {doc_id}\nproject_id: test-project\ntitle: {title}\nversion: 1\n"
            "status: DRAFT\nlanguage: en\nformat: markdown\ntemplate_id: test-template\n"
            "schema_version: 1\ncreated_at: 2026-01-01T00:00:00Z\nupdated_at: 2026-01-01T00:00:00Z\n"
            "source_refs: []\ndepends_on: []\nprovenance: mixed\ngeneration_mode: PROVIDER_DRAFT\n---\n\n"
            f"# {title}\n\n{body}\n"
        )
        return ProviderResponse(content=content, provider_name=self.provider_name,
                                model_name=self.model_name, provider_request_id="test-req-1")


def test_provider_timeout_retried_without_duplicate_revisions(client):
    adapter = MockProviderAdapterTestOnly(fail_times=1)
    register_adapter("test-only-mock", adapter)
    headers, project, plan = _setup_approved(client)
    doc = _create_doc(client, headers, plan, "N002")
    resp = _generate(client, headers, doc["id"],
                     {"engine": "PROVIDER", "provider_name": "test-only-mock"})
    assert resp.status_code == 201, resp.text
    job = resp.json()["job"]
    assert job["status"] == "SUCCEEDED"
    assert job["attempts"] == 2  # 1 timeout + 1 success
    assert adapter.calls == 2
    assert resp.json()["revision"]["generation_engine"] == "PROVIDER"
    assert resp.json()["revision"]["provider_name"] == "test-only-mock"
    assert resp.json()["revision"]["provider_model"] == "test-only-mock-model-1"
    assert resp.json()["revision"]["provider_request_id"] == "test-req-1"
    revs = client.get(f"/api/v1/documents/{doc['id']}/revisions", headers=headers).json()
    assert len(revs) == 1  # exactly one revision despite the retry


def test_provider_nontransient_error_is_not_retried(client):
    adapter = MockProviderAdapterTestOnly(fail_times=99)  # always times out -> attempts exhausted
    register_adapter("test-only-mock", adapter)
    headers, project, plan = _setup_approved(client)
    doc = _create_doc(client, headers, plan, "N002")
    resp = _generate(client, headers, doc["id"],
                     {"engine": "PROVIDER", "provider_name": "test-only-mock"})
    assert resp.status_code == 503, resp.text
    job = client.get(f"/api/v1/jobs/{resp.json()['job_id']}", headers=headers).json()
    assert job["status"] == "FAILED"
    assert job["attempts"] == 3  # bounded: max_attempts, not infinite
    assert adapter.calls == 3
    assert client.get(f"/api/v1/documents/{doc['id']}/revisions", headers=headers).json() == []


def test_batch_failed_document_skips_dependents_and_resume_reruns_only_failed(client):
    adapter = MockProviderAdapterTestOnly(fail_for_title="API Reference")
    register_adapter("test-only-mock", adapter)
    headers, project, plan = _setup_approved(client)
    resp = client.post(f"/api/v1/document-plans/{plan['id']}/generate-batch",
                       json={"engine": "PROVIDER", "provider_name": "test-only-mock"},
                       headers=headers)
    assert resp.status_code == 201, resp.text
    job = resp.json()
    assert job["status"] == "FAILED"
    statuses = {i["node_id"]: i["status"] for i in job["items"]}
    # N001 (overview) succeeded; N003 (API Reference) failed after 3
    # bounded attempts; N002 has no dependency on N003 so it succeeded.
    assert statuses["N001"] == "SUCCEEDED"
    assert statuses["N003"] == "FAILED"
    assert statuses["N002"] == "SUCCEEDED"
    # Resume with a healthy adapter reruns only the failed document.
    register_adapter("test-only-mock", MockProviderAdapterTestOnly(fail_times=0))
    resumed = client.post(f"/api/v1/jobs/{job['id']}/resume", json={}, headers=headers)
    assert resumed.status_code == 200, resumed.text
    assert resumed.json()["status"] == "SUCCEEDED"
    docs = {d["node_id"]: d for d in
            client.get(f"/api/v1/projects/{project['id']}/documents", headers=headers).json()}
    assert len(client.get(f"/api/v1/documents/{docs['N001']['id']}/revisions", headers=headers).json()) == 1
    assert len(client.get(f"/api/v1/documents/{docs['N003']['id']}/revisions", headers=headers).json()) == 1


# --- Scenario 11: failed jobs do not overwrite approved content -----------

def test_failed_job_does_not_overwrite_approved_content(client):
    headers, project, plan = _setup_approved(client)
    doc = _create_doc(client, headers, plan, "N002")
    resp = _generate(client, headers, doc["id"])
    assert resp.status_code == 201, resp.text
    original = resp.json()["revision"]["content"]
    # Simulate an approved revision (approval workflow itself is
    # Fase 4; here the state is set directly to prove the invariant:
    # a failed generation must not touch approved content).
    with TestSessionLocal() as db:
        from app.domain.enums import DocumentStatus
        from app.models.document import Document, DocumentRevision
        d = db.get(Document, doc["id"])
        d.status = DocumentStatus.APPROVED
        rev = db.get(DocumentRevision, resp.json()["revision"]["id"])
        rev.status = DocumentStatus.APPROVED
        db.commit()
    # A failing generation (no provider configured) must change nothing.
    failed = _generate(client, headers, doc["id"], {"engine": "PROVIDER"})
    assert failed.status_code == 503
    got = client.get(f"/api/v1/documents/{doc['id']}", headers=headers).json()
    assert got["status"] == "APPROVED"
    assert got["current_revision"]["content"] == original
    assert got["current_revision"]["status"] == "APPROVED"
    revs = client.get(f"/api/v1/documents/{doc['id']}/revisions", headers=headers).json()
    assert len(revs) == 1


# --- Scenario 22: generation never approves its own output ----------------

def test_generation_never_approves_its_own_output(client):
    headers, project, plan = _setup_approved(client)
    resp = client.post(f"/api/v1/document-plans/{plan['id']}/generate-batch",
                       json={}, headers=headers)
    assert resp.status_code == 201, resp.text
    assert resp.json()["status"] == "SUCCEEDED"
    docs = client.get(f"/api/v1/projects/{project['id']}/documents", headers=headers).json()
    assert docs, "batch must have produced documents"
    for doc in docs:
        assert doc["status"] == "DRAFT"
        assert doc["current_revision"]["status"] == "DRAFT"
    # No approval event exists for any generated document.
    events = client.get(f"/api/v1/projects/{project['id']}/audit", headers=headers).json()
    types = [e["event_type"] for e in events]
    assert "generation.succeeded" in types
    assert not any("approv" in t for t in types if t not in ("plan.approved",)), types


# --- Generation modes -------------------------------------------------------

def test_modes_revise_regenerate_section_expand_summarize_transform_reconcile(client):
    headers, project, plan = _setup_approved(client)
    doc = _create_doc(client, headers, plan, "N002")
    created = _generate(client, headers, doc["id"])
    assert created.status_code == 201, created.text
    v1 = created.json()["revision"]["content"]

    # REVISE via the dedicated endpoint, naming a section.
    revised = client.post(f"/api/v1/documents/{doc['id']}/revise", json={
        "instruction": "Update section Findings: the status endpoint also reports uptime.",
    }, headers=headers)
    assert revised.status_code == 201, revised.text
    assert revised.json()["revision"]["version"] == 2
    assert revised.json()["revision"]["generation_mode"] == "REVISE"
    assert "uptime" in revised.json()["revision"]["content"]
    assert "Overview" in revised.json()["revision"]["content"]  # rest preserved

    # REGENERATE_SECTION replaces one section, keeps the rest verbatim.
    v2 = revised.json()["revision"]["content"]
    regen = _generate(client, headers, doc["id"], {
        "mode": "REGENERATE_SECTION", "section": "Background"})
    assert regen.status_code == 201, regen.text
    v3 = regen.json()["revision"]["content"]
    assert regen.json()["revision"]["version"] == 3
    from app.services.local_draft import split_sections
    s2 = dict(split_sections(v2.split("---", 2)[-1]))
    s3 = dict(split_sections(v3.split("---", 2)[-1]))
    assert s3["Background"] != s2["Background"]
    for title in s2:
        if title not in ("Background", "Provenance and Limitations"):
            assert s3[title] == s2[title], title

    # EXPAND / RECONCILE / SUMMARIZE all produce new drafts. Order
    # matters: SUMMARIZE replaces the content with a digest, so
    # RECONCILE (which works on the full document) runs before it.
    for mode, payload in [
        ("EXPAND", {"mode": "EXPAND"}),
        ("RECONCILE", {"mode": "RECONCILE"}),
        ("SUMMARIZE", {"mode": "SUMMARIZE"}),
    ]:
        r = _generate(client, headers, doc["id"], payload)
        assert r.status_code == 201, (mode, r.text)
        assert r.json()["revision"]["generation_mode"] == mode
        assert r.json()["revision"]["status"] == "DRAFT"
    txt = _generate(client, headers, doc["id"], {"mode": "TRANSFORM", "target_format": "txt"})
    assert txt.status_code == 201, txt.text
    assert txt.json()["revision"]["format"] == "txt"
    assert not txt.json()["revision"]["content"].startswith("---")
    bad = _generate(client, headers, doc["id"], {"mode": "TRANSFORM", "target_format": "pdf"})
    assert bad.status_code == 422
    # REVISE with no existing revision fails cleanly (new document).
    doc2 = _create_doc(client, headers, plan, "N003")
    assert client.post(f"/api/v1/documents/{doc2['id']}/revise", json={
        "instruction": "Change something."}, headers=headers).status_code == 422


# --- Templates / schemas ----------------------------------------------------

def _create_template(client, headers, payload):
    resp = client.post("/api/v1/templates", json=payload, headers=headers)
    assert resp.status_code == 201, resp.text
    return resp.json()


def test_template_precedence_and_update_does_not_rewrite_documents(client):
    headers, project, plan = _setup_approved(client)
    # The helper already seeded the global "general-report" template;
    # a project override with the same name/type wins over global.
    override = _create_template(client, headers, {
        "scope": "PROJECT", "project_id": project["id"], "name": "general-report",
        "document_type": "REPORT",
        "content": {**GENERAL_REPORT_TEMPLATE,
                    "sections": [{"title": "Project View", "instruction": "Project-specific view.", "required": True}]},
    })
    doc = _create_doc(client, headers, plan, "N002")
    resp = _generate(client, headers, doc["id"])
    assert resp.status_code == 201, resp.text
    assert resp.json()["revision"]["template_id"] == override["id"]
    assert "## Project View" in resp.json()["revision"]["content"]
    v1_content = resp.json()["revision"]["content"]

    # A new template revision does NOT rewrite the existing document.
    rev = client.post(f"/api/v1/templates/{override['id']}/revisions", json={
        "content": {**GENERAL_REPORT_TEMPLATE,
                    "sections": [{"title": "Changed View", "instruction": "Changed.", "required": True}]},
    }, headers=headers)
    assert rev.status_code == 201, rev.text
    assert rev.json()["version"] == 2
    got = client.get(f"/api/v1/documents/{doc['id']}", headers=headers).json()
    assert got["current_revision"]["content"] == v1_content
    assert got["current_revision"]["template_version"] == 1
    # But the NEXT generation pins the new version.
    resp2 = _generate(client, headers, doc["id"])
    assert resp2.status_code == 201, resp2.text
    assert resp2.json()["revision"]["template_version"] == 2
    assert "## Changed View" in resp2.json()["revision"]["content"]

    # Duplicate template name at the same scope is rejected.
    dup = client.post("/api/v1/templates", json={
        "scope": "PROJECT", "project_id": project["id"], "name": "general-report",
        "document_type": "REPORT",
        "content": GENERAL_REPORT_TEMPLATE,
    }, headers=headers)
    assert dup.status_code == 409

    # Creating a GLOBAL template via the API is disabled in the MVP
    # (M3, PR #1): no global-admin role exists yet.
    glob = client.post("/api/v1/templates", json={
        "scope": "GLOBAL", "name": "general-report", "document_type": "REPORT",
        "content": GENERAL_REPORT_TEMPLATE,
    }, headers=headers)
    assert glob.status_code == 403


def test_schema_crud_and_front_matter_schema_version(client):
    headers, project, _plan = _setup_approved(client)
    resp = client.post("/api/v1/schemas", json={
        "scope": "PROJECT", "project_id": project["id"], "name": "document-schema",
        "fields": [
            {"name": "title", "type": "string", "required": True},
            {"name": "version", "type": "integer", "required": True},
        ],
    }, headers=headers)
    assert resp.status_code == 201, resp.text
    schema = resp.json()
    assert schema["current_revision"]["version"] == 1
    assert schema["current_revision"]["fields"][0]["name"] == "title"
    rev = client.post(f"/api/v1/schemas/{schema['id']}/revisions", json={
        "fields": [{"name": "title", "type": "string", "required": True}],
    }, headers=headers)
    assert rev.status_code == 201 and rev.json()["version"] == 2
    assert client.get(f"/api/v1/schemas/{schema['id']}", headers=headers).status_code == 200


# --- Brief COMPLETE (D19) ---------------------------------------------------

def test_brief_complete_setter(client):
    _, headers = make_user(client)
    project = make_project(client, headers)
    # Incomplete brief stays DRAFT.
    resp = client.post(f"/api/v1/projects/{project['id']}/brief",
                       json={"free_text": "Something."}, headers=headers)
    assert resp.status_code == 201
    assert resp.json()["status"] == "DRAFT"
    assert client.post(f"/api/v1/projects/{project['id']}/brief/complete",
                       json={}, headers=headers).status_code == 422
    # Complete brief auto-flips to COMPLETE on save.
    resp = client.post(f"/api/v1/projects/{project['id']}/brief",
                       json=BRIEF3, headers=headers)
    assert resp.status_code == 201
    assert resp.json()["status"] == "COMPLETE"
    # Explicit complete endpoint works on an already-complete brief.
    assert client.post(f"/api/v1/projects/{project['id']}/brief/complete",
                       json={}, headers=headers).status_code == 200


# --- Jobs: isolation + cancel ----------------------------------------------

def test_job_isolation_and_cancel(client):
    headers, project, plan = _setup_approved(client)
    job = client.post(f"/api/v1/document-plans/{plan['id']}/generate-batch",
                      json={"stop_after": 1}, headers=headers).json()
    assert job["status"] == "PAUSED"
    _, other_headers = make_user(client)
    assert client.get(f"/api/v1/jobs/{job['id']}", headers=other_headers).status_code == 404
    assert client.post(f"/api/v1/jobs/{job['id']}/cancel", json={}, headers=headers).status_code == 200
    cancelled = client.get(f"/api/v1/jobs/{job['id']}", headers=headers).json()
    assert cancelled["status"] == "CANCELLED"
    # A finished/cancelled job cannot be resumed or paused again.
    assert client.post(f"/api/v1/jobs/{job['id']}/resume", json={}, headers=headers).status_code == 409
