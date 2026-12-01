"""ExportService (spec sections 9, 10, 11, 14; Fase 5, decisions D27-D30).

- An export packages the exact current revisions of the documents of
  the latest APPROVED plan — never a stale or unapproved revision.
  A document is exportable only when its current revision is
  APPROVED / READY_FOR_EXPORT / EXPORTED, a valid approval exists on
  that exact revision *when its plan node requires approval*
  (``node.approval_required``; the readiness gate applies the same
  rule — m2, PR #1), and the release-threshold evaluation
  (``evaluate_document_readiness``) has no blockers. Required
  documents that are not ready BLOCK the export (409 with the
  explicit blocker list); optional documents that are not ready are
  excluded and listed as excluded in the manifest/response — never
  silently included.
- The package tree is dynamic: it follows the approved plan's node
  paths (``00_PACKAGE_CONTROL/...``, ``01_CORE_DOCUMENTS/...``, ...).
  Only folders/files the plan actually needs are emitted — no empty
  placeholder files are created just to match the example tree in
  spec section 11. ``PROJECT_OVERVIEW.md`` is the overview document
  itself when the plan has an OVERVIEW node; ``PACKAGE_SETTINGS.json``
  is NOT emitted (no project-level export settings are stored in this
  version) and the omission is recorded in the manifest (D29).
- Every SHA-256 in the manifest is computed from the actual file
  bytes that go into the ZIP. The manifest's own hash
  (``integrity.manifest_sha256``) is the SHA-256 of the canonical
  JSON serialization of the manifest WITHOUT the ``integrity`` block,
  so it can be recomputed by anyone reading the package.
- The ZIP is verified after it is built (re-opened, every manifest
  hash checked against the actual bytes, completeness checked, no
  path traversal / ZIP Slip) before the package row is committed.
  Creation is synchronous and returns 201 directly (D27): building a
  local text-only ZIP is fast and checkpointed in the database; no
  background job is needed, so no job ID is returned.
- Path safety: every ZIP entry name and every document path is
  validated (no absolute paths, no ``..`` segments, no drive letters,
  no NUL/backslash tricks). Hostile names are REJECTED with a 422 —
  never silently rewritten into a different file.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import logging
import os
import posixpath
import re
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.domain.enums import (
    AuditEventType,
    DocumentStatus,
    PlanStatus,
    ProjectState,
)
from app.domain.errors import ConflictError, NotFoundError, ValidationError
from app.infra.drive import DriveError, build_drive_client
from app.models.document import Document, DocumentRevision
from app.models.export import (
    EXPORT_INTEGRITY_CORRUPT,
    EXPORT_INTEGRITY_MISSING,
    EXPORT_INTEGRITY_VERIFIED,
    ExportPackage,
)
from app.models.plan import Dependency, DocumentNode, DocumentPlan
from app.models.project import Project
from app.models.review import Approval, Waiver
from app.models.source import Source
from app.models.user import User
from app.models.validation import (
    VALIDATION_RULESET_VERSION,
    ValidationFinding,
    ValidationRun,
)
from app.services import audit_service, review_service, validation_service

logger = logging.getLogger(__name__)

# Revision statuses that may be exported (D28). A DRAFT / IN_REVIEW /
# REVISION_REQUIRED revision is never exported, even if an old approval
# exists — approvals bind to exact revisions and a new revision is
# unapproved until a human approves it.
EXPORTABLE_REVISION_STATUSES = frozenset({
    DocumentStatus.APPROVED, DocumentStatus.READY_FOR_EXPORT, DocumentStatus.EXPORTED,
})

CONTROL_DIR = "00_PACKAGE_CONTROL"
MANIFEST_NAME = "PACKAGE_MANIFEST.json"
MANIFEST_PATH_SUFFIX = f"{CONTROL_DIR}/{MANIFEST_NAME}"
ALLOWED_DOC_EXTENSIONS = {".md", ".json", ".csv", ".txt"}
BASELINE_FOLDERS = [
    "00_PACKAGE_CONTROL", "01_CORE_DOCUMENTS", "02_SUPPORTING_DOCUMENTS",
    "03_STRUCTURED_DATA", "04_TEMPLATES_AND_RULES",
    "05_PROMPT_AND_INSTRUCTION_PACK", "06_REVIEW_AND_APPROVAL",
    "07_MACHINE_READABLE_EXPORT",
]

# ---------------------------------------------------------------------------
# Path safety (spec 11 naming rules + spec 14 archive safety)
# ---------------------------------------------------------------------------

_DRIVE_RE = re.compile(r"^[A-Za-z]:")


def _m8_cancelled_unfinished_node_ids(db: Session, project_id: uuid.UUID) -> set[str]:
    """Node ids left unfinished by a CANCELLED M8 progress snapshot
    whose job belongs to this project. Never raises (fail-open: the
    readiness gate still applies, so an export is never blocked by
    tracker unavailability).

    The tracker is imported lazily: ``app.mcp.__init__`` imports the
    MCP server, so a top-level import would be circular.
    """
    try:
        from app.mcp.progress import progress_tracker
        from app.models.job import GenerationJob
        unfinished: set[str] = set()
        for job_id, node_ids in progress_tracker.cancelled_unfinished_ids().items():
            try:
                job = db.get(GenerationJob, uuid.UUID(job_id))
            except (ValueError, AttributeError, TypeError):
                continue
            if job is not None and job.project_id == project_id:
                unfinished.update(node_ids)
        return unfinished
    except Exception:
        logger.warning("m8 export guard lookup failed for project %s", project_id, exc_info=True)
        return set()


def validate_zip_entry_name(name: str) -> str:
    """Validate a ZIP entry name; raise ValidationError on any traversal
    attempt. Returns the normalized POSIX relative path."""
    if not name or "\x00" in name:
        raise ValidationError("ZIP entry name must not be empty or contain NUL")
    if name.startswith(("/", "\\")) or _DRIVE_RE.match(name):
        raise ValidationError(f"ZIP entry name '{name}' must be a relative path")
    normalized = posixpath.normpath(name.replace("\\", "/"))
    if normalized in ("", ".", "..") or normalized.startswith("../") or "/../" in normalized:
        raise ValidationError(f"ZIP entry name '{name}' escapes the package root (path traversal)")
    parts = normalized.split("/")
    if any(p in ("", "..") for p in parts):
        raise ValidationError(f"ZIP entry name '{name}' is not a safe relative path")
    return normalized


def sanitize_document_path(raw_path: str, title: str) -> str:
    """Resolve a plan node path to a safe relative path inside the
    package. A path without a folder prefix is placed under
    01_CORE_DOCUMENTS/; a path with traversal or an unsupported
    extension is rejected (never silently rewritten)."""
    if not raw_path or "\x00" in raw_path:
        raise ValidationError(f"document '{title}' has an empty or unsafe path")
    cleaned = raw_path.replace("\\", "/").strip()
    # An absolute path or a drive-letter path is rejected outright —
    # it is never silently stripped into a relative path.
    if cleaned.startswith("/") or _DRIVE_RE.match(cleaned):
        raise ValidationError(
            f"document '{title}' path '{raw_path}' must be a relative path")
    if "/" not in cleaned:
        cleaned = f"01_CORE_DOCUMENTS/{cleaned}"
    validated = validate_zip_entry_name(cleaned)
    ext = posixpath.splitext(validated)[1].lower()
    if ext not in ALLOWED_DOC_EXTENSIONS:
        raise ValidationError(
            f"document '{title}' path '{raw_path}' has unsupported extension "
            f"'{ext}'; allowed: {sorted(ALLOWED_DOC_EXTENSIONS)}"
        )
    return validated


def slugify_project_name(name: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9]+", "_", (name or "").strip()).strip("_").upper()
    return slug or "PROJECT"


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _canonical_json(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


# ---------------------------------------------------------------------------
# ZIP building + verification
# ---------------------------------------------------------------------------

def build_zip_bytes(files: dict[str, bytes], *, timestamp: datetime) -> bytes:
    """Build a ZIP from {arcname: bytes}. Entry names are validated
    before anything is written; duplicate names are rejected."""
    seen: set[str] = set()
    buf = io.BytesIO()
    date_time = timestamp.astimezone(timezone.utc).timetuple()[:6]
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for name, data in files.items():
            safe = validate_zip_entry_name(name)
            if safe in seen:
                raise ValidationError(f"duplicate path in package: '{safe}'")
            seen.add(safe)
            zf.writestr(zipfile.ZipInfo(safe, date_time=date_time), data)
    return buf.getvalue()


def verify_zip_bytes(data: bytes) -> dict:
    """Verify a built package ZIP (spec 9.A / 16-20). Re-opens the ZIP,
    checks CRCs, rejects unsafe/duplicate entries, requires the
    manifest, and verifies every manifest hash against the actual
    file bytes plus completeness (no missing, no unlisted files).
    Raises ValidationError on the first problem found."""
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise ValidationError(f"package is not a valid ZIP archive: {exc}") from exc
    with zf:
        bad = zf.testzip()
        if bad is not None:
            raise ValidationError(f"ZIP entry '{bad}' failed its CRC check")
        names = zf.namelist()
        seen: set[str] = set()
        for name in names:
            if name.endswith("/"):
                raise ValidationError(f"ZIP contains an unexpected directory entry '{name}'")
            safe = validate_zip_entry_name(name)
            if safe in seen:
                raise ValidationError(f"ZIP contains duplicate entry '{safe}'")
            seen.add(safe)
        manifest_names = [n for n in names if n.endswith(f"/{MANIFEST_NAME}")]
        if len(manifest_names) != 1:
            raise ValidationError(
                f"package must contain exactly one {MANIFEST_NAME} "
                f"(found {len(manifest_names)})"
            )
        manifest_path = manifest_names[0]
        try:
            manifest = json.loads(zf.read(manifest_path).decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as exc:
            raise ValidationError(f"{MANIFEST_NAME} is not valid JSON: {exc}") from exc
        listed = manifest.get("files")
        if not isinstance(listed, list):
            raise ValidationError(f"{MANIFEST_NAME} has no 'files' list")
        listed_paths = {entry.get("path") for entry in listed if isinstance(entry, dict)}
        if manifest_path in listed_paths:
            raise ValidationError(f"{MANIFEST_NAME} must not list itself in 'files'")
        for entry in listed:
            path, expected_hash, expected_size = (
                entry.get("path"), entry.get("sha256"), entry.get("size_bytes"),
            )
            if path not in seen:
                raise ValidationError(f"manifest lists '{path}' but it is missing from the ZIP")
            actual = zf.read(path)
            if sha256_hex(actual) != expected_hash:
                raise ValidationError(
                    f"SHA-256 mismatch for '{path}': manifest says {expected_hash}, "
                    "actual file bytes differ"
                )
            if len(actual) != expected_size:
                raise ValidationError(
                    f"size mismatch for '{path}': manifest says {expected_size}, "
                    f"actual file is {len(actual)} bytes"
                )
        extra = seen - listed_paths - {manifest_path}
        if extra:
            raise ValidationError(
                "ZIP contains files not listed in the manifest: " + ", ".join(sorted(extra))
            )
        integrity = manifest.get("integrity") or {}
        manifest_without_integrity = {k: v for k, v in manifest.items() if k != "integrity"}
        if sha256_hex(_canonical_json(manifest_without_integrity)) != integrity.get("manifest_sha256"):
            raise ValidationError("manifest integrity hash does not match the manifest content")
    return {
        "verified": True,
        "file_count": len(names),
        "manifest_path": manifest_path,
        "package_version": manifest.get("version"),
    }


def verify_zip_file(path: Path) -> dict:
    """Verify a ZIP stored on disk (used by the download endpoint)."""
    if not path.exists():
        raise NotFoundError(f"export file '{path.name}' is missing from storage")
    return verify_zip_bytes(path.read_bytes())


# ---------------------------------------------------------------------------
# Storage location (local adapter root; same root as source uploads)
# ---------------------------------------------------------------------------

def package_file_path(package: ExportPackage) -> Path:
    root = Path(settings.storage_dir).resolve()
    path = (root / package.file_path).resolve()
    if path != root and not str(path).startswith(str(root) + os.sep):
        raise ValidationError("export file path escapes the storage root")
    return path


def check_package_integrity(db: Session, package: ExportPackage) -> str:
    """Live integrity status for a stored package: VERIFIED when the
    file exists, its SHA-256 matches the row, and the ZIP verifies;
    CORRUPT on any mismatch; MISSING when the file is gone."""
    try:
        path = package_file_path(package)
    except ValidationError:
        return EXPORT_INTEGRITY_CORRUPT
    if not path.exists():
        return EXPORT_INTEGRITY_MISSING
    try:
        data = path.read_bytes()
    except OSError:
        return EXPORT_INTEGRITY_CORRUPT
    if sha256_hex(data) != package.sha256:
        return EXPORT_INTEGRITY_CORRUPT
    try:
        verify_zip_bytes(data)
    except ValidationError:
        return EXPORT_INTEGRITY_CORRUPT
    return EXPORT_INTEGRITY_VERIFIED


# ---------------------------------------------------------------------------
# Eligibility (D28)
# ---------------------------------------------------------------------------

def _latest_run(db: Session, document_id: uuid.UUID) -> ValidationRun | None:
    return db.execute(
        select(ValidationRun).where(ValidationRun.document_id == document_id)
        .order_by(ValidationRun.created_at.desc())
    ).scalars().first()


def check_document_exportable(db: Session, document: Document) -> list[dict]:
    """Blockers preventing this document from being exported. Empty
    means the exact current revision may be exported.

    Unified gate (m2, PR #1): approval is required only when the
    node's ``approval_required`` is true — the same rule the
    readiness gate (``validation_service.evaluate_document_readiness``)
    applies — and both gates read the node from the latest APPROVED
    plan. A document whose node does not require approval can be
    exported once its revision is READY_FOR_EXPORT (e.g. via
    ``mark_ready_for_export``) with validation passing; a document
    whose node requires approval still needs a valid approval on its
    exact current revision. When the node cannot be found, approval
    is required (conservative default)."""
    blockers: list[dict] = []
    if document.current_revision_id is None:
        return [{
            "type": "missing_revision", "severity": "CRITICAL",
            "document_id": str(document.id), "node_id": document.node_id,
            "message": f"document '{document.title}' has no revision yet",
        }]
    revision = db.get(DocumentRevision, document.current_revision_id)
    if revision is None:
        return [{
            "type": "missing_revision", "severity": "CRITICAL",
            "document_id": str(document.id), "node_id": document.node_id,
            "message": f"document '{document.title}' current revision is missing",
        }]
    if revision.status not in EXPORTABLE_REVISION_STATUSES:
        blockers.append({
            "type": "revision_not_approved", "severity": "MAJOR",
            "document_id": str(document.id), "node_id": document.node_id,
            "message": f"document '{document.title}' revision v{revision.version} "
                       f"has status {revision.status.value}; only APPROVED, "
                       "READY_FOR_EXPORT or EXPORTED revisions may be exported",
            "revision_version": revision.version,
        })
    node = None
    if document.plan_id is not None:
        node = db.execute(
            select(DocumentNode).where(
                DocumentNode.plan_id == document.plan_id,
                DocumentNode.node_id == document.node_id,
            )
        ).scalar_one_or_none()
    approval_required = node.approval_required if node is not None else True
    if approval_required:
        approval = review_service.get_valid_approval_for_revision(
            db, document=document, revision_id=document.current_revision_id)
        if approval is None:
            blockers.append({
                "type": "missing_approval", "severity": "MAJOR",
                "document_id": str(document.id), "node_id": document.node_id,
                "message": f"document '{document.title}' (revision v{revision.version}) "
                           "has no valid approval on its exact current revision",
            })
    readiness = validation_service.evaluate_document_readiness(db, document)
    seen = {b["message"] for b in blockers}
    for blocker in readiness["blockers"]:
        if blocker["message"] not in seen:
            blockers.append(blocker)
    return blockers


# ---------------------------------------------------------------------------
# Control-file builders
# ---------------------------------------------------------------------------

def _csv_text(rows: list[list[str]], header: list[str]) -> bytes:
    buf = io.StringIO(newline="")
    writer = csv.writer(buf)
    writer.writerow(header)
    writer.writerows(rows)
    return buf.getvalue().encode("utf-8")


def _build_source_register(db: Session, project: Project, included_docs) -> bytes:
    sources = db.execute(
        select(Source).where(Source.project_id == project.id)
        .order_by(Source.created_at)
    ).scalars().all()
    usage: dict[str, list[str]] = {}
    for doc, revision in included_docs:
        for ref in revision.source_refs or []:
            sid = str(ref.get("source_id")) if isinstance(ref, dict) else None
            if sid:
                usage.setdefault(sid, []).append(doc.document_id)
    rows = []
    for s in sources:
        used_by = "; ".join(sorted(set(usage.get(str(s.id), [])))) or "none"
        rows.append([
            str(s.id), s.title, s.mime_type or "unknown",
            s.authority.value,
            s.created_at.date().isoformat() if s.created_at else "",
            s.locator or "", s.sha256 or "", used_by,
        ])
    return _csv_text(rows, [
        "source_id", "title", "type", "authority", "version_or_date",
        "locator", "sha256", "used_by_documents",
    ])


def _build_dependency_register(db: Session, plan: DocumentPlan, docs_by_node) -> bytes:
    deps = db.execute(
        select(Dependency).where(Dependency.plan_id == plan.id)
        .order_by(Dependency.source_node_id, Dependency.target_node_id)
    ).scalars().all()
    rows = []
    for dep in deps:
        upstream = docs_by_node.get(dep.target_node_id)
        resolved = (
            "SATISFIED" if upstream is not None and upstream.current_revision_id else "UNRESOLVED"
        )
        rows.append([
            str(dep.id), dep.target_node_id, dep.source_node_id,
            upstream.document_id if upstream else "",
            (docs_by_node[dep.source_node_id].document_id
             if dep.source_node_id in docs_by_node else ""),
            dep.type.value, str(dep.mandatory).lower(), resolved,
        ])
    return _csv_text(rows, [
        "dependency_id", "upstream_node_id", "downstream_node_id",
        "upstream_document_id", "downstream_document_id",
        "relationship_type", "mandatory", "resolution_status",
    ])


def _build_validation_report(db: Session, included_docs, warnings, waivers, validation_status) -> bytes:
    lines = ["# Validation Report", ""]
    lines.append(f"Overall validation status: **{validation_status}**")
    lines.append("")
    lines.append("Checks executed: deterministic validation runs "
                 f"(ruleset `{VALIDATION_RULESET_VERSION}`) for every included document, "
                 "against the exact exported revision. Advisory semantic findings "
                 "(ruleset `semantic-advisory-1.0`) are heuristic only and never "
                 "count as a deterministic PASS.")
    lines.append("")
    for doc, revision in included_docs:
        run = _latest_run(db, doc.id)
        lines.append(f"## {doc.document_id} — {doc.title} (revision v{revision.version})")
        if run is None:
            lines.append("- No validation run recorded (this document should not have been exportable).")
            continue
        lines.append(f"- Run `{run.id}`, ruleset `{run.ruleset_version}`, "
                     f"status **{run.status.value}**, target revision v{run.target_revision_version}.")
        lines.append(f"- Summary: {json.dumps(run.summary, sort_keys=True)}")
        findings = db.execute(
            select(ValidationFinding).where(ValidationFinding.run_id == run.id)
            .order_by(ValidationFinding.severity, ValidationFinding.rule_id)
        ).scalars().all()
        for f in findings:
            tag = "ADVISORY" if f.advisory else f.level.upper()
            lines.append(
                f"- [{f.severity.value}] [{tag}] {f.rule_id} ({f.status.value}): {f.message}"
            )
            if f.waived_by_waiver_id is not None:
                lines.append(f"  - Waived by waiver `{f.waived_by_waiver_id}`.")
        for lim in run.limitations or []:
            lines.append(f"- Limitation: {lim}")
        lines.append("")
    lines.append("## Warnings")
    if warnings:
        for w in warnings:
            lines.append(f"- {w['document_id']}: {w['rule_id']} ({w['severity']}): {w['message']}")
    else:
        lines.append("- None.")
    lines.append("")
    lines.append("## Waivers")
    if waivers:
        for w in waivers:
            lines.append(
                f"- Waiver `{w['waiver_id']}` ({w['scope_type']}), approver `{w['approver_id']}`, "
                f"reason: {w['reason']}"
            )
    else:
        lines.append("- None.")
    lines.append("")
    lines.append("## Release recommendation")
    lines.append(
        "Exported as a release candidate: every included document passed the "
        "release threshold at export time (valid approval on the exact revision, "
        "no unwaived blocking findings). This report is evidence of the checks "
        "actually performed; it does not prove downstream correctness."
    )
    lines.append("")
    lines.append("## Limitations")
    lines.append("- Deterministic checks only; semantic findings are advisory.")
    lines.append("- No AI provider is configured; no model-assisted review was performed.")
    lines.append("- A valid ZIP and matching hashes prove package integrity, not content truth.")
    return ("\n".join(lines) + "\n").encode("utf-8")


def _build_revision_history(db: Session, included_docs) -> bytes:
    lines = ["# Revision History", ""]
    lines.append("Every revision of every included document. The exported revision "
                 "is marked; earlier revisions remain in the application database.")
    lines.append("")
    for doc, revision in included_docs:
        lines.append(f"## {doc.document_id} — {doc.title}")
        revisions = db.execute(
            select(DocumentRevision).where(DocumentRevision.document_id == doc.id)
            .order_by(DocumentRevision.version)
        ).scalars().all()
        for rev in revisions:
            approval = db.execute(
                select(Approval).where(
                    Approval.document_id == doc.id, Approval.revision_id == rev.id)
                .order_by(Approval.created_at.desc())
            ).scalars().first()
            marker = " (EXPORTED REVISION)" if rev.id == revision.id else ""
            approval_text = (
                f", approved by {approval.approver_id} at {approval.created_at.isoformat()}"
                if approval else ", not approved"
            )
            lines.append(
                f"- v{rev.version}: status {rev.status.value}, "
                f"mode {rev.generation_mode.value}, engine {rev.generation_engine.value}, "
                f"created {rev.created_at.isoformat()}{approval_text}{marker}"
            )
        lines.append("")
    return ("\n".join(lines) + "\n").encode("utf-8")


# ---------------------------------------------------------------------------
# Package assembly
# ---------------------------------------------------------------------------

def _collect_warnings_and_waivers(db: Session, project: Project, included_docs):
    warnings: list[dict] = []
    overall_fail = False
    validation_detail: dict[str, dict] = {}
    for doc, revision in included_docs:
        run = _latest_run(db, doc.id)
        if run is None:
            validation_detail[str(doc.id)] = {"run_id": None, "status": "NOT_VERIFIED"}
            continue
        validation_detail[str(doc.id)] = {
            "run_id": str(run.id), "ruleset_version": run.ruleset_version,
            "status": run.status.value, "summary": run.summary,
            "target_revision_version": run.target_revision_version,
        }
        findings = db.execute(
            select(ValidationFinding).where(ValidationFinding.run_id == run.id)
        ).scalars().all()
        for f in findings:
            if f.level == "warning" or f.advisory:
                warnings.append({
                    "document_id": str(doc.id), "document_code": doc.document_id,
                    "rule_id": f.rule_id, "severity": f.severity.value,
                    "status": f.status.value, "advisory": f.advisory,
                    "message": f.message,
                })
        unwaived = validation_service._unwaived_blocking_findings(db, run)
        if unwaived:
            overall_fail = True
    waivers = db.execute(
        select(Waiver).where(Waiver.project_id == project.id)
        .order_by(Waiver.created_at)
    ).scalars().all()
    waiver_list = [{
        "waiver_id": str(w.id), "scope_type": w.scope_type.value,
        "scope": w.scope, "reason": w.reason,
        "approver_id": str(w.approver_id), "created_at": w.created_at.isoformat(),
    } for w in waivers]
    return warnings, waiver_list, ("FAIL" if overall_fail else "PASS"), validation_detail


def create_export(
    db: Session, *, project: Project, actor: User,
    document_ids: list[uuid.UUID] | None = None,
    idempotency_key: str | None = None,
    package_format: str = "zip",
) -> tuple[ExportPackage, list[dict]]:
    """Build, verify, and persist one immutable export package.

    Returns ``(package, excluded_documents, drive_upload)``. Raises ConflictError
    (409) when a required document is not exportable, ValidationError
    (422) on an unsafe path/format, NotFoundError (404) when a
    requested document does not belong to this project/plan.

    ``drive_upload`` describes the Google Drive step (see
    :func:`upload_export_to_drive`): ``uploaded`` / ``failed`` /
    ``disabled`` / ``skipped`` / ``already_uploaded`` /
    ``not_uploaded``. A failed or skipped upload never fails the
    export itself — the local ZIP stays the source of truth.
    """
    if package_format != "zip":
        raise ValidationError(
            f"package_format '{package_format}' is not supported; only 'zip' "
            "is available in this version"
        )
    if idempotency_key:
        existing = db.execute(
            select(ExportPackage).where(
                ExportPackage.project_id == project.id,
                ExportPackage.idempotency_key == idempotency_key,
            )
        ).scalars().first()
        if existing is not None:
            # Idempotent repeat: no new side effects — no re-upload.
            # Report the package's current Drive state instead.
            return existing, [], _drive_status_for_existing(existing)

    plan = db.execute(
        select(DocumentPlan).where(
            DocumentPlan.project_id == project.id,
            DocumentPlan.status == PlanStatus.APPROVED,
        ).order_by(DocumentPlan.version.desc())
    ).scalars().first()
    if plan is None:
        raise ConflictError("project has no approved document plan; approve a plan before exporting")

    nodes = db.execute(
        select(DocumentNode).where(DocumentNode.plan_id == plan.id)
        .order_by(DocumentNode.sort_order)
    ).scalars().all()
    nodes_by_id = {n.node_id: n for n in nodes}
    docs = db.execute(
        select(Document).where(
            Document.project_id == project.id, Document.plan_id == plan.id)
    ).scalars().all()
    docs_by_node = {d.node_id: d for d in docs}
    docs_by_id = {d.id: d for d in docs}

    if document_ids is not None:
        selected: list[Document] = []
        for doc_id in document_ids:
            doc = docs_by_id.get(doc_id)
            if doc is None:
                raise NotFoundError(
                    f"document '{doc_id}' not found in this project's approved plan")
            selected.append(doc)
        explicitly_selected = True
    else:
        selected = list(docs)
        explicitly_selected = False

    blockers: list[dict] = []
    excluded: list[dict] = []
    included: list[tuple[Document, DocumentRevision, DocumentNode]] = []
    # M8: node ids left unfinished by a cancelled batch job of this
    # project (empty when nothing was cancelled).
    cancelled_unfinished = _m8_cancelled_unfinished_node_ids(db, project.id)
    for doc in selected:
        node = nodes_by_id.get(doc.node_id)
        if node is None:
            blockers.append({
                "type": "missing_node", "severity": "CRITICAL",
                "document_id": str(doc.id), "node_id": doc.node_id,
                "message": f"document '{doc.title}' has no node in the approved plan",
            })
            continue
        doc_blockers = check_document_exportable(db, doc)
        if doc_blockers:
            if node.required or explicitly_selected:
                blockers.extend(doc_blockers)
            else:
                excluded.append({
                    "document_id": str(doc.id), "document_code": doc.document_id,
                    "node_id": doc.node_id, "title": doc.title,
                    "reason": "not_ready: " + "; ".join(b["message"] for b in doc_blockers),
                })
            continue
        # M8: a document left unfinished by a cancelled job never
        # ships — same treatment as not-ready: required (or explicitly
        # selected) blocks the export, optional is excluded and listed.
        if doc.node_id in cancelled_unfinished:
            message = (
                f"document '{doc.title}' was left unfinished by a "
                "cancelled generation job; resume or re-run the job "
                "before exporting it"
            )
            if node.required or explicitly_selected:
                blockers.append({
                    "type": "cancelled_job_unfinished", "severity": "CRITICAL",
                    "document_id": str(doc.id), "node_id": doc.node_id,
                    "message": message,
                })
            else:
                excluded.append({
                    "document_id": str(doc.id), "document_code": doc.document_id,
                    "node_id": doc.node_id, "title": doc.title,
                    "reason": "cancelled_job_unfinished: " + message,
                })
            continue
        revision = db.get(DocumentRevision, doc.current_revision_id)
        included.append((doc, revision, node))
    if document_ids is None:
        for node in nodes:
            if node.required and node.node_id not in docs_by_node:
                blockers.append({
                    "type": "missing_document", "severity": "CRITICAL",
                    "document_id": None, "node_id": node.node_id,
                    "message": f"required document '{node.title}' ({node.node_id}) does not exist yet",
                })
    if blockers:
        raise ConflictError(
            "export blocked: " + "; ".join(b["message"] for b in blockers)
        )
    if not included:
        raise ConflictError("no exportable documents: nothing in this project is ready for export")

    # --- Assemble files (dynamic tree from the approved plan) -----------
    root = f"{slugify_project_name(project.name)}_DOCUMENT_PACKAGE"
    now = datetime.now(timezone.utc)
    # Next per-project package version (assigned now so the README and
    # the manifest agree; the row is created with this version below).
    version = 1 + (db.execute(
        select(ExportPackage.version).where(ExportPackage.project_id == project.id)
        .order_by(ExportPackage.version.desc())
    ).scalars().first() or 0)
    files: dict[str, bytes] = {}
    doc_entries: list[dict] = []
    included_pairs = [(d, r) for d, r, _ in included]
    control_paths = {
        f"{CONTROL_DIR}/PACKAGE_README.md", f"{CONTROL_DIR}/DOCUMENT_INDEX.md",
        f"{CONTROL_DIR}/{MANIFEST_NAME}", f"{CONTROL_DIR}/SOURCE_REGISTER.csv",
        f"{CONTROL_DIR}/DEPENDENCY_REGISTER.csv", f"{CONTROL_DIR}/REVISION_HISTORY.md",
        f"{CONTROL_DIR}/VALIDATION_REPORT.md",
    }
    for doc, revision, node in included:
        rel_path = sanitize_document_path(node.path, doc.title)
        arc_path = f"{root}/{rel_path}"
        if rel_path in control_paths:
            raise ConflictError(
                f"document '{doc.title}' path '{node.path}' collides with a "
                "package control file; change the plan node path before exporting"
            )
        content = revision.content.encode("utf-8")
        files[arc_path] = content
        doc_entries.append({
            "document_id": str(doc.id), "document_code": doc.document_id,
            "node_id": doc.node_id, "title": doc.title,
            "path": arc_path, "format": doc.format,
            "revision_id": str(revision.id), "revision_version": revision.version,
            "status": revision.status.value,
            "sha256": sha256_hex(content), "size_bytes": len(content),
        })

    warnings, waiver_list, validation_status, validation_detail = _collect_warnings_and_waivers(
        db, project, included_pairs)

    # Dynamic-tree note: which baseline folders are present / omitted.
    present_folders = sorted({p.split("/")[1] for p in files})
    omitted_folders = [
        {"folder": folder, "reason": "no plan node or control file maps to this folder"}
        for folder in BASELINE_FOLDERS if folder not in present_folders
    ]
    has_overview = any(n.node_type.value == "OVERVIEW" for _, _, n in included)
    omitted_control = [{
        "file": "PACKAGE_SETTINGS.json",
        "reason": "no project-level export settings are stored in this "
                  "application version; app/plan versions are in the manifest",
    }]
    if not has_overview:
        omitted_control.append({
            "file": "PROJECT_OVERVIEW.md",
            "reason": "the approved plan has no OVERVIEW node; no placeholder "
                      "overview is generated",
        })

    index_lines = ["# Document Index", "",
                   "| Document | Title | Path | Format | Revision | Status | Purpose | Dependencies |",
                   "|---|---|---|---|---|---|---|---|"]
    entries_by_doc = {e["document_id"]: e for e in doc_entries}
    for doc, revision, node in included:
        deps = [d.target_node_id for d in db.execute(
            select(Dependency).where(
                Dependency.plan_id == plan.id, Dependency.source_node_id == node.node_id)
        ).scalars().all()]
        index_lines.append(
            f"| {doc.document_id} | {doc.title} | `{entries_by_doc[str(doc.id)]['path']}` "
            f"| {doc.format} | v{revision.version} | {revision.status.value} "
            f"| {node.purpose} | {', '.join(deps) or 'none'} |"
        )
    index_lines.append("")
    index_lines.append("Statuses: DRAFT / IN_REVIEW / REVISION_REQUIRED / APPROVED / "
                       "READY_FOR_EXPORT / EXPORTED / SUPERSEDED / BLOCKED / NOT_VERIFIED "
                       "(spec section 5; only APPROVED, READY_FOR_EXPORT or EXPORTED "
                       "revisions are exported).")

    readme_lines = [
        "# Package README", "",
        f"Project: **{project.name}**",
        f"Package version: **{version}** (a re-export after a new revision is version+1)",
        f"Created: {now.isoformat()}",
        f"Application version: {settings.app_version}",
        f"Plan version: {plan.version} (APPROVED)",
        "",
        "## Purpose",
        "Self-contained export of the approved documents of this project: "
        "the exact revisions listed in PACKAGE_MANIFEST.json, with their "
        "validation report, source and dependency registers, and revision history.",
        "",
        "## Audience",
        "Human reviewers and downstream systems that consume the documents "
        "without logging into the application.",
        "",
        "## Navigation",
        "- `00_PACKAGE_CONTROL/` — this README, the document index, the manifest, "
        "registers, revision history, and the validation report.",
    ]
    for folder in present_folders:
        if folder != CONTROL_DIR:
            readme_lines.append(f"- `{folder}/` — documents whose plan paths map to this folder.")
    readme_lines += [
        "",
        "## Status definitions",
        "Document statuses follow spec section 5. Only APPROVED, READY_FOR_EXPORT "
        "or EXPORTED revisions are exported; a later revision is unapproved until "
        "a human approves it.",
        "",
        "## Limitations",
        "- This package is a snapshot: it does not update when the project changes. "
        "A changed export is a new package version.",
        "- Validation findings in VALIDATION_REPORT.md are the checks actually "
        f"performed (deterministic ruleset `{VALIDATION_RULESET_VERSION}`); advisory "
        "semantic findings are heuristic and never a deterministic PASS.",
        "- No AI provider is configured; no model-assisted review was performed.",
        "- `PACKAGE_SETTINGS.json` is not included: no project-level export "
        "settings are stored in this application version (see manifest "
        "`omitted_control_files`).",
    ]
    if has_overview:
        readme_lines.append(
            "- `PROJECT_OVERVIEW.md` is the project's overview document itself "
            "(the OVERVIEW node of the approved plan), not a generated summary."
        )
    else:
        readme_lines.append(
            "- `PROJECT_OVERVIEW.md` is not included: the approved plan has no "
            "OVERVIEW node and no placeholder overview is generated."
        )
    readme_lines.append(
        "- Hash verification: every file hash in PACKAGE_MANIFEST.json was computed "
        "from the actual file bytes in this ZIP; verify with the manifest's "
        "`integrity.manifest_sha256` (SHA-256 of the canonical manifest JSON "
        "without the `integrity` block)."
    )

    files[f"{root}/{CONTROL_DIR}/DOCUMENT_INDEX.md"] = ("\n".join(index_lines) + "\n").encode("utf-8")
    files[f"{root}/{CONTROL_DIR}/SOURCE_REGISTER.csv"] = _build_source_register(
        db, project, included_pairs)
    files[f"{root}/{CONTROL_DIR}/DEPENDENCY_REGISTER.csv"] = _build_dependency_register(
        db, plan, docs_by_node)
    files[f"{root}/{CONTROL_DIR}/REVISION_HISTORY.md"] = _build_revision_history(
        db, included_pairs)
    files[f"{root}/{CONTROL_DIR}/VALIDATION_REPORT.md"] = _build_validation_report(
        db, included_pairs, warnings, waiver_list, validation_status)
    files[f"{root}/{CONTROL_DIR}/PACKAGE_README.md"] = ("\n".join(readme_lines) + "\n").encode("utf-8")

    # Manifest (without the integrity block first, so its hash is computable).
    manifest_files = [
        {"path": path, "sha256": sha256_hex(data), "size_bytes": len(data)}
        for path, data in sorted(files.items())
    ]
    manifest: dict = {
        "package_id": None,  # filled in after the row exists
        "project_id": str(project.id),
        "project_name": project.name,
        "version": version,
        "created_at": now.isoformat(),
        "app_version": settings.app_version,
        "plan_id": str(plan.id),
        "plan_version": plan.version,
        "package_format": "zip",
        "documents": doc_entries,
        "excluded_documents": excluded,
        "files": manifest_files,
        "validation_status": validation_status,
        "validation": validation_detail,
        "warnings": warnings,
        "waivers": waiver_list,
        "omitted_control_files": omitted_control,
        "omitted_folders": omitted_folders,
        "tree_note": "Dynamic tree: only folders/files required by the approved "
                     "plan and the export policy are emitted (spec 11).",
    }
    manifest["integrity"] = {
        "algorithm": "SHA-256",
        "manifest_sha256": sha256_hex(_canonical_json(manifest)),
        "note": "manifest_sha256 is the SHA-256 of the canonical JSON of this "
                "manifest without the 'integrity' block.",
    }
    files[f"{root}/{MANIFEST_PATH_SUFFIX}"] = (
        json.dumps(manifest, indent=2, sort_keys=True) + "\n"
    ).encode("utf-8")

    zip_bytes = build_zip_bytes(files, timestamp=now)
    verify_zip_bytes(zip_bytes)  # integrity proof before persisting
    zip_sha = sha256_hex(zip_bytes)
    file_name = f"{slugify_project_name(project.name)}_package_v{version}.zip"

    package = ExportPackage(
        project_id=project.id, plan_id=plan.id, plan_version=plan.version,
        version=version, idempotency_key=idempotency_key,
        status="CREATED", integrity_status=EXPORT_INTEGRITY_VERIFIED,
        file_name=file_name,
        file_path=f"exports/{project.id}/{uuid.uuid4()}.zip",
        size_bytes=len(zip_bytes), sha256=zip_sha,
        app_version=settings.app_version, validation_status=validation_status,
        documents=doc_entries, warnings=warnings, waivers=waiver_list,
        manifest=manifest, created_by_id=actor.id, created_at=now,
    )
    # The manifest needs the real package id: store it before writing.
    db.add(package)
    db.flush()
    # IMPORTANT: never mutate the dict that was passed to the
    # constructor in place — SQLAlchemy keeps that same object as the
    # attribute's committed-state snapshot, so an in-place mutation
    # makes the new value compare equal to the snapshot and the UPDATE
    # is silently skipped. Copy first, then mutate the copy.
    manifest = json.loads(json.dumps(manifest))
    manifest["package_id"] = str(package.id)
    # Re-serialize the manifest inside the ZIP with the real package id
    # and re-verify (the file list hashes are unchanged — only the
    # manifest content itself changed, and its integrity hash is
    # recomputed from the updated content).
    manifest["integrity"] = {
        "algorithm": "SHA-256",
        "manifest_sha256": sha256_hex(_canonical_json(
            {k: v for k, v in manifest.items() if k != "integrity"})),
        "note": manifest["integrity"]["note"],
    }
    package.manifest = manifest
    files[f"{root}/{MANIFEST_PATH_SUFFIX}"] = (
        json.dumps(manifest, indent=2, sort_keys=True) + "\n"
    ).encode("utf-8")
    zip_bytes = build_zip_bytes(files, timestamp=now)
    verify_zip_bytes(zip_bytes)
    package.sha256 = sha256_hex(zip_bytes)
    package.size_bytes = len(zip_bytes)

    storage_path = package_file_path(package)
    storage_path.parent.mkdir(parents=True, exist_ok=True)
    storage_path.write_bytes(zip_bytes)

    # Mark the project exported (spec section 5 project states).
    project.state = ProjectState.EXPORTED
    audit_service.record_event(
        db, event_type=AuditEventType.EXPORT_CREATED, user_id=actor.id,
        project_id=project.id, entity_type="export_package", entity_id=str(package.id),
        detail={"version": version, "plan_version": plan.version,
                "documents": [e["document_code"] for e in doc_entries],
                "size_bytes": package.size_bytes, "sha256": package.sha256,
                "file_name": file_name},
    )

    # Google Drive copy (best-effort, never fails the export): when
    # Drive is configured and automatic upload is on, upload the ZIP
    # now; otherwise report why no upload happened.
    if not settings.drive_enabled:
        drive_upload = {
            "status": "disabled",
            "reason": (
                "Google Drive is not configured "
                "(drive_service_account_file + drive_folder_id unset)"
            ),
        }
    elif not settings.drive_upload_on_export:
        drive_upload = {
            "status": "skipped",
            "reason": "automatic Drive upload is disabled (drive_upload_on_export=false)",
        }
    else:
        drive_upload = upload_export_to_drive(db, package=package, actor=actor)
    return package, excluded, drive_upload


def _drive_status_for_existing(package: ExportPackage) -> dict:
    """Drive status for an idempotent repeat (no new side effects)."""
    if package.drive_file_id:
        return {
            "status": "already_uploaded",
            "drive_file_id": package.drive_file_id,
            "drive_web_link": package.drive_web_link,
        }
    if not settings.drive_enabled:
        return {
            "status": "disabled",
            "reason": (
                "Google Drive is not configured "
                "(drive_service_account_file + drive_folder_id unset)"
            ),
        }
    return {
        "status": "not_uploaded",
        "reason": (
            "package was created before Drive was configured; "
            "upload it with upload_export_to_drive"
        ),
    }


def upload_export_to_drive(
    db: Session, *, package: ExportPackage, actor: User,
    drive_client=None,
) -> dict:
    """Upload one export package's ZIP to the configured Drive folder.

    Returns a ``drive_upload`` dict: ``uploaded`` (with
    ``drive_file_id`` / ``drive_web_link`` / ``updated_existing``),
    ``failed`` (with a short ``error``), or ``disabled`` (Drive not
    configured). A failure NEVER raises and never touches the local
    export — the ZIP on disk stays the source of truth; the failure
    is audited (``export.drive.upload_failed``) and reported so the
    caller can retry with this same function.

    Re-uploading a package that already has a ``drive_file_id``
    UPDATES that Drive file instead of creating a duplicate, so the
    folder never litters with copies of one package version.
    """
    if not settings.drive_enabled:
        return {
            "status": "disabled",
            "reason": (
                "Google Drive is not configured "
                "(drive_service_account_file + drive_folder_id unset)"
            ),
        }
    try:
        client = drive_client or build_drive_client()
        if client is None:  # pragma: no cover - settings changed mid-call
            raise DriveError("Google Drive is not configured")
        zip_bytes = package_file_path(package).read_bytes()
        result = client.upload_file(
            name=package.file_name, data=zip_bytes,
            existing_file_id=package.drive_file_id,
        )
    except DriveError as exc:
        audit_service.record_event(
            db, event_type=AuditEventType.EXPORT_DRIVE_UPLOAD_FAILED,
            user_id=actor.id, project_id=package.project_id,
            entity_type="export_package", entity_id=str(package.id),
            detail={"version": package.version, "file_name": package.file_name,
                    "error": str(exc)[:200]},
        )
        db.commit()
        return {"status": "failed", "error": str(exc)[:200]}
    except OSError as exc:
        audit_service.record_event(
            db, event_type=AuditEventType.EXPORT_DRIVE_UPLOAD_FAILED,
            user_id=actor.id, project_id=package.project_id,
            entity_type="export_package", entity_id=str(package.id),
            detail={"version": package.version, "file_name": package.file_name,
                    "error": f"local export file unreadable: {exc}"[:200]},
        )
        db.commit()
        return {"status": "failed", "error": f"local export file unreadable: {exc}"[:200]}
    updated_existing = package.drive_file_id is not None
    package.drive_file_id = result.get("id")
    package.drive_web_link = result.get("webViewLink")
    package.drive_uploaded_at = datetime.now(timezone.utc)
    audit_service.record_event(
        db, event_type=AuditEventType.EXPORT_DRIVE_UPLOADED,
        user_id=actor.id, project_id=package.project_id,
        entity_type="export_package", entity_id=str(package.id),
        detail={"version": package.version, "file_name": package.file_name,
                "drive_file_id": package.drive_file_id,
                "drive_web_link": package.drive_web_link,
                "updated_existing": updated_existing,
                "size_bytes": package.size_bytes, "sha256": package.sha256},
    )
    db.commit()
    return {
        "status": "uploaded",
        "drive_file_id": package.drive_file_id,
        "drive_web_link": package.drive_web_link,
        "updated_existing": updated_existing,
    }


def delete_export(db: Session, *, package: ExportPackage, actor: User) -> dict:
    """Delete an export: remove the ZIP file and the package row.
    The audit event (with id/version/sha256/size) is retained — that
    is the retention policy (README Fase 5). Returns the retained
    audit detail so the caller can confirm what was kept."""
    detail = {
        "version": package.version, "plan_version": package.plan_version,
        "size_bytes": package.size_bytes, "sha256": package.sha256,
        "file_name": package.file_name,
        # The Drive copy is NOT deleted with the local package: the
        # repository keeps its history. The file id is retained here
        # so the Drive copy can be found (and removed, by hand) later.
        "drive_file_id": package.drive_file_id,
        "drive_web_link": package.drive_web_link,
    }
    try:
        path = package_file_path(package)
    except ValidationError:
        path = None
    if path is not None:
        try:
            path.unlink()
        except FileNotFoundError:
            pass
    project_id = package.project_id
    package_id = package.id
    db.delete(package)
    audit_service.record_event(
        db, event_type=AuditEventType.EXPORT_DELETED, user_id=actor.id,
        project_id=project_id, entity_type="export_package", entity_id=str(package_id),
        detail=detail,
    )
    return detail
