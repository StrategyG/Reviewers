"""Gemini provider adapter + registry tests (roadmap Item 1).

Adapter/registry tests are pure unit tests: the adapter is exercised
through ``httpx.MockTransport`` — no network, no live API call, no
database. The two end-to-end tests at the bottom use the existing
``TestOnlyMockProviderAdapter`` pattern (tests only, never app code)
and the API client, like ``tests/test_phase3_generation.py``.
"""

from __future__ import annotations

import json

import httpx
import pytest

from app.core.config import settings
from app.domain.errors import ProviderError, ProviderNotConfiguredError, ProviderTimeoutError
from app.infra.providers.gemini import DEFAULT_MODEL, GeminiAdapter
from app.infra.providers.registry import is_provider_configured, register_adapter, resolve_adapter
from tests.test_phase3_generation import (
    MockProviderAdapterTestOnly,
    _create_doc,
    _generate,
    _setup_approved,
)

_STUB_KEY = "stub-key-for-tests-only"

_SUCCESS_PAYLOAD = {
    "candidates": [{
        "content": {"parts": [{"text": "Hello from Gemini."}], "role": "model"},
        "finishReason": "STOP",
        "index": 0,
    }],
    "usageMetadata": {"promptTokenCount": 12, "candidatesTokenCount": 7, "totalTokenCount": 19},
    "responseId": "resp-abc-123",
    "modelVersion": "gemini-3.6-flash",
}


def _transport(handler):
    return httpx.MockTransport(handler)


def _adapter(handler, **kwargs):
    kwargs.setdefault("api_key", _STUB_KEY)
    return GeminiAdapter(client=httpx.Client(transport=_transport(handler)), **kwargs)


def _ok_handler(payload=None, status=200):
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["headers"] = dict(request.headers)
        seen["body"] = json.loads(request.content)
        return httpx.Response(status, json=payload if payload is not None else _SUCCESS_PAYLOAD)

    return handler, seen


# --- Adapter: success path -------------------------------------------------


def test_adapter_success_returns_normalized_response():
    handler, seen = _ok_handler()
    adapter = _adapter(handler)
    resp = adapter.generate("Say hello.")
    assert resp.content == "Hello from Gemini."
    assert resp.provider_name == "gemini"
    assert resp.model_name == DEFAULT_MODEL
    assert resp.provider_request_id == "resp-abc-123"
    assert resp.finish_reason == "STOP"
    assert resp.usage == {"prompt_tokens": 12, "completion_tokens": 7, "total_tokens": 19}
    # Endpoint + auth contract: v1beta generateContent, key ONLY as
    # the x-goog-api-key header, never in the URL.
    assert seen["url"] == (
        "https://generativelanguage.googleapis.com/v1beta/models/"
        f"{DEFAULT_MODEL}:generateContent"
    )
    assert "key=" not in seen["url"]
    assert seen["headers"]["x-goog-api-key"] == _STUB_KEY
    assert seen["body"]["contents"] == [
        {"role": "user", "parts": [{"text": "Say hello."}]}
    ]
    assert "generationConfig" not in seen["body"]


def test_adapter_json_mode_sets_response_mime_type():
    handler, seen = _ok_handler()
    adapter = _adapter(handler)
    adapter.generate("Return JSON.", parameters={"response_mime_type": "application/json"})
    assert seen["body"]["generationConfig"] == {"responseMimeType": "application/json"}


def test_adapter_generation_parameters_mapped():
    handler, seen = _ok_handler()
    adapter = _adapter(handler)
    adapter.generate("Hi.", parameters={"temperature": 0.2, "max_output_tokens": 512})
    assert seen["body"]["generationConfig"] == {"temperature": 0.2, "maxOutputTokens": 512}


def test_adapter_custom_model_from_settings(monkeypatch):
    monkeypatch.setattr(settings, "ai_model", "gemini-3.8-flash")
    handler, seen = _ok_handler()
    adapter = _adapter(handler, api_key=_STUB_KEY)
    assert adapter.model_name == "gemini-3.8-flash"
    adapter.generate("Hi.")
    assert "gemini-3.8-flash:generateContent" in seen["url"]


def test_adapter_blocked_prompt_is_non_transient():
    payload = {"promptFeedback": {"blockReason": "SAFETY"}, "candidates": []}
    handler, _seen = _ok_handler(payload=payload)
    adapter = _adapter(handler)
    with pytest.raises(ProviderError) as excinfo:
        adapter.generate("Hi.")
    assert excinfo.value.transient is False


