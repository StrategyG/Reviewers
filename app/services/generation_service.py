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

import uuid
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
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
from app.models.dead_letter import DeadLetterJob
from app.models.document import Document, DocumentRevision
from app.models.job import GenerationJob
from app.models.plan import Dependency, DocumentNode, DocumentPlan
from app.models.project import Project
from app.models.user import User
from app.services import audit_service, job_events, job_queue, local_draft, template_service
from app.services.context_service import assemble_context

_MAX_ATTEMPTS_DEFAULT = 3
# Dependency types that force generation order (target before source).
_ORDERING_DEP_TYPES = {"REQUIRES", "DERIVES_FROM", "INFORMS"}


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


# ---------------------------------------------------------------------------
# Post-generation pipeline (spec 7 steps 1-7)
# ---------------------------------------------------------------------------

def run_post_generation_checks(content: str, *, node: DocumentNode, fmt: str,
                               mode: GenerationMode | None = None) -> list[dict]:
    """Deterministic checks on generated content. Returns findings;
    a finding with status FAIL blocks saving the revision.
    A SUMMARIZE result is a derived digest by definition, so the
    full required-section set is not applied to it (front matter and
    parse checks still are)."""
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
        if mode != GenerationMode.SUMMARIZE:
            for required in node.required_sections or []:
                if required.lower() not in titles:
                    findings.append({"rule_id": "GEN-REQUIRED-SECTIONS", "status": "FAIL", "severity": "MAJOR",
                                     "message": f"required section '{required}' is missing from the generated document"})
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
        "",
        "Brief:",
        str(context["brief"]["snapshot"]),
        "",
        "Sources (quoted with locators):",
    ]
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
    return "\n".join(lines)


def _call_provider_with_retry(adapter, prompt: str, *, parameters: dict, job: GenerationJob,
                              db: Session) -> object:
    """Bounded retry for transient provider errors only. Deterministic
    (non-transient) errors raise immediately with no retry."""
    last_error: ProviderError | None = None
    for attempt in range(1, job.max_attempts + 1):
        job.attempts = attempt
        try:
            return adapter.generate(prompt, parameters=parameters)
        except ProviderError as exc:
            last_error = exc
            db.commit()  # persist the attempts count before (re)raising
            if not exc.transient or attempt >= job.max_attempts:
                raise
            job.status = GenerationJobStatus.RETRY_QUEUED
            db.commit()
    raise last_error  # pragma: no cover - loop always raises or returns


# ---------------------------------------------------------------------------
# One document
# ---------------------------------------------------------------------------

def _save_revision(
    db: Session, *, document: Document, context: dict, job: GenerationJob,
    mode: GenerationMode, engine: GenerationEngine, content: str, fmt: str,
    instruction: str | None, actor: User, provider: object = None,
    markers: dict | None = None, notes: list | None = None,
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
        generation_job_id=job.id,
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
                   "engine": engine.value, "job_id": str(job.id)})
    return revision


