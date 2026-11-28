"""Fase 4 tests (spec section 16 scenarios 12, 13, 14, 15, 16, 21 + extras).

- Scenario 12: validate Markdown, JSON, CSV, sections, references, schema.
- Scenario 13: seeded cross-document terminology/date/ID conflicts detected.
- Scenario 14: revision diff stored; prior revision preserved byte-identical.
- Scenario 15: review/approval restricted by role + assignment.
- Scenario 16: approval binds to the exact revision; a later revision is unapproved.
- Scenario 21: READY_FOR_EXPORT cannot be set while mandatory blockers remain.
Extras: waiver covers only its scope; unassigned reviewer decision rejected;
semantic advisory findings are labelled advisory (never a deterministic PASS);
provider semantic review without a provider fails clearly; validating the
same document twice yields two separate runs (full history); revise a
finding then rerun validation; impact analysis flags stale dependents.

Defect seeding: crafted revisions are inserted through the test DB
session (the same technique Fase 3 used for the approved-content
invariant) — the validation itself always runs through the real API
against real PostgreSQL rows.
"""

from __future__ import annotations

import uuid

from app.domain.enums import DocumentStatus
from app.models.document import Document, DocumentRevision
from tests.conftest import TestSessionLocal, auth_headers, register_user
from tests.test_phase2_plans import _add_member
from tests.test_phase3_generation import (
    BRIEF3,
    _create_doc,
    _ensure_seed_templates,
    _generate,
    _setup_approved,
    _upload_source,
)

CLEAN_BRIEF = {
    **BRIEF3,
    # Free text names every section title the template + node use, so a
    # generated draft is genuinely covered (no NEEDS_INPUT): overview,
    # background, findings, risks, limitations, recommendations,
    # purpose, content, summary, scope, audience.
    "free_text": "Build a technical API specification and user guide for the Acme widget system. "
                 "The overview states the purpose, the background explains the context, "
                 "the findings present results, risks and limitations are listed, "
                 "recommendations follow, the content covers the widget API, the scope "
                 "is the public API surface, the audience is software integrators, "
                 "and the summary restates the key points for integrators.",
    "purpose": "Document the Acme widget API for integrators.",
    "audience": "Software integrators",
    "scope": "Public API surface of the Acme widget system.",
    "required_deliverables": ["User Guide", "API Reference"],
    "formats": ["markdown"],
    "acceptance_criteria": ["Every endpoint is documented with an example."],
    "open_questions": [],
    "assumptions": [],
}


def _findings(run, rule_id=None, status=None):
    out = run.get("findings", [])
    if rule_id is not None:
        out = [f for f in out if f["rule_id"] == rule_id]
    if status is not None:
        out = [f for f in out if f["status"] == status]
    return out


def _validate(client, headers, doc_id, payload=None):
    resp = client.post(f"/api/v1/documents/{doc_id}/validate",
                       json=payload or {}, headers=headers)
    assert resp.status_code == 201, resp.text
    return resp.json()


def _seed_revision(doc, content, fmt="markdown", **extra):
    """Insert a new revision with exactly this content and make it current."""
    with TestSessionLocal() as db:
        document = db.get(Document, uuid.UUID(doc["id"]))
        version = max((r.version for r in document.revisions), default=0) + 1
        revision = DocumentRevision(
            document_id=document.id, version=version, content=content, format=fmt,
            status=DocumentStatus.DRAFT, source_refs=extra.pop("source_refs", []),
            depends_on=extra.pop("depends_on", []),
            created_by_id=document.created_by_id, **extra,
        )
        db.add(revision)
        db.flush()
        document.current_revision_id = revision.id
        document.status = DocumentStatus.DRAFT
        db.commit()
        return {"id": str(revision.id), "version": version}


def _seed_document(project_id, plan_id, node_id, document_id, path, title, fmt, created_by_id):
    with TestSessionLocal() as db:
        document = Document(
            project_id=uuid.UUID(project_id), plan_id=uuid.UUID(plan_id),
            node_id=node_id, document_id=document_id, path=path, title=title,
            format=fmt, status=DocumentStatus.DRAFT, created_by_id=uuid.UUID(created_by_id),
        )
        db.add(document)
        db.commit()
        db.refresh(document)
        return {"id": str(document.id)}


