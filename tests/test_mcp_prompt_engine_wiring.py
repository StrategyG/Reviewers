"""R2.6 wiring: ``render_prompt`` + ``submit_prompt_qc`` +
``list_prompt_variants`` + ``get_prompt_variant`` through the real
in-memory FastMCP session, and ``generate_document`` with
``prompt_text`` + ``prompt_variant_key`` through a test-only mock
provider adapter (tests only, never app code).

The QC loop is exercised end to end: fail -> revision task OPEN +
revised variant -> regenerate (template) -> pass resolves the task,
and 4 consecutive fails with max_retakes=3 escalate to
NEEDS_HUMAN_REVISION with the task left OPEN.
"""
from __future__ import annotations

import re

import pytest

from app.infra.providers.base import BaseProviderAdapter, ProviderResponse
from app.infra.providers.registry import register_adapter
from app.mcp.tool_versions import TOOL_VERSIONS
from app.services import prompt_render
from tests.test_mcp_batch import _owner_email
from tests.test_mcp_r1_2_r1_3_wiring import (
    _call_tool,
    _call_tool_err,
    _clean_queue_clients,
)
from tests.test_mcp_server import EXPECTED_TOOLS
from tests.test_phase3_generation import _create_doc, _generate
from tests.test_prompt_engine import (
    CLAUSE_FORBIDDEN,
    CLAUSE_REQUIRED,
    _setup_claused,
)
from tests.test_worker_redelivery import fake_redis, zero_backoff

__all__ = ["fake_redis", "zero_backoff", "_clean_queue_clients"]

EVIDENCE = "kanonis/C001-KFA_v001.png"
FINDING = {"rule_id": "VISUAL-DRIFT",
           "message": "the widget renders blue, must be amber"}


# --- inventory ---------------------------------------------------------------

def test_mcp_inventory_70_tools_with_prompt_engine():
    """R2.6 adds 4 tools (66 -> 70): 2 write (render, submit_qc) +
    2 read (list/get variants). All 1.0.0/stable; generate_document
    is 1.1.0 for its new optional prompt_text + prompt_variant_key."""
    assert len(EXPECTED_TOOLS) == 70
    for name in ("render_prompt", "submit_prompt_qc",
                 "list_prompt_variants", "get_prompt_variant"):
        assert name in EXPECTED_TOOLS
        assert TOOL_VERSIONS[name]["version"] == "1.0.0", name
        assert TOOL_VERSIONS[name]["status"] == "stable", name
    assert TOOL_VERSIONS["generate_document"]["version"] == "1.1.0"


# --- helpers -----------------------------------------------------------------

def _render(monkeypatch, email, doc_id, **kwargs):
    return _call_tool(monkeypatch, email, "render_prompt",
                      {"document_id": doc_id, **kwargs})


def _qc(monkeypatch, email, doc_id, verdict, **kwargs):
    return _call_tool(monkeypatch, email, "submit_prompt_qc",
                      {"document_id": doc_id, "verdict": verdict, **kwargs})


def _variants(monkeypatch, email, project_id, **kwargs):
    return _call_tool(monkeypatch, email, "list_prompt_variants",
                      {"project_id": project_id, **kwargs})


def _tasks(monkeypatch, email, project_id):
    return _call_tool(monkeypatch, email, "list_revision_tasks",
                      {"project_id": project_id})


def _setup_doc(client, fake_redis, monkeypatch):  # noqa: ARG001
    """Approved plan, N002 claused, template revision v1."""
    headers, project, plan = _setup_claused(
        client, [CLAUSE_REQUIRED], [CLAUSE_FORBIDDEN])
    doc = _create_doc(client, headers, plan, "N002")
    resp = _generate(client, headers, doc["id"])
    assert resp.status_code == 201, resp.text
    assert resp.json()["revision"]["version"] == 1
    return headers, project, plan, doc, _owner_email(project["id"])


# --- render_prompt -----------------------------------------------------------