def _generate_one(
    db: Session, *, project: Project, plan: DocumentPlan, node: DocumentNode,
    actor: User, job: GenerationJob, mode: GenerationMode, engine: GenerationEngine,
    provider_name: str | None, instruction: str | None, section: str | None,
    target_format: str | None, target_revision_id: uuid.UUID | None,
    template_id: uuid.UUID | None, template_version: int | None,
    schema_id: uuid.UUID | None, schema_version: int | None,
    allow_unapproved_plan: bool,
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
    job.context_log = context["context_log"]

    fmt = "markdown"
    markers: dict = {}
    notes: list = []
    provider_response = None
    if engine == GenerationEngine.PROVIDER:
        adapter = resolve_adapter(provider_name)  # raises ProviderNotConfiguredError when unset
        provider_response = _call_provider_with_retry(
            adapter, _provider_prompt(context),
            parameters={"mode": mode.value, "template": template.name,
                        "template_version": template_rev.version},
            job=job, db=db,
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
    revision = _save_revision(
        db, document=document, context=context, job=job, mode=mode, engine=engine,
        content=content, fmt=fmt, instruction=instruction, actor=actor,
        provider=provider_response, markers=markers, notes=notes,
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


def _succeed_job(db: Session, *, job: GenerationJob, actor: User, project_id: uuid.UUID) -> None:
    job.status = GenerationJobStatus.SUCCEEDED
    job.finished_at = _utcnow()
    _audit(db, event_type=AuditEventType.GENERATION_SUCCEEDED, actor=actor, project_id=project_id,
           entity_type="generation_job", entity_id=job.id,
           detail={"result_revision_id": str(job.result_revision_id) if job.result_revision_id else None,
                   "attempts": job.attempts})
    db.commit()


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
) -> tuple[GenerationJob, DocumentRevision | None, DomainError | None]:
    """Run one single-document generation. Returns (job, revision,
    error): on failure ``revision`` is None and ``error`` carries the
    failure (the job row is FAILED and committed). Never raises for a
    generation failure — the route maps the returned error to HTTP."""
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
                    "template_id": str(template_id) if template_id else None,
                    "template_version": template_version,
                    "schema_id": str(schema_id) if schema_id else None,
                    "schema_version": schema_version},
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
    try:
        revision = _generate_one(
            db, project=project, plan=plan, node=node, actor=actor, job=job,
            mode=mode, engine=engine, provider_name=provider_name, instruction=instruction,
            section=section, target_format=target_format, target_revision_id=target_revision_id,
            template_id=template_id, template_version=template_version,
            schema_id=schema_id, schema_version=schema_version,
            allow_unapproved_plan=allow_unapproved_plan,
        )
    except DomainError as exc:
        db.rollback()
        # The rollback above discards the in-flight job row state; reload it.
        job = db.get(GenerationJob, job.id)
        _fail_job(db, job=job, actor=actor, project_id=project.id, error=exc)
        if project.state == ProjectState.GENERATING:
            project.state = previous_state
            db.commit()
        return job, None, exc
    job.items = [{**job.items[0], "status": "SUCCEEDED",
                  "revision_id": str(revision.id), "revision_version": revision.version,
                  "attempts": job.attempts}]
    _succeed_job(db, job=job, actor=actor, project_id=project.id)
    if project.state == ProjectState.GENERATING:
        project.state = previous_state
        db.commit()
    db.refresh(job)
    return job, revision, None


# ---------------------------------------------------------------------------
# Batch generation (dependency-ordered, checkpointed)
# ---------------------------------------------------------------------------

def _create_batch_job(
    db: Session, *, project: Project, plan: DocumentPlan, actor: User,
    node_ids: list[str] | None = None, engine: GenerationEngine = GenerationEngine.TEMPLATE,
    provider_name: str | None = None, instruction: str | None = None,
    template_id: uuid.UUID | None = None, template_version: int | None = None,
    stop_after: int | None = None, allow_unapproved_plan: bool = False,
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
        project_id=project.id, kind=GenerationJobKind.BATCH, mode=GenerationMode.CREATE,
        status=GenerationJobStatus.QUEUED, engine=engine, provider_name=provider_name,
        plan_id=plan.id, node_ids=ordered,
        items=[{"node_id": nid, "document_id": nodes_by_id[nid].document_id,
                "status": "PENDING", "revision_id": None, "revision_version": None,
                "error": None, "attempts": 0} for nid in ordered],
        parameters={"allow_unapproved_plan": allow_unapproved_plan,
                    "stop_after": stop_after,
                    "template_id": str(template_id) if template_id else None,
                    "template_version": template_version},
        instruction=instruction, attempts=0,
        max_attempts=settings.generation_max_attempts,
        created_by_id=actor.id, started_at=_utcnow(),
    )
    db.add(job)
    db.flush()
    _audit(db, event_type=AuditEventType.GENERATION_STARTED, actor=actor, project_id=project.id,
           entity_type="generation_job", entity_id=job.id,
           detail={"kind": "BATCH", "engine": engine.value, "node_ids": ordered})
    if project.state != ProjectState.ARCHIVED:
        project.state = ProjectState.GENERATING
    db.commit()
    return job, previous_state


def _run_batch_sync(
    db: Session, *, job: GenerationJob, project: Project, plan: DocumentPlan,
    actor: User, engine: GenerationEngine, provider_name: str | None,
    instruction: str | None, template_id: uuid.UUID | None, template_version: int | None,
    stop_after: int | None, allow_unapproved_plan: bool,
    previous_state: ProjectState,
) -> GenerationJob:
    """Run a batch job synchronously in the current process."""
    job.status = GenerationJobStatus.RUNNING
    db.commit()
    _run_batch_items(db, job=job, project=project, plan=plan, actor=actor,
                     engine=engine, provider_name=provider_name, instruction=instruction,
                     template_id=template_id, template_version=template_version,
                     stop_after=stop_after, allow_unapproved_plan=allow_unapproved_plan,
                     previous_state=previous_state)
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
    run_async: bool | None = None,
) -> GenerationJob:
    """Create a batch job and run it. When a Redis queue is available
    (``REDIS_URL`` set and reachable, or ``run_async=True``) the job
    is left QUEUED and its id is enqueued for ``python -m app.worker``;
    the caller polls ``GET /jobs/{id}`` for progress. Otherwise — no
    Redis, Redis unreachable, or ``run_async=False`` — the job runs
    synchronously in-process with a checkpoint commit after every
    document, exactly as before. An enqueue that fails after the
    availability check also falls back to the synchronous run, so a
    batch request never fails because Redis died mid-request.
    Returns the job (QUEUED in worker mode; SUCCEEDED / FAILED /
    PAUSED in synchronous mode). Validation errors (unapproved plan,
    unknown node, dependency cycle) still raise before any job row
    is created, in both modes."""
    async_mode = run_async if run_async is not None else job_queue.queue_available()
    job, previous_state = _create_batch_job(
        db, project=project, plan=plan, actor=actor, node_ids=node_ids,
        engine=engine, provider_name=provider_name, instruction=instruction,
        template_id=template_id, template_version=template_version,
        stop_after=stop_after, allow_unapproved_plan=allow_unapproved_plan,
    )
    if async_mode and job_queue.enqueue_job(job.id):
        db.refresh(job)
        return job
    return _run_batch_sync(
        db, job=job, project=project, plan=plan, actor=actor,
        engine=engine, provider_name=provider_name, instruction=instruction,
        template_id=template_id, template_version=template_version,
        stop_after=stop_after, allow_unapproved_plan=allow_unapproved_plan,
        previous_state=previous_state,
    )


