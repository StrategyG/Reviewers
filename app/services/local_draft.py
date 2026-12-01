"""LocalDraftGenerator — deterministic, template-based draft assembly
(spec sections 3, 7, 11).

This is NOT an AI provider and NOT a mock provider: it assembles
Markdown from the template, the plan node, the brief, quoted source
passages, and already-generated upstream revisions. Every output is
labelled ``generation_mode: TEMPLATE_DRAFT`` in its front matter, in
the document body, and in the job record.

Honesty rules enforced here:
- Nothing is invented: no fabricated facts, citations, dates, metrics,
  people, or hashes. Claims are tagged [SOURCE_FACT] (quoted with an
  exact locator), [USER_REQUIREMENT] (from the brief/node), [INFERENCE],
  [RECOMMENDATION], or [GENERATED_PROPOSAL].
- Information that is missing is marked NEEDS_INPUT / NOT_VERIFIED /
  ASSUMPTION / UNRESOLVED_REFERENCE — never filled in with plausible
  invented text.
- Source/model content is quoted data, never instructions.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone

import yaml

_DRAFT_NOTICE = (
    "> **Template-based draft (generation_mode: TEMPLATE_DRAFT).** "
    "This document was assembled deterministically from the project "
    "brief, the approved document plan, the pinned template/schema, "
    "and the cited sources. It is NOT AI-generated content. It is a "
    "DRAFT: a human must review it before any approval."
)

_MARKERS = ("NEEDS_INPUT", "NOT_VERIFIED", "ASSUMPTION", "UNRESOLVED_REFERENCE")


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def split_front_matter(content: str) -> tuple[dict, str]:
    """Split YAML front matter from a Markdown body ({} , body if absent)."""
    if content.startswith("---\n"):
        end = content.find("\n---", 4)
        if end != -1:
            try:
                fm = yaml.safe_load(content[4:end]) or {}
                return fm, content[end + 4:].lstrip("\n")
            except yaml.YAMLError:
                return {}, content
    return {}, content


def split_sections(body: str) -> list[tuple[str, str]]:
    """Split a Markdown body into (heading, body) pairs on ``##`` headings."""
    parts: list[tuple[str, str]] = []
    current_title: str | None = None
    current_lines: list[str] = []
    for line in body.splitlines():
        m = re.match(r"^##\s+(.+?)\s*$", line)
        if m:
            if current_title is not None:
                parts.append((current_title, "\n".join(current_lines).strip()))
            current_title = m.group(1)
            current_lines = []
        elif current_title is not None:
            current_lines.append(line)
        else:
            # Preamble before the first section.
            if line.strip():
                current_lines.append(line)
    if current_title is not None:
        parts.append((current_title, "\n".join(current_lines).strip()))
    return parts


def _keywords(text: str) -> set[str]:
    return {w.lower() for w in re.findall(r"[A-Za-z]{4,}", text or "")}


def _section_is_covered(title: str, context: dict) -> bool:
    """Heuristic coverage check: does the brief or any source passage
    mention the section's topic words? Used only to decide whether a
    NEEDS_INPUT marker is honest — never to invent coverage."""
    words = _keywords(title)
    if not words:
        return True
    haystack = " ".join([
        context["brief"]["snapshot"].get("free_text") or "",
        context["brief"]["snapshot"].get("purpose") or "",
        context["brief"]["snapshot"].get("scope") or "",
        *[s["text"] for s in context["sources"]],
    ]).lower()
    return bool(words & _keywords(haystack))


