"""Style controls (M6): resolve_style + the template engine's
style-aware rendering.

M6 acceptance (roadmap): the same plan with different style
parameters produces visibly different drafts; the template engine
stays deterministic for fixed parameters. The formal tone at
heading depth 1 is the historical output — byte-identical to every
draft generated before M6.
"""

from __future__ import annotations

import pytest

from app.domain.errors import ValidationError
from app.services import local_draft, style


def _context(style_value=None):
    ctx = {
        "node": {
            "node_id": "N002", "document_id": "DOC-002", "title": "User Guide",
            "purpose": "Guide users of the Acme widget.",
            "intended_reader": "Support engineers",
            "format": "markdown",
            "required_sections": ["Purpose", "Content", "Summary"],
            "optional_sections": [],
            "acceptance_criteria": ["Covers the widget status endpoint."],
            "source_requirements": [],
        },
        "brief": {"version": 1, "snapshot": {
            "free_text": "Write a guide for the Acme widget.",
            "purpose": "Help users run the widget.",
            "scope": "Widget setup and status.",
            "background": "The widget ships in March.",
            "language": "en",
        }},
        "sources": [{
            "title": "Acme Notes", "authority": "PRIMARY",
            "locator": "00000000-0000-0000-0000-000000000001:chunk-0 chars 0-50",
            "text": "The widget status endpoint returns the current state.",
            "source_id": "00000000-0000-0000-0000-000000000001",
        }],
        "source_refs": [{
            "source_id": "00000000-0000-0000-0000-000000000001",
            "title": "Acme Notes", "authority": "PRIMARY",
            "locator": "00000000-0000-0000-0000-000000000001:chunk-0 chars 0-50",
        }],
        "upstream": [],
        "depends_on": [],
        "template": {"template_id": "t1", "template_version": 1, "content": {"sections": [
            {"title": "Overview", "instruction": "", "required": True},
            {"title": "Background", "instruction": "", "required": True},
            {"title": "Findings", "instruction": "", "required": True},
            {"title": "Risks and Limitations", "instruction": "", "required": True},
            {"title": "Recommendations", "instruction": "", "required": True},
        ]}},
        "schema": {"schema_id": "s1", "schema_version": 1},
        "terminology": {"language": "en", "tone": None},
        "open_questions": [],
        "assumptions": ["Users have a widget account."],
        "exclusions": None,
        "instruction": None,
        "context_log": {"upstream_excluded": []},
    }
    if style_value is not None:
        ctx["style"] = style_value
    return ctx


def _body(style_value=None):
    rendered = local_draft.render_draft(
        _context(style_value), mode="CREATE", version=1, project_id="p1")
    _fm, body = local_draft.split_front_matter(rendered["content"])
    return body


# --- resolve_style ------------------------------------------------------------


def test_resolve_style_defaults():
    assert style.resolve_style(None) == {"tone": "formal", "heading_depth": 1}
    assert style.resolve_style({}) == {"tone": "formal", "heading_depth": 1}


def test_resolve_style_explicit_wins_over_brief_tone():
    assert style.resolve_style({"tone": "plain"}, brief_tone="formal") == {
        "tone": "plain", "heading_depth": 1}
    assert style.resolve_style({"heading_depth": 3}, brief_tone="plain") == {
        "tone": "plain", "heading_depth": 3}


def test_resolve_style_brief_tone_honoured_when_known():
    assert style.resolve_style(None, brief_tone="concise") == {
        "tone": "concise", "heading_depth": 1}
    assert style.resolve_style(None, brief_tone=" Formal ") == {
        "tone": "formal", "heading_depth": 1}
    # An unknown brief tone is ignored, never an error.
    assert style.resolve_style(None, brief_tone="flowery") == {
        "tone": "formal", "heading_depth": 1}


def test_resolve_style_rejects_invalid_explicit_values():
    with pytest.raises(ValidationError):
        style.resolve_style({"tone": "flowery"})
    with pytest.raises(ValidationError):
        style.resolve_style({"heading_depth": 0})
    with pytest.raises(ValidationError):
        style.resolve_style({"heading_depth": 4})
    with pytest.raises(ValidationError):
        style.resolve_style({"heading_depth": "2"})
    with pytest.raises(ValidationError):
        style.resolve_style({"heading_depth": True})
    with pytest.raises(ValidationError):
        style.resolve_style({"unknown_key": 1})
    with pytest.raises(ValidationError):
        style.resolve_style("plain")


def test_style_prompt_text():
    text = style.style_prompt_text({"tone": "plain", "heading_depth": 2})
    assert "tone 'plain'" in text and "heading depth 2" in text
    assert "###" in text  # depth 2 organises sections with ### sub-headings
    assert "formal" in style.style_prompt_text(None)


# --- template engine ----------------------------------------------------------


def test_formal_depth1_is_the_historical_output():
    # No style key at all (pre-M6 callers) and the explicit formal
    # style must render byte-identical bodies.
    assert _body() == _body({"tone": "formal", "heading_depth": 1})
    assert "Purpose of this document:" in _body()
    assert "###" not in _body()


def test_tones_change_only_the_labels():
    formal, plain, concise = _body(), _body({"tone": "plain"}), _body({"tone": "concise"})
    assert "Purpose of this document:" in formal
    assert "What this document is for:" in plain
    assert "[USER_REQUIREMENT] Purpose:" in concise
    assert "Purpose of this document:" not in plain
    assert "Purpose of this document:" not in concise
    # Quoted facts, markers and section titles never change.
    for body in (formal, plain, concise):
        assert "The widget status endpoint returns the current state." in body
        assert "## Overview" in body and "## Findings" in body


def test_heading_depth_groups_sections():
    depth1 = _body()
    assert "###" not in depth1
    depth2 = _body({"heading_depth": 2})
    assert "### Requirements" in depth2
    assert "### Sources" in depth2
    assert "### Notes" in depth2
    assert "## Overview" in depth2  # section titles stay ##
    depth3 = _body({"heading_depth": 3})
    assert "#### Source: Acme Notes" in depth3


def test_same_style_is_deterministic():
    assert _body({"tone": "plain", "heading_depth": 2}) == _body({"tone": "plain", "heading_depth": 2})
    assert _body({"tone": "plain"}) != _body({"tone": "concise"})
