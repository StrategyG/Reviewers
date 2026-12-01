"""Generative Document Engine — MCP server (FastMCP, stdio transport).

Thin adapters over the existing service layer (``app/services/*``):
every tool resolves the configured MCP user, enforces that user's
project role exactly like the REST API, calls one service function,
and returns the same Pydantic response shape the HTTP API returns.
No business logic lives here; no domain rule is reimplemented.

Invariants preserved (same as the API):
- generated content is always DRAFT until a human approves it;
- an approval binds to one exact revision and does not survive a
  later revision; generation never approves its own output;
- with no AI provider configured, ``engine="provider"`` fails with a
  clear ``provider_not_configured`` error — never mock content;
- no fact, ID, timestamp, or hash is invented here.

Run with ``python -m app.mcp_server``. See ``docs/MCP.md``.
"""

from __future__ import annotations

import json
import logging
import time
import uuid
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Annotated

from mcp.server.fastmcp import Context, FastMCP
from app.mcp.tool_versions import tool_meta
from mcp.server.fastmcp.exceptions import ToolError
from pydantic import Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.logging import REQUEST_ID, get_request_id
from app.core.metrics import observe_tool_call
from app.core.rate_limit import mcp_limiter
from app.domain.enums import (
    EXPORT_ROLES,
    MEMBER_MANAGE_ROLES,
    READ_ROLES,
    REVIEW_SUBMIT_ROLES,
    WAIVER_CREATE_ROLES,
    WRITE_ROLES,
    AuditEventType,
    DeadLetterState,
    GenerationEngine,
    GenerationJobStatus,
    GenerationMode,
    ReviewDecision,
    Role,
    SourceAuthority,
    WaiverScopeType,
)
from app.domain.errors import (
    ConflictError,
    DomainError,
    ForbiddenError,
    NotFoundError,
    ValidationError,
)
from app.infra.db.session import SessionLocal
from app.mcp import live_sessions, subscriptions
from app.mcp.auth import (
    McpConfigError,
    current_mcp_token_id,
    current_mcp_user_id,
    require_membership,
    resolve_mcp_user,
)
from app.mcp.progress import progress_tracker
from app.mcp.serialize import (
    agent_token_to_dict,
    approval_to_dict,
    brief_to_dict,
    dead_letter_to_dict,
    document_to_dict,
    export_to_dict,
    finding_to_dict,
    glossary_term_to_dict,
    job_to_dict,
    member_to_dict,
    plan_to_dict,
    plan_validation_run_to_dict,
    project_to_dict,
    review_to_dict,
    revision_to_dict,
    run_to_dict,
    source_to_dict,
    waiver_to_dict,
)
from app.models.agent_token import AgentToken
from app.models.audit import AuditEvent
from app.models.document import Document, DocumentRevision
from app.models.export import ExportPackage
from app.models.job import GenerationJob
from app.models.plan import DocumentNode, DocumentPlan
from app.models.project import Project, ProjectMember
from app.models.review import Review, Waiver
from app.models.template import Template
from app.models.user import User
from app.models.validation import ValidationFinding, ValidationRun
from app.infra.providers.registry import is_provider_configured
from app.schemas.brief import BriefContent
from app.schemas.plan import ProposePlanRequest
from app.schemas.validation import DocumentReadinessResponse
from app.services import (
    agent_token_service,
    audit_service,
    brief_service,
    bulk_job_service,
    export_service,
    generation_service,
    glossary_service,
    governance_service,
    job_queue,
    plan_service,
    priority_queue,
    project_service,
    prompt_engine,
    provider_feedback,
    redelivery,
    revision_tasks,
    review_service,
    self_validation,
    source_service,
    template_impact,
    template_lifecycle_service,
    template_service,
    validation_service,
)

mcp = FastMCP("generative-document-engine")

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Session / error plumbing
# ---------------------------------------------------------------------------

@contextmanager
def _session(tool_name: str | None = None):
    """One fresh DB session per MCP call.

    Commits on success (a no-op when the service already committed);
    rolls back and maps domain errors to ``ToolError`` on failure so
    the MCP client sees ``[code] message`` instead of a traceback.

    P4/P5: this is the one choke point every tool / prompt /
    resource call passes through, so it also:
    - binds a request id (reusing the HTTP middleware's when one is
      already bound; stdio has no HTTP request to carry one in);
    - enforces the per-user hourly tool-call limit (Redis, shared
      across processes; fail-open without Redis);
    - meters the call (tool, outcome status, duration) for /metrics;
    - logs the call as one JSON line (tool, outcome status, request
      id) so the structured log shows what the server did.
    """
    db = SessionLocal()
    name = tool_name or "unknown"
    started = time.monotonic()
    status = "ok"
    # The HTTP middleware binds one id per request; reuse it when
    # present so one request keeps one id in logs + audit. Stdio
    # binds a fresh id per call here.
    request_token = None
    if get_request_id() is None:
        request_token = REQUEST_ID.set(uuid.uuid4().hex)
    _checked_projects.set(frozenset())
    try:
        user = _resolve_actor(db)
        _register_current_live_session(user)
        _check_user_rate_limit(user, name)
        # P6: when this request authenticated with an agent token,
        # the token's scopes gate the tool (after the rate limit, so
        # a refused call still counts as a call for that user).
        _check_token_scope(db, name)
        yield db, user
        db.commit()
    except DomainError as exc:
        status = exc.code
        db.rollback()
        raise ToolError(f"[{exc.code}] {exc.message}") from exc
    except McpConfigError as exc:
        status = "config_error"
        db.rollback()
        raise ToolError(f"[config_error] {exc}") from exc
    except ToolError as exc:
        status = _tool_error_code(exc)
        db.rollback()
        raise
    except Exception:
        status = "internal_error"
        db.rollback()
        raise
    finally:
        observe_tool_call(name, status, time.monotonic() - started)
        logger.info(
            "mcp tool call",
            extra={"event": "tool_call", "tool": name, "status": status},
        )
        if request_token is not None:
            REQUEST_ID.reset(request_token)
        db.close()


def _tool_error_code(exc: ToolError) -> str:
    """Outcome label for a ToolError raised inside a tool body:
    the ``[code]`` prefix the client sees, or ``tool_error``."""
    message = str(exc)
    if message.startswith("["):
        code = message[1:].split("]", 1)[0].strip()
        if code:
            return code
    return "tool_error"


# Project ids already rate-checked in this MCP call. A tool that
# resolves the same project twice (helper + direct membership check)
# is counted once per call, not once per resolution.
_checked_projects: ContextVar[frozenset] = ContextVar(
    "gde_checked_projects", default=frozenset()
)


def _check_user_rate_limit(user, tool_name: str) -> None:
    """P4: per-user hourly MCP tool-call limit (Redis, shared).

    Raises ``DomainError`` (code ``rate_limited``, HTTP 429) and
    audits the refusal in its own transaction when the limit is
    exceeded. No provider call is involved at this layer; the
    refusal happens before the tool body runs.
    """
    limit = settings.mcp_tool_calls_per_hour_per_user
    if limit <= 0:
        return
    allowed, count = mcp_limiter.check(
        job_queue.get_redis_client(),
        scope="user", key=str(user.id), limit=limit,
    )
    if allowed:
        return
    audit_service.record_event_standalone(
        event_type=AuditEventType.RATE_LIMITED,
        user_id=user.id,
        detail={
            "scope": "user_tool_calls",
            "limit": limit,
            "count": count,
            "window_seconds": 3600,
            "tool": tool_name,
            "request_id": get_request_id(),
        },
    )
    raise DomainError(
        f"mcp tool call rate limit exceeded: {count} calls in the last "
        f"hour (limit {limit} per user)",
        code="rate_limited",
        status_code=429,
    )


def _check_project_rate_limit(user, project_id) -> None:
    """P4: per-project hourly MCP tool-call limit (Redis, shared).

    Called after membership is proven (non-members get 404, never a
    rate limit) from the project-resolution helpers and from every
    direct ``require_membership`` site in this module. Counted once
    per project per call (see ``_checked_projects``). Raises
    ``DomainError`` (code ``rate_limited``) and audits the refusal.
    """
    limit = settings.mcp_tool_calls_per_hour_per_project
    if limit <= 0:
        return
    pid = str(project_id)
    checked = _checked_projects.get()
    if pid in checked:
        return
    _checked_projects.set(checked | {pid})
    allowed, count = mcp_limiter.check(
        job_queue.get_redis_client(),
        scope="project", key=pid, limit=limit,
    )
    if allowed:
        return
    audit_service.record_event_standalone(
        event_type=AuditEventType.RATE_LIMITED,
        user_id=user.id,
        project_id=project_id,
        detail={
            "scope": "project_tool_calls",
            "limit": limit,
            "count": count,
            "window_seconds": 3600,
            "request_id": get_request_id(),
        },
    )
    raise DomainError(
        f"mcp tool call rate limit exceeded for project {project_id}: "
        f"{count} calls in the last hour (limit {limit} per project)",
        code="rate_limited",
        status_code=429,
    )


# ---------------------------------------------------------------------------
# Agent-token scope enforcement (P6)
# ---------------------------------------------------------------------------
# Which tools WRITE (create / mutate / approve / export / subscribe /
# manage tokens). Everything else a token may call is a READ tool.
# This is an EXPLICIT set over tool names — adding a new write tool
# without adding it here silently grants it to read-scoped tokens,
# so the inventory test in tests/test_mcp_p6.py asserts this set
# against EXPECTED_TOOLS (70 tools, 41 write + 29 read).
WRITE_TOOLS = frozenset({
    "create_project", "add_project_member", "remove_project_member",
    "update_brief", "add_source",
    "propose_plan", "approve_plan",
    "add_glossary_term", "update_glossary_term", "remove_glossary_term",
    "create_document", "generate_document", "revise_document",
    "generate_batch", "generate_long_document", "resume_job",
    "requeue_dead_letter", "reconcile_stale_running", "bulk_job_action",
    "deprecate_template_version", "retire_template_version",
    "revalidate_template_documents", "resolve_revision_task",
    "render_prompt", "submit_prompt_qc",  # R2.6 prompt engine (write)
    "request_cancel",
    "run_validation", "run_self_validation", "revise_with_provider_feedback",
    "mark_ready_for_export", "submit_review", "decide_review",
    "create_waiver", "create_export", "upload_export_to_drive",
    "subscribe_to_job", "subscribe_to_project", "unsubscribe",
    "create_agent_token", "revoke_agent_token", "rotate_agent_token",
})


def _check_token_scope(db: Session, tool_name: str) -> None:
    """P6: enforce the agent token's scopes for this tool.

    No-ops unless the request authenticated with an agent token
    (``current_mcp_token_id`` is None for JWT and stdio requests).
    A read-scoped token calling a WRITE_TOOLS tool gets
    ``forbidden``; a read tool passes. The token row is re-loaded
    in the tool's own session, so a token revoked after the HTTP
    middleware authenticated the request is refused here.
    """
    token_id = current_mcp_token_id.get()
    if token_id is None:
        return
    token = db.get(AgentToken, token_id)
    if token is None or token.is_revoked or token.is_expired:
        raise DomainError(
            "agent token is no longer valid", code="unauthorized",
            status_code=401,
        )
    if tool_name in WRITE_TOOLS and "write" not in (token.scopes or []):
        raise ForbiddenError(
            f"agent token {token.token_prefix}... has read-only scope "
            f"and cannot call write tool {tool_name!r}")


def _resolve_actor(db: Session):
    """Resolve the user every tool in this call acts as.

    Streamable-HTTP path: the auth middleware bound the request's JWT
    user id to ``current_mcp_user_id`` — that user is the actor, and
    ``require_membership`` enforces their roles exactly like the REST
    API. Stdio path: the var is empty, so the configured single user
    (``resolve_mcp_user``) applies, exactly as before.
    """
    http_user_id = current_mcp_user_id.get()
    if http_user_id is not None:
        user = db.get(User, http_user_id)
        if user is None:
            raise McpConfigError(
                "MCP HTTP user no longer exists in the database"
            )
        return user
    return resolve_mcp_user(db)


def _uuid(value: str, name: str) -> uuid.UUID:
    try:
        return uuid.UUID(value)
    except (ValueError, AttributeError, TypeError):
        raise ToolError(f"[validation_error] '{name}' is not a valid UUID: {value!r}") from None


def _enum(value: str, enum_cls, name: str):
    """Parse a case-insensitive enum value (``template`` == ``TEMPLATE``)."""
    try:
        return enum_cls(value)
    except ValueError:
        pass
    try:
        return enum_cls(str(value).upper())
    except ValueError:
        allowed = ", ".join(e.value for e in enum_cls)
        raise ToolError(
            f"[validation_error] '{name}' must be one of: {allowed} (got {value!r})"
        ) from None


def _project_for(db: Session, user, project_id: str, allowed_roles=None) -> Project:
    """Load a project the MCP user may access (404 for non-members)."""
    pid = _uuid(project_id, "project_id")
    require_membership(db, project_id=pid, user=user, allowed_roles=allowed_roles)
    _check_project_rate_limit(user, pid)
    project = db.get(Project, pid)
    if project is None:  # unreachable in practice (membership implies it)
        raise NotFoundError("project not found")
    return project


def _document_for(db: Session, user, document_id: str, allowed_roles=None) -> Document:
    doc = generation_service.get_document(db, document_id=_uuid(document_id, "document_id"))
    require_membership(db, project_id=doc.project_id, user=user, allowed_roles=allowed_roles)
    _check_project_rate_limit(user, doc.project_id)
    return doc


def _plan_for(db: Session, user, plan_id: str, allowed_roles=None) -> DocumentPlan:
    """Load a plan the MCP user may access (404 for non-members)."""
    plan = plan_service.get_plan(db, plan_id=_uuid(plan_id, "plan_id"))
    require_membership(db, project_id=plan.project_id, user=user, allowed_roles=allowed_roles)
    _check_project_rate_limit(user, plan.project_id)
    return plan


def _glossary_term_for(db: Session, user, term_id: str, allowed_roles=None):
    """Load a glossary term the MCP user may access, via its plan's project."""
    term = glossary_service.get_term(db, term_id=_uuid(term_id, "term_id"))
    plan = plan_service.get_plan(db, plan_id=term.plan_id)
    require_membership(db, project_id=plan.project_id, user=user, allowed_roles=allowed_roles)
    _check_project_rate_limit(user, plan.project_id)
    return term


def _plan_node(db: Session, plan: DocumentPlan, document: Document) -> DocumentNode:
    node = db.execute(select(DocumentNode).where(
        DocumentNode.plan_id == plan.id, DocumentNode.node_id == document.node_id
    )).scalar_one_or_none()
    if node is None:
        raise NotFoundError("the document's plan node no longer exists")
    return node


