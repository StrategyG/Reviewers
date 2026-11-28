"""Provider-backed semantic review tests (roadmap Item 1, layer E).

The provider is a test-only stub adapter (never app code) registered
under a ``test-only:``-prefixed name, with ``settings.ai_provider``
monkeypatched to it for the test. No live provider call, but the
tests DO run against the test database through the real API, like
``tests/test_phase4_validation.py``.
"""

from __future__ import annotations

import json

import pytest

from app.core.config import settings
from app.domain.errors import ProviderTimeoutError
from app.infra.providers.base import BaseProviderAdapter, ProviderResponse
from app.infra.providers.registry import register_adapter
from tests.test_phase3_generation import _create_doc, _generate, _setup_approved
from tests.test_phase4_validation import _validate


class SemanticStubAdapterTestOnly(BaseProviderAdapter):
    """TEST-ONLY stub adapter for provider semantic review. Returns a
    canned response (or raises a canned error). Registered under the
    test-only name ``test-only-semantic``."""

    def __init__(self, content: str | None = None, error: Exception | None = None):
        self._content = content
        self._error = error
        self.calls: list[dict] = []

    @property
    def provider_name(self) -> str:
        return "test-only-semantic"

    @property
    def model_name(self) -> str:
        return "test-only-semantic-model-1"

    def generate(self, prompt: str, *, parameters: dict | None = None) -> ProviderResponse:
        self.calls.append({"prompt": prompt, "parameters": parameters})
        if self._error is not None:
            raise self._error
        return ProviderResponse(
            content=self._content or "", provider_name=self.provider_name,
            model_name=self.model_name, provider_request_id="test-semantic-req-1",
        )


def _setup_doc_with_revision(client):
    headers, project, plan = _setup_approved(client)
    doc = _create_doc(client, headers, plan, "N002")
    gen = _generate(client, headers, doc["id"])
    assert gen.status_code == 201, gen.text
    return headers, project, doc


def _register_semantic_stub(monkeypatch, adapter):
    register_adapter("test-only-semantic", adapter)
    monkeypatch.setattr(settings, "ai_provider", "test-only-semantic")
    return adapter


def _runs(client, headers, doc_id):
    return client.get(f"/api/v1/documents/{doc_id}/validations", headers=headers).json()


def _validate_provider_raw(client, headers, doc_id):
    return client.post(f"/api/v1/documents/{doc_id}/validate",
                       json={"semantic_mode": "provider"}, headers=headers)


_VALID_FINDINGS = {
    "findings": [
        {"rule_id": "E-PROVIDER-UNCLEAR", "severity": "MODERATE",
         "message": "The Findings section states a result without saying how it was measured.",
         "section": "Findings", "evidence": "The widget returns the current state."},
        {"rule_id": "E-PROVIDER-MISSING", "severity": "MINOR",
         "message": "The document promises a rate-limit detail that never appears."},
    ]
}


def test_provider_semantic_review_records_advisory_findings(client, monkeypatch):
    adapter = _register_semantic_stub(
        monkeypatch, SemanticStubAdapterTestOnly(content=json.dumps(_VALID_FINDINGS)))
    headers, _project, doc = _setup_doc_with_revision(client)
    run = _validate(client, headers, doc["id"], {"semantic_mode": "provider"})
    assert run["semantic_mode"] == "provider"
    # The review asked for JSON output.
    assert adapter.calls, "provider adapter was never called"
    assert adapter.calls[0]["parameters"] == {"response_mime_type": "application/json"}
    provider_findings = [f for f in run["findings"]
                         if f["layer"] == "E" and f["rule_id"].startswith("E-PROVIDER-")]
    assert len(provider_findings) == 2
    by_rule = {f["rule_id"]: f for f in provider_findings}
    unclear = by_rule["E-PROVIDER-UNCLEAR"]
    assert unclear["severity"] == "MODERATE"
    assert unclear["section"] == "Findings"
    assert unclear["evidence"].get("provider_evidence") == "The widget returns the current state."
    assert by_rule["E-PROVIDER-MISSING"]["severity"] == "MINOR"
    for f in provider_findings:
        # Advisory findings are labelled and NEVER a deterministic PASS.
        assert f["advisory"] is True
        assert f["status"] == "NOT_VERIFIED"
        assert f["status"] != "PASS"
        assert f["ruleset_version"] == "semantic-advisory-1.0"
        assert f["evidence"].get("advisory") is True
    # Run evidence + limitations name the real provider/model, honestly.
    assert run["evidence"]["provider_name"] == "test-only-semantic"
    assert run["evidence"]["model_name"] == "test-only-semantic-model-1"
    assert any("test-only-semantic" in lim for lim in run["limitations"])
    assert any("advisory" in lim.lower() for lim in run["limitations"])


