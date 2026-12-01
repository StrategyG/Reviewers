"""Google Gemini provider adapter (REST ``generateContent``).

First real provider adapter (roadmap Item 1). Talks to the Gemini
Developer API over plain HTTPS with ``httpx`` — no provider SDK is
bundled, per the adapter contract in ``base.py``.

Endpoint (verified against the official API reference, 29 Nov 2026):
``POST https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent``
with the API key sent ONLY as the ``x-goog-api-key`` header — never
as a URL query parameter, never logged. Default model
``gemini-3.6-flash`` is the stable (GA) Flash model listed on the
official models page as the recommended replacement for
``gemini-3-flash-preview``; override with ``AI_MODEL``.

Error mapping (contract: transient errors are retryable, bounded):
- timeout / network failure -> ``ProviderTimeoutError`` / transient
  ``ProviderError`` (the generation service retries these, bounded);
- HTTP 429 / 5xx -> transient ``ProviderError``;
- HTTP 400 / 401 / 403 / other 4xx -> non-transient ``ProviderError``
  (never retried);
- a 200 response with no usable text, or a blocked prompt, ->
  non-transient ``ProviderError`` (nothing to retry).

The adapter never retries internally: the generation service owns the
bounded retry (``max_retries`` is reported for it). No live call is
made at construction or import time.
"""

from __future__ import annotations

import httpx

from app.core.config import settings
from app.domain.errors import (
    ProviderError,
    ProviderNotConfiguredError,
    ProviderTimeoutError,
)
from app.infra.providers.base import (
    BaseProviderAdapter,
    ProviderCapabilities,
    ProviderResponse,
    parse_retry_after,
)

# Stable (GA) Flash model, recommended replacement for
# gemini-3-flash-preview — official models page
# (https://aistudio.google.com/docs/models). Overridable via AI_MODEL.
DEFAULT_MODEL = "gemini-3.6-flash"

API_BASE_URL = "https://generativelanguage.googleapis.com"
API_VERSION = "v1beta"

# generateContent generationConfig keys accepted through ``parameters``.
_PARAMETER_TO_CONFIG = {
    "temperature": "temperature",
    "top_p": "topP",
    "top_k": "topK",
    "max_output_tokens": "maxOutputTokens",
    "response_mime_type": "responseMimeType",
}


