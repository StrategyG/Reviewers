"""RevisionService — revision diff + impact analysis (spec 10).

- ``diff_revisions``: line-level unified diff (difflib) plus a
  per-section material-change summary. Revisions are never mutated
  by diffing; the old revision stays byte-identical.
- ``impact_analysis``: when an upstream document gains a new
  revision, which dependent documents may need review — computed
  live from the plan Dependencies and each revision's ``depends_on``
  pins (D26). A dependent needs review when the upstream revision it
  pinned is older than the upstream's current revision.
"""

from __future__ import annotations

import difflib
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domain.errors import NotFoundError
from app.models.document import Document, DocumentRevision
from app.models.plan import Dependency, DocumentNode, DocumentPlan
from app.services import local_draft


def get_revision(db: Session, *, document_id: uuid.UUID, version: int) -> DocumentRevision:
    revision = db.execute(
        select(DocumentRevision).where(
            DocumentRevision.document_id == document_id,
            DocumentRevision.version == version,
        )
    ).scalar_one_or_none()
    if revision is None:
        raise NotFoundError(f"document revision v{version} not found")
    return revision


def diff_revisions(db: Session, *, document: Document, from_version: int, to_version: int) -> dict:
    """Diff two revisions of one document.

    Returns the unified line diff plus a per-section summary of
    material changes (added / removed / changed / unchanged).
    """
    old = get_revision(db, document_id=document.id, version=from_version)
    new = get_revision(db, document_id=document.id, version=to_version)
    old_lines = (old.content or "").splitlines(keepends=True)
    new_lines = (new.content or "").splitlines(keepends=True)
    unified = list(difflib.unified_diff(
        old_lines, new_lines,
        fromfile=f"v{from_version}", tofile=f"v{to_version}", lineterm="",
    ))
    added = sum(1 for ln in unified if ln.startswith("+") and not ln.startswith("+++"))
    removed = sum(1 for ln in unified if ln.startswith("-") and not ln.startswith("---"))
    _, old_body = local_draft.split_front_matter(old.content or "")
    _, new_body = local_draft.split_front_matter(new.content or "")
    old_sections = dict(local_draft.split_sections(old_body))
    new_sections = dict(local_draft.split_sections(new_body))
    section_changes = []
    for title in sorted(set(old_sections) | set(new_sections)):
        if title not in old_sections:
            change = "added"
        elif title not in new_sections:
            change = "removed"
        elif old_sections[title] != new_sections[title]:
            change = "changed"
        else:
            change = "unchanged"
        section_changes.append({
            "title": title, "change": change,
            "old_words": len((old_sections.get(title) or "").split()),
            "new_words": len((new_sections.get(title) or "").split()),
        })
    material = [s for s in section_changes if s["change"] != "unchanged"]
    return {
        "document_id": str(document.id),
        "from_version": from_version,
        "to_version": to_version,
        "from_revision_id": str(old.id),
        "to_revision_id": str(new.id),
        "lines_added": added,
        "lines_removed": removed,
        "sections_changed": len(material),
        "sections": section_changes,
        "material_summary": (
            f"{len(material)} section(s) materially changed: "
            + ", ".join(f"'{s['title']}' ({s['change']})" for s in material)
            if material else "No material section changes."
        ),
        "unified_diff": [ln.rstrip("\n") for ln in unified],
    }


def impact_analysis(db: Session, *, document: Document) -> dict:
    """Dependents that may need review after this document changed.

    A dependent is a document whose plan node depends on this
    document's node, or whose current revision pins this document in
    ``depends_on``. ``needs_review`` is true when the pinned upstream
    revision is older than this document's current revision.
    """
    current = None
    if document.current_revision_id is not None:
        current = db.get(DocumentRevision, document.current_revision_id)
    current_version = current.version if current is not None else 0
    plan = db.get(DocumentPlan, document.plan_id) if document.plan_id else None
    dependents: dict[str, dict] = {}
    if plan is not None:
        for dep in db.execute(
            select(Dependency).where(Dependency.plan_id == plan.id)
        ).scalars().all():
            if dep.target_node_id != document.node_id:
                continue
            node = db.execute(
                select(DocumentNode).where(
                    DocumentNode.plan_id == plan.id, DocumentNode.node_id == dep.source_node_id
                )
            ).scalar_one_or_none()
            if node is None:
                continue
            dependents[dep.source_node_id] = {
                "node_id": dep.source_node_id, "title": node.title,
                "document_id": node.document_id, "via": "plan_dependency",
                "dependency_type": dep.type.value if hasattr(dep.type, "value") else str(dep.type),
                "mandatory": bool(dep.mandatory),
            }
    docs = db.execute(
        select(Document).where(Document.project_id == document.project_id)
    ).scalars().all()
    for other in docs:
        if other.id == document.id or other.current_revision_id is None:
            continue
        rev = db.get(DocumentRevision, other.current_revision_id)
        if rev is None:
            continue
        pinned = next(
            (d for d in (rev.depends_on or [])
             if d.get("document_id") == document.document_id or d.get("node_id") == document.node_id),
            None,
        )
        if pinned is None:
            continue
        entry = dependents.setdefault(other.node_id, {
            "node_id": other.node_id, "title": other.title,
            "document_id": other.document_id, "via": "depends_on",
            "dependency_type": None, "mandatory": None,
        })
        entry["pinned_revision_version"] = pinned.get("revision_version")
        entry["needs_review"] = (
            pinned.get("revision_version") is not None
            and pinned["revision_version"] < current_version
        )
    results = []
    for entry in dependents.values():
        if "needs_review" not in entry:
            entry["pinned_revision_version"] = None
            entry["needs_review"] = current_version > 1
        entry["current_upstream_version"] = current_version
        results.append(entry)
    results.sort(key=lambda e: e["node_id"])
    return {
        "document_id": str(document.id),
        "node_id": document.node_id,
        "current_revision_version": current_version,
        "dependents": results,
        "dependents_needing_review": [r["node_id"] for r in results if r["needs_review"]],
    }
