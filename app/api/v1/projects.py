"""Project routes — CRUD, archive/restore, members, audit trail (Fase 1).

All routes are project-scoped through ``app.api.v1.deps``: non-members
get 404, insufficient roles get 403. Route handlers are thin; all
business logic lives in ProjectService.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.v1.deps import (
    ProjectAccess,
    get_current_user,
    require_project_member_manage,
    require_project_read,
    require_project_write,
)
from app.domain.errors import NotFoundError
from app.infra.db.session import get_db
from app.models.audit import AuditEvent
from app.models.project import ProjectMember
from app.models.user import User
from app.schemas.audit import AuditEventResponse
from app.schemas.project import (
    MemberCreate,
    MemberResponse,
    MemberUpdate,
    ProjectCreate,
    ProjectResponse,
    ProjectUpdate,
)
from app.services import project_service

router = APIRouter(prefix="/projects", tags=["projects"])


@router.post("", response_model=ProjectResponse, status_code=201)
def create_project(
    payload: ProjectCreate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    return project_service.create_project(db, owner=user, payload=payload)


@router.get("", response_model=list[ProjectResponse])
def list_projects(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    return project_service.list_projects_for_user(db, user=user)


@router.get("/{project_id}", response_model=ProjectResponse)
def get_project(access: ProjectAccess = Depends(require_project_read)):
    return access.project


@router.patch("/{project_id}", response_model=ProjectResponse)
def update_project(
    payload: ProjectUpdate,
    db: Session = Depends(get_db),
    access: ProjectAccess = Depends(require_project_write),
):
    return project_service.update_project(
        db, project=access.project, actor=access.user, payload=payload
    )


@router.post("/{project_id}/archive", response_model=ProjectResponse)
def archive_project(
    db: Session = Depends(get_db),
    access: ProjectAccess = Depends(require_project_write),
):
    return project_service.archive_project(db, project=access.project, actor=access.user)


@router.post("/{project_id}/restore", response_model=ProjectResponse)
def restore_project(
    db: Session = Depends(get_db),
    access: ProjectAccess = Depends(require_project_write),
):
    return project_service.restore_project(db, project=access.project, actor=access.user)


# --- Members (OWNER/ADMIN only) ---


def _member_response(member: ProjectMember, email: str | None) -> MemberResponse:
    return MemberResponse(
        id=member.id,
        project_id=member.project_id,
        user_id=member.user_id,
        email=email,
        role=member.role,
        created_at=member.created_at,
    )


@router.get("/{project_id}/members", response_model=list[MemberResponse])
def list_members(
    db: Session = Depends(get_db),
    access: ProjectAccess = Depends(require_project_read),
):
    members = project_service.list_members(db, project_id=access.project.id)
    out = []
    for m in members:
        member_user = db.get(User, m.user_id)
        out.append(_member_response(m, email=member_user.email if member_user else None))
    return out


@router.post("/{project_id}/members", response_model=MemberResponse, status_code=201)
def add_member(
    payload: MemberCreate,
    db: Session = Depends(get_db),
    access: ProjectAccess = Depends(require_project_member_manage),
):
    target = None
    if payload.user_id is not None:
        target = db.get(User, payload.user_id)
    elif payload.email is not None:
        target = db.execute(
            select(User).where(User.email == payload.email.strip().lower())
        ).scalar_one_or_none()
    if target is None:
        raise NotFoundError("user not found")
    member = project_service.add_member(
        db, project=access.project, actor=access.user, target=target, role=payload.role
    )
    return _member_response(member, email=target.email)


@router.patch("/{project_id}/members/{member_id}", response_model=MemberResponse)
def update_member(
    member_id: uuid.UUID,
    payload: MemberUpdate,
    db: Session = Depends(get_db),
    access: ProjectAccess = Depends(require_project_member_manage),
):
    member = db.get(ProjectMember, member_id)
    if member is None or member.project_id != access.project.id:
        raise NotFoundError("member not found")
    target = db.get(User, member.user_id)
    updated = project_service.add_member(
        db, project=access.project, actor=access.user, target=target, role=payload.role
    )
    return _member_response(updated, email=target.email if target else None)


@router.delete("/{project_id}/members/{member_id}", status_code=204)
def remove_member(
    member_id: uuid.UUID,
    db: Session = Depends(get_db),
    access: ProjectAccess = Depends(require_project_member_manage),
):
    member = db.get(ProjectMember, member_id)
    if member is None or member.project_id != access.project.id:
        raise NotFoundError("member not found")
    project_service.remove_member(
        db, project=access.project, actor=access.user, member=member
    )
    return None


# --- Audit trail (all members may read) ---


@router.get("/{project_id}/audit", response_model=list[AuditEventResponse])
def get_audit_trail(
    db: Session = Depends(get_db),
    access: ProjectAccess = Depends(require_project_read),
    limit: int = 100,
):
    events = db.execute(
        select(AuditEvent)
        .where(AuditEvent.project_id == access.project.id)
        .order_by(AuditEvent.created_at.desc())
        .limit(max(1, min(limit, 500)))
    ).scalars().all()
    return list(events)
