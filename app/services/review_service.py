"""ReviewApprovalService (spec sections 9, 10; decisions D23, D24).

- Reviewer assignment: OWNER/ADMIN (or EDITOR submitting) assigns a
  reviewer to ONE exact document revision via submit-review. Only the
  assigned reviewer or OWNER/ADMIN may decide that review.
- Decision approve -> an Approval bound to the exact revision, and
  the document + revision become APPROVED. Decision request-changes
  -> the document becomes REVISION_REQUIRED. Decision comment ->
  no state change. A decided review cannot be decided again (409).
- An Approval is valid only while its revision is still the
  document's current revision: a later revision is unapproved until
  a human approves it (spec 10, scenario 16). Generation never
  creates approvals.
- Waivers (OWNER/ADMIN only) record approver, reason, scope, and
  timestamp. A waiver covers a finding only inside its scope
  (FINDING = one finding, RULE = one rule optionally on one
  document, DOCUMENT = all findings on one document) — D23.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domain.enums import (
    AuditEventType,
    DocumentStatus,
    ReviewDecision,
    ReviewStatus,
    Role,
    WaiverScopeType,
)
from app.domain.errors import ConflictError, ForbiddenError, NotFoundError, ValidationError
from app.models.document import Document, DocumentRevision
from app.models.project import ProjectMember
from app.models.review import Approval, Review, Waiver
from app.models.user import User
from app.models.validation import ValidationFinding
from app.services import audit_service


def _audit(db, *, event_type, actor, project_id, entity_type, entity_id, detail):
    audit_service.record_event(
        db, event_type=event_type, user_id=actor.id, project_id=project_id,
        entity_type=entity_type, entity_id=str(entity_id), detail=detail,
    )


def waiver_covers_finding(waiver: Waiver, finding: ValidationFinding) -> bool:
    """True iff the waiver's scope covers this finding (D23).

    m4 (PR #1): a revision-bound waiver only covers findings on that
    exact revision — a waiver granted against v1 never waives the
    same finding on v2. An unbound waiver (``target_revision_id`` is
    None, e.g. legacy waivers) keeps the old scope-only behaviour."""
    if waiver.target_revision_id is not None and (
        finding.target_revision_id != waiver.target_revision_id
    ):
        return False
    if waiver.scope_type == WaiverScopeType.FINDING:
        return waiver.scope_finding_id == finding.id
    if waiver.scope_type == WaiverScopeType.RULE:
        if waiver.scope_rule_id != finding.rule_id:
            return False
        return waiver.scope_document_id is None or waiver.scope_document_id == finding.document_id
    if waiver.scope_type == WaiverScopeType.DOCUMENT:
        return waiver.scope_document_id == finding.document_id
    return False


def waivers_covering(db: Session, *, project_id: uuid.UUID, finding: ValidationFinding) -> list[Waiver]:
    waivers = db.execute(
        select(Waiver).where(Waiver.project_id == project_id)
    ).scalars().all()
    return [w for w in waivers if waiver_covers_finding(w, finding)]


def is_finding_waived(db: Session, *, finding: ValidationFinding) -> Waiver | None:
    covering = waivers_covering(db, project_id=finding.project_id, finding=finding)
    return covering[0] if covering else None


def get_valid_approval_for_revision(
    db: Session, *, document: Document, revision_id: uuid.UUID
) -> Approval | None:
    """The valid approval for a revision: an Approval bound to that
    exact revision, which is still the document's current revision."""
    if document.current_revision_id != revision_id:
        return None
    approval = db.execute(
        select(Approval)
        .where(Approval.document_id == document.id, Approval.revision_id == revision_id)
        .order_by(Approval.created_at.desc())
    ).scalars().first()
    return approval


def get_latest_approval(db: Session, *, document_id: uuid.UUID) -> Approval | None:
    return db.execute(
        select(Approval)
        .where(Approval.document_id == document_id)
        .order_by(Approval.created_at.desc())
    ).scalars().first()


# --- Reviews ---------------------------------------------------------------

def submit_review(
    db: Session, *, document: Document, actor: User, reviewer_id: uuid.UUID,
    revision_id: uuid.UUID | None = None, comment: str | None = None,
) -> Review:
    """Create a review request on one exact revision and assign the
    reviewer. The document moves to IN_REVIEW."""
    revision = None
    if revision_id is not None:
        revision = db.get(DocumentRevision, revision_id)
        if revision is None or revision.document_id != document.id:
            raise NotFoundError(f"document revision '{revision_id}' not found for this document")
    else:
        if document.current_revision_id is None:
            raise ConflictError("document has no revision to review")
        revision = db.get(DocumentRevision, document.current_revision_id)
    reviewer_member = db.execute(
        select(ProjectMember).where(
            ProjectMember.project_id == document.project_id,
            ProjectMember.user_id == reviewer_id,
        )
    ).scalar_one_or_none()
    if reviewer_member is None:
        raise NotFoundError("reviewer is not a member of this project")
    if reviewer_member.role not in (Role.REVIEWER, Role.OWNER, Role.ADMIN):
        raise ValidationError(
            f"member role {reviewer_member.role.value} cannot be assigned as a reviewer; "
            "assign a REVIEWER (or OWNER/ADMIN)"
        )
    existing = db.execute(
        select(Review).where(
            Review.document_id == document.id, Review.revision_id == revision.id,
            Review.status == ReviewStatus.PENDING,
        )
    ).scalars().first()
    if existing is not None:
        raise ConflictError(
            f"revision v{revision.version} already has a pending review "
            f"(review {existing.id}); decide it before submitting another"
        )
    review = Review(
        project_id=document.project_id, document_id=document.id,
        revision_id=revision.id, revision_version=revision.version,
        reviewer_id=reviewer_id, assigned_by_id=actor.id,
        status=ReviewStatus.PENDING, comment=comment,
    )
    db.add(review)
    db.flush()
    document.status = DocumentStatus.IN_REVIEW
    _audit(db, event_type=AuditEventType.REVIEW_SUBMITTED, actor=actor,
           project_id=document.project_id, entity_type="review", entity_id=review.id,
           detail={"document_id": str(document.id), "revision_id": str(revision.id),
                   "revision_version": revision.version, "reviewer_id": str(reviewer_id)})
    return review


def decide_review(
    db: Session, *, review: Review, actor: User,
    decision: ReviewDecision, comment: str | None = None,
) -> tuple[Review, Approval | None]:
    """Record a review decision. Only the assigned reviewer or
    OWNER/ADMIN may decide (checked by the caller via
    ``can_decide_review``; enforced here too)."""
    if review.status != ReviewStatus.PENDING:
        raise ConflictError(f"review {review.id} is already decided ({review.decision})")
    member = db.execute(
        select(ProjectMember).where(
            ProjectMember.project_id == review.project_id,
            ProjectMember.user_id == actor.id,
        )
    ).scalar_one_or_none()
    if member is None:
        raise NotFoundError("review not found")
    if actor.id != review.reviewer_id and member.role not in (Role.OWNER, Role.ADMIN):
        raise ForbiddenError(
            "only the assigned reviewer or an OWNER/ADMIN may decide this review"
        )
    document = db.get(Document, review.document_id)
    revision = db.get(DocumentRevision, review.revision_id)
    approval: Approval | None = None
    now = datetime.now(timezone.utc)
    # m5 (PR #1): the stale-revision check runs BEFORE any mutation,
    # so a rejected decision leaves the review untouched (previously
    # the review was marked DECIDED first and only then rejected).
    # m3 (PR #1): self-approval is rejected, except by a project
    # OWNER — and an OWNER approving their own revision is recorded
    # explicitly as an override in the audit detail (see below).
    self_approval_override = False
    if decision == ReviewDecision.APPROVE:
        if document is None or revision is None:
            raise NotFoundError("reviewed document or revision no longer exists")
        if document.current_revision_id != revision.id:
            raise ConflictError(
                f"revision v{revision.version} is no longer the document's current "
                "revision; approve the current revision instead"
            )
        if revision.created_by_id == actor.id:
            if member.role != Role.OWNER:
                raise ForbiddenError(
                    "you cannot approve your own revision; ask another "
                    "reviewer or a project OWNER to approve it"
                )
            self_approval_override = True
    review.status = ReviewStatus.DECIDED
    review.decision = decision
    review.decided_by_id = actor.id
    review.decided_at = now
    if comment is not None:
        review.comment = comment
    if decision == ReviewDecision.APPROVE:
        approval = Approval(
            project_id=review.project_id, target_type="document_revision",
            document_id=document.id, revision_id=revision.id,
            revision_version=revision.version, approver_id=actor.id,
            review_id=review.id, comment=comment,
        )
        db.add(approval)
        db.flush()
        revision.status = DocumentStatus.APPROVED
        document.status = DocumentStatus.APPROVED
        _audit(db, event_type=AuditEventType.APPROVAL_GRANTED, actor=actor,
               project_id=review.project_id, entity_type="approval", entity_id=approval.id,
               detail={"document_id": str(document.id), "revision_id": str(revision.id),
                       "revision_version": revision.version, "review_id": str(review.id),
                       **({"self_approval_override": True,
                           "note": "approver is a project OWNER approving their own revision"}
                          if self_approval_override else {})})
    elif decision == ReviewDecision.REQUEST_CHANGES:
        if document is not None:
            document.status = DocumentStatus.REVISION_REQUIRED
        if revision is not None:
            revision.status = DocumentStatus.REVISION_REQUIRED
    _audit(db, event_type=AuditEventType.REVIEW_DECISION, actor=actor,
           project_id=review.project_id, entity_type="review", entity_id=review.id,
           detail={"document_id": str(review.document_id), "revision_id": str(review.revision_id),
                   "decision": decision.value, "decided_by": str(actor.id),
                   **({"self_approval_override": True} if self_approval_override else {})})
    return review, approval


def can_decide_review(db: Session, *, review: Review, actor: User) -> bool:
    """True iff the actor is the assigned reviewer or OWNER/ADMIN of
    the review's project."""
    if actor.id == review.reviewer_id:
        return True
    member = db.execute(
        select(ProjectMember).where(
            ProjectMember.project_id == review.project_id,
            ProjectMember.user_id == actor.id,
        )
    ).scalar_one_or_none()
    return member is not None and member.role in (Role.OWNER, Role.ADMIN)


# --- Waivers ---------------------------------------------------------------

def create_waiver(
    db: Session, *, project_id: uuid.UUID, actor: User,
    scope_type: WaiverScopeType, reason: str,
    scope_finding_id: uuid.UUID | None = None,
    scope_rule_id: str | None = None,
    scope_document_id: uuid.UUID | None = None,
    target_revision_id: uuid.UUID | None = None,
) -> Waiver:
    """Create a waiver. OWNER/ADMIN only (enforced by the route).
    The reason is mandatory; the scope must identify exactly what
    the waiver covers. ``target_revision_id`` (m4, PR #1) optionally
    binds the waiver to one exact revision: only findings on that
    revision are waived."""
    if not (reason or "").strip():
        raise ValidationError("a waiver requires a reason")
    if target_revision_id is not None:
        revision = db.get(DocumentRevision, target_revision_id)
        if revision is None:
            raise NotFoundError("waiver target revision not found")
        revision_doc = db.get(Document, revision.document_id)
        if revision_doc is None or revision_doc.project_id != project_id:
            raise NotFoundError("waiver target revision not found in this project")
    if scope_type == WaiverScopeType.FINDING:
        if scope_finding_id is None:
            raise ValidationError("a FINDING waiver requires scope_finding_id")
        finding = db.get(ValidationFinding, scope_finding_id)
        if finding is None or finding.project_id != project_id:
            raise NotFoundError("waived finding not found in this project")
    elif scope_type == WaiverScopeType.RULE:
        if not scope_rule_id:
            raise ValidationError("a RULE waiver requires scope_rule_id")
        if scope_document_id is not None:
            doc = db.get(Document, scope_document_id)
            if doc is None or doc.project_id != project_id:
                raise NotFoundError("waived document not found in this project")
    elif scope_type == WaiverScopeType.DOCUMENT:
        if scope_document_id is None:
            raise ValidationError("a DOCUMENT waiver requires scope_document_id")
        doc = db.get(Document, scope_document_id)
        if doc is None or doc.project_id != project_id:
            raise NotFoundError("waived document not found in this project")
    scope = {
        "type": scope_type.value,
        "finding_id": str(scope_finding_id) if scope_finding_id else None,
        "rule_id": scope_rule_id,
        "document_id": str(scope_document_id) if scope_document_id else None,
        "target_revision_id": str(target_revision_id) if target_revision_id else None,
    }
    waiver = Waiver(
        project_id=project_id, scope_type=scope_type,
        scope_finding_id=scope_finding_id, scope_rule_id=scope_rule_id,
        scope_document_id=scope_document_id, scope=scope,
        target_revision_id=target_revision_id,
        reason=reason.strip(), approver_id=actor.id,
    )
    db.add(waiver)
    db.flush()
    # Findings already recorded that this waiver now covers are marked
    # so validation reports show the waiver without a rerun.
    findings = db.execute(
        select(ValidationFinding).where(ValidationFinding.project_id == project_id)
    ).scalars().all()
    for finding in findings:
        if waiver_covers_finding(waiver, finding):
            finding.waived_by_waiver_id = waiver.id
            if finding.disposition is None:
                finding.disposition = {
                    "status": "waived", "by": str(actor.id),
                    "at": datetime.now(timezone.utc).isoformat(),
                    "note": reason.strip(),
                }
    _audit(db, event_type=AuditEventType.WAIVER_CREATED, actor=actor,
           project_id=project_id, entity_type="waiver", entity_id=waiver.id,
           detail={"scope": scope, "reason": reason.strip()})
    return waiver
