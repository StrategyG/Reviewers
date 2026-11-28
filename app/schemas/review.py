"""Pydantic schemas — reviews, approvals, waivers (Fase 4, spec
sections 5, 10, 13)."""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel

from app.domain.enums import ReviewDecision, ReviewStatus, WaiverScopeType


class SubmitReviewRequest(BaseModel):
    reviewer_id: uuid.UUID
    revision_id: uuid.UUID | None = None
    comment: str | None = None


class ReviewDecisionRequest(BaseModel):
    decision: ReviewDecision
    comment: str | None = None


class ReviewResponse(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    document_id: uuid.UUID
    revision_id: uuid.UUID
    revision_version: int
    reviewer_id: uuid.UUID
    assigned_by_id: uuid.UUID
    status: ReviewStatus
    decision: ReviewDecision | None
    comment: str | None
    decided_by_id: uuid.UUID | None
    decided_at: datetime | None
    created_at: datetime

    model_config = {"from_attributes": True}


class ApprovalResponse(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    target_type: str
    document_id: uuid.UUID | None
    revision_id: uuid.UUID | None
    revision_version: int | None
    plan_id: uuid.UUID | None
    plan_version: int | None
    approver_id: uuid.UUID
    review_id: uuid.UUID | None
    comment: str | None
    created_at: datetime
    # Valid only while the approved revision is still the document's
    # current revision (computed by the service at read time).
    is_current: bool = False

    model_config = {"from_attributes": True}


class WaiverCreateRequest(BaseModel):
    scope_type: WaiverScopeType
    reason: str
    scope_finding_id: uuid.UUID | None = None
    scope_rule_id: str | None = None
    scope_document_id: uuid.UUID | None = None
    # m4 (PR #1): bind the waiver to one exact revision; when set,
    # only findings on that revision are waived.
    target_revision_id: uuid.UUID | None = None


class WaiverResponse(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    scope_type: WaiverScopeType
    scope_finding_id: uuid.UUID | None
    scope_rule_id: str | None
    scope_document_id: uuid.UUID | None
    target_revision_id: uuid.UUID | None = None
    scope: dict
    reason: str
    approver_id: uuid.UUID
    created_at: datetime

    model_config = {"from_attributes": True}


class RevisionDiffResponse(BaseModel):
    document_id: str
    from_version: int
    to_version: int
    from_revision_id: str
    to_revision_id: str
    lines_added: int
    lines_removed: int
    sections_changed: int
    sections: list[dict]
    material_summary: str
    unified_diff: list[str]
