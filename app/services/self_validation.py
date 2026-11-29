"""Self-validation loop (M4; ROADMAP R2.1 / MCP_ROADMAP M4).

Generate → validate → revise, at most 3 iterations, then escalate
to a human with the failing findings attached. The loop never
approves anything: every revision it creates is DRAFT, approval
still binds to an exact revision by a human, and findings are never
waived here.

Convergence target: zero unwaived blocking findings (FAIL, error
level, CRITICAL / MAJOR severity — the same definition the readiness
gate uses). Advisory findings (layer E, NOT_VERIFIED) never block
and are never "repaired".

Two repair paths, by engine:

- ``template`` — deterministic content surgery for a bounded set of
  rule ids (see ``REPAIRABLE_RULES``). The repair is derived from
  the finding's own evidence (the canonical value is the plan
  glossary's, else the sibling document's), so a repaired revision
  can be re-validated and the finding must clear. A repair that
  changes nothing stops the loop immediately — it would loop
  forever on the same finding otherwise.
- ``provider`` — the blocking findings are passed to the provider as
  the revision instruction (``generate_single`` mode REVISE).
  Convergence then depends on the provider; tested against the
  test-only stub only, so the provider path is NOT_VERIFIED (live)
  per the roadmap provider gate. P4's token budget gates every
  provider call inside ``generate_single``.

Anything outside the repairable set — a missing source, a dangling
reference, a placeholder that needs human-supplied information
(``VAL-PLACEHOLDER`` is explicitly NOT repairable: the marker itself
says a human must supply the content) — escalates with the exact
findings named. Escalation is the audit event plus the returned
trace (per-iteration revision ids are the "diffs tried"); there is
no separate escalation queue.
"""

from __future__ import annotations

import re
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domain.enums import (
    AuditEventType,
    DocumentStatus,
    GenerationEngine,
    GenerationMode,
)
from app.domain.errors import ConflictError, DomainError, ValidationError
from app.models.document import Document, DocumentRevision
from app.models.glossary import GlossaryTerm
from app.models.plan import DocumentNode, DocumentPlan
from app.models.project import Project
from app.models.user import User
from app.models.validation import ValidationFinding, ValidationRun
from app.services import (
    audit_service,
    generation_service,
    local_draft,
    validation_service,
)
from app.services.validation_service import (
    _DATE_RE,
    _NUMBER_RE,
    _TERM_LINE_RE,
    _norm,
    _number_near_term,
    _parse_number,
)

# Roadmap hard bound (M4): never more than 3 repair iterations.
MAX_SELF_VALIDATION_ITERATIONS = 3

# Deterministic repairs the template engine can prove how to make.
# Every other blocking finding escalates.
REPAIRABLE_RULES = frozenset({
    "VAL-REQUIRED-SECTIONS",
    "VAL-SECTION-ORDER",
    "VAL-TERM-CONFLICT",
    "VAL-DATE-CONFLICT",
    "VAL-NUMBER-CONFLICT",
    "VAL-CLAIM-SOURCE-UNKNOWN",
})

_GLOSSARY_SECTIONS = {"definitions", "glossary", "terminology"}
_SOURCE_FACT_RE = re.compile(r"\[SOURCE_FACT:[^\]]*\]\s*")


def _finding_summary(finding: ValidationFinding) -> dict:
    return {
        "rule_id": finding.rule_id,
        "layer": finding.layer,
        "severity": finding.severity.value if hasattr(finding.severity, "value") else str(finding.severity),
        "status": finding.status.value if hasattr(finding.status, "value") else str(finding.status),
        "message": finding.message,
        "section": finding.section,
        "evidence": finding.evidence or {},
    }


def _iteration_record(
    attempt: int, revision: DocumentRevision, run: ValidationRun,
    blocking: list[ValidationFinding], repairs: list[dict],
) -> dict:
    return {
        "attempt": attempt,
        "revision_id": str(revision.id),
        "revision_version": revision.version,
        "validation_run_id": str(run.id),
        "blocking_findings": [_finding_summary(f) for f in blocking],
        "repairs_applied": repairs,
    }