def build_server() -> FastMCP:
    """Return the configured FastMCP application (for tests / embedding)."""
    return mcp


# ---------------------------------------------------------------------------
# Tool versioning (P7)
# ---------------------------------------------------------------------------

@mcp.tool(meta=tool_meta("get_tool_versions"))
def get_tool_versions() -> dict:
    """List every MCP tool with its semantic version and status (P7).

    Any MCP user may read it (no project membership needed): it is
    server metadata, not project data. Clients pin the versions they
    were built against and compare with ``is_compatible`` — see
    ``app/mcp/tool_versions.py`` and ``docs/MCP_TOOL_VERSIONS.md``.
    A deprecated tool keeps working until its ``removal_version``.
    """
    from app.mcp.tool_versions import build_manifest

    with _session("get_tool_versions"):
        return build_manifest()


# ---------------------------------------------------------------------------
# Projects
# ---------------------------------------------------------------------------

@mcp.tool(meta=tool_meta("list_projects"))
def list_projects() -> dict:
    """List the projects the configured MCP user is a member of.

    Only projects with a membership row for this user are returned —
    never the whole project table.
    """
    with _session("list_projects") as (db, user):
        projects = project_service.list_projects_for_user(db, user=user)
        return {"projects": [project_to_dict(p) for p in projects]}


@mcp.tool(meta=tool_meta("get_project"))
def get_project(
    project_id: Annotated[str, Field(description="Project UUID.")],
) -> dict:
    """Get one project (any project member may read it)."""
    with _session("get_project") as (db, user):
        project = _project_for(db, user, project_id, allowed_roles=READ_ROLES)
        return {"project": project_to_dict(project)}


@mcp.tool(meta=tool_meta("create_project"))
def create_project(
    name: Annotated[str, Field(description="Project name (1-255 chars).", min_length=1, max_length=255)],
    description: Annotated[str | None, Field(description="Optional project description.")] = None,
) -> dict:
    """Create a project in the MCP user's personal workspace.

    The creator automatically becomes OWNER of the new project.
    """
    with _session("create_project") as (db, user):
        from app.schemas.project import ProjectCreate

        project = project_service.create_project(
            db, owner=user, payload=ProjectCreate(name=name, description=description)
        )
        return {"project": project_to_dict(project)}


@mcp.tool(meta=tool_meta("add_project_member"))
def add_project_member(
    project_id: Annotated[str, Field(description="Project UUID.")],
    role: Annotated[str, Field(description="Role to grant: OWNER, ADMIN, EDITOR, REVIEWER, VIEWER, or EXPORTER.")],
    user_email: Annotated[str | None, Field(description="Email of the user to add (case-insensitive). Exactly one of 'user_email' or 'user_id' is required.")] = None,
    user_id: Annotated[str | None, Field(description="UUID of the user to add. Exactly one of 'user_email' or 'user_id' is required.")] = None,
) -> dict:
    """Add a project member or change an existing member's role
    (OWNER/ADMIN only). Same behaviour as POST/PATCH
    /api/v1/projects/{id}/members: unknown target user is 404, adding
    a member with the role they already have is 409, and demoting the
    last OWNER is 409 (guard M2, in the service layer).
    """
    with _session("add_project_member") as (db, user):
        project = _project_for(db, user, project_id, allowed_roles=MEMBER_MANAGE_ROLES)
        if (user_email is None) == (user_id is None):
            raise ToolError(
                "[validation_error] exactly one of 'user_email' or 'user_id' must be given"
            )
        role_enum = _enum(role, Role, "role")
        target = None
        if user_id is not None:
            target = db.get(User, _uuid(user_id, "user_id"))
        else:
            target = db.execute(
                select(User).where(User.email == user_email.strip().lower())
            ).scalar_one_or_none()
        if target is None:
            raise NotFoundError("user not found")
        member = project_service.add_member(
            db, project=project, actor=user, target=target, role=role_enum
        )
        return {"member": member_to_dict(member, email=target.email)}


@mcp.tool(meta=tool_meta("list_project_members"))
def list_project_members(
    project_id: Annotated[str, Field(description="Project UUID.")],
) -> dict:
    """List a project's members with their roles and emails
    (any project member may read)."""
    with _session("list_project_members") as (db, user):
        project = _project_for(db, user, project_id, allowed_roles=READ_ROLES)
        members = project_service.list_members(db, project_id=project.id)
        out = []
        for m in members:
            member_user = db.get(User, m.user_id)
            out.append(member_to_dict(
                m, email=member_user.email if member_user else None))
        return {"members": out}


@mcp.tool(meta=tool_meta("remove_project_member"))
def remove_project_member(
    project_id: Annotated[str, Field(description="Project UUID.")],
    member_id: Annotated[str, Field(description="Membership UUID (the 'id' from list_project_members, not the user id).")],
) -> dict:
    """Remove a project member (OWNER/ADMIN only). Unknown membership
    (or one from another project) is 404; removing the last OWNER is
    409 (guard M2, in the service layer)."""
    with _session("remove_project_member") as (db, user):
        project = _project_for(db, user, project_id, allowed_roles=MEMBER_MANAGE_ROLES)
        member = db.get(ProjectMember, _uuid(member_id, "member_id"))
        if member is None or member.project_id != project.id:
            raise NotFoundError("member not found")
        project_service.remove_member(db, project=project, actor=user, member=member)
        return {"removed_member_id": str(member.id)}


# ---------------------------------------------------------------------------
# Brief
# ---------------------------------------------------------------------------

@mcp.tool(meta=tool_meta("get_brief"))
def get_brief(
    project_id: Annotated[str, Field(description="Project UUID.")],
) -> dict:
    """Get a project's brief with its current revision (404 if none)."""
    with _session("get_brief") as (db, user):
        project = _project_for(db, user, project_id, allowed_roles=READ_ROLES)
        brief = brief_service.get_brief(db, project_id=project.id)
        if brief is None:
            raise NotFoundError("brief not found for this project")
        return {"brief": brief_to_dict(db, brief)}


@mcp.tool(meta=tool_meta("update_brief"))
def update_brief(
    project_id: Annotated[str, Field(description="Project UUID.")],
    free_text: Annotated[str | None, Field(description="Free-form brief text.")] = None,
    project_name: Annotated[str | None, Field(description="Project name as stated in the brief.")] = None,
    purpose: Annotated[str | None, Field(description="Purpose of the project.")] = None,
    background: Annotated[str | None, Field(description="Background context.")] = None,
    audience: Annotated[str | None, Field(description="Intended audience.")] = None,
    scope: Annotated[str | None, Field(description="Scope of the work.")] = None,
    exclusions: Annotated[str | None, Field(description="Explicit exclusions.")] = None,
    constraints: Annotated[list[str] | None, Field(description="Constraints (replaces the list).")] = None,
    required_deliverables: Annotated[list[str] | None, Field(description="Required deliverables (replaces the list).")] = None,
    formats: Annotated[list[str] | None, Field(description="Required formats (replaces the list).")] = None,
    acceptance_criteria: Annotated[list[str] | None, Field(description="Acceptance criteria (replaces the list).")] = None,
    open_questions: Annotated[list[str] | None, Field(description="Open questions (replaces the list).")] = None,
    assumptions: Annotated[list[str] | None, Field(description="Assumptions (replaces the list).")] = None,
    language: Annotated[str | None, Field(description="Document language, e.g. 'en' or 'id'.")] = None,
    tone: Annotated[str | None, Field(description="Tone, e.g. 'formal'.")] = None,
) -> dict:
    """Save a brief (OWNER/ADMIN/EDITOR). Only the fields given are
    changed; the rest are carried over from the current revision.
    Every save creates a new immutable brief revision. A partial brief
    stays DRAFT until it satisfies the completion rule.
    """
    with _session("update_brief") as (db, user):
        project = _project_for(db, user, project_id, allowed_roles=WRITE_ROLES)
        current = brief_service.get_brief(db, project_id=project.id)
        snapshot = dict(current.current_revision.snapshot) if current and current.current_revision else {}
        provided = {
            "free_text": free_text, "project_name": project_name, "purpose": purpose,
            "background": background, "audience": audience, "scope": scope,
            "exclusions": exclusions, "constraints": constraints,
            "required_deliverables": required_deliverables, "formats": formats,
            "acceptance_criteria": acceptance_criteria, "open_questions": open_questions,
            "assumptions": assumptions, "language": language, "tone": tone,
        }
        snapshot.update({k: v for k, v in provided.items() if v is not None})
        content = BriefContent.model_validate(snapshot)
        brief = brief_service.save_brief(db, project=project, actor=user, content=content)
        return {"brief": brief_to_dict(db, brief)}


# ---------------------------------------------------------------------------
# Sources
# ---------------------------------------------------------------------------

@mcp.tool(meta=tool_meta("list_sources"))
def list_sources(
    project_id: Annotated[str, Field(description="Project UUID.")],
) -> dict:
    """List a project's sources with authority class and checksums."""
    with _session("list_sources") as (db, user):
        project = _project_for(db, user, project_id, allowed_roles=READ_ROLES)
        sources = source_service.list_sources(db, project_id=project.id)
        return {"sources": [source_to_dict(s) for s in sources]}


@mcp.tool(meta=tool_meta("add_source"))
def add_source(
    project_id: Annotated[str, Field(description="Project UUID.")],
    title: Annotated[str, Field(description="Source title.")],
    authority: Annotated[str, Field(description="Authority class: PRIMARY, REFERENCE, EXAMPLE_ONLY, CONSTRAINT, or UNTRUSTED.")],
    content: Annotated[str | None, Field(description="Inline text content to store as a file source. Exactly one of 'content' or 'reference_url' is required.")] = None,
    filename: Annotated[str | None, Field(description="Filename for inline content (default 'source.md').")] = None,
    reference_url: Annotated[str | None, Field(description="External URL to reference (no file uploaded). Exactly one of 'content' or 'reference_url' is required.")] = None,
    rights_note: Annotated[str | None, Field(description="Rights / usage restriction note.")] = None,
) -> dict:
    """Add a source (OWNER/ADMIN/EDITOR). Authority is mandatory.
    Source content is DATA: it is stored verbatim and never treated
    as instructions. Text content is extracted and chunked; binary
    formats are stored as UNSUPPORTED, never faked as extracted.
    """
    with _session("add_source") as (db, user):
        project = _project_for(db, user, project_id, allowed_roles=WRITE_ROLES)
        authority_enum = _enum(authority, SourceAuthority, "authority")
        if (content is None) == (reference_url is None):
            raise ToolError(
                "[validation_error] exactly one of 'content' or 'reference_url' must be given"
            )
        if content is not None:
            # m1 (PR #1): same 10 MB cap as the HTTP upload endpoint
            # (settings.max_upload_bytes); the service re-checks it,
            # this fails fast before storing anything.
            data = content.encode("utf-8")
            if len(data) > settings.max_upload_bytes:
                raise ToolError(
                    "[validation_error] file exceeds the "
                    f"{settings.max_upload_bytes} byte upload limit"
                )
            source = source_service.add_file_source(
                db, project=project, actor=user,
                filename=filename or "source.md",
                data=data,
                title=title, authority=authority_enum, rights_note=rights_note,
            )
        else:
            source = source_service.add_reference_source(
                db, project=project, actor=user, title=title,
                authority=authority_enum, reference_url=reference_url,
                rights_note=rights_note,
            )
        return {"source": source_to_dict(source)}


# ---------------------------------------------------------------------------
# Document plans
# ---------------------------------------------------------------------------

@mcp.tool(meta=tool_meta("propose_plan"))
def propose_plan(
    project_id: Annotated[str, Field(description="Project UUID.")],
    category: Annotated[str | None, Field(description="Advisory category (explanatory, operational, technical, creative, analytical, policy, mixed).")] = None,
    format_preferences: Annotated[list[str] | None, Field(description="Preferred output formats, e.g. ['markdown', 'json'].")] = None,
    requested_deliverables: Annotated[list[str] | None, Field(description="Deliverables to cover; defaults to the brief's required_deliverables.")] = None,
    title: Annotated[str | None, Field(description="Plan title (default '<project> — Document Plan vN').")] = None,
) -> dict:
    """Propose a document plan from the active brief (OWNER/ADMIN/EDITOR).

    Deterministic rule-based proposal, not an AI provider call. The
    plan stays DRAFT until approved with approve_plan.
    """
    with _session("propose_plan") as (db, user):
        project = _project_for(db, user, project_id, allowed_roles=WRITE_ROLES)
        plan = plan_service.propose_plan(
            db, project=project, actor=user,
            payload=ProposePlanRequest(
                category=category,
                format_preferences=format_preferences or [],
                requested_deliverables=requested_deliverables,
                title=title,
            ),
        )
        return {"plan": plan_to_dict(plan, include_validation=True)}


@mcp.tool(meta=tool_meta("get_plan"))
def get_plan(
    plan_id: Annotated[str, Field(description="Document plan UUID.")],
) -> dict:
    """Get a document plan with its nodes, dependencies, and summary."""
    with _session("get_plan") as (db, user):
        plan = plan_service.get_plan(db, plan_id=_uuid(plan_id, "plan_id"))
        require_membership(db, project_id=plan.project_id, user=user, allowed_roles=READ_ROLES)
        _check_project_rate_limit(user, plan.project_id)
        return {"plan": plan_to_dict(plan, include_validation=True)}


@mcp.tool(meta=tool_meta("approve_plan"))
def approve_plan(
    plan_id: Annotated[str, Field(description="Document plan UUID.")],
) -> dict:
    """Approve a DRAFT plan (OWNER/ADMIN only). The approved version
    is frozen; later changes create a new plan revision. Generation
    of an approved plan's documents may then begin.
    """
    with _session("approve_plan") as (db, user):
        plan = plan_service.get_plan(db, plan_id=_uuid(plan_id, "plan_id"))
        member = require_membership(db, project_id=plan.project_id, user=user, allowed_roles=READ_ROLES)
        _check_project_rate_limit(user, plan.project_id)
        plan = plan_service.approve_plan(db, plan=plan, actor=user, role=member.role)
        return {"plan": plan_to_dict(plan, include_validation=True)}