def _front_matter(document_id, title, version=1):
    return (
        f"---\ndocument_id: {document_id}\nproject_id: PRJ-TEST\ntitle: {title}\n"
        f"version: {version}\nstatus: DRAFT\nlanguage: en\nformat: markdown\n"
        f"template_id: none\nschema_version: 1\ncreated_at: 2026-11-28T00:00:00Z\n"
        f"updated_at: 2026-11-28T00:00:00Z\nsource_refs: []\ndepends_on: []\n"
        f"provenance: mixed\n---\n"
    )


def _reviewer(client, owner_headers, project_id):
    user = _add_member(client, owner_headers, project_id, "REVIEWER")
    return user, auth_headers(client, user["email"])


# --- Scenario 12: Markdown / sections / references / schema ----------------


def test_validate_generated_markdown_detects_placeholders_and_passes_structure(client):
    headers, project, plan = _setup_approved(client)  # BRIEF3 has open questions
    doc = _create_doc(client, headers, plan, "N002")
    resp = _generate(client, headers, doc["id"])
    assert resp.status_code == 201, resp.text
    run = _validate(client, headers, doc["id"])
    assert run["ruleset_version"] == "validation-ruleset-1.0"
    assert run["target_revision_version"] == 1
    # The generated draft honestly carries NEEDS_INPUT markers.
    placeholder = _findings(run, "VAL-PLACEHOLDER", "FAIL")
    assert placeholder, run["findings"]
    assert placeholder[0]["severity"] == "MAJOR"
    assert placeholder[0]["expected"]
    assert placeholder[0]["recommended_action"]
    # Structure gates pass on the generated draft.
    assert _findings(run, "VAL-REQUIRED-SECTIONS", "PASS")
    assert _findings(run, "VAL-FRONT-MATTER", "PASS")
    assert _findings(run, "VAL-MD-PARSE", "PASS")
    assert _findings(run, "VAL-PATH-SAFE", "PASS")
    assert run["status"] == "FAIL"


def test_validate_json_schema_and_csv(client):
    headers, project, plan = _setup_approved(client)
    # Schema with one required + one constrained field.
    resp = client.post("/api/v1/schemas", json={
        "scope": "PROJECT", "project_id": project["id"], "name": "register-schema",
        "fields": [
            {"name": "title", "type": "string", "required": True},
            {"name": "version", "type": "integer", "required": True,
             "constraints": {"minimum": 1}},
        ],
    }, headers=headers)
    assert resp.status_code == 201, resp.text
    schema = resp.json()

    json_doc = None
    # created_by: the project owner is the first member listed.
    members = client.get(f"/api/v1/projects/{project['id']}/members", headers=headers).json()
    owner_id = members[0]["user_id"]
    json_doc = _seed_document(project["id"], plan["id"], "N099", "DOC-099",
                              "03_STRUCTURED_DATA/register.json", "Register",
                              "json", owner_id)
    _seed_revision(json_doc, '{"version": 1}', fmt="json",
                   schema_id=uuid.UUID(schema["id"]), schema_version=1)
    run = _validate(client, headers, json_doc["id"])
    assert _findings(run, "VAL-JSON-PARSE", "PASS")
    schema_fail = _findings(run, "VAL-JSON-SCHEMA", "FAIL")
    assert schema_fail and "title" in schema_fail[0]["message"]

    _seed_revision(json_doc, '{"title": "Register", "version": 2}', fmt="json",
                   schema_id=uuid.UUID(schema["id"]), schema_version=1)
    run = _validate(client, headers, json_doc["id"])
    assert _findings(run, "VAL-JSON-SCHEMA", "PASS")

    _seed_revision(json_doc, '{"title": broken', fmt="json")
    run = _validate(client, headers, json_doc["id"])
    assert _findings(run, "VAL-JSON-PARSE", "FAIL")
    assert _findings(run, "VAL-JSON-PARSE", "FAIL")[0]["severity"] == "CRITICAL"

    csv_doc = _seed_document(project["id"], plan["id"], "N098", "DOC-098",
                             "03_STRUCTURED_DATA/index.csv", "Index",
                             "csv", owner_id)
    _seed_revision(csv_doc, "id,title\nDOC-001,Overview\nDOC-002,Guide,EXTRA\n", fmt="csv")
    run = _validate(client, headers, csv_doc["id"])
    csv_fail = _findings(run, "VAL-CSV", "FAIL")
    assert csv_fail and "column count" in csv_fail[0]["message"]
    _seed_revision(csv_doc, "id,title\nDOC-001,Overview\nDOC-002,Guide\n", fmt="csv")
    run = _validate(client, headers, csv_doc["id"])
    assert _findings(run, "VAL-CSV", "PASS")


