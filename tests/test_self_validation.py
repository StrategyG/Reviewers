"""M4 self-validation loop — repair unit tests.

The deterministic template repairs in ``app.services.self_validation``
are pure content surgery (plus a generation context for the missing
section bodies), so they are tested here without a database: fake
findings in, repaired content out. The loop orchestration itself
(iterations, escalation, audit, the provider path) is covered at the
MCP level in ``tests/test_mcp_m4_m5.py``.
"""

from __future__ import annotations

from types import SimpleNamespace

from app.services.self_validation import (
    _apply_template_repairs,
    _number_near_term,
    _replace_number_near_term,
)

FAKE_CONTEXT = {
    "node": {
        "purpose": "Document the Acme widget API for integrators.",
        "intended_reader": "Software integrators",
        "acceptance_criteria": ["Every endpoint is documented with an example."],
        "required_sections": ["Purpose", "Content", "Summary"],
    },
    "brief": {"snapshot": {
        "purpose": "Document the Acme widget API.",
        "scope": "Public API surface of the Acme widget system.",
        "background": "The Acme widget system exposes a public API.",
        "free_text": "The overview states the purpose, the background explains "
                      "the context, the findings present results, the content covers "
                      "the widget API, the scope is the public API surface, and the "
                      "summary restates the key points for integrators.",
    }},
    "sources": [],
    "upstream": [],
    "assumptions": [],
    "open_questions": [],
}


def _finding(rule_id, *, section=None, evidence=None):
    return SimpleNamespace(rule_id=rule_id, section=section, evidence=evidence or {})


BASE = (
    "# User Guide\n\n"
    "## Purpose\n\nWhy this exists.\n\n"
    "## Content\n\nThe widget API.\n\n"
    "## Summary\n\nDone.\n"
)


def test_repair_reorders_required_sections():
    content = (
        "# User Guide\n\n"
        "## Purpose\n\nWhy this exists.\n\n"
        "## Summary\n\nDone.\n\n"
        "## Content\n\nThe widget API.\n"
    )
    findings = [_finding("VAL-SECTION-ORDER", evidence={
        "present_order": ["Purpose", "Summary", "Content"],
        "expected_order": ["Purpose", "Content", "Summary"],
    })]
    new, applied = _apply_template_repairs(content, findings, FAKE_CONTEXT, [])
    assert applied and applied[0]["rule_id"] == "VAL-SECTION-ORDER"
    titles = [line[3:] for line in new.splitlines() if line.startswith("## ")]
    assert titles == ["Purpose", "Content", "Summary"]
    assert "Why this exists." in new and "The widget API." in new


def test_repair_appends_missing_section_from_context():
    content = (
        "# User Guide\n\n"
        "## Purpose\n\nWhy this exists.\n\n"
        "## Content\n\nThe widget API.\n"
    )
    findings = [_finding("VAL-REQUIRED-SECTIONS", section="Summary", evidence={
        "required": ["Purpose", "Content", "Summary"],
        "present": ["Purpose", "Content"],
    })]
    new, applied = _apply_template_repairs(content, findings, FAKE_CONTEXT, [])
    assert any(a["rule_id"] == "VAL-REQUIRED-SECTIONS" for a in applied)
    assert "## Summary" in new
    assert "[NEEDS_INPUT]" not in new  # "summary" is covered by the brief
    titles = [line[3:] for line in new.splitlines() if line.startswith("## ")]
    assert titles == ["Purpose", "Content", "Summary"]


def test_repair_aligns_term_to_glossary_definition():
    content = BASE + (
        "\n## Definitions\n\n- Widget: a large machine that controls the factory.\n"
    )
    findings = [_finding("VAL-TERM-CONFLICT", evidence={
        "term": "Widget",
        "this_definition": "a large machine that controls the factory.",
        "glossary_definition": "a small device that reports status.",
        "glossary_term_id": "00000000-0000-0000-0000-000000000000",
    })]
    new, applied = _apply_template_repairs(content, findings, FAKE_CONTEXT, [])
    assert any(a["rule_id"] == "VAL-TERM-CONFLICT" for a in applied)
    assert "- Widget: a small device that reports status." in new
    assert "large machine" not in new