def _result(
    outcome: str, *, document: Document, revision: DocumentRevision,
    iterations: list[dict], escalated_findings: list[ValidationFinding],
    escalation_reason: str | None, job_id: str | None = None,
) -> dict:
    return {
        "outcome": outcome,
        "document_id": str(document.id),
        "final_revision_id": str(revision.id),
        "final_revision_version": revision.version,
        "iterations": iterations,
        "escalated_findings": [_finding_summary(f) for f in escalated_findings],
        "escalation_reason": escalation_reason,
        # P3: the still-running job when the outcome is BACKGROUNDED
        # (None for CONVERGED / ESCALATED).
        "job_id": job_id,
    }


def _split_prefix_sections(content: str) -> tuple[str, list[list[str]]]:
    """Split raw Markdown into (prefix, sections). The prefix is
    everything before the first ``##`` heading (front matter, title,
    draft notice) and is kept byte-identical by the repairs; sections
    are mutable [title, body] pairs."""
    lines = content.splitlines()
    first = None
    for i, line in enumerate(lines):
        if re.match(r"^##\s+.+?\s*$", line):
            first = i
            break
    if first is None:
        return content, []
    prefix = "\n".join(lines[:first])
    sections = [[t, b] for t, b in local_draft.split_sections("\n".join(lines[first:]))]
    return prefix, sections


def _reassemble(prefix: str, sections: list[list[str]], original: str) -> str:
    body = "\n\n".join(f"## {t}\n\n{b}" for t, b in sections)
    out = (prefix.rstrip("\n") + "\n\n" + body) if prefix.strip() else body
    if original.endswith("\n") and not out.endswith("\n"):
        out += "\n"
    return out


def _reorder_required_sections(
    sections: list[list[str]], required_order: list[str],
    missing_bodies: dict[str, str],
) -> list[list[str]]:
    """Rebuild the section list so the required sections appear in
    ``required_order``; missing ones are inserted (with a generated
    body) at their required position. Non-required sections
    (including Provenance) stay where they are."""
    if not required_order:
        return sections
    wanted = [t for t in required_order]
    for title in missing_bodies:
        if title not in wanted:
            wanted.append(title)
    wanted_lower = {t.lower(): t for t in wanted}
    present = {t.lower(): b for t, b in sections if t.lower() in wanted_lower}
    ordered: list[list[str]] = []
    for title in wanted:
        if title.lower() in present:
            ordered.append([title, present[title.lower()]])
        elif title in missing_bodies:
            ordered.append([title, missing_bodies[title]])
    # Splice the ordered required sections back into the positions
    # the required sections previously occupied.
    required_positions = [
        i for i, (t, _b) in enumerate(sections) if t.lower() in wanted_lower
    ]
    if not required_positions and ordered:
        # No required section was present at all: insert the ordered
        # block before a trailing Provenance section, else at the end.
        insert_at = len(sections)
        for i, (t, _b) in enumerate(sections):
            if t.strip().lower() == "provenance":
                insert_at = i
                break
        return sections[:insert_at] + ordered + sections[insert_at:]
    out = [list(s) for s in sections]
    for pos, replacement in zip(required_positions, ordered):
        out[pos] = replacement
    if len(ordered) > len(required_positions):
        # Missing sections appended after the last required position.
        out[required_positions[-1] + 1:required_positions[-1] + 1] = ordered[len(required_positions):]
    return out