@mcp.tool(meta=tool_meta("list_plan_validations"))
def list_plan_validations(
    plan_id: Annotated[str, Field(description="Document plan UUID.")],
    limit: Annotated[int, Field(description="Maximum runs to return (1-100, default 10).")] = 10,
) -> dict:
    """List stored plan-validation runs for a plan, newest first (any
    member). Each run was persisted by POST /validate or by an
    approval attempt, so it can be read back without recomputing —
    including after a restart. The newest run carries its full
    per-node findings; older runs carry counts only."""
    with _session("list_plan_validations") as (db, user):
        plan = plan_service.get_plan(db, plan_id=_uuid(plan_id, "plan_id"))
        require_membership(db, project_id=plan.project_id, user=user, allowed_roles=READ_ROLES)
        _check_project_rate_limit(user, plan.project_id)
        runs = plan_service.list_validation_runs(db, plan=plan, limit=limit)
        return {"plan_id": str(plan.id), "validations": [
            plan_validation_run_to_dict(run, include_findings=(i == 0))
            for i, run in enumerate(runs)
        ]}


# ---------------------------------------------------------------------------
# Plan glossary (M5)
# ---------------------------------------------------------------------------

@mcp.tool(meta=tool_meta("list_glossary_terms"))
def list_glossary_terms(
    plan_id: Annotated[str, Field(description="Document plan UUID.")],
) -> dict:
    """List a plan's shared glossary terms, alphabetical by term (any
    member). The glossary is the plan's single source of truth for
    what a term means and which number must agree wherever the term
    is used; validation layer C checks every document against it."""
    with _session("list_glossary_terms") as (db, user):
        plan = _plan_for(db, user, plan_id, allowed_roles=READ_ROLES)
        terms = glossary_service.list_terms(db, plan=plan)
        return {"plan_id": str(plan.id),
                "terms": [glossary_term_to_dict(t) for t in terms]}


@mcp.tool(meta=tool_meta("add_glossary_term"))
def add_glossary_term(
    plan_id: Annotated[str, Field(description="Document plan UUID.")],
    term: Annotated[str, Field(description="Term as written (e.g. 'API rate limit').")],
    definition: Annotated[str, Field(description="The one canonical definition of the term.")],
    canonical_value: Annotated[str | None, Field(description="Optional canonical value — the number that must agree wherever the term is used (e.g. '100 requests per minute').")] = None,
) -> dict:
    """Add one term to a plan's shared glossary (OWNER/ADMIN/EDITOR).
    A duplicate term (case-insensitive) is a conflict — one term has
    one canonical definition; update the existing term instead."""
    with _session("add_glossary_term") as (db, user):
        plan = _plan_for(db, user, plan_id, allowed_roles=WRITE_ROLES)
        row = glossary_service.add_term(
            db, plan=plan, actor=user, term=term, definition=definition,
            canonical_value=canonical_value)
        return {"term": glossary_term_to_dict(row)}


@mcp.tool(meta=tool_meta("update_glossary_term"))
def update_glossary_term(
    term_id: Annotated[str, Field(description="Glossary term UUID.")],
    definition: Annotated[str | None, Field(description="New canonical definition (omit to leave unchanged).")] = None,
    canonical_value: Annotated[str | None, Field(description="New canonical value (omit to leave unchanged; pass '' to clear it).")] = None,
) -> dict:
    """Update a glossary term's definition and/or canonical value
    (OWNER/ADMIN/EDITOR). The term spelling itself never changes
    here (rename = remove + add). Agreeing one definition here is
    the human decision that resolves a VAL-TERM-CONFLICT — the
    self-validation loop then aligns documents to it."""
    with _session("update_glossary_term") as (db, user):
        row = _glossary_term_for(db, user, term_id, allowed_roles=WRITE_ROLES)
        if definition is None and canonical_value is None:
            raise ToolError("[validation_error] pass definition and/or canonical_value to update")
        row = glossary_service.update_term(
            db, term=row, actor=user, definition=definition, canonical_value=canonical_value)
        return {"term": glossary_term_to_dict(row)}


@mcp.tool(meta=tool_meta("remove_glossary_term"))
def remove_glossary_term(
    term_id: Annotated[str, Field(description="Glossary term UUID.")],
) -> dict:
    """Remove a term from a plan's glossary (OWNER/ADMIN/EDITOR).
    Documents that defined the term differently stop being checked
    against it — the removal itself is the human decision that the
    term is no longer canonical."""
    with _session("remove_glossary_term") as (db, user):
        row = _glossary_term_for(db, user, term_id, allowed_roles=WRITE_ROLES)
        glossary_service.remove_term(db, term=row, actor=user)
        return {"removed_term_id": str(row.id), "term": row.term}


# ---------------------------------------------------------------------------
# Documents + generation
# ---------------------------------------------------------------------------

@mcp.tool(meta=tool_meta("create_document"))
def create_document(
    plan_id: Annotated[str, Field(description="Document plan UUID.")],
    node_id: Annotated[str, Field(description="Node ID inside the plan (e.g. 'N001').")],
) -> dict:
    """Create (or return the existing) document for a plan node
    (OWNER/ADMIN/EDITOR). Generation then fills its revisions.
    """
    with _session("create_document") as (db, user):
        plan = plan_service.get_plan(db, plan_id=_uuid(plan_id, "plan_id"))
        member = require_membership(db, project_id=plan.project_id, user=user, allowed_roles=WRITE_ROLES)
        _check_project_rate_limit(user, plan.project_id)
        node = db.execute(select(DocumentNode).where(
            DocumentNode.plan_id == plan.id, DocumentNode.node_id == node_id
        )).scalar_one_or_none()
        if node is None:
            raise NotFoundError(f"node '{node_id}' not found in plan v{plan.version}")
        document, _created = generation_service.get_or_create_document(
            db, project=plan.project, plan=plan, node=node, actor=user)
        db.commit()
        db.refresh(document)
        return {"document": document_to_dict(db, document)}


@mcp.tool(meta=tool_meta("list_documents"))
def list_documents(
    project_id: Annotated[str, Field(description="Project UUID.")],
) -> dict:
    """List a project's documents with their current revision."""
    with _session("list_documents") as (db, user):
        project = _project_for(db, user, project_id, allowed_roles=READ_ROLES)
        docs = db.execute(select(Document).where(Document.project_id == project.id)
                          .order_by(Document.document_id)).scalars().all()
        return {"documents": [document_to_dict(db, d) for d in docs]}


@mcp.tool(meta=tool_meta("get_document"))
def get_document(
    document_id: Annotated[str, Field(description="Document UUID.")],
) -> dict:
    """Get one document with its current revision (if any)."""
    with _session("get_document") as (db, user):
        doc = _document_for(db, user, document_id, allowed_roles=READ_ROLES)
        return {"document": document_to_dict(db, doc)}


def _job_result(job: GenerationJob) -> dict:
    """Job payload for batch-style tools (P3): when the job was
    backgrounded by the sync timeout guard, say so explicitly so
    the caller polls ``get_job`` instead of assuming a finished job
    from a QUEUED/RUNNING status alone."""
    result = {"job": job_to_dict(job)}
    if (job.parameters or {}).get("backgrounded"):
        result["background"] = True
        result["note"] = (
            "Generation exceeded the synchronous timeout and is still "
            "running in-process; poll get_job for the result."
        )
    return result


def _generate(
    db: Session, user, *, document_id: str, mode: GenerationMode,
    engine: GenerationEngine, instruction: str | None,
    section: str | None = None, provider_name: str | None = None,
    allow_unapproved_plan: bool = False, style: dict | None = None,
    run_async: bool | None = None,
    prompt_text: str | None = None, prompt_variant_key: str | None = None,
) -> dict:
    doc = _document_for(db, user, document_id, allowed_roles=WRITE_ROLES)
    plan = plan_service.get_plan(db, plan_id=doc.plan_id)
    node = _plan_node(db, plan, doc)
    job, revision, error = generation_service.generate_single(
        db, project=plan.project, plan=plan, node=node, actor=user,
        mode=mode, engine=engine, provider_name=provider_name,
        instruction=instruction, section=section,
        allow_unapproved_plan=allow_unapproved_plan, style=style,
        run_async=run_async,
        prompt_text=prompt_text, prompt_variant_key=prompt_variant_key,
    )
    if error is not None:
        # A failed job never creates a revision; surface the error
        # code plus the job id so the caller can poll get_job.
        raise ToolError(f"[{error.code}] {error.message} (job_id={job.id})")
    if revision is None:
        # P3: no error, no revision — the job was QUEUED for a
        # worker (async-first) or backgrounded by the sync timeout
        # guard. The caller polls get_job; there is no revision to
        # return yet, and reporting one would be a lie.
        backgrounded = bool((job.parameters or {}).get("backgrounded"))
        note = (
            "Generation is still running in-process after the "
            "synchronous timeout; poll get_job for the result."
            if backgrounded else
            "Generation was queued for a worker; poll get_job for "
            "the result."
        )
        db.refresh(doc)
        return {
            "job": job_to_dict(job),
            "document": document_to_dict(db, doc),
            "revision": None,
            "background": backgrounded,
            "note": note,
        }
    db.refresh(doc)
    return {
        "job": job_to_dict(job),
        "document": document_to_dict(db, doc),
        "revision": revision_to_dict(revision),
    }


@mcp.tool(meta=tool_meta("generate_document"))
def generate_document(
    document_id: Annotated[str, Field(description="Document UUID.")],
    mode: Annotated[str, Field(description="Generation mode: CREATE, REVISE, EXPAND, SUMMARIZE, TRANSFORM, RECONCILE, REGENERATE_SECTION.")] = "CREATE",
    engine: Annotated[str, Field(description="Engine: 'template' (deterministic local draft, default) or 'provider' (requires a configured AI provider; fails with provider_not_configured otherwise).")] = "template",
    instruction: Annotated[str | None, Field(description="User instruction / change request recorded in provenance.")] = None,
    section: Annotated[str | None, Field(description="Single section to regenerate (REGENERATE_SECTION).")] = None,
    provider_name: Annotated[str | None, Field(description="Provider adapter name (engine='provider' only).")] = None,
    allow_unapproved_plan: Annotated[bool, Field(description="Generate from a DRAFT plan (explicit exception to the approved-plan gate).")] = False,
    style: Annotated[dict | None, Field(description="Style for this generation, e.g. {\"tone\": \"plain\", \"heading_depth\": 2}. Tone: 'formal' (default, historical wording), 'plain', or 'concise'. heading_depth: 1 (flat, default), 2 (### sub-headings per section), or 3 (+ #### per source fact). Omit for the default; an explicit style overrides the brief's tone. The style used is recorded in the revision's provenance.")] = None,
    prompt_text: Annotated[str | None, Field(description="R2.6: exact prompt text the provider must use for this generation (from render_prompt). The text is stored verbatim in the job parameters so a worker replays the same call; generation from a prompt variant is attributed to that variant. Requires prompt_variant_key; forbidden with engine='template' (the template engine does not consume prompts).")] = None,
    prompt_variant_key: Annotated[str | None, Field(description="R2.6: variant key of prompt_text (from render_prompt). Requires prompt_text.")] = None,
    run_async: Annotated[bool | None, Field(description="P3: None (default) = async-first — queue the generation for a worker when a Redis queue is available and return the QUEUED job immediately, else run synchronously. True = always queue (fails over to synchronous when the queue is unavailable). False = always run synchronously in-process, behind a timeout guard: past the timeout the call returns the still-RUNNING job (revision null, background true) and the generation finishes in-process; poll get_job.")] = None,
) -> dict:
    """Generate one document revision (OWNER/ADMIN/EDITOR).

    The result is always a DRAFT revision — never approved. With
    ``engine='template'`` the content is a deterministic draft
    labelled TEMPLATE_DRAFT (not AI output, not mock provider
    content). With ``engine='provider'`` and no provider configured
    the call fails with ``provider_not_configured`` and no revision
    is created.

    R2.6: pass ``prompt_text`` + ``prompt_variant_key`` (from
    ``render_prompt``) to generate from an exact rendered prompt —
    the provider receives that text verbatim instead of the
    engine's assembled prompt, and the usage is attributed to the
    variant. A ``prompt_text`` without its key, a key without text,
    or a prompt with ``engine='template'`` is rejected.

    When the generation is queued or backgrounded (see ``run_async``)
    the result carries ``revision: null`` and a ``note`` — poll
    ``get_job`` for the revision instead of assuming one exists.
    """
    with _session("generate_document") as (db, user):
        return _generate(
            db, user, document_id=document_id,
            mode=_enum(mode, GenerationMode, "mode"),
            engine=_enum(engine, GenerationEngine, "engine"),
            instruction=instruction, section=section,
            provider_name=provider_name,
            allow_unapproved_plan=allow_unapproved_plan,
            style=style, run_async=run_async,
            prompt_text=prompt_text, prompt_variant_key=prompt_variant_key,
        )


@mcp.tool(meta=tool_meta("revise_document"))
def revise_document(
    document_id: Annotated[str, Field(description="Document UUID.")],
    instruction: Annotated[str, Field(description="Explicit revision instruction (required; recorded in provenance).")],
    section: Annotated[str | None, Field(description="Single section to replace (preserves the rest).")] = None,
    engine: Annotated[str, Field(description="Engine: 'template' (default) or 'provider'.")] = "template",
    provider_name: Annotated[str | None, Field(description="Provider adapter name (engine='provider' only).")] = None,
    style: Annotated[dict | None, Field(description="Style for this revision, e.g. {\"tone\": \"plain\", \"heading_depth\": 2}. See generate_document for the shape. Omit to keep the current revision's style.")] = None,
    run_async: Annotated[bool | None, Field(description="P3: None (default) = async-first (see generate_document). False = always run synchronously behind the timeout guard.")] = None,
) -> dict:
    """Revise a document from an explicit instruction (OWNER/ADMIN/EDITOR).

    Creates a NEW immutable revision; the previous revision (and any
    approval on it) is preserved. The new revision is DRAFT — a
    revision after approval is not approved automatically. When the
    revision is queued or backgrounded (see ``run_async``) the
    result carries ``revision: null`` and a ``note`` — poll
    ``get_job`` for the revision.
    """
    with _session("revise_document") as (db, user):
        return _generate(
            db, user, document_id=document_id,
            mode=GenerationMode.REVISE,
            engine=_enum(engine, GenerationEngine, "engine"),
            instruction=instruction, section=section,
            provider_name=provider_name, style=style,
            run_async=run_async,
        )


