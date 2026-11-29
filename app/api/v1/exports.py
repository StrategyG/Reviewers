"""Export routes (Fase 5, spec sections 11, 13, 14).

- POST /projects/{id}/exports — build an immutable ZIP from the
  release candidate (exact approved revisions). Synchronous: the
  build is fast and local, so it returns 201 directly with the
  package (no job ID — decision D27). An idempotency key repeats the
  original package (200) instead of creating a new version.
- GET /projects/{id}/exports — list packages for a project.
- GET /exports/{id} — package metadata + live integrity status +
  manifest + ZIP tree.
- GET /exports/{id}/download — the ZIP file itself (audit-logged).
- DELETE /exports/{id} — remove the file + the row; the audit event
  is retained (retention policy, README Fase 5).

Role checks (server-side, D27): create/delete need EXPORTER, OWNER
or ADMIN; any project member may read/list/download. Non-members
get 404, insufficient roles get 403.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.v1.deps import (
    ExportAccess,
    ProjectAccess,
    require_export_access,
    require_export_read,
    require_project_access,
    require_project_read,
)
from app.domain.enums import AuditEventType, Role
from app.infra.db.session import get_db
from app.models.export import ExportPackage
from app.schemas.export import ExportCreateRequest, ExportResponse
from app.services import audit_service, export_service
from app.services.export_service import check_package_integrity, delete_export

router = APIRouter(tags=["exports"])

require_export_write = require_project_access(Role.OWNER, Role.ADMIN, Role.EXPORTER)
require_export_delete = require_export_access(Role.OWNER, Role.ADMIN, Role.EXPORTER)


def _response(db: Session, package: ExportPackage, *, include_manifest: bool,
              excluded: list[dict] | None = None) -> ExportResponse:
    resp = ExportResponse.model_validate(package)
    resp.integrity_status = check_package_integrity(db, package)
    resp.excluded_documents = excluded if excluded is not None else (
        (package.manifest or {}).get("excluded_documents") or []
    )
    resp.manifest = package.manifest if include_manifest else None
    resp.tree = sorted(e["path"] for e in ((package.manifest or {}).get("files") or []))
    if include_manifest and package.manifest:
        manifest_path = next(
            (p for p in resp.tree if p.endswith("/PACKAGE_MANIFEST.json")), None)
        if manifest_path is None:
            # The manifest itself is not in the "files" list (it cannot
            # hash itself); add its path so the preview tree is complete.
            control = (package.manifest.get("documents") or [{}])[0].get("path", "")
            root = control.rsplit("/", 2)[0] if "/" in control else ""
            resp.tree = sorted(resp.tree + [f"{root}/00_PACKAGE_CONTROL/PACKAGE_MANIFEST.json"])
    return resp


@router.post("/projects/{project_id}/exports", response_model=ExportResponse)
def create_export_endpoint(project_id: uuid.UUID, payload: ExportCreateRequest,
                           db: Session = Depends(get_db),
                           access: ProjectAccess = Depends(require_export_write)):
    is_repeat = False
    if payload.idempotency_key:
        existing = db.execute(
            select(ExportPackage).where(
                ExportPackage.project_id == project_id,
                ExportPackage.idempotency_key == payload.idempotency_key,
            )
        ).scalars().first()
        is_repeat = existing is not None
    package, excluded, drive_upload = export_service.create_export(
        db, project=access.project, actor=access.user,
        document_ids=payload.document_ids,
        idempotency_key=payload.idempotency_key,
        package_format=payload.package_format,
    )
    db.commit()
    db.refresh(package)
    # An idempotent repeat returns the original package (and its
    # original excluded list from the manifest), not a fresh one.
    resp = _response(db, package, include_manifest=True,
                     excluded=None if is_repeat else excluded)
    resp.drive_upload = drive_upload
    # Idempotent repeat: 200 with the original package, not a new version.
    from fastapi.responses import JSONResponse
    return JSONResponse(
        status_code=200 if is_repeat else 201,
        content=resp.model_dump(mode="json"),
    )


@router.get("/projects/{project_id}/exports", response_model=list[ExportResponse])
def list_exports(project_id: uuid.UUID, db: Session = Depends(get_db),
                 access: ProjectAccess = Depends(require_project_read)):
    packages = db.execute(
        select(ExportPackage).where(ExportPackage.project_id == project_id)
        .order_by(ExportPackage.version.desc())
    ).scalars().all()
    return [_response(db, p, include_manifest=False) for p in packages]


@router.get("/exports/{export_id}", response_model=ExportResponse)
def get_export(export_id: uuid.UUID, db: Session = Depends(get_db),
               access: ExportAccess = Depends(require_export_read)):
    return _response(db, access.package, include_manifest=True)


@router.get("/exports/{export_id}/download")
def download_export(export_id: uuid.UUID, db: Session = Depends(get_db),
                    access: ExportAccess = Depends(require_export_read)):
    package = access.package
    integrity = check_package_integrity(db, package)
    if integrity != "VERIFIED":
        raise HTTPException(
            status_code=409,
            detail=f"export package integrity is {integrity}; the stored file "
                   "does not match its recorded SHA-256 — do not trust this download",
        )
    path = export_service.package_file_path(package)
    audit_service.record_event(
        db, event_type=AuditEventType.EXPORT_DOWNLOADED, user_id=access.user.id,
        project_id=package.project_id, entity_type="export_package",
        entity_id=str(package.id),
        detail={"version": package.version, "size_bytes": package.size_bytes,
                "sha256": package.sha256},
    )
    db.commit()
    return FileResponse(
        path, media_type="application/zip", filename=package.file_name,
        headers={"X-Package-SHA256": package.sha256},
    )


@router.delete("/exports/{export_id}")
def delete_export_endpoint(export_id: uuid.UUID, db: Session = Depends(get_db),
                           access: ExportAccess = Depends(require_export_delete)):
    detail = delete_export(db, package=access.package, actor=access.user)
    db.commit()
    return {
        "deleted": True, "export_id": str(export_id),
        "retained_audit": detail,
    }
