"""Generic OpenAI-compatible provider adapter (Fase 1 / G-1).

Universal provider (user decision 2 Des 2026: the API does not have
to be Gemini). Talks to any endpoint that speaks the OpenAI Chat
Completions API over plain HTTPS with ``httpx`` — no provider SDK is
bundled, per the adapter contract in ``base.py``.

Endpoint: ``POST {base_url}/chat/completions`` with the API key sent
ONLY as the ``Authorization: Bearer`` header — never as a URL query
parameter, never logged. Default base URL is the real OpenAI
endpoint (``https://api.openai.com/v1``); override with
``OPENAI_COMPAT_BASE_URL`` to point at any other vendor (DeepSeek,
Groq, OpenRouter, Together, Mistral) or a local server (Ollama /
vLLM / LM Studio). There is deliberately NO universal default model:
``AI_MODEL`` must name the model for the chosen endpoint, because a
model id that exists on one vendor means nothing on another.

Error mapping (contract: transient errors are retryable, bounded) —
mirrors ``gemini.py``:
- timeout / network failure -> ``ProviderTimeoutError`` / transient
  ``ProviderError`` (the generation service retries these, bounded);
- HTTP 429 / 5xx -> transient ``ProviderError``;
- HTTP 400 / 401 / 403 / 404 / other 4xx -> non-transient
  ``ProviderError`` (never retried);
- a 200 response with no usable text -> non-transient
  ``ProviderError`` (nothing to retry).

``structured_output`` is reported True because the adapter genuinely
implements ``response_format`` passthrough (e.g.
``{"type": "json_object"}``): when the caller asks for it, it is
sent to the server verbatim. Whether a given server honors it is the
server's contract — a server that rejects it answers 400, which
surfaces as a non-transient ``ProviderError``. Context/output token
limits are reported as unknown (``None``): they depend on the model
behind the endpoint, which this adapter cannot know.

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

API_BASE_URL = "https://api.openai.com/v1"
CHAT_COMPLETIONS_PATH = "/chat/completions"

# Chat-completions body keys accepted through ``parameters``.
_PARAMETER_TO_BODY = {
    "temperature": "temperature",
    "top_p": "top_p",
    "max_tokens": "max_tokens",
}


class OpenAICompatibleAdapter(BaseProviderAdapter):
    """``BaseProviderAdapter`` over any OpenAI-compatible Chat
    Completions endpoint."""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        model: str | None = None,
        client: httpx.Client | None = None,
        base_url: str | None = None,
        timeout_seconds: float = 120.0,
        max_retries: int = 2,
    ):
        """``api_key`` defaults to ``settings.openai_compat_api_key``
        (``OPENAI_COMPAT_API_KEY``); ``model`` defaults to
        ``settings.ai_model`` — there is NO universal default model,
        so a missing/empty model is a configuration error.
        ``base_url`` defaults to ``settings.openai_compat_base_url``
        (itself defaulting to the OpenAI endpoint); ``client`` is an
        optional injected ``httpx.Client`` (tests use
        ``httpx.MockTransport``); when omitted a client is created per
        call. Raises ``ProviderNotConfiguredError`` when no key is
        available — never falls back to mock content."""
        key = api_key if api_key is not None else settings.openai_compat_api_key
        if not key:
            raise ProviderNotConfiguredError(
                "AI_PROVIDER is 'openai_compatible' but no API key is "
                "configured; set OPENAI_COMPAT_API_KEY in the environment "
                "(any non-empty placeholder works for a keyless local server)"
            )
        self._api_key = key
        self._model = model or settings.ai_model
        if not self._model or not self._model.strip():
            raise ProviderError(
                "openai_compatible provider needs a model: set AI_MODEL to "
                "the model id for the chosen endpoint (there is no "
                "universal default model)",
                transient=False,
            )
        self._client = client
        # None means "from settings" (OPENAI_COMPAT_BASE_URL, itself
        # defaulting to the OpenAI endpoint) — so env config is
        # honored both via the registry and via direct construction.
        self._base_url = (
            base_url or settings.openai_compat_base_url or API_BASE_URL
        ).rstrip("/")
        self._timeout_seconds = float(timeout_seconds)
        self._max_retries = int(max_retries)

    @property
    def provider_name(self) -> str:
        return "openai_compatible"

    @property
    def model_name(self) -> str:
        return self._model

    @property
    def capabilities(self) -> ProviderCapabilities:
        # Structured output is implemented as response_format
        # passthrough (see module docstring); token limits are
        # model-dependent and unknown to this generic adapter.
        return ProviderCapabilities(
            text_generation=True,
            structured_output=True,
            streaming=False,
            max_context_tokens=None,
            max_output_tokens=None,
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
            "model": self._model,
            "messages": [{"role": "user", "content": prompt}],
        }
        params = parameters or {}
        for key, body_key in _PARAMETER_TO_BODY.items():
            if params.get(key) is not None:
                body[body_key] = params[key]
        if isinstance(params.get("response_format"), dict):
            body["response_format"] = params["response_format"]
        return body

    def _parse_response(self, data: dict) -> ProviderResponse:
        choices = data.get("choices") or []
        if not choices:
            raise ProviderError(
                "OpenAI-compatible API returned no choices",
                transient=False,
            )
        choice = choices[0] if isinstance(choices[0], dict) else {}
        message = choice.get("message") or {}
        text = message.get("content") if isinstance(message, dict) else None
        if not text or not str(text).strip():
            raise ProviderError(
                "OpenAI-compatible API returned a choice with no text content "
                f"(finish_reason={choice.get('finish_reason')})",
                transient=False,
            )
        usage_meta = data.get("usage") or {}
        usage: dict = {}
        if isinstance(usage_meta, dict):
            if usage_meta.get("prompt_tokens") is not None:
                usage["prompt_tokens"] = usage_meta["prompt_tokens"]
            if usage_meta.get("completion_tokens") is not None:
                usage["completion_tokens"] = usage_meta["completion_tokens"]
            if usage_meta.get("total_tokens") is not None:
                usage["total_tokens"] = usage_meta["total_tokens"]
        return ProviderResponse(
            content=text,
            provider_name=self.provider_name,
            model_name=self.model_name,
            provider_request_id=data.get("id"),
            usage=usage,
            finish_reason=choice.get("finish_reason"),
        )

    def generate(self, prompt: str, *, parameters: dict | None = None) -> ProviderResponse:
        url = f"{self._base_url}{CHAT_COMPLETIONS_PATH}"
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }
        body = self._request_body(prompt, parameters)
        try:
            if self._client is not None:
                response = self._client.post(url, json=body, headers=headers)
            else:
                # trust_env=False: the adapter talks to one fixed endpoint
                # and must never route through environment proxies; plain
                # httpx.Client() also crashes when no_proxy contains
                # bracketed IPv6 entries (e.g. [::1]) — httpx parses them
                # as host:port. (Found by the Gemini live smoke test,
                # 29 Nov 2026; same quirk applies here.)
                with httpx.Client(timeout=self._timeout_seconds, trust_env=False) as client:
                    response = client.post(url, json=body, headers=headers)
        except httpx.TimeoutException as exc:
            raise ProviderTimeoutError(
                "OpenAI-compatible request timed out after "
                f"{self._timeout_seconds:g}s"
            ) from exc
        except httpx.RequestError as exc:
            raise ProviderError(
                f"OpenAI-compatible request failed: {exc}", transient=True
            ) from exc
        if response.status_code == 429 or response.status_code >= 500:
            # Fase 4 (R1.7): a provider 429 is a 429 (not a 503), and
            # the provider's Retry-After — when sent — rides on the
            # error so the retry loop honours it instead of guessing.
            raise ProviderError(
                "OpenAI-compatible API returned HTTP "
                f"{response.status_code} (transient; retryable): "
                f"{response.text[:300]}",
                status_code=429 if response.status_code == 429 else 503,
                transient=True,
                retry_after_seconds=parse_retry_after(response.headers),
            )
        if response.status_code >= 400:
            raise ProviderError(
                "OpenAI-compatible API returned HTTP "
                f"{response.status_code}: {response.text[:300]}",
                status_code=503, transient=False,
            )
        try:
            data = response.json()
        except ValueError as exc:
            raise ProviderError(
                "OpenAI-compatible API returned a non-JSON response",
                transient=False,
            ) from exc
        if not isinstance(data, dict):
            raise ProviderError(
                "OpenAI-compatible API returned an unexpected response "
                "shape (not a JSON object)",
                transient=False,
            )
        return self._parse_response(data)