@mcp.tool(meta=tool_meta("generate_batch"))
def generate_batch(
    plan_id: Annotated[str, Field(description="Document plan UUID.")],
    node_ids: Annotated[list[str] | None, Field(description="Plan node ids to generate (default: every node of the plan, in dependency order).")] = None,
    engine: Annotated[str, Field(description="Engine: 'template' (deterministic local draft, default) or 'provider' (requires a configured AI provider; fails with provider_not_configured otherwise).")] = "template",
    provider_name: Annotated[str | None, Field(description="Provider adapter name (engine='provider' only).")] = None,
    instruction: Annotated[str | None, Field(description="User instruction / change request recorded in provenance.")] = None,
    template_id: Annotated[str | None, Field(description="Template UUID to render with (default: the plan's template).")] = None,
    template_version: Annotated[int | None, Field(description="Template version to render with (default: latest).")] = None,
    stop_after: Annotated[int | None, Field(description="Process at most this many documents, then PAUSE the job (resumable via the HTTP resume endpoint or a worker requeue; must be >= 1).")] = None,
    allow_unapproved_plan: Annotated[bool, Field(description="Generate from a DRAFT plan (explicit exception to the approved-plan gate).")] = False,
    style: Annotated[dict | None, Field(description="Style for every document in this batch, e.g. {\"tone\": \"plain\", \"heading_depth\": 2}. See generate_document for the shape. Omit for the default; the style is stored on the job, so a worker run or a resume keeps it.")] = None,
) -> dict:
    """Generate a whole plan (or a subset of its nodes) as one batch
    job (OWNER/ADMIN/EDITOR) — the MCP form of
    POST /document-plans/{id}/generate-batch, with identical
    semantics: same service call, same job shape.

    Documents run in dependency order with a checkpoint after each
    one; a failed document does not abort the others, and a paused
    or failed job resumes without regenerating finished documents.
    Every revision created is DRAFT — never approved.

    With a Redis queue available the call returns immediately with
    the job QUEUED — poll it with ``get_job`` (a worker picks it
    up). Without Redis the job runs synchronously in-process behind
    the P3 timeout guard: past the timeout the call returns the
    still-RUNNING job (``background: true`` in the result) and the
    job finishes in-process — poll ``get_job``. The plan must be
    APPROVED unless ``allow_unapproved_plan`` is set explicitly;
    unknown node ids are rejected before any job row is created.
    """
    with _session("generate_batch") as (db, user):
        plan = plan_service.get_plan(db, plan_id=_uuid(plan_id, "plan_id"))
        require_membership(db, project_id=plan.project_id, user=user, allowed_roles=WRITE_ROLES)
        _check_project_rate_limit(user, plan.project_id)
        if stop_after is not None and stop_after < 1:
            raise ToolError("[validation_error] 'stop_after' must be >= 1")
        job = generation_service.generate_batch(
            db, project=plan.project, plan=plan, actor=user,
            node_ids=node_ids,
            engine=_enum(engine, GenerationEngine, "engine"),
            provider_name=provider_name, instruction=instruction,
            template_id=_uuid(template_id, "template_id") if template_id is not None else None,
            template_version=template_version,
            stop_after=stop_after,
            allow_unapproved_plan=allow_unapproved_plan,
            style=style,
        )
        return _job_result(job)


@mcp.tool(meta=tool_meta("generate_long_document"))
def generate_long_document(
    plan_id: Annotated[str, Field(description="Document plan UUID.")],
    node_id: Annotated[str, Field(description="Plan node id of the long document (e.g. 'N002').")],
    engine: Annotated[str, Field(description="Engine: 'template' (deterministic local draft, default) or 'provider' (requires a configured AI provider; fails with provider_not_configured otherwise).")] = "template",
    provider_name: Annotated[str | None, Field(description="Provider adapter name (engine='provider' only).")] = None,
    instruction: Annotated[str | None, Field(description="User instruction / change request recorded in provenance.")] = None,
    template_id: Annotated[str | None, Field(description="Template UUID to render with (default: the plan's template).")] = None,
    template_version: Annotated[int | None, Field(description="Template version to render with (default: latest).")] = None,
    stop_after_sections: Annotated[int | None, Field(description="Generate at most this many sections, then PAUSE the job (resumable via resume_job; must be >= 1).")] = None,
    allow_unapproved_plan: Annotated[bool, Field(description="Generate from a DRAFT plan (explicit exception to the approved-plan gate).")] = False,
    style: Annotated[dict | None, Field(description="Style for this long document, e.g. {\"tone\": \"plain\", \"heading_depth\": 2}. See generate_document for the shape. Omit for the default; the style is stored on the job, so a resume keeps it.")] = None,
) -> dict:
    """Generate ONE long document section by section (M2, OWNER/ADMIN/EDITOR).

    The document's sections (template sections, then the node's
    required sections) are generated one per step with the
    already-finished sections attached as surrounding context, and
    the job checkpoints after every section: a new DRAFT revision
    holds the sections completed so far, and ``get_job`` shows the
    per-section checkpoints in ``job.parameters.sections``. A paused
    or failed job resumes with ``resume_job`` without regenerating
    finished sections — their bodies are recovered from the current
    revision, which is the source of truth. Every revision created
    is DRAFT — never approved. Each factual claim carries its source
    link in the revision provenance (M3).

    With a Redis queue available the call returns immediately with
    the job QUEUED — poll it with ``get_job`` (a worker picks it
    up). Without Redis the job runs synchronously in-process behind
    the P3 timeout guard (past the timeout the call returns the
    still-RUNNING job, ``background: true`` — poll ``get_job``).
    The plan must be APPROVED unless ``allow_unapproved_plan`` is
    set explicitly.
    """
    with _session("generate_long_document") as (db, user):
        plan = plan_service.get_plan(db, plan_id=_uuid(plan_id, "plan_id"))
        require_membership(db, project_id=plan.project_id, user=user, allowed_roles=WRITE_ROLES)
        _check_project_rate_limit(user, plan.project_id)
        if stop_after_sections is not None and stop_after_sections < 1:
            raise ToolError("[validation_error] 'stop_after_sections' must be >= 1")
        job = generation_service.generate_long_document(
            db, project=plan.project, plan=plan, actor=user,
            node_id=node_id,
            engine=_enum(engine, GenerationEngine, "engine"),
            provider_name=provider_name, instruction=instruction,
            template_id=_uuid(template_id, "template_id") if template_id is not None else None,
            template_version=template_version,
            stop_after_sections=stop_after_sections,
            allow_unapproved_plan=allow_unapproved_plan,
            style=style,
        )
        return _job_result(job)


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------

@mcp.tool(meta=tool_meta("run_validation"))
def run_validation(
    document_id: Annotated[str, Field(description="Document UUID.")],
    semantic_mode: Annotated[str, Field(description="'advisory' (default): labelled heuristic review, never PASS. 'provider': provider-backed semantic review — fails with provider_not_configured when no provider is configured.")] = "advisory",
) -> dict:
    """Run deterministic validation (layers A–D) plus the advisory
    semantic layer E on the document's current revision
    (OWNER/ADMIN/EDITOR). Returns the run and its findings.
    """
    with _session("run_validation") as (db, user):
        doc = _document_for(db, user, document_id, allowed_roles=WRITE_ROLES)
        if semantic_mode not in ("advisory", "provider"):
            raise ToolError("[validation_error] semantic_mode must be 'advisory' or 'provider'")
        run = validation_service.run_validation(
            db, document=doc, actor=user, semantic_mode=semantic_mode)
        findings = db.execute(select(ValidationFinding).where(
            ValidationFinding.run_id == run.id).order_by(ValidationFinding.created_at)
        ).scalars().all()
        return {"run": run_to_dict(run, findings=list(findings))}


@mcp.tool(meta=tool_meta("run_self_validation"))
def run_self_validation(
    document_id: Annotated[str, Field(description="Document UUID.")],
    engine: Annotated[str, Field(description="Engine: 'template' (deterministic local repair, default) or 'provider' (findings become the revision instruction; requires a configured AI provider).")] = "template",
    provider_name: Annotated[str | None, Field(description="Provider adapter name (engine='provider' only).")] = None,
    max_iterations: Annotated[int, Field(description="Repair iterations before escalation (1-3, default 3; the roadmap hard bound).")] = 3,
) -> dict:
    """Run the self-validation loop (M4) on a document's current
    revision (OWNER/ADMIN/EDITOR): generate → validate → revise, at
    most 3 iterations, then escalate to a human with the exact
    failing findings.

    Outcome is ``CONVERGED`` (no blocking findings remain),
    ``ESCALATED`` (blocking findings remain after the iterations, or
    no finding was repairable — e.g. a placeholder that needs
    human-supplied information), or ``BACKGROUNDED`` (P3: a provider
    repair exceeded the synchronous timeout — the job named in
    ``job_id`` is still running; poll ``get_job``, then re-run this
    tool). The result carries the per-iteration trace: revision id,
    validation run id, blocking findings, and the repairs applied —
    the "diffs tried" a human needs to take over. Every revision
    the loop creates is DRAFT; the loop never approves, never
    waives, and never releases anything.
    """
    with _session("run_self_validation") as (db, user):
        doc = _document_for(db, user, document_id, allowed_roles=WRITE_ROLES)
        if max_iterations < 1 or max_iterations > 3:
            raise ToolError("[validation_error] 'max_iterations' must be between 1 and 3")
        result = self_validation.run_self_validation_loop(
            db, document=doc, actor=user,
            engine=_enum(engine, GenerationEngine, "engine").value,
            provider_name=provider_name, max_iterations=max_iterations,
        )
        return {"self_validation": result}


@mcp.tool(meta=tool_meta("revise_with_provider_feedback"))
def revise_with_provider_feedback(
    document_id: Annotated[str, Field(description="Document UUID.")],
    engine: Annotated[str, Field(description="Engine for the revision: 'template' (deterministic local draft, default) or 'provider' (findings become the revision instruction; requires a configured AI provider).")] = "template",
    provider_name: Annotated[str | None, Field(description="Provider adapter name for the revision when engine='provider'. The semantic review itself always uses the configured default provider.")] = None,
    style: Annotated[dict | None, Field(description="Style for the new revision, e.g. {\"tone\": \"plain\", \"heading_depth\": 2}. See generate_document for the shape. Omit to keep the current revision's style.")] = None,
) -> dict:
    """Revise a document against its provider semantic review (M7, OWNER/ADMIN/EDITOR).

    Runs ``run_validation(semantic_mode='provider')`` on the current
    revision, then revises the document with the review's findings
    as the revision instruction — automatically. The findings are
    advisory only: they keep their NOT_VERIFIED status, and the
    findings the revision was written against are recorded in the
    new revision's ``provenance["provider_feedback"]``.

    When the review returns no findings, no revision is created
    (``feedback_applied`` is False). When no provider is configured
    the call fails with ``provider_not_configured`` and creates
    nothing. Every revision created is DRAFT — never approved, never
    waived.
    """
    with _session("revise_with_provider_feedback") as (db, user):
        doc = _document_for(db, user, document_id, allowed_roles=WRITE_ROLES)
        result = provider_feedback.revise_with_provider_feedback(
            db, document=doc, actor=user,
            engine=_enum(engine, GenerationEngine, "engine").value,
            provider_name=provider_name, style=style,
        )
        return {"provider_feedback": result}


@mcp.tool(meta=tool_meta("list_findings"))
def list_findings(
    document_id: Annotated[str, Field(description="Document UUID.")],
) -> dict:
    """List the findings of the latest validation run for a document
    (any member). Empty when the document has never been validated.
    """
    with _session("list_findings") as (db, user):
        doc = _document_for(db, user, document_id, allowed_roles=READ_ROLES)
        run = db.execute(select(ValidationRun).where(
            ValidationRun.document_id == doc.id
        ).order_by(ValidationRun.created_at.desc())).scalars().first()
        if run is None:
            return {"document_id": str(doc.id), "run_id": None,
                    "findings": [], "note": "no validation run yet for this document"}
        findings = db.execute(select(ValidationFinding).where(
            ValidationFinding.run_id == run.id).order_by(ValidationFinding.created_at)
        ).scalars().all()
        return {"document_id": str(doc.id), "run_id": str(run.id),
                "run_status": run.status.value,
                "findings": [finding_to_dict(f) for f in findings]}


@mcp.tool(meta=tool_meta("mark_ready_for_export"))
def mark_ready_for_export(
    document_id: Annotated[str, Field(description="Document UUID.")],
) -> dict:
    """Mark a document READY_FOR_EXPORT (OWNER/ADMIN/EDITOR) when the
    release threshold passes: required sections pass, mandatory
    dependencies resolve, and the current revision is approved (or its
    blockers are waived). Fails with a 409-style error listing the
    exact blockers when it does not pass.
    """
    with _session("mark_ready_for_export") as (db, user):
        doc = _document_for(db, user, document_id, allowed_roles=WRITE_ROLES)
        validation_service.mark_ready_for_export(db, document=doc, actor=user)
        readiness = validation_service.evaluate_document_readiness(db, doc)
        return {"readiness": DocumentReadinessResponse(**readiness).model_dump(mode="json")}


# ---------------------------------------------------------------------------
# Review / approval / waiver
# ---------------------------------------------------------------------------

@mcp.tool(meta=tool_meta("submit_review"))
def submit_review(
    document_id: Annotated[str, Field(description="Document UUID.")],
    reviewer_id: Annotated[str, Field(description="User UUID of the assigned reviewer (must be a project member with role REVIEWER, OWNER, or ADMIN).")],
    revision_id: Annotated[str | None, Field(description="Exact revision UUID to review (default: the document's current revision).")] = None,
    comment: Annotated[str | None, Field(description="Submission comment.")] = None,
) -> dict:
    """Submit a document revision for review (OWNER/ADMIN/EDITOR).
    The document moves to IN_REVIEW. The review binds to one exact
    revision.
    """
    with _session("submit_review") as (db, user):
        doc = _document_for(db, user, document_id, allowed_roles=REVIEW_SUBMIT_ROLES)
        review = review_service.submit_review(
            db, document=doc, actor=user,
            reviewer_id=_uuid(reviewer_id, "reviewer_id"),
            revision_id=_uuid(revision_id, "revision_id") if revision_id else None,
            comment=comment,
        )
        db.commit()
        db.refresh(review)
        return {"review": review_to_dict(review)}


@mcp.tool(meta=tool_meta("decide_review"))
def decide_review(
    review_id: Annotated[str, Field(description="Review UUID.")],
    decision: Annotated[str, Field(description="Decision: APPROVE, REQUEST_CHANGES, or COMMENT.")],
    comment: Annotated[str | None, Field(description="Decision comment.")] = None,
) -> dict:
    """Decide a pending review. Only the assigned reviewer or an
    OWNER/ADMIN may decide. APPROVE creates an approval bound to the
    exact reviewed revision; REQUEST_CHANGES marks the document
    REVISION_REQUIRED. A decided review cannot be decided again.
    """
    with _session("decide_review") as (db, user):
        review = db.get(Review, _uuid(review_id, "review_id"))
        if review is None:
            raise NotFoundError("review not found")
        require_membership(db, project_id=review.project_id, user=user, allowed_roles=READ_ROLES)
        _check_project_rate_limit(user, review.project_id)
        decided, approval = review_service.decide_review(
            db, review=review, actor=user,
            decision=_enum(decision, ReviewDecision, "decision"),
            comment=comment,
        )
        db.commit()
        db.refresh(decided)
        return {
            "review": review_to_dict(decided),
            "approval": approval_to_dict(approval, is_current=True) if approval is not None else None,
        }


