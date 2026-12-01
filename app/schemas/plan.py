"""Pydantic v2 schemas — document plans, nodes, dependencies (Fase 2,
spec sections 5, 6, 13)."""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, Field, field_validator

from app.domain.enums import (
    DependencyDirection,
    DependencyStatus,
    DependencyType,
    DocumentNodeType,
    PlanStatus,
)

# R2.6 (prompt engine): bounds on the verbatim-clause contract a
# node may declare. Clauses are matched verbatim against generated
# output, so a blank clause would match everywhere (or nowhere
# meaningful) and an unbounded list would bloat every prompt.
MAX_CLAUSES_PER_NODE = 50
MAX_CLAUSE_CHARS = 2000


def _clean_clauses(value: list[str] | None) -> list[str] | None:
    """Strip + drop blank clauses; reject oversized clause lists."""
    if value is None:
        return None
    cleaned = [c.strip() for c in value if isinstance(c, str) and c.strip()]
    if len(cleaned) > MAX_CLAUSES_PER_NODE:
        raise ValueError(
            f"at most {MAX_CLAUSES_PER_NODE} clauses per node")
    for clause in cleaned:
        if len(clause) > MAX_CLAUSE_CHARS:
            raise ValueError(
                f"each clause is at most {MAX_CLAUSE_CHARS} characters")
    return cleaned


class ProposePlanRequest(BaseModel):
    """Optional parameters for a plan proposal (spec 6 inputs).

    The brief revision is taken from the project's active brief; the
    caller may add/override requested deliverables, category, and
    format preferences. The proposal is deterministic (rule algorithm
    in app/domain/rules.py), not an AI provider call.
    """

    category: str | None = None
    format_preferences: list[str] = []
    requested_deliverables: list[str] | None = None
    title: str | None = None


class NodeCreate(BaseModel):
    node_id: str = Field(min_length=1, max_length=50)
    document_id: str = Field(min_length=1, max_length=50)
    path: str = Field(min_length=1, max_length=500)
    title: str = Field(min_length=1, max_length=255)
    node_type: DocumentNodeType = DocumentNodeType.OTHER
    purpose: str = ""
    intended_reader: str = ""
    format: str = "markdown"
    required: bool = True
    required_sections: list[str] = []
    # R2.6: exact clauses the generated output must contain verbatim
    # (VAL-REQUIRED-TEXT) and must not contain (VAL-FORBIDDEN-TEXT).
    required_clauses: list[str] = []
    forbidden_clauses: list[str] = []
    optional_sections: list[str] = []
    inputs: list[str] = []
    source_requirements: list[str] = []
    approval_required: bool = True
    acceptance_criteria: list[str] = []
    rationale: str | None = None
    inferred: bool = False
    parent_node_id: str | None = None
    sort_order: int = 0

    @field_validator("required_clauses", "forbidden_clauses", mode="after")
    @classmethod
    def _clean_clause_lists(cls, value: list[str] | None) -> list[str] | None:
        return _clean_clauses(value)


class NodeUpdate(BaseModel):
    """All fields optional; only provided fields change. Moving a node
    is done by setting parent_node_id / sort_order here (or via the
    dedicated move endpoint)."""

    document_id: str | None = None
    path: str | None = None
    title: str | None = None
    node_type: DocumentNodeType | None = None
    purpose: str | None = None
    intended_reader: str | None = None
    format: str | None = None
    required: bool | None = None
    required_sections: list[str] | None = None
    required_clauses: list[str] | None = None
    forbidden_clauses: list[str] | None = None
    optional_sections: list[str] | None = None
    inputs: list[str] | None = None
    source_requirements: list[str] | None = None
    approval_required: bool | None = None
    acceptance_criteria: list[str] | None = None
    rationale: str | None = None
    inferred: bool | None = None
    parent_node_id: str | None = None
    sort_order: int | None = None

    @field_validator("required_clauses", "forbidden_clauses", mode="after")
    @classmethod
    def _clean_clause_lists(cls, value: list[str] | None) -> list[str] | None:
        return _clean_clauses(value)


class NodeMove(BaseModel):
    parent_node_id: str | None = None
    sort_order: int | None = None