def run_batch_job(db: Session, *, job_id: uuid.UUID) -> GenerationJob | None:
    """Worker entry point: run one queued batch job to completion
    (or to PAUSED/FAILED) in this process. Returns the job, or None
    when no such job row exists. Jobs that were paused or cancelled
    while queued, jobs that already reached a terminal state, and
    non-batch jobs are left untouched — pause/cancel stay effective
    even if the worker dequeues the id afterwards. A job whose plan,
    project, or creator is gone is marked FAILED (``worker_error``)
    rather than crashing the worker. Crash note: an item left RUNNING
    by a worker that died mid-document is retried on requeue and may
    produce a second DRAFT revision for that document (both DRAFT and
    unapproved; a human approves one) — the checkpoint only covers
    completed documents."""
    job = db.get(GenerationJob, job_id)
    if job is None:
        return None
    if job.kind != GenerationJobKind.BATCH:
        return job
    if job.status in (GenerationJobStatus.PAUSED, GenerationJobStatus.CANCELLED) \
            or job.cancel_requested:
        return job
    if job.status not in (GenerationJobStatus.QUEUED, GenerationJobStatus.RUNNING,
                          GenerationJobStatus.RETRY_QUEUED):
        return job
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
    # Count this worker delivery before running: worker_attempts is
    # the number of deliveries started, so the redelivery decision
    # (``redelivery.handle_worker_failure``) can compare it directly
    # against ``worker_max_attempts``. The count is committed here so
    # it survives even if the run itself raises mid-document.
    job.worker_attempts = (job.worker_attempts or 0) + 1
    db.commit()
    return _run_batch_sync(
        db, job=job, project=project, plan=plan, actor=actor,
        engine=job.engine, provider_name=job.provider_name, instruction=job.instruction,
        template_id=uuid.UUID(params["template_id"]) if params.get("template_id") else None,
        template_version=params.get("template_version"),
        stop_after=params.get("stop_after"),
        allow_unapproved_plan=bool(params.get("allow_unapproved_plan", False)),
        previous_state=previous_state,
    )