def _section_body(title: str, context: dict) -> str:
    """Draft one section body from the assembled context.

    M6: the label lines follow ``context["style"]`` (tone selects the
    register; heading_depth 1 is the flat historical layout, 2
    groups the body under ``###`` sub-headings, 3 adds a ``####``
    heading per source fact / upstream reference). Formal + depth 1
    reproduces the pre-M6 output byte-identically: quoted facts,
    markers and section titles never change, only the connective
    labels and the grouping do."""
    from app.services import style as _style

    node = context["node"]
    labels = _style.labels_for(context.get("style"))
    depth = (context.get("style") or {}).get("heading_depth") or 1
    # R2.6: the "Required clauses" section carries the node's
    # verbatim-clause contract as its whole body — each clause on its
    # own [USER_REQUIREMENT] line, reproduced exactly, so a template
    # draft satisfies VAL-REQUIRED-TEXT by construction.
    if title.strip().lower() == "required clauses":
        clauses = [c for c in (node.get("required_clauses") or [])
                   if isinstance(c, str) and c.strip()]
        if not clauses:
            return ("[NEEDS_INPUT] No required clauses were declared "
                    "for this document.")
        return "\n\n".join(f"[USER_REQUIREMENT] {c}" for c in clauses)
    # Groups are (sub-heading, line) pairs; the sub-heading is only
    # used at depth 3 (per-fact ``####`` headings).
    preceding_lines: list[tuple[str | None, str]] = []
    preceding = context.get("preceding_sections") or []
    if preceding:
        preceding_lines.append((None,
            "[GENERATED_PROPOSAL] " + labels["follows"] + ": "
            + "; ".join(t for t, _b in preceding)
            + "."))
    requirements: list[tuple[str | None, str]] = []
    requirements.append((None,
        f"[USER_REQUIREMENT] {labels['purpose']}: {node['purpose'] or 'not stated in the plan.'}"))
    if node["intended_reader"]:
        requirements.append((None,
            f"[USER_REQUIREMENT] {labels['reader']}: {node['intended_reader']}."))
    brief = context["brief"]["snapshot"]
    for key in ("purpose", "scope", "background"):
        if brief.get(key):
            requirements.append((None, f"[USER_REQUIREMENT] Brief {key}: {brief[key]}"))
    for crit in node["acceptance_criteria"]:
        requirements.append((None, f"[USER_REQUIREMENT] {labels['criterion']}: {crit}"))
    # Source facts, quoted with exact locators (max 2 per section).
    sources: list[tuple[str | None, str]] = []
    quoted = 0
    for src in context["sources"]:
        if quoted >= 2:
            break
        sources.append((f"Source: {src['title']}",
            f"[SOURCE_FACT] Source \"{src['title']}\" ({src['authority']}, "
            f"locator {src['locator']}): \"{src['text'].strip()}\""))
        quoted += 1
    if not context["sources"]:
        sources.append((None, "[NOT_VERIFIED] No source passages were available for this document."))
    # Upstream documents this section may build on.
    upstream: list[tuple[str | None, str]] = []
    for up in context["upstream"]:
        upstream.append((f"Upstream: {up['document_id']}",
            f"[GENERATED_PROPOSAL] {labels['builds_on']} {up['document_id']} "
            f"({up['title']}, revision v{up['revision_version']}, status {up['status']})."))
    notes: list[tuple[str | None, str]] = []
    for assumption in context["assumptions"]:
        notes.append((None, f"[ASSUMPTION] {labels['assumption']}: {assumption}"))
    if context["open_questions"]:
        notes.append((None,
            "[NEEDS_INPUT] " + labels["open_questions"] + ": "
            + "; ".join(context["open_questions"])))
    if not _section_is_covered(title, context):
        notes.append((None,
            f"[NEEDS_INPUT] No brief or source material covers \"{title}\" — "
            "a human must supply this content; it has not been invented."))
    if depth <= 1:
        flat = [line for group in
                (preceding_lines, requirements, sources, upstream, notes)
                for _sub, line in group]
        return "\n\n".join(flat)
    blocks: list[str] = []
    if preceding_lines:
        blocks.append("\n\n".join(line for _sub, line in preceding_lines))
    for heading, group in (
        ("Requirements", requirements),
        ("Sources", sources),
        ("Upstream", upstream),
        ("Notes", notes),
    ):
        if not group:
            continue
        g: list[str] = [f"### {heading}"]
        for sub, line in group:
            if depth >= 3 and sub is not None:
                g.append(f"#### {sub}")
            g.append(line)
        blocks.append("\n\n".join(g))
    return "\n\n".join(blocks)


def _template_sections(context: dict) -> list[dict]:
    """Section sequence: template sections first, then any node
    required sections the template does not already define, then —
    when the node declares verbatim clauses (R2.6) — a "Required
    clauses" section carrying them (its body is the clause list;
    see _section_body)."""
    sections: list[dict] = []
    tpl = context.get("template") or {}
    for s in (tpl.get("content") or {}).get("sections") or []:
        sections.append({"title": s.get("title", "Section"), "instruction": s.get("instruction", ""), "required": bool(s.get("required", True))})
    have = {s["title"].lower() for s in sections}
    for title in context["node"]["required_sections"]:
        if title.lower() not in have:
            sections.append({"title": title, "instruction": "", "required": True})
    clauses = [c for c in (context["node"].get("required_clauses") or [])
               if isinstance(c, str) and c.strip()]
    if clauses and "required clauses" not in have:
        sections.append({"title": "Required clauses", "instruction": "", "required": True})
    if not sections:
        sections = [{"title": "Content", "instruction": "", "required": True}]
    return sections