def test_provider_semantic_review_unparseable_response_raises_no_run(client, monkeypatch):
    _register_semantic_stub(
        monkeypatch, SemanticStubAdapterTestOnly(content="this is not json at all {{{"))
    headers, _project, doc = _setup_doc_with_revision(client)
    resp = _validate_provider_raw(client, headers, doc["id"])
    assert resp.status_code == 503, resp.text
    assert resp.json()["error"]["code"] == "provider_error"
    # No run was persisted and no fake findings were created.
    assert _runs(client, headers, doc["id"]) == []


def test_provider_semantic_review_drops_invalid_findings(client, monkeypatch):
    _register_semantic_stub(monkeypatch, SemanticStubAdapterTestOnly(content=json.dumps({
        "findings": [
            {"rule_id": "E-PROVIDER-NO-MESSAGE", "severity": "MAJOR"},  # no message: dropped
            {"severity": "MINOR", "message": ""},  # empty message: dropped
            {"rule_id": "E-PROVIDER-VALID", "severity": "BOGUS",
             "message": "A real problem with an unknown severity label."},
        ],
    })))
    headers, _project, doc = _setup_doc_with_revision(client)
    run = _validate(client, headers, doc["id"], {"semantic_mode": "provider"})
    provider_findings = [f for f in run["findings"]
                         if f["layer"] == "E" and f["rule_id"].startswith("E-PROVIDER-")]
    assert [f["rule_id"] for f in provider_findings] == ["E-PROVIDER-VALID"]
    assert provider_findings[0]["status"] == "NOT_VERIFIED"
    assert provider_findings[0]["advisory"] is True


def test_provider_semantic_review_empty_findings_is_ok(client, monkeypatch):
    _register_semantic_stub(
        monkeypatch, SemanticStubAdapterTestOnly(content=json.dumps({"findings": []})))
    headers, _project, doc = _setup_doc_with_revision(client)
    run = _validate(client, headers, doc["id"], {"semantic_mode": "provider"})
    provider_findings = [f for f in run["findings"]
                         if f["layer"] == "E" and f["rule_id"].startswith("E-PROVIDER-")]
    assert provider_findings == []
    assert run["evidence"]["provider_name"] == "test-only-semantic"


def test_provider_semantic_review_provider_error_raises_no_run(client, monkeypatch):
    _register_semantic_stub(
        monkeypatch,
        SemanticStubAdapterTestOnly(error=ProviderTimeoutError("simulated provider timeout")))
    headers, _project, doc = _setup_doc_with_revision(client)
    resp = _validate_provider_raw(client, headers, doc["id"])
    assert resp.status_code == 503, resp.text
    assert resp.json()["error"]["code"] == "provider_timeout"
    assert _runs(client, headers, doc["id"]) == []


def test_provider_semantic_review_without_provider_raises(client, monkeypatch):
    monkeypatch.setattr(settings, "ai_provider", None)
    headers, _project, doc = _setup_doc_with_revision(client)
    resp = _validate_provider_raw(client, headers, doc["id"])
    assert resp.status_code == 503, resp.text
    assert resp.json()["error"]["code"] == "provider_not_configured"
    assert _runs(client, headers, doc["id"]) == []
