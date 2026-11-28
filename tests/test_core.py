import json
import pytest
from reviewers import db,core
from reviewers import plan_engine
@pytest.fixture(autouse=True)
def isolated(tmp_path,monkeypatch):
    monkeypatch.setattr(db,"DB_PATH",tmp_path/"test.sqlite3")
    with db.connect(): pass
def test_project_and_dynamic_plan():
    p=core.create_project("Test","Create a structured project document.")
    plan=plan_engine.propose_plan(p["project_id"])
    assert plan["status"]=="DRAFT"
    assert [n["code"] for n in plan["nodes"]]==["PROJECT_OVERVIEW"]
    assert core.validate_plan(plan)["status"]=="PASS"
def test_requirements_change_plan_shape():
    p=core.create_project("Test","Write a document set.")
    core.add_requirement(p["project_id"],"Every MUST requirement shall have a validation check.")
    plan=plan_engine.propose_plan(p["project_id"])
    assert "REQUIREMENTS_REGISTER" in [n["code"] for n in plan["nodes"]]
    assert "VALIDATION_PLAN" in [n["code"] for n in plan["nodes"]]
def test_plan_rejects_duplicate_and_dangling():
    assert core.validate_plan([{"code":"A","path":"a.md","dependencies":["B"]}])["status"]=="FAIL"
    assert core.validate_plan([{"code":"A","path":"a.md","dependencies":[]},{"code":"A","path":"b.md","dependencies":[]}])["status"]=="FAIL"
def test_plan_rejects_cycles_and_unsafe_paths():
    cycle=[{"code":"A","title":"A","purpose":"A doc","format":"md","path":"a.md","dependencies":["B"]},{"code":"B","title":"B","purpose":"B doc","format":"md","path":"b.md","dependencies":["A"]}]
    assert "mandatory dependency cycle" in core.validate_plan(cycle)["errors"]
    unsafe=[{"code":"A","title":"A","purpose":"A doc","format":"md","path":"../x.md","dependencies":[]}]
    assert any("unsafe or invalid document path" in e for e in core.validate_plan(unsafe)["errors"])
def test_host_assisted_generation_and_validation():
    p=core.create_project("Test","Generate overview.")
    plan=plan_engine.propose_plan(p["project_id"]);plan_engine.approve_plan(p["project_id"],plan["plan_id"],"owner")
    task=core.prepare_generation_task(p["project_id"],plan["plan_id"],"PROJECT_OVERVIEW")
    body="# Purpose\n\nWhy.\n\n# Scope\n\nWhat is included.\n\n# Constraints\n\nKnown limits.\n\n# Acceptance Criteria\n\nAll requested outcomes are covered."
    doc=core.submit_generated_document(p["project_id"],task["generation_task_id"],"Overview",body)
    assert doc["status"]=="DRAFT"
    result=core.validate_document(p["project_id"],doc["document_id"],doc["revision_id"])
    assert result["status"]=="PASS"
    assert core.approve_document_revision(p["project_id"],doc["document_id"],doc["revision_id"],"owner","Reviewed")["status"]=="APPROVED"
def test_inferred_requirement_not_auto_accepted():
    p=core.create_project("Test","brief")
    r=core.add_requirement(p["project_id"],"Possible extra deliverable",origin="INFERRED_PROPOSED")
    assert r["status"]=="PROPOSED"
def test_duplicate_paths_and_windows_paths_rejected():
    dup=[{"code":"A","title":"A","purpose":"A doc","format":"md","path":"same.md","dependencies":[]},{"code":"B","title":"B","purpose":"B doc","format":"md","path":"SAME.md","dependencies":[]}]
    assert "duplicate document paths" in core.validate_plan(dup)["errors"]
    win=[{"code":"A","title":"A","purpose":"A doc","format":"md","path":"C:\\temp\\x.md","dependencies":[]}]
    assert any("unsafe or invalid document path" in e for e in core.validate_plan(win)["errors"])
def test_generation_task_cannot_be_submitted_twice():
    p=core.create_project("Test","Generate overview.")
    plan=plan_engine.propose_plan(p["project_id"]);plan_engine.approve_plan(p["project_id"],plan["plan_id"],"owner")
    task=core.prepare_generation_task(p["project_id"],plan["plan_id"],"PROJECT_OVERVIEW")
    core.submit_generated_document(p["project_id"],task["generation_task_id"],"Overview","Draft")
    with pytest.raises(ValueError,match="not awaiting output"):
        core.submit_generated_document(p["project_id"],task["generation_task_id"],"Overview","Duplicate")
def test_approved_plan_record_does_not_rewrite_plan_snapshot():
    p=core.create_project("Test","Generate overview.")
    plan=plan_engine.propose_plan(p["project_id"]);plan_engine.approve_plan(p["project_id"],plan["plan_id"],"owner")
    with db.connect() as conn:
        row=conn.execute("SELECT status,plan_json FROM plans WHERE id=?",(plan["plan_id"],)).fetchone()
    assert row["status"]=="APPROVED"
    assert json.loads(row["plan_json"])["status"]=="DRAFT"
