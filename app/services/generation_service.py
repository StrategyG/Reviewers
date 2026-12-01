"""GenerationOrchestrator (spec sections 3, 5, 7, 10, 11, 13, 14).

Two honest, separate engines (coordinator decision for Fase 3):
- ``engine='template'`` (default): LocalDraftGenerator — deterministic
  assembly from template + node + brief + quoted sources + upstream
  revisions. Labelled TEMPLATE_DRAFT everywhere. No AI provider.
- ``engine='provider'``: a registered provider adapter. With no
  provider configured this fails with a clear 503
  ``provider_not_configured`` error and creates NO content and NO
  revision — it never silently falls back to mock content.

Rules enforced here (not in routes):
- Generation requires an APPROVED plan (409 otherwise), unless the
  caller explicitly passes ``allow_unapproved_plan=true`` — that
  explicit choice is recorded on the job.
- Every generate creates a NEW immutable DocumentRevision (version+1)
  with status DRAFT and full provenance. A failed job never creates
  a revision and never touches an existing (possibly approved)
  revision — see scenario 16-11.
- The generator NEVER creates an Approval (spec 0.8 / scenario 16-22):
  there is no code path here that writes an approval record; new
  revisions are always DRAFT and unapproved.
- Batch: topological order over dependency edges, checkpoint commit
  after every document, pause/resume/cancel between documents,
  bounded retry for transient provider errors ONLY (never for
  deterministic validation failures), rerun of failed documents
  without repeating successes, dependents of a failed document are
  SKIPPED (not generated from a missing upstream).
- Post-generation pipeline (spec 7): parse front matter, required
  section + front-matter checks, duplicate-heading check, internal
  reference resolution, then save the draft revision + provenance +
  job record. A deterministic validation failure fails the job with
  NO revision and NO retry.
"""

from __future__ import annotations

import concurrent.futures
import logging
import re
import time
import uuid
from datetime import datetime, timezone

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.metrics import observe_provider_call
from app.domain.enums import (
    AuditEventType,
    DeadLetterState,
    DocumentStatus,
    GenerationEngine,
    GenerationJobKind,
    GenerationJobStatus,
    GenerationMode,
    PlanStatus,
    ProjectState,
)
from app.domain.errors import (
    ConflictError,
    DomainError,
    NotFoundError,
    ProviderError,
    ValidationError,
)
from app.infra.providers.registry import resolve_adapter
from app.infra.db.session import SessionLocal
from app.models.dead_letter import DeadLetterJob
from app.models.document import Document, DocumentRevision
from app.models.job import GenerationJob
from app.models.plan import Dependency, DocumentNode, DocumentPlan
from app.models.project import Project
from app.models.user import User
from app.services import audit_service, job_dag, job_events, job_queue, local_draft, priority_queue, provider_usage, redelivery, revision_tasks, style as style_service, template_service, validation_service
from app.services.context_service import assemble_context
from app.services.sync_redelivery import execute_sync_with_redelivery

logger = logging.getLogger(__name__)

_MAX_ATTEMPTS_DEFAULT = 3
# Dependency types that force generation order (target before source).
_ORDERING_DEP_TYPES = {"REQUIRES", "DERIVES_FROM", "INFORMS"}

# P3: synchronous generations run in a worker thread so the calling
# transport can stop waiting at ``mcp_sync_generation_timeout_seconds``
# while the thread finishes the job in-process. A small shared pool
# (not one executor per call): several backgrounded generations may
# be in flight at once, each with its own DB session. Threads are
# non-daemon — a process exit waits for in-flight generations, which
# is the honest behaviour for a server (a worker thread is never
# killed mid-revision).
_SYNC_EXECUTOR = concurrent.futures.ThreadPoolExecutor(
    max_workers=4, thread_name_prefix="gde-sync-gen",
)

# HTTP statuses for errors reconstructed from a finished job row
# (the row stores code + message, not the status — see
# ``_error_from_job``).
_JOB_ERROR_STATUSES = {
    "provider_not_configured": 503, "provider_error": 503,
    "provider_timeout": 503, "rate_limited": 429,
    "validation_error": 422, "conflict": 409, "not_found": 404,
    "forbidden": 403, "worker_error": 500,
}


def _audit(db, *, event_type, actor, project_id, entity_type, entity_id, detail):
    audit_service.record_event(
        db, event_type=event_type, user_id=actor.id, project_id=project_id,
        entity_type=entity_type, entity_id=entity_id, detail=detail,
    )


def _utcnow():
    return datetime.now(timezone.utc)


# ---------------------------------------------------------------------------
# Lookups / ordering
# ---------------------------------------------------------------------------

def get_document(db: Session, *, document_id: uuid.UUID) -> Document:
    doc = db.get(Document, document_id)
    if doc is None:
        raise NotFoundError("document not found")
    return doc


def get_job(db: Session, *, job_id: uuid.UUID) -> GenerationJob:
    job = db.get(GenerationJob, job_id)
    if job is None:
        raise NotFoundError("generation job not found")
    return job


def list_jobs(db: Session, *, project_id: uuid.UUID) -> list[GenerationJob]:
    return list(db.execute(
        select(GenerationJob).where(GenerationJob.project_id == project_id)
        .order_by(GenerationJob.created_at.desc())
    ).scalars().all())


def get_or_create_document(db: Session, *, project: Project, plan: DocumentPlan,
                           node: DocumentNode, actor: User) -> tuple[Document, bool]:
    doc = db.execute(select(Document).where(
        Document.plan_id == plan.id, Document.node_id == node.node_id
    )).scalar_one_or_none()
    if doc is not None:
        return doc, False
    doc = Document(
        project_id=project.id, plan_id=plan.id, node_id=node.node_id,
        document_id=node.document_id, path=node.path, title=node.title,
        format=node.format or "markdown", status=DocumentStatus.DRAFT,
        created_by_id=actor.id,
    )
    db.add(doc)
    db.flush()
    _audit(db, event_type=AuditEventType.DOCUMENT_CREATED, actor=actor, project_id=project.id,
           entity_type="document", entity_id=doc.id,
           detail={"node_id": node.node_id, "document_id": node.document_id, "title": node.title})
    return doc, True


def topological_order(nodes: list[DocumentNode], deps: list[Dependency]) -> list[str]:
    """Topological order of node_ids (upstream first). Only ordering
    dependency types count; REFERENCES is citation-only. A cycle is a
    deterministic ValidationError (never retried, never silently
    broken by dropping an edge)."""
    ids = [n.node_id for n in nodes]
    id_set = set(ids)
    edges: dict[str, set[str]] = {nid: set() for nid in ids}  # nid -> prerequisites
    for dep in deps:
        if dep.type.value not in _ORDERING_DEP_TYPES:
            continue
        src, tgt = dep.source_node_id, dep.target_node_id
        if src not in id_set or tgt not in id_set:
            continue
        if dep.direction.value == "DEPENDS_ON":
            edges[src].add(tgt)  # source needs target first
        else:  # REQUIRED_BY: source is needed by target -> source first
            edges[tgt].add(src)
    order: list[str] = []
    ready = sorted([nid for nid in ids if not edges[nid]])
    remaining = {nid: set(pr) for nid, pr in edges.items()}
    while ready:
        nid = ready.pop(0)
        order.append(nid)
        for other in sorted(remaining):
            if nid in remaining[other]:
                remaining[other].discard(nid)
                if not remaining[other] and other not in order and other not in ready:
                    ready.append(other)
        ready.sort()
    if len(order) != len(ids):
        cyclic = sorted(set(ids) - set(order))
        raise ValidationError(
            f"dependency cycle detected among nodes: {', '.join(cyclic)}; "
            "generation order cannot be determined"
        )
    return order


def _dag_nodes_for_job(items: list[dict], plan: DocumentPlan) -> list:
    """DAG nodes for a batch job's items (R1.3).

    Prerequisites are computed with exactly the edge rules of
    ``topological_order`` above (only ``_ORDERING_DEP_TYPES`` count;
    REQUIRED_BY flips the edge; a dependency on a node the job does
    not cover is dropped, so the executor's fail-closed unknown-dep
    check never fires for out-of-job prerequisites — the job simply
    does not own that upstream). The executor (``job_dag``) derives
    the same topological order from these edges.
    """
    node_ids = [it["node_id"] for it in items]
    id_set = set(node_ids)
    prereqs: dict[str, set[str]] = {nid: set() for nid in node_ids}
    for dep in plan.dependencies:
        if dep.type.value not in _ORDERING_DEP_TYPES:
            continue
        src, tgt = dep.source_node_id, dep.target_node_id
        if src not in id_set or tgt not in id_set:
            continue
        if dep.direction.value == "DEPENDS_ON":
            prereqs[src].add(tgt)  # source needs target first
        else:  # REQUIRED_BY: source is needed by target -> source first
            prereqs[tgt].add(src)
    return [
        job_dag.DagNode(nid, depends_on=tuple(sorted(prereqs[nid])))
        for nid in node_ids
    ]


def build_dag_report(items: list[dict], plan: DocumentPlan | None,
                     tasks_by_node: dict[str, dict] | None = None) -> dict:
    """DAG execution report for a batch job, reconstructed from its
    persisted items (R1.3, read path for ``get_job_dag``).

    The driver computes the same report in memory while running; this
    rebuilds it from the checkpoint vocabulary so a finished job's
    report survives the process: SUCCEEDED / FAILED stay; SKIPPED
    reads as BLOCKED with ``blocked_by`` = the prerequisites that
    failed or are themselves blocked, and ``reason`` = the item's
    stored error (the driver's exact DAG reason for jobs run after
    the R1.3 wiring); PENDING / RUNNING read as PENDING. Same dict
    shape as ``DagExecutionReport.to_dict()``.
    """
    if plan is not None:
        nodes = _dag_nodes_for_job(items, plan)
    else:
        nodes = [job_dag.DagNode(it["node_id"]) for it in items]
    try:
        order = [n.node_id for n in job_dag.topological_order(nodes)]
    except ValueError:
        # A cyclic plan cannot have run; report the stored order.
        order = [it["node_id"] for it in items]
    prereqs = {n.node_id: set(n.depends_on) for n in nodes}
    by_id = {it["node_id"]: it for it in items}
    results: dict[str, dict] = {}
    for node_id in order:
        item = by_id.get(node_id, {})
        status = item.get("status", "PENDING")
        if status == "SUCCEEDED":
            dag_status = "SUCCEEDED"
        elif status == "FAILED":
            dag_status = "FAILED"
        elif status == "SKIPPED":
            dag_status = "BLOCKED"
        else:
            dag_status = "PENDING"
        blocked_by: list[str] = []
        reason = item.get("error") or ""
        if dag_status == "BLOCKED":
            blocked_by = sorted(
                p for p in prereqs.get(node_id, set())
                if by_id.get(p, {}).get("status") in ("FAILED", "SKIPPED")
            )
            if not reason:
                reason = (
                    "Blocked by upstream dependency failure: "
                    + "; ".join(blocked_by)
                )
        results[node_id] = {
            "node_id": node_id,
            "status": dag_status,
            "output": None,
            "error": item.get("error") if dag_status in ("FAILED", "BLOCKED") else None,
            "blocked_by": blocked_by,
            "reason": reason if dag_status in ("FAILED", "BLOCKED") else "",
            # R2.5: the node's revision task, if one exists (the OPEN
            # one for a failed node, or the task a successful run
            # resolved); None when the node never failed. BLOCKED
            # nodes have no task of their own — their upstream's task
            # covers the work.
            "revision_task": (tasks_by_node or {}).get(node_id),
        }
    succeeded = tuple(n for n in order if results[n]["status"] == "SUCCEEDED")
    failed = tuple(n for n in order if results[n]["status"] == "FAILED")
    blocked = tuple(n for n in order if results[n]["status"] == "BLOCKED")
    return {
        "execution_order": list(order),
        "results": results,
        "succeeded_ids": list(succeeded),
        "failed_ids": list(failed),
        "blocked_ids": list(blocked),
        "blocked_reasons": {n: results[n]["reason"] for n in blocked},
    }


# ---------------------------------------------------------------------------
# Post-generation pipeline (spec 7 steps 1-7)
# ---------------------------------------------------------------------------

