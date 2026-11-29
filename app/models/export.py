"""ExportPackage model (spec sections 5, 10, 11; Fase 5, decisions D27-D30).

- An ExportPackage is an immutable snapshot: it references exact
  document revision IDs and the SHA-256 hash of every file in the ZIP
  (computed from the actual file bytes, never from a claim). A changed
  export is a NEW package version (``version`` increments per project);
  an existing package is never updated in place and never overwritten.
- The ZIP file itself lives under the local storage root
  (``<storage>/exports/<project_id>/<package_id>.zip``); the row stores
  the locator, size, and the SHA-256 of the ZIP so integrity can be
  re-verified on every read/download.
- ``manifest`` is a snapshot of the PACKAGE_MANIFEST.json shipped
  inside the ZIP (same content, apart from the manifest's own hash,
  which cannot be self-referential — see export_service).
- ``documents`` / ``warnings`` / ``waivers`` are snapshots taken at
  export time: which exact revisions were exported, which warnings
  were present, and which waivers applied. They are part of the
  immutable record, so a later waiver or validation run cannot
  rewrite what an earlier package contained.
- Deleting a package removes the ZIP file and this row; the audit
  event (``export.deleted``, with package id/version/sha256/size) is
  retained — see the retention policy in README.md (Fase 5).
"""

from __future__ import annotations

import uuid

from sqlalchemy import DateTime, ForeignKey, Integer, String, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.infra.db.session import Base

# Package status values. CREATED is the only live status: a package is
# verified at creation time (integrity_status VERIFIED) and deleted
# packages are removed, not soft-deleted (retention policy, README).
EXPORT_PACKAGE_STATUS_CREATED = "CREATED"
EXPORT_INTEGRITY_VERIFIED = "VERIFIED"
EXPORT_INTEGRITY_CORRUPT = "CORRUPT"
EXPORT_INTEGRITY_MISSING = "MISSING"


class ExportPackage(Base):
    __tablename__ = "export_packages"
    __table_args__ = (
        UniqueConstraint("project_id", "version", name="uq_export_project_version"),
        UniqueConstraint("project_id", "idempotency_key", name="uq_export_project_idempotency_key"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id"), nullable=False
    )
    plan_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("document_plans.id"), nullable=True
    )
    plan_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Per-project package version (1, 2, 3, ...). Never reused, never
    # overwritten: a re-export after a new revision is version+1.
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    # Idempotency key supplied by the caller (optional). Repeating a
    # create with the same key + project returns the original package.
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    status: Mapped[str] = mapped_column(String(30), nullable=False, default=EXPORT_PACKAGE_STATUS_CREATED)
    # Integrity at creation time (always VERIFIED — creation fails if
    # verification fails). Recomputed live on read/download.
    integrity_status: Mapped[str] = mapped_column(
        String(30), nullable=False, default=EXPORT_INTEGRITY_VERIFIED
    )
    file_name: Mapped[str] = mapped_column(String(255), nullable=False)
    # Locator relative to the storage root, e.g.
    # "exports/<project_id>/<package_id>.zip".
    file_path: Mapped[str] = mapped_column(String(500), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # SHA-256 of the ZIP file bytes.
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    # Google Drive copy of this package (set by the Drive upload step;
    # null when Drive is not configured or the upload failed — the
    # local ZIP above stays the source of truth either way).
    drive_file_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    drive_web_link: Mapped[str | None] = mapped_column(String(500), nullable=True)
    drive_uploaded_at: Mapped[object] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    app_version: Mapped[str] = mapped_column(String(30), nullable=False)
    # Overall validation status of the included documents at export
    # time: PASS when every included document's latest run passed (or
    # had only waived/advisory findings), else FAIL.
    validation_status: Mapped[str] = mapped_column(String(30), nullable=False, default="PASS")
    # [{document_id, document_code, node_id, title, path, format,
    #   revision_id, revision_version, status, sha256, size_bytes}]
    documents: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    # Warning/advisory findings present at export time
    # [{document_id, rule_id, severity, message}].
    warnings: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    # Waivers that applied at export time
    # [{waiver_id, scope_type, scope, reason, approver_id, created_at}].
    waivers: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    # Snapshot of the PACKAGE_MANIFEST.json shipped inside the ZIP.
    manifest: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    created_by_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=False
    )
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
