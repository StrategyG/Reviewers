"""ValidationService — deterministic document validation (spec 9).

Layers (ruleset ``validation-ruleset-1.1``, D21):
  A. Package/file: safe + unique paths, allowed names/extensions,
     UTF-8, Markdown parse sanity, JSON validity + schema validity,
     CSV header/row validity.
  B. Structure: required sections (+ order) from the plan node,
     required front matter, unresolved mandatory placeholders,
     required tables/data blocks and length limits when configured,
     verbatim-clause contract (R2.6: VAL-REQUIRED-TEXT /
     VAL-FORBIDDEN-TEXT).
  C. Cross-document: document-ID / link references resolve,
     terminology + labelled-date conflicts, duplicate IDs/paths,
     mandatory dependencies resolve, stale upstream pins.
  D. Source/provenance: material claims identify sources when the
     node requires them, referenced sources exist and are not
     UNTRUSTED, unsupported assertions and unlabeled inferences are
     marked NOT_VERIFIED (never silently passed).
  E. Semantic advisory (ruleset ``semantic-advisory-1.0``, D22):
     heuristic checks (long sentences, empty sections, undefined
     terms, vague language). Findings are labelled ``advisory=True``
     and ALWAYS status NOT_VERIFIED — never a deterministic PASS.
     The provider-backed path (``semantic_mode="provider"``) raises a
     clear configuration error when no provider is configured instead
     of producing a fake review.

Every run is persisted as a ValidationRun + ValidationFindings; a
re-run creates a new run (history is never overwritten). Findings
already covered by a waiver are marked with that waiver at run time.

The release threshold (spec 9) is evaluated by
``evaluate_document_readiness`` / ``evaluate_project_readiness``:
READY_FOR_EXPORT requires no unwaived error-level FAIL on mandatory
checks, mandatory dependencies resolved, source checks complete or
waived, and a valid Approval on the exact current revision of every
approval-required document.
"""

from __future__ import annotations

import csv
import io
import json
import re
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domain.enums import (
    AuditEventType,
    DocumentStatus,
    PlanStatus,
    ValidationSeverity,
    ValidationStatus,
)
from app.domain.errors import ConflictError, NotFoundError, ProviderError, ProviderNotConfiguredError, ValidationError
from app.infra.providers.registry import is_provider_configured, resolve_adapter
from app.models.document import Document, DocumentRevision
from app.models.glossary import GlossaryTerm
from app.models.plan import Dependency, DocumentNode, DocumentPlan
from app.models.project import Project
from app.models.review import Waiver
from app.models.source import Source
from app.models.template import SchemaRevision, TemplateRevision
from app.models.user import User
from app.models.validation import (
    SEMANTIC_ADVISORY_RULESET_VERSION,
    VALIDATION_RULESET_VERSION,
    ValidationFinding,
    ValidationRun,
)
from app.services import audit_service, local_draft, provider_usage, review_service

ALLOWED_EXTENSIONS = {"md", "json", "csv", "txt"}
DEFAULT_FRONT_MATTER_REQUIRED = [
    "document_id", "project_id", "title", "version", "status",
]
# Front-matter fields whose documented null is legitimate when nothing
# is pinned (spec 11: "If genuinely unknown, use documented null").
FRONT_MATTER_NULLABLE = {"schema_version", "template_id"}
BLOCKING_SEVERITIES = {ValidationSeverity.CRITICAL, ValidationSeverity.MAJOR}

# Inference / vagueness vocabulary for layer D/E (deterministic lists,
# documented here — not a language model).
_INFERENCE_WORDS = ("likely", "probably", "presumably", "assumed", "presumably", "it seems", "appears to")
_VAGUE_WORDS = ("various", "several", "appropriate", "etc.", "and so on", "somehow", "in due course")
_LABELS = ("SOURCE_FACT", "USER_REQUIREMENT", "INFERENCE", "RECOMMENDATION",
           "GENERATED_PROPOSAL", "NEEDS_INPUT", "ASSUMPTION", "NOT_VERIFIED", "UNRESOLVED_REFERENCE")
_DATE_LABELS = ("release date", "effective date", "deadline", "due date", "review date")
_DATE_RE = re.compile(
    r"(?i)\b(release date|effective date|deadline|due date|review date)\s*[:\-]\s*(\d{4}-\d{2}-\d{2})"
)
_DOC_ID_RE = re.compile(r"\bDOC-\d{3,}\b")
_LINK_RE = re.compile(r"\[[^\]]*\]\(([^)\s]+)\)")
_GLOSSARY_SECTIONS = {"definitions", "glossary", "terminology"}
_TERM_LINE_RE = re.compile(r"^[-*\s]*\*?\*?([A-Za-z][A-Za-z0-9 _\-/]{1,60})\*?\*?\s*[:\u2013\u2014-]\s*(.+)$")


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip().lower())


def _contains_verbatim(content: str, clause: str) -> bool:
    """Verbatim clause match (R2.6): the clause appears as a
    contiguous substring after collapsing every run of whitespace
    (spaces, newlines, indentation) to a single space, case
    sensitively. Line-wrapping never breaks a match; any changed
    word does. A blank clause never matches."""
    if not clause or not clause.strip():
        return False
    haystack = re.sub(r"\s+", " ", content or "")
    needle = re.sub(r"\s+", " ", clause.strip())
    return needle in haystack


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+", text or "") if s.strip()]


def _word_count(text: str) -> int:
    return len(re.findall(r"[A-Za-z0-9]+", text or ""))


class _Collector:
    """Accumulates finding dicts for one run."""

    def __init__(self):
        self.findings: list[dict] = []

    def add(self, *, layer, rule_id, severity, status, message,
            section=None, locator=None, evidence=None, expected="",
            explanation="", action="", level="error", advisory=False,
            ruleset=VALIDATION_RULESET_VERSION):
        self.findings.append({
            "layer": layer, "rule_id": rule_id, "severity": severity,
            "status": status, "message": message, "section": section,
            "locator": locator, "evidence": evidence or {},
            "expected": expected, "explanation": explanation,
            "recommended_action": action, "level": level,
            "advisory": advisory, "ruleset_version": ruleset,
        })

    def fail(self, **kw):
        self.add(status=ValidationStatus.FAIL, **kw)

    def passed(self, *, layer, rule_id, message, section=None, evidence=None):
        self.add(layer=layer, rule_id=rule_id, severity=ValidationSeverity.INFO,
                 status=ValidationStatus.PASS, message=message, section=section,
                 evidence=evidence or {},
                 expected="The check passes.",
                 explanation="The check was performed and passed.",
                 action="", level="error")


# ---------------------------------------------------------------------------
# Content parsing helpers
# ---------------------------------------------------------------------------

def _parse_markdown(content: str):
    """Return (front_matter dict|None, fm_error|None, body, sections)."""
    fm_error = None
    fm: dict | None = None
    body = content
    if content.startswith("---\n"):
        end = content.find("\n---", 4)
        if end == -1:
            fm_error = "front matter opening '---' has no closing '---'"
        else:
            import yaml

            try:
                fm = yaml.safe_load(content[4:end]) or {}
                if not isinstance(fm, dict):
                    fm_error = "front matter is not a YAML mapping"
                    fm = None
            except yaml.YAMLError as exc:
                fm_error = f"front matter YAML is invalid: {exc}"
                fm = None
            body = content[end + 4:].lstrip("\n")
    sections = local_draft.split_sections(body)
    return fm, fm_error, body, sections


def _extract_glossary(sections) -> dict[str, str]:
    """term (normalized) -> definition (normalized), from Definitions /
    Glossary / Terminology sections only."""
    terms: dict[str, str] = {}
    for title, body in sections:
        if title.strip().lower() not in _GLOSSARY_SECTIONS:
            continue
        for line in body.splitlines():
            m = _TERM_LINE_RE.match(line.strip())
            if m:
                terms[_norm(m.group(1))] = _norm(m.group(2))
    return terms


def _extract_labelled_dates(sections) -> dict[str, str]:
    dates: dict[str, str] = {}
    for _title, body in sections:
        for m in _DATE_RE.finditer(body):
            dates[_norm(m.group(1))] = m.group(2)
    return dates


# M5: the number stated for a glossary term. A "number" is the first
# numeric token; comparison is numeric, so "100" and "100.0" agree.
_NUMBER_RE = re.compile(r"-?\d+(?:,\d{3})*(?:\.\d+)?")


def _parse_number(raw: str) -> float | None:
    try:
        return float(raw.replace(",", ""))
    except (TypeError, ValueError):
        return None


def _number_near_term(text: str, term: str) -> str | None:
    """The number stated for ``term`` in ``text``: the numeric token
    nearest after the first mention of the term in the first sentence
    that mentions it (the value usually follows the term: "the rate
    limit is 100"); when no number follows the term, the nearest one
    before it. None when the term is never mentioned with a number
    beside it.

    Heuristic, documented: a sentence that restates the term ("the
    rate limit was 50; the rate limit is now 100") resolves to the
    number after the FIRST mention, which may not be the current
    value. The plan glossary's canonical value is the arbiter — a
    human reading the finding decides which number is right.
    """
    term_re = re.compile(r"\b" + re.escape(term) + r"\b", re.IGNORECASE)
    for sentence in _sentences(text or ""):
        m = term_re.search(sentence)
        if m is None:
            continue
        numbers = list(_NUMBER_RE.finditer(sentence))
        if not numbers:
            continue
        after = [n for n in numbers if n.start() >= m.end()]
        if after:
            return min(after, key=lambda n: n.start()).group(0)
        before = [n for n in numbers if n.end() <= m.start()]
        if before:
            return max(before, key=lambda n: n.end()).group(0)
        return min(numbers, key=lambda n: abs(n.start() - m.start())).group(0)
    return None


