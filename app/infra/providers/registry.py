"""Provider adapter registry.

Production adapters are registered by name (one entry per provider).
No adapter is registered by default: resolving any provider name
falls back to ``NoProviderConfiguredAdapter``, which raises a clear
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
from app.infra.providers.null_provider import NoProviderConfiguredAdapter

_ADAPTERS: dict[str, BaseProviderAdapter] = {}
_NULL = NoProviderConfiguredAdapter()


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
    """
    name = provider_name or settings.ai_provider
    if not name:
        return _NULL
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
    return bool(name) and name in _ADAPTERS