def run_post_generation_checks(content: str, *, node: DocumentNode, fmt: str,
                               mode: GenerationMode | None = None,
                               partial: bool = False) -> list[dict]:
    """Deterministic checks on generated content. Returns findings;
    a finding with status FAIL blocks saving the revision.
    A SUMMARIZE result is a derived digest by definition, so the
    full required-section set is not applied to it (front matter and
    parse checks still are). ``partial=True`` (M2 intermediate
    revisions of a long document) likewise skips the
    required-section check — later sections do not exist yet — while
    front-matter and duplicate-section checks still apply."""

    findings: list[dict] = []
    if fmt == "markdown":
        fm, body = local_draft.split_front_matter(content)
        if not fm:
            findings.append({"rule_id": "GEN-FRONT-MATTER", "status": "FAIL", "severity": "CRITICAL",
                             "message": "generated Markdown has no valid YAML front matter"})
        else:
            missing = [f for f in ("document_id", "project_id", "title", "version", "status")
                       if f not in fm or fm[f] in (None, "")]
            if missing:
                findings.append({"rule_id": "GEN-FRONT-MATTER", "status": "FAIL", "severity": "CRITICAL",
                                 "message": f"front matter is missing required fields: {', '.join(missing)}"})
            if fm.get("generation_mode") not in ("TEMPLATE_DRAFT", "PROVIDER_DRAFT"):
                findings.append({"rule_id": "GEN-FRONT-MATTER", "status": "FAIL", "severity": "MAJOR",
                                 "message": "front matter generation_mode is missing or unrecognised"})
        sections = local_draft.split_sections(body)
        titles = [t.lower() for t, _ in sections]
        if mode != GenerationMode.SUMMARIZE and not partial:
            for required in node.required_sections or []:
                if required.lower() not in titles:
                    findings.append({"rule_id": "GEN-REQUIRED-SECTIONS", "status": "FAIL", "severity": "MAJOR",
                                     "message": f"required section '{required}' is missing from the generated document"})
            # R2.6: the verbatim-clause contract, checked at
            # generation time like the required-section check above
            # (same guard: a SUMMARIZE result is a derived digest and
            # a partial M2 revision has no clause section yet — the
            # final assembled document is checked instead).
            for clause in node.required_clauses or []:
                if (isinstance(clause, str) and clause.strip()
                        and not validation_service._contains_verbatim(content, clause)):
                    findings.append({"rule_id": "GEN-REQUIRED-TEXT", "status": "FAIL", "severity": "MAJOR",
                                     "message": f"required clause missing verbatim: '{clause[:120]}'"})
            for clause in node.forbidden_clauses or []:
                if (isinstance(clause, str) and clause.strip()
                        and validation_service._contains_verbatim(content, clause)):
                    findings.append({"rule_id": "GEN-FORBIDDEN-TEXT", "status": "FAIL", "severity": "MAJOR",
                                     "message": f"forbidden clause present: '{clause[:120]}'"})
        dupes = sorted({t for t in titles if titles.count(t) > 1})
        for dupe in dupes:
            findings.append({"rule_id": "GEN-DUPLICATE-SECTION", "status": "FAIL", "severity": "MODERATE",
                             "message": f"duplicate section heading '{dupe}' in the generated document"})
        findings.append({"rule_id": "GEN-PARSE", "status": "PASS", "severity": "INFO",
                         "message": f"Markdown parsed: {len(sections)} sections, "
                         f"{content.count('NEEDS_INPUT')} NEEDS_INPUT marker(s)"})
    else:
        findings.append({"rule_id": "GEN-PARSE", "status": "PASS", "severity": "INFO",
                         "message": f"non-Markdown output ({fmt}) stored as generated"})
    return findings


def _clause_lines(context: dict) -> list[str]:
    """Required/forbidden clause block for provider prompts (R2.6):
    the provider must reproduce required clauses verbatim and must
    never emit forbidden text. Empty when the node declares none."""
    node = context["node"]
    lines: list[str] = []
    required = [c for c in (node.get("required_clauses") or [])
                if isinstance(c, str) and c.strip()]
    forbidden = [c for c in (node.get("forbidden_clauses") or [])
                 if isinstance(c, str) and c.strip()]
    if required:
        lines.append("REQUIRED CLAUSES — reproduce each of these verbatim in the document:")
        lines.extend(f"- {c}" for c in required)
    if forbidden:
        lines.append("FORBIDDEN TEXT — none of these may appear anywhere in the document:")
        lines.extend(f"- {c}" for c in forbidden)
    return lines


def _provider_prompt(context: dict) -> str:
    """Render the assembled context as the provider prompt. The
    prompt carries the required-section list explicitly so adapters
    (and test adapters) can honour the post-generation checks."""
    node = context["node"]
    lines = [
        f"Document: {node['title']} ({node['document_id']})",
        f"Purpose: {node['purpose']}",
        f"Intended reader: {node['intended_reader']}",
        "REQUIRED_SECTIONS: " + " | ".join(node["required_sections"]),
        "Acceptance criteria: " + "; ".join(node["acceptance_criteria"]),
    ]
    lines.extend(_clause_lines(context))
    lines.extend([
        "",
        "Brief:",
        str(context["brief"]["snapshot"]),
        "",
        "Sources (quoted with locators):",
    ])
    for src in context["sources"]:
        lines.append(f"- [{src['authority']}] {src['title']} ({src['locator']}): {src['text']}")
    lines.append("")
    lines.append("Upstream documents:")
    for up in context["upstream"]:
        lines.append(f"- {up['document_id']} v{up['revision_version']}: {up['excerpt']}")
    lines.append("")
    lines.append("Instructions: write Markdown with YAML front matter "
                 "(document_id, project_id, title, version, status DRAFT, "
                 "language, format markdown, template_id, schema_version, "
                 "created_at, updated_at, source_refs, depends_on, provenance, "
                 "generation_mode PROVIDER_DRAFT). Mark missing information "
                 "NEEDS_INPUT; never invent facts, citations, dates, or people.")
    # M3: the provider must cite its sources per claim, in a
    # machine-readable form, so generation produces the links the
    # validator checks. A claim with no supporting source in the
    # list above must be marked [NOT_VERIFIED], never backed by an
    # invented citation.
    lines.append(
        "Citation rule (M3): attach every factual claim to one of the "
        "sources listed above as `[SOURCE_FACT: <source_id> @ <locator>]` "
        "using that source's exact id and locator. A claim you cannot "
        "support from a listed source must be written as `[NOT_VERIFIED] "
        "<claim>` instead. Never cite a source id or locator that is "
        "not listed above."
    )
    # M6: the style this document must be written in.
    if context.get("style") is not None:
        lines.append(style_service.style_prompt_text(context["style"]))
    # M4/M7: the caller's instruction (e.g. findings-as-instruction
    # from a validation loop). This was previously assembled into the
    # context but never reached the prompt, so a provider REVISE
    # could not act on the findings it was given — fixed here.
    if context.get("instruction"):
        lines.append("Additional instruction: " + str(context["instruction"]))
    return "\n".join(lines)


def _provider_section_prompt(context: dict, title: str, preceding: list[tuple[str, str]]) -> str:
    """Section-scoped provider prompt (M2): the same context as
    ``_provider_prompt`` but asking for ONE section only, with the
    already-finished sections attached as surrounding context so
    the new section continues them instead of restarting the
    document. The citation rule (M3) is identical."""

    node = context["node"]
    lines = [
        f"Document: {node['title']} ({node['document_id']})",
        f"Purpose: {node['purpose']}",
        f"Intended reader: {node['intended_reader']}",
        f"SECTION: {title}",
        "Acceptance criteria: " + "; ".join(node["acceptance_criteria"]),
    ]
    lines.extend(_clause_lines(context))
    lines.extend([
        "",
        "Brief:",
        str(context["brief"]["snapshot"]),
        "",
        "Sources (quoted with locators):",
    ])
    for src in context["sources"]:
        lines.append(f"- [{src['authority']}] {src['title']} ({src['locator']}): {src['text']}")
    if preceding:
        lines.append("")
        lines.append("Already-finished sections of this document (surrounding context — "
                     "continue from them, do not repeat them):")
        for t, b in preceding:
            lines.append(f"## {t}\n\n{b}")
    lines.append("")
    lines.append("Upstream documents:")
    for up in context["upstream"]:
        lines.append(f"- {up['document_id']} v{up['revision_version']}: {up['excerpt']}")
    lines.append("")
    lines.append(
        f"Instructions: write ONLY the section '{title}' as Markdown body "
        "(no YAML front matter, no document title, no other sections). "
        "Mark missing information NEEDS_INPUT; never invent facts, "
        "citations, dates, or people."
    )
    lines.append(
        "Citation rule (M3): attach every factual claim to one of the "
        "sources listed above as `[SOURCE_FACT: <source_id> @ <locator>]` "
        "using that source's exact id and locator. A claim you cannot "
        "support from a listed source must be written as `[NOT_VERIFIED] "
        "<claim>` instead. Never cite a source id or locator that is "
        "not listed above."
    )
    # M6: the style this section must be written in.
    if context.get("style") is not None:
        lines.append(style_service.style_prompt_text(context["style"]))
    # M4/M7: the caller's instruction (same fix as _provider_prompt).
    if context.get("instruction"):
        lines.append("Additional instruction: " + str(context["instruction"]))
    return "\n".join(lines)


def _extract_provider_section_body(content: str, title: str) -> str:
    """Take the section body out of a provider's section response:
    strip front matter if the adapter returned a full document, drop
    a leading ``## <title>`` heading (the assembler adds its own),
    and demote any other ``##`` heading the provider smuggled in to
    ``###`` so resume-time section parsing still sees exactly one
    section per ``##`` heading. Returns the body text (may be empty
    when the provider returned nothing usable — the caller treats an
    empty body as a generation failure, not as a blank section)."""

    _fm, body = local_draft.split_front_matter(content or "")
    lines: list[str] = []
    seen_title_heading = False
    for line in body.splitlines():
        if re.match(r"^##\s+", line):
            if not seen_title_heading and line[3:].strip().lower() == title.lower():
                seen_title_heading = True
                continue
            line = "### " + line[3:]
        lines.append(line)
    return "\n".join(lines).strip()


def _call_provider_with_retry(adapter, prompt: str, *, parameters: dict, job: GenerationJob,
                              db: Session, actor: User | None = None) -> object:
    """Bounded retry for transient provider errors only. Deterministic
    (non-transient) errors raise immediately with no retry.

    P4/P5: every adapter invocation is metered (provider calls +
    latency + tokens) and a successful call writes one
    ``provider_usage`` row in its own transaction — the tokens were
    spent even if the generation that used them later fails. The
    daily token budget is checked by the callers (``_generate_one``,
    ``_generate_section``) BEFORE resolving the adapter, so an
    over-budget project never reaches this function.
    """
    last_error: ProviderError | None = None
    for attempt in range(1, job.max_attempts + 1):
        job.attempts = attempt
        started = time.monotonic()
        try:
            response = adapter.generate(prompt, parameters=parameters)
        except ProviderError as exc:
            observe_provider_call(
                adapter.provider_name, adapter.model_name, "error",
                time.monotonic() - started,
            )
            last_error = exc
            db.commit()  # persist the attempts count before (re)raising
            if not exc.transient or attempt >= job.max_attempts:
                raise
            job.status = GenerationJobStatus.RETRY_QUEUED
            db.commit()
            continue
        observe_provider_call(
            adapter.provider_name, adapter.model_name, "ok",
            time.monotonic() - started, usage=getattr(response, "usage", None),
        )
        provider_usage.record_provider_usage(
            project_id=job.project_id,
            user_id=actor.id if actor is not None else None,
            job_id=job.id,
            provider_name=adapter.provider_name,
            model_name=adapter.model_name,
            usage=getattr(response, "usage", None),
        )
        # R2.6: attribute this spend to the prompt variant whose exact
        # text was used (own transaction, never raises — the tokens
        # were spent even if the generation that used them later
        # fails). Lazy import: prompt_engine calls generate_single,
        # so a module-level import would be circular.
        _variant_key = (job.parameters or {}).get("prompt_variant_key")
        if _variant_key:
            try:
                from app.services import prompt_engine as _prompt_engine

                _prompt_engine.record_variant_use(
                    project_id=job.project_id, variant_key=_variant_key,
                    job_id=job.id, usage=getattr(response, "usage", None))
            except Exception:  # noqa: BLE001 - bookkeeping must never fail generation
                logger.warning(
                    "prompt variant use not recorded for job %s", job.id,
                    exc_info=True)
        return response
    raise last_error  # pragma: no cover - loop always raises or returns


# ---------------------------------------------------------------------------
# One document
# ---------------------------------------------------------------------------

def _save_revision(
    db: Session, *, document: Document, context: dict, job: GenerationJob | None = None,
    mode: GenerationMode, engine: GenerationEngine, content: str, fmt: str,
    instruction: str | None, actor: User, provider: object = None,
    markers: dict | None = None, notes: list | None = None,
    claims: list | None = None, provider_feedback: list | None = None,
) -> DocumentRevision:
    version = (max((r.version for r in document.revisions), default=0) + 1)
    tpl = context.get("template") or {}
    sch = context.get("schema") or {}
    revision = DocumentRevision(
        document_id=document.id, version=version, content=content, format=fmt,
        status=DocumentStatus.DRAFT, generation_mode=mode, generation_engine=engine,
        provider_name=getattr(provider, "provider_name", None) if provider else None,
        provider_model=getattr(provider, "model_name", None) if provider else None,
        provider_request_id=getattr(provider, "provider_request_id", None) if provider else None,
        generation_job_id=job.id if job is not None else None,
        plan_id=context.get("plan_id"), plan_version=context.get("plan_version"),
        # Brief revision id is set below from context["brief_revision_id"]
        # when the context carries it (m9, PR #1: removed the dead
        # expression ``context["brief"]["version"] and None`` here).
        template_id=tpl.get("template_id"), template_version=tpl.get("template_version"),
        schema_id=sch.get("schema_id"), schema_version=sch.get("schema_version"),
        source_refs=context["source_refs"], depends_on=context["depends_on"],
        provenance={
            "generation_mode": "TEMPLATE_DRAFT" if engine == GenerationEngine.TEMPLATE else "PROVIDER_DRAFT",
            "engine": engine.value,
            "markers": markers or {},
            "notes": notes or [],
            "context_log": context.get("context_log") or {},
            "derived_from_revision_id": context.get("derived_from_revision_id"),
            # M3: structured per-claim source record (extract_claims);
            # [] for revisions generated before M3 existed.
            "claims": claims or [],
            # M6: the style this revision was written in (resolved
            # style, so a later reader can reproduce the wording).
            "style": context.get("style") or style_service.DEFAULT_STYLE,
            # M7: provider advisory findings this revision was written
            # against (advisory only — the findings keep their own
            # NOT_VERIFIED status); [] when none were fed in.
            "provider_feedback": provider_feedback or [],
            # R2.6: the exactly-rendered prompt this revision was
            # generated from (variant key + sha of the text), when
            # the caller supplied one — so the call is reproducible
            # byte-for-byte from the variant record.
            "prompt_variant_key": context.get("prompt_variant_key"),
            "prompt_sha256": context.get("prompt_sha256"),
        },
        instruction=instruction,
        created_by_id=actor.id,
    )
    # Brief revision id (UUID) when the context carries it.
    if context.get("brief_revision_id"):
        revision.brief_revision_id = context["brief_revision_id"]
    if isinstance(provider, dict):
        revision.provider_request_id = provider.get("provider_request_id")
    db.add(revision)
    db.flush()
    document.current_revision_id = revision.id
    # A new revision is always DRAFT / unapproved, even if a previous
    # revision was APPROVED (spec 10: approval binds to the exact
    # revision; a new revision after approval is not approved).
    document.status = DocumentStatus.DRAFT
    _audit(db, event_type=AuditEventType.DOCUMENT_REVISION_CREATED, actor=actor,
           project_id=document.project_id, entity_type="document_revision", entity_id=revision.id,
           detail={"document_id": str(document.id), "version": version, "mode": mode.value,
                   "engine": engine.value,
                   **({"job_id": str(job.id)} if job is not None else {})})
    return revision