def _check_json_against_schema(data, fields: list) -> list[str]:
    """Return a list of schema violations for a parsed JSON value."""
    problems: list[str] = []
    if not isinstance(data, dict):
        return ["JSON document root is not an object; schema fields cannot be checked"]
    for field in fields or []:
        name = field.get("name")
        if not name:
            continue
        if field.get("required") and name not in data:
            problems.append(f"required field '{name}' is missing")
            continue
        if name not in data:
            continue
        value = data[name]
        ftype = (field.get("type") or "").lower()
        if ftype == "string" and not isinstance(value, str):
            problems.append(f"field '{name}' should be a string, got {type(value).__name__}")
        elif ftype == "integer" and not isinstance(value, int):
            problems.append(f"field '{name}' should be an integer, got {type(value).__name__}")
        elif ftype == "number" and not isinstance(value, (int, float)):
            problems.append(f"field '{name}' should be a number, got {type(value).__name__}")
        elif ftype == "boolean" and not isinstance(value, bool):
            problems.append(f"field '{name}' should be a boolean, got {type(value).__name__}")
        allowed = field.get("allowed_values")
        if allowed is not None and value not in allowed:
            problems.append(f"field '{name}' value {value!r} is not in allowed values {allowed}")
        constraints = field.get("constraints") or {}
        if isinstance(value, (int, float)):
            if "minimum" in constraints and value < constraints["minimum"]:
                problems.append(f"field '{name}' value {value} is below minimum {constraints['minimum']}")
            if "maximum" in constraints and value > constraints["maximum"]:
                problems.append(f"field '{name}' value {value} is above maximum {constraints['maximum']}")
    return problems


# ---------------------------------------------------------------------------
# Validation run
# ---------------------------------------------------------------------------

def run_validation(
    db: Session, *, document: Document, actor: User,
    revision_id: uuid.UUID | None = None, semantic_mode: str = "advisory",
    template_revision_id: uuid.UUID | None = None,
) -> ValidationRun:
    """Run all deterministic layers (+ heuristic advisory layer E) on
    one exact revision and persist the run + findings.

    ``template_revision_id`` (R2.3): check the revision against a
    DIFFERENT template revision than the one it pins — the template
    content (layer B) and the schema it names (layer A) come from
    that revision instead. The run still targets the exact document
    revision; which template version was checked is recorded in
    ``run.evidence["template_impact"]`` (``checked_version`` vs the
    revision's ``pinned_version``). Without the override the pinned
    template is used, exactly as before.
    """
    if semantic_mode not in ("advisory", "provider"):
        raise ValidationError("semantic_mode must be 'advisory' or 'provider'")
    if semantic_mode == "provider" and not is_provider_configured():
        # Honest configuration error (D22): never a fake AI review.
        raise ProviderNotConfiguredError(
            "no AI provider configured: provider-backed semantic review is "
            "unavailable; use semantic_mode='advisory' for the labelled "
            "heuristic review, or configure a provider adapter"
        )
    revision = None
    if revision_id is not None:
        revision = db.get(DocumentRevision, revision_id)
        if revision is None or revision.document_id != document.id:
            raise NotFoundError(f"document revision '{revision_id}' not found for this document")
    else:
        if document.current_revision_id is None:
            raise ConflictError("document has no revision to validate")
        revision = db.get(DocumentRevision, document.current_revision_id)
    if revision is None:
        raise NotFoundError("document revision not found")

    project = db.get(Project, document.project_id)
    plan = db.get(DocumentPlan, document.plan_id) if document.plan_id else None
    node = None
    if plan is not None:
        node = db.execute(
            select(DocumentNode).where(
                DocumentNode.plan_id == plan.id, DocumentNode.node_id == document.node_id
            )
        ).scalar_one_or_none()
    template_content: dict = {}
    # R2.3 override: the checked template comes from the given
    # revision, not from the pin. The schema follows the override
    # template's content when it names one; otherwise the pinned
    # schema still applies (no schema change in this revision).
    override_trev = None
    if template_revision_id is not None:
        override_trev = db.get(TemplateRevision, template_revision_id)
        if override_trev is None:
            raise NotFoundError(
                f"template revision '{template_revision_id}' not found")
        template_content = override_trev.content or {}
    if revision.template_id is not None:
        trev = db.execute(
            select(TemplateRevision).where(
                TemplateRevision.template_id == revision.template_id,
                TemplateRevision.version == revision.template_version,
            )
        ).scalar_one_or_none()
        if trev is not None and override_trev is None:
            template_content = trev.content or {}
    schema_fields: list = []
    if revision.schema_id is not None:
        srev = db.execute(
            select(SchemaRevision).where(
                SchemaRevision.schema_id == revision.schema_id,
                SchemaRevision.version == revision.schema_version,
            )
        ).scalar_one_or_none()
        if srev is not None:
            schema_fields = srev.fields or []
    if override_trev is not None:
        new_schema_id = (override_trev.content or {}).get("schema_id")
        if new_schema_id is not None:
            new_schema_version = (override_trev.content or {}).get("schema_version")
            if new_schema_version is not None:
                srev = db.execute(
                    select(SchemaRevision).where(
                        SchemaRevision.schema_id == new_schema_id,
                        SchemaRevision.version == new_schema_version,
                    )
                ).scalar_one_or_none()
            else:
                # No version named: the schema's current (latest) revision.
                srev = db.execute(
                    select(SchemaRevision).where(
                        SchemaRevision.schema_id == new_schema_id
                    ).order_by(SchemaRevision.version.desc())
                ).scalars().first()
            if srev is not None:
                schema_fields = srev.fields or []

    # Siblings: every other document in the project with its current revision.
    siblings = db.execute(
        select(Document).where(Document.project_id == document.project_id)
        .order_by(Document.document_id)
    ).scalars().all()
    sibling_revisions: dict[uuid.UUID, DocumentRevision] = {}
    for sib in siblings:
        if sib.current_revision_id is not None:
            rev = db.get(DocumentRevision, sib.current_revision_id)
            if rev is not None:
                sibling_revisions[sib.id] = rev
    sources = db.execute(
        select(Source).where(Source.project_id == document.project_id)
    ).scalars().all()
    source_by_id = {s.id: s for s in sources}
    dependencies = []
    if plan is not None:
        dependencies = db.execute(
            select(Dependency).where(Dependency.plan_id == plan.id)
        ).scalars().all()
    # M5: the plan's shared glossary — the canonical term list every
    # document is checked against (layer C).
    glossary_terms: list[GlossaryTerm] = []
    if plan is not None:
        glossary_terms = list(db.execute(
            select(GlossaryTerm).where(GlossaryTerm.plan_id == plan.id)
            .order_by(GlossaryTerm.term_norm)
        ).scalars().all())
    waivers = db.execute(
        select(Waiver).where(Waiver.project_id == document.project_id)
    ).scalars().all()

    content = revision.content or ""
    fmt = (revision.format or "markdown").lower()
    c = _Collector()
    fm, fm_error, body, sections = _parse_markdown(content) if fmt == "markdown" else (None, None, content, [])
    section_titles = [t for t, _ in sections]
    section_map = {t.lower(): b for t, b in sections}

    # --- Layer A: package / file -------------------------------------------
    _layer_a(c, document=document, content=content, fmt=fmt, siblings=siblings,
             fm=fm, fm_error=fm_error, sections=sections, schema_fields=schema_fields)

    # --- Layer B: structure -------------------------------------------------
    _layer_b(c, document=document, node=node, template_content=template_content,
             content=content, fmt=fmt, fm=fm, fm_error=fm_error,
             sections=sections, section_titles=section_titles, section_map=section_map)

    # --- Layer C: cross-document -------------------------------------------
    _layer_c(c, db=db, document=document, revision=revision, plan=plan, node=node,
             body=body, sections=sections, siblings=siblings,
             sibling_revisions=sibling_revisions, dependencies=dependencies,
             glossary_terms=glossary_terms)

    # --- Layer D: source / provenance --------------------------------------
    _layer_d(c, document=document, revision=revision, node=node,
             content=content, body=body, source_by_id=source_by_id)

    # --- Layer E: semantic advisory (heuristic, labelled) ------------------
    # Provider-backed review (D22): a real provider call. On any
    # provider failure or unparseable response this raises BEFORE the
    # run is persisted (no run, no fake findings) — see
    # _provider_semantic_review.
    provider_info: dict | None = None
    if semantic_mode == "advisory":
        _layer_e(c, body=body, sections=sections)
    else:  # semantic_mode == "provider" (configured check passed above)
        # P4: provider spend is provider spend — the same daily
        # budget gates the advisory review call, checked before the
        # adapter is resolved.
        provider_usage.check_token_budget(
            db, project_id=document.project_id, actor_id=actor.id,
        )
        adapter = resolve_adapter()
        provider_info = {
            "provider_name": adapter.provider_name,
            "model_name": adapter.model_name,
        }
        _provider_semantic_review(c, adapter=adapter, document=document, content=content, actor=actor)

    # --- Persist ------------------------------------------------------------
    counts: dict[str, int] = {}
    for f in c.findings:
        counts[f["status"].value] = counts.get(f["status"].value, 0) + 1
    has_blocking_fail = any(
        f["status"] == ValidationStatus.FAIL and f["level"] == "error"
        and f["severity"] in BLOCKING_SEVERITIES
        for f in c.findings
    )
    has_any_fail = any(
        f["status"] == ValidationStatus.FAIL and f["level"] == "error"
        for f in c.findings
    )
    status = ValidationStatus.FAIL if has_any_fail else ValidationStatus.PASS
    limitations = [
        "Semantic findings (layer E) are heuristic advisory checks from "
        f"ruleset {SEMANTIC_ADVISORY_RULESET_VERSION}; they are not a "
        "language-model review and never produce a deterministic PASS.",
    ]
    if semantic_mode == "provider" and provider_info is not None:
        limitations.append(
            "Semantic review (layer E) was performed by provider "
            f"{provider_info['provider_name']}/{provider_info['model_name']}; "
            "its findings are advisory only (ruleset "
            f"{SEMANTIC_ADVISORY_RULESET_VERSION}), always NOT_VERIFIED, "
            "and never a deterministic PASS. The provider's judgement was "
            "not independently verified."
        )
    else:
        limitations.append("No AI provider is configured; no model-assisted review was performed.")
    if override_trev is not None:
        # R2.3: this run checked the revision against a NEWER template
        # revision than the one it pins — say so plainly in the record,
        # or a later reader mistakes the findings for a pin check.
        limitations.append(
            "Checked against template revision "
            f"v{override_trev.version} (the revision pins "
            f"v{revision.template_version}); layer B and the schema "
            "part of layer A use the new template, the other layers "
            "are template-independent."
        )
    run = ValidationRun(
        project_id=document.project_id, document_id=document.id,
        target_revision_id=revision.id, target_revision_version=revision.version,
        ruleset_version=VALIDATION_RULESET_VERSION, semantic_mode=semantic_mode,
        status=status, summary=counts,
        evidence={
            "checks_run": sorted({f["rule_id"] for f in c.findings}),
            "layers": ["A", "B", "C", "D", "E"],
            "target_format": fmt,
            "blocking_fail": has_blocking_fail,
            **({"provider_name": provider_info["provider_name"],
                "model_name": provider_info["model_name"]} if provider_info else {}),
            **({"template_impact": {
                "template_id": str(override_trev.template_id),
                "checked_version": override_trev.version,
                "pinned_version": revision.template_version,
            }} if override_trev is not None else {}),
        },
        limitations=limitations,
        created_by_id=actor.id,
    )
    db.add(run)
    db.flush()
    for f in c.findings:
        finding = ValidationFinding(
            run_id=run.id, project_id=document.project_id, document_id=document.id,
            target_revision_id=revision.id, section=f["section"], locator=f["locator"],
            layer=f["layer"], rule_id=f["rule_id"], ruleset_version=f["ruleset_version"],
            severity=f["severity"], status=f["status"], level=f["level"],
            advisory=f["advisory"], message=f["message"], evidence=f["evidence"],
            expected=f["expected"], explanation=f["explanation"],
            recommended_action=f["recommended_action"],
        )
        for w in waivers:
            if review_service.waiver_covers_finding(w, finding):
                finding.waived_by_waiver_id = w.id
                finding.disposition = {
                    "status": "waived", "by": str(w.approver_id),
                    "at": w.created_at.isoformat() if w.created_at else None,
                    "note": w.reason,
                }
                break
        db.add(finding)
    db.flush()
    audit_service.record_event(
        db, event_type=AuditEventType.VALIDATION_COMPLETED, user_id=actor.id,
        project_id=document.project_id, entity_type="validation_run",
        entity_id=str(run.id),
        detail={"document_id": str(document.id), "revision_id": str(revision.id),
                "revision_version": revision.version, "status": status.value,
                "summary": counts, "semantic_mode": semantic_mode,
                **({"template_impact": {
                    "template_id": str(override_trev.template_id),
                    "checked_version": override_trev.version,
                    "pinned_version": revision.template_version,
                }} if override_trev is not None else {})},
    )
    return run