@mcp.tool(meta=tool_meta("create_waiver"))
def create_waiver(
    project_id: Annotated[str, Field(description="Project UUID.")],
    scope_type: Annotated[str, Field(description="Waiver scope: FINDING (one finding), RULE (one rule, optionally on one document), or DOCUMENT (all findings on one document).")],
    reason: Annotated[str, Field(description="Why the waiver is granted (mandatory; recorded with approver and timestamp).")],
    scope_finding_id: Annotated[str | None, Field(description="Finding UUID (scope_type=FINDING).")] = None,
    scope_rule_id: Annotated[str | None, Field(description="Rule ID, e.g. 'B-REQUIRED-SECTION' (scope_type=RULE).")] = None,
    scope_document_id: Annotated[str | None, Field(description="Document UUID (scope_type=RULE or DOCUMENT).")] = None,
    target_revision_id: Annotated[str | None, Field(description="Revision UUID the waiver is bound to (m4, PR #1): only findings on this exact revision are waived. Omit for an unbound (legacy-style) waiver.")] = None,
) -> dict:
    """Create a waiver (OWNER/ADMIN only). The waiver records the
    approver, reason, scope, and timestamp, and covers findings only
    inside its scope.
    """
    with _session("create_waiver") as (db, user):
        project = _project_for(db, user, project_id, allowed_roles=WAIVER_CREATE_ROLES)
        waiver = review_service.create_waiver(
            db, project_id=project.id, actor=user,
            scope_type=_enum(scope_type, WaiverScopeType, "scope_type"),
            reason=reason,
            scope_finding_id=_uuid(scope_finding_id, "scope_finding_id") if scope_finding_id else None,
            scope_rule_id=scope_rule_id,
            scope_document_id=_uuid(scope_document_id, "scope_document_id") if scope_document_id else None,
            target_revision_id=_uuid(target_revision_id, "target_revision_id") if target_revision_id else None,
        )
        db.commit()
        db.refresh(waiver)
        return {"waiver": waiver_to_dict(waiver)}


# ---------------------------------------------------------------------------
# Export + jobs
# ---------------------------------------------------------------------------

@mcp.tool(meta=tool_meta("create_export"))
def create_export(
    project_id: Annotated[str, Field(description="Project UUID.")],
    document_ids: Annotated[list[str] | None, Field(description="Exact document UUIDs to export (default: every document of the approved plan that is ready).")] = None,
    idempotency_key: Annotated[str | None, Field(description="Idempotency key: repeating the create with the same key returns the original package.")] = None,
) -> dict:
    """Create an immutable versioned ZIP export (OWNER/ADMIN/EXPORTER).

    Only APPROVED / READY_FOR_EXPORT revisions with valid approvals
    are included; a required document that is not ready blocks the
    export with a 409-style error listing the blockers. The manifest
    carries real SHA-256 hashes of the actual file bytes.
    """
    with _session("create_export") as (db, user):
        project = _project_for(db, user, project_id, allowed_roles=EXPORT_ROLES)
        ids = None
        if document_ids is not None:
            ids = [_uuid(d, "document_ids[]") for d in document_ids]
        package, excluded, drive_upload = export_service.create_export(
            db, project=project, actor=user,
            document_ids=ids, idempotency_key=idempotency_key,
        )
        return {"package": export_to_dict(package), "excluded_documents": excluded,
                "drive_upload": drive_upload}


@mcp.tool(meta=tool_meta("upload_export_to_drive"))
def upload_export_to_drive(
    export_id: Annotated[str, Field(description="Export package UUID.")],
) -> dict:
    """Upload one export package's ZIP to the configured Google Drive
    folder (OWNER/ADMIN/EXPORTER). Returns the package plus a
    ``drive_upload`` outcome (uploaded / failed / disabled).

    A re-upload of a package that already has a Drive file UPDATES
    that file instead of creating a duplicate. A failed upload never
    touches the local export — the ZIP on disk stays the source of
    truth, and the failure is audited so the caller can retry.
    """
    with _session("upload_export_to_drive") as (db, user):
        package = db.get(ExportPackage, _uuid(export_id, "export_id"))
        if package is None:
            raise NotFoundError("export package not found")
        require_membership(db, project_id=package.project_id, user=user, allowed_roles=EXPORT_ROLES)
        _check_project_rate_limit(user, package.project_id)
        drive_upload = export_service.upload_export_to_drive(
            db, package=package, actor=user
        )
        db.refresh(package)
        return {"package": export_to_dict(package), "drive_upload": drive_upload}


@mcp.tool(meta=tool_meta("get_export"))
def get_export(
    export_id: Annotated[str, Field(description="Export package UUID.")],
) -> dict:
    """Get an export package (manifest, hashes, documents, warnings,
    waivers) by ID. The ZIP itself is downloaded via the HTTP API
    (GET /api/v1/exports/{id}/download) — MCP transports text, not
    binary archives.
    """
    with _session("get_export") as (db, user):
        package = db.get(ExportPackage, _uuid(export_id, "export_id"))
        if package is None:
            raise NotFoundError("export package not found")
        require_membership(db, project_id=package.project_id, user=user, allowed_roles=READ_ROLES)
        _check_project_rate_limit(user, package.project_id)
        return {"package": export_to_dict(package)}


@mcp.tool(meta=tool_meta("get_job"))
def get_job(
    job_id: Annotated[str, Field(description="Generation job UUID.")],
) -> dict:
    """Get a generation job's status, per-document items, attempts,
    and error (if any)."""
    with _session("get_job") as (db, user):
        job = generation_service.get_job(db, job_id=_uuid(job_id, "job_id"))
        require_membership(db, project_id=job.project_id, user=user, allowed_roles=READ_ROLES)
        _check_project_rate_limit(user, job.project_id)
        return {"job": job_to_dict(job)}


# ---------------------------------------------------------------------------
# Progress + cancellation (M8)
# ---------------------------------------------------------------------------

@mcp.tool(meta=tool_meta("get_progress"))
def get_progress(
    job_id: Annotated[str, Field(description="Generation job UUID.")],
) -> dict:
    """Get a generation job's live progress (M8, any member).

    Returns the per-document / per-section snapshot the worker
    reports as a batch runs: percent, completed and unfinished
    document (node) ids, current document/section, and cancellation
    state. A job the worker never started tracking (never ran) is
    404 — the job row itself is still available via ``get_job``.
    """
    with _session("get_progress") as (db, user):
        job = generation_service.get_job(db, job_id=_uuid(job_id, "job_id"))
        require_membership(db, project_id=job.project_id, user=user, allowed_roles=READ_ROLES)
        _check_project_rate_limit(user, job.project_id)
        snap = progress_tracker.get_progress(str(job.id))
        if snap is None:
            raise NotFoundError(
                f"no progress tracked for job {job.id} (the worker has not started it yet)")
        return {"job_id": str(job.id), "project_id": str(job.project_id),
                "progress": snap.to_dict()}


@mcp.tool(meta=tool_meta("request_cancel"))
def request_cancel(
    job_id: Annotated[str, Field(description="Generation job UUID.")],
    reason: Annotated[str, Field(description="Why the batch is being stopped (recorded on the progress snapshot).")] = "cancelled by operator",
) -> dict:
    """Cancel a running batch / long-document job (M8, OWNER/ADMIN/EDITOR).

    Marks the job CANCELLED (the existing cancel path: audit
    ``JOB_CANCELLED`` + ``job.cancelled`` event) and sets the shared
    tracker flag the worker checks between documents/sections, so
    the run stops promptly at the next checkpoint instead of running
    to completion. Finished documents stay DRAFT (never
    auto-released) and unfinished ones are excluded from exports. A
    job already in a terminal state (SUCCEEDED / FAILED / CANCELLED)
    is rejected (409). A job the worker never started tracking
    (still QUEUED) is cancelled through the DB flag alone.
    """
    with _session("request_cancel") as (db, user):
        job = generation_service.get_job(db, job_id=_uuid(job_id, "job_id"))
        require_membership(db, project_id=job.project_id, user=user, allowed_roles=WRITE_ROLES)
        _check_project_rate_limit(user, job.project_id)
        if job.status in (GenerationJobStatus.SUCCEEDED,
                          GenerationJobStatus.FAILED,
                          GenerationJobStatus.CANCELLED):
            raise ConflictError(
                f"job {job.id} is already {job.status.value} and cannot be cancelled")
        snap = progress_tracker.get_progress(str(job.id))
        if snap is not None and snap.cancelled:
            return {"job_id": str(job.id), "cancelled": True,
                    "already_cancelled": True, "progress": snap.to_dict()}
        job = generation_service.cancel_job(db, job=job, actor=user)
        try:
            snap = progress_tracker.request_cancel(
                str(job.id), actor_id=str(user.id), reason=reason)
        except KeyError:
            # Worker never started tracking this job (still QUEUED):
            # the DB flag set by cancel_job above is what stops it.
            snap = None
        return {"job_id": str(job.id), "cancelled": True,
                "already_cancelled": False,
                "progress": snap.to_dict() if snap is not None else None}


# ---------------------------------------------------------------------------
# Dead-letter queue (R1.5, MCP only — no HTTP endpoints, no UI)
# ---------------------------------------------------------------------------

@mcp.tool(meta=tool_meta("list_dead_letters"))
def list_dead_letters(
    project_id: Annotated[str, Field(description="Project UUID.")],
    state: Annotated[str, Field(description="Which rows to return: DEAD (default — needs a human decision), REQUEUED (audit trail), or ALL.")] = "DEAD",
    limit: Annotated[int, Field(description="Maximum rows to return (1-100, default 10).")] = 10,
) -> dict:
    """List a project's dead-lettered jobs, newest first (any member).

    A row means the job exhausted all worker delivery attempts
    (default 3) and will NEVER be retried automatically — requeue is
    a human decision via ``requeue_dead_letter``. Each row carries
    the failure snapshot: attempts, last error, and the full payload
    (parameters, node_ids, items, engine, provider) the job would
    resume from.
    """
    with _session("list_dead_letters") as (db, user):
        project = _project_for(db, user, project_id, allowed_roles=READ_ROLES)
        state_enum = None
        if state.upper() != "ALL":
            state_enum = _enum(state, DeadLetterState, "state")
        rows = redelivery.list_dead_letters_for_project(
            db, project_id=project.id, state=state_enum, limit=limit)
        return {"project_id": str(project.id),
                "dead_letters": [dead_letter_to_dict(r) for r in rows]}


@mcp.tool(meta=tool_meta("requeue_dead_letter"))
def requeue_dead_letter(
    job_id: Annotated[str, Field(description="Generation job UUID that was dead-lettered (the 'job_id' of a list_dead_letters row, not the row's own 'id').")],
) -> dict:
    """Requeue a dead-lettered job for a fresh worker attempt
    (OWNER/ADMIN/EDITOR of the job's project).

    This is a MANUAL human decision — the tool call itself is the
    decision. Never call it in a loop, never auto-requeue, and never
    requeue without checking the row's ``last_error`` and ``payload``
    first: the same failure may just repeat. The job resumes from
    its checkpoints (already-SUCCEEDED documents are never
    regenerated) and its delivery count resets to 1. The row stays
    with state REQUEUED as the audit trail of the episode. A job
    whose row is already REQUEUED, or that was never dead-lettered,
    is rejected (404/409).
    """
    with _session("requeue_dead_letter") as (db, user):
        row = redelivery.get_dead_letter_by_job_id(db, job_id=_uuid(job_id, "job_id"))
        require_membership(db, project_id=row.project_id, user=user, allowed_roles=WRITE_ROLES)
        job = redelivery.requeue_dead_letter(row.job_id)
        return {"job": job_to_dict(job), "requeued": True,
                "redis_available": job_queue.queue_available(),
                "note": ("The job is QUEUED. When Redis is available a "
                         "worker picks it up; when it is not, the job waits "
                         "QUEUED until a worker with Redis returns.")}


@mcp.tool(meta=tool_meta("reconcile_stale_running"))
def reconcile_stale_running(
    project_id: Annotated[str, Field(description="Project UUID.")],
    stale_minutes: Annotated[int | None, Field(description="A RUNNING job untouched longer than this is presumed orphaned by a dead worker (default: worker_stale_running_minutes, 30).")] = None,
    apply: Annotated[bool, Field(description="False (default): dry-run — report only, change nothing. True: handle each stale job like a worker failure (retry with backoff, or dead-letter when attempts are exhausted).")] = False,
) -> dict:
    """Find RUNNING jobs of one project that look orphaned by a dead
    worker (OWNER/ADMIN/EDITOR of the project).

    MANUAL ONLY — this tool never runs on its own. Dry-run is the
    default: it reports what WOULD happen. With ``apply`` each stale
    job is handled exactly like a worker failure. A legitimately
    long-running batch is never double-run: a stale job is one the
    worker has not touched for ``stale_minutes`` (its Redis payload
    is already consumed, so nothing else will ever requeue it).
    Scoped to one project: stale jobs of other projects are never
    touched.
    """
    with _session("reconcile_stale_running") as (db, user):
        project = _project_for(db, user, project_id, allowed_roles=WRITE_ROLES)
        found = redelivery.reconcile_stale_running(
            older_than_minutes=stale_minutes, apply=apply,
            project_id=project.id)
        return {"project_id": str(project.id), "applied": apply,
                "stale_jobs": found}


@mcp.tool(meta=tool_meta("resume_job"))
def resume_job(
    job_id: Annotated[str, Field(description="Generation job UUID.")],
) -> dict:
    """Resume a PAUSED or FAILED batch / long-document job
    (OWNER/ADMIN/EDITOR). SUCCEEDED documents — and, for a
    long-document job, SUCCEEDED sections — are never regenerated;
    only the failed, skipped, or not-yet-attempted work runs again.
    A dead-lettered job cannot be resumed this way; requeue it from
    the dead-letter queue instead. With a Redis queue available the
    resumed job is re-enqueued for the worker; otherwise it runs
    synchronously in-process behind the P3 timeout guard (past the
    timeout the call returns the still-RUNNING job,
    ``background: true`` — poll ``get_job``).
    """
    with _session("resume_job") as (db, user):
        job = generation_service.get_job(db, job_id=_uuid(job_id, "job_id"))
        require_membership(db, project_id=job.project_id, user=user, allowed_roles=WRITE_ROLES)
        _check_project_rate_limit(user, job.project_id)
        job = generation_service.resume_job(db, job=job, actor=user)
        return _job_result(job)


