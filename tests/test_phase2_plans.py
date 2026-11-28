"""Fase 2 tests (spec section 16 scenarios 4, 5, 6, 7 + extras).

- Scenario 4: propose a document plan from a brief (deterministic).
- Scenario 5: duplicate document paths and IDs are detected.
- Scenario 6: missing dependencies and dependency cycles are detected.
- Scenario 7: approve a plan and prevent silent mutation of the
  approved revision (edits -> 409; change -> new revision via revise).
Extras: edit-then-approve on a DRAFT; missing requested deliverable
blocks approval; approval by an unauthorized role -> 403; project
isolation for plans; audit events for plan actions; impact report.
"""

from app.domain import rules
from app.domain.rules import DependencyInput, NodeInput
from tests.conftest import make_project, make_user, register_user

BRIEF = {
    "free_text": "Build a technical API specification and user guide for the Acme widget system.",
    "purpose": "Document the Acme widget API for integrators.",
    "audience": "Software integrators",
    "required_deliverables": ["User Guide", "API Reference"],
    "formats": ["markdown"],
    "acceptance_criteria": ["Every endpoint is documented with an example."],
}


def _save_brief(client, headers, pid, payload=None):
    resp = client.post(f"/api/v1/projects/{pid}/brief", json=payload or BRIEF, headers=headers)
    assert resp.status_code == 201, resp.text
    return resp.json()


