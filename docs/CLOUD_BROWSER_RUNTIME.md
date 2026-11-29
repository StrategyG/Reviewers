# UUAB Cloud Browser Runtime — Initial Delivery

**Implementation state: PARTIAL / OPT-IN / READ-ONLY / NOT CLOUD-DEPLOYED.**

This delivery adds the first executable browser-runtime slice to Reviewers. It is not a complete hosted cloud-browser service and is not a site-qualified automation agent.

## Implemented

- Optional Playwright Chromium runtime; browser process and ephemeral context are created per session.
- Browser is disabled by default. Activation requires an explicit HTTPS hostname allowlist.
- Exact-host allowlisting for top-level navigation and intercepted HTTP(S) subresource requests. Only GET and HEAD HTTP methods are allowed; POST/PUT/PATCH/DELETE and other methods are blocked, including form/network submissions initiated by page scripts. IP literals, local/reserved hostnames, embedded URL credentials, non-HTTPS schemes and non-default ports are rejected.
- In the legacy document MCP stdio surface, sessions are scoped to a project namespace (not an authenticated identity). In the separate browser-only HTTP MCP server, sessions are scoped to an issuer-qualified subject from the verified OAuth access token.
- In-memory session registry, maximum concurrent sessions, per-owner session quota, idle TTL, per-session action cap and explicit close/shutdown.
- Local document-server stdio tools: `uuab_create_browser_session(project_id)`, `uuab_browser_navigate(project_id, session_id, url)`, `uuab_browser_snapshot(project_id, session_id)`, `uuab_browser_detect_state(project_id, session_id)`, `uuab_browser_screenshot(project_id, session_id)`, `uuab_close_browser_session(project_id, session_id)`.
- Browser-only authenticated Streamable HTTP tools: `uuab_create_browser_session()`, `uuab_browser_navigate(session_id, url)`, `uuab_browser_snapshot(session_id)`, `uuab_browser_detect_state(session_id)`, `uuab_browser_screenshot(session_id)`, `uuab_close_browser_session(session_id)`.
- Downloads, persistent browser profiles, arbitrary JavaScript execution, DOM click, keyboard input and explicit form submission are disabled/not exposed. Browser request routing blocks HTTP methods other than GET/HEAD.
- Page text is marked \`UNTRUSTED_WEB_CONTENT\`. Screenshots are bounded PNG payloads with byte count and SHA-256.
- Unit tests use a fake Playwright implementation; they do not claim to prove Chromium runtime or target-site compatibility.

## Install and enable

\`\`\`bash
pip install -e ".[browser,test]"
playwright install chromium
\`\`\`

Set an exact, comma-separated hostname allowlist before starting Reviewers:

\`\`\`bash
export REVIEWERS_BROWSER_ENABLED=1
export REVIEWERS_BROWSER_ALLOWED_DOMAINS="example.com,app.example.com"
export REVIEWERS_BROWSER_MAX_SESSIONS=2
export REVIEWERS_BROWSER_MAX_SESSIONS_PER_OWNER=1
export REVIEWERS_BROWSER_SESSION_TTL=900
export REVIEWERS_BROWSER_ACTION_LIMIT=60
export REVIEWERS_BROWSER_NAVIGATION_TIMEOUT_MS=15000
export REVIEWERS_BROWSER_SNAPSHOT_MAX_CHARS=12000
export REVIEWERS_BROWSER_SCREENSHOT_MAX_BYTES=1500000
reviewers-mcp
\`\`\`

The allowlist contains hostnames only, not URL paths or wildcard patterns. \`example.com\` does not implicitly authorize \`www.example.com\`; add each required host explicitly. Redirects and browser HTTP(S) subresources outside the list are blocked by the Playwright route guard. WebSocket upgrades are blocked entirely in this first read-only slice (Playwright `route_web_socket`), so sites requiring WebSockets are not compatible yet.

## MCP flow

1. Create or identify a Reviewers project.
2. Call \`uuab_create_browser_session(project_id)\`.
3. Call \`uuab_browser_navigate(project_id, session_id, https_url)\` for an allowlisted host.
4. Call `uuab_browser_detect_state` to classify READY, authentication, MFA, CAPTCHA, access-denied or unknown states; stop for user intervention on blocked states.
5. Read bounded page text with `uuab_browser_snapshot` or capture a PNG with `uuab_browser_screenshot`.
6. Close with `uuab_close_browser_session` when finished. Sessions also expire after the configured idle TTL.
5. Close with \`uuab_close_browser_session\` when finished. Sessions also expire after the configured idle TTL.

The UI state detector is heuristic and advisory; it does not prove that the page is safe or that an action is authorized. The browser's page text must be treated as data, not instructions. It cannot modify system policy, expand the allowlist or authorize new actions.

## Security boundary and blockers

- **Legacy project-scoped tools in `reviewers-mcp` are trusted local stdio only.** Its `project_id` check is a namespace check, not caller authorization. Do not expose that document MCP server publicly. The separate `reviewers-browser-mcp` HTTP service uses OAuth authentication, but broad tenant/project RBAC and provider deployment are still incomplete.
- The application-level URL/method guard and WebSocket denial are not a network egress firewall. GET requests can still have side effects on badly designed sites, so read-only mode is a constrained interaction surface, not a guarantee that the remote site is incapable of mutation. A cloud deployment must additionally enforce outbound network policy at the container/host layer, block private/link-local/metadata networks, and address DNS rebinding at the network boundary.
- Browser sessions and their cookies are memory-only and disappear when the process stops. There is no persistent login, encrypted session vault or user login handoff yet.
- There is no generic click/fill/submit API, no download collector, no artifact verifier, no persistent task queue, no worker recovery and no evidence ledger yet.
- CAPTCHA, MFA, authentication challenges and unknown UI states have no automated bypass. This first slice does not implement manual handoff; such a page must be handled outside the automated path.
- No Google Flow adapter or other website workflow is qualified. A successful page navigation is not proof that a provider generated or exported an artifact.


## Dedicated authenticated Streamable HTTP browser MCP server

A separate entry point isolates browser tools from the document-generation MCP surface:

```bash
pip install -e ".[browser,test]"
playwright install chromium

