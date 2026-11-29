import base64
import pytest

from reviewers.browser_runtime import (
    BrowserDisabledError,
    BrowserPolicy,
    BrowserPolicyError,
    BrowserRuntime,
    BrowserRuntimeError,
    BrowserSessionError,
    normalize_domain,
    validate_target_url,
)


class FakeResponse:
    status = 200


class FakeLocator:
    def __init__(self, text="Example page body", count=0):
        self.text = text
        self.element_count = count

    async def inner_text(self, timeout=None):
        return self.text

    async def count(self):
        return self.element_count


class FakePage:
    def __init__(self):
        self.url = "about:blank"
        self.body_text = "Example page body"
        self.element_counts = {}
        self.current_response = FakeResponse()

    def set_default_timeout(self, value):
        self.timeout = value

    async def goto(self, url, wait_until=None, timeout=None):
        self.url = url
        return self.current_response

    async def title(self):
        return "Example title"

    def locator(self, selector):
        if selector == "body":
            return FakeLocator(text=self.body_text)
        return FakeLocator(count=self.element_counts.get(selector, 0))

    async def screenshot(self, **kwargs):
        return b"fake-png-bytes"


class FakeContext:
    def __init__(self):
        self.page = FakePage()
        self.route_handler = None
        self.websocket_handler = None
        self.closed = False

    async def new_page(self):
        return self.page

    async def route(self, pattern, handler):
        self.route_handler = handler

    async def route_web_socket(self, pattern, handler):
        self.websocket_handler = handler

    async def close(self):
        self.closed = True


class FakeBrowser:
    def __init__(self):
        self.context = FakeContext()
        self.closed = False

    async def new_context(self, **kwargs):
        assert kwargs["accept_downloads"] is False
        assert kwargs["ignore_https_errors"] is False
        assert kwargs["service_workers"] == "block"
        return self.context

    async def close(self):
        self.closed = True


class FakeChromium:
    def __init__(self):
        self.browsers = []

    async def launch(self, headless=True):
        assert headless is True
        browser = FakeBrowser()
        self.browsers.append(browser)
        return browser


class FakePlaywright:
    def __init__(self):
        self.chromium = FakeChromium()
        self.stopped = False

    async def stop(self):
        self.stopped = True


class FakePlaywrightManager:
    def __init__(self, instance):
        self.instance = instance

    async def start(self):
        return self.instance


def make_runtime(**kwargs):
    fake = FakePlaywright()
    policy = BrowserPolicy(
        enabled=True,
        allowed_domains=("example.com",),
        max_sessions=kwargs.get("max_sessions", 2),
        max_sessions_per_owner=kwargs.get("max_sessions_per_owner", 1),
        session_ttl_seconds=kwargs.get("ttl", 900),
        max_actions_per_session=kwargs.get("action_limit", 5),
        snapshot_max_chars=kwargs.get("snapshot_max_chars", 50),
    )
    return BrowserRuntime(policy, playwright_factory=lambda: FakePlaywrightManager(fake)), fake


def test_domain_normalization_and_rejections():
    assert normalize_domain("Example.COM") == "example.com"
    for value in ("*.example.com", "127.0.0.1", "localhost", "service.local", "example.com/path"):
        with pytest.raises(BrowserPolicyError):
            normalize_domain(value)


def test_url_requires_exact_allowlisted_https_fqdn():
    assert validate_target_url("https://example.com/path", ("example.com",)) == "https://example.com/path"
    for url in (
        "http://example.com",
        "https://example.com.evil.test",
        "https://evil.example.com",
        "https://127.0.0.1",
        "https://user:pass@example.com",
        "https://example.com:8443",
        "file:///etc/passwd",
    ):
        with pytest.raises(BrowserPolicyError):
            validate_target_url(url, ("example.com",))


def test_enabled_runtime_requires_domain_allowlist():
    with pytest.raises(BrowserPolicyError):
        BrowserPolicy(enabled=True, allowed_domains=())


@pytest.mark.asyncio
async def test_disabled_runtime_fails_closed():
    runtime = BrowserRuntime(BrowserPolicy(enabled=False))
    with pytest.raises(BrowserDisabledError):
        await runtime.create_session("project-1")


@pytest.mark.asyncio
async def test_session_is_read_only_scoped_and_returns_untrusted_snapshot():
    runtime, fake = make_runtime(snapshot_max_chars=8)
    created = await runtime.create_session("project-1")
    sid = created["session_id"]
    assert created["mode"] == "READ_ONLY"
    assert created["download_enabled"] is False
    assert len(fake.chromium.browsers) == 1

    with pytest.raises(BrowserSessionError):
        await runtime.navigate(sid, "other-project", "https://example.com")

    result = await runtime.navigate(sid, "project-1", "https://example.com/start")
    assert result["status"] == "NAVIGATED"
    assert result["http_status"] == 200

    snapshot = await runtime.snapshot(sid, "project-1")
    assert snapshot["text"] == "Example "
    assert snapshot["truncated"] is True
    assert snapshot["content_trust"] == "UNTRUSTED_WEB_CONTENT"

    shot = await runtime.screenshot(sid, "project-1")
    assert base64.b64decode(shot["image_base64"]) == b"fake-png-bytes"
    assert shot["mime_type"] == "image/png"

    assert (await runtime.close_session(sid, "project-1"))["status"] == "CLOSED"
    assert fake.chromium.browsers[0].closed is True
    await runtime.shutdown()
    assert fake.stopped is True