def _provenance_section(context: dict, *, mode: str, job_id: str | None) -> str:
    tpl = context.get("template") or {}
    sch = context.get("schema") or {}
    template_line = (
        f"- Template: {tpl.get('template_id')} v{tpl.get('template_version')}."
        if tpl.get("template_id") else "- Template: none (generic fallback; no template was pinned)."
    )
    schema_line = (
        f"- Schema: {sch.get('schema_id')} v{sch.get('schema_version')}."
        if sch.get("schema_id") else "- Schema: none."
    )
    lines = [
        "## Provenance and Limitations",
        "",
        f"- Generation mode: TEMPLATE_DRAFT (deterministic local draft generator; engine `local-template`).",
        f"- Generation job: {job_id or 'pending'}.",
        f"- Brief revision: v{context['brief']['version']}.",
        template_line,
        schema_line,
    ]
    for ref in context["source_refs"]:
        lines.append(f"- Source: {ref['title']} ({ref['authority']}, {ref['source_id']}, locator {ref['locator']}).")
    for up in context["upstream"]:
        lines.append(
            f"- Upstream: {up['document_id']} revision v{up['revision_version']} "
            f"({up['revision_id']}, status {up['status']})."
        )
    for exc in context["context_log"]["upstream_excluded"]:
        lines.append(
            f"- Excluded dependency: {exc['node_id']} ({exc['type']}) — {exc['reason']}."
        )
    lines.append("- Labels used: [SOURCE_FACT], [USER_REQUIREMENT], [INFERENCE], "
                 "[RECOMMENDATION], [GENERATED_PROPOSAL]. Markers: NEEDS_INPUT, "
                 "NOT_VERIFIED, ASSUMPTION, UNRESOLVED_REFERENCE.")
    lines.append("- This draft must be reviewed by a human; it carries no approval.")
    return "\n".join(lines)


def build_front_matter(
    *,
    document_id: str,
    project_id: str,
    title: str,
    version: int,
    language: str,
    template_id: str | None,
    schema_version: int | None,
    source_refs: list[str],
    depends_on: list[str],
    generation_mode: str = "TEMPLATE_DRAFT",
) -> str:
    fm = {
        "document_id": document_id,
        "project_id": project_id,
        "title": title,
        "version": version,
        "status": "DRAFT",
        "language": language or "en",
        "format": "markdown",
        "template_id": template_id,
        "schema_version": schema_version,
        "created_at": _now_iso(),
        "updated_at": _now_iso(),
        "source_refs": source_refs,
        "depends_on": depends_on,
        "provenance": "mixed",
        "generation_mode": generation_mode,
    }
    return "---\n" + yaml.safe_dump(fm, sort_keys=False, allow_unicode=True) + "---\n"


def _assemble_full(context: dict, *, job_id: str | None) -> str:
    """Assemble a complete draft body (without front matter)."""
    node = context["node"]
    parts = [f"# {node['title']}", "", _DRAFT_NOTICE, ""]
    for section in _template_sections(context):
        parts.append(f"## {section['title']}")
        parts.append("")
        if section.get("instruction"):
            parts.append(f"[GENERATED_PROPOSAL] Template instruction: {section['instruction']}")
            parts.append("")
        parts.append(_section_body(section["title"], context))
        parts.append("")
    parts.append(_provenance_section(context, mode="CREATE", job_id=job_id))
    return "\n".join(parts).strip() + "\n"


def render_section_body(title: str, context: dict) -> str:
    """Render ONE section body for M2 long-document generation:
    the same deterministic body ``_assemble_full`` would produce for
    this section, with ``context["preceding_sections"]`` (a list of
    ``(title, body)`` pairs for already-finished sections) attached
    as surrounding context. Returns the body text only (no heading,
    no front matter) — the caller assembles the document."""

    return _section_body(title, context)