def _apply_template_repairs(
    content: str, findings: list[ValidationFinding], context: dict | None,
    source_refs: list[dict],
) -> tuple[str, list[dict]]:
    """Apply deterministic repairs for the repairable findings.
    Returns (new_content, applied). ``applied`` is empty when no
    finding could be repaired (the caller escalates)."""
    prefix, sections = _split_prefix_sections(content)
    if not sections:
        return content, []
    applied: list[dict] = []

    # --- Sections: missing + order (one rebuild handles both). ---
    missing_titles: list[str] = []
    required_order: list[str] = []
    for f in findings:
        if f.rule_id == "VAL-REQUIRED-SECTIONS" and f.section:
            missing_titles.append(f.section)
            required_order = (f.evidence or {}).get("required") or required_order
        elif f.rule_id == "VAL-SECTION-ORDER":
            required_order = (f.evidence or {}).get("expected_order") or required_order
    if context is not None:
        node_required = ((context.get("node") or {}).get("required_sections") or [])
        if node_required and not required_order:
            required_order = list(node_required)
    present_lower = {t.lower() for t, _b in sections}
    missing_bodies: dict[str, str] = {}
    if missing_titles and context is not None:
        for title in missing_titles:
            if title.lower() in present_lower:
                continue
            missing_bodies[title] = local_draft._section_body(title, context)
            applied.append({"rule_id": "VAL-REQUIRED-SECTIONS", "section": title,
                            "detail": "appended missing required section from generation context"})
    if required_order or missing_bodies:
        before = [(t, b) for t, b in sections]
        sections = _reorder_required_sections(sections, required_order, missing_bodies)
        after = [(t, b) for t, b in sections]
        if after != before:
            applied.append({"rule_id": "VAL-SECTION-ORDER",
                            "detail": f"required sections reordered to plan order: {', '.join(required_order)}"
                            if required_order else "missing sections inserted"})

    def _term_line_sections() -> list[list[str]]:
        return [s for s in sections if s[0].strip().lower() in _GLOSSARY_SECTIONS]

    # --- Term / date / number conflicts: align to the canonical value. ---
    for f in findings:
        ev = f.evidence or {}
        if f.rule_id == "VAL-TERM-CONFLICT":
            canonical = ev.get("glossary_definition") or ev.get("other_definition")
            term = ev.get("term")
            if not canonical or not term:
                continue
            for sec in _term_line_sections():
                original_body = sec[1]
                lines = sec[1].splitlines()
                for i, line in enumerate(lines):
                    m = _TERM_LINE_RE.match(line.strip())
                    if m and _norm(m.group(1)) == _norm(term):
                        lines[i] = _rebuild_term_line(line, m, canonical)
                new_body = "\n".join(lines)
                if new_body != original_body:
                    sec[1] = new_body
                    applied.append({"rule_id": "VAL-TERM-CONFLICT", "term": term,
                                    "detail": "definition aligned to the canonical value"})
        elif f.rule_id == "VAL-DATE-CONFLICT":
            canonical = ev.get("other_value")
            label = ev.get("label")
            if not canonical or not label:
                continue
            for sec in sections:
                def _sub(m: re.Match) -> str:
                    if _norm(m.group(1)) != _norm(label):
                        return m.group(0)
                    # group(0) starts at m.start(); the date value
                    # starts at m.start(2), so the label + separator
                    # is the prefix of the match up to that offset.
                    return m.group(0)[: m.start(2) - m.start()] + canonical
                new_body = _DATE_RE.sub(_sub, sec[1])
                if new_body != sec[1]:
                    sec[1] = new_body
                    applied.append({"rule_id": "VAL-DATE-CONFLICT", "label": label,
                                    "detail": f"date aligned to {canonical}"})
        elif f.rule_id == "VAL-NUMBER-CONFLICT":
            canonical = ev.get("canonical_value") or ev.get("other_value")
            term = ev.get("term")
            if not canonical or not term:
                continue
            for sec in sections:
                new_body, n = _replace_number_near_term(sec[1], term, canonical)
                if n:
                    sec[1] = new_body
                    applied.append({"rule_id": "VAL-NUMBER-CONFLICT", "term": term,
                                    "detail": f"number aligned to {canonical}"})

    # --- Claims citing a nonexistent source: label them NOT_VERIFIED. ---
    # Computed from the content AFTER the repairs above, so a claim
    # the earlier repairs already changed is not repaired twice.
    intermediate = _reassemble(prefix, sections, content)
    unresolved = [
        cl for cl in local_draft.extract_claims(intermediate, source_refs=source_refs or [])
        if cl.get("status") == "UNRESOLVED"
    ]
    if any(f.rule_id == "VAL-CLAIM-SOURCE-UNKNOWN" for f in findings) and unresolved:
        prefix, sections = _split_prefix_sections(intermediate)
        for sec in sections:
            lines = sec[1].splitlines()
            changed = False
            for i, line in enumerate(lines):
                for cl in unresolved:
                    source_id = cl.get("source_id") or ""
                    if source_id and source_id in line:
                        stripped = _SOURCE_FACT_RE.sub("", line)
                        stripped = stripped.replace("[SOURCE_FACT]", "").strip()
                        lines[i] = f"[NOT_VERIFIED] {stripped}"
                        changed = True
                        break
            if changed:
                sec[1] = "\n".join(lines)
        applied.append({"rule_id": "VAL-CLAIM-SOURCE-UNKNOWN",
                        "detail": f"{len(unresolved)} claim(s) citing unknown source(s) labelled [NOT_VERIFIED]"})

    return _reassemble(prefix, sections, content), applied