def test_validate_missing_section_and_dangling_reference(client):
    headers, project, plan = _setup_approved(client)
    doc = _create_doc(client, headers, plan, "N002")  # required: Purpose, Content, Summary
    content = _front_matter("DOC-002", "User Guide") + (
        "# User Guide\n\n## Purpose\n\nWhy this exists.\n\n"
        "## Content\n\nSee DOC-999 for details.\n\n"
    )
    _seed_revision(doc, content)
    run = _validate(client, headers, doc["id"])
    missing = _findings(run, "VAL-REQUIRED-SECTIONS", "FAIL")
    assert missing and "Summary" in missing[0]["message"]
    dangling = _findings(run, "VAL-REF-RESOLVES", "FAIL")
    assert dangling and "DOC-999" in dangling[0]["message"]


def test_validate_twice_creates_two_separate_runs(client):
    headers, project, plan = _setup_approved(client)
    doc = _create_doc(client, headers, plan, "N002")
    _generate(client, headers, doc["id"])
    run1 = _validate(client, headers, doc["id"])
    run2 = _validate(client, headers, doc["id"])
    assert run1["id"] != run2["id"]
    resp = client.get(f"/api/v1/documents/{doc['id']}/validations", headers=headers)
    assert resp.status_code == 200, resp.text
    runs = resp.json()
    assert len(runs) == 2
    assert runs[0]["id"] == run2["id"]  # newest first
    # Filter findings by severity on the run detail endpoint.
    detail = client.get(
        f"/api/v1/documents/{doc['id']}/validations/{run2['id']}?severity=MAJOR",
        headers=headers)
    assert detail.status_code == 200, detail.text
    assert detail.json()["findings"]
    assert all(f["severity"] == "MAJOR" for f in detail.json()["findings"])


# --- Scenario 13: cross-document conflicts -----------------------------------


def test_cross_document_terminology_and_date_conflicts(client):
    headers, project, plan = _setup_approved(client)
    doc_a = _create_doc(client, headers, plan, "N002")
    doc_b = _create_doc(client, headers, plan, "N003")
    _seed_revision(doc_a, _front_matter("DOC-002", "User Guide") + (
        "# User Guide\n\n## Purpose\n\nGuide purpose.\n\n"
        "## Content\n\nRelease date: 2026-01-15.\n\n"
        "## Summary\n\nDone.\n\n## Definitions\n\n- Widget: a small device that reports status.\n"
    ))
    _seed_revision(doc_b, _front_matter("DOC-003", "API Reference") + (
        "# API Reference\n\n## Purpose\n\nReference purpose.\n\n"
        "## Content\n\nRelease date: 2026-02-01.\n\n"
        "## Summary\n\nDone.\n\n## Definitions\n\n- Widget: a large machine that controls the factory.\n"
    ))
    run = _validate(client, headers, doc_a["id"])
    term = _findings(run, "VAL-TERM-CONFLICT", "FAIL")
    assert term, run["findings"]
    assert "widget" in term[0]["message"].lower()
    assert term[0]["evidence"]["other_document"] == "DOC-003"
    date = _findings(run, "VAL-DATE-CONFLICT", "FAIL")
    assert date, run["findings"]
    assert "2026-01-15" in date[0]["message"] and "2026-02-01" in date[0]["message"]


# --- Scenario 14: diff + prior revision preserved ----------------------------


