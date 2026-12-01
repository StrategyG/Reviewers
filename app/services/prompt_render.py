"""Deterministic prompt renderer (R2.6 prompt engine).

Renders the exact prompt text a provider call uses, from the
approved plan node + pinned template + plan glossary + brief +
sources + upstream documents. Pure functions: no database, no
provider call, no clock, no randomness — the same inputs always
produce the same text byte-for-byte.

Two hashes identify a rendering:

- ``variant_key`` — sha256 of the canonical rendering *inputs*
  (renderer version, document/node, template pin, clause lists,
  instruction, style, character tags, media refs, QC feedback).
  The same inputs resolve to the same variant row; re-rendering
  never duplicates a variant.
- ``prompt_sha256`` — sha256 of the rendered text itself, so a
  later reader can verify the exact bytes that were sent.

What the renderer guarantees, and what it does not:

- Required clauses are embedded verbatim in a fenced block, and
  the provider is instructed to reproduce them verbatim. Forbidden
  clauses are listed as prohibitions. (Validation rules
  VAL-REQUIRED-TEXT / VAL-FORBIDDEN-TEXT check the output.)
- Lists are emitted in a stable order (template sections in plan
  order, glossary terms sorted, sources sorted by locator,
  upstream sorted by document id, brief as sorted-key JSON), so
  re-rendering the same stored inputs is byte-identical even if
  the rows were stored in a different order.
- The renderer never invents content: every line traces to an
  input (node, template, glossary, brief, source, upstream, or an
  explicit caller argument). Missing information is marked
  NEEDS_INPUT, never filled in with plausible text.
- The renderer does NOT decide whether the prompt is good — that
  is the QC loop's job (``prompt_engine``) — and it never approves
  anything.
"""

from __future__ import annotations

import hashlib
import json

RENDERER_VERSION = "prompt-render/1"

# The section that carries the node's verbatim-clause contract in a
# template draft (local_draft renders the same title).
REQUIRED_CLAUSES_SECTION = "Required clauses"

_MAX_CLAUSES = 50


def _clean_str_list(values: list | None) -> list[str]:
    """Strip + drop blanks, preserving order (dedup keeps the first
    occurrence — a repeated clause in the input is one clause)."""
    out: list[str] = []
    seen: set[str] = set()
    for value in values or []:
        if not isinstance(value, str):
            continue
        cleaned = value.strip()
        if not cleaned or cleaned in seen:
            continue
        seen.add(cleaned)
        out.append(cleaned)
    return out[:_MAX_CLAUSES]


def _sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _fence_for(clauses: list[str]) -> str:
    """A fence longer than any backtick run inside the clauses
    (minimum 3), so a clause containing ``` cannot close the
    verbatim block early."""
    longest = 0
    for clause in clauses:
        run = 0
        for ch in clause:
            run = run + 1 if ch == "`" else 0
            longest = max(longest, run)
    return "`" * max(3, longest + 1)


