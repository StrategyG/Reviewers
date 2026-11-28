"""Brief routes — save (new revision) + read latest/revisions (Fase 1)."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.v1.deps import ProjectAccess, require_project_read, require_project_write
from app.domain.errors import NotFoundError
from app.infra.db.session import get_db
from app.models.brief import BriefRevision
from app.schemas.brief import BriefContent, BriefResponse, BriefRevisionResponse
from app.services import brief_service

router = APIRouter(prefix="/projects/{project_id}/brief", tags=["briefs"])


def _brief_or_404(db: Session, access: ProjectAccess) -> object:
    brief = brief_service.get_brief(db, project_id=access.project.id)
    if brief is None:
        raise NotFoundError("brief not found for this project")
    return brief


@router.post("", response_model=BriefResponse, status_code=201)
def save_brief(
    payload: BriefContent,
    db: Session = Depends(get_db),
    access: ProjectAccess = Depends(require_project_write),
):
    """Save a brief (complete or partial). Every call creates a new
    immutable revision; the previous revision is preserved."""
    brief = brief_service.save_brief(db, project=access.project, actor=access.user, content=payload)
    return _to_response(db, brief)


@router.post("/complete", response_model=BriefResponse)
def complete_brief(
    db: Session = Depends(get_db),
    access: ProjectAccess = Depends(require_project_write),
):
    """Mark the active brief COMPLETE (Fase 3, rule D19). Fails with
    422 listing the missing required fields when the brief is not
    complete yet. Saving a brief also auto-sets COMPLETE when the
    rule is met."""
    brief = _brief_or_404(db, access)
    brief = brief_service.complete_brief(db, project=access.project, actor=access.user)
    return _to_response(db, brief)


@router.get("", response_model=BriefResponse)
def get_brief(
    db: Session = Depends(get_db),
    access: ProjectAccess = Depends(require_project_read),
):
    brief = _brief_or_404(db, access)
    return _to_response(db, brief)


@router.get("/revisions", response_model=list[BriefRevisionResponse])
def list_revisions(
    db: Session = Depends(get_db),
    access: ProjectAccess = Depends(require_project_read),
):
    brief = _brief_or_404(db, access)
    return brief_service.list_revisions(db, brief_id=brief.id)


@router.get("/revisions/{version}", response_model=BriefRevisionResponse)
def get_revision(
    version: int,
    db: Session = Depends(get_db),
    access: ProjectAccess = Depends(require_project_read),
):
    brief = _brief_or_404(db, access)
    return brief_service.get_revision(db, brief_id=brief.id, version=version)


def _to_response(db: Session, brief) -> BriefResponse:
    current = None
    if brief.current_revision_id is not None:
        revision = db.get(BriefRevision, brief.current_revision_id)
        if revision is not None:
            current = BriefRevisionResponse.model_validate(revision)
    return BriefResponse(
        id=brief.id,
        project_id=brief.project_id,
        status=brief.status,
        current_revision_id=brief.current_revision_id,
        current_revision=current,
        created_at=brief.created_at,
        updated_at=brief.updated_at,
    )
