"""Provider drafting feedback (M7, roadmap Track A / R2.4).

The provider semantic review becomes a drafting input: findings from
``run_validation(semantic_mode="provider")`` feed the next revision's
instruction automatically.

Advisory only — the findings keep their ``NOT_VERIFIED`` status, the
tool never approves, never waives, and the new revision is always
DRAFT. The findings a revision was written against are recorded in
its ``provenance["provider_feedback"]`` (the acceptance check: a
provider finding appears in the next revision's provenance).

Flow: run provider validation on the current revision -> take the
``E-PROVIDER-*`` findings -> build the revision instruction from
them -> ``generate_single(mode=REVISE)`` -> record the findings
consumed. When the review finds nothing, no revision is created and
the outcome says so. When no provider is configured the validation
raises ``provider_not_configured`` — a caller error, not a silent
skip (same honesty rule as M4's provider path).
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domain.enums import GenerationEngine, GenerationMode
from app.domain.errors import ConflictError, ValidationError
from app.models.document import Document
from app.models.plan import DocumentNode, DocumentPlan
from app.models.user import User
from app.models.validation import ValidationFinding
from app.services import generation_service, validation_service


def _feedback_instruction(findings: list[ValidationFinding]) -> str:
    lines = [
        "Provider semantic review (advisory) flagged these findings on "
        "the current revision. Revise the document to address each one, "
        "changing nothing else:",
    ]
    for f in findings:
        lines.append(
            f"- [{f.rule_id}] {f.message} "
            f"(suggested action: {f.recommended_action or 'revise'})")
    return "\n".join(lines)


def _finding_summary(finding: ValidationFinding) -> dict:
    return {
        "rule_id": finding.rule_id,
        "layer": finding.layer,
        "severity": (finding.severity.value
                     if hasattr(finding.severity, "value") else str(finding.severity)),
        "status": (finding.status.value
                   if hasattr(finding.status, "value") else str(finding.status)),
        "message": finding.message,
        "section": finding.section,
        "evidence": finding.evidence or {},
    }


def revise_with_provider_feedback(
    db: Session, *, document: Document, actor: User,
    engine: str = "template", provider_name: str | None = None,
    style: dict | None = None,
) -> dict:
    """Run a provider semantic review on the document's current
    revision and revise it against the review's findings. Returns an
    outcome dict: ``feedback_applied`` is False (and no revision is
    created) when the review returns no provider findings."""
    try:
        engine_enum = GenerationEngine(engine)
    except ValueError:
        raise ValidationError(
            f"engine must be 'template' or 'provider', got {engine!r}") from None
    if document.current_revision_id is None:
        raise ConflictError("document has no revision to validate")
    # The review runs on the current revision; its run + findings are
    # persisted before any generation, so they survive even if the
    # revision that follows fails.
    run = validation_service.run_validation(
        db, document=document, actor=actor, semantic_mode="provider")
    findings = db.execute(
        select(ValidationFinding).where(
            ValidationFinding.run_id == run.id,
            ValidationFinding.rule_id.like("E-PROVIDER-%"),
        ).order_by(ValidationFinding.created_at)
    ).scalars().all()
    db.commit()
    summaries = [_finding_summary(f) for f in findings]
    if not findings:
        return {
            "feedback_applied": False,
            "document_id": str(document.id),
            "validation_run_id": str(run.id),
            "findings": [],
            "reason": "provider semantic review returned no findings; "
                      "no revision was created",
        }
    plan = db.get(DocumentPlan, document.plan_id) if document.plan_id else None
    if plan is None:
        raise ConflictError(
            "cannot revise with provider feedback without the document's plan")
    node = db.execute(
        select(DocumentNode).where(
            DocumentNode.plan_id == plan.id,
            DocumentNode.node_id == document.node_id,
        )
    ).scalar_one_or_none()
    if node is None:
        raise ConflictError(
            f"node '{document.node_id}' not found in plan v{plan.version}")
    job, revision, error = generation_service.generate_single(
        db, project=plan.project, plan=plan, node=node, actor=actor,
        mode=GenerationMode.REVISE, engine=engine_enum,
        provider_name=provider_name,
        instruction=_feedback_instruction(findings),
        target_revision_id=document.current_revision_id,
        style=style, provider_feedback=summaries,
        # P3: the caller needs the revision in this call, so this
        # never takes the async-first path — the timeout guard still
        # applies, and a backgrounded generation is reported (below)
        # instead of blocking the call.
        run_async=False,
    )
    if error is not None:
        # A generation failure is a caller error, not a silent
        # no-feedback outcome (same rule as M4's provider path).
        raise error
    if revision is None:
        # P3: the revision exceeded the synchronous timeout — the job
        # keeps running in-process. Report it honestly (no revision
        # was created yet) so the caller polls get_job and calls this
        # tool again afterwards.
        return {
            "feedback_applied": False,
            "document_id": str(document.id),
            "validation_run_id": str(run.id),
            "findings": summaries,
            "engine": engine_enum.value,
            "job_id": str(job.id),
            "background": True,
            "reason": "revision exceeded the synchronous timeout; "
                      f"job {job.id} is still running — poll get_job, "
                      "then call revise_with_provider_feedback again",
        }
    return {
        "feedback_applied": True,
        "document_id": str(document.id),
        "revision_id": str(revision.id),
        "revision_version": revision.version,
        "validation_run_id": str(run.id),
        "findings": summaries,
        "engine": engine_enum.value,
        "job_id": str(job.id),
    }