def _generate_one(
    db: Session, *, project: Project, plan: DocumentPlan, node: DocumentNode,
    actor: User, job: GenerationJob, mode: GenerationMode, engine: GenerationEngine,
    provider_name: str | None, instruction: str | None, section: str | None,
    target_format: str | None, target_revision_id: uuid.UUID | None,
    template_id: uuid.UUID | None, template_version: int | None,
    schema_id: uuid.UUID | None, schema_version: int | None,
    allow_unapproved_plan: bool,
    style: dict | None = None, provider_feedback: list | None = None,
    # R2.6: an exactly-rendered prompt (see prompt_render) to send
    # to the provider instead of _provider_prompt(context), plus the
    # variant it came from (for provenance + usage attribution).
    # Meaningless for the template engine, which assembles its draft
    # from the context, not from a prompt — passing one with
    # engine='template' is a caller error.
    prompt_text: str | None = None, prompt_variant_key: str | None = None,
) -> DocumentRevision:
    """Generate one document revision. Raises DomainError on any
    failure; creates NO revision on failure (callers record the job
    failure)."""
    if plan.status != PlanStatus.APPROVED and not allow_unapproved_plan:
        raise ConflictError(
            f"document plan v{plan.version} is {plan.status.value}, not APPROVED; "
            "generation requires an approved plan (pass "
            "allow_unapproved_plan=true explicitly to generate from a draft plan)"
        )
    document, _created = get_or_create_document(db, project=project, plan=plan, node=node, actor=actor)

    # Resolve template + schema (explicit pin wins, else project >
    # workspace > global precedence).
    template, template_rev = template_service.resolve_template(
        db, project=project, document_type=node.node_type.value,
        template_id=template_id, version=template_version, caller=actor,
    )
    schema_rev = template_service.resolve_schema(
        db, project=project, schema_id=schema_id, version=schema_version,
        name=((template_rev.content or {}).get("schema_name")), caller=actor,
    )
    # Target revision for REVISE-family modes.
    previous = None
    if mode != GenerationMode.CREATE:
        if target_revision_id is not None:
            previous = db.get(DocumentRevision, target_revision_id)
            if previous is None or previous.document_id != document.id:
                raise NotFoundError("target revision not found for this document")
        elif document.current_revision_id is not None:
            previous = db.get(DocumentRevision, document.current_revision_id)
        if previous is None:
            raise ValidationError(f"mode {mode.value} requires an existing document revision to work from")

    context = assemble_context(
        db, project_id=project.id, plan=plan, node=node,
        template_revision=template_rev, schema_revision=schema_rev, instruction=instruction,
    )
    context["plan_id"] = plan.id
    context["plan_version"] = plan.version
    context["brief_revision_id"] = plan.brief_revision_id
    context["derived_from_revision_id"] = str(previous.id) if previous else None
    # M6: resolve the effective style now (explicit call style wins;
    # else, for a REVISE-family call, the style the target revision
    # was written in; else the brief's tone when it names a known
    # tone; else the default) — the template engine and the provider
    # prompts both read it from the context, and _save_revision
    # records it.
    if style is None and previous is not None:
        style = (previous.provenance or {}).get("style")
    context["style"] = style_service.resolve_style(
        style, brief_tone=(context.get("terminology") or {}).get("tone"))
    job.context_log = context["context_log"]

    fmt = "markdown"
    markers: dict = {}
    notes: list = []
    provider_response = None
    if prompt_text is not None and engine != GenerationEngine.PROVIDER:
        raise ValidationError(
            "prompt_text is only meaningful with engine='provider': "
            "the template engine assembles its draft from the context, "
            "not from a prompt")
    if engine == GenerationEngine.PROVIDER:
        # P4: hard stop before any provider spend — checked BEFORE
        # the adapter is resolved, so an over-budget project is
        # refused with rate_limited even when no provider is set up.
        provider_usage.check_token_budget(
            db, project_id=project.id, actor_id=actor.id, job_id=job.id,
        )
        adapter = resolve_adapter(provider_name)  # raises ProviderNotConfiguredError when unset
        # R2.6: an exactly-rendered prompt replaces the assembled
        # one. Its sha + variant key are recorded on the job (so the
        # variant-use hook in _call_provider_with_retry can attribute
        # the spend) and in the revision provenance (via the context).
        prompt = prompt_text if prompt_text is not None else _provider_prompt(context)
        if prompt_text is not None:
            import hashlib as _hashlib

            context["prompt_sha256"] = _hashlib.sha256(
                prompt_text.encode("utf-8")).hexdigest()
            context["prompt_variant_key"] = prompt_variant_key
            job.parameters = {**(job.parameters or {}),
                              "prompt_text_sha256": context["prompt_sha256"],
                              "prompt_variant_key": prompt_variant_key}
            db.flush()
        provider_response = _call_provider_with_retry(
            adapter, prompt,
            parameters={"mode": mode.value, "template": template.name,
                        "template_version": template_rev.version},
            job=job, db=db, actor=actor,
        )
        content = provider_response.content
        # Normalize the provider's front matter to real system values
        # (document/project/title/template/schema/version), so a stored
        # provider revision satisfies section 11 even when the adapter
        # returned placeholder or stale metadata. If the adapter
        # returned a bare body, attach system front matter.
        import yaml as _yaml

        fm, _body = local_draft.split_front_matter(content)
        version_preview = (max((r.version for r in document.revisions), default=0) + 1)
        fm = dict(fm or {})
        fm.update({
            "document_id": node.document_id, "project_id": str(project.id),
            "title": node.title, "version": version_preview, "status": "DRAFT",
            "language": (context.get("terminology") or {}).get("language") or "en",
            "format": "markdown", "template_id": str(template.id),
            "schema_version": schema_rev.version if schema_rev else None,
            "created_at": local_draft._now_iso(), "updated_at": local_draft._now_iso(),
            "source_refs": [r["source_id"] for r in context["source_refs"]],
            "depends_on": [d["document_id"] for d in context["depends_on"]],
            "provenance": "mixed", "generation_mode": "PROVIDER_DRAFT",
        })
        content = "---\n" + _yaml.safe_dump(fm, sort_keys=False, allow_unicode=True) + "---\n\n" + _body
        markers = local_draft._count_markers(content)
        notes = [f"generated by provider {adapter.provider_name}/{adapter.model_name}"]
    else:
        try:
            rendered = local_draft.render_draft(
                context, mode=mode.value, version=(max((r.version for r in document.revisions), default=0) + 1),
                project_id=str(project.id), job_id=str(job.id), instruction=instruction,
                previous_content=previous.content if previous else None,
                previous_revision_id=str(previous.id) if previous else None,
                section=section, target_format=target_format or "markdown",
            )
        except ValueError as exc:
            # Local generator input errors (unknown section, unsupported
            # target format) are deterministic validation failures:
            # 422, no revision, no retry.
            raise ValidationError(str(exc)) from exc
        content = rendered["content"]
        markers = rendered["markers"]
        notes = rendered["notes"]
        fmt = target_format if mode == GenerationMode.TRANSFORM and target_format else "markdown"

    findings = run_post_generation_checks(content, node=node, fmt=fmt, mode=mode)
    failures = [f for f in findings if f["status"] == "FAIL"]
    if failures:
        # Deterministic validation failure: NO revision, NO retry.
        raise ValidationError(
            "generated content failed post-generation checks: "
            + "; ".join(f"{f['rule_id']}: {f['message']}" for f in failures)
        )
    # M3: every revision carries the structured per-claim source
    # record extracted from what was actually generated.
    claims = local_draft.extract_claims(content, source_refs=context["source_refs"])
    revision = _save_revision(
        db, document=document, context=context, job=job, mode=mode, engine=engine,
        content=content, fmt=fmt, instruction=instruction, actor=actor,
        provider=provider_response, markers=markers, notes=notes, claims=claims,
        provider_feedback=provider_feedback,
    )
    job.result_revision_id = revision.id
    return revision


def _fail_job(db: Session, *, job: GenerationJob, actor: User, project_id: uuid.UUID, error: DomainError) -> None:
    job.status = GenerationJobStatus.FAILED
    job.error_code = error.code
    job.error_message = error.message
    job.finished_at = _utcnow()
    _audit(db, event_type=AuditEventType.GENERATION_FAILED, actor=actor, project_id=project_id,
           entity_type="generation_job", entity_id=job.id,
           detail={"error_code": error.code, "message": error.message, "attempts": job.attempts})
    db.commit()
    # P3: a SINGLE job's terminal state is now pushed (P2) like a
    # batch job's — before this, only polling could see it, because
    # the batch choke point in _run_batch_sync never runs for singles.
    job_events.publish_terminal_event(job)


def _succeed_job(db: Session, *, job: GenerationJob, actor: User, project_id: uuid.UUID) -> None:
    job.status = GenerationJobStatus.SUCCEEDED
    job.finished_at = _utcnow()
    _audit(db, event_type=AuditEventType.GENERATION_SUCCEEDED, actor=actor, project_id=project_id,
           entity_type="generation_job", entity_id=job.id,
           detail={"result_revision_id": str(job.result_revision_id) if job.result_revision_id else None,
                   "attempts": job.attempts})
    db.commit()
    # P3: see _fail_job — SINGLE jobs publish their terminal event too.
    job_events.publish_terminal_event(job)


# ---------------------------------------------------------------------------
# P3: synchronous runs behind a timeout guard
# ---------------------------------------------------------------------------

def _error_from_job(job: GenerationJob) -> DomainError:
    """Rebuild the caller's error from a finished job row (the row
    stores code + message, not the HTTP status). Used when a guarded
    run finished between the timeout and the caller's re-read: the
    caller reports the real outcome instead of a stale background."""
    code = job.error_code or "generation_failed"
    return DomainError(
        job.error_message or f"generation failed ({code})",
        code=code, status_code=_JOB_ERROR_STATUSES.get(code, 500),
    )


def _mark_backgrounded(db: Session, *, job: GenerationJob) -> GenerationJob:
    """Mark a still-RUNNING job as backgrounded: the calling
    transport stopped waiting, the worker thread keeps the job. Only
    the ``parameters`` column is written, so a status the thread
    committed concurrently is never clobbered. Returns the refreshed job."""
    db.refresh(job)
    if job.status in (GenerationJobStatus.SUCCEEDED, GenerationJobStatus.FAILED,
                      GenerationJobStatus.PAUSED, GenerationJobStatus.CANCELLED):
        return job
    params = dict(job.parameters or {})
    params["backgrounded"] = True
    job.parameters = params
    db.commit()
    db.refresh(job)
    return job


def _fail_stuck_job(db: Session, *, job_id: uuid.UUID, error: Exception) -> None:
    """Last resort for a background thread that raised outside the
    per-item handling: mark the job FAILED (``worker_error``) instead
    of leaving it RUNNING forever — a FAILED job can be resumed, a
    stuck RUNNING one cannot. Best-effort; never raises."""
    try:
        db.rollback()
        job = db.get(GenerationJob, job_id)
        if job is None or job.status != GenerationJobStatus.RUNNING:
            return
        job.status = GenerationJobStatus.FAILED
        job.error_code = "worker_error"
        job.error_message = f"background sync run failed: {error}"
        job.finished_at = _utcnow()
        db.commit()
        job_events.publish_terminal_event(job)
    except Exception:
        logger.exception("could not fail stuck job %s", job_id)
    logger.exception("background sync run of job %s failed", job_id)


def _sync_dead_letter(job_id: uuid.UUID, exc: Exception) -> None:
    """Dead-letter a sync-path job from its thread (R1.4).

    Own session (the thread's may be broken after the exception); a
    cancelled / paused / terminal job is never dead-lettered. The
    dead-letter row + ``WORKER_ATTEMPTS_EXHAUSTED`` code +
    ``JOB_DEAD_LETTERED`` audit match the worker path exactly.
    """
    with SessionLocal() as fresh:
        job = fresh.get(GenerationJob, job_id)
        if job is None:
            return
        row = redelivery.dead_letter_job_now(fresh, job=job, error=exc)
        if row is None:
            return
        fresh.commit()
        job_events.publish_job_event("job.dead_lettered", job)