def _canonical_json(value: object) -> str:
    """Stable JSON for hashing: sorted keys, tight separators."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def canonical_inputs(
    *, document_id: str, node_id: str,
    template_id: str | None, template_version: int | None,
    schema_id: str | None = None, schema_version: int | None = None,
    required_clauses: list | None = None, forbidden_clauses: list | None = None,
    required_sections: list | None = None, acceptance_criteria: list | None = None,
    instruction: str | None = None, style: dict | None = None,
    character_tags: list | None = None, media_refs: list | None = None,
    qc_feedback: list | None = None, mode: str = "CREATE",
    glossary_terms: list | None = None,
) -> dict:
    """The canonical input record a variant key is computed from.
    Everything that can change the rendered text is in here — and
    nothing that cannot (no timestamps, no row ids, no job ids)."""
    terms = sorted(
        ({"term": str(t.get("term") or ""), "definition": str(t.get("definition") or "")}
         for t in (glossary_terms or []) if isinstance(t, dict) and t.get("term")),
        key=lambda item: item["term"].lower(),
    )
    return {
        "renderer_version": RENDERER_VERSION,
        "document_id": document_id,
        "node_id": node_id,
        "template_id": template_id,
        "template_version": template_version,
        "schema_id": schema_id,
        "schema_version": schema_version,
        "mode": mode,
        "glossary_terms": terms,
        "required_clauses": _clean_str_list(required_clauses),
        "forbidden_clauses": _clean_str_list(forbidden_clauses),
        "required_sections": _clean_str_list(required_sections),
        "acceptance_criteria": _clean_str_list(acceptance_criteria),
        "instruction": (instruction or "").strip() or None,
        "style": style or None,
        "character_tags": _clean_str_list(character_tags),
        "media_refs": _clean_str_list(media_refs),
        "qc_feedback": [
            {"rule_id": str(f.get("rule_id") or ""),
             "message": str(f.get("message") or "")}
            for f in (qc_feedback or [])
            if isinstance(f, dict)
        ],
    }


def variant_key_for(inputs: dict) -> str:
    """sha256 hex of the canonical inputs (sorted-key JSON)."""
    return _sha256_hex(_canonical_json(inputs))


def render_prompt_text(
    *, node: dict, template: dict | None = None, schema: dict | None = None,
    brief_snapshot: dict | None = None, brief_version: int | None = None,
    glossary_terms: list | None = None, sources: list | None = None,
    upstream: list | None = None, style: dict | None = None,
    instruction: str | None = None, character_tags: list | None = None,
    media_refs: list | None = None, qc_feedback: list | None = None,
    mode: str = "CREATE",
) -> str:
    """Render the exact prompt text for one document.

    ``node`` is the generation-context node dict (see
    ``context_service.assemble_context``); ``template`` / ``schema``
    are the resolved template/schema info dicts (or None);
    ``glossary_terms`` is a list of {term, definition} (any order —
    sorted here); ``sources`` a list of {title, authority, locator,
    text} (sorted by locator here); ``upstream`` a list of
    {document_id, revision_version, excerpt} (sorted by document id
    here). ``character_tags`` are @-markers (e.g. "@NARA-7") and
    ``media_refs`` are media references (paths/ids) the provider
    must honour; ``qc_feedback`` is a list of {rule_id, message}
    findings from a previous QC verdict, rendered as the feedback
    block the next generation must address.
    """
    node_id = node.get("node_id") or ""
    document_id = node.get("document_id") or ""
    title = node.get("title") or ""
    purpose = node.get("purpose") or "not stated in the plan."
    reader = node.get("intended_reader") or "not stated in the plan."
    required_sections = _clean_str_list(node.get("required_sections"))
    required_clauses = _clean_str_list(node.get("required_clauses"))
    forbidden_clauses = _clean_str_list(node.get("forbidden_clauses"))
    acceptance = _clean_str_list(node.get("acceptance_criteria"))
    tags = _clean_str_list(character_tags)
    refs = _clean_str_list(media_refs)
    feedback = [
        {"rule_id": str(f.get("rule_id") or ""), "message": str(f.get("message") or "")}
        for f in (qc_feedback or []) if isinstance(f, dict)
    ]

    lines: list[str] = []
    lines.append(f"Document: {title} ({document_id})")
    lines.append(f"Node: {node_id}")
    lines.append(f"Purpose: {purpose}")
    lines.append(f"Intended reader: {reader}")
    lines.append(f"Generation mode: {mode}")
    if template and template.get("template_id"):
        lines.append(
            f"Template: {template.get('template_id')} "
            f"v{template.get('template_version')}.")
    else:
        lines.append("Template: none (generic fallback; no template was pinned).")
    if schema and schema.get("schema_id"):
        lines.append(
            f"Schema: {schema.get('schema_id')} "
            f"v{schema.get('schema_version')}.")
    lines.append("")
    lines.append("REQUIRED SECTIONS (in this order):")
    if required_sections:
        lines.extend(f"- {s}" for s in required_sections)
    else:
        lines.append("- (none declared)")
    lines.append("")
    # --- Verbatim-clause contract (R2.6) -------------------------------
    lines.append("REQUIRED CLAUSES — reproduce each of these VERBATIM in the document, exactly as written:")
    if required_clauses:
        # A fenced block, so the provider copies the clauses
        # character-for-character instead of re-typing (and
        # paraphrasing) them. The fence is lengthened past any
        # backtick run inside a clause, so the block never closes
        # early.
        fence = _fence_for(required_clauses)
        lines.append(fence)
        lines.extend(required_clauses)
        lines.append(fence)
    else:
        lines.append("- (none declared)")
    lines.append("")
    lines.append("FORBIDDEN TEXT — none of these may appear anywhere in the document:")
    if forbidden_clauses:
        lines.extend(f"- {c}" for c in forbidden_clauses)
    else:
        lines.append("- (none declared)")
    lines.append("")
    lines.append("ACCEPTANCE CRITERIA:")
    if acceptance:
        lines.extend(f"- {c}" for c in acceptance)
    else:
        lines.append("- (none declared)")
    lines.append("")
    # --- Glossary (canonical terms, sorted) ---------------------------
    terms = sorted(
        ((str(t.get("term") or ""), str(t.get("definition") or ""))
         for t in (glossary_terms or []) if isinstance(t, dict) and t.get("term")),
        key=lambda pair: pair[0].lower(),
    )
    lines.append("GLOSSARY (canonical terms — use these exact wordings):")
    if terms:
        lines.extend(f"- {term}: {definition}" for term, definition in terms)
    else:
        lines.append("- (no plan glossary)")
    lines.append("")
    # --- Brief (sorted-key JSON: stable across renders) ---------------
    lines.append("BRIEF:")
    snapshot = brief_snapshot or {}
    if brief_version is not None:
        lines.append(f"(brief revision v{brief_version})")
    lines.append(_canonical_json(snapshot))
    lines.append("")
    # --- Sources (sorted by locator) -----------------------------------
    srcs = sorted(
        (s for s in (sources or []) if isinstance(s, dict)),
        key=lambda s: str(s.get("locator") or ""),
    )
    lines.append("SOURCES (quoted with locators — cite per claim):")
    if srcs:
        for src in srcs:
            lines.append(
                f"- [{src.get('authority') or 'unknown'}] "
                f"{src.get('title') or 'untitled'} "
                f"({src.get('locator') or 'no-locator'}): "
                f"{(src.get('text') or '').strip()}")
    else:
        lines.append("- (no sources)")
    lines.append("")
    # --- Upstream (sorted by document id) ------------------------------
    ups = sorted(
        (u for u in (upstream or []) if isinstance(u, dict)),
        key=lambda u: str(u.get("document_id") or ""),
    )
    lines.append("UPSTREAM DOCUMENTS:")
    if ups:
        for up in ups:
            lines.append(
                f"- {up.get('document_id')} "
                f"v{up.get('revision_version')}: "
                f"{(up.get('excerpt') or '').strip()}")
    else:
        lines.append("- (none)")
    lines.append("")
    # --- Character tags / media references (when provided) -------------
    if tags:
        lines.append("CHARACTER TAGS (honour these markers exactly):")
        lines.extend(f"- {tag}" for tag in tags)
        lines.append("")
    if refs:
        lines.append("MEDIA REFERENCES (honour these references):")
        lines.extend(f"- {ref}" for ref in refs)
        lines.append("")
    # --- Style ----------------------------------------------------------
    if style:
        from app.services import style as _style

        lines.append(_style.style_prompt_text(style))
        lines.append("")
    # --- QC feedback (revised variants only) ---------------------------
    if feedback:
        lines.append(
            "QC FEEDBACK — a previous generation failed QC with these "
            "findings; address every one of them, changing nothing else:")
        for finding in feedback:
            rule = finding["rule_id"] or "QC"
            lines.append(f"- [{rule}] {finding['message']}")
        lines.append("")
    # --- Instructions ----------------------------------------------------
    if (instruction or "").strip():
        lines.append("ADDITIONAL INSTRUCTION:")
        lines.append(instruction.strip())
        lines.append("")
    lines.append(
        "INSTRUCTIONS: write Markdown with YAML front matter "
        "(document_id, project_id, title, version, status DRAFT, "
        "language, format markdown, template_id, schema_version, "
        "created_at, updated_at, source_refs, depends_on, provenance, "
        "generation_mode PROVIDER_DRAFT). Mark missing information "
        "NEEDS_INPUT; never invent facts, citations, dates, or people.")
    lines.append(
        "Citation rule: attach every factual claim to one of the "
        "sources listed above as `[SOURCE_FACT: <source_id> @ <locator>]` "
        "using that source's exact id and locator. A claim you cannot "
        "support from a listed source must be written as `[NOT_VERIFIED] "
        "<claim>` instead. Never cite a source id or locator that is "
        "not listed above.")
    lines.append(
        "Clause rule: a REQUIRED CLAUSE must appear in the document "
        "exactly as written above — do not paraphrase, shorten, or "
        "reword it. FORBIDDEN TEXT must not appear at all, in any "
        "form.")
    lines.append(f"Renderer: {RENDERER_VERSION}.")
    return "\n".join(lines) + "\n"


def prompt_sha256(text: str) -> str:
    """sha256 hex of rendered prompt text."""
    return _sha256_hex(text)
