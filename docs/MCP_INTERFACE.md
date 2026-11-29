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

These tools require `REVIEWERS_BROWSER_ENABLED=1` and a non-empty exact-host `REVIEWERS_BROWSER_ALLOWED_DOMAINS` allowlist.

### Local stdio surface (`reviewers-mcp`)
- `uuab_create_browser_session(project_id)`
- `uuab_browser_navigate(project_id, session_id, url)`
- `uuab_browser_snapshot(project_id, session_id)`
- `uuab_browser_detect_state(project_id, session_id)`
- `uuab_browser_screenshot(project_id, session_id)`
- `uuab_close_browser_session(project_id, session_id)`

### Authenticated Streamable HTTP surface (`reviewers-browser-mcp`)
- `uuab_create_browser_session()`
- `uuab_browser_navigate(session_id, url)`
- `uuab_browser_snapshot(session_id)`
- `uuab_browser_detect_state(session_id)`
- `uuab_browser_screenshot(session_id)`
- `uuab_close_browser_session(session_id)`

The local stdio surface is trusted single-user only; its `project_id` argument is a namespace check, not authorization. The separate HTTP surface derives session ownership from the issuer-qualified subject of a verified OAuth access token. Reviewers does not issue tokens or provide login. The HTTP service still requires a real external identity provider, TLS reverse proxy, network egress controls, deployment hardening and OAuth/MCP client integration tests.

Neither transport currently implements browser login handoff, clicks/forms, downloads, durable task queue/recovery, artifact verification or site qualification. See [CLOUD_BROWSER_RUNTIME.md](CLOUD_BROWSER_RUNTIME.md) for deployment instructions and limitations.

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
