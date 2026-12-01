"""Prompt engine (R2.6): prompt-variant ledger + QC feedback loop.

Two responsibilities, both explicit:

- **Variant ledger** — every deterministic rendering is recorded
  once (see ``prompt_render`` for the rendering itself) and its
  life is tracked: which variant was used for a generation, what
  the external QC verdicts on it were, and how many tokens it
  spent. Currency cost stays NULL until the R3.3 pricing table
  exists — a NULL cost is reported as "not priced", never zero.
- **QC feedback loop** — one call is one loop iteration. An
  external QC verdict (from a file/frame — the caller must name
  the evidence, ``evidence_ref``; the engine never invents a
  verdict) that FAILS opens (or refreshes) an R2.5 revision task
  for the node, renders a revised prompt variant carrying the
  findings as feedback, and — when asked — regenerates from it.
  Retakes are bounded (``MAX_PROMPT_QC_RETAKES``); exhaustion
  escalates to a human (``NEEDS_HUMAN_REVISION``) with the task
  left OPEN. A PASS verdict resolves an open QC task for the node.
  The loop never approves, waives, or releases anything: every
  revision it creates is DRAFT, and approval still binds to an
  exact revision by a human.

The loop does not regenerate silently: regeneration is either an
explicit ``regenerate=True`` step (via ``generate_single`` with the
revised prompt, ``run_async=False`` so the caller learns the
outcome — a provider repair that exceeds the synchronous timeout
is reported BACKGROUNDED with the job id, like
``run_self_validation``) or a returned ``REVISED_PROMPT_READY``
next action the caller (driver / human) executes.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domain.enums import (
    AuditEventType,
    GenerationEngine,
    GenerationMode,
)
from app.domain.errors import ConflictError, NotFoundError, ValidationError
from app.infra.db.session import SessionLocal
from app.models.document import Document, DocumentRevision
from app.models.job import GenerationJob
from app.models.plan import DocumentNode, DocumentPlan
from app.models.project import Project
from app.models.prompt_variant import PromptVariant
from app.models.user import User
from app.services import audit_service, generation_service, prompt_render, revision_tasks
from app.services.revision_tasks import ERROR_CODE_QC

logger = logging.getLogger(__name__)

# Roadmap hard bound (mirrors MAX_SELF_VALIDATION_ITERATIONS = 3):
# never more than 3 QC retakes on one variant chain.
MAX_PROMPT_QC_RETAKES = 3
MAX_QC_FINDINGS = 20
MAX_QC_HISTORY = 20
MAX_EVIDENCE_REF_CHARS = 2000
MAX_FINDING_MESSAGE_CHARS = 2000

RESOLUTION_QC_PASS = "auto_resolved_on_qc_pass"


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def variant_to_dict(variant: PromptVariant, *, include_text: bool = False) -> dict:
    """Public shape of a variant. ``cost_usd`` is None while the
    variant is unpriced (no R3.3 pricing table yet) — ``cost_basis``
    says so plainly instead of letting a reader mistake it for 0."""
    data = {
        "id": str(variant.id),
        "project_id": str(variant.project_id),
        "plan_id": str(variant.plan_id) if variant.plan_id else None,
        "node_id": variant.node_id,
        "document_id": variant.document_id,
        "variant_key": variant.variant_key,
        "renderer_version": variant.renderer_version,
        "prompt_sha256": variant.prompt_sha256,
        "parent_variant_key": variant.parent_variant_key,
        "attempt": variant.attempt,
        "required_clauses": list(variant.required_clauses or []),
        "forbidden_clauses": list(variant.forbidden_clauses or []),
        "character_tags": list(variant.character_tags or []),
        "media_refs": list(variant.media_refs or []),
        "qc_feedback": list(variant.qc_feedback or []),
        "uses": variant.uses,
        "tokens_total": variant.tokens_total,
        "cost_usd": (float(variant.cost_amount_usd)
                     if variant.cost_amount_usd is not None else None),
        "cost_currency": variant.cost_currency,
        "cost_basis": ("priced" if variant.cost_amount_usd is not None
                       else "not_priced"),
        "qc_passed": variant.qc_passed,
        "qc_failed": variant.qc_failed,
        "last_qc_verdict": variant.last_qc_verdict,
        "last_qc_at": (variant.last_qc_at.isoformat()
                       if variant.last_qc_at else None),
        "qc_history": list(variant.qc_history or []),
        "created_at": variant.created_at.isoformat() if variant.created_at else None,
        "updated_at": variant.updated_at.isoformat() if variant.updated_at else None,
    }
    if include_text:
        data["prompt_text"] = variant.prompt_text
    return data


def get_variant(db: Session, *, project_id: uuid.UUID, variant_key: str) -> PromptVariant:
    variant = db.execute(
        select(PromptVariant).where(
            PromptVariant.project_id == project_id,
            PromptVariant.variant_key == variant_key,
        )
    ).scalars().first()
    if variant is None:
        raise NotFoundError(f"prompt variant '{variant_key}' not found")
    return variant


def list_variants(
    db: Session, *, project_id: uuid.UUID,
    node_id: str | None = None, document_id: str | None = None,
) -> list[PromptVariant]:
    stmt = (select(PromptVariant)
            .where(PromptVariant.project_id == project_id)
            .order_by(PromptVariant.created_at.desc()))
    if node_id is not None:
        stmt = stmt.where(PromptVariant.node_id == node_id)
    if document_id is not None:
        stmt = stmt.where(PromptVariant.document_id == document_id)
    return list(db.execute(stmt).scalars().all())


def get_or_create_variant(
    db: Session, *, project: Project, plan: DocumentPlan | None,
    node: DocumentNode, inputs: dict, prompt_text: str,
    parent_variant_key: str | None = None, attempt: int = 1,
) -> PromptVariant:
    """Resolve a rendering to its variant row (or create it). The
    same canonical inputs always resolve to the same row: a
    re-render never duplicates a variant."""
    variant_key = prompt_render.variant_key_for(inputs)
    existing = db.execute(
        select(PromptVariant).where(
            PromptVariant.project_id == project.id,
            PromptVariant.variant_key == variant_key,
        )
    ).scalars().first()
    if existing is not None:
        return existing
    variant = PromptVariant(
        project_id=project.id, plan_id=plan.id if plan is not None else None,
        node_id=node.node_id, document_id=node.document_id,
        variant_key=variant_key, renderer_version=prompt_render.RENDERER_VERSION,
        prompt_sha256=prompt_render.prompt_sha256(prompt_text),
        prompt_text=prompt_text,
        parent_variant_key=parent_variant_key, attempt=attempt,
        required_clauses=list(inputs.get("required_clauses") or []),
        forbidden_clauses=list(inputs.get("forbidden_clauses") or []),
        character_tags=list(inputs.get("character_tags") or []),
        media_refs=list(inputs.get("media_refs") or []),
        qc_feedback=list(inputs.get("qc_feedback") or []),
    )
    db.add(variant)
    db.flush()
    return variant


def record_variant_use(
    *, project_id: uuid.UUID, variant_key: str,
    job_id: uuid.UUID | None, usage: dict | None,
) -> bool:
    """Attribute one provider call to its variant: +1 use, +tokens
    from the call's usage. Own transaction, never raises (the tokens
    were spent even if the generation that used them later fails —
    same contract as ``provider_usage.record_provider_usage``)."""
    usage = usage or {}

    def _tokens(key: str) -> int:
        value = usage.get(key)
        return int(value) if isinstance(value, (int, float)) and value else 0

    total = _tokens("total_tokens") or (_tokens("prompt_tokens") + _tokens("completion_tokens"))
    db = SessionLocal()
    try:
        variant = db.execute(
            select(PromptVariant).where(
                PromptVariant.project_id == project_id,
                PromptVariant.variant_key == variant_key,
            )
        ).scalars().first()
        if variant is None:
            return False
        variant.uses += 1
        variant.tokens_total += total
        db.commit()
        return True
    except Exception:
        logger.warning(
            "prompt variant use not recorded for variant %s", variant_key,
            exc_info=True,
        )
        db.rollback()
        return False
    finally:
        db.close()


def _render_inputs_for(
    *, document: Document, node: DocumentNode,
    context: dict, mode: str, instruction: str | None,
    character_tags: list | None, media_refs: list | None,
    qc_feedback: list | None, glossary_terms: list | None = None,
) -> tuple[dict, str]:
    """Canonical inputs + rendered text for one document, from its
    resolved generation context (template pin, glossary, brief,
    sources, upstream all come from the context / caller)."""
    tpl = context.get("template") or {}
    sch = context.get("schema") or {}
    inputs = prompt_render.canonical_inputs(
        document_id=node.document_id, node_id=node.node_id,
        template_id=tpl.get("template_id"),
        template_version=tpl.get("template_version"),
        schema_id=sch.get("schema_id"),
        schema_version=sch.get("schema_version"),
        required_clauses=node.required_clauses,
        forbidden_clauses=node.forbidden_clauses,
        required_sections=node.required_sections,
        acceptance_criteria=node.acceptance_criteria,
        instruction=instruction, style=context.get("style"),
        character_tags=character_tags, media_refs=media_refs,
        qc_feedback=qc_feedback, mode=mode,
        glossary_terms=glossary_terms,
    )
    text = prompt_render.render_prompt_text(
        node=context["node"], template=tpl or None, schema=sch or None,
        brief_snapshot=(context.get("brief") or {}).get("snapshot"),
        brief_version=(context.get("brief") or {}).get("version"),
        glossary_terms=glossary_terms,
        sources=context.get("sources") or [],
        upstream=context.get("upstream") or [],
        style=context.get("style"),
        instruction=instruction, character_tags=character_tags,
        media_refs=media_refs, qc_feedback=qc_feedback, mode=mode,
    )
    return inputs, text


def render_for_document(
    db: Session, *, project: Project, plan: DocumentPlan, node: DocumentNode,
    actor: User, instruction: str | None = None,
    character_tags: list | None = None, media_refs: list | None = None,
    qc_feedback: list | None = None, mode: str = "CREATE",
    parent_variant_key: str | None = None, attempt: int = 1,
) -> dict:
    """Render the exact prompt for one document and record (or
    reuse) its variant. Returns the variant dict + text. Audited
    (PROMPT_RENDERED) with the variant key + sha, so the render is
    attributable without storing the text twice."""
    context, _template, _template_rev, _schema_rev = (
        generation_service._resolve_generation_context(
            db, project=project, plan=plan, node=node, actor=actor,
            instruction=instruction, template_id=None, template_version=None,
            schema_id=None, schema_version=None,
        )
    )
    # The generation context does not carry glossary rows — fetch
    # the plan's canonical terms so the render (and its key)
    # includes them.
    from app.models.glossary import GlossaryTerm

    glossary_terms = [
        {"term": t.term, "definition": t.definition}
        for t in db.execute(
            select(GlossaryTerm).where(GlossaryTerm.plan_id == plan.id)
            .order_by(GlossaryTerm.term_norm)
        ).scalars().all()
    ]
    inputs, text = _render_inputs_for(
        document=None, node=node, context=context, mode=mode,
        instruction=instruction, character_tags=character_tags,
        media_refs=media_refs, qc_feedback=qc_feedback,
        glossary_terms=glossary_terms,
    )
    variant = get_or_create_variant(
        db, project=project, plan=plan, node=node, inputs=inputs,
        prompt_text=text, parent_variant_key=parent_variant_key,
        attempt=attempt,
    )
    audit_service.record_event(
        db, event_type=AuditEventType.PROMPT_RENDERED, user_id=actor.id,
        project_id=project.id, entity_type="prompt_variant", entity_id=variant.id,
        detail={"node_id": node.node_id, "document_id": node.document_id,
                "variant_key": variant.variant_key,
                "prompt_sha256": variant.prompt_sha256,
                "renderer_version": variant.renderer_version,
                "attempt": variant.attempt},
    )
    return {"variant": variant_to_dict(variant), "prompt_text": text}


def _clean_findings(findings: list | None) -> list[dict]:
    """Validate the QC findings shape: a list of {rule_id, message}
    (+ optional evidence). Anything else is a caller error — a
    verdict with malformed findings would be unauditable."""
    if findings is None:
        return []
    if not isinstance(findings, list):
        raise ValidationError("findings must be a list of {rule_id, message}")
    if len(findings) > MAX_QC_FINDINGS:
        raise ValidationError(f"at most {MAX_QC_FINDINGS} findings per verdict")
    cleaned: list[dict] = []
    for finding in findings:
        if not isinstance(finding, dict):
            raise ValidationError("each finding must be an object {rule_id, message}")
        rule_id = str(finding.get("rule_id") or "").strip()
        message = str(finding.get("message") or "").strip()
        if not rule_id or not message:
            raise ValidationError("each finding needs a non-empty rule_id and message")
        if len(message) > MAX_FINDING_MESSAGE_CHARS:
            raise ValidationError(
                f"finding message is at most {MAX_FINDING_MESSAGE_CHARS} characters")
        entry: dict = {"rule_id": rule_id, "message": message}
        if finding.get("evidence") is not None:
            entry["evidence"] = str(finding["evidence"])[:MAX_FINDING_MESSAGE_CHARS]
        cleaned.append(entry)
    return cleaned


def _job_for_qc_task(db: Session, *, project: Project, node: DocumentNode,
                     revision: DocumentRevision) -> GenerationJob:
    """The job a QC task attaches to: the revision's own generation
    job when it has one, else the project's latest job for this node.
    No job at all is a fail-closed error — a QC task without an
    origin run cannot be traced back to a generation."""
    if revision.generation_job_id is not None:
        job = db.get(GenerationJob, revision.generation_job_id)
        if job is not None:
            return job
    jobs = db.execute(
        select(GenerationJob)
        .where(GenerationJob.project_id == project.id)
        .order_by(GenerationJob.created_at.desc())
    ).scalars().all()
    for job in jobs:
        if node.node_id in (job.node_ids or []):
            return job
    raise ConflictError(
        f"no generation job exists for node {node.node_id}: a QC task "
        "needs an origin run to attach to")


def _record_verdict(
    db: Session, *, variant: PromptVariant, actor: User,
    document: Document, revision: DocumentRevision,
    verdict: str, findings: list[dict], evidence_ref: str,
) -> None:
    """Count the verdict on the variant + append it to the variant's
    QC history (capped)."""
    now = _utcnow()
    if verdict == "pass":
        variant.qc_passed += 1
    else:
        variant.qc_failed += 1
    variant.last_qc_verdict = verdict
    variant.last_qc_at = now
    history = list(variant.qc_history or [])
    history.append({
        "verdict": verdict, "findings": findings,
        "evidence_ref": evidence_ref,
        "revision_id": str(revision.id),
        "revision_version": revision.version,
        "by": str(actor.id), "at": now.isoformat(),
    })
    variant.qc_history = history[-MAX_QC_HISTORY:]


def submit_qc(
    db: Session, *, document: Document, actor: User,
    verdict: str, findings: list | None, evidence_ref: str,
    regenerate: bool = True, engine: str | None = None,
    max_retakes: int = MAX_PROMPT_QC_RETAKES,
) -> dict:
    """One iteration of the QC feedback loop (see module docstring).

    Outcomes: ``QC_PASSED`` (verdict pass; an open QC task for the
    node is resolved), ``REVISED_PROMPT_READY`` (verdict fail,
    retakes remain, regenerate=False — the caller regenerates from
    the returned variant), ``REGENERATED`` (verdict fail, retakes
    remain, regenerate=True — a new DRAFT revision exists; submit a
    fresh verdict on it), ``REGENERATION_BACKGROUNDED`` (the
    provider repair exceeded the synchronous timeout — poll
    ``get_job``, then submit a fresh verdict), or
    ``NEEDS_HUMAN_REVISION`` (verdict fail, retakes exhausted —
    the task stays OPEN for a human; nothing is auto-revised
    further). Raises DomainError on caller errors (no revision,
    malformed verdict, no job to attach a task to, regeneration
    failure) — those are reported honestly, not swallowed.
    """
    if verdict not in ("pass", "fail"):
        raise ValidationError("verdict must be 'pass' or 'fail'")
    if not isinstance(evidence_ref, str) or not evidence_ref.strip():
        raise ValidationError(
            "evidence_ref is required: name the file/frame the verdict "
            "was checked against (a verdict without evidence is a claim)")
    if len(evidence_ref.strip()) > MAX_EVIDENCE_REF_CHARS:
        raise ValidationError(
            f"evidence_ref is at most {MAX_EVIDENCE_REF_CHARS} characters")
    if max_retakes < 1 or max_retakes > MAX_PROMPT_QC_RETAKES:
        raise ValidationError(
            f"max_retakes must be between 1 and {MAX_PROMPT_QC_RETAKES}")
    clean_findings = _clean_findings(findings)
    if verdict == "fail" and not clean_findings:
        raise ValidationError(
            "a 'fail' verdict needs at least one finding (rule_id + message)")
    if document.current_revision_id is None:
        raise ConflictError("document has no revision to QC")
    project = db.get(Project, document.project_id)
    plan = db.get(DocumentPlan, document.plan_id) if document.plan_id else None
    if plan is None:
        raise ConflictError("document has no plan: QC needs the plan node")
    node = db.execute(
        select(DocumentNode).where(
            DocumentNode.plan_id == plan.id,
            DocumentNode.node_id == document.node_id,
        )
    ).scalar_one_or_none()
    if node is None:
        raise NotFoundError(
            f"node '{document.node_id}' not found in plan v{plan.version}")
    revision = db.get(DocumentRevision, document.current_revision_id)

    # Resolve the variant this revision was generated from: the
    # provider provenance key when it was generated from a rendered
    # prompt, else the QC loop's working-variant key the loop
    # stamped on a template regeneration (see below), else render
    # the current prompt as the baseline variant the verdict
    # attaches to. The chain (parent + attempt) is what makes the
    # retake bound meaningful for BOTH engines: without the
    # qc_variant_key stamp, a template regeneration would resolve
    # to the baseline (attempt 1) on the next fail and the bound
    # would never be reached.
    provenance = revision.provenance or {}
    variant: PromptVariant | None = None
    baseline_key = (provenance.get("prompt_variant_key")
                    or provenance.get("qc_variant_key"))
    if baseline_key:
        variant = db.execute(
            select(PromptVariant).where(
                PromptVariant.project_id == project.id,
                PromptVariant.variant_key == baseline_key,
            )
        ).scalars().first()
    if variant is None:
        rendered = render_for_document(
            db, project=project, plan=plan, node=node, actor=actor,
            mode=(revision.generation_mode.value
                  if revision.generation_mode is not None else "CREATE"),
        )
        variant = db.execute(
            select(PromptVariant).where(
                PromptVariant.project_id == project.id,
                PromptVariant.variant_key == rendered["variant"]["variant_key"],
            )
        ).scalars().first()
        assert variant is not None  # get_or_create just wrote it

    _record_verdict(db, variant=variant, actor=actor, document=document,
                    revision=revision, verdict=verdict,
                    findings=clean_findings, evidence_ref=evidence_ref.strip())
    audit_service.record_event(
        db, event_type=AuditEventType.PROMPT_QC_SUBMITTED, user_id=actor.id,
        project_id=project.id, entity_type="prompt_variant", entity_id=variant.id,
        detail={"node_id": node.node_id, "document_id": node.document_id,
                "variant_key": variant.variant_key,
                "attempt": variant.attempt, "verdict": verdict,
                "findings": clean_findings,
                "evidence_ref": evidence_ref.strip(),
                "revision_id": str(revision.id),
                "revision_version": revision.version},
    )
    db.flush()

    if verdict == "pass":
        # Only a QC task is closed by a QC pass — a batch-failure
        # task for the same node is about a generation failure, not
        # a verdict, and stays open until its own resolution path.
        task = revision_tasks.open_task_for_node(db, plan_id=plan.id, node_id=node.node_id)
        resolved_task = None
        if task is not None and task.error_code == ERROR_CODE_QC:
            resolved_task = revision_tasks.resolve_task(
                db, task=task, actor=actor,
                note="QC passed on revision "
                     f"v{revision.version} (evidence: {evidence_ref.strip()})",
                resolution=RESOLUTION_QC_PASS,
            )
        return {
            "outcome": "QC_PASSED",
            "document_id": str(document.id),
            "revision_id": str(revision.id),
            "revision_version": revision.version,
            "variant_key": variant.variant_key,
            "attempt": variant.attempt,
            "resolved_task": (revision_tasks.task_to_dict(resolved_task)
                              if resolved_task is not None else None),
            "next_action": "none — the revision passed QC; approval is still a human decision",
        }

    # --- verdict == "fail": task + revised variant / escalation. ---
    job = _job_for_qc_task(db, project=project, node=node, revision=revision)
    error_summary = "; ".join(
        f"{f['rule_id']}: {f['message']}" for f in clean_findings)
    task = revision_tasks.open_qc_task(
        db, job=job, plan=plan, project=project, actor=actor,
        node_id=node.node_id, document_id=node.document_id,
        error=f"prompt_qc: {error_summary}"[:2000],
        attempts=variant.attempt,
    )
    if task is None:
        # The fail-safe in open_qc_task could not create the task:
        # a fail verdict without a task would be silently lost, so
        # fail closed instead of continuing the loop.
        raise ConflictError(
            f"could not open a QC revision task for node {node.node_id}")
    if variant.attempt > max_retakes:
        # Retakes exhausted: the failed variant is already past the
        # bound (baseline attempt 1 + max_retakes regenerated
        # variants all failed). Fail closed: the task stays OPEN for
        # a human — no further variant is rendered, nothing is
        # regenerated, and the exhaustion itself is audited.
        audit_service.record_event(
            db, event_type=AuditEventType.PROMPT_QC_ESCALATED, user_id=actor.id,
            project_id=project.id, entity_type="revision_task", entity_id=task.id,
            detail={"node_id": node.node_id, "document_id": node.document_id,
                    "variant_key": variant.variant_key,
                    "attempt": variant.attempt, "max_retakes": max_retakes,
                    "findings": clean_findings,
                    "evidence_ref": evidence_ref.strip()},
        )
        return {
            "outcome": "NEEDS_HUMAN_REVISION",
            "document_id": str(document.id),
            "revision_id": str(revision.id),
            "revision_version": revision.version,
            "variant_key": variant.variant_key,
            "attempt": variant.attempt,
            "max_retakes": max_retakes,
            "task": revision_tasks.task_to_dict(task),
            "escalation_reason": (
                f"QC still failing after {variant.attempt} attempt(s) "
                f"(max {max_retakes}): the findings need a human decision"),
            "next_action": "human_revision — revise the brief, node clauses, template, or prompt by hand",
        }

    # Retakes remain: render the revised variant (same inputs + the
    # new findings as feedback; attempt + 1, parent = failed key).
    new_feedback = list(variant.qc_feedback or []) + clean_findings
    rendered = render_for_document(
        db, project=project, plan=plan, node=node, actor=actor,
        instruction=None, qc_feedback=new_feedback,
        mode=(revision.generation_mode.value
              if revision.generation_mode is not None else "CREATE"),
        parent_variant_key=variant.variant_key,
        attempt=variant.attempt + 1,
    )
    new_variant = db.execute(
        select(PromptVariant).where(
            PromptVariant.project_id == project.id,
            PromptVariant.variant_key == rendered["variant"]["variant_key"],
        )
    ).scalars().first()
    assert new_variant is not None
    base: dict = {
        "outcome": "REVISED_PROMPT_READY",
        "document_id": str(document.id),
        "revision_id": str(revision.id),
        "revision_version": revision.version,
        "variant_key": new_variant.variant_key,
        "attempt": new_variant.attempt,
        "max_retakes": max_retakes,
        "task": revision_tasks.task_to_dict(task),
        "prompt_text": rendered["prompt_text"],
    }
    if not regenerate:
        return {**base,
                "next_action": "regenerate — call generate_document with "
                               "engine='provider' and this variant's prompt_text + prompt_variant_key, "
                               "then submit a fresh QC verdict on the new revision"}
    # Regenerate in this call (run_async=False so the caller learns
    # the outcome). The template engine does not consume prompts:
    # it regenerates from the context with the findings as its
    # instruction, and the revised variant stays recorded for the
    # next provider generation.
    try:
        regen_engine = GenerationEngine(engine) if engine is not None else revision.generation_engine
    except ValueError:
        # The MCP tool passes the lowercase name ("provider"); the
        # enum values are uppercase — accept both, like _enum in
        # app/mcp/server.py.
        try:
            regen_engine = GenerationEngine(str(engine).upper())
        except ValueError:
            raise ValidationError(f"engine must be 'template' or 'provider', got {engine!r}")
    instruction = (
        "QC feedback (prompt engine): "
        + "; ".join(f"[{f['rule_id']}] {f['message']}" for f in clean_findings)
    )
    if regen_engine == GenerationEngine.PROVIDER:
        # Regenerate with the SAME provider that produced the
        # revision being judged (its provider_name) — the loop has
        # no other provider to choose, and resolving the default
        # would fail with provider_not_configured whenever the
        # revision came from a named test/stub adapter. A template
        # revision judged with engine="provider" has no
        # provider_name, so that path resolves the default and
        # fails honestly when nothing is configured.
        regen_job, new_revision, regen_error = generation_service.generate_single(
            db, project=project, plan=plan, node=node, actor=actor,
            mode=GenerationMode.REVISE, engine=GenerationEngine.PROVIDER,
            provider_name=revision.provider_name,
            instruction=instruction, target_revision_id=revision.id,
            prompt_text=rendered["prompt_text"],
            prompt_variant_key=new_variant.variant_key,
            run_async=False,
        )
    else:
        regen_job, new_revision, regen_error = generation_service.generate_single(
            db, project=project, plan=plan, node=node, actor=actor,
            mode=GenerationMode.REVISE, engine=GenerationEngine.TEMPLATE,
            instruction=instruction, target_revision_id=revision.id,
            run_async=False,
        )
    if regen_error is not None:
        # A regeneration failure is a caller error, not an
        # escalation: re-raise so the tool reports it honestly
        # (provider_not_configured, timeout, rate_limited).
        raise regen_error
    if new_revision is None:
        return {**base, "outcome": "REGENERATION_BACKGROUNDED",
                "job_id": str(regen_job.id),
                "next_action": "poll get_job, then submit a fresh QC verdict on the new revision"}
    if regen_engine == GenerationEngine.TEMPLATE:
        # The template engine does not consume the prompt, so its
        # provenance carries no prompt_variant_key — stamp the
        # working variant here so the NEXT verdict resolves the
        # chain (attempt + 1) instead of falling back to the
        # baseline (attempt 1) and losing the retake bound.
        provenance = dict(new_revision.provenance or {})
        provenance["qc_variant_key"] = new_variant.variant_key
        new_revision.provenance = provenance
        db.add(new_revision)
        db.commit()
    return {**base, "outcome": "REGENERATED",
            "job_id": str(regen_job.id),
            "new_revision_id": str(new_revision.id),
            "new_revision_version": new_revision.version,
            "next_action": "submit a fresh QC verdict on the new revision"}
