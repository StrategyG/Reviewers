"""Provider adapter registry.

Production adapters are registered by name (one entry per provider).
``gemini`` is the one built-in production adapter: it is resolved
lazily from settings (``GEMINI_API_KEY``/``GOOGLE_API_KEY`` +
``AI_MODEL``) and raises ``ProviderNotConfiguredError`` when the key
is missing. Any other provider name with no registered adapter falls
back to ``NoProviderConfiguredAdapter``, which raises a clear
configuration error instead of producing content (spec 0.6).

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
    no key this raises ``ProviderNotConfiguredError``.
    """
    name = provider_name or settings.ai_provider
    if not name:
        return _NULL
    if name == "gemini":
        adapter = _ADAPTERS.get("gemini")
        if adapter is not None:
            return adapter
        return _build_gemini_adapter()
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
    return name in _ADAPTERS
