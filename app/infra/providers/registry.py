"""Provider adapter registry.

Production adapters are registered by name (one entry per provider).
``gemini`` and ``openai_compatible`` are the built-in production
adapters: both are resolved lazily from settings — ``gemini`` from
``GEMINI_API_KEY``/``GOOGLE_API_KEY`` + ``AI_MODEL``, and
``openai_compatible`` from ``OPENAI_COMPAT_API_KEY`` +
``OPENAI_COMPAT_BASE_URL`` + ``AI_MODEL`` — and raise
``ProviderNotConfiguredError`` when their configuration is missing.
Any other provider name with no registered adapter falls back to
``NoProviderConfiguredAdapter``, which raises a clear configuration
error instead of producing content (spec 0.6).

``register_adapter`` is the extension point for real providers — and,
in tests ONLY, for a conspicuously named test adapter
(``TestOnlyMockProviderAdapter`` lives in ``tests/``, never in app
code). Test adapters are registered under an explicit
``test-only:``-prefixed name so they cannot be confused with a real
provider in production.
"""

from __future__ import annotations

from app.core.config import settings
from app.domain.errors import ProviderNotConfiguredError
from app.infra.providers.base import BaseProviderAdapter
from app.infra.providers.gemini import GeminiAdapter
from app.infra.providers.null_provider import NoProviderConfiguredAdapter
from app.infra.providers.openai_compatible import OpenAICompatibleAdapter

_ADAPTERS: dict[str, BaseProviderAdapter] = {}
_NULL = NoProviderConfiguredAdapter()


def _build_gemini_adapter() -> GeminiAdapter:
    """Build the Gemini adapter from settings (lazy: no client or
    network activity at import time). Raises
    ``ProviderNotConfiguredError`` when ``AI_PROVIDER=gemini`` but no
    API key is configured — never a fallback to template or mock."""
    if not settings.gemini_api_key:
        raise ProviderNotConfiguredError(
            "AI_PROVIDER is 'gemini' but no Gemini API key is configured; "
            "set GEMINI_API_KEY (or GOOGLE_API_KEY) in the environment, "
            "or generate with engine='template' for a deterministic "
            "template-based draft"
        )
    return GeminiAdapter(base_url=settings.gemini_api_base_url)


def _build_openai_compatible_adapter() -> OpenAICompatibleAdapter:
    """Build the generic OpenAI-compatible adapter from settings
    (lazy: no client or network activity at import time). Raises
    ``ProviderNotConfiguredError`` when ``AI_PROVIDER`` is
    ``openai_compatible`` but the key, the model, or the base URL is
    missing — never a fallback to template or mock. There is no
    universal default model: ``AI_MODEL`` must name the model for
    the chosen endpoint."""
    if not settings.openai_compat_api_key:
        raise ProviderNotConfiguredError(
            "AI_PROVIDER is 'openai_compatible' but no API key is configured; "
            "set OPENAI_COMPAT_API_KEY in the environment, "
            "or generate with engine='template' for a deterministic "
            "template-based draft"
        )
    if not settings.ai_model or not settings.ai_model.strip():
        raise ProviderNotConfiguredError(
            "AI_PROVIDER is 'openai_compatible' but no model is configured; "
            "set AI_MODEL to the model id for the chosen endpoint "
            "(there is no universal default model), "
            "or generate with engine='template' for a deterministic "
            "template-based draft"
        )
    if not settings.openai_compat_base_url or not settings.openai_compat_base_url.strip():
        raise ProviderNotConfiguredError(
            "AI_PROVIDER is 'openai_compatible' but no base URL is configured; "
            "set OPENAI_COMPAT_BASE_URL in the environment "
            "(default is the OpenAI endpoint, https://api.openai.com/v1)"
        )
    return OpenAICompatibleAdapter(base_url=settings.openai_compat_base_url)


def register_adapter(name: str, adapter: BaseProviderAdapter) -> None:
    """Register an adapter under ``name`` (real provider, or a
    test-only adapter in tests). Overwrites any previous entry."""
    _ADAPTERS[name] = adapter


def registered_adapter_names() -> list[str]:
    return sorted(_ADAPTERS)


def resolve_adapter(provider_name: str | None = None) -> BaseProviderAdapter:
    """Resolve the adapter for a provider-engine generation request.

    ``provider_name`` (request) wins over ``settings.ai_provider``
    (server config). Either way, an unknown / unset provider resolves
    to the null adapter, whose ``generate`` raises
    ``ProviderNotConfiguredError`` — it never returns content.

    ``gemini`` is resolved lazily from settings: an explicitly
    registered adapter wins, otherwise a ``GeminiAdapter`` is built
    from ``GEMINI_API_KEY``/``GOOGLE_API_KEY`` + ``AI_MODEL``; with
    no key this raises ``ProviderNotConfiguredError``. The same
    applies to ``openai_compatible`` (``OPENAI_COMPAT_API_KEY`` +
    ``OPENAI_COMPAT_BASE_URL`` + ``AI_MODEL``, with no default
    model); with a missing key/model/base URL this raises
    ``ProviderNotConfiguredError``.
    """
    name = provider_name or settings.ai_provider
    if not name:
        return _NULL
    if name == "gemini":
        adapter = _ADAPTERS.get("gemini")
        if adapter is not None:
            return adapter
        return _build_gemini_adapter()
    if name == "openai_compatible":
        adapter = _ADAPTERS.get("openai_compatible")
        if adapter is not None:
            return adapter
        return _build_openai_compatible_adapter()
    adapter = _ADAPTERS.get(name)
    if adapter is None:
        raise ProviderNotConfiguredError(
            f"no AI provider configured: provider '{name}' has no "
            "registered adapter; set AI_PROVIDER to a configured "
            "provider, or generate with engine='template' for a "
            "deterministic template-based draft"
        )
    return adapter


def is_provider_configured(provider_name: str | None = None) -> bool:
    name = provider_name or settings.ai_provider
    if not name:
        return False
    if name == "gemini":
        return "gemini" in _ADAPTERS or bool(settings.gemini_api_key)
    if name == "openai_compatible":
        return "openai_compatible" in _ADAPTERS or (
            bool(settings.openai_compat_api_key)
            and bool(settings.ai_model and settings.ai_model.strip())
            and bool(
                settings.openai_compat_base_url
                and settings.openai_compat_base_url.strip()
            )
        )
    return name in _ADAPTERS