def test_render_prompt_deterministic_and_idempotent(
        client, fake_redis, monkeypatch):
    _, project, _, doc, owner = _setup_doc(client, fake_redis, monkeypatch)
    first = _render(monkeypatch, owner, doc["id"])
    second = _render(monkeypatch, owner, doc["id"])
    assert first["variant"]["variant_key"] == second["variant"]["variant_key"]
    assert first["variant"]["prompt_sha256"] == second["variant"]["prompt_sha256"]
    assert first["prompt_text"] == second["prompt_text"]
    assert first["variant"]["attempt"] == 1
    assert first["variant"]["parent_variant_key"] is None
    assert first["variant"]["cost_usd"] is None
    assert first["variant"]["cost_basis"] == "not_priced"
    text = first["prompt_text"]
    assert CLAUSE_REQUIRED in text and "REQUIRED CLAUSES" in text
    assert CLAUSE_FORBIDDEN in text and "FORBIDDEN TEXT" in text
    # One variant row exists, not two (idempotent re-render).
    listed = _variants(monkeypatch, owner, project["id"])
    assert len(listed["variants"]) == 1
    assert listed["variants"][0]["variant_key"] == first["variant"]["variant_key"]
    # The full text comes back from get_prompt_variant.
    got = _call_tool(monkeypatch, owner, "get_prompt_variant",
                     {"project_id": project["id"],
                      "variant_key": first["variant"]["variant_key"]})
    assert got["variant"]["prompt_text"] == text


# --- QC loop: fail -> revise -> pass -----------------------------------------

def test_qc_loop_fail_revise_pass_resolves_task(client, fake_redis, monkeypatch):
    _, project, _, doc, owner = _setup_doc(client, fake_redis, monkeypatch)
    rendered = _render(monkeypatch, owner, doc["id"])

    # Pass first: no task exists, outcome QC_PASSED.
    passed = _qc(monkeypatch, owner, doc["id"], "pass", evidence_ref=EVIDENCE)
    assert passed["outcome"] == "QC_PASSED"
    assert passed["variant_key"] == rendered["variant"]["variant_key"]
    assert passed["resolved_task"] is None

    # Fail without regenerating: revised prompt ready, task OPEN.
    failed = _qc(monkeypatch, owner, doc["id"], "fail",
                 evidence_ref=EVIDENCE, findings=[FINDING], regenerate=False)
    assert failed["outcome"] == "REVISED_PROMPT_READY"
    assert failed["attempt"] == 2
    assert FINDING["message"] in failed["prompt_text"]
    assert failed["task"]["status"] == "OPEN"
    assert failed["task"]["error_code"] == "prompt_qc"
    assert failed["task"]["node_id"] == "N002"
    tasks = _tasks(monkeypatch, owner, project["id"])
    assert tasks["summary"] == {"OPEN": 1, "RESOLVED": 0}

    # Fail again, this time regenerating (template engine): a new
    # DRAFT revision v2, same single OPEN task, variant attempt 2
    # stamped on the revision so the next verdict finds the chain.
    regen = _qc(monkeypatch, owner, doc["id"], "fail",
                evidence_ref=EVIDENCE, findings=[FINDING], regenerate=True)
    assert regen["outcome"] == "REGENERATED"
    assert regen["new_revision_version"] == 2
    assert regen["variant_key"] != rendered["variant"]["variant_key"]
    tasks = _tasks(monkeypatch, owner, project["id"])
    assert tasks["summary"] == {"OPEN": 1, "RESOLVED": 0}

    # Pass on v2: the QC task resolves with the QC-pass resolution.
    passed2 = _qc(monkeypatch, owner, doc["id"], "pass", evidence_ref=EVIDENCE)
    assert passed2["outcome"] == "QC_PASSED"
    assert passed2["revision_version"] == 2
    assert passed2["resolved_task"]["status"] == "RESOLVED"
    assert passed2["resolved_task"]["resolution"] == "auto_resolved_on_qc_pass"
    tasks = _tasks(monkeypatch, owner, project["id"])
    assert tasks["summary"] == {"OPEN": 0, "RESOLVED": 1}


