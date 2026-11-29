"""Style controls for generation (M6, roadmap Track A).

A style is a small JSON object carried per generation call:

    {"tone": "formal" | "plain" | "concise",
     "heading_depth": 1 | 2 | 3}

``tone`` selects the register of the template engine's label lines
(formal is the historical output, byte-identical to every draft
generated before M6). ``heading_depth`` controls the heading
structure inside each section: 1 is flat (historical), 2 groups the
section body under ``###`` sub-headings, 3 adds a ``####`` heading
per source fact / upstream reference. Section titles themselves
always stay ``##`` — validation's required-section checks depend on
that.

Precedence: an explicit per-call style wins; otherwise the brief's
``tone`` is honoured when it names a known tone; otherwise the
default. The brief tone is free text, so an unknown value is
ignored (never an error) — only an explicit per-call value is
validated strictly, so a typo fails loudly instead of silently
changing the output.
"""

from __future__ import annotations

from app.domain.errors import ValidationError

TONES = ("formal", "plain", "concise")
_HEADING_DEPTH_MIN = 1
_HEADING_DEPTH_MAX = 3
_STYLE_KEYS = frozenset({"tone", "heading_depth"})

DEFAULT_STYLE: dict = {"tone": "formal", "heading_depth": 1}

# Label lines the template engine writes per section, per tone.
# ``formal`` reproduces the pre-M6 wording exactly; ``plain`` and
# ``concise`` only rephrase the connective labels — quoted facts,
# markers and section titles never change.
STYLE_LABELS: dict[str, dict[str, str]] = {
    "formal": {
        "purpose": "Purpose of this document",
        "reader": "Intended reader",
        "criterion": "Acceptance criterion",
        "assumption": "Project assumption from the brief",
        "open_questions": "Open questions from the brief remain unanswered",
        "builds_on": "Builds on upstream document",
        "follows": "This section follows",
    },
    "plain": {
        "purpose": "What this document is for",
        "reader": "Who reads this",
        "criterion": "What it must do",
        "assumption": "What we assume",
        "open_questions": "Still open",
        "builds_on": "Builds on",
        "follows": "This section comes after",
    },
    "concise": {
        "purpose": "Purpose",
        "reader": "Reader",
        "criterion": "Must",
        "assumption": "Assumption",
        "open_questions": "Open",
        "builds_on": "Builds on",
        "follows": "After",
    },
}


def resolve_style(style: dict | None, *, brief_tone: str | None = None) -> dict:
    """Resolve the effective style for one generation call.

    ``style`` is the explicit per-call value (``None`` = not given);
    ``brief_tone`` is the brief's stored tone, honoured only when it
    names a known tone. Returns a fresh dict — never the caller's.
    Raises ValidationError on an explicit value that is not a dict,
    carries an unknown key, names an unknown tone, or has a
    heading_depth outside 1..3 (or not an int).
    """
    resolved = dict(DEFAULT_STYLE)
    if brief_tone and isinstance(brief_tone, str):
        tone = brief_tone.strip().lower()
        if tone in TONES:
            resolved["tone"] = tone
    if style is None:
        return resolved
    if not isinstance(style, dict):
        raise ValidationError("style must be an object like "
                              '{"tone": "formal", "heading_depth": 1}')
    unknown = sorted(set(style) - _STYLE_KEYS)
    if unknown:
        raise ValidationError(
            f"unknown style key(s): {', '.join(unknown)} "
            f"(supported: tone, heading_depth)")
    if "tone" in style:
        tone = style["tone"]
        if tone not in TONES:
            raise ValidationError(
                f"tone must be one of {', '.join(TONES)}, got {tone!r}")
        resolved["tone"] = tone
    if "heading_depth" in style:
        depth = style["heading_depth"]
        if isinstance(depth, bool) or not isinstance(depth, int):
            raise ValidationError("heading_depth must be an integer")
        if not _HEADING_DEPTH_MIN <= depth <= _HEADING_DEPTH_MAX:
            raise ValidationError(
                f"heading_depth must be between {_HEADING_DEPTH_MIN} and "
                f"{_HEADING_DEPTH_MAX}, got {depth!r}")
        resolved["heading_depth"] = depth
    return resolved


def labels_for(style: dict | None) -> dict[str, str]:
    """The template-engine label map for a (resolved) style."""
    tone = (style or {}).get("tone") or "formal"
    return STYLE_LABELS.get(tone, STYLE_LABELS["formal"])


def style_prompt_text(style: dict | None) -> str:
    """One paragraph for a provider prompt (M6): the style the
    provider must write in. The template engine applies the same
    style deterministically; the provider is instructed, not forced
    — its output is still checked by the post-generation checks."""
    resolved = resolve_style(style)
    tone = resolved["tone"]
    depth = resolved["heading_depth"]
    tone_line = {
        "formal": "Use a formal register: full sentences, precise labels.",
        "plain": "Use plain language: short sentences, everyday words.",
        "concise": "Use a concise register: short labels, no filler.",
    }[tone]
    depth_line = {
        1: "Keep each section flat (no sub-headings inside a section).",
        2: "Organise each section with '###' sub-headings "
           "(Requirements, Sources, Upstream, Notes) for the groups "
           "that have content.",
        3: "Organise each section with '###' sub-headings as in depth 2, "
           "and give every source fact and upstream reference its own "
           "'####' heading.",
    }[depth]
    return (
        f"Style rule (M6): tone '{tone}', heading depth {depth}. "
        f"{tone_line} {depth_line}"
    )
