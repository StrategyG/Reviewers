"""MCP single-user auth model (stdio transport).

The stdio transport has no per-request bearer token: the server acts
as ONE configured user (``GDE_MCP_USER_EMAIL``). That user's project
roles are enforced exactly like the REST API (``app/api/v1/deps.py``):

- a non-member gets a 404-style ``not_found`` (project existence is
  not leaked);
- a member with an insufficient role gets a 403-style ``forbidden``.

Every MCP action is recorded in the audit log as this user because
all tools call the same service layer with ``actor=<mcp user>``.

The streamable-HTTP transport (``app/mcp/http.py``) does NOT use this
single user: it authenticates every request with a REST JWT and binds
that request's user via ``current_mcp_user_id`` above.
"""

from __future__ import annotations

import contextvars
import uuid
from contextlib import contextmanager

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.domain.enums import Role
from app.domain.errors import ForbiddenError, NotFoundError
from app.models.project import Project, ProjectMember
from app.models.user import User


class McpConfigError(RuntimeError):
    """The MCP server is misconfigured (missing/unknown user)."""


# ---------------------------------------------------------------------------
# Per-request actor (streamable-HTTP transport)
# ---------------------------------------------------------------------------
# The stdio transport acts as ONE configured user (``GDE_MCP_USER_EMAIL``,
# resolved by ``resolve_mcp_user`` below). The streamable-HTTP transport
# instead authenticates EVERY request with a REST JWT
# (``app/mcp/http.py``): the auth middleware resolves the token's user
# and binds that user's id here for the duration of the request, so
# every tool in the request runs as THAT user. The var is empty on the
# stdio path, where ``resolve_mcp_user`` still applies.
#
# Only the user id is stored (never the ORM row): the tool's own
# session loads the row, so no detached instance can leak across the
# middleware/tool session boundary. The middleware resets the var in a
# ``finally``; each request's server task gets a copy of the context at
# spawn time, so one request's actor can never bleed into the next.
current_mcp_user_id: contextvars.ContextVar[uuid.UUID | None] = (
    contextvars.ContextVar("gde_mcp_user_id", default=None)
)


# ---------------------------------------------------------------------------
# Per-request agent token (streamable-HTTP transport, P6)
# ---------------------------------------------------------------------------
# The id of the AgentToken the current request authenticated with
# (None for JWT requests and for the stdio transport, where no token
# is involved). ``_session`` reads this to enforce the token's scopes
# (``_check_token_scope``); a read-scoped token may only call read
# tools. Same storage rule as the user id above: only the id, never
# the ORM row — the scope check loads the row in the tool's own
# session.
current_mcp_token_id: contextvars.ContextVar[uuid.UUID | None] = (
    contextvars.ContextVar("gde_mcp_token_id", default=None)
)


@contextmanager
def mcp_token_context(token_id: uuid.UUID | None):
    """Bind (or clear) the agent-token id for the current request."""
    token = current_mcp_token_id.set(token_id)
    try:
        yield
    finally:
        current_mcp_token_id.reset(token)


@contextmanager
def mcp_user_context(user_id: uuid.UUID):
    """Bind ``user_id`` as the MCP actor for the enclosed request."""
    token = current_mcp_user_id.set(user_id)
    try:
        yield
    finally:
        current_mcp_user_id.reset(token)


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
