"""Validation + readiness routes (Fase 4, spec sections 9, 13).

- POST /documents/{id}/validate — run the deterministic validation
  ruleset (+ heuristic advisory layer E) on the document's current
  revision (or an explicit revision) and persist a ValidationRun.
- GET /documents/{id}/validations — run history, newest first.
- GET /documents/{id}/validations/{run_id} — one run with its
  findings; filter findings by severity / status / rule / target.
- GET /projects/{id}/validations — all runs in a project (validation
  workspace listing), same filters.
- GET /projects/{id}/readiness — release-threshold evaluation with
  explicit blockers (spec 9).
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.v1.deps import (
    DocumentAccess,
    ProjectAccess,
    require_document_read,
    require_document_write,
    require_project_read,
)
from app.domain.enums import ValidationSeverity, ValidationStatus
from app.infra.db.session import get_db
from app.models.validation import ValidationFinding, ValidationRun
from app.schemas.validation import (
    ProjectReadinessResponse,
    ValidateRequest,
    ValidationFindingResponse,
    ValidationRunResponse,
)
from app.services import validation_service

router = APIRouter(tags=["validation"])


def _finding_response(finding: ValidationFinding) -> ValidationFindingResponse:
    return ValidationFindingResponse.model_validate(finding)


def _run_response(db: Session, run: ValidationRun, *,
                  findings: list[ValidationFinding] | None = None) -> ValidationRunResponse:
    resp = ValidationRunResponse.model_validate(run)
    if findings is not None:
        resp.findings = [_finding_response(f) for f in findings]
    return resp


def _filter_findings(query, *, severity=None, status=None, rule_id=None, target=None):
    if severity is not None:
        query = query.where(ValidationFinding.severity == severity)
    if status is not None:
        query = query.where(ValidationFinding.status == status)
    if rule_id is not None:
        query = query.where(ValidationFinding.rule_id == rule_id)
    if target is not None:
        query = query.where(
            (ValidationFinding.section == target)
            | (ValidationFinding.locator == target)
        )
    return query


@router.post("/documents/{document_id}/validate", response_model=ValidationRunResponse, status_code=201)
def validate_document(document_id: uuid.UUID, payload: ValidateRequest,
                      db: Session = Depends(get_db),
                      access: DocumentAccess = Depends(require_document_write)):
    run = validation_service.run_validation(
        db, document=access.document, actor=access.user,
        revision_id=payload.revision_id, semantic_mode=payload.semantic_mode,
    )
    db.commit()
    db.refresh(run)
    findings = db.execute(
        select(ValidationFinding).where(ValidationFinding.run_id == run.id)
        .order_by(ValidationFinding.created_at)
    ).scalars().all()
    return _run_response(db, run, findings=findings)


@router.get("/documents/{document_id}/validations", response_model=list[ValidationRunResponse])
def list_document_validations(
    document_id: uuid.UUID,
    status: ValidationStatus | None = Query(default=None),
    db: Session = Depends(get_db),
    access: DocumentAccess = Depends(require_document_read),
):
    query = select(ValidationRun).where(ValidationRun.document_id == document_id)
    if status is not None:
        query = query.where(ValidationRun.status == status)
    runs = db.execute(query.order_by(ValidationRun.created_at.desc())).scalars().all()
    out = []
    for run in runs:
        findings = db.execute(
            select(ValidationFinding).where(ValidationFinding.run_id == run.id)
            .order_by(ValidationFinding.created_at)
        ).scalars().all()
        out.append(_run_response(db, run, findings=findings))
    return out


@router.get("/documents/{document_id}/validations/{run_id}", response_model=ValidationRunResponse)
def get_validation_run(
    document_id: uuid.UUID, run_id: uuid.UUID,
    severity: ValidationSeverity | None = Query(default=None),
    status: ValidationStatus | None = Query(default=None),
    rule_id: str | None = Query(default=None),
    target: str | None = Query(default=None),
    db: Session = Depends(get_db),
    access: DocumentAccess = Depends(require_document_read),
):
    from app.domain.errors import NotFoundError

    run = db.get(ValidationRun, run_id)
    if run is None or run.document_id != document_id:
        raise NotFoundError(f"validation run '{run_id}' not found for this document")
    query = select(ValidationFinding).where(ValidationFinding.run_id == run.id)
    query = _filter_findings(query, severity=severity, status=status, rule_id=rule_id, target=target)
    findings = db.execute(query.order_by(ValidationFinding.created_at)).scalars().all()
    return _run_response(db, run, findings=findings)


@router.get("/projects/{project_id}/validations", response_model=list[ValidationRunResponse])
def list_project_validations(
    project_id: uuid.UUID,
    severity: ValidationSeverity | None = Query(default=None),
    status: ValidationStatus | None = Query(default=None),
    rule_id: str | None = Query(default=None),
    document_id: uuid.UUID | None = Query(default=None),
    db: Session = Depends(get_db),
    access: ProjectAccess = Depends(require_project_read),
):
    query = select(ValidationRun).where(ValidationRun.project_id == project_id)
    if document_id is not None:
        query = query.where(ValidationRun.document_id == document_id)
    if status is not None:
        query = query.where(ValidationRun.status == status)
    runs = db.execute(query.order_by(ValidationRun.created_at.desc())).scalars().all()
    out = []
    for run in runs:
        fquery = select(ValidationFinding).where(ValidationFinding.run_id == run.id)
        fquery = _filter_findings(fquery, severity=severity, status=status, rule_id=rule_id)
        findings = db.execute(fquery.order_by(ValidationFinding.created_at)).scalars().all()
        out.append(_run_response(db, run, findings=findings))
    return out


@router.get("/projects/{project_id}/readiness", response_model=ProjectReadinessResponse)
def get_project_readiness(project_id: uuid.UUID, db: Session = Depends(get_db),
                          access: ProjectAccess = Depends(require_project_read)):
    result = validation_service.evaluate_project_readiness(db, access.project)
    return ProjectReadinessResponse(**result)