def _rebuild_term_line(line: str, m: re.Match, canonical: str) -> str:
    """Rewrite a glossary line keeping the term + separator as
    written, replacing only the definition."""
    stripped = line.strip()
    # m was matched against the stripped line; group(2) starts at
    # the definition inside the stripped line.
    indent = line[: len(line) - len(line.lstrip())]
    return indent + stripped[: m.start(2)] + canonical


def _replace_number_near_term(text: str, term: str, canonical: str) -> tuple[str, int]:
    """Replace, per line that mentions ``term``, the number stated
    for the term with ``canonical`` — the same nearest-after (else
    nearest-before) rule ``_number_near_term`` uses, so the repair
    replaces exactly the number validation read. Returns
    (new_text, count)."""
    term_re = re.compile(r"\b" + re.escape(term) + r"\b", re.IGNORECASE)
    count = 0
    out_lines: list[str] = []
    for line in text.splitlines():
        m = term_re.search(line)
        if m is None:
            out_lines.append(line)
            continue
        numbers = list(_NUMBER_RE.finditer(line))
        if not numbers:
            out_lines.append(line)
            continue
        after = [n for n in numbers if n.start() >= m.end()]
        if after:
            target = min(after, key=lambda n: n.start())
        else:
            before = [n for n in numbers if n.end() <= m.start()]
            target = max(before, key=lambda n: n.end()) if before else None
        if target is None or _parse_number(target.group(0)) == _parse_number(canonical):
            out_lines.append(line)
            continue
        line = line[: target.start()] + canonical + line[target.end():]
        count += 1
        out_lines.append(line)
    return "\n".join(out_lines), count


def _findings_instruction(blocking: list[ValidationFinding]) -> str:
    lines = [
        "Self-validation found these blocking findings on the current revision. "
        "Revise the document to resolve each one, changing nothing else:",
    ]
    for f in blocking:
        lines.append(f"- [{f.rule_id}] {f.message} (suggested action: {f.recommended_action or 'revise'})")
    return "\n".join(lines)


