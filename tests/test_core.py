import json
import pytest
from reviewers import db,core
@pytest.fixture(autouse=True)
def isolated(tmp_path,monkeypatch):
    monkeypatch.setattr(db,"DB_PATH",tmp_path/"test.sqlite3")
    with db.connect(): pass
def test_project_and_dynamic_plan():
    p=core.create_project("Test","Create a structured project document.")
    plan=core.propose_plan(p["project_id"])
    assert plan["status"]=="DRAFT"
    assert [n["code"] for n in plan["nodes"]]==["PROJECT_OVERVIEW"]
    assert core.validate_plan(plan)["status"]=="PASS"
def test_requirements_change_plan_shape():
    p=core.create_project("Test","Write a document set.")
    core.add_requirement(p["project_id"],"Every MUST requirement shall have a validation check.")
    plan=core.propose_plan(p["project_id"])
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
    plan=core.propose_plan(p["project_id"]); core.approve_plan(p["project_id"],plan["plan_id"],"owner")
    task=core.prepare_generation_task(p["project_id"],plan["plan_id"],"PROJECT_OVERVIEW")
    body="# Purpose\n\nWhy.\n\n# Scope\n\nWhat is included.\n\n# Constraints\n\nKnown limits.\n\n# Acceptance Criteria\n\nAll requested outcomes are covered."
    doc=core.submit_generated_document(p["project_id"],task["generation_task_id"],"Overview",body)
    assert doc["status"]=="DRAFT"
    result=core.validate_document(p["project_id"],doc["document_id"],doc["revision_id"])
    assert result["status"]=="PASS"
    approved=core.approve_document_revision(p["project_id"],doc["document_id"],doc["revision_id"],"owner","Reviewed")
    assert approved["status"]=="APPROVED"
def test_inferred_requirement_not_auto_accepted():
    p=core.create_project("Test","brief")
    r=core.add_requirement(p["project_id"],"Possible extra deliverable",origin="INFERRED_PROPOSED")
    assert r["status"]=="PROPOSED"
def test_duplicate_paths_and_windows_paths_rejected():
    duplicate=[{"code":"A","title":"A","purpose":"A doc","format":"md","path":"same.md","dependencies":[]},{"code":"B","title":"B","purpose":"B doc","format":"md","path":"SAME.md","dependencies":[]}]
    assert "duplicate document paths" in core.validate_plan(duplicate)["errors"]
    windows=[{"code":"A","title":"A","purpose":"A doc","format":"md","path":"C:\\temp\\x.md","dependencies":[]}]
    assert any("unsafe or invalid document path" in e for e in core.validate_plan(windows)["errors"])
def test_generation_task_cannot_be_submitted_twice():
    p=core.create_project("Test","Generate overview.")
    plan=core.propose_plan(p["project_id"]);core.approve_plan(p["project_id"],plan["plan_id"],"owner")
    task=core.prepare_generation_task(p["project_id"],plan["plan_id"],"PROJECT_OVERVIEW")
    core.submit_generated_document(p["project_id"],task["generation_task_id"],"Overview","Draft")
    with pytest.raises(ValueError,match="not awaiting output"):
        core.submit_generated_document(p["project_id"],task["generation_task_id"],"Overview","Duplicate")
def test_approved_plan_record_does_not_rewrite_plan_snapshot():
    p=core.create_project("Test","Generate overview.")
    plan=core.propose_plan(p["project_id"]);core.approve_plan(p["project_id"],plan["plan_id"],"owner")
    with db.connect() as conn:
        row=conn.execute("SELECT status,plan_json FROM plans WHERE id=?",(plan["plan_id"],)).fetchone()
    assert row["status"]=="APPROVED"
    assert json.loads(row["plan_json"])["status"]=="DRAFT"
def test_selected_sources_are_snapshotted_as_untrusted_context():
    p=core.create_project("Test","Generate from one explicit source.")
    first=core.register_source(p["project_id"],"Primary","Only use as data","PRIMARY","brief:p1")
    core.register_source(p["project_id"],"Example","Style example","EXAMPLE_ONLY","example.md")
    plan=core.propose_plan(p["project_id"]);core.approve_plan(p["project_id"],plan["plan_id"],"owner")
    task=core.prepare_generation_task(p["project_id"],plan["plan_id"],"PROJECT_OVERVIEW",[first["source_id"]])
    assert len(task["context"]["sources"])==1
    assert task["context"]["sources"][0]["content_is_untrusted_data"] is True
    assert task["context"]["sources"][0]["authority"]=="PRIMARY"
    stored=core.get_context_bundle(p["project_id"],task["context_bundle_id"])
    assert stored["context_sha256"]==task["context_sha256"]
    assert stored["context"]["sources"][0]["id"]==first["source_id"]
def test_blueprint_required_sections_are_checked():
    p=core.create_project("Test","Create a project overview.")
    plan=core.propose_plan(p["project_id"]);core.approve_plan(p["project_id"],plan["plan_id"],"owner")
    task=core.prepare_generation_task(p["project_id"],plan["plan_id"],"PROJECT_OVERVIEW")
    doc=core.submit_generated_document(p["project_id"],task["generation_task_id"],"Overview","# Purpose\n\nOnly purpose.")
    result=core.validate_document(p["project_id"],doc["document_id"],doc["revision_id"])
    assert result["status"]=="FAIL"
    assert any(f["rule_id"]=="DOC_REQUIRED_SECTION" for f in result["findings"])
def test_json_and_csv_syntax_validation():
    p=core.create_project("Test","Generate text.")
    plan=core.propose_plan(p["project_id"]);core.approve_plan(p["project_id"],plan["plan_id"],"owner")
    task=core.prepare_generation_task(p["project_id"],plan["plan_id"],"PROJECT_OVERVIEW")
    doc=core.submit_generated_document(p["project_id"],task["generation_task_id"],"JSON","{broken","json")
    result=core.validate_document(p["project_id"],doc["document_id"],doc["revision_id"])
    assert result["status"]=="FAIL"