def _clear_stale_sync_error(db: Session, job_id: uuid.UUID) -> None:
    """Clear retry error fields after a sync-path job succeeds (R1.4).

    ``record_sync_retry`` stamps error_code/error_message on the
    failed attempt; the success paths never clear them, so a job that
    fails once and then succeeds would keep a stale ``worker_error``
    on its SUCCEEDED row. A SUCCEEDED job must not carry an error.
    """
    job = db.get(GenerationJob, job_id)
    if job is None or job.status != GenerationJobStatus.SUCCEEDED:
        return
    if (job.error_code is None and job.error_message is None
            and job.next_retry_at is None):
        return
    job.error_code = None
    job.error_message = None
    job.next_retry_at = None
    db.commit()


def _run_batch_job_thread(job_id: uuid.UUID) -> None:
    """Thread entry for a guarded BATCH sync run: own session, the
    exact worker entry point (``run_batch_job``) — pause / resume /
    checkpoint semantics are identical to the worker's. R1.4: the run
    gets the same retry / dead-letter semantics as the Redis path —
    an unexpected exception retries in-process
    (``worker_max_attempts``, ``worker_backoff_seconds``) instead of
    failing the job at once, and exhausts into the dead-letter table
    directly (there is no Redis queue to schedule a retry through on
    the sync path). A job cancelled / paused mid-run is never
    resurrected by a retry or dead-lettered. Any exception escaping
    the wrapper marks the job FAILED (never leaves it RUNNING)."""
    db = SessionLocal()
    try:
        def _on_retry(attempt: int, delay: float, exc: Exception) -> None:
            # The session may be broken after the exception: roll
            # back first, then record the retry (RETRY_QUEUED +
            # next_retry_at + JOB_RETRIED audit) so the next attempt
            # can claim the job again.
            db.rollback()
            job = db.get(GenerationJob, job_id)
            if job is None:
                return
            redelivery.record_sync_retry(
                db, job=job, attempt=attempt, delay_seconds=delay, error=exc)
            db.commit()

        def _on_dead_letter(dead_job_id: uuid.UUID, attempts: int,
                            exc: Exception) -> None:
            _sync_dead_letter(dead_job_id, exc)

        execute_sync_with_redelivery(
            lambda: run_batch_job(db, job_id=job_id),
            job_id=str(job_id),
            max_attempts=settings.worker_max_attempts,
            backoff_seconds=settings.worker_backoff,
            on_retry=_on_retry,
            on_dead_letter=_on_dead_letter,
        )
        _clear_stale_sync_error(db, job_id)
    except Exception as exc:  # noqa: BLE001 - a stuck RUNNING job is worse
        _fail_stuck_job(db, job_id=job_id, error=exc)
    finally:
        db.close()


def _run_single_job_thread(job_id: uuid.UUID) -> None:
    """Thread entry for a guarded SINGLE sync run: own session, the
    job row is the whole call (mode / instruction / pins live in the
    row + parameters, like the worker reconstructs a batch job).
    R1.4: same retry / dead-letter semantics as the batch sync path —
    an unexpected exception retries in-process and exhausts into the
    dead-letter table. One difference from batches: the job stays
    RUNNING across retries (``reset_status=False``) — a single job is
    never claimed by the worker, so parking it as RETRY_QUEUED would
    strand it. Any exception escaping the wrapper marks the job
    FAILED (never leaves it RUNNING)."""
    db = SessionLocal()
    try:
        def _attempt() -> None:
            job = db.get(GenerationJob, job_id)
            if job is None:
                return
            plan = db.get(DocumentPlan, job.plan_id) if job.plan_id else None
            project = db.get(Project, job.project_id)
            actor = db.get(User, job.created_by_id)
            if plan is None or project is None or actor is None:
                job.status = GenerationJobStatus.FAILED
                job.error_code = "worker_error"
                job.error_message = "single job's plan, project, or creator no longer exists"
                job.finished_at = _utcnow()
                db.commit()
                job_events.publish_terminal_event(job)
                return
            node = next((n for n in plan.nodes if n.node_id == job.node_ids[0]), None)
            if node is None:
                job.status = GenerationJobStatus.FAILED
                job.error_code = "worker_error"
                job.error_message = "single job's plan node no longer exists"
                job.finished_at = _utcnow()
                db.commit()
                job_events.publish_terminal_event(job)
                return
            params = job.parameters or {}
            # The exact project state the creation call saw (stored in
            # parameters by _create_single_job); the plan-status
            # reconstruction is only a fallback for rows written before
            # this field existed.
            try:
                previous_state = ProjectState(params["previous_state"])
            except (KeyError, ValueError):
                previous_state = (ProjectState.PLAN_APPROVED if plan.status == PlanStatus.APPROVED
                                  else ProjectState.PLAN_DRAFT)
            _run_single_job(
                db, job=job, project=project, plan=plan, node=node, actor=actor,
                mode=job.mode, engine=job.engine, provider_name=job.provider_name,
                instruction=job.instruction,
                section=params.get("section"), target_format=params.get("target_format"),
                target_revision_id=uuid.UUID(params["target_revision_id"])
                if params.get("target_revision_id") else None,
                template_id=uuid.UUID(params["template_id"]) if params.get("template_id") else None,
                template_version=params.get("template_version"),
                schema_id=uuid.UUID(params["schema_id"]) if params.get("schema_id") else None,
                schema_version=params.get("schema_version"),
                allow_unapproved_plan=bool(params.get("allow_unapproved_plan", False)),
                style=params.get("style"), provider_feedback=params.get("provider_feedback"),
                previous_state=previous_state,
                # R2.6: the guard thread reconstructs the exact prompt
                # from the job row (stored whole by _create_single_job).
                prompt_text=params.get("prompt_text"),
                prompt_variant_key=params.get("prompt_variant_key"),
            )

        def _on_retry(attempt: int, delay: float, exc: Exception) -> None:
            # Roll back the broken session first, then record the
            # retry (error + next_retry_at + JOB_RETRIED audit) while
            # keeping the job RUNNING — nothing else runs singles.
            db.rollback()
            job = db.get(GenerationJob, job_id)
            if job is None:
                return
            redelivery.record_sync_retry(
                db, job=job, attempt=attempt, delay_seconds=delay, error=exc,
                reset_status=False)
            db.commit()

        def _on_dead_letter(dead_job_id: uuid.UUID, attempts: int,
                            exc: Exception) -> None:
            _sync_dead_letter(dead_job_id, exc)

        execute_sync_with_redelivery(
            _attempt,
            job_id=str(job_id),
            max_attempts=settings.worker_max_attempts,
            backoff_seconds=settings.worker_backoff,
            on_retry=_on_retry,
            on_dead_letter=_on_dead_letter,
        )
        _clear_stale_sync_error(db, job_id)
    except Exception as exc:  # noqa: BLE001 - see _run_batch_job_thread
        _fail_stuck_job(db, job_id=job_id, error=exc)
    finally:
        db.close()


def _run_batch_sync_guarded(db: Session, *, job: GenerationJob) -> GenerationJob:
    """Run a BATCH job's synchronous execution in a worker thread,
    waiting at most ``mcp_sync_generation_timeout_seconds``. Returns
    the job refreshed from the database: terminal when the run
    finished in time, RUNNING + ``parameters.backgrounded=true``
    when the thread is still working — the thread finishes the job
    in-process and the caller polls ``get_job``. The job row MUST be
    committed before calling this (the thread loads it fresh)."""
    timeout = settings.mcp_sync_generation_timeout_seconds
    future = _SYNC_EXECUTOR.submit(_run_batch_job_thread, job.id)
    try:
        future.result(timeout=timeout)
    except concurrent.futures.TimeoutError:
        pass  # the thread keeps the job; result below
    db.refresh(job)
    if job.status in (GenerationJobStatus.SUCCEEDED, GenerationJobStatus.FAILED,
                      GenerationJobStatus.PAUSED, GenerationJobStatus.CANCELLED):
        return job
    if job.status == GenerationJobStatus.QUEUED:
        # The guard thread is this job's worker: report RUNNING, like
        # _run_batch_sync does first. Without this, a timeout of 0
        # (or a thread not yet scheduled) returns the job still
        # QUEUED with backgrounded=true — which reads as "waiting
        # for a worker" when a thread is already committed to it.
        job.status = GenerationJobStatus.RUNNING
        db.commit()
        db.refresh(job)
        if job.status in (GenerationJobStatus.SUCCEEDED, GenerationJobStatus.FAILED,
                          GenerationJobStatus.PAUSED, GenerationJobStatus.CANCELLED):
            return job
    return _mark_backgrounded(db, job=job)


def _create_single_job(
    db: Session, *, project: Project, plan: DocumentPlan, node: DocumentNode,
    actor: User, mode: GenerationMode, engine: GenerationEngine,
    provider_name: str | None, instruction: str | None,
    section: str | None, target_format: str | None,
    target_revision_id: uuid.UUID | None,
    template_id: uuid.UUID | None, template_version: int | None,
    schema_id: uuid.UUID | None, schema_version: int | None,
    allow_unapproved_plan: bool, style: dict | None,
    provider_feedback: list | None,
    # R2.6: an exactly-rendered prompt (stored whole in parameters
    # so the guard thread reconstructs the call exactly).
    prompt_text: str | None = None, prompt_variant_key: str | None = None,
) -> tuple[GenerationJob, ProjectState]:
    """Create the SINGLE job row (RUNNING) + GENERATION_STARTED audit
    and mark the project GENERATING. Committed on return — a guard
    thread may load the row immediately after. The row carries the
    whole call (mode / pins / provider feedback in ``parameters``),
    so the thread reconstructs it exactly like the worker does for a
    batch job."""
    previous_state = project.state
    job = GenerationJob(
        project_id=project.id, kind=GenerationJobKind.SINGLE, mode=mode,
        status=GenerationJobStatus.RUNNING, engine=engine,
        provider_name=provider_name, plan_id=plan.id,
        node_ids=[node.node_id],
        items=[{"node_id": node.node_id, "document_id": node.document_id,
                "status": "RUNNING", "revision_id": None, "revision_version": None,
                "error": None, "attempts": 0}],
        parameters={"allow_unapproved_plan": allow_unapproved_plan,
                    "section": section, "target_format": target_format,
                    "target_revision_id": str(target_revision_id) if target_revision_id else None,
                    "template_id": str(template_id) if template_id else None,
                    "template_version": template_version,
                    "schema_id": str(schema_id) if schema_id else None,
                    "schema_version": schema_version,
                    "style": style, "provider_feedback": provider_feedback,
                    # R2.6: an exactly-rendered prompt for the provider
                    # (None = assemble from context as before).
                    "prompt_text": prompt_text,
                    "prompt_variant_key": prompt_variant_key,
                    # P3: the guard thread restores exactly this state.
                    "previous_state": previous_state.value},
        instruction=instruction, attempts=0,
        max_attempts=settings.generation_max_attempts,
        created_by_id=actor.id, started_at=_utcnow(),
    )
    db.add(job)
    db.flush()
    _audit(db, event_type=AuditEventType.GENERATION_STARTED, actor=actor, project_id=project.id,
           entity_type="generation_job", entity_id=job.id,
           detail={"kind": "SINGLE", "mode": mode.value, "engine": engine.value, "node_id": node.node_id})
    if project.state != ProjectState.ARCHIVED:
        project.state = ProjectState.GENERATING
    db.commit()
    return job, previous_state


def _run_single_job(
    db: Session, *, job: GenerationJob, project: Project, plan: DocumentPlan,
    node: DocumentNode, actor: User, mode: GenerationMode,
    engine: GenerationEngine, provider_name: str | None,
    instruction: str | None, section: str | None, target_format: str | None,
    target_revision_id: uuid.UUID | None,
    template_id: uuid.UUID | None, template_version: int | None,
    schema_id: uuid.UUID | None, schema_version: int | None,
    allow_unapproved_plan: bool, style: dict | None,
    provider_feedback: list | None, previous_state: ProjectState,
    prompt_text: str | None = None, prompt_variant_key: str | None = None,
) -> tuple[DocumentRevision | None, DomainError | None]:
    """Run one single-document generation against an existing job
    row. Returns (revision, error): on failure ``revision`` is None
    and ``error`` carries the failure (the job row is FAILED and
    committed). Never raises for a generation failure."""
    try:
        revision = _generate_one(
            db, project=project, plan=plan, node=node, actor=actor, job=job,
            mode=mode, engine=engine, provider_name=provider_name, instruction=instruction,
            section=section, target_format=target_format, target_revision_id=target_revision_id,
            template_id=template_id, template_version=template_version,
            schema_id=schema_id, schema_version=schema_version,
            allow_unapproved_plan=allow_unapproved_plan,
            style=style, provider_feedback=provider_feedback,
            prompt_text=prompt_text, prompt_variant_key=prompt_variant_key,
        )
    except DomainError as exc:
        db.rollback()
        # The rollback above discards the in-flight job row state; reload it.
        job = db.get(GenerationJob, job.id)
        _fail_job(db, job=job, actor=actor, project_id=project.id, error=exc)
        if project.state == ProjectState.GENERATING:
            project.state = previous_state
            db.commit()
        return None, exc
    job.items = [{**job.items[0], "status": "SUCCEEDED",
                  "revision_id": str(revision.id), "revision_version": revision.version,
                  "attempts": job.attempts}]
    _succeed_job(db, job=job, actor=actor, project_id=project.id)
    if project.state == ProjectState.GENERATING:
        project.state = previous_state
        db.commit()
    db.refresh(job)
    return revision, None