@pytest.mark.asyncio
async def test_network_route_blocks_non_allowlisted_domains():
    runtime, fake = make_runtime()
    created = await runtime.create_session("p1")
    handler = fake.chromium.browsers[0].context.route_handler

    class Request:
        def __init__(self, url, method="GET"):
            self.url = url
            self.method = method

    class Route:
        def __init__(self, url, method="GET"):
            self.request = Request(url, method)
            self.aborted = False
            self.continued = False

        async def abort(self, reason):
            self.aborted = reason == "blockedbyclient"

        async def continue_(self):
            self.continued = True

    blocked = Route("https://tracker.other.net/pixel")
    await handler(blocked)
    assert blocked.aborted is True
    assert blocked.continued is False

    allowed = Route("https://example.com/app.js")
    await handler(allowed)
    assert allowed.continued is True

    blocked_post = Route("https://example.com/submit", method="POST")
    await handler(blocked_post)
    assert blocked_post.aborted is True
    assert blocked_post.continued is False

    blocked_delete = Route("https://example.com/api/item", method="DELETE")
    await handler(blocked_delete)
    assert blocked_delete.aborted is True

    class FakeWebSocket:
        def __init__(self):
            self.closed = False
            self.code = None
            self.reason = None

        async def close(self, code=None, reason=None):
            self.closed = True
            self.code = code
            self.reason = reason

    websocket = FakeWebSocket()
    await fake.chromium.browsers[0].context.websocket_handler(websocket)
    assert websocket.closed is True
    assert websocket.code == 1008

    await runtime.close_session(created["session_id"], "p1")
    await runtime.shutdown()


@pytest.mark.asyncio
async def test_ui_state_detector_distinguishes_login_mfa_captcha_and_access_denied():
    runtime, fake = make_runtime(action_limit=10)
    created = await runtime.create_session("p1")
    sid = created["session_id"]
    page = fake.chromium.browsers[0].context.page

    await runtime.navigate(sid, "p1", "https://example.com/app")
    ready = await runtime.detect_state(sid, "p1")
    assert ready["state"] == "READY"
    assert ready["human_intervention_required"] is False

    page.element_counts['input[type="password"]'] = 1
    login = await runtime.detect_state(sid, "p1")
    assert login["state"] == "NEEDS_USER_AUTH"
    assert login["human_intervention_required"] is True
    page.element_counts.clear()

    page.element_counts['input[autocomplete="one-time-code"]'] = 1
    mfa = await runtime.detect_state(sid, "p1")
    assert mfa["state"] == "NEEDS_USER_MFA"
    page.element_counts.clear()

    page.element_counts['iframe[src*="captcha"], [id*="captcha"], [class*="captcha"], [data-sitekey]'] = 1
    captcha = await runtime.detect_state(sid, "p1")
    assert captcha["state"] == "BLOCKED_CAPTCHA"
    page.element_counts.clear()

    page.current_response.status = 403
    await runtime.navigate(sid, "p1", "https://example.com/blocked")
    denied = await runtime.detect_state(sid, "p1")
    assert denied["state"] == "BLOCKED_ACCESS_DENIED"

    await runtime.shutdown()


@pytest.mark.asyncio
async def test_ui_state_detector_fails_closed_for_blank_or_unknown_page():
    runtime, fake = make_runtime()
    created = await runtime.create_session("p1")
    result = await runtime.detect_state(created["session_id"], "p1")
    assert result["state"] == "UNKNOWN_BLOCKED"
    assert result["human_intervention_required"] is True
    await runtime.shutdown()


@pytest.mark.asyncio
async def test_session_capacity_and_action_limit_are_enforced():
    runtime, _ = make_runtime(max_sessions=1, action_limit=1)
    created = await runtime.create_session("p1")
    with pytest.raises(BrowserRuntimeError, match="capacity"):
        await runtime.create_session("p2")
    await runtime.snapshot(created["session_id"], "p1")
    with pytest.raises(BrowserRuntimeError, match="action limit"):
        await runtime.snapshot(created["session_id"], "p1")
    await runtime.shutdown()



@pytest.mark.asyncio
async def test_session_quota_is_enforced_per_owner_without_blocking_other_users():
    runtime, _ = make_runtime(max_sessions=2, max_sessions_per_owner=1)
    first = await runtime.create_session("issuer::user-1")
    with pytest.raises(BrowserRuntimeError, match="per-owner"):
        await runtime.create_session("issuer::user-1")
    second = await runtime.create_session("issuer::user-2")
    assert first["session_id"] != second["session_id"]
    await runtime.shutdown()
