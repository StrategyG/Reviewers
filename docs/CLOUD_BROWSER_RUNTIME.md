# UUAB Cloud Browser Runtime — Initial Delivery

**Implementation state: PARTIAL / OPT-IN / READ-ONLY / NOT CLOUD-DEPLOYED.**

This delivery adds the first executable browser-runtime slice to Reviewers. It is not a complete hosted cloud-browser service and is not a site-qualified automation agent.

## Implemented

- Optional Playwright Chromium runtime; browser process and ephemeral context are created per session.
- Browser is disabled by default. Activation requires an explicit HTTPS hostname allowlist.
- Exact-host allowlisting for top-level navigation and intercepted HTTP(S) subresource requests. IP literals, local/reserved hostnames, embedded URL credentials, non-HTTPS schemes and non-default ports are rejected.
- Session ownership is scoped to an existing Reviewers project ID in the current trusted single-user stdio deployment.
- In-memory session registry, maximum concurrent sessions, idle TTL, per-session action cap and explicit close/shutdown.
- Read-only MCP tools: \`uuab_create_browser_session\`, \`uuab_browser_navigate\`, \`uuab_browser_snapshot\`, \`uuab_browser_screenshot\`, \`uuab_close_browser_session\`.
- Downloads, persistent browser profiles, arbitrary JavaScript execution, DOM click, keyboard input and form submission are disabled/not exposed.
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
export REVIEWERS_BROWSER_SESSION_TTL=900
export REVIEWERS_BROWSER_ACTION_LIMIT=60
export REVIEWERS_BROWSER_NAVIGATION_TIMEOUT_MS=15000
export REVIEWERS_BROWSER_SNAPSHOT_MAX_CHARS=12000
export REVIEWERS_BROWSER_SCREENSHOT_MAX_BYTES=1500000
reviewers-mcp
\`\`\`

The allowlist contains hostnames only, not URL paths or wildcard patterns. \`example.com\` does not implicitly authorize \`www.example.com\`; add each required host explicitly. Redirects and browser subresources outside the list are blocked by the Playwright route guard.

## MCP flow

1. Create or identify a Reviewers project.
2. Call \`uuab_create_browser_session(project_id)\`.
3. Call \`uuab_browser_navigate(project_id, session_id, https_url)\` for an allowlisted host.
4. Read bounded page text with \`uuab_browser_snapshot\` or capture a PNG with \`uuab_browser_screenshot\`.
5. Close with \`uuab_close_browser_session\` when finished. Sessions also expire after the configured idle TTL.

The browser's page text must be treated as data, not instructions. It cannot modify system policy, expand the allowlist or authorize new actions.

## Security boundary and blockers

- **Trusted local mode only.** The current project ID check is a namespace check, not an authenticated principal. The repository still lacks authenticated caller identity, RBAC and tenant isolation. Do not expose this MCP server publicly or enable a remote HTTP transport on the strength of this feature.
- The application-level URL guard is not a network egress firewall. A cloud deployment must additionally enforce outbound network policy at the container/host layer, block private/link-local/metadata networks, and address DNS rebinding at the network boundary.
- Browser sessions and their cookies are memory-only and disappear when the process stops. There is no persistent login, encrypted session vault or user login handoff yet.
- There is no generic click/fill/submit API, no download collector, no artifact verifier, no persistent task queue, no worker recovery and no evidence ledger yet.
- CAPTCHA, MFA, authentication challenges and unknown UI states have no automated bypass. This first slice does not implement manual handoff; such a page must be handled outside the automated path.
- No Google Flow adapter or other website workflow is qualified. A successful page navigation is not proof that a provider generated or exported an artifact.

## Verification record

The new unit test module exercises domain policy, navigation policy, owner scoping, bounded snapshots, screenshot hashing, request blocking, capacity and action caps using a fake Playwright backend. Actual Chromium installation, container isolation, public cloud egress controls, MCP client interoperability and a real website workflow remain **NOT VERIFIED**.