def run_self_validation_loop(
    db: Session, *, document: Document, actor: User,
    engine: str = "template", provider_name: str | None = None,
    max_iterations: int = MAX_SELF_VALIDATION_ITERATIONS,
) -> dict:
    """Run the generate → validate → revise loop on a document's
    current revision. Returns the outcome dict (see module docstring).
    Raises DomainError when the loop cannot run at all (no revision,
    unknown engine, provider not configured, template resolution
    failure) — those are caller errors, not escalations."""
    if max_iterations < 1 or max_iterations > MAX_SELF_VALIDATION_ITERATIONS:
        raise ValidationError(
            f"max_iterations must be between 1 and {MAX_SELF_VALIDATION_ITERATIONS}"
        )
    try:
        engine_enum = GenerationEngine(engine)
    except ValueError:
        raise ValidationError(f"engine must be 'template' or 'provider', got {engine!r}")
    if document.current_revision_id is None:
        raise ConflictError("document has no revision to validate")
    project = db.get(Project, document.project_id)
    plan = db.get(DocumentPlan, document.plan_id) if document.plan_id else None
    node = None
    if plan is not None:
        node = db.execute(
            select(DocumentNode).where(
                DocumentNode.plan_id == plan.id, DocumentNode.node_id == document.node_id
            )
        ).scalar_one_or_none()

    revision = db.get(DocumentRevision, document.current_revision_id)
    iterations: list[dict] = []
    run = validation_service.run_validation(db, document=document, actor=actor, semantic_mode="advisory")
    blocking = validation_service.list_blocking_findings(db, run=run)
    iterations.append(_iteration_record(0, revision, run, blocking, []))
    if not blocking:
        result = _result("CONVERGED", document=document, revision=revision,
                         iterations=iterations, escalated_findings=[], escalation_reason=None)
        _audit_outcome(db, document=document, actor=actor, result=result)
        return result

    for attempt in range(1, max_iterations + 1):
        repairable = [f for f in blocking if f.rule_id in REPAIRABLE_RULES]
        if not repairable:
            result = _result("ESCALATED", document=document, revision=revision,
                             iterations=iterations, escalated_findings=blocking,
                             escalation_reason="no repairable findings: the remaining blocking "
                                             "findings need a human decision")
            _audit_outcome(db, document=document, actor=actor, result=result)
            return result

        if engine_enum == GenerationEngine.TEMPLATE:
            context = None
            if plan is not None and node is not None:
                try:
                    # M6: repairs preserve the style the revision was
                    # written in (recorded in its provenance).
                    context, _tpl, _trev, _sch = generation_service._resolve_generation_context(
                        db, project=project, plan=plan, node=node, actor=actor,
                        instruction=None, template_id=None, template_version=None,
                        schema_id=None, schema_version=None,
                        style=(revision.provenance or {}).get("style"),
                    )
                except DomainError as exc:
                    result = _result("ESCALATED", document=document, revision=revision,
                                     iterations=iterations, escalated_findings=blocking,
                                     escalation_reason=f"cannot assemble generation context: {exc}")
                    _audit_outcome(db, document=document, actor=actor, result=result)
                    return result
                context["derived_from_revision_id"] = str(revision.id)
            new_content, applied = _apply_template_repairs(
                revision.content or "", repairable, context,
                source_refs=list(revision.source_refs or []),
            )
            if not applied or new_content == (revision.content or ""):
                result = _result("ESCALATED", document=document, revision=revision,
                                 iterations=iterations, escalated_findings=blocking,
                                 escalation_reason="repair produced no change: the findings "
                                                 "cannot be fixed by deterministic repair")
                _audit_outcome(db, document=document, actor=actor, result=result)
                return result
            instruction = (
                "Self-validation repair (M4): "
                + "; ".join(f"{a['rule_id']} ({a.get('detail', '')})" for a in applied)
            )
            claims = local_draft.extract_claims(
                new_content, source_refs=list(revision.source_refs or []))
            revision = generation_service._save_revision(
                db, document=document, context=context or _empty_context(
                    document, plan,
                    style=(revision.provenance or {}).get("style")),
                job=None, mode=GenerationMode.REVISE, engine=GenerationEngine.TEMPLATE,
                content=new_content, fmt=(revision.format or "markdown"),
                instruction=instruction, actor=actor,
                notes=[f"self-validation repair, attempt {attempt}: "
                       + "; ".join(a["rule_id"] for a in applied)],
                claims=claims,
            )
        else:  # provider engine: findings become the revision instruction.
            if plan is None or node is None:
                result = _result("ESCALATED", document=document, revision=revision,
                                 iterations=iterations, escalated_findings=blocking,
                                 escalation_reason="cannot run a provider repair without "
                                                 "the document's plan node")
                _audit_outcome(db, document=document, actor=actor, result=result)
                return result
            job, new_revision, error = generation_service.generate_single(
                db, project=project, plan=plan, node=node, actor=actor,
                mode=GenerationMode.REVISE, engine=GenerationEngine.PROVIDER,
                provider_name=provider_name,
                instruction=_findings_instruction(blocking),
                target_revision_id=revision.id,
                # M6: a provider repair keeps the revision's style.
                style=(revision.provenance or {}).get("style"),
                # P3: the loop needs the revision in this call, so it
                # never takes the async-first path — the timeout guard
                # still applies, and a backgrounded generation is
                # reported (below) instead of blocking the loop.
                run_async=False,
            )
            if error is not None:
                # A provider failure is a caller error, not an
                # escalation: re-raise so the tool reports it honestly
                # (provider_not_configured, timeout, rate_limited).
                raise error
            if new_revision is None:
                # P3: the provider repair exceeded the synchronous
                # timeout — the job keeps running in-process. Name it
                # and stop: the loop is idempotent against the
                # document's current revision, so the caller polls
                # get_job and re-runs the loop afterwards. This is
                # neither a convergence nor an escalation, so no
                # loop-outcome audit event is recorded for it (the
                # job itself carries GENERATION_STARTED + its
                # eventual terminal audit + push event).
                return _result(
                    "BACKGROUNDED", document=document, revision=revision,
                    iterations=iterations, escalated_findings=blocking,
                    escalation_reason=(
                        "provider repair exceeded the synchronous timeout; "
                        f"job {job.id} is still running — poll get_job, "
                        "then re-run run_self_validation"),
                    job_id=str(job.id),
                )
            revision = new_revision
            applied = [{"rule_id": f.rule_id, "detail": "revised by provider per findings"}
                       for f in repairable]

        db.flush()
        db.refresh(document)
        revision = db.get(DocumentRevision, document.current_revision_id)
        run = validation_service.run_validation(db, document=document, actor=actor, semantic_mode="advisory")
        blocking = validation_service.list_blocking_findings(db, run=run)
        iterations.append(_iteration_record(attempt, revision, run, blocking, applied))
        if not blocking:
            result = _result("CONVERGED", document=document, revision=revision,
                             iterations=iterations, escalated_findings=[],
                             escalation_reason=None)
            _audit_outcome(db, document=document, actor=actor, result=result)
            return result

    result = _result("ESCALATED", document=document, revision=revision,
                     iterations=iterations, escalated_findings=blocking,
                     escalation_reason=f"still failing after {max_iterations} repair "
                                       f"iteration(s) (max {MAX_SELF_VALIDATION_ITERATIONS})")
    _audit_outcome(db, document=document, actor=actor, result=result)
    return result


