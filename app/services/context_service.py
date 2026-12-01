"""ContextAssemblyService (spec section 7).

Assembles ONLY the relevant context for one generation, in the spec
order, and logs the composition (what was selected + which
dependencies were excluded and why) into the generation job record:

1. active brief revision + project configuration;
2. target document node + its acceptance criteria;
3. relevant authoritative source passages + exact locators;
4. approved upstream document revisions + canonical data
   (upstream revisions are DRAFT in Fase 3 — no approval workflow
   exists yet — so the context records their real status instead of
   claiming they are approved);
5. applicable template + schema versions;
6. project terminology, language, tone, formatting rules;
7. unresolved questions, assumptions, explicit exclusions.

Source/model content is data: it is quoted with its locator, never
executed and never allowed to change policy or configuration.
"""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.brief import Brief
from app.models.document import Document, DocumentRevision
from app.models.plan import Dependency, DocumentNode, DocumentPlan
from app.models.source import Source, SourceChunk
from app.models.template import TemplateRevision

# Authority order for context selection: authoritative first.
_AUTHORITY_RANK = {"PRIMARY": 0, "CONSTRAINT": 1, "REFERENCE": 2, "EXAMPLE_ONLY": 3, "UNTRUSTED": 4}
_MAX_CHUNKS = 20
_CHUNK_EXCERPT_CHARS = 500
_UPSTREAM_EXCERPT_CHARS = 2000

# Dependency types that carry content into the target (ordering
# force); REFERENCES is citation-only and is logged as excluded from
# the assembled content.
_CONTENT_DEP_TYPES = {"REQUIRES", "DERIVES_FROM", "INFORMS"}


def _chunk_locator(source: Source, chunk: SourceChunk) -> str:
    return f"{source.id}:chunk-{chunk.chunk_index} chars {chunk.char_start}-{chunk.char_end}"


def assemble_context(
    db: Session,
    *,
    project_id: uuid.UUID,
    plan: DocumentPlan,
    node: DocumentNode,
    template_revision: TemplateRevision | None,
    schema_revision=None,
    instruction: str | None = None,
) -> dict:
    """Assemble the generation context for one node. Returns a dict
    with the ordered sections plus ``context_log`` (selection +
    exclusions) for the GenerationJob record."""
    brief = db.execute(select(Brief).where(Brief.project_id == project_id)).scalar_one_or_none()
    snapshot = dict(brief.current_revision.snapshot or {}) if brief and brief.current_revision else {}
    brief_version = brief.current_revision.version if brief and brief.current_revision else None

    # 3. Sources: authoritative first, chunked with exact locators.
    sources = list(db.execute(
        select(Source).where(Source.project_id == project_id).order_by(Source.created_at)
    ).scalars().all())
    sources.sort(key=lambda s: _AUTHORITY_RANK.get(s.authority.value, 9))
    source_entries: list[dict] = []
    source_refs: list[dict] = []
    for source in sources:
        chunks = list(db.execute(
            select(SourceChunk).where(SourceChunk.source_id == source.id)
            .order_by(SourceChunk.chunk_index).limit(5)
        ).scalars().all())
        if not chunks:
            continue
        for chunk in chunks:
            if len(source_entries) >= _MAX_CHUNKS:
                break
            locator = _chunk_locator(source, chunk)
            source_entries.append({
                "source_id": str(source.id), "title": source.title,
                "authority": source.authority.value, "locator": locator,
                "text": chunk.text[:_CHUNK_EXCERPT_CHARS],
            })
        source_refs.append({
            "source_id": str(source.id), "title": source.title,
            "authority": source.authority.value, "locator": source.locator,
        })

    # 4. Upstream documents (dependencies of this node).
    deps = list(db.execute(
        select(Dependency).where(Dependency.plan_id == plan.id, Dependency.source_node_id == node.node_id)
    ).scalars().all())
    upstream: list[dict] = []
    excluded: list[dict] = []
    depends_on: list[dict] = []
    for dep in deps:
        target_doc = db.execute(
            select(Document).where(Document.plan_id == plan.id, Document.node_id == dep.target_node_id)
        ).scalar_one_or_none()
        if dep.type.value not in _CONTENT_DEP_TYPES:
            excluded.append({
                "node_id": dep.target_node_id, "type": dep.type.value,
                "reason": "REFERENCES dependency: citation-only, no content carried into this document",
            })
            continue
        if target_doc is None or target_doc.current_revision_id is None:
            excluded.append({
                "node_id": dep.target_node_id, "type": dep.type.value,
                "reason": "no generated revision exists for the upstream document yet",
            })
            continue
        rev = db.get(DocumentRevision, target_doc.current_revision_id)
        if rev is None:
            excluded.append({
                "node_id": dep.target_node_id, "type": dep.type.value,
                "reason": "upstream document has no current revision",
            })
            continue
        upstream.append({
            "node_id": dep.target_node_id, "document_id": target_doc.document_id,
            "title": target_doc.title, "revision_id": str(rev.id),
            "revision_version": rev.version, "status": rev.status.value,
            "excerpt": rev.content[:_UPSTREAM_EXCERPT_CHARS],
        })
        depends_on.append({
            "node_id": dep.target_node_id, "document_id": target_doc.document_id,
            "revision_id": str(rev.id), "revision_version": rev.version,
        })

    template_info = None
    if template_revision is not None:
        template_info = {
            "template_id": str(template_revision.template_id),
            "template_version": template_revision.version,
            "content": template_revision.content,
        }
    schema_info = None
    if schema_revision is not None:
        schema_info = {
            "schema_id": str(schema_revision.schema_id),
            "schema_version": schema_revision.version,
            "fields": schema_revision.fields,
        }

    context = {
        "brief": {"version": brief_version, "snapshot": snapshot},
        "node": {
            "node_id": node.node_id, "document_id": node.document_id,
            "title": node.title, "purpose": node.purpose,
            "intended_reader": node.intended_reader, "format": node.format,
            "required_sections": list(node.required_sections or []),
            "required_clauses": list(node.required_clauses or []),
            "forbidden_clauses": list(node.forbidden_clauses or []),
            "optional_sections": list(node.optional_sections or []),
            "acceptance_criteria": list(node.acceptance_criteria or []),
            "source_requirements": list(node.source_requirements or []),
        },
        "sources": source_entries,
        "source_refs": source_refs,
        "upstream": upstream,
        "depends_on": depends_on,
        "template": template_info,
        "schema": schema_info,
        "terminology": {
            "language": snapshot.get("language") or "en",
            "tone": snapshot.get("tone"),
        },
        "open_questions": list(snapshot.get("open_questions") or []),
        "assumptions": list(snapshot.get("assumptions") or []),
        "exclusions": snapshot.get("exclusions"),
        "instruction": instruction,
    }
    context["context_log"] = {
        "brief_revision": brief_version,
        "node_id": node.node_id,
        "sources_selected": len(source_entries),
        "sources_total": len(sources),
        "upstream_included": [u["node_id"] for u in upstream],
        "upstream_excluded": excluded,
        "template": (
            {"template_id": template_info["template_id"], "version": template_info["template_version"]}
            if template_info else None
        ),
        "schema": (
            {"schema_id": schema_info["schema_id"], "version": schema_info["schema_version"]}
            if schema_info else None
        ),
        "open_questions_count": len(context["open_questions"]),
    }
    return context
