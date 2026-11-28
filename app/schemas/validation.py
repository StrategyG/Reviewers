"""Pydantic schemas — validation runs, findings, readiness (Fase 4,
spec sections 5, 9, 13)."""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, Field

from app.domain.enums import ValidationSeverity, ValidationStatus


class ValidateRequest(BaseModel):
    revision_id: uuid.UUID | None = None
    # "advisory" = labelled heuristic review (default); "provider" =
    # provider-backed semantic review (503 when no provider configured).
    semantic_mode: str = "advisory"


class ValidationFindingResponse(BaseModel):
    id: uuid.UUID
    run_id: uuid.UUID
    project_id: uuid.UUID
    document_id: uuid.UUID
    target_revision_id: uuid.UUID
    section: str | None
    locator: str | None
    layer: str
    rule_id: str
    ruleset_version: str
    severity: ValidationSeverity
    status: ValidationStatus
    level: str
    advisory: bool
    message: str
    evidence: dict
    expected: str
    explanation: str
    recommended_action: str
    disposition: dict | None
    waived_by_waiver_id: uuid.UUID | None
    created_at: datetime

    model_config = {"from_attributes": True}


class ValidationRunResponse(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    document_id: uuid.UUID
    target_revision_id: uuid.UUID
    target_revision_version: int
    ruleset_version: str
    semantic_mode: str
    status: ValidationStatus
    summary: dict
    evidence: dict
    limitations: list
    created_by_id: uuid.UUID
    created_at: datetime
    findings: list[ValidationFindingResponse] | None = None

    model_config = {"from_attributes": True}


class ReadinessBlocker(BaseModel):
    type: str
    severity: str
    document_id: str | None
    node_id: str | None
    message: str
    finding_id: str | None = None
    rule_id: str | None = None
    run_id: str | None = None


class ProjectReadinessResponse(BaseModel):
    ready: bool
    blockers: list[ReadinessBlocker]
    documents: list[dict] = Field(default_factory=list)
    plan_id: str | None = None
    plan_version: int | None = None


class DocumentReadinessResponse(BaseModel):
    ready: bool
    blockers: list[ReadinessBlocker]
    document_id: str