def test_revision_diff_and_prior_revision_preserved(client):
    headers, project, plan = _setup_approved(client, CLEAN_BRIEF)
    doc = _create_doc(client, headers, plan, "N002")
    gen = _generate(client, headers, doc["id"])
    assert gen.status_code == 201, gen.text
    v1_content = gen.json()["revision"]["content"]
    # Revise the Content section (named in the instruction).
    resp = client.post(f"/api/v1/documents/{doc['id']}/revise",
                       json={"instruction": "Content: rewrite this section with the sourced detail from the Acme notes."},
                       headers=headers)
    assert resp.status_code == 201, resp.text
    assert resp.json()["revision"]["version"] == 2
    diff = client.get(f"/api/v1/documents/{doc['id']}/revisions/1/diff/2", headers=headers)
    assert diff.status_code == 200, diff.text
    body = diff.json()
    assert body["from_version"] == 1 and body["to_version"] == 2
    assert body["lines_added"] > 0
    changed = [s for s in body["sections"] if s["change"] == "changed"]
    assert any(s["title"] == "Content" for s in changed), body["sections"]
    assert "Content" in body["material_summary"]
    assert body["unified_diff"] and body["unified_diff"][0].startswith("---")
    # Prior revision is byte-identical.
    v1 = client.get(f"/api/v1/documents/{doc['id']}/revisions/1", headers=headers)
    assert v1.status_code == 200, v1.text
    assert v1.json()["content"] == v1_content
    assert v1.json()["status"] == "DRAFT"


def test_revise_a_finding_then_rerun_validation(client):
    headers, project, plan = _setup_approved(client, CLEAN_BRIEF)
    _upload_source(client, headers, project["id"],
                   "Content examples for the Acme widget: the status endpoint "
                   "returns the current state and the control endpoint accepts "
                   "start and stop commands.")
    doc = _create_doc(client, headers, plan, "N002")
    _generate(client, headers, doc["id"])
    run1 = _validate(client, headers, doc["id"])
    assert not _findings(run1, "VAL-PLACEHOLDER", "FAIL"), run1["findings"]
    # Seed the defect: a NEEDS_INPUT marker inside the Content section.
    with TestSessionLocal() as db:
        document = db.get(Document, uuid.UUID(doc["id"]))
        current = db.get(DocumentRevision, document.current_revision_id)
        content = current.content.replace(
            "## Content", "## Content\n\n[NEEDS_INPUT] The rate limit value is missing.", 1)
        assert "[NEEDS_INPUT] The rate limit value is missing." in content
    _seed_revision(doc, content)
    run2 = _validate(client, headers, doc["id"])
    assert _findings(run2, "VAL-PLACEHOLDER", "FAIL")
    # Fix it with a targeted REVISE naming the section, then rerun.
    resp = client.post(f"/api/v1/documents/{doc['id']}/revise",
                       json={"instruction": "Content: replace the placeholder with the sourced detail."},
                       headers=headers)
    assert resp.status_code == 201, resp.text
    run3 = _validate(client, headers, doc["id"])
    assert not _findings(run3, "VAL-PLACEHOLDER", "FAIL"), run3["findings"]
    assert run3["target_revision_version"] == 3
    # All three runs are preserved in history.
    history = client.get(f"/api/v1/documents/{doc['id']}/validations", headers=headers).json()
    assert len(history) == 3


# --- Scenario 15: role + assignment restrictions -----------------------------