class GeminiAdapter(BaseProviderAdapter):
    """``BaseProviderAdapter`` over the Gemini REST API."""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        model: str | None = None,
        client: httpx.Client | None = None,
        base_url: str = API_BASE_URL,
        timeout_seconds: float = 120.0,
        max_retries: int = 2,
    ):
        """``api_key`` defaults to ``settings.gemini_api_key``
        (``GEMINI_API_KEY`` else ``GOOGLE_API_KEY``); ``model``
        defaults to ``settings.ai_model`` else ``DEFAULT_MODEL``.
        ``client`` is an optional injected ``httpx.Client`` (tests use
        ``httpx.MockTransport``); when omitted a client is created per
        call. Raises ``ProviderNotConfiguredError`` when no key is
        available — never falls back to mock content."""
        key = api_key if api_key is not None else settings.gemini_api_key
        if not key:
            raise ProviderNotConfiguredError(
                "AI_PROVIDER is 'gemini' but no Gemini API key is configured; "
                "set GEMINI_API_KEY (or GOOGLE_API_KEY) in the environment"
            )
        self._api_key = key
        self._model = model or settings.ai_model or DEFAULT_MODEL
        if not self._model.strip():
            raise ProviderError("Gemini model name must not be empty", transient=False)
        self._client = client
        self._base_url = base_url.rstrip("/")
        self._timeout_seconds = float(timeout_seconds)
        self._max_retries = int(max_retries)

    @property
    def provider_name(self) -> str:
        return "gemini"

    @property
    def model_name(self) -> str:
        return self._model

    @property
    def capabilities(self) -> ProviderCapabilities:
        # Limits describe the default model (gemini-3.6-flash: 1M input
        # / 64K output tokens). Structured output is supported via
        # generationConfig.responseMimeType = "application/json".
        return ProviderCapabilities(
            text_generation=True,
            structured_output=True,
            streaming=False,
            max_context_tokens=1_048_576,
            max_output_tokens=65_536,
        )

    @property
    def timeout_seconds(self) -> float:
        return self._timeout_seconds

    @property
    def max_retries(self) -> int:
        return self._max_retries

    # -- request/response -------------------------------------------------

    def _request_body(self, prompt: str, parameters: dict | None) -> dict:
        body: dict = {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        }
        config: dict = {}
        params = parameters or {}
        if isinstance(params.get("generation_config"), dict):
            config.update(params["generation_config"])
        for key, config_key in _PARAMETER_TO_CONFIG.items():
            if params.get(key) is not None:
                config[config_key] = params[key]
        if config:
            body["generationConfig"] = config
        return body

    def _parse_response(self, data: dict) -> ProviderResponse:
        candidates = data.get("candidates") or []
        if not candidates:
            block_reason = (data.get("promptFeedback") or {}).get("blockReason")
            raise ProviderError(
                "Gemini returned no candidates"
                + (f" (prompt blocked: {block_reason})" if block_reason else ""),
                transient=False,
            )
        candidate = candidates[0]
        parts = (candidate.get("content") or {}).get("parts") or []
        text = "".join(
            p.get("text", "") for p in parts if isinstance(p, dict) and "text" in p
        )
        if not text:
            raise ProviderError(
                "Gemini returned a candidate with no text content "
                f"(finishReason={candidate.get('finishReason')})",
                transient=False,
            )
        usage_meta = data.get("usageMetadata") or {}
        usage: dict = {}
        if usage_meta.get("promptTokenCount") is not None:
            usage["prompt_tokens"] = usage_meta["promptTokenCount"]
        if usage_meta.get("candidatesTokenCount") is not None:
            usage["completion_tokens"] = usage_meta["candidatesTokenCount"]
        if usage_meta.get("totalTokenCount") is not None:
            usage["total_tokens"] = usage_meta["totalTokenCount"]
        return ProviderResponse(
            content=text,
            provider_name=self.provider_name,
            model_name=self.model_name,
            provider_request_id=data.get("responseId"),
            usage=usage,
            finish_reason=candidate.get("finishReason"),
        )

    def generate(self, prompt: str, *, parameters: dict | None = None) -> ProviderResponse:
        url = f"{self._base_url}/{API_VERSION}/models/{self._model}:generateContent"
        headers = {"x-goog-api-key": self._api_key, "Content-Type": "application/json"}
        body = self._request_body(prompt, parameters)
        try:
            if self._client is not None:
                response = self._client.post(url, json=body, headers=headers)
            else:
                # trust_env=False: the adapter talks to one fixed endpoint
                # and must never route through environment proxies; plain
                # httpx.Client() also crashes when no_proxy contains
                # bracketed IPv6 entries (e.g. [::1]) — httpx parses them
                # as host:port. (Found by the live smoke test, 29 Nov 2026.)
                with httpx.Client(timeout=self._timeout_seconds, trust_env=False) as client:
                    response = client.post(url, json=body, headers=headers)
        except httpx.TimeoutException as exc:
            raise ProviderTimeoutError(
                f"Gemini request timed out after {self._timeout_seconds:g}s"
            ) from exc
        except httpx.RequestError as exc:
            raise ProviderError(
                f"Gemini request failed: {exc}", transient=True
            ) from exc
        if response.status_code == 429 or response.status_code >= 500:
            # Fase 4 (R1.7): a provider 429 is a 429 (not a 503), and
            # the provider's Retry-After — when sent — rides on the
            # error so the retry loop honours it instead of guessing.
            raise ProviderError(
                f"Gemini API returned HTTP {response.status_code} "
                f"(transient; retryable): {response.text[:300]}",
                status_code=429 if response.status_code == 429 else 503,
                transient=True,
                retry_after_seconds=parse_retry_after(response.headers),
            )
        if response.status_code >= 400:
            raise ProviderError(
                f"Gemini API returned HTTP {response.status_code}: {response.text[:300]}",
                status_code=503, transient=False,
            )
        try:
            data = response.json()
        except ValueError as exc:
            raise ProviderError(
                "Gemini returned a non-JSON response", transient=False
            ) from exc
        if not isinstance(data, dict):
            raise ProviderError(
                "Gemini returned an unexpected response shape (not a JSON object)",
                transient=False,
            )
        return self._parse_response(data)