# ---------------------------------------------------------------------------
# Layers
# ---------------------------------------------------------------------------

def _layer_a(c, *, document, content, fmt, siblings, fm, fm_error, sections, schema_fields):
    # Safe path: no traversal, no absolute path, no backslash, no empty segments.
    path = document.path or ""
    unsafe = (
        not path or path.startswith("/") or ".." in path.split("/")
        or "\\" in path or "//" in path or "\x00" in path
    )
    if unsafe:
        c.fail(layer="A", rule_id="VAL-PATH-SAFE", severity=ValidationSeverity.CRITICAL,
               message=f"document path '{path}' is not safe (traversal, absolute, or empty segments)",
               evidence={"path": path},
               expected="Paths are relative, unique, and contain no '..', backslash, or empty segment.",
               explanation="An unsafe path could escape the package tree or collide with another file.",
               action="Change the plan node path to a safe relative path.")
    else:
        dupes = [s for s in siblings if s.id != document.id and s.path == path]
        if dupes:
            c.fail(layer="A", rule_id="VAL-PATH-SAFE", severity=ValidationSeverity.CRITICAL,
                   message=f"document path '{path}' is used by more than one document",
                   evidence={"path": path, "other_document_id": str(dupes[0].id)},
                   expected="Every document path is unique within the project.",
                   explanation="Two documents would overwrite each other in the export package.",
                   action="Change one of the duplicate paths in the plan.")
        else:
            c.passed(layer="A", rule_id="VAL-PATH-SAFE",
                     message=f"document path '{path}' is safe and unique",
                     evidence={"path": path})
    ext = path.rsplit(".", 1)[-1].lower() if "." in path else ""
    if ext and ext not in ALLOWED_EXTENSIONS:
        c.fail(layer="A", rule_id="VAL-FILENAME", severity=ValidationSeverity.MAJOR,
               message=f"extension '.{ext}' is not an allowed output extension",
               evidence={"path": path, "extension": ext},
               expected="Extensions are one of: md, json, csv, txt.",
               explanation="An unlisted extension cannot be packaged or rendered by the engine.",
               action="Change the node path to an allowed extension.")
    elif not ext:
        c.fail(layer="A", rule_id="VAL-FILENAME", severity=ValidationSeverity.MAJOR,
               message=f"document path '{path}' has no file extension",
               evidence={"path": path},
               expected="Every document path carries an allowed extension.",
               explanation="Without an extension the file format is ambiguous.",
               action="Add an allowed extension to the node path.")
    else:
        c.passed(layer="A", rule_id="VAL-FILENAME",
                 message=f"filename extension '.{ext}' is allowed", evidence={"extension": ext})
    # UTF-8 validity.
    try:
        content.encode("utf-8")
        c.passed(layer="A", rule_id="VAL-UTF8", message="content is valid UTF-8")
    except UnicodeEncodeError as exc:
        c.fail(layer="A", rule_id="VAL-UTF8", severity=ValidationSeverity.CRITICAL,
               message=f"content is not valid UTF-8: {exc}",
               evidence={"error": str(exc)},
               expected="Document content is valid UTF-8 text.",
               explanation="Invalid bytes cannot be stored or exported reliably.",
               action="Re-save the document as UTF-8.")
    # Format-specific parse checks.
    if fmt == "markdown":
        if fm_error:
            c.fail(layer="A", rule_id="VAL-MD-PARSE", severity=ValidationSeverity.MAJOR,
                   message=f"Markdown front matter is invalid: {fm_error}",
                   evidence={"error": fm_error},
                   expected="YAML front matter parses as a mapping with a closing '---'.",
                   explanation="Downstream tools read document metadata from front matter.",
                   action="Fix the YAML front matter.")
        else:
            fence_count = content.count("```")
            if fence_count % 2 != 0:
                c.fail(layer="A", rule_id="VAL-MD-PARSE", severity=ValidationSeverity.MAJOR,
                       message="Markdown has an unclosed fenced code block",
                       evidence={"fence_markers": fence_count},
                       expected="Every ``` fence is closed.",
                       explanation="An unclosed fence swallows the rest of the document in renderers.",
                       action="Close the fenced code block.")
            elif not sections:
                c.fail(layer="A", rule_id="VAL-MD-PARSE", severity=ValidationSeverity.MAJOR,
                       message="Markdown has no '##' sections",
                       evidence={"sections": 0},
                       expected="A Markdown deliverable has at least one '##' section.",
                       explanation="A section-less document cannot be checked against the plan.",
                       action="Add the required sections from the plan node.")
            else:
                c.passed(layer="A", rule_id="VAL-MD-PARSE",
                         message=f"Markdown parses: {len(sections)} section(s), front matter valid",
                         evidence={"sections": len(sections)})
    elif fmt == "json":
        try:
            data = json.loads(content)
        except json.JSONDecodeError as exc:
            c.fail(layer="A", rule_id="VAL-JSON-PARSE", severity=ValidationSeverity.CRITICAL,
                   message=f"JSON does not parse: {exc}",
                   evidence={"error": str(exc)},
                   expected="The document is valid JSON.",
                   explanation="Invalid JSON cannot be consumed by downstream tools.",
                   action="Fix the JSON syntax.")
            return
        c.passed(layer="A", rule_id="VAL-JSON-PARSE", message="JSON parses")
        if schema_fields:
            problems = _check_json_against_schema(data, schema_fields)
            if problems:
                c.fail(layer="A", rule_id="VAL-JSON-SCHEMA", severity=ValidationSeverity.MAJOR,
                       message="JSON does not satisfy the pinned schema: " + "; ".join(problems),
                       evidence={"problems": problems},
                       expected="All required schema fields are present with valid types and values.",
                       explanation="A schema violation means the structured data does not match its contract.",
                       action="Fix the JSON fields listed, or update the schema version.")
            else:
                c.passed(layer="A", rule_id="VAL-JSON-SCHEMA",
                         message="JSON satisfies the pinned schema",
                         evidence={"fields_checked": len(schema_fields)})
    elif fmt == "csv":
        try:
            reader = csv.reader(io.StringIO(content))
            rows = [r for r in reader if r]
        except csv.Error as exc:
            c.fail(layer="A", rule_id="VAL-CSV", severity=ValidationSeverity.MAJOR,
                   message=f"CSV does not parse: {exc}",
                   evidence={"error": str(exc)},
                   expected="The document is valid CSV.",
                   explanation="Invalid CSV cannot be read as a register or table.",
                   action="Fix the CSV syntax.")
            return
        if not rows:
            c.fail(layer="A", rule_id="VAL-CSV", severity=ValidationSeverity.MAJOR,
                   message="CSV is empty (no header row)",
                   evidence={"rows": 0},
                   expected="A CSV document has a header row and at least one data row.",
                   explanation="An empty CSV carries no register data.",
                   action="Add a header row and data rows.")
        else:
            header_len = len(rows[0])
            bad = [i + 1 for i, r in enumerate(rows[1:], start=1) if len(r) != header_len]
            if bad:
                c.fail(layer="A", rule_id="VAL-CSV", severity=ValidationSeverity.MAJOR,
                       message=f"CSV rows {bad} do not match the header column count ({header_len})",
                       evidence={"header_columns": header_len, "bad_rows": bad},
                       expected="Every data row has the same number of columns as the header.",
                       explanation="Ragged rows break register imports.",
                       action="Fix the column count of the listed rows.")
            else:
                c.passed(layer="A", rule_id="VAL-CSV",
                         message=f"CSV valid: {len(rows) - 1} data row(s), {header_len} column(s)",
                         evidence={"rows": len(rows) - 1, "columns": header_len})