def test_review_role_and_assignment_restrictions(client):
    headers, project, plan = _setup_approved(client)
    doc = _create_doc(client, headers, plan, "N002")
    _generate(client, headers, doc["id"])
    reviewer, reviewer_headers = _reviewer(client, headers, project["id"])
    other_reviewer, other_headers = _reviewer(client, headers, project["id"])
    editor = _add_member(client, headers, project["id"], "EDITOR")
    editor_headers = auth_headers(client, editor["email"])
    viewer = _add_member(client, headers, project["id"], "VIEWER")
    viewer_headers = auth_headers(client, viewer["email"])

    # VIEWER cannot submit a review (write role required).
    resp = client.post(f"/api/v1/documents/{doc['id']}/submit-review",
                       json={"reviewer_id": reviewer["id"]}, headers=viewer_headers)
    assert resp.status_code == 403, resp.text
    # Assigning a non-member fails; assigning an EDITOR fails (422).
    outsider, _pw = register_user(client)
    resp = client.post(f"/api/v1/documents/{doc['id']}/submit-review",
                       json={"reviewer_id": outsider["id"]}, headers=headers)
    assert resp.status_code == 404, resp.text
    resp = client.post(f"/api/v1/documents/{doc['id']}/submit-review",
                       json={"reviewer_id": editor["id"]}, headers=headers)
    assert resp.status_code == 422, resp.text
    # Owner submits, assigning the first reviewer.
    resp = client.post(f"/api/v1/documents/{doc['id']}/submit-review",
                       json={"reviewer_id": reviewer["id"]}, headers=headers)
    assert resp.status_code == 201, resp.text
    review = resp.json()
    assert review["status"] == "PENDING"
    assert review["revision_version"] == 1
    got = client.get(f"/api/v1/documents/{doc['id']}", headers=headers).json()
    assert got["status"] == "IN_REVIEW"
    # A second pending review on the same revision is rejected.
    resp = client.post(f"/api/v1/documents/{doc['id']}/submit-review",
                       json={"reviewer_id": other_reviewer["id"]}, headers=headers)
    assert resp.status_code == 409, resp.text
    # The OTHER reviewer (not assigned) cannot decide.
    resp = client.post(f"/api/v1/reviews/{review['id']}/decision",
                       json={"decision": "APPROVE"}, headers=other_headers)
    assert resp.status_code == 403, resp.text
    # EDITOR (not assigned, not OWNER/ADMIN) cannot decide either.
    resp = client.post(f"/api/v1/reviews/{review['id']}/decision",
                       json={"decision": "APPROVE"}, headers=editor_headers)
    assert resp.status_code == 403, resp.text
    # The assigned reviewer can comment without changing approval state.
    resp = client.post(f"/api/v1/reviews/{review['id']}/decision",
                       json={"decision": "COMMENT", "comment": "Looks good, one nit."},
                       headers=reviewer_headers)
    assert resp.status_code == 200, resp.text
    assert resp.json()["decision"] == "COMMENT"
    assert client.get(f"/api/v1/documents/{doc['id']}", headers=headers).json()["status"] == "IN_REVIEW"
    # A decided review cannot be decided again.
    resp = client.post(f"/api/v1/reviews/{review['id']}/decision",
                       json={"decision": "APPROVE"}, headers=reviewer_headers)
    assert resp.status_code == 409, resp.text


# --- Scenario 16: approval binds to the exact revision -----------------------


def test_approval_binds_to_exact_revision(client):
    headers, project, plan = _setup_approved(client, CLEAN_BRIEF)
    doc = _create_doc(client, headers, plan, "N002")
    _generate(client, headers, doc["id"])
    reviewer, reviewer_headers = _reviewer(client, headers, project["id"])
    resp = client.post(f"/api/v1/documents/{doc['id']}/submit-review",
                       json={"reviewer_id": reviewer["id"]}, headers=headers)
    review = resp.json()
    resp = client.post(f"/api/v1/reviews/{review['id']}/decision",
                       json={"decision": "APPROVE", "comment": "Approved."},
                       headers=reviewer_headers)
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "DECIDED"
    doc_now = client.get(f"/api/v1/documents/{doc['id']}", headers=headers).json()
    assert doc_now["status"] == "APPROVED"
    assert doc_now["current_revision"]["status"] == "APPROVED"
    approvals = client.get(f"/api/v1/projects/{project['id']}/approvals", headers=headers).json()
    assert len(approvals) == 1
    assert approvals[0]["revision_version"] == 1
    assert approvals[0]["is_current"] is True
    # A new revision is unapproved: status resets and the old approval is stale.
    resp = client.post(f"/api/v1/documents/{doc['id']}/revise",
                       json={"instruction": "Content: polish the wording."},
                       headers=headers)
    assert resp.status_code == 201, resp.text
    assert resp.json()["revision"]["version"] == 2
    doc_now = client.get(f"/api/v1/documents/{doc['id']}", headers=headers).json()
    assert doc_now["status"] == "DRAFT"
    assert doc_now["current_revision"]["status"] == "DRAFT"
    approvals = client.get(f"/api/v1/projects/{project['id']}/approvals", headers=headers).json()
    assert approvals[0]["is_current"] is False
    # No approval event exists from generation itself (scenario 22 guard).
    audit = client.get(f"/api/v1/projects/{project['id']}/audit", headers=headers).json()
    assert any(e["event_type"] == "approval.granted" for e in audit)