def test_qc_loop_exhaustion_escalates_after_max_retakes(
        client, fake_redis, monkeypatch):
    _, project, _, doc, owner = _setup_doc(client, fake_redis, monkeypatch)
    outcomes = []
    for _ in range(4):
        out = _qc(monkeypatch, owner, doc["id"], "fail",
                  evidence_ref=EVIDENCE, findings=[FINDING],
                  regenerate=True, max_retakes=3)
        outcomes.append(out["outcome"])
    # Baseline attempt 1 + 3 retakes (attempts 2, 3, 4); the 4th
    # fail judges attempt 4, which is past the bound -> escalate.
    assert outcomes == ["REGENERATED", "REGENERATED", "REGENERATED",
                        "NEEDS_HUMAN_REVISION"]
    last = _qc(monkeypatch, owner, doc["id"], "fail",
               evidence_ref=EVIDENCE, findings=[FINDING],
               regenerate=True, max_retakes=3)
    assert last["outcome"] == "NEEDS_HUMAN_REVISION"  # still escalated
    tasks = _tasks(monkeypatch, owner, project["id"])
    assert tasks["summary"] == {"OPEN": 1, "RESOLVED": 0}
    assert tasks["tasks"][0]["attempts"] == 4
    variants = _variants(monkeypatch, owner, project["id"], node_id="N002")
    assert sorted(v["attempt"] for v in variants["variants"]) == [1, 2, 3, 4]
    # The chain is linked parent -> child.
    by_key = {v["variant_key"]: v for v in variants["variants"]}
    chain = sorted(variants["variants"], key=lambda v: v["attempt"])
    for parent, child in zip(chain, chain[1:]):
        assert child["parent_variant_key"] == parent["variant_key"]
    # The 4th fail escalated and the 5th fail re-verdicted the same
    # attempt-4 variant — both counted, no 5th variant was rendered.
    assert by_key[chain[-1]["variant_key"]]["qc_failed"] == 2


def test_qc_validation_errors(client, fake_redis, monkeypatch):
    _, _, _, doc, owner = _setup_doc(client, fake_redis, monkeypatch)
    # Fail without findings: unauditable.
    err = _call_tool_err(monkeypatch, owner, "submit_prompt_qc",
                         {"document_id": doc["id"], "verdict": "fail",
                          "evidence_ref": EVIDENCE, "findings": []})
    assert "validation_error" in err
    # Any verdict without evidence: a claim, not a verdict.
    err = _call_tool_err(monkeypatch, owner, "submit_prompt_qc",
                         {"document_id": doc["id"], "verdict": "pass",
                          "evidence_ref": "   "})
    assert "validation_error" in err
    # Unknown verdict.
    err = _call_tool_err(monkeypatch, owner, "submit_prompt_qc",
                         {"document_id": doc["id"], "verdict": "maybe",
                          "evidence_ref": EVIDENCE})
    assert "validation_error" in err
    # max_retakes above the roadmap bound.
    err = _call_tool_err(monkeypatch, owner, "submit_prompt_qc",
                         {"document_id": doc["id"], "verdict": "fail",
                          "evidence_ref": EVIDENCE, "findings": [FINDING],
                          "max_retakes": 4})
    assert "validation_error" in err
    # Unknown variant key.
    _, project2, _, doc2, owner2 = _setup_doc(client, fake_redis, monkeypatch)
    err = _call_tool_err(monkeypatch, owner2, "get_prompt_variant",
                         {"project_id": project2["id"],
                          "variant_key": "no-such-key"})
    assert "not_found" in err


# --- generate_document with an exact prompt (provider seam) ------------------