def generate_single(
    db: Session, *, project: Project, plan: DocumentPlan, node: DocumentNode,
    actor: User, mode: GenerationMode = GenerationMode.CREATE,
    engine: GenerationEngine = GenerationEngine.TEMPLATE,
    provider_name: str | None = None, instruction: str | None = None,
    section: str | None = None, target_format: str | None = None,
    target_revision_id: uuid.UUID | None = None,
    template_id: uuid.UUID | None = None, template_version: int | None = None,
    schema_id: uuid.UUID | None = None, schema_version: int | None = None,
    allow_unapproved_plan: bool = False,
    style: dict | None = None, provider_feedback: list | None = None,
    run_async: bool | None = None,
    # R2.6: an exactly-rendered prompt (see prompt_render) to send
    # to the provider instead of the assembled context prompt, plus
    # the variant it came from. A prompt without a variant key is an
    # ad-hoc prompt (recorded by sha only); a key without a prompt
    # is a caller error.
    prompt_text: str | None = None, prompt_variant_key: str | None = None,
) -> tuple[GenerationJob, DocumentRevision | None, DomainError | None]:
    """Run one single-document generation. Returns (job, revision,
    error).

    P3 — async-first (``run_async=None`` follows the queue, like
    ``generate_batch``): with a Redis queue available the work is a
    QUEUED BATCH job for the one node (mode / section / target
    revision / style / provider feedback travel in
    ``job.parameters``; the worker runs it) and this call returns
    ``(job, None, None)`` immediately — poll ``get_job``. With
    ``run_async=True`` an enqueue failure falls back to the
    synchronous run below, exactly like ``generate_batch``.

    The synchronous run executes in a worker thread with its own
    session and is waited on for at most
    ``mcp_sync_generation_timeout_seconds``: past the timeout this
    returns ``(job RUNNING, None, None)`` with
    ``job.parameters.backgrounded=true`` — the thread finishes the
    job in-process and the caller polls ``get_job``. A job that
    finished between the timeout and the re-read is reported by its
    real outcome, never as backgrounded. On failure ``revision`` is
    None and ``error`` carries the failure (the job row is FAILED
    and committed). Never raises for a generation failure — the
    route maps the returned error to HTTP. Callers that need the
    revision in the same call (REST, self-validation, provider
    feedback) pass ``run_async=False``.

    P3/P4 — an ALREADY-exhausted provider token budget is refused
    synchronously, before any job is queued or any provider is
    resolved: the call returns ``(job FAILED, None, rate_limited)``
    exactly as the pre-P3 sync path behaved. Only the
    already-exhausted case is refused here — queueing a job that
    can only fail the same way would waste a worker delivery and
    hide the refusal behind a poll. A budget that runs out
    mid-generation is still enforced by the in-run check in
    ``_generate_one`` (worker or guard thread)."""
    if prompt_variant_key is not None and prompt_text is None:
        raise ValidationError(
            "prompt_variant_key requires prompt_text: a variant key "
            "without the exact prompt text it names cannot be executed")
    if engine == GenerationEngine.PROVIDER:
        # P3/P4 pre-flight: the budget check is a cheap DB read and
        # makes no provider call — see provider_usage docstring.
        try:
            provider_usage.check_token_budget(
                db, project_id=project.id, actor_id=actor.id)
        except DomainError as exc:
            job, previous_state = _create_single_job(
                db, project=project, plan=plan, node=node, actor=actor,
                mode=mode, engine=engine, provider_name=provider_name,
                instruction=instruction, section=section,
                target_format=target_format,
                target_revision_id=target_revision_id,
                template_id=template_id, template_version=template_version,
                schema_id=schema_id, schema_version=schema_version,
                allow_unapproved_plan=allow_unapproved_plan,
                style=style, provider_feedback=provider_feedback,
                prompt_text=prompt_text, prompt_variant_key=prompt_variant_key,
            )
            _fail_job(db, job=job, actor=actor, project_id=project.id,
                      error=exc)
            if project.state == ProjectState.GENERATING:
                project.state = previous_state
                db.commit()
            return job, None, exc
    async_mode = run_async if run_async is not None else job_queue.queue_available()
    if async_mode:
        job, _previous_state = _create_batch_job(
            db, project=project, plan=plan, actor=actor, node_ids=[node.node_id],
            engine=engine, provider_name=provider_name, instruction=instruction,
            template_id=template_id, template_version=template_version,
            mode=mode, section=section, target_format=target_format,
            target_revision_id=target_revision_id, provider_feedback=provider_feedback,
            allow_unapproved_plan=allow_unapproved_plan, style=style,
            prompt_text=prompt_text, prompt_variant_key=prompt_variant_key,
        )
        if job_queue.enqueue_job(
            job.id, job.project_id,
            priority=priority_queue.priority_for_job(job),
        ):
            db.refresh(job)
            return job, None, None
        # Enqueue failed after the availability check: fall through
        # to the synchronous run below (same fallback as generate_batch).
    job, previous_state = _create_single_job(
        db, project=project, plan=plan, node=node, actor=actor,
        mode=mode, engine=engine, provider_name=provider_name, instruction=instruction,
        section=section, target_format=target_format, target_revision_id=target_revision_id,
        template_id=template_id, template_version=template_version,
        schema_id=schema_id, schema_version=schema_version,
        allow_unapproved_plan=allow_unapproved_plan,
        style=style, provider_feedback=provider_feedback,
        prompt_text=prompt_text, prompt_variant_key=prompt_variant_key,
    )
    future = _SYNC_EXECUTOR.submit(_run_single_job_thread, job.id)
    try:
        future.result(timeout=settings.mcp_sync_generation_timeout_seconds)
    except concurrent.futures.TimeoutError:
        pass  # the thread keeps the job; the outcome is read below
    db.refresh(job)
    if job.status == GenerationJobStatus.SUCCEEDED:
        revision = (db.get(DocumentRevision, job.result_revision_id)
                    if job.result_revision_id else None)
        return job, revision, None
    if job.status == GenerationJobStatus.FAILED:
        return job, None, _error_from_job(job)
    # Still RUNNING (PAUSED/CANCELLED keep their own status and are
    # never marked backgrounded): the thread finishes it in-process.
    return _mark_backgrounded(db, job=job), None, None


# ---------------------------------------------------------------------------
# Batch generation (dependency-ordered, checkpointed)
# ---------------------------------------------------------------------------

def _create_batch_job(
    db: Session, *, project: Project, plan: DocumentPlan, actor: User,
    node_ids: list[str] | None = None, engine: GenerationEngine = GenerationEngine.TEMPLATE,
    provider_name: str | None = None, instruction: str | None = None,
    template_id: uuid.UUID | None = None, template_version: int | None = None,
    stop_after: int | None = None, allow_unapproved_plan: bool = False,
    style: dict | None = None,
    # P3: a single-document generation is a one-node BATCH job — the
    # worker reconstructs the whole call from these (mode / section /
    # target revision / provider feedback); plain batches leave them
    # at their defaults (CREATE, no section, no target, no feedback).
    mode: GenerationMode = GenerationMode.CREATE,
    section: str | None = None, target_format: str | None = None,
    target_revision_id: uuid.UUID | None = None,
    provider_feedback: list | None = None,
    # R2.6: an exactly-rendered prompt for a one-node job (only
    # generate_single passes one — plain batches leave it None).
    prompt_text: str | None = None, prompt_variant_key: str | None = None,
) -> tuple[GenerationJob, ProjectState]:
    """Validate the batch and persist the job row in status QUEUED
    (all items PENDING). Returns (job, previous project state). The
    caller decides whether the job runs now (synchronous in-process)
    or is handed to the Redis worker; the project is marked
    GENERATING from creation until the run finishes either way."""
    if plan.status != PlanStatus.APPROVED and not allow_unapproved_plan:
        raise ConflictError(
            f"document plan v{plan.version} is {plan.status.value}, not APPROVED; "
            "batch generation requires an approved plan (pass "
            "allow_unapproved_plan=true explicitly to generate from a draft plan)"
        )
    nodes_by_id = {n.node_id: n for n in plan.nodes}
    selected = [nodes_by_id[nid] for nid in (node_ids or [n.node_id for n in plan.nodes])
                if nid in nodes_by_id]
    missing = sorted(set(node_ids or []) - set(nodes_by_id))
    if missing:
        raise NotFoundError(f"node(s) not found in plan v{plan.version}: {', '.join(missing)}")
    order = topological_order(list(plan.nodes), list(plan.dependencies))
    ordered = [nid for nid in order if nid in {n.node_id for n in selected}]
    previous_state = project.state
    job = GenerationJob(
        project_id=project.id, kind=GenerationJobKind.BATCH, mode=mode,
        status=GenerationJobStatus.QUEUED, engine=engine, provider_name=provider_name,
        plan_id=plan.id, node_ids=ordered,
        items=[{"node_id": nid, "document_id": nodes_by_id[nid].document_id,
                "status": "PENDING", "revision_id": None, "revision_version": None,
                "error": None, "attempts": 0} for nid in ordered],
        parameters={"allow_unapproved_plan": allow_unapproved_plan,
                    "stop_after": stop_after,
                    "template_id": str(template_id) if template_id else None,
                    "template_version": template_version,
                    "style": style,
                    # P3: the single-generation call, for the worker.
                    "mode": mode.value, "section": section,
                    "target_format": target_format,
                    "target_revision_id": str(target_revision_id) if target_revision_id else None,
                    "provider_feedback": provider_feedback,
                    # R2.6: an exactly-rendered prompt (one-node jobs
                    # only; None for plain batches).
                    "prompt_text": prompt_text,
                    "prompt_variant_key": prompt_variant_key},
        instruction=instruction, attempts=0,
        max_attempts=settings.generation_max_attempts,
        created_by_id=actor.id, started_at=_utcnow(),
    )
    db.add(job)
    db.flush()
    _audit(db, event_type=AuditEventType.GENERATION_STARTED, actor=actor, project_id=project.id,
           entity_type="generation_job", entity_id=job.id,
           detail={"kind": "BATCH", "mode": mode.value, "engine": engine.value, "node_ids": ordered})
    if project.state != ProjectState.ARCHIVED:
        project.state = ProjectState.GENERATING
    db.commit()
    return job, previous_state


def _run_batch_sync(
    db: Session, *, job: GenerationJob, project: Project, plan: DocumentPlan,
    actor: User, engine: GenerationEngine, provider_name: str | None,
    instruction: str | None, template_id: uuid.UUID | None, template_version: int | None,
    stop_after: int | None, allow_unapproved_plan: bool,
    previous_state: ProjectState, style: dict | None = None,
    prompt_text: str | None = None, prompt_variant_key: str | None = None,
) -> GenerationJob:
    """Run a batch job synchronously in the current process."""
    job.status = GenerationJobStatus.RUNNING
    db.commit()
    _run_batch_items(db, job=job, project=project, plan=plan, actor=actor,
                     engine=engine, provider_name=provider_name, instruction=instruction,
                     template_id=template_id, template_version=template_version,
                     stop_after=stop_after, allow_unapproved_plan=allow_unapproved_plan,
                     previous_state=previous_state, style=style,
                     prompt_text=prompt_text, prompt_variant_key=prompt_variant_key)
    db.refresh(job)
    # Single choke point for terminal events: sync runs, worker runs
    # and resumes all funnel through here (P2 push; best-effort).
    job_events.publish_terminal_event(job)
    return job


def generate_batch(
    db: Session, *, project: Project, plan: DocumentPlan, actor: User,
    node_ids: list[str] | None = None, engine: GenerationEngine = GenerationEngine.TEMPLATE,
    provider_name: str | None = None, instruction: str | None = None,
    template_id: uuid.UUID | None = None, template_version: int | None = None,
    stop_after: int | None = None, allow_unapproved_plan: bool = False,
    run_async: bool | None = None, style: dict | None = None,
) -> GenerationJob:
    """Create a batch job and run it. When a Redis queue is available
    (``REDIS_URL`` set and reachable, or ``run_async=True``) the job
    is left QUEUED and its id is enqueued for ``python -m app.worker``;
    the caller polls ``GET /jobs/{id}`` for progress. Otherwise — no
    Redis, Redis unreachable, or ``run_async=False`` — the job runs
    synchronously in-process with a checkpoint commit after every
    document, exactly as before, behind the P3 timeout guard: past
    ``mcp_sync_generation_timeout_seconds`` the call returns the
    still-RUNNING job (``parameters.backgrounded=true``) instead of
    blocking, and the thread finishes it in-process. An enqueue that
    fails after the availability check also falls back to the
    synchronous run, so a batch request never fails because Redis
    died mid-request.
    Returns the job (QUEUED in worker mode; SUCCEEDED / FAILED /
    PAUSED — or RUNNING-backgrounded — in synchronous mode). Validation errors (unapproved plan,
    unknown node, dependency cycle) still raise before any job row
    is created, in both modes."""
    async_mode = run_async if run_async is not None else job_queue.queue_available()
    job, previous_state = _create_batch_job(
        db, project=project, plan=plan, actor=actor, node_ids=node_ids,
        engine=engine, provider_name=provider_name, instruction=instruction,
        template_id=template_id, template_version=template_version,
        stop_after=stop_after, allow_unapproved_plan=allow_unapproved_plan,
        style=style,
    )
    if async_mode and job_queue.enqueue_job(
        job.id, job.project_id,
        priority=priority_queue.priority_for_job(job),
    ):
        db.refresh(job)
        return job
    # No queue (or the enqueue failed): run in-process behind the P3
    # timeout guard instead of blocking the caller indefinitely.
    return _run_batch_sync_guarded(db, job=job)


