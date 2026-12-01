"""TemplateSchemaService (spec section 8).

Versioned global / workspace / project templates and schemas.
Precedence (explicit, documented, tested): a project-level template
with the same name + document type overrides a workspace one, which
overrides the global one. Version pinning: callers may pin an exact
template/schema version; documents record the pinned version at
generation time, so a later template revision never rewrites an
existing document (see generation_service + the Fase 3 tests).
"""

from __future__ import annotations

import logging
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domain.enums import AuditEventType, TemplateScope
from app.domain.errors import ConflictError, NotFoundError, ValidationError
from app.models.project import Project, ProjectMember
from app.models.template import SchemaDefinition, SchemaRevision, Template, TemplateRevision
from app.models.user import User
from app.models.workspace import Workspace
from app.services import audit_service

logger = logging.getLogger(__name__)

# --- Seeded built-in templates (also inserted by the Fase 3 migration
# and by app/scripts/seed_templates.py; kept here as the single source
# of the seed content). ---

GENERAL_REPORT_TEMPLATE = {
    "sections": [
        {"title": "Overview", "instruction": "State the purpose, scope, and intended reader in one paragraph.", "required": True},
        {"title": "Background", "instruction": "Summarise the background from the brief and cited sources only.", "required": True},
        {"title": "Findings", "instruction": "Present the findings, each tied to a cited source passage.", "required": True},
        {"title": "Risks and Limitations", "instruction": "List risks, unknowns, and limitations. Mark anything unverified.", "required": True},
        {"title": "Recommendations", "instruction": "Actionable recommendations, labelled as recommendations.", "required": False},
    ],
    "front_matter_required": ["document_id", "project_id", "title", "version", "status", "language", "format", "template_id", "schema_version", "created_at", "updated_at", "source_refs", "depends_on", "provenance"],
    "formatting": {"heading_style": "atx", "language": "en", "max_heading_depth": 3},
    "output_formats": ["markdown"],
    "validation_rules": ["GEN-REQUIRED-SECTIONS", "GEN-FRONT-MATTER"],
}

TECHNICAL_SPEC_TEMPLATE = {
    "sections": [
        {"title": "Overview", "instruction": "State the purpose, scope, and intended reader.", "required": True},
        {"title": "Requirements", "instruction": "List requirements from the brief and constraints, each testable.", "required": True},
        {"title": "Design", "instruction": "Describe the design, referencing upstream documents where they define canonical facts.", "required": True},
        {"title": "Interfaces", "instruction": "Describe interfaces and contracts. Mark anything not yet specified as NEEDS_INPUT.", "required": True},
        {"title": "Acceptance Criteria", "instruction": "Restate the node's acceptance criteria and how each is met or left open.", "required": True},
    ],
    "front_matter_required": ["document_id", "project_id", "title", "version", "status", "language", "format", "template_id", "schema_version", "created_at", "updated_at", "source_refs", "depends_on", "provenance"],
    "formatting": {"heading_style": "atx", "language": "en", "max_heading_depth": 3},
    "output_formats": ["markdown"],
    "validation_rules": ["GEN-REQUIRED-SECTIONS", "GEN-FRONT-MATTER"],
}

GENERAL_SCHEMA_FIELDS = [
    {"name": "title", "type": "string", "required": True},
    {"name": "audience", "type": "string", "required": True},
    {"name": "language", "type": "string", "required": False, "allowed_values": ["en", "id"]},
    {"name": "status", "type": "string", "required": True, "allowed_values": ["DRAFT", "IN_REVIEW", "APPROVED"]},
    {"name": "version", "type": "integer", "required": True, "constraints": {"minimum": 1}},
]


def _audit(db, *, event_type, actor, project_id, entity_type, entity_id, detail):
    audit_service.record_event(
        db, event_type=event_type, user_id=actor.id, project_id=project_id,
        entity_type=entity_type, entity_id=entity_id, detail=detail,
    )


def _next_version(revisions) -> int:
    return (max((r.version for r in revisions), default=0) + 1)


# ---------------------------------------------------------------------------
# Scope / membership isolation (M3, PR #1 review fix)
#
# Read rule, applied identically by get/list/resolve (templates and
# schemas): GLOBAL is readable by every authenticated user; PROJECT
# is readable only by members of that project; WORKSPACE is readable
# only by the workspace owner or a member of a project in that
# workspace. A template the caller may not read is reported as 404
# (never 403) so its existence does not leak across projects.
# ``caller=None`` keeps the pre-fix behaviour for trusted internal
# callers (seed scripts); every HTTP/MCP entry point passes a caller.
# ---------------------------------------------------------------------------

