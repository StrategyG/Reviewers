"""API dependencies — authn + project-scoped authorization (Fase 1).

Security contract (spec sections 1, 13, 14):
- Every project-scoped route resolves the project through
  ``require_project_access``.
- A user who is not a member of the project gets **404**, not 403, so
  the existence of the project is not leaked.
- A member whose role is insufficient for the operation gets 403.
- No route trusts a project id from the client without this check.
"""

from __future__ import annotations

import uuid

from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import decode_access_token
from app.domain.enums import Role
from app.domain.errors import NotFoundError
from app.infra.db.session import get_db
from app.models.project import Project, ProjectMember
from app.models.user import User

_bearer = HTTPBearer(auto_error=False)


def get_current_user(
    db: Session = Depends(get_db),
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
) -> User:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(status_code=401, detail="missing bearer token")
    payload = decode_access_token(credentials.credentials)
    try:
        user_id = uuid.UUID(payload["sub"])
    except (KeyError, ValueError):
        raise HTTPException(status_code=401, detail="invalid access token") from None
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=401, detail="invalid access token")
    return user


class ProjectAccess:
    """Resolved project + the caller's membership, passed to handlers."""

    def __init__(self, project: Project, member: ProjectMember, user: User):
        self.project = project
        self.member = member
        self.user = user

    @property
    def role(self) -> Role:
        return self.member.role


def require_project_access(*allowed_roles: Role):
    """Dependency factory: member-only access, optional role restriction.

    Non-members get 404 (project existence is not leaked); members with
    an insufficient role get 403.
    """

    def _dependency(
        project_id: uuid.UUID,
        db: Session = Depends(get_db),
        user: User = Depends(get_current_user),
    ) -> ProjectAccess:
        project = db.get(Project, project_id)
        member = None
        if project is not None:
            member = db.execute(
                select(ProjectMember).where(
                    ProjectMember.project_id == project.id,
                    ProjectMember.user_id == user.id,
                )
            ).scalar_one_or_none()
        if project is None or member is None:
            # Deliberately 404 for non-members (spec section 14 isolation).
            raise NotFoundError("project not found")
        if allowed_roles and member.role not in allowed_roles:
            raise HTTPException(
                status_code=403,
                detail=f"role {member.role.value} is not allowed to perform this operation",
            )
        return ProjectAccess(project, member, user)

    return _dependency


# Common shortcuts used by routers.
require_project_read = require_project_access()
require_project_write = require_project_access(
    Role.OWNER, Role.ADMIN, Role.EDITOR
)
require_project_member_manage = require_project_access(Role.OWNER, Role.ADMIN)


class PlanAccess:
    """Resolved plan + the caller's project membership."""

    def __init__(self, plan, member: ProjectMember, user: User):
        self.plan = plan
        self.member = member
        self.user = user

    @property
    def role(self) -> Role:
        return self.member.role


def require_plan_access(*allowed_roles: Role):
    """Dependency factory for /document-plans/{plan_id} routes.

    The plan's project is resolved server-side; non-members get 404
    (the plan is not leaked across projects), insufficient roles 403.
    """

    def _dependency(
        plan_id: uuid.UUID,
        db: Session = Depends(get_db),
        user: User = Depends(get_current_user),
    ) -> PlanAccess:
        # Imported lazily to avoid a model import cycle at module load.
        from app.models.plan import DocumentPlan

        plan = db.get(DocumentPlan, plan_id)
        member = None
        if plan is not None:
            member = db.execute(
                select(ProjectMember).where(
                    ProjectMember.project_id == plan.project_id,
                    ProjectMember.user_id == user.id,
                )
            ).scalar_one_or_none()
        if plan is None or member is None:
            raise NotFoundError("document plan not found")
        if allowed_roles and member.role not in allowed_roles:
            raise HTTPException(
                status_code=403,
                detail=f"role {member.role.value} is not allowed to perform this operation",
            )
        return PlanAccess(plan, member, user)

    return _dependency


require_plan_read = require_plan_access()
require_plan_write = require_plan_access(Role.OWNER, Role.ADMIN, Role.EDITOR)
require_plan_approve = require_plan_access(Role.OWNER, Role.ADMIN)


class DocumentAccess:
    """Resolved document + the caller's project membership."""

    def __init__(self, document, member: ProjectMember, user: User):
        self.document = document
        self.member = member
        self.user = user

    @property
    def role(self) -> Role:
        return self.member.role