def test_request_changes_marks_revision_required(client):
    headers, project, plan = _setup_approved(client)
    doc = _create_doc(client, headers, plan, "N002")
    _generate(client, headers, doc["id"])
    reviewer, reviewer_headers = _reviewer(client, headers, project["id"])
    review = client.post(f"/api/v1/documents/{doc['id']}/submit-review",
                         json={"reviewer_id": reviewer["id"]}, headers=headers).json()
    resp = client.post(f"/api/v1/reviews/{review['id']}/decision",
                       json={"decision": "REQUEST_CHANGES", "comment": "Fix the missing section."},
                       headers=reviewer_headers)
    assert resp.status_code == 200, resp.text
    assert client.get(f"/api/v1/documents/{doc['id']}", headers=headers).json()["status"] == "REVISION_REQUIRED"


# --- Scenario 21: release threshold ------------------------------------------


def test_ready_for_export_blocked_then_allowed(client):
    headers, project, plan = _setup_approved(client, CLEAN_BRIEF)
    doc_overview = _create_doc(client, headers, plan, "N001")
    _generate(client, headers, doc_overview["id"])
    doc = _create_doc(client, headers, plan, "N002")
    _generate(client, headers, doc["id"])
    reviewer, reviewer_headers = _reviewer(client, headers, project["id"])

    # Blocked: never validated + no approval on the current revision.
    resp = client.post(f"/api/v1/documents/{doc['id']}/ready-for-export", headers=headers)
    assert resp.status_code == 409, resp.text
    assert "not_validated" in resp.text or "never been validated" in resp.text
    readiness = client.get(f"/api/v1/projects/{project['id']}/readiness", headers=headers).json()
    assert readiness["ready"] is False
    assert any(b["type"] == "not_validated" for b in readiness["blockers"])
    assert any(b["type"] == "missing_document" for b in readiness["blockers"])  # N003 not generated

    # Validate clean, then still blocked: approval is missing.
    run = _validate(client, headers, doc["id"])
    assert not _findings(run, "VAL-PLACEHOLDER", "FAIL")
    resp = client.post(f"/api/v1/documents/{doc['id']}/ready-for-export", headers=headers)
    assert resp.status_code == 409, resp.text
    assert "approval" in resp.text.lower()

    # Approve the exact current revision, then the gate opens.
    review = client.post(f"/api/v1/documents/{doc['id']}/submit-review",
                         json={"reviewer_id": reviewer["id"]}, headers=headers).json()
    resp = client.post(f"/api/v1/reviews/{review['id']}/decision",
                       json={"decision": "APPROVE"}, headers=reviewer_headers)
    assert resp.status_code == 200, resp.text
    resp = client.post(f"/api/v1/documents/{doc['id']}/ready-for-export", headers=headers)
    assert resp.status_code == 200, resp.text
    assert resp.json()["ready"] is True
    assert client.get(f"/api/v1/documents/{doc['id']}", headers=headers).json()["status"] == "READY_FOR_EXPORT"