def _is_workspace_member(db: Session, *, user: User, workspace_id: uuid.UUID | None) -> bool:
    if workspace_id is None:
        return False
    workspace = db.get(Workspace, workspace_id)
    if workspace is None:
        return False
    if workspace.owner_id == user.id:
        return True
    return db.execute(
        select(ProjectMember)
        .join(Project, Project.id == ProjectMember.project_id)
        .where(Project.workspace_id == workspace_id, ProjectMember.user_id == user.id)
    ).scalar_one_or_none() is not None


def _can_read_scoped(db: Session, *, user: User, scope: TemplateScope,
                     workspace_id: uuid.UUID | None, project_id: uuid.UUID | None) -> bool:
    if scope == TemplateScope.GLOBAL:
        return True
    if scope == TemplateScope.PROJECT:
        if project_id is None:
            return False
        return db.execute(
            select(ProjectMember).where(
                ProjectMember.project_id == project_id, ProjectMember.user_id == user.id
            )
        ).scalar_one_or_none() is not None
    if scope == TemplateScope.WORKSPACE:
        return _is_workspace_member(db, user=user, workspace_id=workspace_id)
    return False


def can_read_template(db: Session, *, user: User, template: Template) -> bool:
    return _can_read_scoped(
        db, user=user, scope=template.scope,
        workspace_id=template.workspace_id, project_id=template.project_id,
    )


def can_read_schema(db: Session, *, user: User, schema: SchemaDefinition) -> bool:
    return _can_read_scoped(
        db, user=user, scope=schema.scope,
        workspace_id=schema.workspace_id, project_id=schema.project_id,
    )


# ---------------------------------------------------------------------------
# Templates
# ---------------------------------------------------------------------------

def create_template(db: Session, *, actor: User, scope: TemplateScope, name: str,
                    document_type: str, content: dict, description: str | None = None,
                    workspace_id: uuid.UUID | None = None, project_id: uuid.UUID | None = None) -> Template:
    if scope == TemplateScope.PROJECT and project_id is None:
        raise ValidationError("project_id is required for a PROJECT-scoped template")
    if scope == TemplateScope.WORKSPACE and workspace_id is None:
        raise ValidationError("workspace_id is required for a WORKSPACE-scoped template")
    existing = db.execute(select(Template).where(
        Template.scope == scope, Template.name == name, Template.document_type == document_type,
        Template.workspace_id == workspace_id if scope == TemplateScope.WORKSPACE else True,
        Template.project_id == project_id if scope == TemplateScope.PROJECT else True,
    )).scalars().all()
    # The query above is scope-filtered only loosely; check exact scope match in Python.
    for t in existing:
        if t.scope == scope and t.workspace_id == workspace_id and t.project_id == project_id:
            raise ConflictError(f"template '{name}' ({document_type}) already exists at {scope.value} scope")
    template = Template(scope=scope, workspace_id=workspace_id, project_id=project_id,
                        name=name, document_type=document_type, description=description, created_by_id=actor.id)
    db.add(template)
    db.flush()
    revision = TemplateRevision(template_id=template.id, version=1, content=content, author_id=actor.id)
    db.add(revision)
    db.flush()
    template.current_revision_id = revision.id
    _audit(db, event_type=AuditEventType.TEMPLATE_CREATED, actor=actor, project_id=project_id,
           entity_type="template", entity_id=template.id,
           detail={"name": name, "document_type": document_type, "scope": scope.value, "version": 1})
    db.commit()
    db.refresh(template)
    return template


def create_template_revision(db: Session, *, template: Template, actor: User, content: dict) -> TemplateRevision:
    """Append a new template revision (version+1). Existing documents
    are untouched — they pin the version they were generated with."""
    version = _next_version(list(template.revisions))
    revision = TemplateRevision(template_id=template.id, version=version, content=content, author_id=actor.id)
    db.add(revision)
    db.flush()
    template.current_revision_id = revision.id
    _audit(db, event_type=AuditEventType.TEMPLATE_REVISION_CREATED, actor=actor,
           project_id=template.project_id, entity_type="template", entity_id=template.id,
           detail={"name": template.name, "version": version})
    db.commit()
    db.refresh(revision)
    # R2.3: a new revision autonomously re-validates every document
    # built on the template (one async impact job per affected
    # project; sync fallback when the queue is down). Fail-safe: a
    # broken impact path must never fail the revision creation
    # itself — the revision is already committed here.
    try:
        from app.services import template_impact

        template_impact.enqueue_impact_jobs(
            db, template=template, template_revision=revision, actor=actor)
    except Exception:
        logger.exception(
            "template-impact enqueue failed for template %s v%s",
            template.id, version)
    return revision