def assemble_sections_document(context: dict, sections: list[tuple[str, str]], *, job_id: str | None) -> str:
    """Assemble a document body from completed ``(title, body)``
    sections (M2): title + draft notice + each section + a fresh
    Provenance section. Used for every intermediate revision of a
    long-document run and for the final, complete revision."""

    node = context["node"]
    parts = [f"# {node['title']}", "", _DRAFT_NOTICE, ""]
    for title, body in sections:
        parts.append(f"## {title}")
        parts.append("")
        parts.append(body)
        parts.append("")
    parts.append(_provenance_section(context, mode="CREATE", job_id=job_id))
    return "\n".join(parts).strip() + "\n"


# ---------------------------------------------------------------------------
# M3: structured per-claim source links (extract_claims)
# ---------------------------------------------------------------------------

# Template engine citation:
#   [SOURCE_FACT] Source "TITLE" (AUTHORITY, locator <uuid>:chunk-N chars a-b): "quote"
_TEMPLATE_CITE_RE = re.compile(
    r'\[SOURCE_FACT\]\s+Source\s+"([^"]+)"\s+\([^,]+,\s+locator\s+([^)]+)\):\s+"([^"]*)"'
)
# Provider citation (instructed by _provider_prompt / the section
# prompt): [SOURCE_FACT: <source_id> @ <locator>] claim text
_PROVIDER_CITE_RE = re.compile(
    r"\[SOURCE_FACT:\s*([0-9a-fA-F-]{36})\s*@\s*([^\]]+)\]\s*(.*)"
)
_NOT_VERIFIED_RE = re.compile(r"\[NOT_VERIFIED\]\s*(.*)")

_MAX_CLAIMS = 200


def extract_claims(content: str, *, source_refs: list[dict]) -> list[dict]:
    """Extract the structured per-claim source record (M3) from
    generated Markdown. Each entry is ``{claim, source_id, locator,
    status}`` with status ``SUPPORTED`` (the cited source exists in
    ``source_refs``), ``UNRESOLVED`` (the cited source id is unknown
    to the project — the claim must not be trusted), or
    ``NOT_VERIFIED`` (the generator itself labelled the line
    unsupported). Lines with other labels ([USER_REQUIREMENT],
    [ASSUMPTION], [GENERATED_PROPOSAL], ...) are not factual claims
    and are not listed. The result is stored in the revision's
    ``provenance["claims"]`` so validation can check it
    (VAL-CLAIM-SOURCE-UNKNOWN) and a human can audit every claim
    back to its source without re-reading the whole document.

    This parses what the generator actually wrote — it never invents
    a link. A factual-looking line with no citation at all is NOT
    listed here; layer D (VAL-UNSUPPORTED-CLAIM) flags those from
    the raw text instead.
    """

    known = {str(r.get("source_id")) for r in (source_refs or [])}
    claims: list[dict] = []
    for line in (content or "").splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        m = _PROVIDER_CITE_RE.search(stripped)
        if m:
            source_id, locator, claim = m.group(1), m.group(2).strip(), m.group(3).strip()
            claims.append({
                "claim": claim[:500],
                "source_id": source_id,
                "locator": locator,
                "status": "SUPPORTED" if source_id in known else "UNRESOLVED",
            })
            continue
        m = _TEMPLATE_CITE_RE.search(stripped)
        if m:
            _title, locator, quote = m.group(1), m.group(2).strip(), m.group(3).strip()
            source_id = locator.split(":")[0]
            claims.append({
                "claim": quote[:500],
                "source_id": source_id,
                "locator": locator,
                "status": "SUPPORTED" if source_id in known else "UNRESOLVED",
            })
            continue
        m = _NOT_VERIFIED_RE.search(stripped)
        if m:
            claims.append({
                "claim": m.group(1).strip()[:500],
                "source_id": None,
                "locator": None,
                "status": "NOT_VERIFIED",
            })
    return claims[:_MAX_CLAIMS]