def claim_job_for_worker(db: Session, *, job_id: uuid.UUID) -> GenerationJob | None:
    """Atomically claim a QUEUED/RETRY_QUEUED batch job for this worker
    (R1.1): one ``UPDATE ... WHERE status IN (...) RETURNING`` moves
    the job to RUNNING, counts the delivery (``worker_attempts``) and
    stamps ``started_at``. Returns the claimed job, or None when
    another worker already claimed it — or the job is paused,
    cancelled, terminal, non-batch, or missing. The single statement
    is the whole guarantee: two workers racing for the same job id
    get exactly one row back, so a job is never double-run — even when
    its id was enqueued twice, or a retry was promoted while the first
    delivery still runs. A stale ``next_retry_at`` is cleared on
    claim; the redelivery decision recomputes it if this delivery
    fails."""
    stmt = (
        update(GenerationJob)
        .where(
            GenerationJob.id == job_id,
            GenerationJob.kind == GenerationJobKind.BATCH,
            GenerationJob.status.in_([
                GenerationJobStatus.QUEUED, GenerationJobStatus.RETRY_QUEUED,
            ]),
        )
        .values(
            status=GenerationJobStatus.RUNNING,
            worker_attempts=GenerationJob.worker_attempts + 1,
            started_at=_utcnow(),
            next_retry_at=None,
        )
        .returning(GenerationJob)
    )
    job = db.execute(
        stmt, execution_options={"synchronize_session": False},
    ).scalars().first()
    db.commit()
    return job


# ---------------------------------------------------------------------------
# M8: progress reporting + cancellation hooks
# ---------------------------------------------------------------------------
# The tracker lives in ``app.mcp.progress``; importing it at module top
# would be circular (``app.mcp.__init__`` imports ``app.mcp.server``,
# which imports this module), so the helpers below import it lazily.
# Every hook is fail-safe: progress is observability, and a tracker or
# Redis failure must never fail the generation itself.

def _m8_tracker():
    from app.mcp.progress import progress_tracker
    return progress_tracker


def _m8_start_or_resume(job_id: uuid.UUID, document_ids: list[str], total_units: int | None = None) -> None:
    """(Re)start progress tracking for one worker run.

    A snapshot from a previous SUCCEEDED/FAILED run is stale — restart
    it. A RUNNING snapshot (resume / retry) is kept so progress is not
    reset, and a CANCELLED snapshot is kept so the loop's cancel check
    fires on the first iteration instead of silently restarting a
    cancelled job.
    """
    try:
        tracker = _m8_tracker()
        snap = tracker.get_progress(str(job_id))
        if snap is None or snap.status in ("SUCCEEDED", "FAILED"):
            tracker.start_job(str(job_id), document_ids=document_ids, total_units=total_units)
    except Exception:
        logger.warning("m8 progress start failed for job %s", job_id, exc_info=True)


def _m8_is_cancelled(job_id: uuid.UUID) -> bool:
    """Has this job been cancelled via the progress tracker? Fail-open
    (False) on any tracker error — the DB cancel flag in the same
    condition is the other half of the check."""
    try:
        return _m8_tracker().is_cancelled(str(job_id))
    except Exception:
        logger.warning("m8 cancel check failed for job %s", job_id, exc_info=True)
        return False


def _m8_report(job_id: uuid.UUID, **kwargs) -> None:
    """Report one progress step. Never raises (see module note)."""
    try:
        _m8_tracker().report_progress(str(job_id), **kwargs)
    except Exception:
        logger.warning("m8 progress report failed for job %s", job_id, exc_info=True)


def _m8_mark_failed(job_id: uuid.UUID) -> None:
    """Mark a tracked job FAILED so get_progress stays truthful.
    Never raises."""
    try:
        _m8_tracker().mark_failed(str(job_id))
    except Exception:
        logger.warning("m8 mark-failed failed for job %s", job_id, exc_info=True)


def run_batch_job(db: Session, *, job_id: uuid.UUID) -> GenerationJob | None:
    """Worker entry point: run one queued batch job to completion
    (or to PAUSED/FAILED) in this process. Returns the job, or None
    when no such job row exists. The job is claimed atomically first
    (``claim_job_for_worker``): a lost claim means another worker is
    already running it, or it was paused/cancelled/finished before we
    got to it — it is left untouched, and pause/cancel stay effective
    even if the worker dequeues the id afterwards. A job whose plan,
    project, or creator is gone is marked FAILED (``worker_error``)
    rather than crashing the worker. Crash note: an item left RUNNING
    by a worker that died mid-document is retried on requeue and may
    produce a second DRAFT revision for that document (both DRAFT and
    unapproved; a human approves one) — the checkpoint only covers
    completed documents."""
    job = claim_job_for_worker(db, job_id=job_id)
    if job is None:
        # Lost the claim (or the job is gone): return the row as it
        # stands — or None when no such row exists — without touching
        # it. The owning worker, pause, or cancel decides its fate.
        return db.get(GenerationJob, job_id)
    # R2.3: an impact job has no plan — dispatch on the marker FIRST,
    # before the plan check below would fail it as plan-less.
    if (job.parameters or {}).get("template_impact"):
        from app.services import template_impact

        return template_impact.run_impact_job(db, job=job)
    plan = db.get(DocumentPlan, job.plan_id) if job.plan_id else None
    project = db.get(Project, job.project_id)
    actor = db.get(User, job.created_by_id)
    if plan is None or project is None or actor is None:
        job.status = GenerationJobStatus.FAILED
        job.error_code = "worker_error"
        job.error_message = "batch job's plan, project, or creator no longer exists"
        job.finished_at = _utcnow()
        db.commit()
        db.refresh(job)
        job_events.publish_terminal_event(job)  # early branch: bypasses _run_batch_sync
        return job
    params = job.parameters or {}
    previous_state = (ProjectState.PLAN_APPROVED if plan.status == PlanStatus.APPROVED
                      else ProjectState.PLAN_DRAFT)
    # The delivery was already counted by the claim
    # (``worker_attempts`` = deliveries started, committed before the
    # run so it survives even if the run itself raises mid-document);
    # the redelivery decision (``redelivery.handle_worker_failure``)
    # compares it directly against ``worker_max_attempts``.
    return _run_batch_sync(
        db, job=job, project=project, plan=plan, actor=actor,
        engine=job.engine, provider_name=job.provider_name, instruction=job.instruction,
        template_id=uuid.UUID(params["template_id"]) if params.get("template_id") else None,
        template_version=params.get("template_version"),
        stop_after=params.get("stop_after"),
        allow_unapproved_plan=bool(params.get("allow_unapproved_plan", False)),
        previous_state=previous_state,
        # M6: the worker reconstructs the call from the job row, so
        # the style lives in job.parameters (set by _create_batch_job).
        style=params.get("style"),
        # R2.6: the exact prompt lives in job.parameters too (set by
        # _create_batch_job for one-node generate_single jobs).
        prompt_text=params.get("prompt_text"),
        prompt_variant_key=params.get("prompt_variant_key"),
    )


def _run_batch_items(
    db: Session, *, job: GenerationJob, project: Project, plan: DocumentPlan,
    actor: User, engine: GenerationEngine, provider_name: str | None,
    instruction: str | None, template_id: uuid.UUID | None, template_version: int | None,
    stop_after: int | None, allow_unapproved_plan: bool,
    previous_state: ProjectState, style: dict | None = None,
    # R2.6: an exactly-rendered prompt. It applies ONLY to a
    # one-node job (async-first generate_single): one prompt text
    # cannot describe several different documents, and sectional
    # (M2) jobs never see it (they dispatch before this point).
    prompt_text: str | None = None, prompt_variant_key: str | None = None,
) -> None:
    """Process the job's PENDING/FAILED items in dependency order.
    Commits after every document (checkpoint). A failed document's
    dependents are SKIPPED. Stops (PAUSED) when the caller asked to
    stop, when pause/cancel was requested, or after ``stop_after``
    documents. Sectional (M2) jobs dispatch to the section runner
    instead — same job row, per-section checkpoints."""
    if (job.parameters or {}).get("sectional"):
        return _run_sectional_items(
            db, job=job, project=project, plan=plan, actor=actor,
            engine=engine, provider_name=provider_name, instruction=instruction,
            template_id=template_id, template_version=template_version,
            allow_unapproved_plan=allow_unapproved_plan,
            previous_state=previous_state, style=style,
        )
    # P3: a one-node BATCH job may carry a whole single-generation
    # call in its parameters (async-first generate_single). Plain
    # batches carry none of these keys, so the defaults below are
    # exactly the old hardcoded behaviour (CREATE, whole document,
    # no target revision, no provider feedback).
    params = job.parameters or {}
    try:
        item_mode = GenerationMode(params.get("mode", GenerationMode.CREATE.value))
    except ValueError:
        raise ValidationError(
            f"invalid generation mode in job parameters: {params.get('mode')!r}")
    item_section = params.get("section")
    item_target_format = params.get("target_format")
    try:
        item_target_revision_id = (
            uuid.UUID(params["target_revision_id"])
            if params.get("target_revision_id") else None
        )
    except ValueError:
        raise ValidationError(
            "invalid target_revision_id in job parameters: "
            f"{params.get('target_revision_id')!r}")
    item_provider_feedback = params.get("provider_feedback")
    nodes_by_id = {n.node_id: n for n in plan.nodes}
    # ONE canonical items list for the whole run. It is mutated in
    # place and assigned back to job.items before every commit; it is
    # never rebound inside the loop (an earlier version rebound it
    # after each document, which silently detached the item dicts
    # from the list being iterated and lost the last document's
    # checkpoint). After a rollback the list is re-synced from the
    # database row and the loop continues by index.
    items: list[dict] = [dict(it) for it in (job.items or [])]
    processed = sum(1 for it in items if it.get("status") == "SUCCEEDED")
    # M8: track this run (kept across resume/retry; restarted when the
    # previous run reached a terminal state). Sync already-SUCCEEDED
    # checkpoints so a resumed run does not restart at 0%.
    _m8_start_or_resume(job.id, [it["node_id"] for it in items], total_units=len(items))
    for it in items:
        if it.get("status") == "SUCCEEDED":
            _m8_report(job.id, completed_units=processed,
                       finished_document_id=it["node_id"],
                       finished_revision_id=it.get("revision_id"))
    # R1.3: drive the batch through the Job DAG executor. Nodes are the
    # job's items; execute_dag runs them in topological order and marks
    # dependents of a failed node BLOCKED (with the exact reason)
    # instead of generating from a missing upstream — the loop's old
    # skip check, now with a report. A cycle fails closed here, before
    # any generation (the executor raises ValueError; surfaced as the
    # same ValidationError the plan-ordering helper raises).
    dag_nodes = _dag_nodes_for_job(items, plan)
    try:
        ordered_nodes = job_dag.topological_order(dag_nodes)
    except ValueError as exc:
        raise ValidationError(str(exc)) from exc
    order_ids = [n.node_id for n in ordered_nodes]

    def _find_item(node_id: str) -> dict:
        return next(it for it in items if it["node_id"] == node_id)

    def _restore_project_state() -> None:
        if project.state == ProjectState.GENERATING:
            project.state = previous_state
            db.commit()

    def _run_dag_node(node: job_dag.DagNode) -> None:
        """Generate one DAG node (one document). Already-SUCCEEDED
        nodes are no-ops. Pause/cancel/stop_after raise DagStop — a
        clean stop, NOT a node failure: the remaining nodes stay
        PENDING for a later resume. A DomainError marks the item
        FAILED and re-raises so the executor marks it FAILED and
        BLOCKs only its dependents."""
        nonlocal job, processed
        item = _find_item(node.node_id)
        if item.get("status") == "SUCCEEDED":
            return
        # Pause / cancel requested between documents (DB flag, or the
        # M8 tracker flag set by request_cancel).
        db.refresh(job)
        if (job.cancel_requested or job.status == GenerationJobStatus.CANCELLED
                or _m8_is_cancelled(job.id)):
            job.status = GenerationJobStatus.CANCELLED
            job.finished_at = _utcnow()
            job.items = items
            _audit(db, event_type=AuditEventType.GENERATION_CANCELLED, actor=actor,
                   project_id=project.id, entity_type="generation_job", entity_id=job.id,
                   detail={"processed": processed})
            db.commit()
            _restore_project_state()
            raise job_dag.DagStop("job cancelled")
        if job.status == GenerationJobStatus.PAUSED:
            job.items = items
            db.commit()
            _restore_project_state()
            raise job_dag.DagStop("job paused")
        if stop_after is not None and processed >= stop_after:
            job.status = GenerationJobStatus.PAUSED
            job.items = items
            _audit(db, event_type=AuditEventType.JOB_PAUSED, actor=actor, project_id=project.id,
                   entity_type="generation_job", entity_id=job.id,
                   detail={"reason": "stop_after limit reached", "processed": processed})
            db.commit()
            _restore_project_state()
            raise job_dag.DagStop("stop_after limit reached")
        node_obj = nodes_by_id[item["node_id"]]
        item["status"] = "RUNNING"
        job.items = items
        job.status = GenerationJobStatus.RUNNING
        db.commit()
        # R2.6: the exact prompt applies only to a one-node job.
        item_prompt_text = prompt_text if len(job.node_ids or []) == 1 else None
        item_prompt_key = prompt_variant_key if len(job.node_ids or []) == 1 else None
        try:
            revision = _generate_one(
                db, project=project, plan=plan, node=node_obj, actor=actor, job=job,
                mode=item_mode, engine=engine, provider_name=provider_name,
                instruction=instruction, section=item_section,
                target_format=item_target_format,
                target_revision_id=item_target_revision_id, template_id=template_id,
                template_version=template_version, schema_id=None, schema_version=None,
                allow_unapproved_plan=allow_unapproved_plan, style=style,
                provider_feedback=item_provider_feedback,
                prompt_text=item_prompt_text, prompt_variant_key=item_prompt_key,
            )
        except DomainError as exc:
            db.rollback()
            job = db.get(GenerationJob, job.id)
            # Re-sync the canonical list from the persisted row (the
            # rollback discarded the in-memory RUNNING state). The
            # slice assignment keeps the closure's list object.
            items[:] = [dict(it) for it in (job.items or [])]
            item = _find_item(node.node_id)
            item["status"] = "FAILED"
            item["error"] = f"{exc.code}: {exc.message}"
            item["attempts"] = job.attempts
            job.items = items
            db.commit()
            raise
        item["status"] = "SUCCEEDED"
        item["revision_id"] = str(revision.id)
        item["revision_version"] = revision.version
        item["error"] = None
        item["attempts"] = job.attempts
        job.items = items
        job.result_revision_id = revision.id
        processed += 1
        db.commit()  # checkpoint after every document
        # R2.5: a node that succeeded in this run closes its OPEN
        # revision task (if any) — e.g. a resume that fixed it. The
        # hook is fail-safe (its own commit; bookkeeping must never
        # fail the run).
        revision_tasks.resolve_tasks_for_succeeded_nodes(
            db, job=job, plan=plan, project=project, actor=actor,
            node_ids=[node.node_id])
        # M8: report the finished document (checkpoint first, progress
        # second — a progress failure never loses the checkpoint).
        _m8_report(
            job.id, completed_units=processed,
            current_document_id=next(
                (nid for nid in order_ids[order_ids.index(node.node_id) + 1:]
                 if _find_item(nid).get("status") != "SUCCEEDED"),
                None,
            ),
            finished_document_id=item["node_id"],
            finished_revision_id=str(revision.id),
        )

    try:
        dag_report = job_dag.execute_dag(dag_nodes, _run_dag_node)
    except job_dag.DagStop:
        # Clean stop: the job is already PAUSED/CANCELLED with its
        # checkpoints committed; the remaining nodes stay PENDING.
        # R2.5: nodes that failed BEFORE the stop still need tasks —
        # their failure is terminal for this run (resume is manual).
        revision_tasks.sync_tasks_for_failed_items(
            db, job=job, plan=plan, project=project, actor=actor, items=items)
        return
    # The executor marked dependents of failed nodes BLOCKED; the
    # persisted checkpoint vocabulary stays SKIPPED, with the DAG's
    # exact reason as the error so the job report says why.
    if dag_report.blocked_ids:
        for node_id in dag_report.blocked_ids:
            blocked_item = _find_item(node_id)
            blocked_item["status"] = "SKIPPED"
            blocked_item["error"] = dag_report.results[node_id].reason
        job.items = items
        db.commit()
    # R2.5: every node that failed terminally in this run becomes
    # (or refreshes) a revision task. SKIPPED dependents get none —
    # they never ran. The sync is fail-safe: bookkeeping must never
    # fail the run.
    revision_tasks.sync_tasks_for_failed_items(
        db, job=job, plan=plan, project=project, actor=actor, items=items)
    logger.info(
        "batch job %s DAG: %d succeeded, %d failed, %d blocked",
        job.id, len(dag_report.succeeded_ids), len(dag_report.failed_ids),
        len(dag_report.blocked_ids),
    )
    # All items reached a terminal state.
    items = list(job.items or [])
    if any(it.get("status") in ("FAILED", "SKIPPED") for it in items):
        job.status = GenerationJobStatus.FAILED
        _m8_mark_failed(job.id)
        job.error_code = "batch_partial_failure"
        job.error_message = "; ".join(
            f"{it['node_id']}: {it.get('error') or it['status']}"
            for it in items if it.get("status") in ("FAILED", "SKIPPED"))
    else:
        job.status = GenerationJobStatus.SUCCEEDED
    job.finished_at = _utcnow()
    _audit(db, event_type=AuditEventType.GENERATION_SUCCEEDED if job.status == GenerationJobStatus.SUCCEEDED else AuditEventType.GENERATION_FAILED,
           actor=actor, project_id=project.id, entity_type="generation_job", entity_id=job.id,
           detail={"kind": "BATCH", "succeeded": sum(1 for it in items if it.get("status") == "SUCCEEDED"),
                   "failed": sum(1 for it in items if it.get("status") == "FAILED"),
                   "skipped": sum(1 for it in items if it.get("status") == "SKIPPED")})
    db.commit()
    if project.state == ProjectState.GENERATING:
        project.state = previous_state
        db.commit()