class _PromptEchoAdapterTestOnly(BaseProviderAdapter):
    """Test-only provider: returns content built from the prompt it
    received, so the test can prove the provider got the exact
    rendered prompt text (not the engine's assembled prompt)."""

    def __init__(self):
        self.seen_prompts: list[str] = []
        self.calls = 0

    @property
    def provider_name(self) -> str:
        return "test-only-prompt-echo"

    @property
    def model_name(self) -> str:
        return "test-only-prompt-echo-model-1"

    def generate(self, prompt: str, *, parameters: dict | None = None) -> ProviderResponse:
        self.calls += 1
        self.seen_prompts.append(prompt)
        title = re.search(r"Document: (.+?) \(", prompt).group(1)
        doc_id = re.search(r"\((DOC-\d+)\)", prompt).group(1)
        sections = re.findall(
            r"REQUIRED SECTIONS \(in this order\):\n((?:- .+\n)+)", prompt)
        names = re.findall(r"^- (.+)$", sections[0], re.M) if sections else ["Overview"]
        body = "\n\n".join(
            f"## {s}\n\nTEMPLATE_DRAFT provider content for {title}." for s in names)
        content = (
            "---\n"
            f"document_id: {doc_id}\nproject_id: test-project\ntitle: {title}\nversion: 1\n"
            "status: DRAFT\nlanguage: en\nformat: markdown\ntemplate_id: test-template\n"
            "schema_version: 1\ncreated_at: 2026-01-01T00:00:00Z\nupdated_at: 2026-01-01T00:00:00Z\n"
            "source_refs: []\ndepends_on: []\nprovenance: mixed\ngeneration_mode: PROVIDER_DRAFT\n---\n\n"
            f"# {title}\n\n{body}\n"
        )
        return ProviderResponse(
            content=content, provider_name=self.provider_name,
            model_name=self.model_name, provider_request_id="test-req-prompt",
            usage={"prompt_tokens": 7, "completion_tokens": 3, "total_tokens": 10})


def test_generate_document_with_exact_prompt_attributes_use_to_variant(
        client, fake_redis, monkeypatch):
    adapter = _PromptEchoAdapterTestOnly()
    register_adapter("test-only-prompt-echo", adapter)
    _, project, _, doc, owner = _setup_doc(client, fake_redis, monkeypatch)
    rendered = _render(monkeypatch, owner, doc["id"])
    out = _call_tool(monkeypatch, owner, "generate_document",
                     {"document_id": doc["id"], "engine": "provider",
                      "provider_name": "test-only-prompt-echo",
                      "prompt_text": rendered["prompt_text"],
                      "prompt_variant_key": rendered["variant"]["variant_key"],
                      "run_async": False})
    assert out["revision"]["generation_engine"] == "PROVIDER"
    assert out["revision"]["provider_name"] == "test-only-prompt-echo"
    # The provider received the rendered text verbatim — not the
    # engine's assembled prompt.
    assert adapter.calls == 1
    assert adapter.seen_prompts == [rendered["prompt_text"]]
    # The revision provenance carries the variant key, and the
    # variant ledger counted the use + tokens (cost stays unpriced).
    variants = _variants(monkeypatch, owner, project["id"], node_id="N002")
    assert len(variants["variants"]) == 1
    variant = variants["variants"][0]
    assert variant["uses"] == 1
    assert variant["tokens_total"] == 10
    assert variant["cost_usd"] is None
    assert variant["cost_basis"] == "not_priced"


def test_qc_fail_regenerate_with_provider_engine_lowercase(
        client, fake_redis, monkeypatch):
    """Regression: submit_prompt_qc(engine="provider") used to fail
    with 'engine must be template or provider, got provider' —
    GenerationEngine values are uppercase (PROVIDER) while the MCP
    tool passes the lowercase name."""
    adapter = _PromptEchoAdapterTestOnly()
    register_adapter("test-only-prompt-echo", adapter)
    _, _, _, doc, owner = _setup_doc(client, fake_redis, monkeypatch)
    rendered = _render(monkeypatch, owner, doc["id"])
    _call_tool(monkeypatch, owner, "generate_document",
               {"document_id": doc["id"], "engine": "provider",
                "provider_name": "test-only-prompt-echo",
                "prompt_text": rendered["prompt_text"],
                "prompt_variant_key": rendered["variant"]["variant_key"],
                "run_async": False})
    out = _qc(monkeypatch, owner, doc["id"], "fail",
              evidence_ref=EVIDENCE, findings=[FINDING],
              regenerate=True, engine="provider")
    assert out["outcome"] == "REGENERATED"
    assert out["new_revision_version"] == 3
    assert adapter.calls == 2
    assert "QC FEEDBACK" in adapter.seen_prompts[-1]


