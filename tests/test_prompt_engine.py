"""R2.6 prompt engine (service layer): verbatim clause rules,
deterministic renderer, clause schema caps, and the GEN- gate that
blocks a generation whose content violates its node's clauses.

MCP wiring for the same engine lives in
``tests/test_mcp_prompt_engine_wiring.py``.
"""

from __future__ import annotations

import uuid

import pytest
from pydantic import ValidationError as PydanticValidationError

from app.models.project import Project
from app.models.user import User
from app.schemas.plan import NodeCreate, NodeUpdate
from app.services import plan_service, prompt_render, validation_service
from tests.conftest import TestSessionLocal
from tests.test_phase2_plans import _propose, _setup
from tests.test_phase3_generation import (
    _create_doc,
    _ensure_seed_templates,
    _generate,
    _setup_approved,
    BRIEF3,
)
from tests.test_phase4_validation import (
    _findings,
    _front_matter,
    _seed_revision,
    _validate,
)

# The template draft always carries this marker verbatim, so it is a
# deterministic required clause; the forbidden phrase is absent from
# every draft by construction.
CLAUSE_REQUIRED = "TEMPLATE_DRAFT"
CLAUSE_FORBIDDEN = "FORBIDDEN PHRASE XYZ"
CLAUSE_NOWHERE = "PHRASE THAT IS NOWHERE IN THE DRAFT"


def _setup_claused(client, required_clauses, forbidden_clauses):
    """Approved plan whose N002 node carries the given clauses
    (set while the plan is still DRAFT, then approved)."""
    headers, project = _setup(client, BRIEF3)
    _ensure_seed_templates(client, headers, project)
    plan = _propose(client, headers, project["id"])
    with TestSessionLocal() as db:
        proj = db.get(Project, uuid.UUID(project["id"]))
        plan_row = plan_service.get_plan(db, plan_id=uuid.UUID(plan["id"]))
        owner = db.get(User, proj.created_by_id)
        plan_service.update_node(
            db, plan=plan_row, actor=owner, node_id="N002",
            payload=NodeUpdate(required_clauses=required_clauses,
                               forbidden_clauses=forbidden_clauses))
        db.commit()
    resp = client.post(
        f"/api/v1/document-plans/{plan['id']}/approve", json={}, headers=headers)
    assert resp.status_code == 200, resp.text
    return headers, project, resp.json()


def _node_kwargs(**overrides):
    kwargs = {
        "node_id": "N002", "document_id": "DOC-002", "title": "User Guide",
        "required_sections": ["Overview", "Getting Started"],
        "acceptance_criteria": ["Every endpoint is documented."],
        "required_clauses": [CLAUSE_REQUIRED],
        "forbidden_clauses": [CLAUSE_FORBIDDEN],
    }
    kwargs.update(overrides)
    return kwargs


def _render(**overrides):
    # Render-level kwargs (instruction, character_tags, media_refs,
    # qc_feedback, mode) override the render call; everything else
    # overrides the node dict.
    render_kwargs = {
        "instruction": "Write plainly.",
        "character_tags": ["@NARA-7"],
        "media_refs": ["media/ref-1.png"],
        "qc_feedback": None,
        "mode": "CREATE",
    }
    node_overrides = {}
    for key, value in overrides.items():
        if key in render_kwargs:
            render_kwargs[key] = value
        else:
            node_overrides[key] = value
    node = _node_kwargs(**node_overrides)
    return prompt_render.render_prompt_text(
        node=node, template=None, schema=None,
        brief_snapshot={"purpose": "Document the Acme widget API."},
        brief_version=1, glossary_terms=[{"term": "widget", "definition": "the Acme device"}],
        sources=[], upstream=[], style=None,
        **render_kwargs,
    )


# --- renderer: determinism -------------------------------------------------

def test_renderer_deterministic_same_inputs_same_key_and_sha():
    text_a = _render()
    text_b = _render()
    assert text_a == text_b
    inputs_a = prompt_render.canonical_inputs(
        document_id="DOC-002", node_id="N002",
        template_id=None, template_version=None, mode="CREATE",
        required_clauses=[CLAUSE_REQUIRED],
        forbidden_clauses=[CLAUSE_FORBIDDEN])
    inputs_b = prompt_render.canonical_inputs(
        document_id="DOC-002", node_id="N002",
        template_id=None, template_version=None, mode="CREATE",
        required_clauses=[CLAUSE_REQUIRED],
        forbidden_clauses=[CLAUSE_FORBIDDEN])
    assert prompt_render.variant_key_for(inputs_a) == prompt_render.variant_key_for(inputs_b)
    assert prompt_render.prompt_sha256(text_a) == prompt_render.prompt_sha256(text_b)


