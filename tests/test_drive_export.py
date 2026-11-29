"""Google Drive export sync tests.

The real Drive API is never touched: a fake Drive service object
stands in for ``googleapiclient.discovery.build`` output, and
``export_service.build_drive_client`` is monkeypatched to return a
``DriveClient`` wrapping that fake. The live behaviour against real
Drive (service-account credential + shared folder) is verified by
the smoke script, not here.
"""

from __future__ import annotations

import io

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.domain.enums import AuditEventType
from app.infra.drive import DriveClient, DriveError
from app.models.audit import AuditEvent
from app.models.export import ExportPackage
from app.services import export_service
from tests.conftest import TestSessionLocal, auth_headers, make_user
from tests.test_mcp_batch import _call, _call_err, _run, _session_body
from tests.test_phase5_export import _export, _setup_ready


class _FakeRequest:
    def __init__(self, result):
        self._result = result

    def execute(self):
        return self._result


class _FakeFiles:
    """Mimics the googleapiclient files() resource (create/update/get)."""

    def __init__(self, parent):
        self._parent = parent

    def create(self, *, body, media_body, fields):
        self._parent.creates.append({
            "name": body["name"], "mimeType": body.get("mimeType"),
            "parents": body.get("parents"),
            "bytes": media_body._fd.getvalue()
            if hasattr(media_body, "_fd") else None,
        })
        if self._parent.fail_with is not None:
            raise self._parent.fail_with
        file_id = f"drive-file-{len(self._parent.creates)}"
        return _FakeRequest({
            "id": file_id,
            "webViewLink": f"https://drive.google.com/file/d/{file_id}/view",
        })

    def update(self, *, fileId, media_body, fields):
        self._parent.updates.append({"fileId": fileId})
        if self._parent.fail_with is not None:
            raise self._parent.fail_with
        return _FakeRequest({
            "id": fileId,
            "webViewLink": f"https://drive.google.com/file/d/{fileId}/view",
        })

    def get(self, *, fileId, fields):
        return _FakeRequest({
            "id": fileId, "name": "package.zip",
            "mimeType": "application/zip", "size": "123",
            "webViewLink": f"https://drive.google.com/file/d/{fileId}/view",
        })


class _FakeDriveService:
    def __init__(self, *, fail_with=None):
        self.creates = []
        self.updates = []
        self.fail_with = fail_with

    def files(self):
        return _FakeFiles(self)


def _enable_drive(monkeypatch, folder_id="drive-folder-1"):
    monkeypatch.setattr(
        settings, "drive_service_account_file", "/tmp/fake-drive-key.json")
    monkeypatch.setattr(settings, "drive_folder_id", folder_id)
    monkeypatch.setattr(settings, "drive_upload_on_export", True)


def _fake_client(monkeypatch, *, fail_with=None):
    service = _FakeDriveService(fail_with=fail_with)
    client = DriveClient(service=service, folder_id="drive-folder-1")
    monkeypatch.setattr(
        export_service, "build_drive_client", lambda: client)
    return service, client


def _audits(db, event_type, entity_id):
    return db.execute(
        select(AuditEvent).where(
            AuditEvent.event_type == event_type,
            AuditEvent.entity_id == str(entity_id),
        )
    ).scalars().all()


def _package_row(package_id):
    db = TestSessionLocal()
    try:
        return db.get(ExportPackage, package_id)
    finally:
        db.close()


# --- create_export: Drive disabled (default) -------------------------------


def test_create_export_without_drive_config_is_local_only(client):
    headers, project, plan, docs = _setup_ready(client)
    resp = _export(client, headers, project["id"])
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["drive_upload"]["status"] == "disabled"
    assert body["drive_file_id"] is None
    assert body["drive_web_link"] is None
    row = _package_row(body["id"])
    assert row.drive_file_id is None
    assert row.drive_uploaded_at is None


# --- create_export: upload succeeds ----------------------------------------


def test_create_export_uploads_to_drive_when_configured(client, monkeypatch):
    _enable_drive(monkeypatch)
    service, _client = _fake_client(monkeypatch)
    headers, project, plan, docs = _setup_ready(client)
    resp = _export(client, headers, project["id"])
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["drive_upload"]["status"] == "uploaded"
    assert body["drive_file_id"] == "drive-file-1"
    assert body["drive_web_link"] == (
        "https://drive.google.com/file/d/drive-file-1/view")
    assert body["drive_upload"]["updated_existing"] is False
    # One create, into the configured folder, with the ZIP bytes.
    assert len(service.creates) == 1
    create = service.creates[0]
    assert create["name"] == body["file_name"]
    assert create["mimeType"] == "application/zip"
    assert create["parents"] == ["drive-folder-1"]
    assert create["bytes"] is not None and len(create["bytes"]) > 0
    # Row + audit persisted.
    row = _package_row(body["id"])
    assert row.drive_file_id == "drive-file-1"
    assert row.drive_uploaded_at is not None
    db = TestSessionLocal()
    try:
        events = _audits(db, AuditEventType.EXPORT_DRIVE_UPLOADED, body["id"])
    finally:
        db.close()
    assert len(events) == 1
    assert events[0].detail["drive_file_id"] == "drive-file-1"


# --- upload failure never fails the export ---------------------------------


def test_drive_failure_keeps_local_export(client, monkeypatch):
    _enable_drive(monkeypatch)
    service, _client = _fake_client(
        monkeypatch, fail_with=RuntimeError("network down"))
    headers, project, plan, docs = _setup_ready(client)
    resp = _export(client, headers, project["id"])
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["drive_upload"]["status"] == "failed"
    assert "network down" in body["drive_upload"]["error"]
    assert body["drive_file_id"] is None
    row = _package_row(body["id"])
    assert row.drive_file_id is None
    db = TestSessionLocal()
    try:
        events = _audits(
            db, AuditEventType.EXPORT_DRIVE_UPLOAD_FAILED, body["id"])
    finally:
        db.close()
    assert len(events) == 1
    # The attempt was made (recorded by the fake) and then failed.
    assert len(service.creates) == 1