# ---------------------------------------------------------------------------
# Bulk job operations (R1.8, MCP only — no HTTP endpoints, no UI)
# ---------------------------------------------------------------------------

@mcp.tool(meta=tool_meta("bulk_job_action"))
def bulk_job_action(
    project_id: Annotated[str, Field(description="Project UUID.")],
    action: Annotated[str, Field(description="Bulk action across the project's jobs: 'pause', 'resume', or 'cancel'.")],
    reason: Annotated[str, Field(description="Human-readable reason recorded in the audit event (default: 'bulk <action> by operator').")] = "",
) -> dict:
    """Pause, resume, or cancel a project's jobs in one audited action
    (OWNER/ADMIN/EDITOR of the project).

    - ``pause``: QUEUED / RUNNING / RETRY_QUEUED jobs become PAUSED.
      An in-flight batch stops after its current document (the
      worker re-reads the job row between documents), so a paused
      job never starts new work.
    - ``resume``: PAUSED jobs go back to QUEUED and are re-enqueued
      on the project's queue. Dead-lettered and FAILED jobs are
      NEVER resumed this way — requeue a dead-lettered job with
      ``requeue_dead_letter`` instead.
    - ``cancel``: QUEUED / RUNNING / RETRY_QUEUED / PAUSED jobs
      become CANCELLED (final — a cancelled job can never be
      resumed). An in-flight batch stops after its current document.

    Terminal jobs (SUCCEEDED, FAILED, CANCELLED) are never mutated
    and are reported as ``skipped_job_ids``; jobs of other projects
    are never touched. The operation is recorded as ONE audit event
    (``job.paused`` / ``job.resumed`` / ``job.cancelled`` on the
    project, with ``operation_id``, affected and skipped job ids in
    the detail). When Redis is unavailable, resumed jobs stay QUEUED
    in the database (``re_enqueued_count`` reports how many actually
    reached the queue) and the worker picks them up once Redis
    returns.
    """
    with _session("bulk_job_action") as (db, user):
        project = _project_for(db, user, project_id, allowed_roles=WRITE_ROLES)
        act = _enum(action, bulk_job_service.BulkJobAction, "action")
        event_type = {
            bulk_job_service.BulkJobAction.PAUSE: AuditEventType.JOB_PAUSED,
            bulk_job_service.BulkJobAction.RESUME: AuditEventType.JOB_RESUMED,
            bulk_job_service.BulkJobAction.CANCEL: AuditEventType.JOB_CANCELLED,
        }[act]

        def _audit_bulk(payload: dict) -> None:
            audit_service.record_event(
                db, event_type=event_type, user_id=user.id,
                project_id=project.id, entity_type="project",
                entity_id=str(project.id),
                detail={**payload, "operation": act.value},
            )

        jobs = db.execute(
            select(GenerationJob).where(
                GenerationJob.project_id == project.id)
        ).scalars().all()
        report = bulk_job_service.execute_bulk_job_action(
            jobs, project_id=str(project.id), actor_id=str(user.id),
            action=act, reason=reason, audit_callback=_audit_bulk,
        )
        db.commit()
        return {**report.to_dict(), "project_id": str(project.id),
                "redis_available": job_queue.queue_available()}


# ---------------------------------------------------------------------------
# R1.4+R5: governance — finding analytics, approval latency, audit
# export, template lifecycle
# ---------------------------------------------------------------------------

def _template_for(db: Session, user, template_id: str,
                  allowed_roles=None) -> Template:
    """Load a template the MCP user may access (404 for unknown or
    unreadable). Project-scoped templates additionally require
    project membership with ``allowed_roles``; global templates are
    shared infrastructure — any authenticated MCP user may read or
    change them, and every change is audited with the actor."""
    template = template_service.get_template(
        db, template_id=_uuid(template_id, "template_id"), caller=user)
    if template.project_id is not None:
        require_membership(db, project_id=template.project_id, user=user,
                           allowed_roles=allowed_roles)
    return template


@mcp.tool(meta=tool_meta("get_finding_analytics"))
def get_finding_analytics(
    project_id: Annotated[str, Field(description="Project UUID.")],
    recurrence_threshold: Annotated[int, Field(description="A rule/section is suggested when its finding or waiver count reaches this (default 2).")] = 2,
) -> dict:
    """Aggregate recurring validation findings and waivers into
    advisory template-improvement suggestions (any member).

    Suggestions are STRICTLY advisory (``advisory_only=true``,
    ``auto_applied=false``): a human decides whether and how to apply
    them as a template revision. A rule/section is suggested when its
    finding count OR its waiver count reaches
    ``recurrence_threshold``. Waivers map to rules by scope: RULE ->
    the waived rule, FINDING -> the finding's rule, DOCUMENT -> the
    whole document (counted under rule ``UNKNOWN``).
    """
    with _session("get_finding_analytics") as (db, user):
        project = _project_for(db, user, project_id, allowed_roles=READ_ROLES)
        findings = db.execute(select(ValidationFinding).where(
            ValidationFinding.project_id == project.id)
        ).scalars().all()
        finding_dicts = [
            {"rule_id": f.rule_id, "section": f.section} for f in findings
        ]
        waiver_dicts = []
        for w in db.execute(select(Waiver).where(
                Waiver.project_id == project.id)).scalars().all():
            if w.scope_type == WaiverScopeType.RULE:
                waiver_dicts.append({
                    "rule_id": w.scope_rule_id or "UNKNOWN",
                    "section": "general"})
            elif w.scope_type == WaiverScopeType.FINDING:
                f = (db.get(ValidationFinding, w.scope_finding_id)
                     if w.scope_finding_id else None)
                waiver_dicts.append({
                    "rule_id": f.rule_id if f else "UNKNOWN",
                    "section": f.section if f else "general"})
            else:  # DOCUMENT scope covers the whole document.
                waiver_dicts.append({"rule_id": "UNKNOWN", "section": "general"})
        return {"project_id": str(project.id),
                **governance_service.analyze_findings_and_waivers(
                    finding_dicts, waiver_dicts,
                    recurrence_threshold=recurrence_threshold)}


@mcp.tool(meta=tool_meta("get_approval_latency"))
def get_approval_latency(
    project_id: Annotated[str, Field(description="Project UUID.")],
    sla_hours: Annotated[float, Field(description="Hours a review may stay pending before it is escalated (default 48).")] = 48.0,
) -> dict:
    """Time-in-review per document, with SLA escalations (any member).

    Reviews pending longer than ``sla_hours`` are escalated to the
    project owner (``escalated_to_owner_id``). Escalation NEVER
    auto-approves: it only notifies — the review still waits for a
    human decision. Submitted time is the review's ``created_at``.
    """
    with _session("get_approval_latency") as (db, user):
        project = _project_for(db, user, project_id, allowed_roles=READ_ROLES)
        reviews = db.execute(select(Review).where(
            Review.project_id == project.id
        ).order_by(Review.created_at)).scalars().all()
        review_dicts = [{
            "document_id": str(r.document_id),
            "project_id": str(r.project_id),
            "owner_id": str(project.created_by_id),
            "status": r.status.value,
            "submitted_at": r.created_at.isoformat(),
            "decided_at": r.decided_at.isoformat() if r.decided_at else None,
        } for r in reviews]
        return {"project_id": str(project.id),
                **governance_service.compute_approval_latency(
                    review_dicts, sla_hours=sla_hours)}


@mcp.tool(meta=tool_meta("export_audit_trail"))
def export_audit_trail(
    project_id: Annotated[str, Field(description="Project UUID.")],
    format: Annotated[str, Field(description="Export format: 'json' or 'csv' (default 'json').")] = "json",
) -> dict:
    """Export the project's full audit trail in one call (any member).

    The first read surface over the audit log (R5.3): every
    ``AuditEvent`` for the project, oldest first, as formatted JSON
    or RFC-4180 CSV. The response carries the export text plus
    ``event_count`` so callers can check completeness at a glance.
    """
    with _session("export_audit_trail") as (db, user):
        project = _project_for(db, user, project_id, allowed_roles=READ_ROLES)
        events = db.execute(select(AuditEvent).where(
            AuditEvent.project_id == project.id
        ).order_by(AuditEvent.created_at)).scalars().all()
        event_dicts = [{
            "event_id": str(e.id),
            "timestamp": e.created_at.isoformat(),
            "event_type": e.event_type.value,
            "actor_id": str(e.user_id) if e.user_id else None,
            "entity_type": e.entity_type,
            "entity_id": e.entity_id,
            "detail": e.detail or {},
        } for e in events]
        fmt = (format or "json").strip().lower()
        if fmt == "csv":
            export = governance_service.export_audit_trail_csv(event_dicts)
        elif fmt == "json":
            export = governance_service.export_audit_trail_json(
                str(project.id), event_dicts)
        else:
            raise ValueError("format must be 'json' or 'csv'")
        return {"project_id": str(project.id), "format": fmt,
                "event_count": len(event_dicts), "export": export}


@mcp.tool(meta=tool_meta("get_template_lifecycle"))
def get_template_lifecycle(
    template_id: Annotated[str, Field(description="Template UUID.")],
) -> dict:
    """List every revision of a template with its lifecycle state
    (any member of the template's project; any authenticated user
    for a global template).

    A revision with no stored record is ACTIVE. Lifecycle state is
    durable (stored in ``template_lifecycle``), not in-memory — it
    survives across MCP calls and server restarts.
    """
    with _session("get_template_lifecycle") as (db, user):
        template = _template_for(db, user, template_id,
                                 allowed_roles=READ_ROLES)
        versions = template_lifecycle_service.list_lifecycle(
            db, template_id=template.id)
        return {"template_id": str(template.id), "versions": versions}


@mcp.tool(meta=tool_meta("deprecate_template_version"))
def deprecate_template_version(
    template_id: Annotated[str, Field(description="Template UUID.")],
    version: Annotated[int, Field(description="Revision number to deprecate (integer, e.g. 1).")],
    replaced_by_version: Annotated[int, Field(description="Revision number that replaces this one (must exist).")],
    migration_guide: Annotated[str, Field(description="How to move to the replacement (mandatory — stored and returned by get_template_migration_guide).")],
) -> dict:
    """Deprecate one template revision: ACTIVE -> DEPRECATED
    (OWNER/ADMIN/EDITOR of the template's project; any authenticated
    MCP user for a global template).

    Requires the revision AND the replacement revision to exist, and
    a non-empty migration guide. The change is audited as
    ``template.deprecated`` with the actor recorded. A deprecated
    revision can still be read — it only signals that new documents
    should use the replacement; retirement is a separate step.
    """
    with _session("deprecate_template_version") as (db, user):
        template = _template_for(db, user, template_id,
                                 allowed_roles=WRITE_ROLES)
        record = template_lifecycle_service.deprecate_template_version(
            db, template_id=template.id,
            version=version, replaced_by_version=replaced_by_version,
            migration_guide=migration_guide, actor_id=user.id,
        )
        db.commit()
        return {"template_id": str(template.id), **record}


@mcp.tool(meta=tool_meta("retire_template_version"))
def retire_template_version(
    template_id: Annotated[str, Field(description="Template UUID.")],
    version: Annotated[int, Field(description="Revision number to retire (integer, e.g. 1). Must already be DEPRECATED.")],
) -> dict:
    """Retire one template revision: DEPRECATED -> RETIRED
    (OWNER/ADMIN/EDITOR of the template's project; any authenticated
    MCP user for a global template).

    A revision that was never deprecated cannot be retired — deprecate
    it first, with a replacement version and a migration guide. The
    change is audited as ``template.retired`` with the actor recorded.
    """
    with _session("retire_template_version") as (db, user):
        template = _template_for(db, user, template_id,
                                 allowed_roles=WRITE_ROLES)
        record = template_lifecycle_service.retire_template_version(
            db, template_id=template.id,
            version=version, actor_id=user.id,
        )
        db.commit()
        return {"template_id": str(template.id), **record}


@mcp.tool(meta=tool_meta("get_template_migration_guide"))
def get_template_migration_guide(
    template_id: Annotated[str, Field(description="Template UUID.")],
    version: Annotated[int, Field(description="Revision number (integer, e.g. 1).")],
) -> dict:
    """Get the lifecycle record for one template revision
    (any member of the template's project; any authenticated user
    for a global template): its state (ACTIVE / DEPRECATED /
    RETIRED), the replacement version, and the migration guide when
    the revision was deprecated.
    """
    with _session("get_template_migration_guide") as (db, user):
        template = _template_for(db, user, template_id,
                                 allowed_roles=READ_ROLES)
        record = template_lifecycle_service.get_migration_guide(
            db, template_id=template.id,
            version=version)
        return {"template_id": str(template.id), **record}


# ---------------------------------------------------------------------------
# R1.2+R1.3: priority queues + Job DAG (observability)
# ---------------------------------------------------------------------------

@mcp.tool(meta=tool_meta("get_priority_queue_depths"))
def get_priority_queue_depths(
    project_id: Annotated[str, Field(description="Project UUID.")],
) -> dict:
    """Queue depths for one project (R1.2, any member): waiting jobs
    per priority tier (plan_generation / batch / export), plus the
    pre-wiring per-project queue (drain tier). Zeros when Redis is
    unavailable — the queue is empty by definition then, since
    nothing can be enqueued either.
    """
    with _session("get_priority_queue_depths") as (db, user):
        project = _project_for(db, user, project_id, allowed_roles=READ_ROLES)
        _check_project_rate_limit(user, project.id)
        client = job_queue.get_redis_client()
        tiers = priority_queue.priority_depths(
            project_id=str(project.id), client=client)
        legacy = 0
        if client is not None:
            try:
                legacy = int(client.llen(job_queue.project_queue_key(project.id)))
            except Exception:
                legacy = 0
        return {"project_id": str(project.id), "tiers": tiers,
                "legacy_project_queue": legacy,
                "total": sum(tiers.values()) + legacy}


