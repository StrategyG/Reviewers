# Status — MVP 0.5.1

- Repository: StrategyG/Reviewers
- Working branch: spec-v2-universal-document-mcp
- Product: universal, domain-neutral, text-document generation MCP server.
- Implemented: project persistence; text source registry; requirements; deterministic and host-assisted dynamic plan intake; MUST requirement coverage gate; plan validation and approval; source-selected immutable context bundles; host-assisted generation submission; immutable revisions; baseline format/blueprint validation; exact-revision approval; release candidate; ZIP export with source/dependency registers, manifest, per-file SHA-256 and archive SHA-256.
- Release/export integration tests: added.
- MCP SDK compatibility: dependency constrained to mcp>=1.30.0,<2.0.0 because this branch uses the FastMCP v1 API.
- GitHub Actions now checks MCP server import before running tests; latest result must be read from Actions.
- Phase 4 generation engine: PARTIALLY IMPLEMENTED. Persisted generation runs, HOST_ASSISTED submission, DETERMINISTIC_ONLY template/JSON/CSV rendering, provider-neutral SERVER_MODEL adapter contract, validation before DRAFT persistence, batch dependency gating, idempotency, bounded retry/cancel and explicit interrupted-run recovery are implemented and covered by focused tests.
- No production provider adapter or secure provider credential/configuration service is registered by default. SERVER_MODEL returns `PROVIDER_NOT_CONFIGURED` until an adapter is registered programmatically; production provider gateway remains NOT COMPLETE.
- Full semantic planning/validation: NOT IMPLEMENTED.
- Document-generation MCP authentication/RBAC and multi-tenant isolation: NOT IMPLEMENTED. The separate browser-only MCP validates OAuth bearer JWTs, but broad application RBAC and tenant/project authorization remain NOT IMPLEMENTED.
- Remote HTTP transport for the document-generation MCP: NOT IMPLEMENTED. A separate browser-only MCP entry point supports OAuth-protected Streamable HTTP, but no live identity provider or cloud deployment is configured.
- MCP resources: overview, exact plan version, context bundle, and documents.
- MCP prompts: brief analysis, context-bound drafting, and exact-revision review.
- Production readiness: NOT VERIFIED.


## V2 execution audit update (2026-11-28)
- Added initial group-level evidence traceability audit: `docs/specification_v2/IMPLEMENTATION_TRACEABILITY_AUDIT.md`.
- Added execution batch plan: `docs/EXECUTION_PLAN.md`.
- Audit found a plan MCP resource defect: `get_document_plan` was referenced by the resource handler but not imported into the MCP server module. The import was corrected and a regression test added for reading the exact plan snapshot.
- Regression CI run 46166435104 completed successfully: MCP import check and pytest suite passed. This is evidence for the plan-resource regression fix only, not for the full V2 system.
- Full V2 implementation and production readiness remain **NOT VERIFIED**.


## Continued execution — Batch 2
- Added operational traceability matrix `docs/specification_v2/GRANULAR_TRACEABILITY_BATCH2.md` (26 grouped requirements; this is not yet one-to-one traceability for every detailed spec requirement).
- Expanded `docs/EXECUTION_PLAN.md` with implementation batches covering security, lifecycle, validation, revision impact, providers, reliability and evaluation.
- Added preliminary `docs/SECURITY_BASELINE.md` threat model and proposed role-permission matrix.
- Security baseline is design-only. Authentication/RBAC, isolation, and other listed controls are not asserted as implemented.
- Production readiness remains **NOT VERIFIED**.


## V12 roadmap continuation — Batch 0
- Added `docs/V12_ROADMAP.md` defining autonomous workstreams, gates, autonomy modes, sequence, and production gate.
- Added `docs/V12_EXECUTION_PLAN.md` with batch order and guardrails.
- Added `docs/V12_BATCH0_TRACEABILITY.md` mapping 27 numbered spec areas and supplemental schemas/contracts to implementation surfaces, evidence expectations, conservative status, and next actions.
- B0 documentation deliverables: **COMPLETE**.
- Atomic requirement mapping and code/test verification: **IN PROGRESS / NOT VERIFIED**.
- Test suite not executed during this documentation batch; no new code implementation is claimed.
- Autonomous execution and production readiness: **NOT VERIFIED**.


## Autonomous AI-agent execution readiness roadmap added
- Added `docs/AGENT_EXECUTION_READINESS_ROADMAP.md` with AR-01…AR-12 capability contracts and acceptance tests.
- Linked the twelve capabilities into `docs/V12_ROADMAP.md`, the general `docs/ROADMAP.md`, and `docs/V12_EXECUTION_PLAN.md`.
- Covered executable dependency-aware planning, real worker execution, deterministic non-AI operations, mandatory validation, bounded retries, checkpoint recovery, revision repair, dependency-aware consistency, persisted evidence, critical-action approval, audit history, and evidence-derived completion.
- This is a roadmap/backlog update only. No capability is newly claimed as implemented by this documentation change.
- Autonomous execution readiness: **NOT VERIFIED**.
- Production readiness: **NOT VERIFIED / NO-GO**.