def test_repair_aligns_date_to_sibling_value():
    content = BASE.replace(
        "The widget API.", "The widget API.\n\nRelease date: 2026-02-01.")
    findings = [_finding("VAL-DATE-CONFLICT", evidence={
        "label": "release date", "this_value": "2026-02-01",
        "other_document": "DOC-002", "other_value": "2026-01-15",
    })]
    new, applied = _apply_template_repairs(content, findings, FAKE_CONTEXT, [])
    assert any(a["rule_id"] == "VAL-DATE-CONFLICT" for a in applied)
    assert "Release date: 2026-01-15." in new
    assert "2026-02-01" not in new


def test_repair_aligns_number_to_canonical_value():
    content = BASE.replace(
        "The widget API.", "The API rate limit is 200 requests per minute.")
    findings = [_finding("VAL-NUMBER-CONFLICT", evidence={
        "term": "API rate limit", "this_value": "200",
        "canonical_value": "100",
        "glossary_term_id": "00000000-0000-0000-0000-000000000000",
    })]
    new, applied = _apply_template_repairs(content, findings, FAKE_CONTEXT, [])
    assert any(a["rule_id"] == "VAL-NUMBER-CONFLICT" for a in applied)
    assert "The API rate limit is 100 requests per minute." in new


def test_repair_labels_unknown_source_claims_not_verified():
    content = (
        "# User Guide\n\n"
        "## Purpose\n\nWhy this exists.\n\n"
        "## Content\n\n"
        "[SOURCE_FACT: 00000000-0000-0000-0000-000000000000 @ nowhere] "
        "The widget API is fast.\n\n"
        "## Summary\n\nDone.\n"
    )
    findings = [_finding("VAL-CLAIM-SOURCE-UNKNOWN", evidence={
        "claims": [{"claim": "The widget API is fast.",
                    "source_id": "00000000-0000-0000-0000-000000000000",
                    "locator": "nowhere"}],
        "count": 1,
    })]
    new, applied = _apply_template_repairs(content, findings, FAKE_CONTEXT, [])
    assert any(a["rule_id"] == "VAL-CLAIM-SOURCE-UNKNOWN" for a in applied)
    assert "[NOT_VERIFIED] The widget API is fast." in new
    assert "00000000-0000-0000-0000-000000000000" not in new


def test_repair_reports_nothing_when_finding_matches_nothing():
    # A missing section with no generation context cannot be built,
    # and a term conflict for a term the document never defines
    # cannot be aligned — both report no repair.
    findings = [_finding("VAL-REQUIRED-SECTIONS", section="Summary", evidence={
        "required": ["Purpose", "Content", "Summary"], "present": ["Purpose", "Content"],
    })]
    _new, applied = _apply_template_repairs(BASE, findings, None, [])
    assert applied == []
    term = _finding("VAL-TERM-CONFLICT", evidence={
        "term": "Gadget", "this_definition": "x", "other_definition": "y",
    })
    _new, applied = _apply_template_repairs(BASE, [term], FAKE_CONTEXT, [])
    assert applied == []


def test_number_near_term_picks_nearest_number():
    assert _number_near_term(
        "The API rate limit is 200 requests per minute.", "API rate limit") == "200"
    assert _number_near_term(
        "In 2025 the API rate limit was 50, now it is 100.", "API rate limit") == "50"
    assert _number_near_term("No numbers here.", "API rate limit") is None
    assert _number_near_term("The widget is fast.", "API rate limit") is None


def test_replace_number_near_term_only_touches_term_lines():
    text = ("The API rate limit is 200 requests per minute.\n"
            "Other traffic was 999 requests per minute.\n")
    new, n = _replace_number_near_term(text, "API rate limit", "100")
    assert n == 1
    assert "The API rate limit is 100 requests per minute." in new
    assert "Other traffic was 999 requests per minute." in new
    # Already canonical: no change, no count.
    new, n = _replace_number_near_term(text.replace("200", "100"), "API rate limit", "100")
    assert n == 0