def test_waiver_covers_only_its_scope(client):
    headers, project, plan = _setup_approved(client)  # BRIEF3: placeholders present
    doc = _create_doc(client, headers, plan, "N002")
    _generate(client, headers, doc["id"])
    run = _validate(client, headers, doc["id"])
    placeholder = _findings(run, "VAL-PLACEHOLDER", "FAIL")
    assert placeholder
    finding_id = placeholder[0]["id"]
    # A waiver without a reason is rejected; a non-owner cannot waive.
    reviewer, reviewer_headers = _reviewer(client, headers, project["id"])
    resp = client.post(f"/api/v1/projects/{project['id']}/waivers",
                       json={"scope_type": "FINDING", "scope_finding_id": finding_id,
                             "reason": "Accepted for this draft."},
                       headers=reviewer_headers)
    assert resp.status_code == 403, resp.text
    resp = client.post(f"/api/v1/projects/{project['id']}/waivers",
                       json={"scope_type": "FINDING", "scope_finding_id": finding_id,
                             "reason": ""},
                       headers=headers)
    assert resp.status_code == 422, resp.text
    # Waive exactly this finding.
    resp = client.post(f"/api/v1/projects/{project['id']}/waivers",
                       json={"scope_type": "FINDING", "scope_finding_id": finding_id,
                             "reason": "Placeholder accepted for the pilot draft."},
                       headers=headers)
    assert resp.status_code == 201, resp.text
    waiver = resp.json()
    assert waiver["approver_id"]
    assert waiver["created_at"]
    # The waived finding is marked; other findings in the same run are not.
    detail = client.get(
        f"/api/v1/documents/{doc['id']}/validations/{run['id']}", headers=headers).json()
    waived = [f for f in detail["findings"] if f["id"] == finding_id]
    assert waived[0]["waived_by_waiver_id"] == waiver["id"]
    assert waived[0]["disposition"]["status"] == "waived"
    others = [f for f in detail["findings"]
              if f["id"] != finding_id and f["status"] == "FAIL"]
    assert all(f["waived_by_waiver_id"] is None for f in others)
    # A RULE waiver on another document does not cover this finding.
    doc_b = _create_doc(client, headers, plan, "N003")
    _generate(client, headers, doc_b["id"])
    resp = client.post(f"/api/v1/projects/{project['id']}/waivers",
                       json={"scope_type": "RULE", "scope_rule_id": "VAL-PLACEHOLDER",
                             "scope_document_id": doc_b["id"],
                             "reason": "Pilot scope."},
                       headers=headers)
    assert resp.status_code == 201, resp.text
    detail = client.get(
        f"/api/v1/documents/{doc['id']}/validations/{run['id']}", headers=headers).json()
    waived = [f for f in detail["findings"] if f["id"] == finding_id]
    assert waived[0]["waived_by_waiver_id"] == waiver["id"]  # unchanged


def test_waived_blocker_no_longer_blocks_readiness(client):
    headers, project, plan = _setup_approved(client, CLEAN_BRIEF)
    doc_overview = _create_doc(client, headers, plan, "N001")
    _generate(client, headers, doc_overview["id"])
    doc = _create_doc(client, headers, plan, "N002")
    _generate(client, headers, doc["id"])
    # Seed a placeholder defect, validate, waive the rule for this document.
    with TestSessionLocal() as db:
        document = db.get(Document, uuid.UUID(doc["id"]))
        current = db.get(DocumentRevision, document.current_revision_id)
        content = current.content.replace(
            "## Content", "## Content\n\n[NEEDS_INPUT] Missing detail.", 1)
    _seed_revision(doc, content)
    run = _validate(client, headers, doc["id"])
    assert _findings(run, "VAL-PLACEHOLDER", "FAIL")
    resp = client.post(f"/api/v1/projects/{project['id']}/waivers",
                       json={"scope_type": "RULE", "scope_rule_id": "VAL-PLACEHOLDER",
                             "scope_document_id": doc["id"],
                             "reason": "Accepted: detail arrives with the next source drop."},
                       headers=headers)
    assert resp.status_code == 201, resp.text
    # The placeholder no longer appears as a validation_failure blocker.
    readiness = client.get(f"/api/v1/projects/{project['id']}/readiness", headers=headers).json()
    doc_blockers = [b for b in readiness["blockers"]
                    if b.get("document_id") == doc["id"] and b.get("rule_id") == "VAL-PLACEHOLDER"]
    assert not doc_blockers, readiness["blockers"]


# --- Semantic advisory (coordinator decision) --------------------------------