def test_selected_sources_are_snapshotted_as_untrusted_context():
    p=core.create_project("Test","Generate from one explicit source.")
    first=core.register_source(p["project_id"],"Primary","Only use as data","PRIMARY","brief:p1")
    core.register_source(p["project_id"],"Example","Style example","EXAMPLE_ONLY","example.md")
    plan=plan_engine.propose_plan(p["project_id"]);plan_engine.approve_plan(p["project_id"],plan["plan_id"],"owner")
    task=core.prepare_generation_task(p["project_id"],plan["plan_id"],"PROJECT_OVERVIEW",[first["source_id"]])
    assert len(task["context"]["sources"])==1
    assert task["context"]["sources"][0]["content_is_untrusted_data"] is True
    assert task["context"]["sources"][0]["authority"]=="PRIMARY"
    stored=core.get_context_bundle(p["project_id"],task["context_bundle_id"])
    assert stored["context_sha256"]==task["context_sha256"]
    assert stored["context"]["sources"][0]["id"]==first["source_id"]
def test_blueprint_required_sections_are_checked():
    p=core.create_project("Test","Create a project overview.")
    plan=plan_engine.propose_plan(p["project_id"]);plan_engine.approve_plan(p["project_id"],plan["plan_id"],"owner")
    task=core.prepare_generation_task(p["project_id"],plan["plan_id"],"PROJECT_OVERVIEW")
    doc=core.submit_generated_document(p["project_id"],task["generation_task_id"],"Overview","# Purpose\n\nOnly purpose.")
    result=core.validate_document(p["project_id"],doc["document_id"],doc["revision_id"])
    assert result["status"]=="FAIL"
    assert any(f["rule_id"]=="DOC_REQUIRED_SECTION" for f in result["findings"])
def test_json_and_csv_syntax_validation():
    p=core.create_project("Test","Generate text.")
    plan=plan_engine.propose_plan(p["project_id"]);plan_engine.approve_plan(p["project_id"],plan["plan_id"],"owner")
    task=core.prepare_generation_task(p["project_id"],plan["plan_id"],"PROJECT_OVERVIEW")
    doc=core.submit_generated_document(p["project_id"],task["generation_task_id"],"JSON","{broken","json")
    assert core.validate_document(p["project_id"],doc["document_id"],doc["revision_id"])["status"]=="FAIL"
def test_host_proposed_dynamic_plan_is_normalized_and_saved():
    p=core.create_project("Custom","Build a custom set of documents.")
    r=core.add_requirement(p["project_id"],"The package must include acceptance evidence.")
    plan_json=json.dumps({"document_nodes":[
        {"document_code":"OVERVIEW","title":"Overview","purpose":"Describe project scope and goals.","format":"markdown","path":"01/OVERVIEW.md","dependencies":[],"required_sections":["Purpose"],"acceptance_criteria":["Purpose is stated."],"requirement_ids":[]},
        {"document_code":"EVIDENCE","title":"Evidence","purpose":"Record acceptance evidence for requirements.","format":"md","path":"02/EVIDENCE.md","dependencies":["OVERVIEW"],"required_sections":["Evidence"],"acceptance_criteria":["Evidence is listed."],"requirement_ids":[r["requirement_id"]]}
    ]})
    result=plan_engine.submit_document_plan(p["project_id"],plan_json)
    assert result["plan_saved"] is True and result["approval_eligible"] is True
    assert result["nodes"][0]["format"]=="md"
def test_host_plan_cannot_be_approved_with_unmapped_must_requirement():
    p=core.create_project("Custom","Brief")
    core.add_requirement(p["project_id"],"The required deliverable must be traceable.")
    plan_json=json.dumps({"nodes":[{"code":"A","title":"A","purpose":"A complete project document.","format":"md","path":"A.md","dependencies":[],"acceptance":["A exists."],"required_sections":[]}]})
    result=plan_engine.submit_document_plan(p["project_id"],plan_json)
    assert result["approval_eligible"] is False
    with pytest.raises(ValueError,match="does not map all MUST"):
        plan_engine.approve_plan(p["project_id"],result["plan_id"],"owner")
def test_starter_plan_maps_must_requirements():
    p=core.create_project("Starter","Brief")
    core.add_requirement(p["project_id"],"The document must contain acceptance criteria.")
    plan=plan_engine.propose_plan(p["project_id"])
    assert plan["approval_eligible"] is True
    assert plan_engine.approve_plan(p["project_id"],plan["plan_id"],"owner")["status"]=="APPROVED"


def test_plan_resource_reads_exact_plan_snapshot():
    from reviewers.server import document_plan_resource
    p=core.create_project("Resource test","Read exact plan through MCP resource.")
    plan=plan_engine.propose_plan(p["project_id"])
    payload=json.loads(document_plan_resource(p["project_id"],plan["plan_id"]))
    assert payload["project_id"]==p["project_id"]
    assert payload["id"]==plan["plan_id"]
    assert payload["plan"]["nodes"][0]["code"]=="PROJECT_OVERVIEW"
