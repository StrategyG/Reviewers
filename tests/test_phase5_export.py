"""Fase 5 tests (spec section 16 scenarios 17, 18, 19, 20, 23 + extras).

- Scenario 17: dynamic package tree follows the approved plan.
- Scenario 18: SHA-256 hashes computed from actual file bytes; a
  tampered byte is detected by manifest verification.
- Scenario 19: path traversal / ZIP Slip names are rejected.
- Scenario 20: ZIP integrity + manifest completeness verified.
- Scenario 23: the exported package is readable outside the live
  application (extracted with plain zipfile/json/hashlib, no API/DB).
Extras: only approved revisions export (DRAFT rejected); a second
export after a new revision is a new package version (never an
overwrite); export role checks (VIEWER 403, non-member 404,
EXPORTER 201); warnings + waivers preserved in the manifest and the
validation report; idempotency key; delete removes the file but the
audit event is retained; ops status endpoint.
"""

from __future__ import annotations

import hashlib
import io
import json
import tempfile
import uuid
import zipfile
from pathlib import Path

import pytest
from sqlalchemy import select

from app.domain.errors import ValidationError
from app.services import export_service
from app.services.export_service import (
    sanitize_document_path,
    validate_zip_entry_name,
    verify_zip_bytes,
)
from tests.conftest import TestSessionLocal, auth_headers, make_user
from tests.test_phase2_plans import _add_member
from tests.test_phase3_generation import (
    _create_doc,
    _generate,
    _setup_approved,
)
from tests.test_phase4_validation import (
    CLEAN_BRIEF,
    _reviewer,
    _seed_revision,
    _validate,
)

LONG_SENTENCE = (
    "The widget status endpoint returns the current operational state of the device, "
    "including its power mode, its network connectivity, its last successful synchronization "
    "timestamp, its pending command queue depth, its firmware version, its diagnostic flags, "
    "and its recent error history for the on-call integrator reviewing the deployment."
)


def _make_ready(client, headers, project, plan, node_ids=("N001", "N002", "N003")):
    """Generate + validate + approve + mark-ready every listed node.
    Returns {node_id: document}."""
    reviewer, reviewer_headers = _reviewer(client, headers, project["id"])
    docs = {}
    for node_id in node_ids:
        doc = _create_doc(client, headers, plan, node_id)
        resp = _generate(client, headers, doc["id"])
        assert resp.status_code == 201, resp.text
        _validate(client, headers, doc["id"])
        review = client.post(
            f"/api/v1/documents/{doc['id']}/submit-review",
            json={"reviewer_id": reviewer["id"]}, headers=headers).json()
        resp = client.post(
            f"/api/v1/reviews/{review['id']}/decision",
            json={"decision": "APPROVE"}, headers=reviewer_headers)
        assert resp.status_code == 200, resp.text
        resp = client.post(
            f"/api/v1/documents/{doc['id']}/ready-for-export", headers=headers)
        assert resp.status_code == 200, resp.text
        docs[node_id] = doc
    return docs


def _setup_ready(client, brief_payload=None):
    headers, project, plan = _setup_approved(client, brief_payload or CLEAN_BRIEF)
    docs = _make_ready(client, headers, project, plan)
    return headers, project, plan, docs


def _export(client, headers, project_id, payload=None):
    return client.post(f"/api/v1/projects/{project_id}/exports",
                       json=payload or {}, headers=headers)


def _download(client, headers, export_id):
    resp = client.get(f"/api/v1/exports/{export_id}/download", headers=headers)
    assert resp.status_code == 200, resp.text
    return resp.content


def _zip_names(data: bytes) -> list[str]:
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        return zf.namelist()


# --- Scenario 17: dynamic package tree -------------------------------------