def _layer_b(c, *, document, node, template_content, content, fmt, fm, fm_error,
             sections, section_titles, section_map):
    if fmt != "markdown":
        return
    # Required sections (+ order) from the plan node.
    required = list((node.required_sections or []) if node is not None else [])
    if required:
        lowered = [t.lower() for t in section_titles]
        missing = [r for r in required if r.lower() not in lowered]
        for r in missing:
            c.fail(layer="B", rule_id="VAL-REQUIRED-SECTIONS", severity=ValidationSeverity.MAJOR,
                   message=f"required section '{r}' is missing",
                   section=r,
                   evidence={"required": required, "present": section_titles},
                   expected=f"All required sections are present: {', '.join(required)}.",
                   explanation="The plan node declares this section mandatory for this document.",
                   action=f"Add section '{r}' (generate, regenerate the section, or revise).")
        if not missing:
            present_in_order = [t for t in section_titles if t.lower() in [r.lower() for r in required]]
            expected_order = [r for r in required if r.lower() in lowered]
            if [t.lower() for t in present_in_order] != [r.lower() for r in expected_order]:
                c.fail(layer="B", rule_id="VAL-SECTION-ORDER", severity=ValidationSeverity.MAJOR,
                       message="required sections are present but out of order",
                       evidence={"present_order": present_in_order, "expected_order": expected_order},
                       expected="Required sections appear in the plan order: " + ", ".join(required) + ".",
                       explanation="Section order is part of the document contract.",
                       action="Reorder the sections to match the plan.")
            else:
                c.passed(layer="B", rule_id="VAL-REQUIRED-SECTIONS",
                         message=f"all {len(required)} required section(s) present and in order",
                         evidence={"required": required})
    # R2.6: verbatim-clause contract from the plan node. A required
    # clause must appear verbatim in the output; a forbidden clause
    # must not appear at all. MAJOR + blocking, like required
    # sections — and deliberately NOT auto-repairable: where a clause
    # belongs in the text is a meaning decision (inserting it at an
    # arbitrary position would change the document), so the repair
    # path is the provider revise / QC loop, not deterministic
    # surgery (the same reason VAL-PLACEHOLDER is not repairable).
    required_clauses = [cl for cl in ((node.required_clauses or []) if node is not None else [])
                        if isinstance(cl, str) and cl.strip()]
    for clause in required_clauses:
        if not _contains_verbatim(content, clause):
            c.fail(layer="B", rule_id="VAL-REQUIRED-TEXT", severity=ValidationSeverity.MAJOR,
                   message=f"required clause is missing verbatim: '{clause[:120]}'",
                   evidence={"clause": clause},
                   expected="Every required clause appears verbatim in the document.",
                   explanation="The plan node declares this clause mandatory; a paraphrase does not satisfy it.",
                   action="Reproduce the clause verbatim in the document (generate/revise with the clause in the prompt).")
    if required_clauses and all(_contains_verbatim(content, cl) for cl in required_clauses):
        c.passed(layer="B", rule_id="VAL-REQUIRED-TEXT",
                 message=f"all {len(required_clauses)} required clause(s) present verbatim",
                 evidence={"required_clauses": required_clauses})
    forbidden_clauses = [cl for cl in ((node.forbidden_clauses or []) if node is not None else [])
                         if isinstance(cl, str) and cl.strip()]
    for clause in forbidden_clauses:
        if _contains_verbatim(content, clause):
            c.fail(layer="B", rule_id="VAL-FORBIDDEN-TEXT", severity=ValidationSeverity.MAJOR,
                   message=f"forbidden clause appears in the document: '{clause[:120]}'",
                   evidence={"clause": clause},
                   expected="No forbidden clause appears in the document.",
                   explanation="The plan node forbids this text; its presence is a contract violation.",
                   action="Remove the forbidden clause from the document (generate/revise without it).")
    if forbidden_clauses and not any(_contains_verbatim(content, cl) for cl in forbidden_clauses):
        c.passed(layer="B", rule_id="VAL-FORBIDDEN-TEXT",
                 message=f"none of the {len(forbidden_clauses)} forbidden clause(s) present",
                 evidence={"forbidden_clauses": forbidden_clauses})
    # Required front matter (template-declared, else the default set).
    fm_required = (template_content or {}).get("front_matter_required") or DEFAULT_FRONT_MATTER_REQUIRED
    if fm is None:
        if fm_error:
            c.fail(layer="B", rule_id="VAL-FRONT-MATTER", severity=ValidationSeverity.CRITICAL,
                   message=f"required metadata is unreadable: {fm_error}",
                   evidence={"error": fm_error},
                   expected="Valid YAML front matter with all required fields.",
                   explanation="Front matter carries the document's identity and provenance.",
                   action="Repair the front matter block.")
    else:
        missing_fm = [
            f for f in fm_required
            if f not in fm or (fm[f] in (None, "") and f not in FRONT_MATTER_NULLABLE)
        ]
        if missing_fm:
            c.fail(layer="B", rule_id="VAL-FRONT-MATTER", severity=ValidationSeverity.MAJOR,
                   message=f"front matter is missing required fields: {', '.join(missing_fm)}",
                   evidence={"missing": missing_fm, "present": sorted(fm.keys())},
                   expected="Front matter contains: " + ", ".join(fm_required) + ".",
                   explanation="Missing metadata breaks the document index and manifest.",
                   action="Populate the missing front matter fields.")
        else:
            c.passed(layer="B", rule_id="VAL-FRONT-MATTER",
                     message="all required front matter fields are present",
                     evidence={"fields": fm_required})
    # Unresolved mandatory placeholders. Only the bracketed marker
    # form counts: the Provenance section documents the marker
    # vocabulary in plain words ("Markers: NEEDS_INPUT, ..."), which
    # is not an unresolved placeholder.
    needs = content.count("[NEEDS_INPUT]")
    unresolved = content.count("[UNRESOLVED_REFERENCE]")
    if needs or unresolved:
        c.fail(layer="B", rule_id="VAL-PLACEHOLDER", severity=ValidationSeverity.MAJOR,
               message=f"unresolved mandatory placeholders: {needs} NEEDS_INPUT, {unresolved} UNRESOLVED_REFERENCE",
               evidence={"NEEDS_INPUT": needs, "UNRESOLVED_REFERENCE": unresolved},
               expected="No mandatory placeholder remains unresolved in a releasable document.",
               explanation="Placeholders mark information the document still lacks; shipping them "
                           "would present gaps as content.",
               action="Supply the missing information (revise the section) or mark it explicitly out of scope.")
    else:
        c.passed(layer="B", rule_id="VAL-PLACEHOLDER", message="no unresolved mandatory placeholders")
    # Required tables / data blocks, when the template configures them.
    required_tables = (template_content or {}).get("required_tables") or []
    for table_spec in required_tables:
        title = table_spec if isinstance(table_spec, str) else table_spec.get("section", "")
        body_text = section_map.get((title or "").lower(), "")
        if "|" not in body_text:
            c.fail(layer="B", rule_id="VAL-DATA-BLOCK", severity=ValidationSeverity.MODERATE,
                   message=f"required table/data block is missing in section '{title}'",
                   section=title,
                   evidence={"section": title},
                   expected=f"Section '{title}' contains a Markdown table.",
                   explanation="The template declares a data block mandatory for this section.",
                   action=f"Add the required table to section '{title}'.")
    # Length limits, when the template configures them.
    formatting = (template_content or {}).get("formatting") or {}
    max_chars = formatting.get("max_length_chars")
    if isinstance(max_chars, int) and len(content) > max_chars:
        c.fail(layer="B", rule_id="VAL-LENGTH", severity=ValidationSeverity.MODERATE,
               message=f"document is {len(content)} characters, over the configured limit of {max_chars}",
               evidence={"length_chars": len(content), "limit_chars": max_chars},
               expected=f"Document length is at most {max_chars} characters.",
               explanation="Length limits keep documents within their intended scope.",
               action="Shorten the document or raise the configured limit.")