# --- re-upload updates the existing Drive file ------------------------------


def test_reupload_updates_existing_drive_file(client, monkeypatch):
    _enable_drive(monkeypatch)
    service, client_obj = _fake_client(monkeypatch)
    headers, project, plan, docs = _setup_ready(client)
    resp = _export(client, headers, project["id"])
    assert resp.status_code == 201, resp.text
    package_id = resp.json()["id"]
    assert len(service.creates) == 1
    assert service.updates == []

    db = TestSessionLocal()
    try:
        owner = db.execute(
            select(ExportPackage).where(ExportPackage.id == package_id)
        ).scalars().one()
        from app.models.user import User
        actor = db.get(User, owner.created_by_id)
        result = export_service.upload_export_to_drive(
            db, package=owner, actor=actor, drive_client=client_obj)
    finally:
        db.close()
    assert result["status"] == "uploaded"
    assert result["updated_existing"] is True
    assert result["drive_file_id"] == "drive-file-1"
    assert len(service.creates) == 1  # no second file created
    assert len(service.updates) == 1
    assert service.updates[0]["fileId"] == "drive-file-1"


# --- idempotent repeat does not re-upload -----------------------------------


def test_idempotent_repeat_does_not_reupload(client, monkeypatch):
    _enable_drive(monkeypatch)
    service, _client = _fake_client(monkeypatch)
    headers, project, plan, docs = _setup_ready(client)
    payload = {"idempotency_key": "drive-repeat-1"}
    first = _export(client, headers, project["id"], payload)
    assert first.status_code == 201, first.text
    assert first.json()["drive_upload"]["status"] == "uploaded"
    assert len(service.creates) == 1
    second = _export(client, headers, project["id"], payload)
    assert second.status_code == 200, second.text
    assert second.json()["id"] == first.json()["id"]
    assert second.json()["drive_upload"]["status"] == "already_uploaded"
    assert len(service.creates) == 1


# --- automatic upload can be switched off -----------------------------------


def test_drive_upload_on_export_false_skips_upload(client, monkeypatch):
    _enable_drive(monkeypatch)
    monkeypatch.setattr(settings, "drive_upload_on_export", False)
    service, _client = _fake_client(monkeypatch)
    headers, project, plan, docs = _setup_ready(client)
    resp = _export(client, headers, project["id"])
    assert resp.status_code == 201, resp.text
    assert resp.json()["drive_upload"]["status"] == "skipped"
    assert service.creates == []


# --- MCP tool ----------------------------------------------------------------


def test_mcp_upload_export_to_drive(client, monkeypatch):
    _enable_drive(monkeypatch)
    service, _client = _fake_client(monkeypatch)
    headers, project, plan, docs = _setup_ready(client)
    resp = _export(client, headers, project["id"])
    assert resp.status_code == 201, resp.text
    package_id = resp.json()["id"]
    # The REST create already uploaded once; the MCP tool re-uploads
    # (update path) and reports the same file id.
    from tests.test_mcp_batch import _as_mcp_user, _owner_email
    _as_mcp_user(monkeypatch, _owner_email(project["id"]))
    result = _run(_session_body(
        lambda session: _call(session, "upload_export_to_drive",
                              {"export_id": package_id}),
    ))
    assert result["drive_upload"]["status"] == "uploaded"
    assert result["drive_upload"]["updated_existing"] is True
    assert result["package"]["drive_file_id"] == "drive-file-1"
    assert len(service.updates) == 1


def test_mcp_upload_export_to_drive_forbidden_for_reviewer(client, monkeypatch):
    _enable_drive(monkeypatch)
    _fake_client(monkeypatch)
    headers, project, plan, docs = _setup_ready(client)
    resp = _export(client, headers, project["id"])
    assert resp.status_code == 201, resp.text
    package_id = resp.json()["id"]
    from tests.test_mcp_batch import _as_mcp_user
    from tests.test_phase4_validation import _reviewer
    reviewer, _rh = _reviewer(client, headers, project["id"])
    _as_mcp_user(monkeypatch, reviewer["email"])
    err = _run(_session_body(
        lambda session: _call_err(session, "upload_export_to_drive",
                                  {"export_id": package_id}),
    ))
    assert "forbidden" in err.lower() or "403" in err


# --- DriveClient unit behaviour ----------------------------------------------


def test_drive_client_missing_key_file_raises_drive_error(tmp_path):
    with pytest.raises(DriveError, match="not found"):
        DriveClient(service_account_file=str(tmp_path / "nope.json"),
                    folder_id="folder-1")


def test_drive_client_update_uses_existing_file_id():
    service = _FakeDriveService()
    client = DriveClient(service=service, folder_id="folder-9")
    created = client.upload_file(name="a.zip", data=b"zip-bytes")
    assert created["id"] == "drive-file-1"
    updated = client.upload_file(
        name="a.zip", data=b"zip-bytes-v2", existing_file_id="drive-file-1")
    assert updated["id"] == "drive-file-1"
    assert len(service.creates) == 1
    assert len(service.updates) == 1
    meta = client.get_file("drive-file-1")
    assert meta["mimeType"] == "application/zip"


def test_drive_client_wraps_transport_errors_as_drive_error():
    service = _FakeDriveService(fail_with=RuntimeError("boom"))
    client = DriveClient(service=service, folder_id="folder-9")
    with pytest.raises(DriveError, match="boom"):
        client.upload_file(name="a.zip", data=b"zip-bytes")