def test_dynamic_package_tree_follows_approved_plan(client):
    headers, project, plan, docs = _setup_ready(client)
    resp = _export(client, headers, project["id"])
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["version"] == 1
    assert body["integrity_status"] == "VERIFIED"
    assert body["validation_status"] == "PASS"
    assert len(body["documents"]) == 3
    assert body["manifest"]["plan_version"] == plan["version"]
    assert body["manifest"]["app_version"] == "0.5.0"

    data = _download(client, headers, body["id"])
    names = _zip_names(data)
    root = names[0].split("/")[0]
    assert root.endswith("_DOCUMENT_PACKAGE")
    # Control files (spec 11) — all present, under 00_PACKAGE_CONTROL.
    for name in ("PACKAGE_README.md", "DOCUMENT_INDEX.md", "PACKAGE_MANIFEST.json",
                 "SOURCE_REGISTER.csv", "DEPENDENCY_REGISTER.csv",
                 "REVISION_HISTORY.md", "VALIDATION_REPORT.md"):
        assert f"{root}/00_PACKAGE_CONTROL/{name}" in names, names
    # The overview document IS the PROJECT_OVERVIEW.md control file.
    assert f"{root}/00_PACKAGE_CONTROL/PROJECT_OVERVIEW.md" in names
    # Documents follow the approved plan's node paths exactly.
    for node in plan["nodes"]:
        assert f"{root}/{node['path']}" in names, names
    # No empty placeholder folders/files just to match the example tree.
    assert not any("/03_STRUCTURED_DATA/" in n for n in names)
    assert not any("/04_TEMPLATES_AND_RULES/" in n for n in names)
    assert not any("/05_PROMPT_AND_INSTRUCTION_PACK/" in n for n in names)
    assert not any("/06_REVIEW_AND_APPROVAL/" in n for n in names)
    assert not any("/07_MACHINE_READABLE_EXPORT/" in n for n in names)
    assert not any(n.endswith("PACKAGE_SETTINGS.json") for n in names)
    # The manifest records why PACKAGE_SETTINGS.json was omitted.
    omitted = {o["file"]: o["reason"]
               for o in body["manifest"]["omitted_control_files"]}
    assert "PACKAGE_SETTINGS.json" in omitted
    assert omitted["PACKAGE_SETTINGS.json"]


# --- Scenario 18: real SHA-256 hashes --------------------------------------


def test_sha256_hashes_match_actual_file_bytes_and_tamper_is_detected(client):
    headers, project, _plan, _docs = _setup_ready(client)
    body = _export(client, headers, project["id"]).json()
    data = _download(client, headers, body["id"])
    manifest = body["manifest"]
    # Every manifest hash matches the actual bytes in the ZIP.
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        for entry in manifest["files"]:
            actual = zf.read(entry["path"])
            assert hashlib.sha256(actual).hexdigest() == entry["sha256"]
            assert len(actual) == entry["size_bytes"]
    # The manifest's own integrity hash recomputes from its content.
    without_integrity = {k: v for k, v in manifest.items() if k != "integrity"}
    canonical = json.dumps(without_integrity, sort_keys=True,
                           separators=(",", ":"), ensure_ascii=False).encode()
    assert hashlib.sha256(canonical).hexdigest() == manifest["integrity"]["manifest_sha256"]
    # Tamper with one byte of one document file -> verification fails.
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        first_doc = manifest["documents"][0]["path"]
        members = {n: zf.read(n) for n in zf.namelist()}
    tampered = bytearray(members[first_doc])
    tampered[0] ^= 0x01
    members[first_doc] = bytes(tampered)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, content in members.items():
            zf.writestr(name, content)
    with pytest.raises(ValidationError, match="SHA-256 mismatch"):
        verify_zip_bytes(buf.getvalue())


# --- Scenario 19: path traversal / ZIP Slip --------------------------------


def test_path_traversal_and_zip_slip_are_rejected(client):
    for evil in ("../../evil.md", "../escape", "/etc/passwd", "C:\\evil.md",
                 "a/../../evil.md", "ok.md\x00.png"):
        with pytest.raises(ValidationError):
            validate_zip_entry_name(evil)
    assert validate_zip_entry_name("01_CORE_DOCUMENTS/user-guide.md") == \
        "01_CORE_DOCUMENTS/user-guide.md"
    with pytest.raises(ValidationError):
        sanitize_document_path("../../evil.md", "Evil Doc")
    with pytest.raises(ValidationError):
        sanitize_document_path("/abs/path.md", "Abs Doc")
    with pytest.raises(ValidationError):
        sanitize_document_path("notes.exe", "Exe Doc")

    # A ZIP containing a traversal entry is rejected on verification.
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("../escape.md", b"evil")
        zf.writestr("pkg/00_PACKAGE_CONTROL/PACKAGE_MANIFEST.json",
                    json.dumps({"files": []}).encode())
    with pytest.raises(ValidationError, match="traversal"):
        verify_zip_bytes(buf.getvalue())

    # A plan node whose path is hostile blocks the export (422), it is
    # never silently rewritten into a different file.
    headers, project, plan, docs = _setup_ready(client)
    from app.models.plan import DocumentNode
    with TestSessionLocal() as db:
        node = db.execute(
            select(DocumentNode).where(
                DocumentNode.plan_id == uuid.UUID(plan["id"]),
                DocumentNode.node_id == "N002")
        ).scalar_one()
        node.path = "../../evil.md"
        db.commit()
    resp = _export(client, headers, project["id"])
    assert resp.status_code == 422, resp.text
    assert "traversal" in resp.text.lower() or "unsafe" in resp.text.lower()