def _layer_c(c, *, db, document, revision, plan, node, body, sections, siblings,
             sibling_revisions, dependencies, glossary_terms=None):
    known_doc_ids = {s.document_id for s in siblings}
    known_paths = {s.path for s in siblings}
    # Document-ID references must resolve.
    refs = sorted(set(_DOC_ID_RE.findall(body or "")))
    unresolvable = [r for r in refs if r not in known_doc_ids]
    if unresolvable:
        c.fail(layer="C", rule_id="VAL-REF-RESOLVES", severity=ValidationSeverity.MAJOR,
               message=f"document references do not resolve: {', '.join(unresolvable)}",
               evidence={"unresolved": unresolvable, "known": sorted(known_doc_ids)},
               expected="Every DOC-xxx reference names a document in this project.",
               explanation="A dangling reference points the reader at a document that does not exist.",
               action="Fix the reference or add the missing document to the plan.")
    else:
        c.passed(layer="C", rule_id="VAL-REF-RESOLVES",
                 message=f"all {len(refs)} document reference(s) resolve" if refs else "no document references to resolve",
                 evidence={"references": refs})
    # Internal Markdown links to .md files must resolve to a plan path.
    link_targets = [t for t in _LINK_RE.findall(body or "") if t.endswith(".md") and not t.startswith("http")]
    bad_links = [t for t in link_targets if t not in known_paths and t.split("/")[-1] not in {p.split("/")[-1] for p in known_paths}]
    if bad_links:
        c.fail(layer="C", rule_id="VAL-REF-RESOLVES", severity=ValidationSeverity.MAJOR,
               message=f"internal links do not resolve: {', '.join(sorted(set(bad_links)))}",
               evidence={"unresolved_links": sorted(set(bad_links)), "known_paths": sorted(known_paths)},
               expected="Every internal link points at a document path in this project.",
               explanation="Broken internal links break navigation of the package.",
               action="Fix the link target or add the missing document.")
    # Terminology conflicts: same term, different definition.
    own_terms = _extract_glossary(sections)
    for sib in siblings:
        if sib.id == document.id:
            continue
        sib_rev = sibling_revisions.get(sib.id)
        if sib_rev is None:
            continue
        _, _, _, sib_sections = _parse_markdown(sib_rev.content or "")
        sib_terms = _extract_glossary(sib_sections)
        for term, definition in own_terms.items():
            if term in sib_terms and sib_terms[term] != definition:
                c.fail(layer="C", rule_id="VAL-TERM-CONFLICT", severity=ValidationSeverity.MAJOR,
                       message=f"terminology conflict: '{term}' is defined differently in "
                               f"'{document.title}' and '{sib.title}'",
                       section="Definitions",
                       evidence={"term": term, "this_definition": definition,
                                 "other_document": sib.document_id, "other_definition": sib_terms[term]},
                       expected="One term has one canonical definition across the package.",
                       explanation="Conflicting definitions make the package contradict itself.",
                       action=f"Agree one definition of '{term}' and update both documents.")
    # Labelled-date conflicts: same label, different value.
    own_dates = _extract_labelled_dates(sections)
    for sib in siblings:
        if sib.id == document.id:
            continue
        sib_rev = sibling_revisions.get(sib.id)
        if sib_rev is None:
            continue
        _, _, _, sib_sections = _parse_markdown(sib_rev.content or "")
        sib_dates = _extract_labelled_dates(sib_sections)
        for label, value in own_dates.items():
            if label in sib_dates and sib_dates[label] != value:
                c.fail(layer="C", rule_id="VAL-DATE-CONFLICT", severity=ValidationSeverity.MAJOR,
                       message=f"date conflict: '{label}' is {value} here but {sib_dates[label]} in '{sib.title}'",
                       evidence={"label": label, "this_value": value,
                                 "other_document": sib.document_id, "other_value": sib_dates[label]},
                       expected="One labelled date has one value across the package.",
                       explanation="Conflicting dates make the package internally inconsistent.",
                       action=f"Correct '{label}' in one of the two documents.")
    # M5: the plan glossary is the canonical term list. A document
    # that defines a glossary term differently from the plan
    # contradicts the plan, even when no sibling defines the term.
    glossary_by_norm = {_norm(t.term): t for t in (glossary_terms or [])}
    for term, definition in own_terms.items():
        glossary_term = glossary_by_norm.get(term)
        if glossary_term is not None and _norm(glossary_term.definition) != definition:
            c.fail(layer="C", rule_id="VAL-TERM-CONFLICT", severity=ValidationSeverity.MAJOR,
                   message=f"terminology conflict: '{term}' is defined differently in "
                           f"'{document.title}' and the plan glossary",
                   section="Definitions",
                   evidence={"term": term, "this_definition": definition,
                             "glossary_definition": glossary_term.definition,
                             "glossary_term_id": str(glossary_term.id)},
                   expected="One term has one canonical definition across the package.",
                   explanation="The plan glossary is the canonical definition; "
                               "a document that disagrees with it contradicts the plan.",
                   action=f"Agree one definition of '{term}' and update the document "
                          f"or the plan glossary.")
    # M5: numbers that must agree. For every glossary term with a
    # canonical value that states a number, the number this document
    # states for the term must agree with the canonical number and
    # with every sibling's stated number. A mismatch names both
    # documents (or the document and the plan glossary).
    numeric_checked = False
    for glossary_term in (glossary_terms or []):
        # The canonical number is the first number the canonical
        # value states (e.g. "100" in "100 requests per minute").
        m = _NUMBER_RE.search(glossary_term.canonical_value or "")
        canonical_raw = m.group(0) if m else None
        if canonical_raw is None:
            continue
        canonical_num = _parse_number(canonical_raw)
        if canonical_num is None:
            continue
        numeric_checked = True
        own_raw = _number_near_term(body or "", glossary_term.term)
        own_num = _parse_number(own_raw) if own_raw is not None else None
        if own_raw is not None and own_num != canonical_num:
            c.fail(layer="C", rule_id="VAL-NUMBER-CONFLICT", severity=ValidationSeverity.MAJOR,
                   message=f"number conflict: '{glossary_term.term}' is {own_raw} here but "
                           f"{canonical_raw} in the plan glossary",
                   evidence={"term": glossary_term.term, "this_value": own_raw,
                             "canonical_value": canonical_raw,
                             "glossary_term_id": str(glossary_term.id)},
                   expected="A glossary term with a canonical number states that number everywhere.",
                   explanation="The plan glossary fixes the number; a document that "
                               "states a different one contradicts the plan.",
                   action=f"Correct '{glossary_term.term}' to {canonical_raw}, or update "
                          f"the plan glossary's canonical value.")
        for sib in siblings:
            if sib.id == document.id:
                continue
            sib_rev = sibling_revisions.get(sib.id)
            if sib_rev is None:
                continue
            _, _, sib_body, _ = _parse_markdown(sib_rev.content or "")
            sib_raw = _number_near_term(sib_body or "", glossary_term.term)
            sib_num = _parse_number(sib_raw) if sib_raw is not None else None
            if own_raw is not None and sib_raw is not None and own_num != sib_num:
                c.fail(layer="C", rule_id="VAL-NUMBER-CONFLICT", severity=ValidationSeverity.MAJOR,
                       message=f"number conflict: '{glossary_term.term}' is {own_raw} here but "
                               f"{sib_raw} in '{sib.title}'",
                       evidence={"term": glossary_term.term, "this_value": own_raw,
                                 "other_document": sib.document_id, "other_value": sib_raw},
                       expected="A glossary term with a canonical number states that number everywhere.",
                       explanation="Two documents state different numbers for the same term; "
                                   "one of them contradicts the plan.",
                       action=f"Correct '{glossary_term.term}' in one of the two documents "
                              f"to the plan glossary's canonical value.")
    if not own_terms and not own_dates and not numeric_checked:
        c.passed(layer="C", rule_id="VAL-TERM-CONFLICT",
                 message="no glossary terms or labelled dates to compare across documents",
                 evidence={})
    # Duplicate document IDs / paths across the project.
    dup_ids = sorted({s.document_id for s in siblings if s.document_id == document.document_id and s.id != document.id})
    dup_paths = sorted({s.path for s in siblings if s.path == document.path and s.id != document.id})
    if dup_ids or dup_paths:
        c.fail(layer="C", rule_id="VAL-DUP-DOC", severity=ValidationSeverity.CRITICAL,
               message=f"duplicate document identity in project: ids={dup_ids}, paths={dup_paths}",
               evidence={"duplicate_ids": dup_ids, "duplicate_paths": dup_paths},
               expected="Document IDs and paths are unique within the project.",
               explanation="Duplicates make the export index ambiguous.",
               action="Rename the duplicate document ID or path in the plan.")
    # Mandatory dependencies must resolve to a document with a current revision.
    if plan is not None and node is not None:
        node_by_id = {s.node_id: s for s in siblings}
        for dep in dependencies:
            if dep.source_node_id != node.node_id:
                continue
            upstream = node_by_id.get(dep.target_node_id)
            if dep.mandatory and upstream is None:
                c.fail(layer="C", rule_id="VAL-DEP-RESOLVES", severity=ValidationSeverity.MAJOR,
                       message=f"mandatory dependency on node '{dep.target_node_id}' does not resolve to a document",
                       evidence={"dependency": f"{dep.source_node_id} -> {dep.target_node_id}",
                                 "type": dep.type.value if hasattr(dep.type, "value") else str(dep.type)},
                       expected="Every mandatory dependency resolves to an existing document.",
                       explanation="The document depends on upstream content that does not exist yet.",
                       action="Generate the upstream document or remove the dependency.")
            elif dep.mandatory and upstream is not None and upstream.current_revision_id is None:
                c.fail(layer="C", rule_id="VAL-DEP-RESOLVES", severity=ValidationSeverity.MAJOR,
                       message=f"mandatory dependency '{dep.target_node_id}' has no revision yet",
                       evidence={"dependency": f"{dep.source_node_id} -> {dep.target_node_id}"},
                       expected="Upstream documents have at least one revision before dependents release.",
                       explanation="The dependency exists but has no content to depend on.",
                       action="Generate the upstream document first.")
            elif upstream is not None and upstream.current_revision_id is not None:
                pinned = next(
                    (d for d in (revision.depends_on or [])
                     if d.get("node_id") == dep.target_node_id or d.get("document_id") == upstream.document_id),
                    None,
                )
                if pinned and pinned.get("revision_version") is not None:
                    if pinned["revision_version"] < _current_version(db, upstream):
                        c.fail(layer="C", rule_id="VAL-STALE-DEP", severity=ValidationSeverity.MODERATE,
                               message=f"upstream '{upstream.document_id}' has a newer revision "
                                       f"(v{_current_version(db, upstream)}) than the one pinned here "
                                       f"(v{pinned['revision_version']})",
                               evidence={"upstream": upstream.document_id,
                                         "pinned_version": pinned["revision_version"],
                                         "current_version": _current_version(db, upstream)},
                               expected="Dependents pin the current upstream revision, or are re-reviewed.",
                               explanation="The upstream document changed after this document was generated.",
                               action="Regenerate or review this document against the newer upstream revision.")