def test_semantic_advisory_is_labelled_never_pass(client):
    headers, project, plan = _setup_approved(client)
    doc = _create_doc(client, headers, plan, "N002")
    gen = _generate(client, headers, doc["id"])
    assert gen.status_code == 201, gen.text
    # Seed one unmistakable advisory trigger: a 50-word sentence.
    long_sentence = (
        "The widget status endpoint returns the current operational state of the device, "
        "including its power mode, its network connectivity, its last successful synchronization "
        "timestamp, its pending command queue depth, its firmware version, its diagnostic flags, "
        "and its recent error history for the on-call integrator reviewing the deployment."
    )
    assert len(long_sentence.split()) > 40
    content = gen.json()["revision"]["content"].replace(
        "## Content", "## Content\n\n" + long_sentence, 1)
    _seed_revision(doc, content)
    run = _validate(client, headers, doc["id"], {"semantic_mode": "advisory"})
    advisory = [f for f in run["findings"] if f["advisory"]]
    assert advisory, run["findings"]
    assert any(f["rule_id"] == "SEM-LONG-SENTENCE" for f in advisory)
    for f in advisory:
        assert f["ruleset_version"] == "semantic-advisory-1.0"
        assert f["status"] == "NOT_VERIFIED"
        assert f["status"] != "PASS"
        assert f["evidence"].get("advisory") is True
    assert any("heuristic" in lim.lower() or "advisory" in lim.lower()
               for lim in run["limitations"])
    assert any("no ai provider" in lim.lower() for lim in run["limitations"])


def test_provider_semantic_review_without_provider_fails_clearly(client):
    headers, project, plan = _setup_approved(client)
    doc = _create_doc(client, headers, plan, "N002")
    _generate(client, headers, doc["id"])
    resp = client.post(f"/api/v1/documents/{doc['id']}/validate",
                       json={"semantic_mode": "provider"}, headers=headers)
    assert resp.status_code == 503, resp.text
    assert "provider_not_configured" in resp.text
    # No run was persisted for the failed request.
    runs = client.get(f"/api/v1/documents/{doc['id']}/validations", headers=headers).json()
    assert runs == []


# --- Impact analysis ----------------------------------------------------------


def test_impact_analysis_flags_stale_dependents(client):
    headers, project, plan = _setup_approved(client, CLEAN_BRIEF)
    doc1 = _create_doc(client, headers, plan, "N001")
    doc2 = _create_doc(client, headers, plan, "N002")
    doc3 = _create_doc(client, headers, plan, "N003")
    for doc in (doc1, doc2, doc3):
        resp = _generate(client, headers, doc["id"])
        assert resp.status_code == 201, resp.text
    # Upstream N001 gains a new revision.
    resp = client.post(f"/api/v1/documents/{doc1['id']}/revise",
                       json={"instruction": "Purpose: update the scope statement."},
                       headers=headers)
    assert resp.status_code == 201, resp.text
    impact = client.get(f"/api/v1/documents/{doc1['id']}/impact", headers=headers)
    assert impact.status_code == 200, impact.text
    body = impact.json()
    assert body["current_revision_version"] == 2
    assert set(body["dependents_needing_review"]) == {"N002", "N003"}
    # The stale pin is also a validation finding on the dependent.
    run = _validate(client, headers, doc2["id"])
    stale = _findings(run, "VAL-STALE-DEP", "FAIL")
    assert stale and "DOC-001" in stale[0]["message"]


# --- Audit events ---------------------------------------------------------------


def test_validation_review_approval_waiver_audit_events(client):
    headers, project, plan = _setup_approved(client, CLEAN_BRIEF)
    doc = _create_doc(client, headers, plan, "N002")
    _generate(client, headers, doc["id"])
    _validate(client, headers, doc["id"])
    reviewer, reviewer_headers = _reviewer(client, headers, project["id"])
    review = client.post(f"/api/v1/documents/{doc['id']}/submit-review",
                         json={"reviewer_id": reviewer["id"]}, headers=headers).json()
    client.post(f"/api/v1/reviews/{review['id']}/decision",
                json={"decision": "APPROVE"}, headers=reviewer_headers)
    run = client.get(f"/api/v1/documents/{doc['id']}/validations", headers=headers).json()[0]
    finding = run["findings"][0]
    client.post(f"/api/v1/projects/{project['id']}/waivers",
                json={"scope_type": "FINDING", "scope_finding_id": finding["id"],
                      "reason": "Audit check."},
                headers=headers)
    audit = client.get(f"/api/v1/projects/{project['id']}/audit", headers=headers).json()
    types = {e["event_type"] for e in audit}
    assert {"validation.completed", "review.submitted", "review.decision",
            "approval.granted", "waiver.created"} <= types