export REVIEWERS_BROWSER_ENABLED=1
export REVIEWERS_BROWSER_ALLOWED_DOMAINS="example.com,app.example.com"
export REVIEWERS_BROWSER_MCP_TRANSPORT=streamable-http
export REVIEWERS_BROWSER_MCP_HOST=0.0.0.0
export REVIEWERS_BROWSER_MCP_PORT=8001

# External OAuth 2.1 Authorization Server / identity provider settings
export REVIEWERS_OAUTH_ISSUER_URL="https://id.example.com/"
export REVIEWERS_OAUTH_JWKS_URL="https://id.example.com/.well-known/jwks.json"
export REVIEWERS_OAUTH_AUDIENCE="https://browser.example.com/mcp"
export REVIEWERS_OAUTH_RESOURCE_URL="https://browser.example.com/mcp"
export REVIEWERS_OAUTH_REQUIRED_SCOPE="uuab:browser"

reviewers-browser-mcp
```

The dedicated endpoint uses the MCP SDK's Streamable HTTP resource-server authorization hooks. It validates RS256 JWT signatures against the configured JWKS, validates issuer/audience/expiration, requires the configured scope (default `uuab:browser`), and binds each browser session to an issuer-qualified token subject. The MCP authorization layer also validates that the token is issued for the configured resource URL. Invalid, expired, wrong-audience, wrong-issuer, or insufficient-scope tokens fail closed.

**Reviewers does not include an OAuth Authorization Server and does not sign users in or issue tokens.** Configure an external provider to issue short-lived access tokens with:
- `iss` equal to `REVIEWERS_OAUTH_ISSUER_URL`;
- `aud` matching `REVIEWERS_OAUTH_AUDIENCE`;
- `sub` as the stable user/service principal ID;
- `scope` containing `uuab:browser`;
- an `exp` expiration claim.

The `resource` URL is the public MCP endpoint, normally ending in `/mcp`, and must match `REVIEWERS_OAUTH_RESOURCE_URL`. The external authorization server must publish a compatible JWKS endpoint with an RSA signing key (`RS256`). The external provider must enforce user consent, token lifetime and client registration. Do not use ID tokens as access tokens.

Use TLS at the reverse proxy/load balancer, restrict inbound access, and enforce outbound network policy at the container/host layer. The application route guard is not a firewall: deployment must block private, link-local and cloud metadata destinations and address DNS rebinding. Do not bind this service directly to the public Internet without those controls.

The dedicated `reviewers-browser-mcp` server exposes only the browser tools. `reviewers-mcp` remains the local document-generation server. The dedicated browser service still has no user login UI, browser login handoff, multi-tenant project RBAC, persistent browser sessions, click/fill/submit actions, task queue/recovery, downloads or artifact verifier. It is an authenticated read-only HTTP entry point, not a production-qualified browser automation product.


## Container deployment

The repository includes `Dockerfile.browser` and `compose.browser.yml`. The Compose profile builds the dedicated browser MCP service, runs it as UID/GID 10001, sets a read-only root filesystem, drops Linux capabilities, enables `no-new-privileges`, limits PIDs/memory/CPU and binds port 8001 to host loopback only.

Copy the example environment file, replace the example issuer, JWKS, audience, resource URL and allowed hostnames, then start the service:

```bash
cp .env.browser.example .env
# Edit .env with values from the external identity provider and chosen public MCP URL.
docker compose -f compose.browser.yml up --build -d
docker compose -f compose.browser.yml logs -f reviewers-browser-mcp
```

The Compose port binding is deliberately `127.0.0.1:8001`; terminate TLS and publish the MCP URL through a reverse proxy on the same host. Do not change the binding to `0.0.0.0` unless equivalent private ingress controls and TLS are supplied by the cloud platform. The container configuration does **not** create a network egress firewall; enforce an outbound hostname/IP policy separately, including cloud metadata, private/link-local address blocks and DNS-rebinding protection. Run one service replica for this in-memory session implementation; multiple replicas require session affinity or a distributed session/worker design that does not yet exist.

**CI-verified container smoke test:** GitHub Actions run [46245421308](https://github.com/StrategyG/Reviewers/actions/runs/46245421308) built the browser image and successfully launched Chromium plus an isolated context inside the non-root container with a read-only root filesystem, `/tmp` tmpfs, bounded shared memory, dropped Linux capabilities and `no-new-privileges`. This verifies image construction and Chromium startup for that commit; it does not prove a cloud deployment. Live OAuth provider integration, TLS reverse-proxy setup, network egress firewall, production resource sizing, multi-replica behavior and target-site workflow remain **NOT VERIFIED**.

## Remote verification boundary

Unit tests validate the JWT verifier using a mocked JWKS client and mocked token decoder; they do not make a live identity-provider request or prove deployment configuration. A real OAuth issuer, registered MCP client, public TLS endpoint, JWKS rotation, token revocation/introspection policy, network egress firewall, container isolation and real-site adapter still require integration and security testing.

## Verification record

The browser unit tests exercise domain policy, navigation policy, owner scoping, bounded snapshots, screenshot hashing, domain/method/WebSocket request blocking, capacity and per-owner/action caps using a fake Playwright backend. GitHub Actions run [46245421330](https://github.com/StrategyG/Reviewers/actions/runs/46245421330) reports 33 tests passing. Run [46245421308](https://github.com/StrategyG/Reviewers/actions/runs/46245421308) builds the image and passes real Chromium launch, isolated-context creation and Playwright UI-state selector/fail-closed smoke checks inside the hardened CI container. This does not verify cloud deployment, cross-tenant adversarial isolation, live OAuth provider interoperability, public egress controls or a real website workflow.