@mcp.tool(meta=tool_meta("get_job_dag"))
def get_job_dag(
    job_id: Annotated[str, Field(description="Generation job UUID.")],
) -> dict:
    """DAG execution report for a generation job (R1.3, any member):
    the topological execution order of its nodes, per-node status
    (SUCCEEDED / FAILED / BLOCKED / PENDING), and for blocked nodes
    exactly which upstream nodes failed and why. Rebuilt from the
    job's persisted checkpoints, so it works for finished, running,
    and never-started jobs alike. SKIPPED checkpoints read as
    BLOCKED here (the checkpoint vocabulary stays SKIPPED).
    """
    with _session("get_job_dag") as (db, user):
        job = generation_service.get_job(db, job_id=_uuid(job_id, "job_id"))
        require_membership(db, project_id=job.project_id, user=user, allowed_roles=READ_ROLES)
        _check_project_rate_limit(user, job.project_id)
        # R2.3: an impact job has no plan, so there is no DAG to
        # report — its per-document report lives in get_template_impact.
        if template_impact.is_template_impact_job(job):
            raise ValidationError(
                f"job {job.id} is a template-impact job and has no plan DAG; "
                "use get_template_impact for its per-document report")
        plan = db.get(DocumentPlan, job.plan_id) if job.plan_id else None
        # R2.5: each node's revision task rides along (the OPEN task
        # for a failed node, or the task a later successful run
        # resolved); BLOCKED nodes have none of their own.
        tasks_by_node = (
            revision_tasks.tasks_by_node_for_plan(db, plan_id=plan.id)
            if plan is not None else None
        )
        report = generation_service.build_dag_report(
            job.items or [], plan, tasks_by_node)
        return {"job_id": str(job.id), "project_id": str(job.project_id),
                "kind": job.kind.value, "status": job.status.value,
                "dag": report}


# ---------------------------------------------------------------------------
# Template-change impact (R2.3)
# ---------------------------------------------------------------------------

@mcp.tool(meta=tool_meta("revalidate_template_documents"))
def revalidate_template_documents(
    template_id: Annotated[str, Field(description="Template UUID.")],
    template_version: Annotated[int | None, Field(description="Template revision to check against (default: latest).")] = None,
    semantic_mode: Annotated[str, Field(description="'advisory' (default): labelled heuristic review, never PASS. 'provider': provider-backed semantic review — fails with provider_not_configured when no provider is configured.")] = "advisory",
) -> dict:
    """Re-validate every document built on a template against one of
    its revisions (R2.3, OWNER/ADMIN/EDITOR of the template's
    project; any authenticated MCP user for a global template).

    One impact job is created per affected project — the current
    revision of every document whose current revision pins this
    template (any version) is checked against the given revision.
    The jobs run asynchronously on the worker (or synchronously
    in-process when the queue is down); poll them with
    ``get_template_impact``. Zero affected documents creates no job
    at all. A regression is a validation run that FAILS against the
    new template — the document itself is never rewritten and stays
    DRAFT; only the findings are recorded.
    """
    with _session("revalidate_template_documents") as (db, user):
        template = _template_for(db, user, template_id,
                                 allowed_roles=WRITE_ROLES)
        if semantic_mode not in ("advisory", "provider"):
            raise ToolError("[validation_error] semantic_mode must be 'advisory' or 'provider'")
        if semantic_mode == "provider" and not is_provider_configured():
            raise ToolError(
                "[provider_not_configured] no AI provider configured: "
                "provider-backed semantic review is unavailable; "
                "use semantic_mode='advisory' for the labelled heuristic review, "
                "or configure a provider adapter")
        revision = template_service.get_template_revision(
            db, template=template, version=template_version)
        jobs = template_impact.create_impact_jobs(
            db, template=template, template_revision=revision,
            actor=user, semantic_mode=semantic_mode, enqueue=True)
        affected_by_project: dict[str, list[str]] = {}
        for job in jobs:
            affected_by_project.setdefault(str(job.project_id), []).extend(
                str(d) for d in (job.node_ids or []))
        return {
            "template_id": str(template.id),
            "template_version": revision.version,
            "semantic_mode": semantic_mode,
            "total_affected": sum(len(v) for v in affected_by_project.values()),
            "affected_by_project": affected_by_project,
            "job_ids": [str(job.id) for job in jobs],
            "jobs": [{"job_id": str(job.id), "project_id": str(job.project_id),
                      "status": job.status.value} for job in jobs],
        }


@mcp.tool(meta=tool_meta("get_template_impact"))
def get_template_impact(
    job_id: Annotated[str, Field(description="Template-impact job UUID (from revalidate_template_documents).")],
) -> dict:
    """Per-document impact report for a template-impact job (R2.3,
    any member): which documents were checked, which regressed
    (validation run FAIL against the new template, with the failing
    rule ids), and the validation run id per document. A regression
    is a finding, not a job failure — the job SUCCEEDS when every
    document was validated; only a validation that could not run
    fails its item (and the job)."""
    with _session("get_template_impact") as (db, user):
        job = generation_service.get_job(db, job_id=_uuid(job_id, "job_id"))
        require_membership(db, project_id=job.project_id, user=user, allowed_roles=READ_ROLES)
        _check_project_rate_limit(user, job.project_id)
        if not template_impact.is_template_impact_job(job):
            raise ValidationError(
                f"job {job.id} is not a template-impact job "
                "(no template_impact marker in its parameters); "
                "use get_job_dag for batch jobs")
        return {"job_id": str(job.id), "project_id": str(job.project_id),
                "kind": job.kind.value, "status": job.status.value,
                **template_impact.impact_report(job)}


# ---------------------------------------------------------------------------
# Revision tasks (R2.5)
# ---------------------------------------------------------------------------

@mcp.tool(meta=tool_meta("list_revision_tasks"))
def list_revision_tasks(
    project_id: Annotated[str, Field(description="Project UUID.")],
    plan_id: Annotated[str | None, Field(description="Optional plan UUID: only tasks of this plan.")] = None,
    status: Annotated[str | None, Field(description="Optional status filter: 'OPEN' or 'RESOLVED' (default: all).")] = None,
) -> dict:
    """List a project's revision tasks (R2.5, any member): one row
    per plan node that failed terminally in a batch run and still
    needs a human revision. Newest first. The summary counts the
    returned (filtered) tasks by status; both statuses are always
    present (0 when absent)."""
    with _session("list_revision_tasks") as (db, user):
        project = _project_for(db, user, project_id, allowed_roles=READ_ROLES)
        plan_uuid = _uuid(plan_id, "plan_id") if plan_id is not None else None
        if plan_uuid is not None:
            plan = plan_service.get_plan(db, plan_id=plan_uuid)
            if str(plan.project_id) != str(project.id):
                raise NotFoundError("plan not found in this project")
        tasks = revision_tasks.list_tasks(
            db, project_id=project.id, plan_id=plan_uuid,
            status=revision_tasks.parse_status(status))
        summary: dict[str, int] = {"OPEN": 0, "RESOLVED": 0}
        for t in tasks:
            summary[t.status.value] = summary.get(t.status.value, 0) + 1
        return {"project_id": str(project.id),
                "plan_id": str(plan_uuid) if plan_uuid is not None else None,
                "status": status,
                "summary": summary,
                "tasks": [revision_tasks.task_to_dict(t) for t in tasks]}


@mcp.tool(meta=tool_meta("resolve_revision_task"))
def resolve_revision_task(
    task_id: Annotated[str, Field(description="Revision task UUID (from list_revision_tasks).")],
    note: Annotated[str | None, Field(description="Optional note recorded with the resolution.")] = None,
) -> dict:
    """Resolve a revision task manually (R2.5, OWNER/ADMIN/EDITOR):
    a human decision that the failed node no longer needs revision
    — e.g. it was fixed outside the engine, or superseded by a plan
    change. Audited. Refuses an already-RESOLVED task. (A node that
    succeeds in a later run resolves its task automatically; this
    tool is for the cases no run covers.)"""
    with _session("resolve_revision_task") as (db, user):
        task = revision_tasks.get_task(db, task_id=_uuid(task_id, "task_id"))
        require_membership(db, project_id=task.project_id, user=user,
                           allowed_roles=WRITE_ROLES)
        _check_project_rate_limit(user, task.project_id)
        resolved = revision_tasks.resolve_task(db, task=task, actor=user, note=note)
        return {"task": revision_tasks.task_to_dict(resolved)}


# ---------------------------------------------------------------------------
# Prompt engine (R2.6)
# ---------------------------------------------------------------------------

@mcp.tool(meta=tool_meta("render_prompt"))
def render_prompt(
    document_id: Annotated[str, Field(description="Document UUID (the plan node supplies the required/forbidden clauses, required sections, and acceptance criteria).")],
    instruction: Annotated[str | None, Field(description="Optional user instruction included verbatim in the rendered prompt (recorded in the variant key).")] = None,
    character_tags: Annotated[list[str] | None, Field(description="Optional character tags, e.g. [\"@NARA-7\"] — only included when given.")] = None,
    media_refs: Annotated[list[str] | None, Field(description="Optional media reference ids/paths — only included when given.")] = None,
    mode: Annotated[str, Field(description="Generation mode the prompt is rendered for: CREATE (default) or REVISE.")] = "CREATE",
) -> dict:
    """Render the exact prompt text for one document (R2.6,
    OWNER/ADMIN/EDITOR): deterministic, from the approved plan's
    node + template pin + glossary + brief snapshot + sources +
    upstream documents. Required clauses are reproduced verbatim in
    a fenced block; forbidden clauses are stated as prohibitions.
    Idempotent — rendering the same inputs twice returns the same
    variant_key + prompt_sha256 and the same variant row. Audited
    (PROMPT_RENDERED). The text itself is returned so the caller
    can inspect it before generating from it; generate from it via
    ``generate_document`` with ``prompt_text`` + ``prompt_variant_key``."""
    with _session("render_prompt") as (db, user):
        doc = _document_for(db, user, document_id, allowed_roles=WRITE_ROLES)
        plan = plan_service.get_plan(db, plan_id=doc.plan_id)
        node = _plan_node(db, plan, doc)
        _check_project_rate_limit(user, plan.project_id)
        return prompt_engine.render_for_document(
            db, project=plan.project, plan=plan, node=node, actor=user,
            instruction=instruction, character_tags=character_tags,
            media_refs=media_refs,
            mode=_enum(mode, GenerationMode, "mode").value,
        )


@mcp.tool(meta=tool_meta("submit_prompt_qc"))
def submit_prompt_qc(
    document_id: Annotated[str, Field(description="Document UUID (its current revision is the one being judged).")],
    verdict: Annotated[str, Field(description="QC verdict from an external check of a file/frame: 'pass' or 'fail'. The engine never invents a verdict.")],
    evidence_ref: Annotated[str, Field(description="Required: the file/frame the verdict was checked against, e.g. a canonical image path. A verdict without evidence is rejected.")],
    findings: Annotated[list[dict] | None, Field(description="Findings when verdict='fail': [{rule_id, message, evidence?}] — each finding is copied verbatim into the revised prompt's QC FEEDBACK block and into the revision task. At least one finding is required for 'fail'.")] = None,
    regenerate: Annotated[bool, Field(description="When verdict='fail' and retakes remain: True (default) regenerates in this call (run_async=False) and reports REGENERATED / REGENERATION_BACKGROUNDED; False returns REVISED_PROMPT_READY with the revised prompt text for the caller to regenerate.")] = True,
    engine: Annotated[str | None, Field(description="Engine for the regeneration ('template' or 'provider'; default: the current revision's engine).")] = None,
    max_retakes: Annotated[int, Field(description="Retake bound for this call (1-3, default 3 — the roadmap hard bound). When the variant's attempt reaches it, the outcome is NEEDS_HUMAN_REVISION and the task stays OPEN.")] = 3,
) -> dict:
    """One iteration of the QC feedback loop (R2.6, OWNER/ADMIN/
    EDITOR). A 'pass' resolves an open prompt_qc revision task for
    the node (a batch-failure task is NOT resolved by a QC pass).
    A 'fail' opens (or refreshes) a prompt_qc revision task, renders
    a revised prompt variant carrying the findings as feedback, and
    — unless ``regenerate`` is False — regenerates from it as a new
    DRAFT revision. Retakes are bounded: after the bound the
    outcome is NEEDS_HUMAN_REVISION, the task stays OPEN, and the
    exhaustion is audited (PROMPT_QC_ESCALATED). Nothing here
    approves, waives, or releases — every revision stays DRAFT."""
    with _session("submit_prompt_qc") as (db, user):
        doc = _document_for(db, user, document_id, allowed_roles=WRITE_ROLES)
        _check_project_rate_limit(user, doc.project_id)
        return prompt_engine.submit_qc(
            db, document=doc, actor=user, verdict=verdict,
            findings=findings, evidence_ref=evidence_ref,
            regenerate=regenerate, engine=engine, max_retakes=max_retakes,
        )


@mcp.tool(meta=tool_meta("list_prompt_variants"))
def list_prompt_variants(
    project_id: Annotated[str, Field(description="Project UUID.")],
    node_id: Annotated[str | None, Field(description="Optional plan node id filter (e.g. 'N002').")] = None,
    document_id: Annotated[str | None, Field(description="Optional document UUID filter.")] = None,
) -> dict:
    """List a project's prompt variants (R2.6, any member), newest
    first: per variant the key, renderer version, prompt sha, parent
    key + attempt, clause/tag/media lists, use + token counters,
    cost (``cost_usd`` is null while the variant is unpriced —
    ``cost_basis`` says ``not_priced``, never 0), and QC counters
    (passed/failed, last verdict). Prompt text is NOT returned here
    — use ``get_prompt_variant`` for one variant's full text."""
    with _session("list_prompt_variants") as (db, user):
        project = _project_for(db, user, project_id, allowed_roles=READ_ROLES)
        variants = prompt_engine.list_variants(
            db, project_id=project.id, node_id=node_id,
            document_id=document_id)
        return {"project_id": str(project.id),
                "variants": [prompt_engine.variant_to_dict(v)
                             for v in variants]}


@mcp.tool(meta=tool_meta("get_prompt_variant"))
def get_prompt_variant(
    project_id: Annotated[str, Field(description="Project UUID.")],
    variant_key: Annotated[str, Field(description="Variant key (from render_prompt or list_prompt_variants).")],
) -> dict:
    """One prompt variant with its full text (R2.6, any member):
    the exact prompt the variant renders, its key + sha, parent key
    + attempt, QC history (last 20 verdicts with evidence refs),
    use + token counters, and cost (null while unpriced)."""
    with _session("get_prompt_variant") as (db, user):
        project = _project_for(db, user, project_id, allowed_roles=READ_ROLES)
        variant = prompt_engine.get_variant(
            db, project_id=project.id, variant_key=variant_key)
        return {"variant": prompt_engine.variant_to_dict(
            variant, include_text=True)}