def _current_version(db: Session, document: Document) -> int:
    rev = db.get(DocumentRevision, document.current_revision_id) if document.current_revision_id else None
    return rev.version if rev is not None else 0


def _layer_d(c, *, document, revision, node, content, body, source_by_id):
    required_sources = list((node.source_requirements or []) if node is not None else [])
    refs = revision.source_refs or []
    if required_sources and not refs:
        c.fail(layer="D", rule_id="VAL-SOURCE-REQUIRED", severity=ValidationSeverity.MAJOR,
               message="node requires source material but this revision cites no sources",
               evidence={"source_requirements": required_sources, "source_refs": []},
               expected="Material claims identify their sources when the plan node requires them.",
               explanation="Without source citations the claims in this document cannot be traced.",
               action="Regenerate with sources attached, or revise the node to drop the source requirement.")
    elif refs:
        missing = [r for r in refs if r.get("source_id") not in {str(s) for s in source_by_id}]
        if missing:
            c.fail(layer="D", rule_id="VAL-SOURCE-EXISTS", severity=ValidationSeverity.MAJOR,
                   message=f"cited sources no longer exist in the project: {len(missing)} reference(s)",
                   evidence={"missing_refs": missing},
                   expected="Every cited source exists in the project with a recorded version and authority.",
                   explanation="A citation to a deleted source cannot be verified.",
                   action="Re-cite a current source or remove the stale reference.")
        untrusted = [
            r for r in refs
            if (source_by_id.get(uuid.UUID(r["source_id"])) is not None
                and source_by_id[uuid.UUID(r["source_id"])].authority.value == "UNTRUSTED")
        ]
        if untrusted:
            c.fail(layer="D", rule_id="VAL-SOURCE-AUTHORITY", severity=ValidationSeverity.MAJOR,
                   message=f"{len(untrusted)} cited source(s) are classified UNTRUSTED",
                   evidence={"untrusted_refs": untrusted},
                   expected="Material claims cite PRIMARY, REFERENCE, or CONSTRAINT sources — not UNTRUSTED ones.",
                   explanation="UNTRUSTED sources must not support material claims.",
                   action="Replace the UNTRUSTED source with an authoritative one, or label the claim NOT_VERIFIED.")
        if not missing and not untrusted:
            c.passed(layer="D", rule_id="VAL-SOURCE-EXISTS",
                     message=f"all {len(refs)} cited source(s) exist with recorded authority",
                     evidence={"cited": len(refs)})
    # M3: structured claims (revision.provenance["claims"]) that cite
    # a source id unknown to the project. A citation to a source that
    # does not exist is a fabricated link, not a supported claim —
    # the finding names the claim and the unknown source id.
    unknown_claims = [
        cl for cl in ((revision.provenance or {}).get("claims") or [])
        if cl.get("status") == "UNRESOLVED"
    ]
    if unknown_claims:
        c.fail(layer="D", rule_id="VAL-CLAIM-SOURCE-UNKNOWN", severity=ValidationSeverity.MAJOR,
               message=f"{len(unknown_claims)} claim(s) cite source id(s) that do not exist in this project",
               evidence={"claims": [
                   {"claim": cl.get("claim"), "source_id": cl.get("source_id"),
                    "locator": cl.get("locator")} for cl in unknown_claims[:3]
               ], "count": len(unknown_claims)},
               expected="Every cited source id is a source in this project, with a recorded version and authority.",
               explanation="A claim linked to a nonexistent source cannot be verified; the link may be invented.",
               action="Re-cite a current source for each flagged claim, or mark the claim [NOT_VERIFIED].")
    # Unsupported assertions: factual-looking lines with no claim label.
    if required_sources:
        unlabeled = []
        for line in (body or "").splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#") or stripped.startswith("---"):
                continue
            if any(f"[{label}]" in stripped for label in _LABELS):
                continue
            if re.search(r"\b\d{4}-\d{2}-\d{2}\b|\b\d+(?:\.\d+)?\s*(?:%|seconds|minutes|users|requests)\b", stripped):
                unlabeled.append(stripped[:160])
        if unlabeled:
            c.add(layer="D", rule_id="VAL-UNSUPPORTED-CLAIM", severity=ValidationSeverity.MODERATE,
                  status=ValidationStatus.NOT_VERIFIED,
                  message=f"{len(unlabeled)} factual-looking assertion(s) carry no source label",
                  evidence={"examples": unlabeled[:3], "count": len(unlabeled)},
                  expected="Material claims carry a [SOURCE_FACT] label with a locator, or are marked NOT_VERIFIED.",
                  explanation="An unlabeled number or date reads as a verified fact; the validator "
                              "cannot confirm it, so it is NOT_VERIFIED rather than passed.",
                  action="Add [SOURCE_FACT] citations or mark the assertions [NOT_VERIFIED].")
    # Inferences must be labelled.
    unlabeled_inference = []
    for line in (body or "").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if any(f"[{label}]" in stripped for label in _LABELS):
            continue
        if any(w in stripped.lower() for w in _INFERENCE_WORDS):
            unlabeled_inference.append(stripped[:160])
    if unlabeled_inference:
        c.add(layer="D", rule_id="VAL-INFERENCE-LABEL", severity=ValidationSeverity.MINOR,
              status=ValidationStatus.NOT_VERIFIED,
              message=f"{len(unlabeled_inference)} inference(s) are not labelled [ASSUMPTION]/[INFERENCE]",
              evidence={"examples": unlabeled_inference[:3], "count": len(unlabeled_inference)},
              expected="Inferences and recommendations are labelled as such.",
              explanation="Unlabelled inference reads as fact; it is NOT_VERIFIED, not passed.",
              action="Label the inferences [ASSUMPTION] or [INFERENCE].")