def _run_batch_items(
    db: Session, *, job: GenerationJob, project: Project, plan: DocumentPlan,
    actor: User, engine: GenerationEngine, provider_name: str | None,
    instruction: str | None, template_id: uuid.UUID | None, template_version: int | None,
    stop_after: int | None, allow_unapproved_plan: bool,
    previous_state: ProjectState,
) -> None:
    """Process the job's PENDING/FAILED items in dependency order.
    Commits after every document (checkpoint). A failed document's
    dependents are SKIPPED. Stops (PAUSED) when the caller asked to
    stop, when pause/cancel was requested, or after ``stop_after``
    documents."""
    nodes_by_id = {n.node_id: n for n in plan.nodes}
    # ONE canonical items list for the whole run. It is mutated in
    # place and assigned back to job.items before every commit; it is
    # never rebound inside the loop (an earlier version rebound it
    # after each document, which silently detached the item dicts
    # from the list being iterated and lost the last document's
    # checkpoint). After a rollback the list is re-synced from the
    # database row and the loop continues by index.
    items: list[dict] = [dict(it) for it in (job.items or [])]
    failed_nodes: set[str] = {it["node_id"] for it in items if it.get("status") == "FAILED"}
    processed = sum(1 for it in items if it.get("status") == "SUCCEEDED")
    idx = 0
    while idx < len(items):
        item = items[idx]
        if item.get("status") == "SUCCEEDED":
            idx += 1
            continue
        # Dependents of a failed document are skipped, not generated
        # from a missing upstream.
        deps = [d for d in plan.dependencies
                if d.source_node_id == item["node_id"] and d.type.value in _ORDERING_DEP_TYPES]
        if any(d.target_node_id in failed_nodes for d in deps):
            item["status"] = "SKIPPED"
            item["error"] = "skipped: an upstream document failed to generate"
            job.items = items
            db.commit()
            idx += 1
            continue
        # Pause / cancel requested between documents.
        db.refresh(job)
        if job.cancel_requested or job.status == GenerationJobStatus.CANCELLED:
            job.status = GenerationJobStatus.CANCELLED
            job.finished_at = _utcnow()
            job.items = items
            _audit(db, event_type=AuditEventType.GENERATION_CANCELLED, actor=actor,
                   project_id=project.id, entity_type="generation_job", entity_id=job.id,
                   detail={"processed": processed})
            db.commit()
            if project.state == ProjectState.GENERATING:
                project.state = previous_state
                db.commit()
            return
        if job.status == GenerationJobStatus.PAUSED:
            job.items = items
            db.commit()
            if project.state == ProjectState.GENERATING:
                project.state = previous_state
                db.commit()
            return
        if stop_after is not None and processed >= stop_after:
            job.status = GenerationJobStatus.PAUSED
            job.items = items
            _audit(db, event_type=AuditEventType.JOB_PAUSED, actor=actor, project_id=project.id,
                   entity_type="generation_job", entity_id=job.id,
                   detail={"reason": "stop_after limit reached", "processed": processed})
            db.commit()
            if project.state == ProjectState.GENERATING:
                project.state = previous_state
                db.commit()
            return
        node = nodes_by_id[item["node_id"]]
        item["status"] = "RUNNING"
        job.items = items
        job.status = GenerationJobStatus.RUNNING
        db.commit()
        try:
            revision = _generate_one(
                db, project=project, plan=plan, node=node, actor=actor, job=job,
                mode=GenerationMode.CREATE, engine=engine, provider_name=provider_name,
                instruction=instruction, section=None, target_format=None,
                target_revision_id=None, template_id=template_id,
                template_version=template_version, schema_id=None, schema_version=None,
                allow_unapproved_plan=allow_unapproved_plan,
            )
        except DomainError as exc:
            db.rollback()
            job = db.get(GenerationJob, job.id)
            # Re-sync the canonical list from the persisted row (the
            # rollback discarded the in-memory RUNNING state).
            items = [dict(it) for it in (job.items or [])]
            item = items[idx]
            item["status"] = "FAILED"
            item["error"] = f"{exc.code}: {exc.message}"
            item["attempts"] = job.attempts
            failed_nodes.add(item["node_id"])
            job.items = items
            db.commit()
            idx += 1
            continue
        item["status"] = "SUCCEEDED"
        item["revision_id"] = str(revision.id)
        item["revision_version"] = revision.version
        item["error"] = None
        item["attempts"] = job.attempts
        job.items = items
        job.result_revision_id = revision.id
        processed += 1
        db.commit()  # checkpoint after every document
        idx += 1
    # All items reached a terminal state.
    items = list(job.items or [])
    if any(it.get("status") in ("FAILED", "SKIPPED") for it in items):
        job.status = GenerationJobStatus.FAILED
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
    worker; otherwise it runs synchronously in-process as before, and
    an enqueue failure also falls back to the synchronous run."""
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
    if plan is None:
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
    # SUCCEEDED items — and the job could never finish).
    params = dict(job.parameters or {})
    params["stop_after"] = None
    job.parameters = params
    _audit(db, event_type=AuditEventType.JOB_RESUMED, actor=actor, project_id=job.project_id,
           entity_type="generation_job", entity_id=job.id, detail={})
    if job_queue.queue_available():
        job.status = GenerationJobStatus.QUEUED
        db.commit()
        if job_queue.enqueue_job(job.id):
            db.refresh(job)
            return job
        # Enqueue failed after the availability check: fall through
        # to the synchronous run below.
    params = job.parameters or {}
    return _run_batch_sync(
        db, job=job, project=project, plan=plan, actor=actor,
        engine=job.engine, provider_name=job.provider_name, instruction=job.instruction,
        template_id=uuid.UUID(params["template_id"]) if params.get("template_id") else None,
        template_version=params.get("template_version"),
        stop_after=None, allow_unapproved_plan=bool(params.get("allow_unapproved_plan", False)),
        previous_state=ProjectState.PLAN_APPROVED if plan.status == PlanStatus.APPROVED else ProjectState.PLAN_DRAFT,
    )
