import json
import zipfile
from reviewers import core, db, plan_engine, release_engine

def _approved_overview():
    p = core.create_project("Release Test", "Create a final text document package.")
    plan = plan_engine.propose_plan(p["project_id"])
    plan_engine.approve_plan(p["project_id"], plan["plan_id"], "owner")
    task = core.prepare_generation_task(p["project_id"], plan["plan_id"], "PROJECT_OVERVIEW")
    body = "# Purpose\n\nWhy.\n\n# Scope\n\nWhat.\n\n# Constraints\n\nLimits.\n\n# Acceptance Criteria\n\nCriteria."
    doc = core.submit_generated_document(p["project_id"], task["generation_task_id"], "Overview", body)
    core.validate_document(p["project_id"], doc["document_id"], doc["revision_id"])
    core.approve_document_revision(p["project_id"], doc["document_id"], doc["revision_id"], "owner", "Reviewed")
    return p, plan, doc

def test_release_blocks_unapproved_required_document(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "blocked.sqlite3")
    p = core.create_project("Blocked", "Brief")
    plan = plan_engine.propose_plan(p["project_id"])
    plan_engine.approve_plan(p["project_id"], plan["plan_id"], "owner")
    result = release_engine.create_release_candidate(p["project_id"], plan["plan_id"])
    assert result["status"] == "BLOCKED"
    assert result["release_created"] is False

def test_release_exports_exact_approved_revision_and_manifest(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "release.sqlite3")
    monkeypatch.setattr(release_engine, "EXPORT_DIR", tmp_path / "out")
    project, plan, doc = _approved_overview()
    release = release_engine.create_release_candidate(project["project_id"], plan["plan_id"])
    assert release["status"] == "READY"
    result = release_engine.export_release(project["project_id"], release["release_id"])
    assert result["status"] == "EXPORTED"
    assert len(result["archive_sha256"]) == 64
    with zipfile.ZipFile(result["archive_path"]) as z:
        assert z.testzip() is None
        names = set(z.namelist())
        assert "00_PACKAGE_CONTROL/PACKAGE_MANIFEST.json" in names
        assert "00_PACKAGE_CONTROL/SOURCE_REGISTER.csv" in names
        manifest = json.loads(z.read("00_PACKAGE_CONTROL/PACKAGE_MANIFEST.json"))
        assert manifest["documents"][0]["revision_id"] == doc["revision_id"]
        assert manifest["documents"][0]["exported_file_sha256"]