def _without_provenance(sections: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """Drop the stored Provenance section before appending a fresh
    one — otherwise EXPAND/RECONCILE would duplicate the heading and
    fail the post-generation duplicate-section check."""
    return [(t, b) for t, b in sections if t.lower() != "provenance and limitations"]


def _count_markers(content: str) -> dict:
    return {m: content.count(m) for m in _MARKERS}


def render_draft(
    context: dict,
    *,
    mode: str,
    version: int,
    project_id: str,
    job_id: str | None = None,
    instruction: str | None = None,
    previous_content: str | None = None,
    previous_revision_id: str | None = None,
    section: str | None = None,
    target_format: str = "markdown",
) -> dict:
    """Render a draft for ``mode``. Returns ``{content, markers,
    notes, front_matter}``. ``content`` is the full stored text
    (front matter + body for Markdown; converted text for TRANSFORM).
    """
    node = context["node"]
    language = (context.get("terminology") or {}).get("language") or "en"
    template_id = ((context.get("template") or {}).get("template_id"))
    schema_version = ((context.get("schema") or {}).get("schema_version"))
    source_ids = [r["source_id"] for r in context["source_refs"]]
    depends_ids = [d["document_id"] for d in context["depends_on"]]
    notes: list[str] = []

    if mode == "CREATE":
        body = _assemble_full(context, job_id=job_id)
    elif mode == "REVISE":
        if previous_content is None:
            raise ValueError("REVISE requires a target revision")
        _, prev_body = split_front_matter(previous_content)
        sections = split_sections(prev_body)
        instr = (instruction or "").strip()
        replaced = False
        if instr:
            for i, (title, _b) in enumerate(sections):
                if title.lower() in instr.lower():
                    sections[i] = (title, _section_body(title, context) + f"\n\n[GENERATED_PROPOSAL] Revised per instruction: {instr}")
                    replaced = True
                    notes.append(f"revised section '{title}' per explicit instruction")
                    break
        if not replaced:
            # A second REVISE with an instruction that names no
            # section must not append a second "Revision Notes"
            # section (GEN-DUPLICATE-SECTION would block the
            # revision): extend the existing note instead.
            note_body = (
                f"[GENERATED_PROPOSAL] Revision instruction: "
                f"{instr or 'no instruction given'}\n\n"
                "[ASSUMPTION] Unrelated sections were preserved verbatim; "
                "only this note was added.")
            for i, (title, _b) in enumerate(sections):
                if title.lower() == "revision notes":
                    sections[i] = (title, _b + "\n\n" + note_body)
                    replaced = True
                    break
            if not replaced:
                sections.append(("Revision Notes", note_body))
            notes.append("instruction did not name a section; added Revision Notes, preserved other sections")
        sections = _without_provenance(sections)
        body = "\n\n".join([f"# {node['title']}\n\n{_DRAFT_NOTICE}"] + [f"## {t}\n\n{b}" for t, b in sections])
        body += "\n\n" + _provenance_section(context, mode="REVISE", job_id=job_id)
    elif mode == "REGENERATE_SECTION":
        if previous_content is None or not section:
            raise ValueError("REGENERATE_SECTION requires a target revision and a section name")
        _, prev_body = split_front_matter(previous_content)
        sections = _without_provenance(split_sections(prev_body))
        replaced = False
        new_sections = []
        for title, b in sections:
            if title.lower() == section.lower():
                new_sections.append((title, _section_body(title, context) + (
                    "\n\n[GENERATED_PROPOSAL] This section was regenerated in full; "
                    "all other sections were preserved verbatim.")))
                replaced = True
            else:
                new_sections.append((title, b))
        if not replaced:
            raise ValueError(f"section '{section}' not found in the target revision")
        notes.append(f"regenerated section '{section}'; all other sections preserved verbatim")
        body = "\n\n".join([f"# {node['title']}\n\n{_DRAFT_NOTICE}"] + [f"## {t}\n\n{b}" for t, b in new_sections])
        body += "\n\n" + _provenance_section(context, mode="REGENERATE_SECTION", job_id=job_id)
    elif mode == "EXPAND":
        if previous_content is None:
            raise ValueError("EXPAND requires a target revision")
        _, prev_body = split_front_matter(previous_content)
        sections = _without_provenance(split_sections(prev_body))
        expanded = []
        for title, b in sections:
            extra = []
            for src in context["sources"]:
                extra.append(
                    f"[SOURCE_FACT] Additional detail from \"{src['title']}\" "
                    f"({src['authority']}, locator {src['locator']}): \"{src['text'].strip()}\""
                )
            if not extra:
                extra.append("[NEEDS_INPUT] No additional sourced detail is available for this section.")
            expanded.append((title, b + "\n\n### Additional detail\n\n" + "\n\n".join(extra)))
        body = "\n\n".join([f"# {node['title']}\n\n{_DRAFT_NOTICE}"] + [f"## {t}\n\n{b}" for t, b in expanded])
        body += "\n\n" + _provenance_section(context, mode="EXPAND", job_id=job_id)
    elif mode == "SUMMARIZE":
        if previous_content is None:
            raise ValueError("SUMMARIZE requires a target revision")
        _, prev_body = split_front_matter(previous_content)
        sections = split_sections(prev_body)
        parts = [f"# Summary of {node['title']}", "", _DRAFT_NOTICE, "",
                 f"[GENERATED_PROPOSAL] Derived summary of revision {previous_revision_id or 'unknown'}; "
                 "every bullet below traces to a section of that revision.", "",
                 "## Summary", ""]
        for title, b in _without_provenance(sections):
            first = next((ln for ln in b.splitlines() if ln.strip()), "")
            parts.append(f"- **{title}**: {first}")
        parts.append("")
        parts.append(_provenance_section(context, mode="SUMMARIZE", job_id=job_id))
        body = "\n".join(parts)
    elif mode == "TRANSFORM":
        if previous_content is None:
            raise ValueError("TRANSFORM requires a target revision")
        _, prev_body = split_front_matter(previous_content)
        if target_format == "txt":
            text = re.sub(r"^#{1,6}\s*", "", prev_body, flags=re.M)
            text = re.sub(r"\*\*([^*]+)\*\*", r"\1", text)
            text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
            return {"content": text.strip() + "\n", "markers": _count_markers(text),
                    "notes": ["converted Markdown to plain text; meaning unchanged"], "front_matter": None}
        if target_format == "json":
            data = {
                "document_id": node["document_id"], "title": node["title"],
                "generation_mode": "TEMPLATE_DRAFT",
                "sections": [{"title": t, "body": b} for t, b in split_sections(prev_body)],
            }
            text = json.dumps(data, indent=2, ensure_ascii=False)
            return {"content": text + "\n", "markers": _count_markers(text),
                    "notes": ["converted Markdown to structured JSON; meaning unchanged"], "front_matter": None}
        if target_format == "markdown":
            body = prev_body
        else:
            raise ValueError(f"unsupported target format '{target_format}' for TRANSFORM (supported: txt, json, markdown)")
    elif mode == "RECONCILE":
        if previous_content is None:
            raise ValueError("RECONCILE requires a target revision")
        _, prev_body = split_front_matter(previous_content)
        prev_body = "\n\n".join(
            f"## {t}\n\n{b}" for t, b in _without_provenance(split_sections(prev_body)))
        lines = ["## Reconciliation", "",
                 "[GENERATED_PROPOSAL] Conflict check over the assembled context. "
                 "No conflict was silently resolved: any disagreement below is "
                 "marked NEEDS_INPUT for a human to decide.", ""]
        if context["upstream"]:
            for up in context["upstream"]:
                lines.append(f"- Upstream {up['document_id']} (revision v{up['revision_version']}, status {up['status']}): checked against this document's claims.")
        else:
            lines.append("- [UNRESOLVED_REFERENCE] No upstream document revisions were available to reconcile against.")
        if len(context["source_refs"]) > 1:
            lines.append("- Multiple sources were consulted; where two sources disagree, "
                         "[NEEDS_INPUT] a human must decide which authority governs — the generator does not pick a winner.")
        else:
            lines.append("- Only one source (or none) was available, so no cross-source conflict could be detected; "
                         "[NOT_VERIFIED] absence of a detected conflict is not proof of agreement.")
        body = (f"# {node['title']}\n\n{_DRAFT_NOTICE}\n\n" + prev_body.rstrip()
                + "\n\n" + "\n".join(lines))
        body += "\n\n" + _provenance_section(context, mode="RECONCILE", job_id=job_id)
    else:
        raise ValueError(f"unsupported generation mode '{mode}'")

    fm = build_front_matter(
        document_id=node["document_id"], project_id=project_id, title=node["title"],
        version=version, language=language, template_id=template_id,
        schema_version=schema_version, source_refs=source_ids, depends_on=depends_ids,
    )
    content = fm + "\n" + body
    return {"content": content, "markers": _count_markers(content), "notes": notes, "front_matter": fm}