# ---------------------------------------------------------------------------
# M2: long-document generation (section-by-section, checkpointed)
# ---------------------------------------------------------------------------

def _resolve_generation_context(
    db: Session, *, project: Project, plan: DocumentPlan, node: DocumentNode,
    actor: User, instruction: str | None,
    template_id: uuid.UUID | None, template_version: int | None,
    schema_id: uuid.UUID | None, schema_version: int | None,
    style: dict | None = None,
):
    """Resolve template + schema and assemble the generation context
    for one node — the same resolution ``_generate_one`` performs,
    factored out so the sectional path can reuse it without
    duplicating the pinning rules. Returns
    ``(context, template, template_revision, schema_revision)``."""

    template, template_rev = template_service.resolve_template(
        db, project=project, document_type=node.node_type.value,
        template_id=template_id, version=template_version, caller=actor,
    )
    schema_rev = template_service.resolve_schema(
        db, project=project, schema_id=schema_id, version=schema_version,
        name=((template_rev.content or {}).get("schema_name")), caller=actor,
    )
    context = assemble_context(
        db, project_id=project.id, plan=plan, node=node,
        template_revision=template_rev, schema_revision=schema_rev, instruction=instruction,
    )
    context["plan_id"] = plan.id
    context["plan_version"] = plan.version
    context["brief_revision_id"] = plan.brief_revision_id
    # M6: same resolution as _generate_one (explicit style wins,
    # else the brief's tone when it names a known tone).
    context["style"] = style_service.resolve_style(
        style, brief_tone=(context.get("terminology") or {}).get("tone"))
    return context, template, template_rev, schema_rev


def _section_titles(context: dict) -> list[str]:
    """Ordered section titles for a long-document run: template
    sections first, then node required sections the template does
    not already define — exactly the sequence a whole-document
    CREATE would render."""

    return [s["title"] for s in local_draft._template_sections(context)]


def _completed_sections(db: Session, *, document: Document) -> list[tuple[str, str]]:
    """Sections present in the document's current revision, in order
    (Provenance section excluded). The revision content is the source
    of truth for what is done — the job checkpoint list only records
    statuses, so a crash between the revision commit and the
    checkpoint commit is reconciled by trusting the revision."""

    if document.current_revision_id is None:
        return []
    rev = db.get(DocumentRevision, document.current_revision_id)
    if rev is None:
        return []
    _fm, body = local_draft.split_front_matter(rev.content or "")
    return local_draft._without_provenance(local_draft.split_sections(body))


def _generate_section(
    db: Session, *, project: Project, plan: DocumentPlan, node: DocumentNode,
    actor: User, job: GenerationJob, context: dict, title: str,
    preceding: list[tuple[str, str]], engine: GenerationEngine,
    provider_name: str | None,
) -> str:
    """Generate ONE section body. Template engine: the deterministic
    section body with the preceding sections attached as surrounding
    context. Provider engine: one section-scoped provider call
    (bounded retry, same as ``_call_provider_with_retry``). Returns
    ``(body, provider_response_or_None)``. Raises DomainError on
    failure; an empty provider body is a ValidationError — a blank
    section is never stored."""

    if engine == GenerationEngine.PROVIDER:
        # P4: same hard stop as _generate_one, before the adapter is
        # resolved — one section call is one provider call.
        provider_usage.check_token_budget(
            db, project_id=project.id, actor_id=actor.id, job_id=job.id,
        )
        adapter = resolve_adapter(provider_name)
        response = _call_provider_with_retry(
            adapter, _provider_section_prompt(context, title, preceding),
            parameters={"mode": GenerationMode.CREATE.value, "section": title},
            job=job, db=db, actor=actor,
        )
        body = _extract_provider_section_body(response.content, title)
        if not body:
            raise ValidationError(f"provider returned an empty body for section '{title}'")
        return body, response
    ctx = dict(context)
    ctx["preceding_sections"] = list(preceding)
    return local_draft.render_section_body(title, ctx), None


def _save_sectional_revision(
    db: Session, *, document: Document, node: DocumentNode, context: dict,
    job: GenerationJob, engine: GenerationEngine, sections: list[tuple[str, str]],
    instruction: str | None, actor: User, partial: bool,
    provider: object = None,
) -> DocumentRevision:
    """Save a revision whose content is the sections completed so far
    (plus a fresh Provenance section). ``partial`` skips the
    required-section post-generation check; the final section's save
    runs the full check. The revision's provenance carries the
    structured claims (M3) and the sectional marker."""

    body = local_draft.assemble_sections_document(context, sections, job_id=str(job.id))
    fm = local_draft.build_front_matter(
        document_id=document.document_id, project_id=str(document.project_id),
        title=document.title,
        version=(max((r.version for r in document.revisions), default=0) + 1),
        language=(context.get("terminology") or {}).get("language") or "en",
        template_id=((context.get("template") or {}).get("template_id")),
        schema_version=((context.get("schema") or {}).get("schema_version")),
        source_refs=[r["source_id"] for r in context["source_refs"]],
        depends_on=[d["document_id"] for d in context["depends_on"]],
        generation_mode="TEMPLATE_DRAFT" if engine == GenerationEngine.TEMPLATE else "PROVIDER_DRAFT",
    )
    content = fm + "\n" + body
    findings = run_post_generation_checks(
        content, node=node, fmt="markdown", mode=GenerationMode.CREATE, partial=partial)
    failures = [f for f in findings if f["status"] == "FAIL"]
    if failures:
        raise ValidationError(
            "sectional content failed post-generation checks: "
            + "; ".join(f"{f['rule_id']}: {f['message']}" for f in failures)
        )
    claims = local_draft.extract_claims(content, source_refs=context["source_refs"])
    revision = _save_revision(
        db, document=document, context=context, job=job, mode=GenerationMode.CREATE,
        engine=engine, content=content, fmt="markdown", instruction=instruction,
        actor=actor, provider=provider, markers=local_draft._count_markers(content),
        notes=[f"sectional generation (M2): {len(sections)} section(s) completed; "
               f"{'partial' if partial else 'complete'}"],
        claims=claims,
    )
    return revision


