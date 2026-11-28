"""The default provider adapter: no provider is configured.

This is NOT a mock provider — it never produces content. Any attempt
to generate through it raises a clear configuration error (spec 0.6),
so an AI-dependent action can never silently fall back to fabricated
text. The local template-draft engine (``engine='template'``) is the
separate, honest path that works without a provider.
"""

from __future__ import annotations

from app.domain.errors import ProviderNotConfiguredError
from app.infra.providers.base import (
    BaseProviderAdapter,
    ProviderCapabilities,
    ProviderResponse,
)


class NoProviderConfiguredAdapter(BaseProviderAdapter):
    """Adapter used whenever no AI provider is configured."""

    @property
    def provider_name(self) -> str:
        return "none"

    @property
    def model_name(self) -> str:
        return "none"

    @property
    def capabilities(self) -> ProviderCapabilities:
        return ProviderCapabilities(text_generation=False)

    def generate(self, prompt: str, *, parameters: dict | None = None) -> ProviderResponse:
        raise ProviderNotConfiguredError()