## Updated baseline and engine grouping
- Recorded current baseline distinctions: deterministic operations and basic validation exist in part; retry/recovery are NOT VERIFIED; revision/dependency/provenance/audit/approval are PARTIAL; evidence-derived completion is NOT IMPLEMENTED / NOT VERIFIED.
- Grouped the capability backlog into seven engines: Executable Planning; Worker Execution; Validation & Deterministic; Retry & Recovery; Revision & Consistency; Evidence & Audit; Approval & Completion.
- Added grouping and baseline assessment to `docs/AGENT_EXECUTION_READINESS_ROADMAP.md`.
- No code implementation is claimed in this update. Autonomous readiness and production remain NOT VERIFIED / NO-GO.


## Universal Agent Connection / Cloud Browser Bridge roadmap added
- Added UACE and UUAB roadmap targets for native protocol and browser UI connection pathways.
- Includes scoped browser sessions, session revocation, policy checks, UI-state detection, task handoff, evidence, artifact verification, recovery, security/privacy, human intervention and site-specific qualification.
- Documentation update only; UACE/UUAB implementation status is NOT VERIFIED.

## UACE / UUAB roadmap addition
- Added `docs/UNIVERSAL_AGENT_CONNECTION_ENGINE_ROADMAP.md` covering native API/A2A/MCP adapters and a Reviewers-owned cloud browser / UI agent bridge.
- Scope includes connection registry, capability discovery, isolated browser runtime, session/login handoff, site adapters, UI state detection, task lifecycle, artifact capture/verification, security, evidence, and site-specific qualification.
- ChatGPT Free is considered only as a compatible MCP client where the actual client/account supports the connection. This does not grant access to ChatGPT's internal Cloud Browser.
- Google Flow is a candidate site workflow only; no live connection or compatibility is claimed. Site automation remains conditional on technical feasibility, authorization and applicable site policy.
- Historical status at initial roadmap adoption: PLANNED. Superseded by the runtime delivery recorded below: **PARTIALLY IMPLEMENTED / NOT CLOUD-DEPLOYED / NOT SITE-QUALIFIED**.
- Production readiness remains **NOT VERIFIED / NO-GO**.

- Added proposed native UACE connection-management and durable browser-task tools to `docs/MCP_INTERFACE.md`; these remain proposals. The initial read-only browser tools listed separately are implemented.



## UACE / UUAB formally adopted into the roadmap

- UACE/UUAB is formally adopted as Phase 13 in `docs/ROADMAP.md`, Workstream W16 in `docs/V12_ROADMAP.md`, and Execution Batch B17 in `docs/V12_EXECUTION_PLAN.md`.
- Scope includes native API/A2A/MCP connection adapters and a separate Reviewers-owned cloud-browser/UI automation path.
- The browser runtime does not expose ChatGPT's internal Cloud Browser. Google Flow remains a candidate only; no site compatibility is claimed.

## UUAB browser runtime — initial code delivery (2026-11-29)
- Added `src/reviewers/browser_runtime.py`: opt-in Playwright Chromium runtime with one ephemeral browser process/context per session, explicit exact-host HTTPS allowlist, blocked off-allowlist HTTP(S) subresource requests, GET/HEAD-only HTTP methods, blocked WebSocket upgrades, session owner scoping, idle TTL, concurrency cap, per-session action cap and explicit shutdown.
- Added read-only MCP tools: `uuab_create_browser_session`, `uuab_browser_navigate`, `uuab_browser_snapshot`, `uuab_browser_detect_state`, `uuab_browser_screenshot`, `uuab_close_browser_session`.
- Added fail-closed UI state detection for `READY`, `NEEDS_USER_AUTH`, `NEEDS_USER_MFA`, `BLOCKED_CAPTCHA`, `BLOCKED_ACCESS_DENIED` and `UNKNOWN_BLOCKED`; challenges are surfaced, not bypassed.
- Added optional `browser` dependency group and `docs/CLOUD_BROWSER_RUNTIME.md` deployment/configuration notes.
- Added fake-Playwright unit tests for domain policy, navigation, session ownership, snapshots, screenshot hash, network route blocking, capacity and action limits.
- Browser is disabled by default. Exact domains must be set in `REVIEWERS_BROWSER_ALLOWED_DOMAINS`.
- **Implemented scope is partial and read-only.** No click/fill/submit, downloads, persistent login, human handoff, queue/worker recovery, artifact verification or site adapter qualification.
- Added a separate `reviewers-browser-mcp` entry point for authenticated Streamable HTTP using an external OAuth 2.1 resource-server trust configuration: RS256/JWKS validation, issuer/audience/expiration, required `uuab:browser` scope, resource URL validation and issuer-qualified session ownership.
- Reviewers does not provide an Authorization Server or sign users in; a separately configured external identity provider must issue access tokens. The OAuth provider, public endpoint, TLS proxy, container egress firewall, JWKS rotation, token revocation policy and site-specific adapter remain NOT CONFIGURED / NOT VERIFIED.
- Unit tests use a fake browser backend and mocked JWT/JWKS verification. Actual Chromium launch and isolated context startup have passed in the hardened non-root/read-only CI container smoke test (run 46245421308). Cloud deployment, live identity-provider integration, network egress firewall, end-to-end remote MCP OAuth client interoperability and real-site compatibility remain **NOT VERIFIED**.
- UACE overall remains PARTIAL / NOT PRODUCTION READY.


