import pytest

from mcp.server.auth.provider import TokenVerifier

from reviewers.browser_server import JWKSAccessTokenVerifier, OAuthResourceConfig, build_mcp_server


class FakeSigningKey:
    key = "verified-public-key"


class FakeJwksClient:
    def __init__(self, url, cache_jwk_set=True, timeout=5, lifespan=300):
        assert url == "https://issuer.example/.well-known/jwks.json"
        assert cache_jwk_set is True
        assert timeout == 5
        assert lifespan == 300

    def get_signing_key_from_jwt(self, token):
        if token == "bad-signature":
            raise ValueError("invalid signature")
        return FakeSigningKey()


class FakeJWT:
    PyJWKClient = FakeJwksClient

    @staticmethod
    def decode(token, key, algorithms, audience, issuer, options):
        assert key == "verified-public-key"
        assert algorithms == ["RS256"]
        assert audience == "reviewers-browser"
        assert issuer == "https://issuer.example/"
        assert options["require"] == ["exp", "iss", "aud", "sub"]
        if token == "expired":
            raise ValueError("expired")
        if token == "wrong-audience":
            raise ValueError("invalid audience")
        if token == "wrong-issuer":
            raise ValueError("invalid issuer")
        if token == "wrong-scope":
            return {
                "sub": "user-1",
                "iss": issuer,
                "aud": audience,
                "scope": "documents:read",
                "exp": 4102444800,
                "azp": "mcp-client",
            }
        return {
            "sub": "user-42",
            "iss": issuer,
            "aud": audience,
            "scope": "uuab:browser projects:read",
            "exp": 4102444800,
            "azp": "mcp-client",
        }


def config():
    return OAuthResourceConfig(
        issuer_url="https://issuer.example/",
        jwks_url="https://issuer.example/.well-known/jwks.json",
        audience="reviewers-browser",
        resource_url="https://browser.example/mcp",
    )


@pytest.mark.asyncio
async def test_jwks_verifier_returns_issuer_scoped_principal_and_resource():
    verifier = JWKSAccessTokenVerifier(config(), jwt_module=FakeJWT)
    access = await verifier.verify_token("good-token")
    assert access is not None
    assert access.client_id == "mcp-client"
    assert access.subject == "user-42"
    assert access.resource == "https://browser.example/mcp"
    assert access.claims == {"iss": "https://issuer.example/"}
    assert access.expires_at == 4102444800
    assert set(access.scopes) == {"uuab:browser", "projects:read"}


@pytest.mark.asyncio
async def test_jwks_verifier_fails_closed_for_invalid_tokens_and_scopes():
    verifier = JWKSAccessTokenVerifier(config(), jwt_module=FakeJWT)
    for token in ("bad-signature", "expired", "wrong-audience", "wrong-issuer", "wrong-scope"):
        assert await verifier.verify_token(token) is None
    assert await verifier.verify_token("x" * 16_385) is None
    assert await verifier.verify_token("") is None


def test_oauth_resource_configuration_requires_https_and_all_fields(monkeypatch):
    for key in (
        "REVIEWERS_OAUTH_ISSUER_URL",
        "REVIEWERS_OAUTH_JWKS_URL",
        "REVIEWERS_OAUTH_AUDIENCE",
        "REVIEWERS_OAUTH_RESOURCE_URL",
    ):
        monkeypatch.delenv(key, raising=False)
    with pytest.raises(RuntimeError, match="OAuth settings"):
        OAuthResourceConfig.from_env()

    monkeypatch.setenv("REVIEWERS_OAUTH_ISSUER_URL", "http://issuer.example")
    monkeypatch.setenv("REVIEWERS_OAUTH_JWKS_URL", "https://issuer.example/jwks")
    monkeypatch.setenv("REVIEWERS_OAUTH_AUDIENCE", "reviewers-browser")
    monkeypatch.setenv("REVIEWERS_OAUTH_RESOURCE_URL", "https://browser.example/mcp")
    with pytest.raises(RuntimeError, match="must use HTTPS"):
        OAuthResourceConfig.from_env()



class DummyVerifier(TokenVerifier):
    async def verify_token(self, token: str):
        return None


def test_authenticated_streamable_http_server_requires_token_verifier_and_resource():
    server = build_mcp_server(
        transport="streamable-http",
        oauth_config=config(),
        token_verifier=DummyVerifier(),
    )
    assert server is not None


def test_invalid_browser_transport_is_rejected():
    with pytest.raises(RuntimeError, match="transport must be"):
        build_mcp_server(transport="websocket", oauth_config=config(), token_verifier=DummyVerifier())