def _run_sectional_items(
    db: Session, *, job: GenerationJob, project: Project, plan: DocumentPlan,
    actor: User, engine: GenerationEngine, provider_name: str | None,
    instruction: str | None, template_id: uuid.UUID | None, template_version: int | None,
    allow_unapproved_plan: bool, previous_state: ProjectState,
    style: dict | None = None,
) -> None:
    """Run one long document section by section. Commits after every
    section (checkpoint). SUCCEEDED sections are never regenerated:
    their bodies are recovered from the document's current revision.
    A failed section stops the run (later sections stay PENDING for
    the next resume — sections build on each other, so continuing
    past a failed one would produce a document with a hole in it).
    Pause / cancel and ``stop_after_sections`` stop between sections,
    exactly like the batch runner stops between documents."""

    params = dict(job.parameters or {})
    checkpoints: list[dict] = [dict(c) for c in (params.get("sections") or [])]
    stop_after_sections = params.get("stop_after_sections")
    schema_id = uuid.UUID(params["schema_id"]) if params.get("schema_id") else None
    schema_version = params.get("schema_version")
    node = next(n for n in plan.nodes if n.node_id == job.node_ids[0])
    document, _created = get_or_create_document(db, project=project, plan=plan, node=node, actor=actor)
    # Reconcile checkpoints against the revision (source of truth).
    done_titles = {t.lower() for t, _b in _completed_sections(db, document=document)}
    for cp in checkpoints:
        if cp["title"].lower() in done_titles and cp.get("status") != "SUCCEEDED":
            cp["status"] = "SUCCEEDED"
            cp["error"] = None
    context, _tpl, _tpl_rev, _schema_rev = _resolve_generation_context(
        db, project=project, plan=plan, node=node, actor=actor, instruction=instruction,
        template_id=template_id, template_version=template_version,
        schema_id=schema_id, schema_version=schema_version,
        # M6: the explicit call style wins; the job row (written by
        # _create_batch_job) is the fallback for worker/resume runs.
        style=style if style is not None else params.get("style"),
    )
    job.context_log = context["context_log"]
    job.parameters = {**params, "sections": checkpoints}
    db.commit()

    processed = sum(1 for cp in checkpoints if cp.get("status") == "SUCCEEDED")
    # M8: track this run per section (one document, total_units =
    # section count). Sync already-SUCCEEDED sections so a resumed
    # run does not restart at 0%.
    _m8_start_or_resume(job.id, [node.node_id], total_units=len(checkpoints))
    if processed:
        _m8_report(job.id, completed_units=processed,
                   current_document_id=node.node_id,
                   current_section=next(
                       (cp["title"] for cp in checkpoints
                        if cp.get("status") != "SUCCEEDED"),
                       None,
                   ))
    idx = 0
    while idx < len(checkpoints):
        cp = checkpoints[idx]
        if cp.get("status") == "SUCCEEDED":
            idx += 1
            continue
        # Pause / cancel requested between sections (DB flag, or the
        # M8 tracker flag set by request_cancel).
        db.refresh(job)
        if (job.cancel_requested or job.status == GenerationJobStatus.CANCELLED
                or _m8_is_cancelled(job.id)):
            job.status = GenerationJobStatus.CANCELLED
            job.finished_at = _utcnow()
            job.parameters = {**params, "sections": checkpoints}
            _audit(db, event_type=AuditEventType.GENERATION_CANCELLED, actor=actor,
                   project_id=project.id, entity_type="generation_job", entity_id=job.id,
                   detail={"processed_sections": processed})
            db.commit()
            if project.state == ProjectState.GENERATING:
                project.state = previous_state
                db.commit()
            return
        if job.status == GenerationJobStatus.PAUSED:
            job.parameters = {**params, "sections": checkpoints}
            db.commit()
            if project.state == ProjectState.GENERATING:
                project.state = previous_state
                db.commit()
            return
        if stop_after_sections is not None and processed >= stop_after_sections:
            job.status = GenerationJobStatus.PAUSED
            job.parameters = {**params, "sections": checkpoints}
            _audit(db, event_type=AuditEventType.JOB_PAUSED, actor=actor,
                   project_id=project.id, entity_type="generation_job", entity_id=job.id,
                   detail={"reason": "stop_after_sections limit reached",
                           "processed_sections": processed})
            db.commit()
            if project.state == ProjectState.GENERATING:
                project.state = previous_state
                db.commit()
            return
        title = cp["title"]
        cp["status"] = "RUNNING"
        cp["attempts"] = (cp.get("attempts") or 0) + 1
        job.parameters = {**params, "sections": checkpoints}
        job.items = [{**job.items[0], "status": "RUNNING"}]
        job.status = GenerationJobStatus.RUNNING
        db.commit()
        try:
            preceding = _completed_sections(db, document=document)
            body, provider_response = _generate_section(
                db, project=project, plan=plan, node=node, actor=actor, job=job,
                context=context, title=title, preceding=preceding,
                engine=engine, provider_name=provider_name,
            )
            sections_so_far = [*preceding, (title, body)]
            revision = _save_sectional_revision(
                db, document=document, node=node, context=context, job=job,
                engine=engine, sections=sections_so_far,
                instruction=instruction, actor=actor,
                partial=(idx < len(checkpoints) - 1),
                provider=provider_response,
            )
        except DomainError as exc:
            db.rollback()
            job = db.get(GenerationJob, job.id)
            params = dict(job.parameters or {})
            checkpoints = [dict(c) for c in (params.get("sections") or [])]
            cp = checkpoints[idx]
            cp["status"] = "FAILED"
            cp["error"] = f"{exc.code}: {exc.message}"
            job.parameters = {**params, "sections": checkpoints}
            job.status = GenerationJobStatus.FAILED
            _m8_mark_failed(job.id)
            job.error_code = "long_document_partial_failure"
            job.error_message = f"section '{cp['title']}': {exc.code}: {exc.message}"
            job.finished_at = _utcnow()
            _audit(db, event_type=AuditEventType.GENERATION_FAILED, actor=actor,
                   project_id=project.id, entity_type="generation_job", entity_id=job.id,
                   detail={"kind": "LONG_DOCUMENT", "failed_section": cp["title"],
                           "error_code": exc.code,
                           "completed_sections": sum(1 for c in checkpoints if c.get("status") == "SUCCEEDED")})
            db.commit()
            if project.state == ProjectState.GENERATING:
                project.state = previous_state
                db.commit()
            return
        cp["status"] = "SUCCEEDED"
        cp["revision_id"] = str(revision.id)
        cp["revision_version"] = revision.version
        cp["error"] = None
        job.parameters = {**params, "sections": checkpoints}
        job.items = [{**job.items[0], "status": "RUNNING",
                      "revision_id": str(revision.id), "revision_version": revision.version,
                      "error": None, "attempts": job.attempts}]
        job.result_revision_id = revision.id
        processed += 1
        db.commit()  # checkpoint after every section
        # M8: report the finished section (checkpoint first, progress
        # second). The document itself is finished only on the last
        # section — only then is it marked completed with its revision.
        _m8_report(
            job.id, completed_units=processed,
            current_document_id=node.node_id,
            current_section=next(
                (c["title"] for c in checkpoints[idx + 1:]
                 if c.get("status") != "SUCCEEDED"),
                None,
            ),
            finished_document_id=node.node_id if idx + 1 >= len(checkpoints) else None,
            finished_revision_id=str(revision.id) if idx + 1 >= len(checkpoints) else None,
        )
        idx += 1
    # All sections reached SUCCEEDED.
    job.status = GenerationJobStatus.SUCCEEDED
    job.items = [{**job.items[0], "status": "SUCCEEDED",
                  "revision_id": str(job.result_revision_id) if job.result_revision_id else None,
                  "revision_version": checkpoints[-1].get("revision_version") if checkpoints else None,
                  "error": None, "attempts": job.attempts}]
    job.finished_at = _utcnow()
    _audit(db, event_type=AuditEventType.GENERATION_SUCCEEDED, actor=actor,
           project_id=project.id, entity_type="generation_job", entity_id=job.id,
           detail={"kind": "LONG_DOCUMENT", "sections": len(checkpoints),
                   "result_revision_id": str(job.result_revision_id) if job.result_revision_id else None})
    db.commit()
    if project.state == ProjectState.GENERATING:
        project.state = previous_state
        db.commit()


def generate_long_document(
    db: Session, *, project: Project, plan: DocumentPlan, actor: User,
    node_id: str, engine: GenerationEngine = GenerationEngine.TEMPLATE,
    provider_name: str | None = None, instruction: str | None = None,
    template_id: uuid.UUID | None = None, template_version: int | None = None,
    schema_id: uuid.UUID | None = None, schema_version: int | None = None,
    stop_after_sections: int | None = None, allow_unapproved_plan: bool = False,
    run_async: bool | None = None, style: dict | None = None,
) -> GenerationJob:
    """Create a long-document job for ONE plan node and run it
    section by section (M2). The job is a BATCH job with one document
    item and ``parameters.sectional=true`` — no new job kind (and no
    migration): the batch runner dispatches to the sectional runner,
    the worker entry point and ``resume_job`` work unchanged, and
    ``get_job`` exposes the section checkpoints through
    ``parameters.sections``. With a Redis queue available the job is
    left QUEUED for the worker; otherwise it runs synchronously
    in-process behind the P3 timeout guard (past the timeout the
    call returns the still-RUNNING job instead of blocking).
    Validation errors (unapproved plan, unknown node,
    ``stop_after_sections`` < 1) raise before any job row is created."""

    if stop_after_sections is not None and stop_after_sections < 1:
        raise ValidationError("'stop_after_sections' must be >= 1")
    node = next((n for n in plan.nodes if n.node_id == node_id), None)
    if node is None:
        raise NotFoundError(f"node '{node_id}' not found in plan v{plan.version}")
    # Resolve the section list BEFORE creating the job row, so a
    # template/context failure leaves no dangling QUEUED job behind.
    # M6: the style is resolved here too, so an invalid style fails
    # before the job row is created (same as stop_after_sections).
    context, _tpl, _tpl_rev, _schema_rev = _resolve_generation_context(
        db, project=project, plan=plan, node=node, actor=actor, instruction=instruction,
        template_id=template_id, template_version=template_version,
        schema_id=schema_id, schema_version=schema_version, style=style,
    )
    titles = _section_titles(context)
    job, previous_state = _create_batch_job(
        db, project=project, plan=plan, actor=actor, node_ids=[node_id],
        engine=engine, provider_name=provider_name, instruction=instruction,
        template_id=template_id, template_version=template_version,
        stop_after=None, allow_unapproved_plan=allow_unapproved_plan,
        style=style,
    )
    params = dict(job.parameters or {})
    params["sectional"] = True
    params["stop_after_sections"] = stop_after_sections
    params["schema_id"] = str(schema_id) if schema_id else None
    params["schema_version"] = schema_version
    params["sections"] = [
        {"title": t, "status": "PENDING", "revision_id": None,
         "revision_version": None, "error": None, "attempts": 0}
        for t in titles
    ]
    job.parameters = params
    db.commit()
    async_mode = run_async if run_async is not None else job_queue.queue_available()
    if async_mode and job_queue.enqueue_job(
        job.id, job.project_id,
        priority=priority_queue.priority_for_job(job),
    ):
        db.refresh(job)
        return job
    # No queue (or the enqueue failed): run in-process behind the P3
    # timeout guard instead of blocking the caller indefinitely.
    return _run_batch_sync_guarded(db, job=job)


# ---------------------------------------------------------------------------
# Job controls: pause / resume / cancel
# ---------------------------------------------------------------------------

def pause_job(db: Session, *, job: GenerationJob, actor: User) -> GenerationJob:
    if job.status not in (GenerationJobStatus.QUEUED, GenerationJobStatus.RUNNING):
        raise ConflictError(f"only a QUEUED or RUNNING job can be paused; job is {job.status.value}")
    job.status = GenerationJobStatus.PAUSED
    _audit(db, event_type=AuditEventType.JOB_PAUSED, actor=actor, project_id=job.project_id,
           entity_type="generation_job", entity_id=job.id, detail={})
    db.commit()
    db.refresh(job)
    return job


def cancel_job(db: Session, *, job: GenerationJob, actor: User) -> GenerationJob:
    if job.status in (GenerationJobStatus.SUCCEEDED, GenerationJobStatus.FAILED, GenerationJobStatus.CANCELLED):
        raise ConflictError(f"job is already {job.status.value} and cannot be cancelled")
    job.status = GenerationJobStatus.CANCELLED
    job.cancel_requested = True
    job.finished_at = _utcnow()
    _audit(db, event_type=AuditEventType.JOB_CANCELLED, actor=actor, project_id=job.project_id,
           entity_type="generation_job", entity_id=job.id, detail={})
    db.commit()
    db.refresh(job)
    job_events.publish_job_event("job.cancelled", job)
    return job


def resume_job(db: Session, *, job: GenerationJob, actor: User) -> GenerationJob:
    """Resume a PAUSED batch job (or rerun its FAILED/SKIPPED items):
    SUCCEEDED items are never regenerated. Only BATCH jobs can be
    resumed; a FAILED single job must be re-requested. When a Redis
    queue is available the resumed job is re-enqueued (QUEUED) for the
    worker; otherwise it runs synchronously in-process behind the P3
    timeout guard, and an enqueue failure also falls back to the
    synchronous run."""
    if job.kind != GenerationJobKind.BATCH:
        raise ConflictError("only a batch job can be resumed; re-request a failed single generation")
    if job.status not in (GenerationJobStatus.PAUSED, GenerationJobStatus.FAILED):
        raise ConflictError(f"only a PAUSED or FAILED batch job can be resumed; job is {job.status.value}")
    # A dead-lettered job comes back only through the dead-letter
    # requeue (which marks the row REQUEUED); a plain resume would
    # leave the dead-letter row claiming DEAD while the job runs again.
    dead = db.execute(
        select(DeadLetterJob).where(
            DeadLetterJob.job_id == job.id,
            DeadLetterJob.state == DeadLetterState.DEAD,
        )
    ).scalars().first()
    if dead is not None:
        raise ConflictError(
            "job is dead-lettered; requeue it from the dead-letter queue "
            "(worker requeue command), not via resume"
        )
    plan = db.get(DocumentPlan, job.plan_id) if job.plan_id else None
    # R2.3: an impact job has no plan by design — the marker is its
    # whole work description. Only a plan-less NON-impact job is an
    # error (a plan that vanished after the job was created).
    if plan is None and not (job.parameters or {}).get("template_impact"):
        raise NotFoundError("the batch job's plan no longer exists")
    project = db.get(Project, job.project_id)
    job.finished_at = None
    job.error_code = None
    job.error_message = None
    # A manual resume is a fresh delivery run: reset the worker
    # redelivery counters (a previously dead-lettered job re-enters
    # through requeue_dead_letter, which resets them the same way).
    job.worker_attempts = 0
    job.next_retry_at = None
    # FAILED/SKIPPED items go back to PENDING so they are retried;
    # SUCCEEDED items stay as they are.
    job.items = [
        {**it, "status": "PENDING", "error": None} if it.get("status") in ("FAILED", "SKIPPED") else it
        for it in (job.items or [])
    ]
    # A resume is a fresh run to completion: the original run's
    # stop_after limit is consumed (otherwise a worker re-run would
    # pause again immediately — processed already counts the
    # SUCCEEDED items — and the job could never finish). The same
    # applies to a sectional job's stop_after_sections limit.
    params = dict(job.parameters or {})
    params["stop_after"] = None
    params["stop_after_sections"] = None
    job.parameters = params
    _audit(db, event_type=AuditEventType.JOB_RESUMED, actor=actor, project_id=job.project_id,
           entity_type="generation_job", entity_id=job.id, detail={})
    if job_queue.queue_available():
        job.status = GenerationJobStatus.QUEUED
        db.commit()
        if job_queue.enqueue_job(
            job.id, job.project_id,
            priority=priority_queue.priority_for_job(job),
        ):
            db.refresh(job)
            return job
        # Enqueue failed after the availability check: fall through
        # to the synchronous run below.
    params = job.parameters or {}
    # The guard thread runs the job through run_batch_job, which
    # claims it atomically first (R1.1) and only accepts QUEUED /
    # RETRY_QUEUED jobs — so a resumed job must be QUEUED, not
    # RUNNING, before the thread loads it. Marking it RUNNING here
    # was the P3 arrangement, when run_batch_job accepted a RUNNING
    # job directly; with the claim-first entry the claim is lost,
    # nothing runs, and the job is stuck RUNNING (found by the
    # R1.1 rebase: all 4 pause/resume tests failed this way). The
    # job is NOT enqueued, so no worker can pick it up — only the
    # guard thread can claim it. The status is committed with the
    # reset above.
    job.status = GenerationJobStatus.QUEUED
    # Commit the resume reset above: the guard thread loads the row
    # fresh, so it must see the PENDING items and cleared limits.
    db.commit()
    return _run_batch_sync_guarded(db, job=job)
