"""Provider adapter package (spec section 7)."""

from app.infra.providers.base import BaseProviderAdapter, ProviderCapabilities, ProviderResponse
from app.infra.providers.null_provider import NoProviderConfiguredAdapter
from app.infra.providers.registry import register_adapter, resolve_adapter

__all__ = [
    "BaseProviderAdapter",
    "NoProviderConfiguredAdapter",
    "ProviderCapabilities",
    "ProviderResponse",
    "register_adapter",
    "resolve_adapter",
]
