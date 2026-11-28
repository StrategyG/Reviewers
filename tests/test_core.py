import os, tempfile
from pathlib import Path
import pytest
from reviewers import db,core
@pytest.fixture(autouse=True)
def isolated(tmp_path,monkeypatch):
 monkeypatch.setattr(db,"DB_PATH",tmp_path/"test.sqlite"); db.connect().close()
def test_project_and_plan():
 p=core.create_project("Test","brief"); plan=core.propose_plan(p["project_id"]); assert core.validate_plan(plan)["status"]=="PASS"
def test_cycle_and_dangling():
 assert core.validate_plan([{"code":"A","dependencies":["B"]}])["status"]=="FAIL"
 assert core.validate_plan([{"code":"A","dependencies":["A"]}])["status"]=="FAIL"
def test_save_document():
 p=core.create_project("Test","brief"); d=core.save_document(p["project_id"],"D1","Doc","content"); assert d["revision"]==1; assert len(core.get_documents(p["project_id"]))==1
