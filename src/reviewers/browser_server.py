"""Dedicated UUAB MCP server with an authenticated Streamable HTTP mode."""
from __future__ import annotations

import asyncio
import os
from dataclasses import dataclass
from typing import Any

from mcp.server.fastmcp import FastMCP
from mcp.server.auth.provider import AccessToken, TokenVerifier
from mcp.server.auth.settings import AuthSettings
from mcp.server.auth.middleware.auth_context import get_access_token

from .browser_runtime import BrowserPolicy, BrowserRuntime, BrowserSessionError


@dataclass(frozen=True)
class OAuthResourceConfig:
    issuer_url: str
    jwks_url: str
    audience: str
    resource_url: str
    required_scope: str = "uuab:browser"

    @classmethod
    def from_env(cls) -> "OAuthResourceConfig":
        values = {
            "issuer_url": os.getenv("REVIEWERS_OAUTH_ISSUER_URL", "").strip(),
            "jwks_url": os.getenv("REVIEWERS_OAUTH_JWKS_URL", "").strip(),
            "audience": os.getenv("REVIEWERS_OAUTH_AUDIENCE", "").strip(),
            "resource_url": os.getenv("REVIEWERS_OAUTH_RESOURCE_URL", "").strip(),
        }
        missing = [name for name, value in values.items() if not value]
        if missing:
            raise RuntimeError("Streamable HTTP requires OAuth settings: " + ", ".join(missing))
        if not values["issuer_url"].startswith("https://") or not values["jwks_url"].startswith("https://"):
            raise RuntimeError("OAuth issuer and JWKS URLs must use HTTPS")
        if not values["resource_url"].startswith("https://"):
            raise RuntimeError("OAuth resource URL must use HTTPS")
        scope = os.getenv("REVIEWERS_OAUTH_REQUIRED_SCOPE", "uuab:browser").strip()
        if not scope or len(scope) > 128:
            raise RuntimeError("REVIEWERS_OAUTH_REQUIRED_SCOPE must be a non-empty scope name")
        return cls(**values, required_scope=scope)


class JWKSAccessTokenVerifier(TokenVerifier):
    """Verify RS256 bearer JWTs against an external provider's JWKS endpoint."""

    def __init__(self, config: OAuthResourceConfig, jwt_module: Any | None = None):
        if jwt_module is None:
            try:
                import jwt as jwt_module
            except ImportError as exc:
                raise RuntimeError("Install the browser extra, which includes PyJWT[crypto], for HTTP OAuth mode") from exc
        self._jwt = jwt_module
        self._config = config
        self._jwks = jwt_module.PyJWKClient(
            config.jwks_url, cache_jwk_set=True, timeout=5, lifespan=300
        )

    async def verify_token(self, token: str) -> AccessToken | None:
        if not isinstance(token, str) or not token or len(token) > 16_384:
            return None
        try:
            signing_key = await asyncio.to_thread(self._jwks.get_signing_key_from_jwt, token)
            claims = self._jwt.decode(
                token,
                signing_key.key,
                algorithms=["RS256"],
                audience=self._config.audience,
                issuer=self._config.issuer_url,
                options={"require": ["exp", "iss", "aud", "sub"]},
            )
            subject = claims.get("sub")
            issuer = claims.get("iss")
            if not isinstance(subject, str) or not subject or issuer != self._config.issuer_url:
                return None
            raw_scopes = claims.get("scope", "")
            if isinstance(raw_scopes, str):
                scopes = raw_scopes.split()
            elif isinstance(raw_scopes, list) and all(isinstance(s, str) for s in raw_scopes):
                scopes = raw_scopes
            else:
                return None
            if self._config.required_scope not in scopes:
                return None
            client_id = claims.get("azp") or claims.get("client_id") or subject
            if not isinstance(client_id, str) or not client_id:
                return None
            return AccessToken(
                token=token,
                client_id=client_id,
                scopes=scopes,
                resource=self._config.resource_url,
                subject=subject,
                claims={"iss": issuer},
                expires_at=int(claims["exp"]),
            )
        except Exception:
            # Invalid signatures, expired tokens, wrong claims and JWKS failures deny access.
            return None


TRANSPORT = os.getenv("REVIEWERS_BROWSER_MCP_TRANSPORT", "stdio").strip().lower()
HOST = os.getenv("REVIEWERS_BROWSER_MCP_HOST", "127.0.0.1").strip()
PORT = int(os.getenv("REVIEWERS_BROWSER_MCP_PORT", "8001"))

