"""Domain exceptions.

Services raise these; API handlers translate them into HTTP responses
with a consistent error envelope (see app/core/errors.py).
"""

from __future__ import annotations


class DomainError(Exception):
    """Base domain error with an HTTP status and a machine-readable code."""

    status_code: int = 400
    code: str = "domain_error"

    def __init__(self, message: str, *, code: str | None = None, status_code: int | None = None):
        super().__init__(message)
        self.message = message
        if code is not None:
            self.code = code
        if status_code is not None:
            self.status_code = status_code


class NotFoundError(DomainError):
    status_code = 404
    code = "not_found"


class ForbiddenError(DomainError):
    status_code = 403
    code = "forbidden"


class ConflictError(DomainError):
    status_code = 409
    code = "conflict"


class ValidationError(DomainError):
    status_code = 422
    code = "validation_error"


class ProviderError(DomainError):
    """Normalized provider error (spec section 7 adapter contract).

    ``transient`` decides retry: transient provider/network errors may
    be retried (bounded); deterministic/config errors must not be.
    ``retry_after_seconds`` carries the provider's ``Retry-After``
    (seconds; ``None`` when the provider sent none): the retry loop
    honours it (capped) instead of guessing a delay.
    """

    status_code = 503
    code = "provider_error"

    def __init__(self, message: str, *, code: str = "provider_error",
                 status_code: int = 503, transient: bool = False,
                 retry_after_seconds: float | None = None):
        super().__init__(message, code=code, status_code=status_code)
        self.transient = transient
        self.retry_after_seconds = retry_after_seconds


class ProviderNotConfiguredError(ProviderError):
    """No AI provider is configured. Generation via a provider is
    unavailable; the local template-draft engine remains usable."""

    def __init__(self, message: str | None = None):
        super().__init__(
            message or (
                "no AI provider configured: set AI_PROVIDER to a configured "
                "provider adapter, or generate with engine='template' for a "
                "deterministic template-based draft"
            ),
            code="provider_not_configured", status_code=503, transient=False,
        )


class ProviderTimeoutError(ProviderError):
    """Transient provider/network timeout; safe to retry (bounded)."""

    def __init__(self, message: str = "provider request timed out"):
        super().__init__(message, code="provider_timeout", status_code=503, transient=True)


class UnauthorizedError(DomainError):
    status_code = 401
    code = "unauthorized"