# ---------------------------------------------------------------------------
# Job / project subscriptions (P2 push notifications)
# ---------------------------------------------------------------------------

def _register_live_session(user, ctx: Context) -> None:
    """Record this call's live session for push delivery (P2).

    Best-effort: when there is no request session (should not
    happen on either transport) nothing is registered and the
    subscription still stands in Redis.
    """
    try:
        session = ctx.request_context.session
    except Exception:
        return
    if session is not None:
        live_sessions.register(str(user.id), session)


def _register_current_live_session(user) -> None:
    """Record the calling session for push delivery, on EVERY tool
    call (P2; invoked from ``_session()``).

    A subscription lives in Redis per user, so it survives a process
    death — but delivery needs the *live* session object, which lives
    only in the serving process's memory. A client that re-initializes
    on a new process (the normal reconnect flow) has a new session
    object that nothing has registered yet; without this, only a fresh
    subscribe call would re-register it and a merely re-initialized
    client would silently get no push — its ``list_subscriptions``
    catch-up call would show the subscription alive while delivery
    stayed dead. Found by the P1+P2 live smoke, 29 Nov 2026:
    the re-initialized client got no ``job.completed`` for a job it
    was still subscribed to.

    Best-effort and idempotent: outside a request (direct service
    calls, tests driving the service layer) ``mcp.get_context()``
    has no request context and nothing is registered; the
    subscription still stands in Redis and the subscribe tools
    register explicitly (which also covers stdio, where the actor
    comes from configuration rather than a request).
    """
    try:
        ctx = mcp.get_context()
        session = ctx.request_context.session
    except (ValueError, LookupError):
        return
    if session is not None:
        live_sessions.register(str(user.id), session)


@mcp.tool(meta=tool_meta("subscribe_to_job"))
def subscribe_to_job(
    job_id: Annotated[str, Field(description="Generation job UUID to subscribe to.")],
    ctx: Context,
) -> dict:
    """Subscribe to push notifications for one generation job.

    The client receives a ``notifications/message`` (level ``info``,
    logger ``gde``) with structured ``data`` when the job completes,
    fails, pauses, is cancelled, or is dead-lettered — no polling.
    The subscription is stored per user in Redis, so it survives a
    process death and a session re-establishment; delivery itself
    needs a live stateful streamable-HTTP session (over stdio the
    subscription is recorded but nothing can be pushed to a
    one-shot process). Any project member may subscribe; a client
    that never subscribed receives nothing.
    """
    with _session("subscribe_to_job") as (db, user):
        job = generation_service.get_job(db, job_id=_uuid(job_id, "job_id"))
        require_membership(db, project_id=job.project_id, user=user, allowed_roles=READ_ROLES)
        _check_project_rate_limit(user, job.project_id)
        subscriptions.subscribe_job(str(user.id), str(job.id))
        _register_live_session(user, ctx)
        return {"subscribed": {"job_id": str(job.id),
                               "project_id": str(job.project_id),
                               "status": job.status.value}}


@mcp.tool(meta=tool_meta("subscribe_to_project"))
def subscribe_to_project(
    project_id: Annotated[str, Field(description="Project UUID to subscribe to.")],
    ctx: Context,
) -> dict:
    """Subscribe to push notifications for every job in one project.

    Same delivery semantics as ``subscribe_to_job``: a
    ``notifications/message`` per job completion, failure, pause,
    cancellation, or dead-lettering in this project. Any project
    member may subscribe.
    """
    with _session("subscribe_to_project") as (db, user):
        project = _project_for(db, user, project_id, allowed_roles=READ_ROLES)
        subscriptions.subscribe_project(str(user.id), str(project.id))
        _register_live_session(user, ctx)
        return {"subscribed": {"project_id": str(project.id)}}


@mcp.tool(meta=tool_meta("unsubscribe"))
def unsubscribe(
    job_id: Annotated[str | None, Field(description="Generation job UUID to stop following.")] = None,
    project_id: Annotated[str | None, Field(description="Project UUID to stop following.")] = None,
) -> dict:
    """Stop receiving push notifications for one job and/or project.

    Pass at least one of ``job_id`` / ``project_id``. Returns
    whether each named subscription existed and was removed.
    """
    if job_id is None and project_id is None:
        raise ToolError("[validation_error] pass job_id, project_id, or both")
    removed: dict = {}
    with _session("unsubscribe") as (db, user):
        if job_id is not None:
            job = generation_service.get_job(db, job_id=_uuid(job_id, "job_id"))
            require_membership(db, project_id=job.project_id, user=user, allowed_roles=READ_ROLES)
            _check_project_rate_limit(user, job.project_id)
            removed["job_id"] = subscriptions.unsubscribe_job(str(user.id), str(job.id))
        if project_id is not None:
            project = _project_for(db, user, project_id, allowed_roles=READ_ROLES)
            removed["project_id"] = subscriptions.unsubscribe_project(
                str(user.id), str(project.id))
        return {"unsubscribed": removed}


@mcp.tool(meta=tool_meta("list_subscriptions"))
def list_subscriptions() -> dict:
    """List this user's job and project push subscriptions.

    Jobs carry their current status, so a client that
    re-established its session can catch up on anything it missed
    without polling each job individually.
    """
    with _session("list_subscriptions") as (db, user):
        subs = subscriptions.list_subscriptions(str(user.id))
        jobs = []
        for job_id in subs["jobs"]:
            job = db.get(GenerationJob, uuid.UUID(job_id))
            if job is None:
                continue
            jobs.append({"job_id": str(job.id),
                         "project_id": str(job.project_id),
                         "status": job.status.value})
        return {"jobs": jobs, "projects": subs["projects"]}


# ---------------------------------------------------------------------------
# Agent tokens (P6)
# ---------------------------------------------------------------------------
# Long-lived bearer tokens for MCP clients (CI jobs, scripts, other
# agents) over the streamable-HTTP transport: ``Authorization:
# Bearer gde_<secret>``. The secret is shown ONCE at creation /
# rotation and never stored — only its SHA-256 hash. A token acts as
# its owner (project roles still apply per tool) and carries scopes:
# ``read`` (read tools only) or ``write`` (read + write tools);
# ``_check_token_scope`` enforces this in ``_session``. Tokens are
# per-user, not per-project: these tools always operate on the
# CALLER's own tokens (no user_id parameter), and a read-scoped
# token cannot create a token (no privilege escalation). Token auth
# is MCP-HTTP only — REST still requires a JWT, and stdio stays
# single-user local (these tools work there too, so the first token
# can be created over stdio).

@mcp.tool(meta=tool_meta("create_agent_token"))
def create_agent_token(
    name: Annotated[str, Field(description="Human-readable token name (e.g. 'ci-nightly').")],
    scopes: Annotated[list[str], Field(description="Scopes: ['read'] for read-only tools, or ['read', 'write'] / ['write'] for read + write tools.")] = ["read"],
    expires_in_days: Annotated[int | None, Field(description="Optional expiry in whole days (>= 1). Omit for a token that never expires.")] = None,
) -> dict:
    """Create an agent token for the caller (any authenticated user).

    Returns the token metadata plus the ``secret`` — store it now:
    it is never shown again. The secret authenticates as the caller
    over MCP streamable-HTTP only (``Authorization: Bearer <secret>``).
    """
    with _session("create_agent_token") as (db, user):
        token, secret = agent_token_service.create_token(
            db, user=user, name=name, scopes=scopes,
            expires_in_days=expires_in_days,
        )
        return {"agent_token": agent_token_to_dict(token), "secret": secret}


@mcp.tool(meta=tool_meta("list_agent_tokens"))
def list_agent_tokens() -> dict:
    """List the caller's agent tokens (metadata only — secrets are
    never stored and never shown again)."""
    with _session("list_agent_tokens") as (db, user):
        tokens = agent_token_service.list_tokens(db, user=user)
        return {"agent_tokens": [agent_token_to_dict(t) for t in tokens]}


@mcp.tool(meta=tool_meta("revoke_agent_token"))
def revoke_agent_token(
    token_id: Annotated[str, Field(description="Agent token UUID.")],
) -> dict:
    """Revoke one of the caller's agent tokens (OWNER of the token
    only — another user's token id is a 404). A revoked token is
    refused immediately, both at the HTTP edge and in the scope
    check; revocation is permanent."""
    with _session("revoke_agent_token") as (db, user):
        token = agent_token_service.revoke_token(
            db, user=user, token_id=_uuid(token_id, "token_id"))
        return {"agent_token": agent_token_to_dict(token)}


@mcp.tool(meta=tool_meta("rotate_agent_token"))
def rotate_agent_token(
    token_id: Annotated[str, Field(description="Agent token UUID.")],
) -> dict:
    """Rotate one of the caller's agent tokens: the old token is
    revoked and a new one with the same name, scopes, and expiry is
    created. Returns the new token metadata plus the new ``secret``
    (shown once). The old secret stops working immediately."""
    with _session("rotate_agent_token") as (db, user):
        new_token, secret = agent_token_service.rotate_token(
            db, user=user, token_id=_uuid(token_id, "token_id"))
        return {"agent_token": agent_token_to_dict(new_token),
                "secret": secret,
                "rotated_from_token_id": token_id}


# ---------------------------------------------------------------------------
# Resources
# ---------------------------------------------------------------------------

@mcp.resource("gde://projects/{project_id}")
def resource_project(project_id: str) -> str:
    """Project metadata as JSON (members only)."""
    with _session("resource_project") as (db, user):
        project = _project_for(db, user, project_id, allowed_roles=READ_ROLES)
        return json.dumps(project_to_dict(project), indent=2)


@mcp.resource("gde://documents/{document_id}")
def resource_document(document_id: str) -> str:
    """A document's current revision content as Markdown (members only)."""
    with _session("resource_document") as (db, user):
        doc = _document_for(db, user, document_id, allowed_roles=READ_ROLES)
        if doc.current_revision_id is None:
            return f"# {doc.title}\n\n_No revision yet — generate one with generate_document._"
        revision = db.get(DocumentRevision, doc.current_revision_id)
        return revision.content


@mcp.resource("gde://documents/{document_id}/revisions/{version}")
def resource_revision(document_id: str, version: str) -> str:
    """One exact document revision's content as Markdown (members only)."""
    with _session("resource_revision") as (db, user):
        doc = _document_for(db, user, document_id, allowed_roles=READ_ROLES)
        try:
            version_int = int(version)
        except ValueError:
            raise ToolError(f"[validation_error] 'version' must be an integer (got {version!r})") from None
        revision = db.execute(select(DocumentRevision).where(
            DocumentRevision.document_id == doc.id,
            DocumentRevision.version == version_int,
        )).scalar_one_or_none()
        if revision is None:
            raise NotFoundError(f"document revision v{version} not found")
        return revision.content


@mcp.resource("gde://exports/{export_id}")
def resource_export(export_id: str) -> str:
    """An export package's manifest as JSON (members only)."""
    with _session("resource_export") as (db, user):
        package = db.get(ExportPackage, _uuid(export_id, "export_id"))
        if package is None:
            raise NotFoundError("export package not found")
        require_membership(db, project_id=package.project_id, user=user, allowed_roles=READ_ROLES)
        _check_project_rate_limit(user, package.project_id)
        return json.dumps(export_to_dict(package), indent=2)


# ---------------------------------------------------------------------------
# Prompts
# ---------------------------------------------------------------------------

@mcp.prompt("plan-from-brief")
def plan_from_brief(
    project_id: Annotated[str, Field(description="Project UUID whose brief should drive the plan.")],
) -> str:
    """Build a plan-proposal prompt from a project's active brief.

    The model should call the ``propose_plan`` tool with the brief's
    deliverables — it must not invent deliverables or facts, and must
    flag anything unknown as NEEDS_INPUT.
    """
    with _session("plan_from_brief") as (db, user):
        project = _project_for(db, user, project_id, allowed_roles=READ_ROLES)
        brief = brief_service.get_brief(db, project_id=project.id)
        if brief is None or brief.current_revision is None:
            raise NotFoundError("brief not found for this project")
        content = BriefContent.model_validate(brief.current_revision.snapshot)
        lines = [
            f"Propose a document plan for the project '{project.name}' from its brief below.",
            "",
            f"Purpose: {content.purpose or '(not stated)'}",
            f"Audience: {content.audience or '(not stated)'}",
            f"Scope: {content.scope or '(not stated)'}",
            f"Required deliverables: {', '.join(content.required_deliverables) or '(none stated)'}",
            f"Formats: {', '.join(content.formats) or '(not stated)'}",
            f"Acceptance criteria: {'; '.join(content.acceptance_criteria) or '(none stated)'}",
            f"Open questions: {'; '.join(content.open_questions) or '(none)'}",
            f"Assumptions: {'; '.join(content.assumptions) or '(none)'}",
            "",
            "Use the propose_plan tool with category, format_preferences, "
            "and requested_deliverables taken from the brief above. Do not "
            "invent deliverables, facts, or acceptance criteria that the "
            "brief does not state; anything the brief leaves open must be "
            "flagged NEEDS_INPUT, not filled in silently. Every proposed "
            "document needs a distinct purpose and reader.",
        ]
        return "\n".join(lines)


@mcp.prompt("review-document")
def review_document(
    document_id: Annotated[str, Field(description="Document UUID to review.")],
) -> str:
    """Build a document-review prompt from the document's current revision.

    The model should check structure, required sections, unresolved
    placeholders, and cross-document consistency — using
    run_validation and list_findings for evidence — and must never
    approve content itself: approval is a human decision via
    submit_review + decide_review.
    """
    with _session("review_document") as (db, user):
        doc = _document_for(db, user, document_id, allowed_roles=READ_ROLES)
        if doc.current_revision_id is None:
            raise NotFoundError("document has no revision to review")
        revision = db.get(DocumentRevision, doc.current_revision_id)
        content = revision.content or ""
        if len(content) > 12000:
            content = content[:12000] + "\n\n[... content truncated at 12000 characters ...]"
        return "\n".join([
            f"Review document '{doc.title}' (revision v{revision.version}, status {doc.status.value}).",
            "",
            "Checklist:",
            "1. Are all required sections present and in the right order?",
            "2. Any unresolved placeholders (NEEDS_INPUT / ASSUMPTION / NOT_VERIFIED)?",
            "3. Are claims traceable to sources, and are inferences labelled as such?",
            "4. Any contradictions with the document plan or sibling documents?",
            "",
            "Use run_validation and list_findings for evidence; do not "
            "rely on a single read. Report findings with severity and a "
            "recommended action. Do NOT approve the document yourself — "
            "approval is a human decision through submit_review and "
            "decide_review.",
            "",
            "--- document content ---",
            content,
        ])