def test_renderer_key_changes_when_input_changes():
    base = prompt_render.canonical_inputs(
        document_id="DOC-002", node_id="N002",
        template_id=None, template_version=None, mode="CREATE",
        required_clauses=[CLAUSE_REQUIRED])
    changed_instruction = prompt_render.canonical_inputs(
        document_id="DOC-002", node_id="N002",
        template_id=None, template_version=None, mode="CREATE",
        required_clauses=[CLAUSE_REQUIRED], instruction="Different.")
    changed_feedback = prompt_render.canonical_inputs(
        document_id="DOC-002", node_id="N002",
        template_id=None, template_version=None, mode="CREATE",
        required_clauses=[CLAUSE_REQUIRED],
        qc_feedback=[{"rule_id": "X", "message": "fix this"}])
    changed_mode = prompt_render.canonical_inputs(
        document_id="DOC-002", node_id="N002",
        template_id=None, template_version=None, mode="REVISE",
        required_clauses=[CLAUSE_REQUIRED])
    keys = {
        prompt_render.variant_key_for(base),
        prompt_render.variant_key_for(changed_instruction),
        prompt_render.variant_key_for(changed_feedback),
        prompt_render.variant_key_for(changed_mode),
    }
    assert len(keys) == 4  # every text-changing input changes the key


def test_renderer_clause_blocks_verbatim_and_fenced():
    text = _render()
    assert "REQUIRED CLAUSES" in text
    assert CLAUSE_REQUIRED in text
    assert "FORBIDDEN TEXT" in text
    assert CLAUSE_FORBIDDEN in text
    assert "Write plainly." in text
    assert "@NARA-7" in text
    assert "media/ref-1.png" in text
    assert "widget" in text and "the Acme device" in text
    # The required clause sits inside a fenced verbatim block, so a
    # provider can copy it without re-typing it.
    required_block = text.split("REQUIRED CLAUSES")[1].split("## ")[0]
    assert "```" in required_block
    assert required_block.count(CLAUSE_REQUIRED) == 1


def test_renderer_escapes_a_clause_containing_a_fence():
    text = _render(required_clauses=["a clause with ``` inside it"])
    block = text.split("REQUIRED CLAUSES")[1].split("## ")[0]
    # The fence is lengthened past the clause's own fence, so the
    # clause stays inside one verbatim block.
    assert "````" in block
    assert "a clause with ``` inside it" in block


def test_renderer_qc_feedback_block_lists_findings_verbatim():
    feedback = [{"rule_id": "VISUAL-DRIFT", "message": "the widget renders blue, must be amber"}]
    text = _render(qc_feedback=feedback)
    assert "QC FEEDBACK" in text
    assert "[VISUAL-DRIFT] the widget renders blue, must be amber" in text
    assert prompt_render.render_prompt_text(
        node=_node_kwargs(), template=None, schema=None,
        brief_snapshot=None, brief_version=None, glossary_terms=[],
        sources=[], upstream=[], style=None, instruction=None,
        character_tags=None, media_refs=None, qc_feedback=None,
        mode="CREATE") != text


def test_contains_verbatim_collapses_whitespace_case_sensitive():
    contains = validation_service._contains_verbatim
    assert contains("the widget\n  renders   blue", "the widget renders blue")
    assert contains("prefix TEMPLATE_DRAFT suffix", "TEMPLATE_DRAFT")
    assert not contains("the widget renders blue", "the widget renders amber")
    assert not contains("template_draft", "TEMPLATE_DRAFT")  # case-sensitive
    assert not contains("anything", "")
    assert not contains("anything", "   ")


# --- clause schema caps ------------------------------------------------------

def test_clause_schema_caps_and_cleaning():
    assert NodeCreate(
        node_id="N001", document_id="DOC-001", path="/t", title="T",
        required_clauses=["  spaced clause  ", "", "   "]
    ).required_clauses == ["spaced clause"]
    with pytest.raises(PydanticValidationError):
        NodeCreate(node_id="N001", document_id="DOC-001", path="/t", title="T",
                   required_clauses=[f"c{i}" for i in range(51)])
    with pytest.raises(PydanticValidationError):
        NodeCreate(node_id="N001", document_id="DOC-001", path="/t", title="T",
                   forbidden_clauses=["x" * 2001])
    with pytest.raises(PydanticValidationError):
        NodeUpdate(required_clauses=[f"c{i}" for i in range(51)])


# --- VAL-REQUIRED-TEXT / VAL-FORBIDDEN-TEXT ---------------------------------

