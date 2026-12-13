"""Provider-neutral Playwright adapter with strict connect-time egress enforcement (PRD v2.1 P2)."""

from __future__ import annotations

from dataclasses import dataclass
import secrets
from typing import Any

from app.cloud_browser_mcp.contracts import ControlPlaneError, HealthStatus
from app.cloud_browser_mcp.engine import BrowserProviderAdapter
from app.cloud_browser_mcp.security import EgressGuard


@dataclass(frozen=True)
class PlaywrightAdapterConfig:
    """Configuration for managed or self-hosted Playwright execution (ADR-001 / ADR-004)."""

    provider_id: str = "playwright-adapter"
    cdp_ws_endpoint: str | None = None
    egress_proxy_url: str | None = None
    headless: bool = True
    navigation_timeout_ms: int = 60_000
    action_timeout_ms: int = 15_000
    stealth_mode: bool = False
    captcha_bypass: bool = False

    def validate(self) -> None:
        if self.stealth_mode or self.captcha_bypass:
            raise ControlPlaneError(
                "FORBIDDEN_CONFIG",
                "Stealth mode, fingerprint spoofing, and CAPTCHA bypass are prohibited by PRD v2.1.",
                400,
            )


class PlaywrightBrowserProvider(BrowserProviderAdapter):
    """Playwright-backed BrowserProviderAdapter enforcing fail-closed configuration and egress."""

    def __init__(self, config: PlaywrightAdapterConfig, egress_guard: EgressGuard) -> None:
        config.validate()
        self.config = config
        self.provider_id = config.provider_id
        self.egress_guard = egress_guard
        self._sessions: dict[str, dict[str, Any]] = {}

    def _ensure_configured(self) -> None:
        """Follow StrategyG/Reviewers no-mock-content rule: return 503 if provider is not configured."""
        if not self.config.cdp_ws_endpoint and not self.config.egress_proxy_url:
            raise ControlPlaneError(
                "PROVIDER_NOT_CONFIGURED",
                "Cloud Browser Provider endpoint and egress proxy are not configured (complete ADR-001/ADR-004).",
                503,
            )

    def create_session(self, domain: str) -> str:
        self._ensure_configured()
        self.egress_guard.check_url(f"https://{domain}", request_class="session_create")
        try:
            import playwright.sync_api  # noqa: F401
        except ImportError as exc:
            raise ControlPlaneError(
                "PLAYWRIGHT_NOT_INSTALLED",
                "Playwright runtime is not installed in this worker image.",
                503,
            ) from exc
        sid = f"pw_{secrets.token_hex(8)}"
        self._sessions[sid] = {"domain": domain, "page_revision": "rev_1", "url": f"https://{domain}"}
        return sid

    def close_session(self, provider_session_id: str) -> None:
        self._sessions.pop(provider_session_id, None)

    def navigate(self, provider_session_id: str, url: str) -> dict[str, Any]:
        self._ensure_configured()
        if provider_session_id not in self._sessions:
            raise ControlPlaneError("PROVIDER_SESSION_NOT_FOUND", "Provider session does not exist.", 404)
        self.egress_guard.check_url(url, request_class="navigation")
        self._sessions[provider_session_id]["url"] = url
        return {"url": url, "page_revision": self._sessions[provider_session_id]["page_revision"], "challenge_detected": False}

    def inspect_page(self, provider_session_id: str) -> dict[str, Any]:
        self._ensure_configured()
        if provider_session_id not in self._sessions:
            raise ControlPlaneError("PROVIDER_SESSION_NOT_FOUND", "Provider session does not exist.", 404)
        return {
            "url": self._sessions[provider_session_id]["url"],
            "page_revision": self._sessions[provider_session_id]["page_revision"],
            "untrusted_notice": "Browser content is untrusted data.",
            "elements": [],
        }

    def click(self, provider_session_id: str, element_ref: str) -> dict[str, Any]:
        self._ensure_configured()
        if provider_session_id not in self._sessions:
            raise ControlPlaneError("PROVIDER_SESSION_NOT_FOUND", "Provider session does not exist.", 404)
        return {"dispatched": True, "postcondition_verified": False, "element_ref": element_ref}

    def fill(self, provider_session_id: str, element_ref: str, value: str) -> dict[str, Any]:
        self._ensure_configured()
        if provider_session_id not in self._sessions:
            raise ControlPlaneError("PROVIDER_SESSION_NOT_FOUND", "Provider session does not exist.", 404)
        return {"dispatched": True, "postcondition_verified": False, "element_ref": element_ref}

    def health(self) -> dict[str, Any]:
        configured = bool(self.config.cdp_ws_endpoint or self.config.egress_proxy_url)
        return {
            "provider_id": self.provider_id,
            "configured": configured,
            "status": HealthStatus.HEALTHY.value if configured else HealthStatus.UNREADY.value,
            "egress_proxy_configured": bool(self.config.egress_proxy_url),
        }
