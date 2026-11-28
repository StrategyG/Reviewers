"""ProjectService — project CRUD, membership, archive (Fase 1).

Business rules:
- A project starts in state SETUP (spec section 5).
- The creator becomes OWNER automatically.
- Fase 1 state transitions: any state -> ARCHIVED (archive), and
  ARCHIVED -> SETUP (restore). All other state changes belong to later
  phases (plan/generation/review workflow).
- Membership is the authorization source; services never trust a
  project id supplied by the client without a membership lookup.
"""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domain.enums import AuditEventType, ProjectState, Role
from app.domain.errors import ConflictError, ForbiddenError, NotFoundError, ValidationError
from app.models.project import Project, ProjectMember
from app.models.user import User
from app.models.workspace import Workspace
from app.schemas.project import ProjectCreate, ProjectUpdate
from app.services import audit_service
from app.services.auth_service import get_personal_workspace


def create_project(db: Session, *, owner: User, payload: ProjectCreate) -> Project:
    if payload.workspace_id is not None:
        workspace = db.get(Workspace, payload.workspace_id)
        if workspace is None:
            raise NotFoundError("workspace not found")
        if workspace.owner_id != owner.id:
            raise ForbiddenError("workspace does not belong to the caller")
    else:
        workspace = get_personal_workspace(db, user_id=owner.id)
        if workspace is None:
            raise NotFoundError("no workspace found for the caller")
    project = Project(
        workspace_id=workspace.id,
        name=payload.name,
        description=payload.description,
        state=ProjectState.SETUP,
        created_by_id=owner.id,
    )
    db.add(project)
    db.flush()
    db.add(ProjectMember(project_id=project.id, user_id=owner.id, role=Role.OWNER))
    audit_service.record_event(
        db, event_type=AuditEventType.PROJECT_CREATED, user_id=owner.id,
        project_id=project.id, entity_type="project", entity_id=project.id,
        detail={"name": project.name, "state": project.state.value},
    )
    db.commit()
    db.refresh(project)
    return project


def list_projects_for_user(db: Session, *, user: User) -> list[Project]:
    """Only projects the user is a member of — never the whole table."""
    rows = db.execute(
        select(Project)
        .join(ProjectMember, ProjectMember.project_id == Project.id)
        .where(ProjectMember.user_id == user.id)
        .order_by(Project.created_at.desc())
    ).scalars().all()
    return list(rows)


def get_project_member(db: Session, *, project_id: uuid.UUID, user_id: uuid.UUID) -> ProjectMember | None:
    return db.execute(
        select(ProjectMember).where(
            ProjectMember.project_id == project_id, ProjectMember.user_id == user_id
        )
    ).scalar_one_or_none()


def update_project(
    db: Session, *, project: Project, actor: User, payload: ProjectUpdate
) -> Project:
    changed: dict = {}
    if payload.name is not None and payload.name != project.name:
        project.name = payload.name
        changed["name"] = payload.name
    if payload.description is not None and payload.description != project.description:
        project.description = payload.description
        changed["description"] = payload.description
    if payload.state is not None and payload.state != project.state:
        project.state = _validate_state_transition(project.state, payload.state)
        changed["state"] = project.state.value
    if changed:
        audit_service.record_event(
            db, event_type=AuditEventType.PROJECT_UPDATED, user_id=actor.id,
            project_id=project.id, entity_type="project", entity_id=project.id,
            detail=changed,
        )
        db.commit()
        db.refresh(project)
    return project


