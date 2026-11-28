"""Provider adapter contract (spec section 7).

Every adapter exposes provider/model identity, capabilities, limits,
parameters, timeout/retry behaviour, usage metadata, provider request
ID, and normalized errors. Business logic never imports a provider
SDK; it only talks to this interface. No provider is bundled for the
MVP — see ``null_provider.py`` and ``registry.py``.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field


@dataclass
class ProviderResponse:
    """Normalized result of one provider generation call."""

    content: str
    provider_name: str
    model_name: str
    provider_request_id: str | None = None
    usage: dict = field(default_factory=dict)  # e.g. {"prompt_tokens": n, ...}
    finish_reason: str | None = None


@dataclass
class ProviderCapabilities:
    """What an adapter can do (reported, not assumed)."""

    text_generation: bool = True
    structured_output: bool = False
    streaming: bool = False
    max_context_tokens: int | None = None
    max_output_tokens: int | None = None


class BaseProviderAdapter(ABC):
    """Abstract provider adapter. Implementations live behind this
    interface only; a new provider adds one adapter class + one
    registry entry, never a change to the generation service."""

    @property
    @abstractmethod
    def provider_name(self) -> str:
        """Stable provider identifier, e.g. ``"openai"``."""

    @property
    @abstractmethod
    def model_name(self) -> str:
        """Model identifier used for this adapter's calls."""

    @property
    def capabilities(self) -> ProviderCapabilities:
        return ProviderCapabilities()

    @property
    def timeout_seconds(self) -> float:
        return 120.0

    @property
    def max_retries(self) -> int:
        """Adapter-level retries for transient errors (bounded)."""
        return 2

    @abstractmethod
    def generate(self, prompt: str, *, parameters: dict | None = None) -> ProviderResponse:
        """Generate text for ``prompt``.

        Raises a ``ProviderError`` subclass on failure: transient
        errors (timeout/network) are retryable; config/validation
        errors are not. Must never return invented provenance — the
        caller attaches the real job/template/source provenance.
        """