# --- Scenario 20: ZIP integrity + manifest completeness --------------------


def test_zip_integrity_and_manifest_completeness(client):
    headers, project, _plan, _docs = _setup_ready(client)
    body = _export(client, headers, project["id"]).json()
    data = _download(client, headers, body["id"])
    result = verify_zip_bytes(data)
    assert result["verified"] is True
    assert result["file_count"] == len(_zip_names(data))
    assert result["package_version"] == 1

    manifest = body["manifest"]
    listed = {e["path"] for e in manifest["files"]}
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        names = set(zf.namelist())
    manifest_path = next(n for n in names if n.endswith("/PACKAGE_MANIFEST.json"))
    assert names - {manifest_path} == listed
    assert listed == names - {manifest_path}

    # A ZIP missing a listed file fails verification.
    buf = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        members = {n: zf.read(n) for n in zf.namelist()}
    dropped = manifest["files"][0]["path"]
    del members[dropped]
    with zipfile.ZipFile(buf, "w") as zf:
        for name, content in members.items():
            zf.writestr(name, content)
    with pytest.raises(ValidationError, match="missing from the ZIP"):
        verify_zip_bytes(buf.getvalue())

    # A ZIP with an unlisted extra file fails verification.
    buf = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        full_members = {n: zf.read(n) for n in zf.namelist()}
    with zipfile.ZipFile(buf, "w") as zf:
        for name, content in full_members.items():
            zf.writestr(name, content)
        zf.writestr("pkg/EXTRA.txt", b"unlisted")
    with pytest.raises(ValidationError, match="not listed in the manifest"):
        verify_zip_bytes(buf.getvalue())


# --- Scenario 23: readable outside the application -------------------------


def test_export_readable_outside_the_application(client):
    headers, project, _plan, _docs = _setup_ready(client)
    body = _export(client, headers, project["id"]).json()
    data = _download(client, headers, body["id"])
    # From here on: plain stdlib only — no API calls, no database.
    with tempfile.TemporaryDirectory() as tmp:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            zf.extractall(tmp)
        root = next(Path(tmp).iterdir())
        assert (root / "00_PACKAGE_CONTROL" / "PACKAGE_README.md").read_text().strip()
        manifest = json.loads(
            (root / "00_PACKAGE_CONTROL" / "PACKAGE_MANIFEST.json").read_text())
        assert manifest["project_id"] == project["id"]
        assert manifest["version"] == 1
        assert len(manifest["documents"]) == 3
        for entry in manifest["files"]:
            content = (root / entry["path"].split("/", 1)[1]).read_bytes() \
                if "/" in entry["path"] else (root / entry["path"]).read_bytes()
            # Paths in the manifest are root-relative; resolve inside root.
            assert hashlib.sha256(content).hexdigest() == entry["sha256"], entry["path"]
        index = (root / "00_PACKAGE_CONTROL" / "DOCUMENT_INDEX.md").read_text()
        for entry in manifest["documents"]:
            assert entry["document_code"] in index
        report = (root / "00_PACKAGE_CONTROL" / "VALIDATION_REPORT.md").read_text()
        assert "validation" in report.lower()


# --- Only approved revisions export ----------------------------------------


def test_export_rejects_unapproved_revision(client):
    headers, project, plan = _setup_approved(client)
    doc = _create_doc(client, headers, plan, "N002")
    resp = _generate(client, headers, doc["id"])
    assert resp.status_code == 201, resp.text
    # DRAFT, never validated, never approved.
    resp = _export(client, headers, project["id"],
                   {"document_ids": [doc["id"]]})
    assert resp.status_code == 409, resp.text
    assert "not_approved" in resp.text.lower() or "no valid approval" in resp.text.lower()
    # The default (whole-plan) export is blocked too.
    resp = _export(client, headers, project["id"])
    assert resp.status_code == 409, resp.text


