"""Generic OpenAI-compatible provider adapter + registry tests
(Fase 1 / G-1: universal provider).

Adapter/registry tests are pure unit tests: the adapter is exercised
through ``httpx.MockTransport`` — no network, no live API call, no
database. Mirrors ``tests/test_provider_gemini.py``.
"""

from __future__ import annotations

import json

import httpx
import pytest

from app.core.config import settings
from app.domain.errors import ProviderError, ProviderNotConfiguredError, ProviderTimeoutError
from app.infra.providers.openai_compatible import API_BASE_URL, OpenAICompatibleAdapter
from app.infra.providers.registry import is_provider_configured, resolve_adapter

_STUB_KEY = "stub-key-for-tests-only"
_STUB_MODEL = "stub-model"
_STUB_BASE_URL = "https://api.example.test/v1"

_SUCCESS_PAYLOAD = {
    "id": "chatcmpl-abc-123",
    "object": "chat.completion",
    "created": 1700000000,
    "model": _STUB_MODEL,
    "choices": [
        {
            "index": 0,
            "message": {"role": "assistant", "content": "Hello from the stub."},
            "finish_reason": "stop",
        }
    ],
    "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
}


def _transport(handler):
    return httpx.MockTransport(handler)


def _adapter(handler, **kwargs):
    kwargs.setdefault("api_key", _STUB_KEY)
    kwargs.setdefault("model", _STUB_MODEL)
    kwargs.setdefault("base_url", _STUB_BASE_URL)
    return OpenAICompatibleAdapter(client=httpx.Client(transport=_transport(handler)), **kwargs)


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
    assert resp.content == "Hello from the stub."
    assert resp.provider_name == "openai_compatible"
    assert resp.model_name == _STUB_MODEL
    assert resp.provider_request_id == "chatcmpl-abc-123"
    assert resp.finish_reason == "stop"
    assert resp.usage == {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}
    # Endpoint + auth contract: POST {base}/chat/completions, key ONLY
    # as the Authorization Bearer header, never in the URL.
    assert seen["url"] == f"{_STUB_BASE_URL}/chat/completions"
    assert seen["headers"]["authorization"] == f"Bearer {_STUB_KEY}"
    assert "stub-key-for-tests-only" not in seen["url"]
    assert seen["body"]["model"] == _STUB_MODEL
    assert seen["body"]["messages"] == [{"role": "user", "content": "Say hello."}]


def test_adapter_generation_parameters_mapped():
    handler, seen = _ok_handler()
    adapter = _adapter(handler)
    adapter.generate(
        "Say hello.",
        parameters={
            "temperature": 0.2,
            "top_p": 0.9,
            "max_tokens": 128,
            "response_format": {"type": "json_object"},
        },
    )
    assert seen["body"]["temperature"] == 0.2
    assert seen["body"]["top_p"] == 0.9
    assert seen["body"]["max_tokens"] == 128
    assert seen["body"]["response_format"] == {"type": "json_object"}


def test_adapter_default_base_url_and_trailing_slash(monkeypatch):
    # Default base URL is the real OpenAI endpoint; a trailing slash
    # on a custom base URL is stripped, never doubled.
    handler, seen = _ok_handler()
    adapter = _adapter(handler, base_url="http://localhost:11434/v1/")
    adapter.generate("Hi.")
    assert seen["url"] == "http://localhost:11434/v1/chat/completions"
    assert API_BASE_URL == "https://api.openai.com/v1"


def test_adapter_model_from_settings(monkeypatch):
    monkeypatch.setattr(settings, "ai_model", "settings-model")
    handler, _ = _ok_handler()
    adapter = OpenAICompatibleAdapter(
        api_key=_STUB_KEY,
        base_url=_STUB_BASE_URL,
        client=httpx.Client(transport=_transport(handler)),
    )
    assert adapter.model_name == "settings-model"


def test_adapter_capabilities_report_honestly():
    handler, _ = _ok_handler()
    adapter = _adapter(handler)
    caps = adapter.capabilities
    assert caps.text_generation is True
    # response_format passthrough is implemented (see module docstring).
    assert caps.structured_output is True
    assert caps.streaming is False
    # Token limits are model-dependent and unknown to this generic adapter.
    assert caps.max_context_tokens is None
    assert caps.max_output_tokens is None
    assert adapter.timeout_seconds == 120.0
    assert adapter.max_retries == 2


# --- Adapter: failure paths ------------------------------------------------


def test_adapter_empty_choices_is_non_transient():
    handler, _ = _ok_handler(payload={"id": "x", "choices": [], "usage": {}})
    adapter = _adapter(handler)
    with pytest.raises(ProviderError) as excinfo:
        adapter.generate("Hi.")
    assert excinfo.value.transient is False