def test_generate_document_prompt_seam_rejects_mismatches(
        client, fake_redis, monkeypatch):
    # The adapter must be registered so the prompt guard (not the
    # provider resolution) is what rejects the call.
    register_adapter("test-only-prompt-echo", _PromptEchoAdapterTestOnly())
    _, project, _, doc, owner = _setup_doc(client, fake_redis, monkeypatch)
    rendered = _render(monkeypatch, owner, doc["id"])
    key = rendered["variant"]["variant_key"]
    text = rendered["prompt_text"]
    # Text without its key is ad-hoc by design: it runs, the sha is
    # recorded in provenance, but no variant is attributed (the
    # ledger only counts generations that name their variant).
    out = _call_tool(monkeypatch, owner, "generate_document",
                     {"document_id": doc["id"], "engine": "provider",
                      "provider_name": "test-only-prompt-echo",
                      "prompt_text": text, "run_async": False})
    assert out["revision"]["generation_engine"] == "PROVIDER"
    assert out["revision"]["provenance"]["prompt_variant_key"] is None
    assert (out["revision"]["provenance"]["prompt_sha256"]
            == prompt_render.prompt_sha256(text))
    variants = _variants(monkeypatch, owner, project["id"], node_id="N002")
    assert variants["variants"][0]["uses"] == 0
    # Key without text.
    err = _call_tool_err(monkeypatch, owner, "generate_document",
                         {"document_id": doc["id"], "engine": "provider",
                          "provider_name": "test-only-prompt-echo",
                          "prompt_variant_key": key, "run_async": False})
    assert "validation_error" in err
    # A prompt with the template engine: the template engine does
    # not consume prompts.
    err = _call_tool_err(monkeypatch, owner, "generate_document",
                         {"document_id": doc["id"], "engine": "template",
                          "prompt_text": text, "prompt_variant_key": key,
                          "run_async": False})
    assert "validation_error" in err


class _ClauseDroppingAdapterTestOnly(_PromptEchoAdapterTestOnly):
    """Test-only provider that returns content WITHOUT the required
    clause: the GEN-REQUIRED-TEXT gate must block the revision."""

    @property
    def provider_name(self) -> str:
        return "test-only-clause-dropper"

    def generate(self, prompt: str, *, parameters: dict | None = None) -> ProviderResponse:
        response = super().generate(prompt, parameters=parameters)
        return ProviderResponse(
            content=response.content.replace("TEMPLATE_DRAFT", "paraphrased"),
            provider_name=self.provider_name,
            model_name=self.model_name,
            provider_request_id=response.provider_request_id,
            usage=response.usage)


def test_generate_document_gen_gate_blocks_provider_content_missing_clause(
        client, fake_redis, monkeypatch):
    adapter = _ClauseDroppingAdapterTestOnly()
    register_adapter("test-only-clause-dropper", adapter)
    _, project, _, doc, owner = _setup_doc(client, fake_redis, monkeypatch)
    rendered = _render(monkeypatch, owner, doc["id"])
    err = _call_tool_err(monkeypatch, owner, "generate_document",
                         {"document_id": doc["id"], "engine": "provider",
                          "provider_name": "test-only-clause-dropper",
                          "prompt_text": rendered["prompt_text"],
                          "prompt_variant_key": rendered["variant"]["variant_key"],
                          "run_async": False})
    assert "GEN-REQUIRED-TEXT" in err
    # No new revision was created — the document still sits at its
    # template v1 — but the provider call happened and its tokens
    # were spent, so the variant still records the use (a rejected
    # generation is still a spent generation).
    got = _call_tool(monkeypatch, owner, "get_document",
                     {"document_id": doc["id"]})
    assert got["document"]["current_revision"]["version"] == 1
    variants = _variants(monkeypatch, owner, project["id"], node_id="N002")
    assert variants["variants"][0]["uses"] == 1
    assert variants["variants"][0]["tokens_total"] == 10
