"""Review / approval / waiver routes (Fase 4, spec sections 9, 10, 13).

- POST /reviews/{id}/decision — the assigned reviewer or OWNER/ADMIN
  records approve / request-changes / comment on the exact revision.
- GET /reviews/{id}, GET /documents/{id}/reviews,
  GET /projects/{id}/reviews — review lists (filter: pending only).
- GET /projects/{id}/approvals — approvals with a computed
  ``is_current`` flag (valid only on the exact current revision).
- POST /projects/{id}/waivers (OWNER/ADMIN) + GET /projects/{id}/waivers.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.v1.deps import (
    DocumentAccess,
    ProjectAccess,
    ReviewAccess,
    require_document_read,
    require_project_read,
    require_review_read,
)
from app.domain.enums import Role
from app.infra.db.session import get_db
from app.models.document import Document
from app.models.review import Approval, Review, Waiver
from app.schemas.review import (
    ApprovalResponse,
    ReviewDecisionRequest,
    ReviewResponse,
    WaiverCreateRequest,
    WaiverResponse,
)
from app.services import review_service

router = APIRouter(tags=["reviews"])


def _review_response(review: Review) -> ReviewResponse:
    return ReviewResponse.model_validate(review)


def _approval_response(db: Session, approval: Approval) -> ApprovalResponse:
    resp = ApprovalResponse.model_validate(approval)
    if approval.document_id is not None and approval.revision_id is not None:
        document = db.get(Document, approval.document_id)
        resp.is_current = (
            document is not None and document.current_revision_id == approval.revision_id
        )
    return resp


@router.post("/reviews/{review_id}/decision", response_model=ReviewResponse)
def decide_review(review_id: uuid.UUID, payload: ReviewDecisionRequest,
                  db: Session = Depends(get_db),
                  access: ReviewAccess = Depends(require_review_read)):
    review, _approval = review_service.decide_review(
        db, review=access.review, actor=access.user,
        decision=payload.decision, comment=payload.comment,
    )
    db.commit()
    db.refresh(review)
    return _review_response(review)


@router.get("/reviews/{review_id}", response_model=ReviewResponse)
def get_review(review_id: uuid.UUID, db: Session = Depends(get_db),
               access: ReviewAccess = Depends(require_review_read)):
    return _review_response(access.review)


@router.get("/documents/{document_id}/reviews", response_model=list[ReviewResponse])
def list_document_reviews(document_id: uuid.UUID, db: Session = Depends(get_db),
                          access: DocumentAccess = Depends(require_document_read)):
    reviews = db.execute(
        select(Review).where(Review.document_id == document_id)
        .order_by(Review.created_at.desc())
    ).scalars().all()
    return [_review_response(r) for r in reviews]


@router.get("/projects/{project_id}/reviews", response_model=list[ReviewResponse])
def list_project_reviews(project_id: uuid.UUID,
                         pending_only: bool = Query(default=False),
                         db: Session = Depends(get_db),
                         access: ProjectAccess = Depends(require_project_read)):
    query = select(Review).where(Review.project_id == project_id)
    if pending_only:
        from app.domain.enums import ReviewStatus

        query = query.where(Review.status == ReviewStatus.PENDING)
    reviews = db.execute(query.order_by(Review.created_at.desc())).scalars().all()
    return [_review_response(r) for r in reviews]


@router.get("/projects/{project_id}/approvals", response_model=list[ApprovalResponse])
def list_project_approvals(project_id: uuid.UUID, db: Session = Depends(get_db),
                           access: ProjectAccess = Depends(require_project_read)):
    approvals = db.execute(
        select(Approval).where(Approval.project_id == project_id)
        .order_by(Approval.created_at.desc())
    ).scalars().all()
    return [_approval_response(db, a) for a in approvals]


@router.post("/projects/{project_id}/waivers", response_model=WaiverResponse, status_code=201)
def create_waiver(project_id: uuid.UUID, payload: WaiverCreateRequest,
                  db: Session = Depends(get_db),
                  access: ProjectAccess = Depends(require_project_read)):
    # OWNER/ADMIN only — enforced server-side (D23).
    if access.role not in (Role.OWNER, Role.ADMIN):
        from fastapi import HTTPException

        raise HTTPException(
            status_code=403,
            detail=f"role {access.role.value} is not allowed to create waivers",
        )
    waiver = review_service.create_waiver(
        db, project_id=project_id, actor=access.user,
        scope_type=payload.scope_type, reason=payload.reason,
        scope_finding_id=payload.scope_finding_id,
        scope_rule_id=payload.scope_rule_id,
        scope_document_id=payload.scope_document_id,
        target_revision_id=payload.target_revision_id,
    )
    db.commit()
    db.refresh(waiver)
    return WaiverResponse.model_validate(waiver)


@router.get("/projects/{project_id}/waivers", response_model=list[WaiverResponse])
def list_project_waivers(project_id: uuid.UUID, db: Session = Depends(get_db),
                         access: ProjectAccess = Depends(require_project_read)):
    waivers = db.execute(
        select(Waiver).where(Waiver.project_id == project_id)
        .order_by(Waiver.created_at.desc())
    ).scalars().all()
    return [WaiverResponse.model_validate(w) for w in waivers]
