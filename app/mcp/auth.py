"""MCP single-user auth model (stdio transport).

The stdio transport has no per-request bearer token: the server acts
as ONE configured user (``GDE_MCP_USER_EMAIL``). That user's project
roles are enforced exactly like the REST API (``app/api/v1/deps.py``):

- a non-member gets a 404-style ``not_found`` (project existence is
  not leaked);
- a member with an insufficient role gets a 403-style ``forbidden``.

Every MCP action is recorded in the audit log as this user because
all tools call the same service layer with ``actor=<mcp user>``.

HTTP/SSE + OAuth multi-user auth is an explicit follow-up, not part
of this module — see ``docs/MCP.md``.
"""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.domain.enums import Role
from app.domain.errors import ForbiddenError, NotFoundError
from app.models.project import Project, ProjectMember
from app.models.user import User


class McpConfigError(RuntimeError):
    """The MCP server is misconfigured (missing/unknown user)."""


def get_mcp_user_email() -> str:
    """Configured MCP user email, or raise a clear config error."""
    email = (settings.mcp_user_email or "").strip()
    if not email:
        raise McpConfigError(
            "GDE_MCP_USER_EMAIL is not set: the MCP server acts as a single "
            "configured user. Set it to the email of an existing user in the "
            "database (see docs/MCP.md)."
        )
    return email


def resolve_mcp_user(db: Session) -> User:
    """Load the configured MCP user row, or fail fast with a clear error."""
    email = get_mcp_user_email()
    user = db.execute(select(User).where(User.email == email)).scalar_one_or_none()
    if user is None:
        raise McpConfigError(
            f"MCP user '{email}' does not exist in the database: register "
            "that user (POST /api/v1/auth/register) or point "
            "GDE_MCP_USER_EMAIL at an existing user."
        )
    return user


def require_membership(
    db: Session,
    *,
    project_id: uuid.UUID,
    user: User,
    allowed_roles: frozenset[Role] | set[Role] | None = None,
) -> ProjectMember:
    """Resolve project + membership; mirror ``require_project_access``.

    Non-members (or a missing project) get ``NotFoundError``; members
    with an insufficient role get ``ForbiddenError``.
    """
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
        raise NotFoundError("project not found")
    if allowed_roles is not None and member.role not in allowed_roles:
        raise ForbiddenError(
            f"role {member.role.value} is not allowed to perform this operation"
        )
    return member