def _empty_context(document: Document, plan: DocumentPlan | None,
                   *, style: dict | None = None) -> dict:
    """Minimal context for ``_save_revision`` when no generation
    context could be assembled (no plan/node): the revision still
    records its plan and source refs from the document itself."""
    return {
        "template": {}, "schema": {}, "source_refs": [],
        "depends_on": [], "context_log": {},
        "plan_id": plan.id if plan else None,
        "plan_version": plan.version if plan else None,
        "brief_revision_id": plan.brief_revision_id if plan else None,
        "derived_from_revision_id": None,
        # M6: the repair keeps the revision's style when known.
        "style": style,
    }


def _audit_outcome(db: Session, *, document: Document, actor: User, result: dict) -> None:
    event = (
        AuditEventType.SELF_VALIDATION_CONVERGED
        if result["outcome"] == "CONVERGED"
        else AuditEventType.SELF_VALIDATION_ESCALATED
    )
    audit_service.record_event(
        db, event_type=event, user_id=actor.id, project_id=document.project_id,
        entity_type="document", entity_id=document.id,
        detail={
            "document_id": str(document.id),
            "outcome": result["outcome"],
            "iterations": len(result["iterations"]) - 1,
            "final_revision_id": result["final_revision_id"],
            "final_revision_version": result["final_revision_version"],
            "escalated_findings": [
                {"rule_id": f["rule_id"], "message": f["message"]}
                for f in result["escalated_findings"]
            ],
            "escalation_reason": result["escalation_reason"],
        },
    )