## V12 B0 — initial atomic traceability audit (2026-11-29)
- Added `docs/V12_ATOMIC_TRACEABILITY.md`, mapping an initial set of atomic MUST/SHOULD and roadmap acceptance requirements to inspected code and test names.
- Initial slice includes project/source/requirements, plan validation/approval, generation/revision/validation, export/release, MCP interface, and UUAB runtime/security mappings.
- Source and test mappings were inspected; mapped tests were **not freshly executed** in this audit.
- Atomization of all requirements across specs 02–27 and supplemental schemas/contracts remains OPEN.
- Candidate-commit execution evidence remains OPEN; do not treat mapping-only PASS entries as fresh CI PASS.


## Phase 4 — Generation engine implementation (2026-11-29)
- Added `src/reviewers/generation_engine.py` and persistent `generation_runs` / `generation_batches` storage.
- Added explicit modes `SERVER_MODEL`, `HOST_ASSISTED`, `DETERMINISTIC_ONLY` without silent fallback.
- Added document operations `GENERATE`, `REVISE`, `EXPAND`, `SUMMARIZE`, `TRANSFORM`, `AUDIT` for model/host modes; deterministic template, JSON and CSV operations for deterministic mode.
- Added provider-neutral async adapter request/response contracts and explicit provider registry. No production provider is configured by default.
- Added frozen context/output hashes, run ID, task state, checkpoint, attempt budget, typed failures, idempotency, output validation, DRAFT persistence and exact base-revision CAS.
- Added explicit host output submit/get/resume/cancel tools; bounded provider retry and interruption recovery; deterministic-only resume; explicit retry tool for retryable server-model runs.
- Added dependency-aware batch start/advance/get/cancel tools. Downstream nodes require upstream exact revisions to be validated and approved before they start. Batch success means generation drafts are persisted, not approved.
- Added `tests/test_generation_engine.py` covering host, deterministic, fake provider, missing provider, retry, cancellation, context/output limits, idempotency, revision conflict, batch dependency gates and recovery.
- GitHub Actions test run [46271026995](https://github.com/StrategyG/Reviewers/actions/runs/46271026995) passed **50 tests** on final HEAD `3e43e11adf37cdd975ba7cf0a858e88180806de4`; MCP server import passed.
- Full Phase 4 exit gate remains OPEN: production provider and credential management, durable worker queue/leases, multi-process recovery, long-document section assembly/canonical fact registry, concurrent batch scheduling, pinned schema/template registry, full provider-enforced token/cost accounting, golden corpus/load benchmarks and real-provider E2E are NOT VERIFIED.
- Phase 4 status: **PARTIAL / NOT PRODUCTION-QUALIFIED**.


## Phase 14 / V12 W17 — Visual Storyboard & Start/End Keyframe Editor
- Formally adopted as a roadmap workstream on 2026-11-30.
- Scope: storyboard sequence/scene/clip workspace; deterministic clip ordering; per-clip side-by-side Start Keyframe and End Keyframe image viewer; asset attach/replace/inspect; separate prompts and clip metadata; adjacent-clip continuity review; exact-revision approval/stale propagation; storyboard manifest/contact sheet and hash-verified export.
- Initial release uses imported/existing image assets. Image generation, video rendering/interpolation and lip-sync are separate integrations.
- Implementation batch: B18.1–B18.6, documented in docs/V12_EXECUTION_PLAN.md and docs/KEYFRAME_EDITOR_ROADMAP.md.
- Current implementation status: **PLANNED / NOT IMPLEMENTED**. No UI, storyboard data model, keyframe preview or editor behavior is claimed to exist yet.