def test_adapter_empty_content_is_non_transient():
    payload = {
        "id": "x",
        "choices": [
            {
                "message": {"role": "assistant", "content": "   "},
                "finish_reason": "length",
            }
        ],
        "usage": {},
    }
    handler, _ = _ok_handler(payload=payload)
    adapter = _adapter(handler)
    with pytest.raises(ProviderError) as excinfo:
        adapter.generate("Hi.")
    assert excinfo.value.transient is False
    assert "length" in str(excinfo.value)


@pytest.mark.parametrize("status", [401, 400, 403, 404])
def test_adapter_4xx_is_non_transient(status):
    handler, _ = _ok_handler(payload={"error": {"message": "bad request"}}, status=status)
    adapter = _adapter(handler)
    with pytest.raises(ProviderError) as excinfo:
        adapter.generate("Hi.")
    assert excinfo.value.transient is False


@pytest.mark.parametrize("status", [429, 500, 502, 503])
def test_adapter_429_and_5xx_are_transient(status):
    handler, _ = _ok_handler(payload={"error": {"message": "try later"}}, status=status)
    adapter = _adapter(handler)
    with pytest.raises(ProviderError) as excinfo:
        adapter.generate("Hi.")
    assert excinfo.value.transient is True


def test_adapter_timeout_raises_provider_timeout():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.TimeoutException("timed out", request=request)

    adapter = _adapter(handler)
    with pytest.raises(ProviderTimeoutError):
        adapter.generate("Hi.")


def test_adapter_without_key_raises_not_configured(monkeypatch):
    monkeypatch.setattr(settings, "openai_compat_api_key", None)
    with pytest.raises(ProviderNotConfiguredError):
        OpenAICompatibleAdapter(model=_STUB_MODEL, base_url=_STUB_BASE_URL)
    with pytest.raises(ProviderNotConfiguredError):
        OpenAICompatibleAdapter(api_key="", model=_STUB_MODEL, base_url=_STUB_BASE_URL)


def test_adapter_without_model_raises_provider_error(monkeypatch):
    # No universal default model: direct construction without one is a
    # (non-transient) configuration error, not a silent default.
    monkeypatch.setattr(settings, "ai_model", None)
    with pytest.raises(ProviderError) as excinfo:
        OpenAICompatibleAdapter(api_key=_STUB_KEY, base_url=_STUB_BASE_URL)
    assert excinfo.value.transient is False
    assert "AI_MODEL" in str(excinfo.value)


# --- Registry: lazy openai_compatible --------------------------------------


def _set_compat_settings(monkeypatch, *, key=_STUB_KEY, model=_STUB_MODEL, base_url=_STUB_BASE_URL):
    monkeypatch.setattr(settings, "ai_provider", "openai_compatible")
    monkeypatch.setattr(settings, "openai_compat_api_key", key)
    monkeypatch.setattr(settings, "ai_model", model)
    monkeypatch.setattr(settings, "openai_compat_base_url", base_url)


def test_registry_resolve_openai_compatible_builds_adapter(monkeypatch):
    _set_compat_settings(monkeypatch)
    adapter = resolve_adapter("openai_compatible")
    assert adapter.provider_name == "openai_compatible"
    assert adapter.model_name == _STUB_MODEL
    assert is_provider_configured("openai_compatible") is True
    assert is_provider_configured() is True


def test_registry_resolve_openai_compatible_without_key_raises(monkeypatch):
    _set_compat_settings(monkeypatch, key=None)
    with pytest.raises(ProviderNotConfiguredError) as excinfo:
        resolve_adapter("openai_compatible")
    assert "OPENAI_COMPAT_API_KEY" in str(excinfo.value)
    assert is_provider_configured("openai_compatible") is False
    assert is_provider_configured() is False


def test_registry_resolve_openai_compatible_without_model_raises(monkeypatch):
    _set_compat_settings(monkeypatch, model=None)
    with pytest.raises(ProviderNotConfiguredError) as excinfo:
        resolve_adapter("openai_compatible")
    assert "AI_MODEL" in str(excinfo.value)
    assert is_provider_configured("openai_compatible") is False


def test_registry_resolve_openai_compatible_without_base_url_raises(monkeypatch):
    _set_compat_settings(monkeypatch, base_url="   ")
    with pytest.raises(ProviderNotConfiguredError) as excinfo:
        resolve_adapter("openai_compatible")
    assert "OPENAI_COMPAT_BASE_URL" in str(excinfo.value)
    assert is_provider_configured("openai_compatible") is False
