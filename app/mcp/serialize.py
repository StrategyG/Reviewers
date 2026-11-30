"""Serializers for the MCP layer.

ORM objects are converted to JSON-safe dicts by reusing the exact
Pydantic response models the REST API already returns — the MCP
surface and the HTTP surface therefore agree field-for-field. The
``*_to_response`` helpers here mirror the ones in ``app/api/v1/*``
(briefs / documents / plans routers) instead of duplicating their
logic in each tool.
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.models.brief import BriefRevision
from app.models.document import Document, DocumentRevision
from app.models.plan import DocumentPlan
from app.schemas.brief import BriefResponse, BriefRevisionResponse
from app.schemas.document import (
    DocumentResponse,
    DocumentRevisionResponse,
    GenerationJobResponse,
)
from app.schemas.export import ExportResponse
from app.schemas.plan import (
    PlanResponse,
    PlanSummary,
    PlanValidationFindingResponse,
    PlanValidationResponse,
    PlanValidationRunResponse,
)
from app.schemas.project import MemberResponse, ProjectResponse
from app.schemas.review import ApprovalResponse, ReviewResponse, WaiverResponse
from app.schemas.source import SourceResponse
from app.schemas.validation import ValidationFindingResponse, ValidationRunResponse
from app.services import plan_service


def project_to_dict(project) -> dict:
    return ProjectResponse.model_validate(project).model_dump(mode="json")


def member_to_dict(member, *, email: str | None = None) -> dict:
    """Mirror ``_member_response`` in ``app/api/v1/projects.py``.

    ``MemberResponse.email`` is not a column of ``ProjectMember``,
    so it cannot come from ``model_validate`` — the caller supplies
    the member user's email (or None when the user row is gone).
    """
    return MemberResponse(
        id=member.id,
        project_id=member.project_id,
        user_id=member.user_id,
        email=email,
        role=member.role,
        created_at=member.created_at,
    ).model_dump(mode="json")


def brief_to_dict(db: Session, brief) -> dict:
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
    ).model_dump(mode="json")


def source_to_dict(source) -> dict:
    return SourceResponse.model_validate(source).model_dump(mode="json")


def glossary_term_to_dict(term) -> dict:
    """One plan-glossary term (M5). Plain dict — no Pydantic schema
    exists for glossary terms (no REST surface for them)."""
    return {
        "id": str(term.id),
        "plan_id": str(term.plan_id),
        "term": term.term,
        "definition": term.definition,
        "canonical_value": term.canonical_value,
        "created_by_id": str(term.created_by_id) if term.created_by_id else None,
        "created_at": term.created_at.isoformat() if term.created_at else None,
        "updated_at": term.updated_at.isoformat() if term.updated_at else None,
    }


def agent_token_to_dict(token) -> dict:
    """One agent token's metadata (P6). Plain dict — no Pydantic
    schema exists for agent tokens (no REST surface for them).
    Deliberately metadata only: the secret is shown exactly once
    at creation / rotation and the hash is never returned."""
    return {
        "id": str(token.id),
        "user_id": str(token.user_id),
        "name": token.name,
        "scopes": list(token.scopes or []),
        "token_prefix": token.token_prefix,
        "expires_at": token.expires_at.isoformat() if token.expires_at else None,
        "last_used_at": token.last_used_at.isoformat() if token.last_used_at else None,
        "revoked_at": token.revoked_at.isoformat() if token.revoked_at else None,
        "created_at": token.created_at.isoformat() if token.created_at else None,
        "updated_at": token.updated_at.isoformat() if token.updated_at else None,
    }


def plan_to_dict(plan: DocumentPlan, *, include_validation: bool = False) -> dict:
    nodes = sorted(plan.nodes, key=lambda n: n.sort_order)
    required = sum(1 for n in nodes if n.required)
    summary = PlanSummary(
        node_count=len(nodes),
        required_count=required,
        optional_count=len(nodes) - required,
        dependency_count=len(plan.dependencies),
        mandatory_dependency_count=sum(1 for d in plan.dependencies if d.mandatory),
        approved=plan.status.value == "APPROVED",
    )
    validation = None
    if include_validation:
        validation = PlanValidationResponse(**plan_service.validation_summary(plan))
    return PlanResponse(
        id=plan.id,
        project_id=plan.project_id,
        brief_revision_id=plan.brief_revision_id,
        version=plan.version,
        status=plan.status,
        title=plan.title,
        category=plan.category,
        rationale=plan.rationale,
        requested_deliverables=list(plan.requested_deliverables or []),
        parameters=dict(plan.parameters or {}),
        supersedes_id=plan.supersedes_id,
        created_by_id=plan.created_by_id,
        approved_by_id=plan.approved_by_id,
        approved_at=plan.approved_at,
        created_at=plan.created_at,
        updated_at=plan.updated_at,
        nodes=nodes,
        dependencies=plan.dependencies,
        summary=summary,
        validation=validation,
    ).model_dump(mode="json")


def revision_to_dict(revision: DocumentRevision) -> dict:
    return DocumentRevisionResponse.model_validate(revision).model_dump(mode="json")


def document_to_dict(db: Session, document: Document) -> dict:
    current = None
    if document.current_revision_id is not None:
        revision = db.get(DocumentRevision, document.current_revision_id)
        if revision is not None:
            current = DocumentRevisionResponse.model_validate(revision)
    return DocumentResponse(
        id=document.id,
        project_id=document.project_id,
        plan_id=document.plan_id,
        node_id=document.node_id,
        document_id=document.document_id,
        path=document.path,
        title=document.title,
        format=document.format,
        status=document.status,
        current_revision_id=document.current_revision_id,
        current_revision=current,
        created_by_id=document.created_by_id,
        created_at=document.created_at,
        updated_at=document.updated_at,
    ).model_dump(mode="json")


def job_to_dict(job) -> dict:
    return GenerationJobResponse.model_validate(job).model_dump(mode="json")


def dead_letter_to_dict(row) -> dict:
    """One dead-letter row as JSON.

    There is deliberately no REST response model for dead letters
    (no dead-letter HTTP endpoints exist — the queue is operated by
    the worker CLI and these MCP tools), so the dict is built from
    the row's own fields. ``payload`` is the full snapshot taken at
    dead-letter time (parameters, node_ids, items, engine,
    provider_name, instruction) — the evidence a human (or agent)
    needs to decide whether to requeue. Datetimes serialize ISO.
    """
    def _ts(value):
        return value.isoformat() if value is not None else None

    return {
        "id": str(row.id),
        "job_id": str(row.job_id),
        "project_id": str(row.project_id),
        "kind": row.kind,
        "attempts": row.attempts,
        "last_error_code": row.last_error_code,
        "last_error": row.last_error,
        "state": row.state.value if hasattr(row.state, "value") else str(row.state),
        "failed_at": _ts(row.failed_at),
        "requeued_at": _ts(row.requeued_at),
        "created_at": _ts(row.created_at),
        "updated_at": _ts(row.updated_at),
        "payload": dict(row.payload or {}),
    }


def run_to_dict(run, findings: list | None = None) -> dict:
    payload = ValidationRunResponse.model_validate(run).model_dump(mode="json")
    if findings is not None:
        payload["findings"] = [finding_to_dict(f) for f in findings]
    return payload


def plan_validation_run_to_dict(run, *, include_findings: bool = False) -> dict:
    """Stored plan-validation run (Item B). ``findings`` is embedded
    only when requested — the list endpoint returns counts."""
    payload = PlanValidationRunResponse.model_validate(run).model_dump(mode="json")
    payload["finding_count"] = len(run.findings)
    payload["findings"] = (
        [PlanValidationFindingResponse.model_validate(f).model_dump(mode="json")
         for f in run.findings]
        if include_findings
        else None
    )
    return payload


def finding_to_dict(finding) -> dict:
    return ValidationFindingResponse.model_validate(finding).model_dump(mode="json")


def review_to_dict(review) -> dict:
    return ReviewResponse.model_validate(review).model_dump(mode="json")


def approval_to_dict(approval, *, is_current: bool = False) -> dict:
    payload = ApprovalResponse.model_validate(approval).model_dump(mode="json")
    payload["is_current"] = is_current
    return payload


def waiver_to_dict(waiver) -> dict:
    return WaiverResponse.model_validate(waiver).model_dump(mode="json")


def export_to_dict(package) -> dict:
    return ExportResponse.model_validate(package).model_dump(mode="json")