def require_document_access(*allowed_roles: Role):
    """Dependency factory for /documents/{document_id} routes."""

    def _dependency(
        document_id: uuid.UUID,
        db: Session = Depends(get_db),
        user: User = Depends(get_current_user),
    ) -> DocumentAccess:
        from app.models.document import Document

        document = db.get(Document, document_id)
        member = None
        if document is not None:
            member = db.execute(
                select(ProjectMember).where(
                    ProjectMember.project_id == document.project_id,
                    ProjectMember.user_id == user.id,
                )
            ).scalar_one_or_none()
        if document is None or member is None:
            raise NotFoundError("document not found")
        if allowed_roles and member.role not in allowed_roles:
            raise HTTPException(
                status_code=403,
                detail=f"role {member.role.value} is not allowed to perform this operation",
            )
        return DocumentAccess(document, member, user)

    return _dependency


require_document_read = require_document_access()
require_document_write = require_document_access(Role.OWNER, Role.ADMIN, Role.EDITOR)


class JobAccess:
    """Resolved generation job + the caller's project membership."""

    def __init__(self, job, member: ProjectMember, user: User):
        self.job = job
        self.member = member
        self.user = user

    @property
    def role(self) -> Role:
        return self.member.role


def require_job_access(*allowed_roles: Role):
    """Dependency factory for /jobs/{job_id} routes."""

    def _dependency(
        job_id: uuid.UUID,
        db: Session = Depends(get_db),
        user: User = Depends(get_current_user),
    ) -> JobAccess:
        from app.models.job import GenerationJob

        job = db.get(GenerationJob, job_id)
        member = None
        if job is not None:
            member = db.execute(
                select(ProjectMember).where(
                    ProjectMember.project_id == job.project_id,
                    ProjectMember.user_id == user.id,
                )
            ).scalar_one_or_none()
        if job is None or member is None:
            raise NotFoundError("generation job not found")
        if allowed_roles and member.role not in allowed_roles:
            raise HTTPException(
                status_code=403,
                detail=f"role {member.role.value} is not allowed to perform this operation",
            )
        return JobAccess(job, member, user)

    return _dependency


require_job_read = require_job_access()
require_job_write = require_job_access(Role.OWNER, Role.ADMIN, Role.EDITOR)


class ReviewAccess:
    """Resolved review + the caller's project membership."""

    def __init__(self, review, member: ProjectMember, user: User):
        self.review = review
        self.member = member
        self.user = user

    @property
    def role(self) -> Role:
        return self.member.role


def require_review_access(*allowed_roles: Role):
    """Dependency factory for /reviews/{review_id} routes."""

    def _dependency(
        review_id: uuid.UUID,
        db: Session = Depends(get_db),
        user: User = Depends(get_current_user),
    ) -> ReviewAccess:
        from app.models.review import Review

        review = db.get(Review, review_id)
        member = None
        if review is not None:
            member = db.execute(
                select(ProjectMember).where(
                    ProjectMember.project_id == review.project_id,
                    ProjectMember.user_id == user.id,
                )
            ).scalar_one_or_none()
        if review is None or member is None:
            raise NotFoundError("review not found")
        if allowed_roles and member.role not in allowed_roles:
            raise HTTPException(
                status_code=403,
                detail=f"role {member.role.value} is not allowed to perform this operation",
            )
        return ReviewAccess(review, member, user)

    return _dependency


require_review_read = require_review_access()


class ExportAccess:
    """Resolved export package + the caller's project membership."""

    def __init__(self, package, member: ProjectMember, user: User):
        self.package = package
        self.member = member
        self.user = user

    @property
    def role(self) -> Role:
        return self.member.role


def require_export_access(*allowed_roles: Role):
    """Dependency factory for /exports/{export_id} routes.

    The package's project is resolved server-side; non-members get
    404 (the export is not leaked across projects), insufficient
    roles get 403.
    """

    def _dependency(
        export_id: uuid.UUID,
        db: Session = Depends(get_db),
        user: User = Depends(get_current_user),
    ) -> ExportAccess:
        from app.models.export import ExportPackage

        package = db.get(ExportPackage, export_id)
        member = None
        if package is not None:
            member = db.execute(
                select(ProjectMember).where(
                    ProjectMember.project_id == package.project_id,
                    ProjectMember.user_id == user.id,
                )
            ).scalar_one_or_none()
        if package is None or member is None:
            raise NotFoundError("export not found")
        if allowed_roles and member.role not in allowed_roles:
            raise HTTPException(
                status_code=403,
                detail=f"role {member.role.value} is not allowed to perform this operation",
            )
        return ExportAccess(package, member, user)

    return _dependency


require_export_read = require_export_access()