def test_second_export_after_new_revision_is_a_new_version(client):
    headers, project, plan, docs = _setup_ready(client)
    first = _export(client, headers, project["id"]).json()
    assert first["version"] == 1
    first_rev = first["documents"][0]["revision_id"]

    # New revision of N002 -> re-validate -> re-approve -> re-ready.
    doc = docs["N002"]
    resp = client.post(f"/api/v1/documents/{doc['id']}/revise",
                       json={"instruction": "Purpose: clarify the control endpoint."},
                       headers=headers)
    assert resp.status_code == 201, resp.text
    _validate(client, headers, doc["id"])
    reviewer, reviewer_headers = _reviewer(client, headers, project["id"])
    review = client.post(f"/api/v1/documents/{doc['id']}/submit-review",
                         json={"reviewer_id": reviewer["id"]}, headers=headers).json()
    resp = client.post(f"/api/v1/reviews/{review['id']}/decision",
                       json={"decision": "APPROVE"}, headers=reviewer_headers)
    assert resp.status_code == 200, resp.text
    resp = client.post(f"/api/v1/documents/{doc['id']}/ready-for-export", headers=headers)
    assert resp.status_code == 200, resp.text

    second = _export(client, headers, project["id"]).json()
    assert second["version"] == 2
    assert second["id"] != first["id"]
    assert second["sha256"] != first["sha256"]
    n002 = next(d for d in second["documents"] if d["node_id"] == "N002")
    assert n002["revision_version"] == 2
    # Version 1 is untouched: still listed, still the old revision.
    listing = client.get(f"/api/v1/projects/{project['id']}/exports",
                         headers=headers).json()
    assert [p["version"] for p in listing] == [2, 1]
    v1 = next(p for p in listing if p["version"] == 1)
    assert v1["documents"][0]["revision_id"] == first_rev
    assert v1["integrity_status"] == "VERIFIED"


# --- Role checks ------------------------------------------------------------


def test_export_role_checks(client):
    headers, project, plan, docs = _setup_ready(client)
    # VIEWER cannot export.
    viewer = _add_member(client, headers, project["id"], "VIEWER")
    viewer_headers = auth_headers(client, viewer["email"])
    resp = _export(client, viewer_headers, project["id"])
    assert resp.status_code == 403, resp.text
    # Non-member gets 404 (project existence is not leaked).
    _other, other_headers = make_user(client)
    resp = _export(client, other_headers, project["id"])
    assert resp.status_code == 404, resp.text
    # EXPORTER can export.
    exporter = _add_member(client, headers, project["id"], "EXPORTER")
    exporter_headers = auth_headers(client, exporter["email"])
    created = _export(client, exporter_headers, project["id"])
    assert created.status_code == 201, created.text
    export_id = created.json()["id"]
    # VIEWER may download (read) the package, but may not delete it.
    resp = client.get(f"/api/v1/exports/{export_id}/download",
                      headers=viewer_headers)
    assert resp.status_code == 200, resp.text
    resp = client.delete(f"/api/v1/exports/{export_id}", headers=viewer_headers)
    assert resp.status_code == 403, resp.text
    resp = client.get(f"/api/v1/exports/{export_id}", headers=headers)
    assert resp.status_code == 200, resp.text


# --- Warnings + waivers preserved ------------------------------------------


def test_warnings_and_waivers_preserved_in_manifest_and_report(client):
    headers, project, plan = _setup_approved(client, CLEAN_BRIEF)
    reviewer, reviewer_headers = _reviewer(client, headers, project["id"])
    docs = {}
    for node_id in ("N001", "N002", "N003"):
        doc = _create_doc(client, headers, plan, node_id)
        resp = _generate(client, headers, doc["id"])
        assert resp.status_code == 201, resp.text
        if node_id == "N002":
            # Seed an advisory trigger so the run carries a warning.
            content = resp.json()["revision"]["content"].replace(
                "## Content", "## Content\n\n" + LONG_SENTENCE, 1)
            _seed_revision(doc, content)
        _validate(client, headers, doc["id"], {"semantic_mode": "advisory"})
        review = client.post(
            f"/api/v1/documents/{doc['id']}/submit-review",
            json={"reviewer_id": reviewer["id"]}, headers=headers).json()
        resp = client.post(f"/api/v1/reviews/{review['id']}/decision",
                           json={"decision": "APPROVE"}, headers=reviewer_headers)
        assert resp.status_code == 200, resp.text
        resp = client.post(f"/api/v1/documents/{doc['id']}/ready-for-export",
                           headers=headers)
        assert resp.status_code == 200, resp.text
        docs[node_id] = doc
    # A RULE waiver on N002 (scope-limited, OWNER-created).
    resp = client.post(f"/api/v1/projects/{project['id']}/waivers",
                       json={"scope_type": "RULE", "scope_rule_id": "SEM-LONG-SENTENCE",
                             "scope_document_id": docs["N002"]["id"],
                             "reason": "Long sentence accepted for the pilot draft."},
                       headers=headers)
    assert resp.status_code == 201, resp.text
    waiver_id = resp.json()["id"]

    body = _export(client, headers, project["id"]).json()
    assert body["version"] == 1
    assert any(w["rule_id"] == "SEM-LONG-SENTENCE" for w in body["warnings"]), body["warnings"]
    assert any(w["waiver_id"] == waiver_id for w in body["waivers"])
    assert any(w["reason"] == "Long sentence accepted for the pilot draft."
               for w in body["waivers"])
    assert body["manifest"]["waivers"][0]["reason"].startswith("Long sentence")
    data = _download(client, headers, body["id"])
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        report = next(zf.read(n).decode() for n in zf.namelist()
                      if n.endswith("/VALIDATION_REPORT.md"))
    assert "SEM-LONG-SENTENCE" in report
    assert waiver_id in report or "Long sentence accepted" in report