def _propose(client, headers, pid, payload=None):
    resp = client.post(
        f"/api/v1/projects/{pid}/document-plans/propose",
        json=payload or {}, headers=headers,
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def _setup(client, brief_payload=None):
    _, headers = make_user(client)
    project = make_project(client, headers)
    _save_brief(client, headers, project["id"], brief_payload)
    return headers, project


def _add_member(client, owner_headers, pid, role):
    user, _pw = register_user(client)
    resp = client.post(
        f"/api/v1/projects/{pid}/members",
        json={"user_id": user["id"], "role": role}, headers=owner_headers,
    )
    assert resp.status_code == 201, resp.text
    return user


def _node(plan, node_id):
    return next(n for n in plan["nodes"] if n["node_id"] == node_id)


# --- Scenario 4: propose plan from a brief ---------------------------------


def test_propose_plan_from_brief(client):
    headers, project = _setup(client)
    plan = _propose(client, headers, project["id"])

    assert plan["status"] == "DRAFT"
    assert plan["version"] == 1
    assert plan["brief_revision_id"] is not None
    assert plan["requested_deliverables"] == ["User Guide", "API Reference"]
    # Overview (primary) + one node per explicitly requested deliverable.
    titles = [n["title"] for n in plan["nodes"]]
    assert titles == ["Project Overview", "User Guide", "API Reference"]
    assert [n["node_id"] for n in plan["nodes"]] == ["N001", "N002", "N003"]
    assert [n["document_id"] for n in plan["nodes"]] == ["DOC-001", "DOC-002", "DOC-003"]
    assert len({n["path"] for n in plan["nodes"]}) == 3
    for node in plan["nodes"]:
        assert node["purpose"], node
        assert node["intended_reader"] == "Software integrators"
        assert node["format"] == "markdown"
        assert node["required_sections"], node
        assert node["acceptance_criteria"], node
        assert node["rationale"], node
    # Deliverables depend on the overview (mandatory).
    assert {(d["source_node_id"], d["target_node_id"]) for d in plan["dependencies"]} == {
        ("N002", "N001"), ("N003", "N001"),
    }
    assert all(d["mandatory"] for d in plan["dependencies"])
    # Summary + validation are returned with the proposal.
    assert plan["summary"]["node_count"] == 3
    assert plan["summary"]["required_count"] == 3
    assert plan["summary"]["dependency_count"] == 2
    assert plan["validation"]["valid"] is True
    assert plan["validation"]["error_count"] == 0
    # Project moved to PLAN_DRAFT.
    got = client.get(f"/api/v1/projects/{project['id']}", headers=headers)
    assert got.json()["state"] == "PLAN_DRAFT"


def test_propose_is_deterministic_and_category_derived(client):
    # Same brief, two projects -> identical tree (except ids/versions).
    _, h1 = make_user(client)
    p1 = make_project(client, h1)
    _save_brief(client, h1, p1["id"])
    _, h2 = make_user(client)
    p2 = make_project(client, h2)
    _save_brief(client, h2, p2["id"])
    plan1 = _propose(client, h1, p1["id"])
    plan2 = _propose(client, h2, p2["id"])
    key = lambda p: [(n["node_id"], n["title"], n["path"]) for n in p["nodes"]]
    assert key(plan1) == key(plan2)
    assert plan1["category"] == plan2["category"] == "technical"

    # No explicit deliverables -> category templates supply supporting docs.
    headers, project = _setup(client, {
        "free_text": "Write a technical specification for the Acme widget system.",
        "audience": "Engineers",
    })
    plan = _propose(client, headers, project["id"])
    assert plan["category"] == "technical"
    assert [n["title"] for n in plan["nodes"]] == [
        "Project Overview", "Technical Specification",
        "Implementation Guide", "Reference",
    ]
    assert all(n["inferred"] for n in plan["nodes"][1:])


def test_propose_without_brief_is_rejected(client):
    _, headers = make_user(client)
    project = make_project(client, headers)
    resp = client.post(
        f"/api/v1/projects/{project['id']}/document-plans/propose",
        json={}, headers=headers,
    )
    assert resp.status_code == 422
    assert "brief" in resp.json()["error"]["message"].lower()


# --- Scenario 5: duplicate paths and IDs -----------------------------------


def test_duplicate_node_id_path_document_id_rejected_on_add(client):
    headers, project = _setup(client)
    plan = _propose(client, headers, project["id"])
    url = f"/api/v1/document-plans/{plan['id']}/nodes"
    base = {
        "node_id": "N009", "document_id": "DOC-009",
        "path": "01_CORE_DOCUMENTS/extra.md", "title": "Extra",
        "purpose": "Extra doc.", "intended_reader": "Team",
        "required_sections": ["Content"], "acceptance_criteria": ["Present."],
    }
    assert client.post(url, json=base, headers=headers).status_code == 201
    dup_id = {**base, "node_id": "N009", "document_id": "DOC-010", "path": "01_CORE_DOCUMENTS/other.md"}
    assert client.post(url, json=dup_id, headers=headers).status_code == 409
    dup_path = {**base, "node_id": "N010", "document_id": "DOC-010", "path": "01_CORE_DOCUMENTS/extra.md"}
    assert client.post(url, json=dup_path, headers=headers).status_code == 409
    dup_doc = {**base, "node_id": "N010", "document_id": "DOC-009", "path": "01_CORE_DOCUMENTS/other.md"}
    assert client.post(url, json=dup_doc, headers=headers).status_code == 409


def test_rule_engine_detects_duplicate_ids_and_paths():
    nodes = [
        NodeInput(node_id="N001", document_id="DOC-001", path="a.md", title="A",
                  purpose="p", intended_reader="r", required_sections=["S"],
                  acceptance_criteria=["c"]),
        NodeInput(node_id="N001", document_id="DOC-001", path="a.md", title="B",
                  purpose="p", intended_reader="r", required_sections=["S"],
                  acceptance_criteria=["c"]),
    ]
    findings = rules.validate_plan(nodes, [])
    rule_ids = {f.rule_id for f in findings if f.status == "FAIL"}
    assert {"PLAN-DUP-ID", "PLAN-DUP-DOCID", "PLAN-DUP-PATH"} <= rule_ids
    assert rules.plan_is_valid(findings) is False


# --- Scenario 6: missing dependencies and cycles ---------------------------


def test_missing_mandatory_dependency_blocks_approval(client):
    headers, project = _setup(client)
    plan = _propose(client, headers, project["id"])
    pid = plan["id"]
    resp = client.post(f"/api/v1/document-plans/{pid}/dependencies", json={
        "source_node_id": "N002", "target_node_id": "N999",
        "type": "REQUIRES", "mandatory": True, "reason": "Needs a missing doc.",
    }, headers=headers)
    assert resp.status_code == 201, resp.text

    validation = client.post(f"/api/v1/document-plans/{pid}/validate", json={}, headers=headers)
    assert validation.status_code == 200
    assert validation.json()["valid"] is False
    fails = [f for f in validation.json()["findings"] if f["status"] == "FAIL"]
    assert any(f["rule_id"] == "PLAN-DANGLING-DEP" for f in fails)

    approve = client.post(f"/api/v1/document-plans/{pid}/approve", json={}, headers=headers)
    assert approve.status_code == 422
    assert "validation failed" in approve.json()["error"]["message"]


def test_dependency_cycle_detected_but_iterative_cycle_allowed(client):
    headers, project = _setup(client)
    plan = _propose(client, headers, project["id"])
    pid = plan["id"]
    dep_url = f"/api/v1/document-plans/{pid}/dependencies"

    # N001 -> N002 (REQUIRES) closes a cycle: N002 already requires N001.
    resp = client.post(dep_url, json={
        "source_node_id": "N001", "target_node_id": "N002",
        "type": "REQUIRES", "mandatory": True, "reason": "Cycle.",
    }, headers=headers)
    assert resp.status_code == 201, resp.text
    validation = client.post(f"/api/v1/document-plans/{pid}/validate", json={}, headers=headers).json()
    assert validation["valid"] is False
    assert any(f["rule_id"] == "PLAN-CYCLE" for f in validation["findings"] if f["status"] == "FAIL")

    # Remove the REQUIRES edge; an explicitly declared ITERATIVE loop is allowed.
    dep_id = next(
        d["id"] for d in client.get(f"/api/v1/document-plans/{pid}", headers=headers).json()["dependencies"]
        if d["source_node_id"] == "N001" and d["target_node_id"] == "N002"
    )
    assert client.delete(f"/api/v1/document-plans/{pid}/dependencies/{dep_id}", headers=headers).status_code == 204
    for src, tgt in (("N002", "N003"), ("N003", "N002")):
        r = client.post(dep_url, json={
            "source_node_id": src, "target_node_id": tgt,
            "type": "ITERATIVE", "mandatory": False, "reason": "Declared iteration loop.",
        }, headers=headers)
        assert r.status_code == 201, r.text
    validation = client.post(f"/api/v1/document-plans/{pid}/validate", json={}, headers=headers).json()
    assert validation["valid"] is True
    assert any(f["rule_id"] == "PLAN-CYCLE-ITERATIVE" for f in validation["findings"])
    assert validation["warning_count"] >= 1


def test_missing_requested_deliverable_blocks_approval(client):
    headers, project = _setup(client)
    plan = _propose(client, headers, project["id"])
    pid = plan["id"]
    # Delete the node that covers "API Reference".
    assert client.delete(f"/api/v1/document-plans/{pid}/nodes/N003", headers=headers).status_code == 204
    validation = client.post(f"/api/v1/document-plans/{pid}/validate", json={}, headers=headers).json()
    assert validation["valid"] is False
    assert any(f["rule_id"] == "PLAN-MISSING-DELIVERABLE" for f in validation["findings"] if f["status"] == "FAIL")
    assert client.post(f"/api/v1/document-plans/{pid}/approve", json={}, headers=headers).status_code == 422


# --- Scenario 7: approve + freeze; edit -> new revision --------------------


def test_approve_freezes_plan_and_revise_creates_new_version(client):
    headers, project = _setup(client)
    plan = _propose(client, headers, project["id"])
    pid = plan["id"]

    approved = client.post(f"/api/v1/document-plans/{pid}/approve", json={}, headers=headers)
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "APPROVED"
    assert approved.json()["approved_by_id"] is not None
    assert approved.json()["approved_at"] is not None
    got = client.get(f"/api/v1/projects/{project['id']}", headers=headers)
    assert got.json()["state"] == "PLAN_APPROVED"

    # Every mutation of the approved plan is rejected with a clear error.
    for method, url, payload in [
        ("patch", f"/api/v1/document-plans/{pid}/nodes/N002", {"title": "Sneaky edit"}),
        ("post", f"/api/v1/document-plans/{pid}/nodes", {
            "node_id": "N009", "document_id": "DOC-009", "path": "x.md", "title": "X"}),
        ("delete", f"/api/v1/document-plans/{pid}/nodes/N002", None),
        ("patch", f"/api/v1/document-plans/{pid}", {"title": "Sneaky title"}),
        ("post", f"/api/v1/document-plans/{pid}/dependencies", {
            "source_node_id": "N002", "target_node_id": "N003"}),
    ]:
        resp = (
            client.delete(url, headers=headers)
            if method == "delete"
            else getattr(client, method)(url, json=payload, headers=headers)
        )
        assert resp.status_code == 409, (method, url, resp.text)
        assert "immutable" in resp.json()["error"]["message"].lower()
    # Re-approving is also rejected.
    assert client.post(f"/api/v1/document-plans/{pid}/approve", json={}, headers=headers).status_code == 409

    # Revise: new DRAFT v2 copying the tree; the approved v1 stays frozen.
    revised = client.post(f"/api/v1/document-plans/{pid}/revise", json={}, headers=headers)
    assert revised.status_code == 201, revised.text
    v2 = revised.json()
    assert v2["version"] == 2
    assert v2["status"] == "DRAFT"
    assert v2["supersedes_id"] == pid
    assert len(v2["nodes"]) == 3

    # Edit the DRAFT v2, then approve it; v1 becomes SUPERSEDED.
    edited = client.patch(
        f"/api/v1/document-plans/{v2['id']}/nodes/N002",
        json={"title": "User Guide (revised)", "purpose": "Revised purpose."},
        headers=headers,
    )
    assert edited.status_code == 200, edited.text
    assert edited.json()["title"] == "User Guide (revised)"
    approved2 = client.post(f"/api/v1/document-plans/{v2['id']}/approve", json={}, headers=headers)
    assert approved2.status_code == 200, approved2.text
    assert approved2.json()["status"] == "APPROVED"
    old = client.get(f"/api/v1/document-plans/{pid}", headers=headers).json()
    assert old["status"] == "SUPERSEDED"

    # Impact report: v2 changed N002; N003 does not depend on N002, so
    # no dependent is affected — but the changed node is listed.
    impact = client.get(f"/api/v1/document-plans/{v2['id']}/impact", headers=headers).json()
    assert impact["compared_to_version"] == 1
    assert impact["changed_nodes"] == ["N002"]
    assert impact["added_nodes"] == [] and impact["removed_nodes"] == []


def test_edit_node_in_draft_then_approve(client):
    headers, project = _setup(client)
    plan = _propose(client, headers, project["id"])
    pid = plan["id"]

    moved = client.post(f"/api/v1/document-plans/{pid}/nodes/N003/move", json={
        "parent_node_id": "N002", "sort_order": 5,
    }, headers=headers)
    assert moved.status_code == 200, moved.text
    assert moved.json()["parent_node_id"] == "N002"
    assert moved.json()["sort_order"] == 5

    updated = client.patch(f"/api/v1/document-plans/{pid}", json={
        "title": "Acme Docs — Plan v1",
    }, headers=headers)
    assert updated.status_code == 200
    assert updated.json()["title"] == "Acme Docs — Plan v1"

    # Change history records the edits.
    history = client.get(f"/api/v1/document-plans/{pid}/history", headers=headers).json()
    actions = [h["action"] for h in history]
    assert "plan.proposed" in actions
    assert "node.moved" in actions and "plan.updated" in actions

    assert client.post(f"/api/v1/document-plans/{pid}/approve", json={}, headers=headers).status_code == 200


def test_approve_forbidden_for_editor_and_viewer(client):
    headers, project = _setup(client)
    plan = _propose(client, headers, project["id"])
    pid = project["id"]
    editor = _add_member(client, headers, pid, "EDITOR")
    # Log the editor in with its own credentials.
    from tests.conftest import auth_headers
    editor_headers = auth_headers(client, editor["email"])
    assert client.post(f"/api/v1/document-plans/{plan['id']}/approve", json={}, headers=editor_headers).status_code == 403
    # EDITOR may still edit the DRAFT, but not approve it.
    assert client.patch(
        f"/api/v1/document-plans/{plan['id']}/nodes/N002",
        json={"purpose": "Editor edit."}, headers=editor_headers,
    ).status_code == 200
    viewer = _add_member(client, headers, pid, "VIEWER")
    viewer_headers = auth_headers(client, viewer["email"])
    assert client.post(
        f"/api/v1/projects/{pid}/document-plans/propose", json={}, headers=viewer_headers,
    ).status_code == 403
    assert client.post(f"/api/v1/document-plans/{plan['id']}/approve", json={}, headers=viewer_headers).status_code == 403


def test_plan_isolation_across_projects(client):
    headers, project = _setup(client)
    plan = _propose(client, headers, project["id"])
    # A different user, member of another project only, sees 404.
    _, other_headers = make_user(client)
    other_project = make_project(client, other_headers)
    assert client.get(f"/api/v1/document-plans/{plan['id']}", headers=other_headers).status_code == 404
    assert client.post(f"/api/v1/document-plans/{plan['id']}/approve", json={}, headers=other_headers).status_code == 404
    # Plans are listed per project only.
    mine = client.get(f"/api/v1/projects/{project['id']}/document-plans", headers=headers).json()
    assert [p["id"] for p in mine] == [plan["id"]]
    theirs = client.get(f"/api/v1/projects/{other_project['id']}/document-plans", headers=other_headers).json()
    assert theirs == []


def test_plan_audit_events_recorded(client):
    headers, project = _setup(client)
    plan = _propose(client, headers, project["id"])
    client.post(f"/api/v1/document-plans/{plan['id']}/approve", json={}, headers=headers)
    events = client.get(f"/api/v1/projects/{project['id']}/audit", headers=headers).json()
    types = [e["event_type"] for e in events]
    assert "plan.proposed" in types
    assert "plan.approved" in types


def test_validation_catches_missing_required_fields(client):
    headers, project = _setup(client)
    plan = _propose(client, headers, project["id"])
    pid = plan["id"]
    # Add a node with no purpose / sections / acceptance criteria.
    resp = client.post(f"/api/v1/document-plans/{pid}/nodes", json={
        "node_id": "N009", "document_id": "DOC-009",
        "path": "01_CORE_DOCUMENTS/bare.md", "title": "Bare Doc",
    }, headers=headers)
    assert resp.status_code == 201, resp.text
    validation = client.post(f"/api/v1/document-plans/{pid}/validate", json={}, headers=headers).json()
    assert validation["valid"] is False
    rule_ids = {f["rule_id"] for f in validation["findings"] if f["status"] == "FAIL"}
    assert {"PLAN-MISSING-PURPOSE", "PLAN-MISSING-SECTIONS", "PLAN-MISSING-ACCEPTANCE"} <= rule_ids
    assert client.post(f"/api/v1/document-plans/{pid}/approve", json={}, headers=headers).status_code == 422