class DependencyCreate(BaseModel):
    source_node_id: str = Field(min_length=1, max_length=50)
    target_node_id: str = Field(min_length=1, max_length=50)
    direction: DependencyDirection = DependencyDirection.DEPENDS_ON
    type: DependencyType = DependencyType.REQUIRES
    mandatory: bool = True
    reason: str = ""
    status: DependencyStatus = DependencyStatus.ACTIVE


class PlanUpdate(BaseModel):
    title: str | None = None
    category: str | None = None
    rationale: str | None = None


class NodeResponse(BaseModel):
    id: uuid.UUID
    plan_id: uuid.UUID
    node_id: str
    document_id: str
    path: str
    title: str
    node_type: DocumentNodeType
    purpose: str
    intended_reader: str
    format: str
    required: bool
    required_sections: list[str]
    optional_sections: list[str]
    inputs: list[str]
    source_requirements: list[str]
    approval_required: bool
    acceptance_criteria: list[str]
    rationale: str | None
    inferred: bool
    parent_node_id: str | None
    sort_order: int
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class DependencyResponse(BaseModel):
    id: uuid.UUID
    plan_id: uuid.UUID
    source_node_id: str
    target_node_id: str
    direction: DependencyDirection
    type: DependencyType
    mandatory: bool
    reason: str
    status: DependencyStatus
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class PlanFindingResponse(BaseModel):
    rule_id: str
    severity: str
    status: str
    level: str
    target: str | None
    message: str
    evidence: str
    expected: str
    recommended_action: str


class PlanValidationResponse(BaseModel):
    plan_id: uuid.UUID
    version: int
    ruleset_version: str
    valid: bool
    findings: list[PlanFindingResponse]
    error_count: int
    warning_count: int
    # ID of the persisted validation run, when this summary came from
    # a stored run (POST /validate, approval). None for a purely
    # live-computed summary (plan responses, MCP get_plan).
    run_id: uuid.UUID | None = None


class PlanValidationFindingResponse(BaseModel):
    id: uuid.UUID
    run_id: uuid.UUID
    project_id: uuid.UUID
    plan_id: uuid.UUID
    plan_version: int
    target: str | None
    rule_id: str
    severity: str
    status: str
    level: str
    message: str
    evidence: dict
    expected: str
    recommended_action: str
    created_at: datetime

    model_config = {"from_attributes": True}


class PlanValidationRunResponse(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    plan_id: uuid.UUID
    plan_version: int
    ruleset_version: str
    status: str
    summary: dict
    evidence: dict
    created_by_id: uuid.UUID
    created_at: datetime
    finding_count: int = 0
    findings: list[PlanValidationFindingResponse] | None = None

    model_config = {"from_attributes": True}


class PlanSummary(BaseModel):
    node_count: int
    required_count: int
    optional_count: int
    dependency_count: int
    mandatory_dependency_count: int
    approved: bool


class PlanResponse(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    brief_revision_id: uuid.UUID | None
    version: int
    status: PlanStatus
    title: str
    category: str | None
    rationale: str | None
    requested_deliverables: list[str]
    parameters: dict
    supersedes_id: uuid.UUID | None
    created_by_id: uuid.UUID
    approved_by_id: uuid.UUID | None
    approved_at: datetime | None
    created_at: datetime
    updated_at: datetime
    nodes: list[NodeResponse] = []
    dependencies: list[DependencyResponse] = []
    summary: PlanSummary | None = None
    validation: PlanValidationResponse | None = None

    model_config = {"from_attributes": True}


class PlanChangeLogResponse(BaseModel):
    id: uuid.UUID
    plan_id: uuid.UUID
    actor_id: uuid.UUID | None
    action: str
    detail: dict
    created_at: datetime

    model_config = {"from_attributes": True}


class ImpactReportResponse(BaseModel):
    plan_id: uuid.UUID
    version: int
    compared_to_plan_id: uuid.UUID | None
    compared_to_version: int | None
    added_nodes: list[str]
    removed_nodes: list[str]
    changed_nodes: list[str]
    affected_dependent_nodes: list[str]
    added_dependencies: list[str]
    removed_dependencies: list[str]