def test_adapter_empty_candidates_is_non_transient():
    handler, _seen = _ok_handler(payload={})
    adapter = _adapter(handler)
    with pytest.raises(ProviderError) as excinfo:
        adapter.generate("Hi.")
    assert excinfo.value.transient is False


# --- Adapter: error mapping ------------------------------------------------


def test_adapter_401_is_non_transient():
    handler, _seen = _ok_handler(status=401, payload={"error": {"message": "bad key"}})
    adapter = _adapter(handler)
    with pytest.raises(ProviderError) as excinfo:
        adapter.generate("Hi.")
    assert excinfo.value.transient is False


@pytest.mark.parametrize("status", [429, 500, 503])
def test_adapter_429_and_5xx_are_transient(status):
    handler, _seen = _ok_handler(status=status, payload={"error": {"message": "try again"}})
    adapter = _adapter(handler)
    with pytest.raises(ProviderError) as excinfo:
        adapter.generate("Hi.")
    assert excinfo.value.transient is True


def test_adapter_timeout_raises_provider_timeout():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("read timed out", request=request)

    adapter = _adapter(handler, timeout_seconds=5.0)
    with pytest.raises(ProviderTimeoutError) as excinfo:
        adapter.generate("Hi.")
    assert excinfo.value.transient is True


def test_adapter_without_key_raises_not_configured(monkeypatch):
    monkeypatch.setattr(settings, "gemini_api_key", None)
    with pytest.raises(ProviderNotConfiguredError):
        GeminiAdapter()
    with pytest.raises(ProviderNotConfiguredError):
        GeminiAdapter(api_key="")


# --- Registry: lazy gemini -------------------------------------------------


def test_registry_resolve_gemini_without_key_raises(monkeypatch):
    monkeypatch.setattr(settings, "ai_provider", "gemini")
    monkeypatch.setattr(settings, "gemini_api_key", None)
    with pytest.raises(ProviderNotConfiguredError) as excinfo:
        resolve_adapter("gemini")
    assert "GEMINI_API_KEY" in str(excinfo.value)
    assert is_provider_configured("gemini") is False
    assert is_provider_configured() is False


def test_registry_resolve_gemini_with_key_builds_adapter(monkeypatch):
    monkeypatch.setattr(settings, "ai_provider", "gemini")
    monkeypatch.setattr(settings, "gemini_api_key", _STUB_KEY)
    monkeypatch.setattr(settings, "ai_model", None)
    adapter = resolve_adapter("gemini")
    assert adapter.provider_name == "gemini"
    assert adapter.model_name == DEFAULT_MODEL
    assert is_provider_configured("gemini") is True
    assert is_provider_configured() is True


def test_registry_resolve_none_without_provider_returns_null(monkeypatch):
    monkeypatch.setattr(settings, "ai_provider", None)
    adapter = resolve_adapter(None)
    assert adapter.provider_name == "none"
    assert is_provider_configured() is False


def test_registry_unknown_provider_raises(monkeypatch):
    monkeypatch.setattr(settings, "ai_provider", None)
    with pytest.raises(ProviderNotConfiguredError):
        resolve_adapter("no-such-provider")


# --- Generation end-to-end (provider engine) -------------------------------
# Uses the existing test-only mock adapter pattern; no live provider.


def test_provider_engine_success_creates_provider_draft_revision(client):
    adapter = MockProviderAdapterTestOnly(fail_times=0)
    register_adapter("test-only-mock", adapter)
    headers, project, plan = _setup_approved(client)
    doc = _create_doc(client, headers, plan, "N002")
    resp = _generate(client, headers, doc["id"],
                     {"engine": "PROVIDER", "provider_name": "test-only-mock"})
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["job"]["status"] == "SUCCEEDED"
    revision = body["revision"]
    assert revision["generation_engine"] == "PROVIDER"
    assert "PROVIDER_DRAFT" in revision["content"]
    # Provenance records the real provider/model/request id.
    assert revision["provider_name"] == "test-only-mock"
    assert revision["provider_model"] == "test-only-mock-model-1"
    assert revision["provider_request_id"] == "test-req-1"


def test_provider_engine_without_provider_regression(client, monkeypatch):
    """No provider configured -> 503 provider_not_configured and NO
    revision (regression guard for the Fase 3 behaviour)."""
    monkeypatch.setattr(settings, "ai_provider", None)
    headers, project, plan = _setup_approved(client)
    doc = _create_doc(client, headers, plan, "N002")
    resp = _generate(client, headers, doc["id"], {"engine": "PROVIDER"})
    assert resp.status_code == 503, resp.text
    assert resp.json()["error"]["code"] == "provider_not_configured"
    assert client.get(f"/api/v1/documents/{doc['id']}/revisions", headers=headers).json() == []
