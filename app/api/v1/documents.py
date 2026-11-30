"""Document + generation routes (Fase 3, spec sections 7, 13).

- Create a Document from a plan node (or return the existing one).
- List / read documents and their immutable revisions.
- POST /documents/{id}/generate — single-document generation.
- POST /documents/{id}/revise — REVISE mode from an explicit
  instruction (spec 13).
- POST /document-plans/{id}/generate-batch — dependency-ordered batch.

Generation failures are returned with the error envelope PLUS the
``job_id`` so the caller can poll ``GET /api/v1/jobs/{id}``; a failed
job never creates a revision.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.v1.deps import (
    DocumentAccess,
    PlanAccess,
    ProjectAccess,
    require_document_read,
    require_document_write,
    require_plan_read,
    require_plan_write,
    require_project_read,
    require_project_write,
)
from app.core.config import settings
from app.core.errors import error_body
from app.domain.enums import GenerationMode
from app.domain.errors import DomainError
from app.infra.db.session import get_db
from app.models.document import Document, DocumentRevision
from app.models.plan import DocumentNode
from app.schemas.document import (
    BatchGenerateRequest,
    DocumentResponse,
    DocumentRevisionResponse,
    GenerateRequest,
    GenerationJobResponse,
    ReviseRequest,
)
from app.schemas.review import RevisionDiffResponse, ReviewResponse, SubmitReviewRequest
from app.schemas.validation import DocumentReadinessResponse
from app.services import generation_service, plan_service, review_service, revision_service, validation_service

router = APIRouter(tags=["documents"])


def _to_response(db: Session, document: Document) -> DocumentResponse:
    current = None
    if document.current_revision_id is not None:
        revision = db.get(DocumentRevision, document.current_revision_id)
        if revision is not None:
            current = DocumentRevisionResponse.model_validate(revision)
    return DocumentResponse(
        id=document.id, project_id=document.project_id, plan_id=document.plan_id,
        node_id=document.node_id, document_id=document.document_id, path=document.path,
        title=document.title, format=document.format, status=document.status,
        current_revision_id=document.current_revision_id, current_revision=current,
        created_by_id=document.created_by_id, created_at=document.created_at,
        updated_at=document.updated_at,
    )


def _job_response(job) -> GenerationJobResponse:
    return GenerationJobResponse.model_validate(job)


# --- Documents ---------------------------------------------------------------

@router.post("/document-plans/{plan_id}/nodes/{node_id}/documents",
             response_model=DocumentResponse, status_code=201)
def create_document_for_node(plan_id: uuid.UUID, node_id: str,
                             db: Session = Depends(get_db),
                             access: PlanAccess = Depends(require_plan_write)):
    plan = access.plan
    node = db.execute(select(DocumentNode).where(
        DocumentNode.plan_id == plan.id, DocumentNode.node_id == node_id
    )).scalar_one_or_none()
    if node is None:
        from app.domain.errors import NotFoundError

        raise NotFoundError(f"node '{node_id}' not found in plan v{plan.version}")
    document, _created = generation_service.get_or_create_document(
        db, project=access.plan.project, plan=plan, node=node, actor=access.user)
    db.commit()
    db.refresh(document)
    return _to_response(db, document)


@router.get("/projects/{project_id}/documents", response_model=list[DocumentResponse])
def list_documents(project_id: uuid.UUID, db: Session = Depends(get_db),
                   access: ProjectAccess = Depends(require_project_read)):
    docs = db.execute(select(Document).where(Document.project_id == project_id)
                      .order_by(Document.document_id)).scalars().all()
    return [_to_response(db, d) for d in docs]


@router.get("/documents/{document_id}", response_model=DocumentResponse)
def get_document(document_id: uuid.UUID, db: Session = Depends(get_db),
                 access: DocumentAccess = Depends(require_document_read)):
    return _to_response(db, access.document)


@router.get("/documents/{document_id}/revisions", response_model=list[DocumentRevisionResponse])
def list_revisions(document_id: uuid.UUID, db: Session = Depends(get_db),
                   access: DocumentAccess = Depends(require_document_read)):
    revisions = db.execute(select(DocumentRevision).where(
        DocumentRevision.document_id == document_id).order_by(DocumentRevision.version)
    ).scalars().all()
    return [DocumentRevisionResponse.model_validate(r) for r in revisions]


@router.get("/documents/{document_id}/revisions/{version}", response_model=DocumentRevisionResponse)
def get_revision(document_id: uuid.UUID, version: int, db: Session = Depends(get_db),
                 access: DocumentAccess = Depends(require_document_read)):
    revision = db.execute(select(DocumentRevision).where(
        DocumentRevision.document_id == document_id, DocumentRevision.version == version
    )).scalar_one_or_none()
    if revision is None:
        from app.domain.errors import NotFoundError

        raise NotFoundError(f"document revision v{version} not found")
    return DocumentRevisionResponse.model_validate(revision)


# --- Single generation -------------------------------------------------------

@router.post("/documents/{document_id}/generate", status_code=201)
def generate_document(document_id: uuid.UUID, payload: GenerateRequest,
                      db: Session = Depends(get_db),
                      access: DocumentAccess = Depends(require_document_write)):
    document = access.document
    plan = plan_service.get_plan(db, plan_id=document.plan_id)
    node = db.execute(select(DocumentNode).where(
        DocumentNode.plan_id == plan.id, DocumentNode.node_id == document.node_id
    )).scalar_one_or_none()
    if node is None:
        from app.domain.errors import NotFoundError

        raise NotFoundError("the document's plan node no longer exists")
    job, revision, error = generation_service.generate_single(
        db, project=plan.project, plan=plan, node=node, actor=access.user,
        mode=payload.mode, engine=payload.engine, provider_name=payload.provider_name,
        instruction=payload.instruction, section=payload.section,
        target_format=payload.target_format, target_revision_id=payload.target_revision_id,
        template_id=payload.template_id, template_version=payload.template_version,
        schema_id=payload.schema_id, schema_version=payload.schema_version,
        allow_unapproved_plan=payload.allow_unapproved_plan,
        # P3: REST stays synchronous (no async-first queueing) — the
        # timeout guard still applies, and a backgrounded generation
        # is reported as 202 below instead of blocking the request.
        run_async=False,
    )
    if error is not None:
        body = error_body(error.code, error.message)
        body["job_id"] = str(job.id)
        return JSONResponse(status_code=error.status_code, content=body)
    if revision is None:
        # P3: the generation exceeded the synchronous timeout — the
        # job keeps running in-process; 202 + job id so the caller
        # can poll GET /jobs/{id} instead of timing out empty-handed.
        return JSONResponse(status_code=202, content={
            "job": _job_response(job).model_dump(mode="json"),
            "background": True,
            "note": "Generation exceeded the synchronous timeout "
                    f"({settings.mcp_sync_generation_timeout_seconds}s) and is "
                    "still running in-process; poll the job for the result.",
        })
    return {
        "job": _job_response(job).model_dump(mode="json"),
        "document": _to_response(db, document).model_dump(mode="json"),
        "revision": DocumentRevisionResponse.model_validate(revision).model_dump(mode="json"),
    }


@router.post("/documents/{document_id}/revise", status_code=201)
def revise_document(document_id: uuid.UUID, payload: ReviseRequest,
                    db: Session = Depends(get_db),
                    access: DocumentAccess = Depends(require_document_write)):
    document = access.document
    plan = plan_service.get_plan(db, plan_id=document.plan_id)
    node = db.execute(select(DocumentNode).where(
        DocumentNode.plan_id == plan.id, DocumentNode.node_id == document.node_id
    )).scalar_one_or_none()
    if node is None:
        from app.domain.errors import NotFoundError

        raise NotFoundError("the document's plan node no longer exists")
    job, revision, error = generation_service.generate_single(
        db, project=plan.project, plan=plan, node=node, actor=access.user,
        mode=GenerationMode.REVISE, engine=payload.engine,
        provider_name=payload.provider_name, instruction=payload.instruction,
        section=payload.section, target_revision_id=payload.target_revision_id,
        # P3: REST stays synchronous — see generate_document above.
        run_async=False,
    )
    if error is not None:
        body = error_body(error.code, error.message)
        body["job_id"] = str(job.id)
        return JSONResponse(status_code=error.status_code, content=body)
    if revision is None:
        # P3: backgrounded by the timeout guard — see generate_document.
        return JSONResponse(status_code=202, content={
            "job": _job_response(job).model_dump(mode="json"),
            "background": True,
            "note": "Generation exceeded the synchronous timeout "
                    f"({settings.mcp_sync_generation_timeout_seconds}s) and is "
                    "still running in-process; poll the job for the result.",
        })
    return {
        "job": _job_response(job).model_dump(mode="json"),
        "document": _to_response(db, document).model_dump(mode="json"),
        "revision": DocumentRevisionResponse.model_validate(revision).model_dump(mode="json"),
    }


# --- Validation / review / approval / diff (Fase 4, spec 9, 10, 13) ----

@router.post("/documents/{document_id}/submit-review", response_model=ReviewResponse, status_code=201)
def submit_review(document_id: uuid.UUID, payload: SubmitReviewRequest,
                  db: Session = Depends(get_db),
                  access: DocumentAccess = Depends(require_document_write)):
    review = review_service.submit_review(
        db, document=access.document, actor=access.user,
        reviewer_id=payload.reviewer_id, revision_id=payload.revision_id,
        comment=payload.comment,
    )
    db.commit()
    db.refresh(review)
    return ReviewResponse.model_validate(review)


@router.get("/documents/{document_id}/revisions/{from_version}/diff/{to_version}",
            response_model=RevisionDiffResponse)
def diff_revisions(document_id: uuid.UUID, from_version: int, to_version: int,
                   db: Session = Depends(get_db),
                   access: DocumentAccess = Depends(require_document_read)):
    return revision_service.diff_revisions(
        db, document=access.document, from_version=from_version, to_version=to_version)


@router.get("/documents/{document_id}/impact")
def document_impact(document_id: uuid.UUID, db: Session = Depends(get_db),
                    access: DocumentAccess = Depends(require_document_read)):
    return revision_service.impact_analysis(db, document=access.document)


@router.post("/documents/{document_id}/ready-for-export", response_model=DocumentReadinessResponse)
def mark_ready_for_export(document_id: uuid.UUID, db: Session = Depends(get_db),
                          access: DocumentAccess = Depends(require_document_write)):
    # The service evaluates the release threshold and raises 409 with
    # the explicit blocker list when it does not pass (spec 9, §16-21).
    validation_service.mark_ready_for_export(db, document=access.document, actor=access.user)
    db.commit()
    return DocumentReadinessResponse(**validation_service.evaluate_document_readiness(db, access.document))


# --- Batch generation ----------------------------------------------------------

@router.post("/document-plans/{plan_id}/generate-batch", response_model=GenerationJobResponse, status_code=201)
def generate_batch(plan_id: uuid.UUID, payload: BatchGenerateRequest,
                   db: Session = Depends(get_db),
                   access: PlanAccess = Depends(require_plan_write)):
    plan = access.plan
    job = generation_service.generate_batch(
        db, project=plan.project, plan=plan, actor=access.user,
        node_ids=payload.node_ids, engine=payload.engine,
        provider_name=payload.provider_name, instruction=payload.instruction,
        template_id=payload.template_id, template_version=payload.template_version,
        stop_after=payload.stop_after, allow_unapproved_plan=payload.allow_unapproved_plan,
    )
    return _job_response(job)