def get_template(db: Session, *, template_id: uuid.UUID, caller: User | None = None) -> Template:
    template = db.get(Template, template_id)
    if template is None:
        raise NotFoundError("template not found")
    if caller is not None and not can_read_template(db, user=caller, template=template):
        raise NotFoundError("template not found")
    return template


def list_templates(db: Session, *, scope: TemplateScope | None = None,
                   project_id: uuid.UUID | None = None, workspace_id: uuid.UUID | None = None,
                   document_type: str | None = None,
                   caller: User | None = None) -> list[Template]:
    q = select(Template)
    if scope is not None:
        q = q.where(Template.scope == scope)
    if project_id is not None:
        q = q.where(Template.project_id == project_id)
    if workspace_id is not None:
        q = q.where(Template.workspace_id == workspace_id)
    if document_type is not None:
        q = q.where(Template.document_type == document_type)
    templates = list(db.execute(q.order_by(Template.name)).scalars().all())
    if caller is not None:
        templates = [t for t in templates if can_read_template(db, user=caller, template=t)]
    return templates


def get_template_revision(db: Session, *, template: Template, version: int | None) -> TemplateRevision:
    if version is None:
        if template.current_revision is None:
            raise NotFoundError("template has no revisions")
        return template.current_revision
    rev = db.execute(select(TemplateRevision).where(
        TemplateRevision.template_id == template.id, TemplateRevision.version == version
    )).scalar_one_or_none()
    if rev is None:
        raise NotFoundError(f"template revision v{version} not found")
    return rev


def resolve_template(
    db: Session, *, project: Project, document_type: str,
    template_id: uuid.UUID | None = None, version: int | None = None,
    name: str | None = None, caller: User | None = None,
) -> tuple[Template, TemplateRevision]:
    """Resolve the template for a generation.

    Explicit pin wins: ``template_id`` (+ optional ``version``) is used
    verbatim — but only when the caller may read that template (M3):
    pinning a PROJECT template of another project is a 404, exactly
    like a direct GET. Otherwise precedence is PROJECT override >
    WORKSPACE > GLOBAL, matched by ``name`` (if given) or by
    ``document_type`` (first match, name order). Raises NotFoundError
    when nothing matches.
    """
    if template_id is not None:
        template = get_template(db, template_id=template_id, caller=caller)
        return template, get_template_revision(db, template=template, version=version)
    candidates = list_templates(db, document_type=document_type, caller=caller)
    if name is not None:
        candidates = [t for t in candidates if t.name == name]
    # Precedence: project (this project) > workspace (this workspace) > global.
    def rank(t: Template) -> int:
        if t.scope == TemplateScope.PROJECT and t.project_id == project.id:
            return 0
        if t.scope == TemplateScope.WORKSPACE and t.workspace_id == project.workspace_id:
            return 1
        if t.scope == TemplateScope.GLOBAL:
            return 2
        return 3
    candidates.sort(key=lambda t: (rank(t), t.name))
    for template in candidates:
        if rank(template) <= 2:
            return template, get_template_revision(db, template=template, version=version)
    # Fallback (decision D20): when no template matches the node's
    # document type, fall back to the generic "general-report" template
    # (same precedence), then to any global template. A document type
    # with no dedicated template is still generatable from the generic
    # template; the pinned template id/version is recorded on the
    # revision either way. Only when the registry is completely empty
    # does generation fail with NotFoundError.
    fallback = [t for t in list_templates(db, caller=caller) if t.name == "general-report"]
    fallback.sort(key=lambda t: (rank(t), t.name))
    for template in fallback:
        if rank(template) <= 2:
            return template, get_template_revision(db, template=template, version=version)
    global_templates = [t for t in list_templates(db, caller=caller) if t.scope == TemplateScope.GLOBAL]
    global_templates.sort(key=lambda t: t.name)
    if global_templates:
        template = global_templates[0]
        return template, get_template_revision(db, template=template, version=version)
    raise NotFoundError(
        f"no template found for document type '{document_type}'"
        + (f" named '{name}'" if name else "")
        + " (checked project, workspace, then global scope; no generic fallback template exists either)"
    )


# ---------------------------------------------------------------------------
# Schemas
# ---------------------------------------------------------------------------