def _layer_e(c, *, body, sections):
    """Heuristic semantic-advisory checks (D22). Every finding here is
    NOT_VERIFIED and advisory — never a deterministic PASS."""
    limitation = ("Heuristic rule only: this check reads surface text, it does "
                  "not understand meaning. Treat the finding as a prompt for "
                  "human review, not as a verdict.")
    # Long sentences (clarity).
    long_sentences = []
    for sentence in _sentences(body or ""):
        words = _word_count(sentence)
        if words > 40:
            long_sentences.append({"words": words, "text": sentence[:160]})
    if long_sentences:
        c.add(layer="E", rule_id="SEM-LONG-SENTENCE", severity=ValidationSeverity.MINOR,
              status=ValidationStatus.NOT_VERIFIED, advisory=True,
              ruleset=SEMANTIC_ADVISORY_RULESET_VERSION,
              message=f"{len(long_sentences)} sentence(s) exceed 40 words (clarity)",
              evidence={"advisory": True, "limitation": limitation,
                        "examples": long_sentences[:3], "count": len(long_sentences)},
              expected="Sentences stay short enough for the intended reader to follow.",
              explanation="Very long sentences are harder to parse; a human should judge "
                          "whether each one is clear.",
              action="Consider splitting the flagged sentences.")
    # Empty / near-empty sections (completeness).
    thin = [(t, _word_count(b)) for t, b in sections if _word_count(b) < 10]
    for title, words in thin:
        c.add(layer="E", rule_id="SEM-EMPTY-SECTION", severity=ValidationSeverity.MINOR,
              status=ValidationStatus.NOT_VERIFIED, advisory=True,
              ruleset=SEMANTIC_ADVISORY_RULESET_VERSION,
              message=f"section '{title}' has only {words} word(s) (completeness)",
              section=title,
              evidence={"advisory": True, "limitation": limitation, "words": words},
              expected="Every section carries substantive content for its purpose.",
              explanation="A near-empty section may be a stub the reader cannot use.",
              action=f"Expand section '{title}' or remove it from the plan.")
    # Undefined backticked terms (audience fit / ambiguity).
    glossary = _extract_glossary(sections)
    backticked = sorted(set(re.findall(r"`([^`\n]{4,60})`", body or "")))
    undefined = [t for t in backticked if _norm(t) not in glossary and _norm(t) not in _norm(body or "")]
    undefined = [t for t in undefined if t.strip().lower() not in ("todo", "tbd")]
    if undefined:
        c.add(layer="E", rule_id="SEM-UNDEFINED-TERM", severity=ValidationSeverity.MINOR,
              status=ValidationStatus.NOT_VERIFIED, advisory=True,
              ruleset=SEMANTIC_ADVISORY_RULESET_VERSION,
              message=f"{len(undefined)} backticked term(s) are not defined in a glossary: {', '.join(undefined[:5])}",
              evidence={"advisory": True, "limitation": limitation, "terms": undefined[:10]},
              expected="Specialist terms are defined where the reader first meets them.",
              explanation="An undefined term may confuse the intended reader.",
              action="Define the terms in a Definitions section or remove the backticks.")
    # Vague language (ambiguity).
    vague_hits = []
    for line in (body or "").splitlines():
        low = line.strip().lower()
        if any(w in low for w in _VAGUE_WORDS):
            vague_hits.append(line.strip()[:160])
    if vague_hits:
        c.add(layer="E", rule_id="SEM-VAGUE", severity=ValidationSeverity.INFO,
              status=ValidationStatus.NOT_VERIFIED, advisory=True,
              ruleset=SEMANTIC_ADVISORY_RULESET_VERSION,
              message=f"{len(vague_hits)} line(s) use vague language",
              evidence={"advisory": True, "limitation": limitation,
                        "examples": vague_hits[:3], "count": len(vague_hits)},
              expected="Actionable detail names the who, what, and when.",
              explanation="Vague wording leaves the reader guessing what to do.",
              action="Replace vague phrases with concrete detail where it matters.")


# ---------------------------------------------------------------------------
# Provider-backed semantic review (layer E, semantic_mode="provider")
# ---------------------------------------------------------------------------

# Bound on the excerpt sent to the provider, so a very long document
# cannot blow up the review call's token budget.
_PROVIDER_REVIEW_MAX_CHARS = 30_000
# Cap on findings accepted from one provider response.
_PROVIDER_FINDING_LIMIT = 50
_PROVIDER_SEVERITIES = {
    "CRITICAL": ValidationSeverity.CRITICAL,
    "MAJOR": ValidationSeverity.MAJOR,
    "MODERATE": ValidationSeverity.MODERATE,
    "MINOR": ValidationSeverity.MINOR,
    "INFO": ValidationSeverity.INFO,
}


def _provider_semantic_prompt(*, document, content: str) -> str:
    """Structured prompt asking the provider for a JSON finding list.
    The model is told to comment only on the given text and to return
    an empty list rather than invent findings."""
    excerpt = content or ""
    truncated = len(excerpt) > _PROVIDER_REVIEW_MAX_CHARS
    if truncated:
        excerpt = excerpt[:_PROVIDER_REVIEW_MAX_CHARS]
    return (
        "You are reviewing a document draft for a human editor. Check "
        "clarity, completeness, internal consistency, and correctness of "
        "what is written. Do NOT invent facts about the document's "
        "subject; only comment on the text you were given. Flag concrete "
        "problems (unclear sentences, information the document promises "
        "but never gives, contradictions between sections, unsupported "
        "claims, undefined terms).\n\n"
        "Return ONLY a JSON object, no other text, with this exact shape:\n"
        '{"findings": [{"rule_id": "E-PROVIDER-<short-name>", '
        '"severity": "MINOR|MODERATE|MAJOR|CRITICAL|INFO", '
        '"message": "<one-sentence problem description>", '
        '"section": "<section title, if any>", '
        '"evidence": "<short quote from the document, if any>"}]}\n'
        'Use rule_id values starting with "E-PROVIDER-". Return an empty '
        "findings list when nothing concrete is wrong; never invent findings.\n\n"
        f"Document: {document.title} ({document.document_id})\n"
        + ("(Excerpt truncated to 30000 characters for review.)\n" if truncated else "")
        + "---\n" + excerpt + "\n---\n"
    )


def _extract_json(text: str):
    """Parse provider text as JSON: raw JSON, a fenced ```json block,
    or the outermost {...} / [...] span embedded in prose. Returns the
    parsed value, or None when nothing parses."""
    candidate = (text or "").strip()
    if candidate.startswith("```"):
        lines = candidate.splitlines()
        if lines and lines[0].lstrip().startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        candidate = "\n".join(lines).strip()
    try:
        return json.loads(candidate)
    except json.JSONDecodeError:
        pass
    for open_ch, close_ch in (("{", "}"), ("[", "]")):
        start = candidate.find(open_ch)
        end = candidate.rfind(close_ch)
        if start != -1 and end > start:
            try:
                return json.loads(candidate[start:end + 1])
            except json.JSONDecodeError:
                continue
    return None


def _provider_semantic_review(c, *, adapter, document, content: str, actor=None) -> None:
    """Call the provider for a semantic review and add its VALID
    findings to the collector as layer-E advisory findings (always
    NOT_VERIFIED, ruleset ``semantic-advisory-1.0`` — never a
    deterministic PASS).

    Raises ``ProviderError`` when the provider call fails, the
    response cannot be parsed as the requested JSON, or none of the
    returned findings is usable. The caller must not persist a run in
    that case, and no fake findings are ever created.

    P4: a successful call writes one ``provider_usage`` row (no job
    — a validation is not a generation job) so the review spend
    counts against the same daily budget.
    """
    try:
        response = adapter.generate(
            _provider_semantic_prompt(document=document, content=content),
            parameters={"response_mime_type": "application/json"},
        )
    except ProviderError:
        raise
    except Exception as exc:  # defensive: adapters must raise ProviderError
        raise ProviderError(
            f"provider semantic review failed: {exc}", transient=False
        ) from exc
    provider_usage.record_provider_usage(
        project_id=document.project_id,
        user_id=actor.id if actor is not None else None,
        job_id=None,
        provider_name=adapter.provider_name,
        model_name=adapter.model_name,
        usage=getattr(response, "usage", None),
    )
    parsed = _extract_json(response.content)
    if parsed is None:
        raise ProviderError(
            "provider semantic review returned a response that could not be "
            "parsed as JSON; no advisory findings were recorded",
            transient=False,
        )
    raw_findings = parsed.get("findings") if isinstance(parsed, dict) else parsed
    if not isinstance(raw_findings, list):
        raise ProviderError(
            "provider semantic review returned JSON without a 'findings' "
            "list; no advisory findings were recorded",
            transient=False,
        )
    limitation = (
        "Provider advisory finding: a language model reviewed the text; "
        "its judgement was not independently verified. Treat the finding "
        "as a prompt for human review, not as a verdict."
    )
    added = 0
    for raw in raw_findings[:_PROVIDER_FINDING_LIMIT]:
        if not isinstance(raw, dict):
            continue
        message = raw.get("message")
        if not isinstance(message, str) or not message.strip():
            continue  # invalid finding: dropped, never fabricated
        rule_id = raw.get("rule_id")
        if not isinstance(rule_id, str) or not rule_id.strip():
            rule_id = "E-PROVIDER-UNSPECIFIED"
        else:
            rule_id = rule_id.strip().upper()
            if not rule_id.startswith("E-PROVIDER-"):
                rule_id = f"E-PROVIDER-{rule_id}"
        severity = _PROVIDER_SEVERITIES.get(
            str(raw.get("severity") or "").strip().upper(), ValidationSeverity.MINOR
        )
        section = raw.get("section") if isinstance(raw.get("section"), str) else None
        evidence_text = raw.get("evidence") if isinstance(raw.get("evidence"), str) else None
        c.add(
            layer="E", rule_id=rule_id, severity=severity,
            status=ValidationStatus.NOT_VERIFIED,
            message=message.strip(),
            section=section or None,
            evidence={"advisory": True, "limitation": limitation,
                      **({"provider_evidence": evidence_text} if evidence_text else {})},
            expected="The flagged passage is clear, complete, consistent, and supported.",
            explanation="A provider model flagged this passage during semantic review; "
                        "a human should judge whether it is a real problem.",
            action="Review the flagged passage and fix it, or dismiss the finding with a reason.",
            advisory=True,
            ruleset=SEMANTIC_ADVISORY_RULESET_VERSION,
        )
        added += 1
    if added == 0 and raw_findings:
        # The provider answered, but none of its findings was usable.
        raise ProviderError(
            "provider semantic review returned findings without usable "
            "rule_id/message fields; no advisory findings were recorded",
            transient=False,
        )