def test_val_required_and_forbidden_pass_when_clauses_hold(client):
    headers, project, plan = _setup_claused(
        client, [CLAUSE_REQUIRED], [CLAUSE_FORBIDDEN])
    doc = _create_doc(client, headers, plan, "N002")
    resp = _generate(client, headers, doc["id"])
    assert resp.status_code == 201, resp.text
    run = _validate(client, headers, doc["id"])
    assert run["ruleset_version"] == "validation-ruleset-1.1"
    required = _findings(run, "VAL-REQUIRED-TEXT", "PASS")
    assert required, run["findings"]
    # PASS findings are informational; the MAJOR severity applies to
    # the FAIL case (the rule is blocking when it fails).
    assert required[0]["severity"] == "INFO"
    forbidden = _findings(run, "VAL-FORBIDDEN-TEXT", "PASS")
    assert forbidden, run["findings"]
    assert forbidden[0]["severity"] == "INFO"


def test_val_required_text_fails_when_clause_absent(client):
    """A revision that dropped the clause (e.g. a provider
    generation that paraphrased it) fails validation MAJOR. The
    template draft cannot produce this case — it emits required
    clauses verbatim by construction — so the revision is seeded
    directly."""
    headers, project, plan = _setup_claused(
        client, [CLAUSE_NOWHERE], [])
    doc = _create_doc(client, headers, plan, "N002")
    _seed_revision(doc, _front_matter("DOC-002", "User Guide")
                   + "\n# User Guide\n\n## Overview\n\nSome content without the clause.\n")
    run = _validate(client, headers, doc["id"])
    assert run["status"] == "FAIL"
    failing = _findings(run, "VAL-REQUIRED-TEXT", "FAIL")
    assert failing, run["findings"]
    assert failing[0]["severity"] == "MAJOR"
    assert CLAUSE_NOWHERE in failing[0]["message"]


def test_val_forbidden_text_fails_when_clause_present(client):
    headers, project, plan = _setup_claused(
        client, [], [CLAUSE_REQUIRED])
    doc = _create_doc(client, headers, plan, "N002")
    _seed_revision(doc, _front_matter("DOC-002", "User Guide")
                   + "\n# User Guide\n\n## Overview\n\nTEMPLATE_DRAFT appears here.\n")
    run = _validate(client, headers, doc["id"])
    assert run["status"] == "FAIL"
    failing = _findings(run, "VAL-FORBIDDEN-TEXT", "FAIL")
    assert failing, run["findings"]
    assert failing[0]["severity"] == "MAJOR"
    assert CLAUSE_REQUIRED in failing[0]["message"]


def test_gen_forbidden_text_blocks_generation(client):
    """The GEN- gate blocks a generation whose content carries a
    forbidden clause: the template draft always contains
    TEMPLATE_DRAFT, so forbidding it must block the generation."""
    headers, project, plan = _setup_claused(
        client, [], [CLAUSE_REQUIRED])  # draft always carries TEMPLATE_DRAFT
    doc = _create_doc(client, headers, plan, "N002")
    resp = _generate(client, headers, doc["id"])
    assert resp.status_code in (400, 422), resp.text
    assert "GEN-FORBIDDEN-TEXT" in resp.text


def test_template_revise_twice_without_duplicate_revision_notes(client):
    """Regression: two consecutive template REVISE generations whose
    instructions name no section used to fail the second one with
    GEN-DUPLICATE-SECTION (a second 'Revision Notes' section was
    appended). The QC loop regenerates repeatedly, so it needs this
    to work."""
    headers, project, plan = _setup_approved(client)
    doc = _create_doc(client, headers, plan, "N002")
    assert _generate(client, headers, doc["id"]).status_code == 201
    content = None
    for _ in range(2):
        resp = _generate(client, headers, doc["id"],
                         {"mode": "REVISE",
                          "instruction": "Improve the wording throughout."})
        assert resp.status_code == 201, resp.text
        content = resp.json()["revision"]["content"]
    assert content.count("## Revision Notes") == 1
    assert content.count("Improve the wording throughout.") == 2


def test_val_rules_are_not_repairable_by_deterministic_repair(client):
    """A clause violation is a meaning decision (where the clause
    goes in the text), so it must NOT be in REPAIRABLE_RULES — the
    fix is a provider revise / QC loop, never a deterministic edit."""
    from app.services.self_validation import REPAIRABLE_RULES

    assert "VAL-REQUIRED-TEXT" not in REPAIRABLE_RULES
    assert "VAL-FORBIDDEN-TEXT" not in REPAIRABLE_RULES