def _validate_state_transition(current: ProjectState, target: ProjectState) -> ProjectState:
    if target == ProjectState.ARCHIVED:
        return target
    if current == ProjectState.ARCHIVED and target == ProjectState.SETUP:
        return target
    # D13 (Fase 2): plan workflow transitions opened by the plan
    # service (propose -> PLAN_DRAFT, approve -> PLAN_APPROVED).
    if target == ProjectState.PLAN_DRAFT and current in {
        ProjectState.SETUP, ProjectState.SOURCE_REVIEW, ProjectState.PLAN_DRAFT,
        ProjectState.PLAN_APPROVED,
    }:
        return target
    if target == ProjectState.PLAN_APPROVED and current == ProjectState.PLAN_DRAFT:
        return target
    raise ValidationError(f"state transition {current.value} -> {target.value} is not allowed in this phase")


def archive_project(db: Session, *, project: Project, actor: User) -> Project:
    if project.state == ProjectState.ARCHIVED:
        raise ConflictError("project is already archived")
    project.state = ProjectState.ARCHIVED
    audit_service.record_event(
        db, event_type=AuditEventType.PROJECT_ARCHIVED, user_id=actor.id,
        project_id=project.id, entity_type="project", entity_id=project.id, detail={},
    )
    db.commit()
    db.refresh(project)
    return project


def restore_project(db: Session, *, project: Project, actor: User) -> Project:
    if project.state != ProjectState.ARCHIVED:
        raise ConflictError("only an archived project can be restored")
    project.state = ProjectState.SETUP
    audit_service.record_event(
        db, event_type=AuditEventType.PROJECT_RESTORED, user_id=actor.id,
        project_id=project.id, entity_type="project", entity_id=project.id, detail={},
    )
    db.commit()
    db.refresh(project)
    return project


def add_member(
    db: Session, *, project: Project, actor: User, target: User, role: Role
) -> ProjectMember:
    existing = get_project_member(db, project_id=project.id, user_id=target.id)
    if existing is not None:
        if existing.role == role:
            raise ConflictError("user is already a member with this role")
        if existing.role == Role.OWNER and role != Role.OWNER:
            # M2: demoting an OWNER is the same last-OWNER hazard as
            # removing one — a project must always keep >= 1 OWNER.
            owners = db.execute(
                select(ProjectMember).where(
                    ProjectMember.project_id == project.id, ProjectMember.role == Role.OWNER
                )
            ).scalars().all()
            if len(owners) <= 1:
                raise ConflictError("cannot demote the last OWNER of a project")
        existing.role = role
        audit_service.record_event(
            db, event_type=AuditEventType.PROJECT_MEMBER_ROLE_CHANGED, user_id=actor.id,
            project_id=project.id, entity_type="project_member", entity_id=existing.id,
            detail={"user_id": str(target.id), "role": role.value},
        )
        db.commit()
        db.refresh(existing)
        return existing
    member = ProjectMember(project_id=project.id, user_id=target.id, role=role)
    db.add(member)
    audit_service.record_event(
        db, event_type=AuditEventType.PROJECT_MEMBER_ADDED, user_id=actor.id,
        project_id=project.id, entity_type="project_member", entity_id=member.id,
        detail={"user_id": str(target.id), "role": role.value},
    )
    db.commit()
    db.refresh(member)
    return member


def remove_member(db: Session, *, project: Project, actor: User, member: ProjectMember) -> None:
    if member.role == Role.OWNER:
        owners = db.execute(
            select(ProjectMember).where(
                ProjectMember.project_id == project.id, ProjectMember.role == Role.OWNER
            )
        ).scalars().all()
        if len(owners) <= 1:
            raise ConflictError("cannot remove the last OWNER of a project")
    audit_service.record_event(
        db, event_type=AuditEventType.PROJECT_MEMBER_REMOVED, user_id=actor.id,
        project_id=project.id, entity_type="project_member", entity_id=member.id,
        detail={"user_id": str(member.user_id)},
    )
    db.delete(member)
    db.commit()


def list_members(db: Session, *, project_id: uuid.UUID) -> list[ProjectMember]:
    return list(
        db.execute(
            select(ProjectMember)
            .where(ProjectMember.project_id == project_id)
            .order_by(ProjectMember.created_at)
        ).scalars().all()
    )
