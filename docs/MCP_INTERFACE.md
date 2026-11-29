# MCP Interface Baseline

Use the official Model Context Protocol specification and the chosen SDK. Validate protocol version negotiation, transport, capabilities, authorization and client compatibility before release. Do not hand-roll protocol envelopes.

## Tools (planned)
- create_project
- update_brief / submit_brief_revision
- register_source / inspect_source
- normalize_requirements / map_requirement
- propose_document_plan / revise_document_plan / approve_plan
- start_document_generation / prepare_generation_task / submit_generated_document
- validate_document_revision / validate_plan / validate_release
- revise_document / analyze_impact
- approve_document_revision / request_changes
- compose_release / export_release

## Resources (planned, read-oriented)
- project overview and exact brief revisions
- source/requirement registers
- exact plan versions
- document index and exact revisions
- validation runs and release manifests

## Prompts (optional)
- analyze_project_brief
- design_document_architecture
- draft_document_from_blueprint
- review_document_completeness
- review_cross_document_consistency
- prepare_targeted_revision
- summarize_release

All operations use explicit IDs; resources enforce authorization. Optional capabilities are negotiated, not assumed. The protocol reference is https://modelcontextprotocol.io/specification.


## Implemented read-only resources
- `udg://projects/{project_id}/overview`
- `udg://projects/{project_id}/plans/{plan_id}`
- `udg://projects/{project_id}/contexts/{context_bundle_id}`
- `udg://projects/{project_id}/documents`

Each resource reads persistent state using explicit IDs and returns a bounded JSON snapshot. Reads do not mutate project state.

## Implemented reusable prompts
- `analyze_project_brief_prompt`
- `draft_document_from_context_prompt`
- `review_document_revision_prompt`

Prompts supply reusable task framing to a compatible MCP host. They do not bypass tool authorization, server-side validation, or approval gates.


## Implemented UUAB read-only browser tools (opt-in, initial slice)

These MCP tools are implemented behind `REVIEWERS_BROWSER_ENABLED=1` and a non-empty exact-host `REVIEWERS_BROWSER_ALLOWED_DOMAINS` allowlist:
- `uuab_create_browser_session(project_id)` — allocate an ephemeral browser process/context scoped to a project.
- `uuab_browser_navigate(project_id, session_id, url)` — navigate to an HTTPS URL whose hostname is explicitly allowlisted.
- `uuab_browser_snapshot(project_id, session_id)` — return bounded page text marked `UNTRUSTED_WEB_CONTENT`.
- Local stdio: `uuab_browser_detect_state(project_id, session_id)` — classify common login/MFA/CAPTCHA/access-denied/unknown states and request human intervention; no bypass.
- Browser-only authenticated HTTP: `uuab_browser_detect_state(session_id)` — same state detector scoped to the verified OAuth subject.
- `uuab_browser_screenshot(project_id, session_id)` — return bounded PNG/base64 and SHA-256 metadata.
- `uuab_close_browser_session(project_id, session_id)` — destroy the session.

The separate `reviewers-browser-mcp` HTTP entry point omits `project_id` from browser tool arguments because the owner is derived from the verified OAuth token subject. See [CLOUD_BROWSER_RUNTIME.md](CLOUD_BROWSER_RUNTIME.md) for the remote signatures and deployment boundary.

The project-scoped tools above remain a **read-only, trusted single-user stdio** surface; project ID scoping is not authorization.

A separate `reviewers-browser-mcp` entry point now exposes equivalent browser operations over authenticated Streamable HTTP. It uses a configured external OAuth 2.1 Authorization Server, validates signed RS256 access tokens through JWKS, requires a stable subject and `uuab:browser` scope, verifies issuer/audience/expiration and validates the token resource URL. Reviewers itself does not issue tokens or provide login. The public service still requires TLS termination, network egress controls, deployment hardening and real OAuth/MCP client integration tests. See [CLOUD_BROWSER_RUNTIME.md](CLOUD_BROWSER_RUNTIME.md).

Neither transport implements browser login handoff, clicks/forms, downloads, task queue/recovery, artifact verification or site qualification.


## Proposed UACE / UUAB capabilities (remaining work NOT IMPLEMENTED)

These tool contracts are proposed for the Universal Agent Connection Engine and Universal UI Agent Bridge. They must be implemented with service-layer authentication, authorization, tenant/project isolation, audit and evidence checks before being exposed to clients.

### Connection management
- `uace_list_connections` — list connections visible to the authenticated caller.
- `uace_create_connection` — create a scoped API/A2A/MCP/UI-browser connection profile.
- `uace_test_connection` — run a bounded health/capability check.
- `uace_discover_capabilities` — return verified capabilities, protocol/version and trust metadata.
- `uace_revoke_connection` — revoke a connection and its associated sessions.

### Browser task management
- `uuab_create_task` — submit a bounded browser task with allowed domains/actions, input references, output contract and timeout.
- `uuab_get_task_status` — retrieve authoritative task status and blockers.
- `uuab_request_user_handoff` — pause for user login or manual approval without collecting passwords in chat.
- `uuab_cancel_task` — cancel a queued or running browser task.
- `uuab_get_artifact` — retrieve metadata/reference for a verified, authorized artifact.
- `uuab_get_evidence` — retrieve task-bound action and artifact evidence.

### Proposed resources
- `uace://connections/{connection_id}`
- `uace://connections/{connection_id}/health`
- `uuab://tasks/{task_id}`
- `uuab://tasks/{task_id}/evidence`
- `uuab://artifacts/{artifact_id}`

### Contract requirements
All IDs are explicit; all reads and mutations enforce caller authorization. Resources never expose passwords, cookies, access tokens or raw session data. A browser task is not reported successful until the artifact is captured and verified. Unknown UI state, CAPTCHA, MFA, access denial or policy restriction must stop the task as BLOCKED/NEEDS_USER; no access-control bypass is permitted.

The browser runtime is hosted and operated by Reviewers. This does not expose ChatGPT's internal Cloud Browser. A compatible ChatGPT MCP client may request Reviewers services only where MCP connectivity is supported for that client/account and the user has authorized the connection. See [UNIVERSAL_AGENT_CONNECTION_ENGINE_ROADMAP.md](UNIVERSAL_AGENT_CONNECTION_ENGINE_ROADMAP.md) for full design and acceptance criteria.