if TRANSPORT not in {"stdio", "streamable-http"}:
    raise RuntimeError("REVIEWERS_BROWSER_MCP_TRANSPORT must be stdio or streamable-http")

browser_runtime = BrowserRuntime(BrowserPolicy.from_env())


def build_mcp_server(
    transport: str = TRANSPORT,
    oauth_config: OAuthResourceConfig | None = None,
    token_verifier: TokenVerifier | None = None,
) -> FastMCP:
    """Build a local stdio server or an OAuth-protected HTTP resource server."""
    if transport == "stdio":
        return FastMCP("Reviewers UUAB Cloud Browser (Local stdio)", host=HOST, port=PORT)
    if transport != "streamable-http":
        raise RuntimeError("transport must be stdio or streamable-http")

    config = oauth_config or OAuthResourceConfig.from_env()
    verifier = token_verifier or JWKSAccessTokenVerifier(config)
    return FastMCP(
        "Reviewers UUAB Cloud Browser",
        host=HOST,
        port=PORT,
        token_verifier=verifier,
        auth=AuthSettings.model_validate(
            {
                # Preserve exact issuer text; JWT iss comparison is character-sensitive.
                "issuer_url": config.issuer_url,
                "resource_server_url": config.resource_url,
                "required_scopes": [config.required_scope],
                "validate_token_resource": True,
            }
        ),
    )


mcp = build_mcp_server()


def _principal_id() -> str:
    token = get_access_token()
    if token is not None:
        subject = getattr(token, "subject", None)
        claims = getattr(token, "claims", None) or {}
        issuer = claims.get("iss") if isinstance(claims, dict) else None
        if isinstance(subject, str) and subject and isinstance(issuer, str) and issuer:
            # Subject identifiers are unique only within an issuer.
            return f"{issuer}::{subject}"
        raise BrowserSessionError("authenticated token has no stable issuer-scoped subject identity")
    if TRANSPORT == "stdio":
        return "local-stdio"
    raise BrowserSessionError("authenticated principal is required for browser operations")


@mcp.tool()
async def uuab_create_browser_session() -> dict:
    """Create an isolated read-only browser session owned by the authenticated caller."""
    return await browser_runtime.create_session(_principal_id())


@mcp.tool()
async def uuab_browser_navigate(session_id: str, url: str) -> dict:
    """Navigate to an HTTPS host explicitly configured in REVIEWERS_BROWSER_ALLOWED_DOMAINS."""
    return await browser_runtime.navigate(session_id, _principal_id(), url)


@mcp.tool()
async def uuab_browser_snapshot(session_id: str) -> dict:
    """Read bounded page text and label it as untrusted external content."""
    return await browser_runtime.snapshot(session_id, _principal_id())


@mcp.tool()
async def uuab_browser_detect_state(session_id: str) -> dict:
    """Detect READY, NEEDS_USER_AUTH, NEEDS_USER_MFA, BLOCKED_CAPTCHA, access denied or unknown UI state."""
    return await browser_runtime.detect_state(session_id, _principal_id())


@mcp.tool()
async def uuab_browser_screenshot(session_id: str) -> dict:
    """Capture a bounded PNG screenshot with SHA-256 evidence."""
    return await browser_runtime.screenshot(session_id, _principal_id())


@mcp.tool()
async def uuab_close_browser_session(session_id: str) -> dict:
    """Close the caller-owned ephemeral browser session."""
    return await browser_runtime.close_session(session_id, _principal_id())


def run() -> None:
    """Start local stdio or authenticated Streamable HTTP when explicitly configured."""
    if TRANSPORT == "streamable-http":
        if os.getenv("REVIEWERS_BROWSER_ENABLED", "0").strip().lower() not in {"1", "true", "yes"}:
            raise RuntimeError("Streamable HTTP browser service requires REVIEWERS_BROWSER_ENABLED=1")
        if not os.getenv("REVIEWERS_BROWSER_ALLOWED_DOMAINS", "").strip():
            raise RuntimeError("Streamable HTTP browser service requires REVIEWERS_BROWSER_ALLOWED_DOMAINS")
    mcp.run(transport=TRANSPORT)


if __name__ == "__main__":
    run()