def create_schema(db: Session, *, actor: User, scope: TemplateScope, name: str,
                  fields: list, description: str | None = None,
                  workspace_id: uuid.UUID | None = None, project_id: uuid.UUID | None = None) -> SchemaDefinition:
    if scope == TemplateScope.PROJECT and project_id is None:
        raise ValidationError("project_id is required for a PROJECT-scoped schema")
    if scope == TemplateScope.WORKSPACE and workspace_id is None:
        raise ValidationError("workspace_id is required for a WORKSPACE-scoped schema")
    for s in list(db.execute(select(SchemaDefinition).where(
            SchemaDefinition.scope == scope, SchemaDefinition.name == name)).scalars().all()):
        if s.workspace_id == workspace_id and s.project_id == project_id:
            raise ConflictError(f"schema '{name}' already exists at {scope.value} scope")
    schema = SchemaDefinition(scope=scope, workspace_id=workspace_id, project_id=project_id,
                              name=name, description=description, created_by_id=actor.id)
    db.add(schema)
    db.flush()
    revision = SchemaRevision(schema_id=schema.id, version=1, fields=fields, author_id=actor.id)
    db.add(revision)
    db.flush()
    schema.current_revision_id = revision.id
    _audit(db, event_type=AuditEventType.SCHEMA_CREATED, actor=actor, project_id=project_id,
           entity_type="schema", entity_id=schema.id, detail={"name": name, "scope": scope.value, "version": 1})
    db.commit()
    db.refresh(schema)
    return schema


def create_schema_revision(db: Session, *, schema: SchemaDefinition, actor: User, fields: list) -> SchemaRevision:
    version = _next_version(list(schema.revisions))
    revision = SchemaRevision(schema_id=schema.id, version=version, fields=fields, author_id=actor.id)
    db.add(revision)
    db.flush()
    schema.current_revision_id = revision.id
    _audit(db, event_type=AuditEventType.SCHEMA_REVISION_CREATED, actor=actor,
           project_id=schema.project_id, entity_type="schema", entity_id=schema.id,
           detail={"name": schema.name, "version": version})
    db.commit()
    db.refresh(revision)
    return revision


def get_schema(db: Session, *, schema_id: uuid.UUID, caller: User | None = None) -> SchemaDefinition:
    schema = db.get(SchemaDefinition, schema_id)
    if schema is None:
        raise NotFoundError("schema not found")
    if caller is not None and not can_read_schema(db, user=caller, schema=schema):
        raise NotFoundError("schema not found")
    return schema


def list_schemas(db: Session, *, scope: TemplateScope | None = None,
                 project_id: uuid.UUID | None = None, workspace_id: uuid.UUID | None = None,
                 caller: User | None = None) -> list[SchemaDefinition]:
    q = select(SchemaDefinition)
    if scope is not None:
        q = q.where(SchemaDefinition.scope == scope)
    if project_id is not None:
        q = q.where(SchemaDefinition.project_id == project_id)
    if workspace_id is not None:
        q = q.where(SchemaDefinition.workspace_id == workspace_id)
    schemas = list(db.execute(q.order_by(SchemaDefinition.name)).scalars().all())
    if caller is not None:
        schemas = [s for s in schemas if can_read_schema(db, user=caller, schema=s)]
    return schemas


def get_schema_revision(db: Session, *, schema: SchemaDefinition, version: int | None) -> SchemaRevision:
    if version is None:
        if schema.current_revision is None:
            raise NotFoundError("schema has no revisions")
        return schema.current_revision
    rev = db.execute(select(SchemaRevision).where(
        SchemaRevision.schema_id == schema.id, SchemaRevision.version == version
    )).scalar_one_or_none()
    if rev is None:
        raise NotFoundError(f"schema revision v{version} not found")
    return rev


def resolve_schema(db: Session, *, project: Project, schema_id: uuid.UUID | None = None,
                   version: int | None = None, name: str | None = None,
                   caller: User | None = None) -> SchemaRevision | None:
    """Resolve a schema the same way as templates (explicit pin wins,
    else project > workspace > global by name). Returns None when no
    schema is requested and none matches — schemas are optional.
    A pinned schema the caller may not read is a 404 (M3)."""
    if schema_id is not None:
        schema = get_schema(db, schema_id=schema_id, caller=caller)
        return get_schema_revision(db, schema=schema, version=version)
    candidates = list_schemas(db, caller=caller)
    if name is not None:
        candidates = [s for s in candidates if s.name == name]
    else:
        return None

    def rank(s: SchemaDefinition) -> int:
        if s.scope == TemplateScope.PROJECT and s.project_id == project.id:
            return 0
        if s.scope == TemplateScope.WORKSPACE and s.workspace_id == project.workspace_id:
            return 1
        if s.scope == TemplateScope.GLOBAL:
            return 2
        return 3
    candidates.sort(key=lambda s: (rank(s), s.name))
    for schema in candidates:
        if rank(schema) <= 2:
            return get_schema_revision(db, schema=schema, version=version)
    return None