# --- Idempotency, download, delete, ops ------------------------------------


def test_idempotency_key_returns_same_package(client):
    headers, project, _plan, _docs = _setup_ready(client)
    first = _export(client, headers, project["id"],
                    {"idempotency_key": "release-1"})
    assert first.status_code == 201, first.text
    second = _export(client, headers, project["id"],
                     {"idempotency_key": "release-1"})
    assert second.status_code == 200, second.text
    assert second.json()["id"] == first.json()["id"]
    assert second.json()["version"] == 1
    listing = client.get(f"/api/v1/projects/{project['id']}/exports",
                         headers=headers).json()
    assert len(listing) == 1


def test_download_returns_zip_with_sha_header_and_audit(client):
    headers, project, _plan, _docs = _setup_ready(client)
    body = _export(client, headers, project["id"]).json()
    resp = client.get(f"/api/v1/exports/{body['id']}/download", headers=headers)
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "application/zip"
    assert resp.headers["x-package-sha256"] == body["sha256"]
    assert hashlib.sha256(resp.content).hexdigest() == body["sha256"]
    audit = client.get(f"/api/v1/projects/{project['id']}/audit",
                       headers=headers).json()
    types = {e["event_type"] for e in audit}
    assert "export.created" in types
    assert "export.downloaded" in types


def test_delete_export_removes_file_but_keeps_audit(client):
    headers, project, _plan, _docs = _setup_ready(client)
    body = _export(client, headers, project["id"]).json()
    # The file really exists on disk before deletion.
    from app.models.export import ExportPackage
    with TestSessionLocal() as db:
        package = db.get(ExportPackage, uuid.UUID(body["id"]))
        stored = Path("/tmp/gde_test_storage") / package.file_path
    assert stored.exists()
    resp = client.delete(f"/api/v1/exports/{body['id']}", headers=headers)
    assert resp.status_code == 200, resp.text
    assert resp.json()["deleted"] is True
    assert resp.json()["retained_audit"]["sha256"] == body["sha256"]
    assert not stored.exists()
    resp = client.get(f"/api/v1/exports/{body['id']}", headers=headers)
    assert resp.status_code == 404, resp.text
    audit = client.get(f"/api/v1/projects/{project['id']}/audit",
                       headers=headers).json()
    types = {e["event_type"] for e in audit}
    assert "export.deleted" in types
    deleted = next(e for e in audit if e["event_type"] == "export.deleted")
    assert deleted["detail"]["sha256"] == body["sha256"]


def test_ops_status_reports_db_jobs_and_storage(client):
    headers, project, _plan, _docs = _setup_ready(client)
    _export(client, headers, project["id"])
    resp = client.get("/api/v1/ops/status", headers=headers)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["app_version"] == "0.5.0"
    assert body["database"] == "ok"
    assert body["projects"] >= 1
    assert body["documents"] >= 3
    assert body["exports"] >= 1
    assert isinstance(body["jobs"], dict)
    assert "SUCCEEDED" in body["jobs"]
    assert isinstance(body["queue_depth"], int)
    assert body["storage"]["bytes_used"] > 0
    assert body["storage"]["files"] >= 1
    # Unauthenticated callers get 401.
    resp = client.get("/api/v1/ops/status")
    assert resp.status_code == 401, resp.text


def test_export_metadata_reports_integrity_status(client):
    headers, project, _plan, _docs = _setup_ready(client)
    body = _export(client, headers, project["id"]).json()
    resp = client.get(f"/api/v1/exports/{body['id']}", headers=headers)
    assert resp.status_code == 200, resp.text
    meta = resp.json()
    assert meta["integrity_status"] == "VERIFIED"
    assert meta["manifest"]["package_id"] == body["id"]
    assert set(meta["tree"]) >= {e["path"] for e in meta["manifest"]["files"]}
    assert any(t.endswith("/PACKAGE_MANIFEST.json") for t in meta["tree"])
