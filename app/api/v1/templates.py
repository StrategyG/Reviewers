"""Template + schema registry routes (Fase 3, spec section 8).

Templates/schemas are versioned: creating a revision appends a new
immutable version; listing returns the current revision inline.
Updating a template never rewrites an existing document — documents
pin the template/schema version they were generated with.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.v1.deps import get_current_user
from app.domain.enums import TemplateScope
from app.domain.errors import NotFoundError
from app.infra.db.session import get_db
from app.models.project import Project, ProjectMember
from app.models.template import SchemaDefinition, Template
from app.models.user import User
from app.models.workspace import Workspace
from app.schemas.template import (
    SchemaCreate,
    SchemaResponse,
    SchemaRevisionCreate,
    SchemaRevisionResponse,
    TemplateCreate,
    TemplateResponse,
    TemplateRevisionCreate,
    TemplateRevisionResponse,
)
from app.services import template_service

router = APIRouter(tags=["templates"])


def _check_template_scope(db: Session, user: User, scope: TemplateScope,
                          workspace_id: uuid.UUID | None, project_id: uuid.UUID | None) -> None:
    """Scope authorization for template/schema creation (MVP).

    PROJECT scope: caller must be a project member with a write role
    (OWNER/ADMIN/EDITOR). WORKSPACE scope: caller must own the
    workspace. GLOBAL scope: creation is DISABLED in the MVP (M3, PR
    #1): there is no global-admin role yet, so any authenticated user
    creating a global template/schema would pollute the shared
    registry. Returns 403 with a clear message. The built-in global
    templates/schemas are seeded by ``app.scripts.seed_templates``
    (service level, not this route) and remain readable by everyone.
    Non-members get 404; insufficient roles get 403, matching the
    project-access contract in deps.py.
    """
    from fastapi import HTTPException

    from app.domain.enums import Role

    if scope == TemplateScope.GLOBAL:
        raise HTTPException(
            status_code=403,
            detail="GLOBAL templates disabled until global-admin role exists",
        )
    if scope == TemplateScope.PROJECT:
        project = db.get(Project, project_id) if project_id else None
        member = None
        if project is not None:
            member = db.execute(select(ProjectMember).where(
                ProjectMember.project_id == project.id, ProjectMember.user_id == user.id
            )).scalar_one_or_none()
        if project is None or member is None:
            raise NotFoundError("project not found")
        if member.role not in (Role.OWNER, Role.ADMIN, Role.EDITOR):
            raise HTTPException(status_code=403, detail=f"role {member.role.value} may not create project templates")
    elif scope == TemplateScope.WORKSPACE:
        workspace = db.get(Workspace, workspace_id) if workspace_id else None
        if workspace is None or workspace.owner_id != user.id:
            raise NotFoundError("workspace not found")


def _template_response(db: Session, template: Template) -> TemplateResponse:
    current = None
    if template.current_revision_id is not None:
        from app.models.template import TemplateRevision

        rev = db.get(TemplateRevision, template.current_revision_id)
        if rev is not None:
            current = TemplateRevisionResponse.model_validate(rev)
    return TemplateResponse(
        id=template.id, scope=template.scope, workspace_id=template.workspace_id,
        project_id=template.project_id, name=template.name,
        document_type=template.document_type, description=template.description,
        current_revision_id=template.current_revision_id, current_revision=current,
        created_by_id=template.created_by_id, created_at=template.created_at,
        updated_at=template.updated_at,
    )


def _schema_response(db: Session, schema: SchemaDefinition) -> SchemaResponse:
    current = None
    if schema.current_revision_id is not None:
        from app.models.template import SchemaRevision

        rev = db.get(SchemaRevision, schema.current_revision_id)
        if rev is not None:
            current = SchemaRevisionResponse.model_validate(rev)
    return SchemaResponse(
        id=schema.id, scope=schema.scope, workspace_id=schema.workspace_id,
        project_id=schema.project_id, name=schema.name, description=schema.description,
        current_revision_id=schema.current_revision_id, current_revision=current,
        created_by_id=schema.created_by_id, created_at=schema.created_at,
        updated_at=schema.updated_at,
    )


# --- Templates ---------------------------------------------------------------

@router.post("/templates", response_model=TemplateResponse, status_code=201)
def create_template(payload: TemplateCreate, db: Session = Depends(get_db),
                    user: User = Depends(get_current_user)):
    _check_template_scope(db, user, payload.scope, payload.workspace_id, payload.project_id)
    template = template_service.create_template(
        db, actor=user, scope=payload.scope, name=payload.name,
        document_type=payload.document_type, content=payload.content,
        description=payload.description, workspace_id=payload.workspace_id,
        project_id=payload.project_id,
    )
    return _template_response(db, template)


@router.get("/templates", response_model=list[TemplateResponse])
def list_templates(scope: TemplateScope | None = None, project_id: uuid.UUID | None = None,
                   workspace_id: uuid.UUID | None = None, document_type: str | None = None,
                   db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return [_template_response(db, t) for t in template_service.list_templates(
        db, scope=scope, project_id=project_id, workspace_id=workspace_id, document_type=document_type,
        caller=user)]


@router.get("/templates/{template_id}", response_model=TemplateResponse)
def get_template(template_id: uuid.UUID, db: Session = Depends(get_db),
                 user: User = Depends(get_current_user)):
    return _template_response(db, template_service.get_template(db, template_id=template_id, caller=user))


@router.post("/templates/{template_id}/revisions", response_model=TemplateRevisionResponse, status_code=201)
def create_template_revision(template_id: uuid.UUID, payload: TemplateRevisionCreate,
                             db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    template = template_service.get_template(db, template_id=template_id, caller=user)
    _check_template_scope(db, user, template.scope, template.workspace_id, template.project_id)
    revision = template_service.create_template_revision(db, template=template, actor=user, content=payload.content)
    return TemplateRevisionResponse.model_validate(revision)


@router.get("/templates/{template_id}/revisions", response_model=list[TemplateRevisionResponse])
def list_template_revisions(template_id: uuid.UUID, db: Session = Depends(get_db),
                            user: User = Depends(get_current_user)):
    template = template_service.get_template(db, template_id=template_id, caller=user)
    return [TemplateRevisionResponse.model_validate(r) for r in template.revisions]


@router.get("/templates/{template_id}/revisions/{version}", response_model=TemplateRevisionResponse)
def get_template_revision(template_id: uuid.UUID, version: int, db: Session = Depends(get_db),
                          user: User = Depends(get_current_user)):
    template = template_service.get_template(db, template_id=template_id, caller=user)
    return TemplateRevisionResponse.model_validate(
        template_service.get_template_revision(db, template=template, version=version))


# --- Schemas -----------------------------------------------------------------

@router.post("/schemas", response_model=SchemaResponse, status_code=201)
def create_schema(payload: SchemaCreate, db: Session = Depends(get_db),
                  user: User = Depends(get_current_user)):
    _check_template_scope(db, user, payload.scope, payload.workspace_id, payload.project_id)
    schema = template_service.create_schema(
        db, actor=user, scope=payload.scope, name=payload.name,
        fields=[f.model_dump(mode="json") for f in payload.fields],
        description=payload.description, workspace_id=payload.workspace_id,
        project_id=payload.project_id,
    )
    return _schema_response(db, schema)


@router.get("/schemas", response_model=list[SchemaResponse])
def list_schemas(scope: TemplateScope | None = None, project_id: uuid.UUID | None = None,
                 workspace_id: uuid.UUID | None = None,
                 db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return [_schema_response(db, s) for s in template_service.list_schemas(
        db, scope=scope, project_id=project_id, workspace_id=workspace_id, caller=user)]


@router.get("/schemas/{schema_id}", response_model=SchemaResponse)
def get_schema(schema_id: uuid.UUID, db: Session = Depends(get_db),
               user: User = Depends(get_current_user)):
    return _schema_response(db, template_service.get_schema(db, schema_id=schema_id, caller=user))


@router.post("/schemas/{schema_id}/revisions", response_model=SchemaRevisionResponse, status_code=201)
def create_schema_revision(schema_id: uuid.UUID, payload: SchemaRevisionCreate,
                           db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    schema = template_service.get_schema(db, schema_id=schema_id, caller=user)
    _check_template_scope(db, user, schema.scope, schema.workspace_id, schema.project_id)
    revision = template_service.create_schema_revision(
        db, schema=schema, actor=user, fields=[f.model_dump(mode="json") for f in payload.fields])
    return SchemaRevisionResponse.model_validate(revision)


@router.get("/schemas/{schema_id}/revisions", response_model=list[SchemaRevisionResponse])
def list_schema_revisions(schema_id: uuid.UUID, db: Session = Depends(get_db),
                          user: User = Depends(get_current_user)):
    schema = template_service.get_schema(db, schema_id=schema_id, caller=user)
    return [SchemaRevisionResponse.model_validate(r) for r in schema.revisions]