# ---------------------------------------------------------------------------
# Release threshold (spec 9)
# ---------------------------------------------------------------------------

def _latest_run(db: Session, document_id: uuid.UUID) -> ValidationRun | None:
    return db.execute(
        select(ValidationRun).where(ValidationRun.document_id == document_id)
        .order_by(ValidationRun.created_at.desc())
    ).scalars().first()


def _unwaived_blocking_findings(db: Session, run: ValidationRun) -> list[ValidationFinding]:
    findings = db.execute(
        select(ValidationFinding).where(ValidationFinding.run_id == run.id)
    ).scalars().all()
    out = []
    for f in findings:
        if (f.status == ValidationStatus.FAIL and f.level == "error"
                and f.severity in BLOCKING_SEVERITIES):
            if f.waived_by_waiver_id is None and review_service.is_finding_waived(db, finding=f) is None:
                out.append(f)
    return out


def list_blocking_findings(db: Session, *, run: ValidationRun) -> list[ValidationFinding]:
    """Public wrapper over ``_unwaived_blocking_findings`` for the
    self-validation loop (M4): the unwaived FAIL findings at error
    level with a blocking severity (CRITICAL / MAJOR)."""
    return _unwaived_blocking_findings(db, run)


def _latest_approved_plan(db: Session, project_id: uuid.UUID) -> DocumentPlan | None:
    """Latest APPROVED plan for a project (m2, PR #1: both the
    readiness gate and the export gate use this plan — never the
    newest plan whatever its status, which may be a superseding
    DRAFT). None when no plan has been approved yet."""
    return db.execute(
        select(DocumentPlan).where(
            DocumentPlan.project_id == project_id,
            DocumentPlan.status == PlanStatus.APPROVED,
        ).order_by(DocumentPlan.version.desc())
    ).scalars().first()


def _plan_for_readiness(db: Session, document: Document) -> DocumentPlan | None:
    """Plan whose node governs a document's readiness (m2, PR #1):
    the latest APPROVED plan when it contains this document's node,
    else the document's own plan (e.g. a document generated from a
    draft plan with allow_unapproved_plan, before any approval)."""
    own = db.get(DocumentPlan, document.plan_id) if document.plan_id else None
    approved = _latest_approved_plan(db, document.project_id)
    if approved is not None and approved.id != (own.id if own else None):
        node_in_approved = db.execute(
            select(DocumentNode).where(
                DocumentNode.plan_id == approved.id, DocumentNode.node_id == document.node_id
            )
        ).scalar_one_or_none()
        if node_in_approved is not None:
            return approved
    return own


def evaluate_document_readiness(db: Session, document: Document) -> dict:
    """Blockers for ONE document becoming READY_FOR_EXPORT.

    Unified gate (m2, PR #1): approval is required only when the
    node's ``approval_required`` is true, and the node is read from
    the latest APPROVED plan (see ``_plan_for_readiness``). The
    export gate (``export_service.check_document_exportable``)
    applies exactly the same rule, so a document that is READY can
    be exported and an exportable document is READY.
    """
    blockers: list[dict] = []
    plan = _plan_for_readiness(db, document)
    node = None
    if plan is not None:
        node = db.execute(
            select(DocumentNode).where(
                DocumentNode.plan_id == plan.id, DocumentNode.node_id == document.node_id
            )
        ).scalar_one_or_none()
    if document.current_revision_id is None:
        blockers.append({
            "type": "missing_revision", "severity": "CRITICAL",
            "document_id": str(document.id), "node_id": document.node_id,
            "message": f"document '{document.title}' has no revision yet",
        })
        return {"ready": False, "blockers": blockers, "document_id": str(document.id)}
    revision = db.get(DocumentRevision, document.current_revision_id)
    run = _latest_run(db, document.id)
    if run is None:
        blockers.append({
            "type": "not_validated", "severity": "MAJOR",
            "document_id": str(document.id), "node_id": document.node_id,
            "message": f"document '{document.title}' has never been validated",
        })
    elif run.target_revision_id != document.current_revision_id:
        blockers.append({
            "type": "stale_validation", "severity": "MAJOR",
            "document_id": str(document.id), "node_id": document.node_id,
            "message": f"latest validation run targets revision v{run.target_revision_version}, "
                       f"but the current revision is v{revision.version}",
            "run_id": str(run.id),
        })
    else:
        for f in _unwaived_blocking_findings(db, run):
            blockers.append({
                "type": "validation_failure", "severity": f.severity.value,
                "document_id": str(document.id), "node_id": document.node_id,
                "message": f"{f.rule_id}: {f.message}",
                "finding_id": str(f.id), "rule_id": f.rule_id,
                "run_id": str(run.id),
            })
    # Mandatory dependencies resolve.
    if plan is not None and node is not None:
        docs_by_node = {
            d.node_id: d for d in db.execute(
                select(Document).where(Document.project_id == document.project_id)
            ).scalars().all()
        }
        for dep in db.execute(
            select(Dependency).where(Dependency.plan_id == plan.id)
        ).scalars().all():
            if dep.source_node_id != node.node_id or not dep.mandatory:
                continue
            upstream = docs_by_node.get(dep.target_node_id)
            if upstream is None or upstream.current_revision_id is None:
                blockers.append({
                    "type": "unresolved_dependency", "severity": "CRITICAL",
                    "document_id": str(document.id), "node_id": document.node_id,
                    "message": f"mandatory dependency on node '{dep.target_node_id}' is unresolved",
                })
    # Approval on the exact current revision, when the node requires it.
    if node is not None and node.approval_required:
        approval = review_service.get_valid_approval_for_revision(
            db, document=document, revision_id=document.current_revision_id)
        if approval is None:
            blockers.append({
                "type": "missing_approval", "severity": "MAJOR",
                "document_id": str(document.id), "node_id": document.node_id,
                "message": f"document '{document.title}' (revision v{revision.version}) "
                           "has no valid approval on its exact current revision",
            })
    return {"ready": not blockers, "blockers": blockers, "document_id": str(document.id)}


def evaluate_project_readiness(db: Session, project: Project) -> dict:
    """Blockers for the whole project becoming READY_FOR_EXPORT.

    Unified gate (m2, PR #1): evaluated against the latest APPROVED
    plan — the same plan the export gate packages — never the newest
    plan whatever its status. A newer DRAFT plan (e.g. a proposed
    v2 not yet approved) therefore does not move the readiness goalposts.
    """
    plan = _latest_approved_plan(db, project.id)
    if plan is None:
        return {"ready": False, "blockers": [{
            "type": "missing_plan", "severity": "CRITICAL", "document_id": None,
            "node_id": None, "message": "project has no approved document plan",
        }], "documents": []}
    nodes = db.execute(
        select(DocumentNode).where(DocumentNode.plan_id == plan.id)
        .order_by(DocumentNode.node_id)
    ).scalars().all()
    docs = db.execute(
        select(Document).where(Document.project_id == project.id)
    ).scalars().all()
    docs_by_node = {d.node_id: d for d in docs}
    blockers: list[dict] = []
    per_doc: list[dict] = []
    for node in nodes:
        if not node.required:
            continue
        doc = docs_by_node.get(node.node_id)
        if doc is None:
            blockers.append({
                "type": "missing_document", "severity": "CRITICAL",
                "document_id": None, "node_id": node.node_id,
                "message": f"required document '{node.title}' ({node.node_id}) does not exist yet",
            })
            per_doc.append({"node_id": node.node_id, "title": node.title,
                            "document_id": None, "ready": False,
                            "blockers": ["missing_document"]})
            continue
        result = evaluate_document_readiness(db, doc)
        blockers.extend(result["blockers"])
        per_doc.append({"node_id": node.node_id, "title": node.title,
                        "document_id": str(doc.id), "ready": result["ready"],
                        "blockers": [b["type"] for b in result["blockers"]]})
    return {"ready": not blockers, "blockers": blockers, "documents": per_doc,
            "plan_id": str(plan.id), "plan_version": plan.version}


def mark_ready_for_export(db: Session, *, document: Document, actor: User) -> Document:
    """Set READY_FOR_EXPORT only when the release threshold passes;
    otherwise raise 409 with the explicit blocker list."""
    result = evaluate_document_readiness(db, document)
    if not result["ready"]:
        raise ConflictError(
            "document is not ready for export: "
            + "; ".join(b["message"] for b in result["blockers"]),
        )
    revision = db.get(DocumentRevision, document.current_revision_id)
    document.status = DocumentStatus.READY_FOR_EXPORT
    if revision is not None:
        revision.status = DocumentStatus.READY_FOR_EXPORT
    audit_service.record_event(
        db, event_type=AuditEventType.DOCUMENT_READY_FOR_EXPORT, user_id=actor.id,
        project_id=document.project_id, entity_type="document",
        entity_id=str(document.id),
        detail={"revision_id": str(document.current_revision_id),
                "revision_version": revision.version if revision else None},
    )
    return document
