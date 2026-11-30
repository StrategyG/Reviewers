# V12 Autonomous Execution Plan

## Current batch — B0 Traceability baseline
- [x] Inventory numbered specification areas and supplemental schemas/contracts.
- [x] Create conservative mapping to implementation surface, test evidence and next actions.
- [x] Create initial atomic MUST/SHOULD traceability slice and inspect mapped source/test paths.
- [ ] Expand atomic IDs across specs 02–27 and supplemental schemas/contracts.
- [ ] Execute mapped tests on candidate commit and capture CI evidence.

**Evidence files:** `docs/V12_BATCH0_TRACEABILITY.md`; initial atomic slice `docs/V12_ATOMIC_TRACEABILITY.md` (partial coverage; mapped test names/code inspected but not freshly executed).


## Phase 4 — Generation engine implementation progress (2026-11-29)

Implemented baseline in `src/reviewers/generation_engine.py`, `src/reviewers/core.py`, `src/reviewers/db.py`, and `src/reviewers/server.py`:
- [x] Persisted generation-run and generation-batch records, exact mode/operation, context/output hashes, attempt state, checkpoint, error and output revision references.
- [x] HOST_ASSISTED lifecycle with explicit frozen context and explicit submit tool.
- [x] DETERMINISTIC_ONLY template, JSON and CSV rendering without an LLM.
- [x] SERVER_MODEL provider-neutral async contract and explicit `PROVIDER_NOT_CONFIGURED` failure; no production provider registered by default.
- [x] Output parser/format checks, required Markdown sections, output limits, source/context provenance and DRAFT-only persistence.
- [x] Base-revision compare-and-swap for revision operations, idempotency, cancellation, bounded transient retries and interrupted-run recovery/retry.
- [x] Dependency-aware multi-document batch state machine; downstream generation waits for approved upstream revisions.
- [x] MCP tools for start/submit/get/resume/retry/cancel run and start/advance/get/cancel batch.

Still open:
- [ ] Register and qualify at least one real provider adapter with secure credential configuration and live provider integration tests.
- [ ] Move provider execution to a durable worker queue/process with leases, heartbeats, in-flight cancellation and multi-process recovery.
- [ ] Full canonical fact registry, long-document outline/section assembly, selective regeneration, concurrent independent batch scheduling.
- [ ] Pinned schema/template registry, reference resolution, post-validation queue and complete format policy.
- [ ] Provider-enforced token/cost ceilings, real usage/cost accounting and load/golden-corpus benchmarks.

Evidence: `tests/test_generation_engine.py`; final HEAD CI run [46271026995](https://github.com/StrategyG/Reviewers/actions/runs/46271026995) passed **50 tests** and the MCP server import check on commit `3e43e11adf37cdd975ba7cf0a858e88180806de4`. Phase 4 remains **PARTIAL / NOT PRODUCTION-QUALIFIED**.

## Subsequent batches
- **B1:** atomic requirements, architecture decisions, scope and risk register.
- **B2:** security architecture, identity assumptions, permission matrix, isolation model.
- **B3:** schema/canonical state/provenance and migrations.
- **B4:** planner, DAG completeness, cycle/impact detection.
- **B5:** document generation contracts, golden fixtures and selective regeneration.
- **B6:** durable task execution, state machine, idempotency, retries, cancellation and recovery.
- **B7:** asset storage, typing, manifests and hash/integrity.
- **B8:** provider adapter contracts, routing, budgets, secret handling and circuit breakers.
- **B9:** independent validators and QC evidence registry.
- **B10:** revision impact, targeted repair, stale artifacts and rollback.
- **B11:** assembly, release gates, immutable package and handoff receipts.
- **B12:** MCP contract/client interoperability and integrations.
- **B13:** security controls and adversarial tests.
- **B14:** operations, observability, SLO, backup/restore and load/recovery.
- **B15:** benchmark corpus and reproducible evaluation.
- **B16:** deployment, migration, rollback and independent GO/NO-GO.
- **B17:** formal UACE/UUAB delivery — native API/A2A/MCP adapters, Reviewers-owned cloud-browser runtime, isolated sessions, site-specific UI automation, task lifecycle, artifact verification, security and target-site qualification.

## Guardrails
- Each batch uses a dedicated branch or PR, test evidence, changelog/status update and rollback notes.
- Do not mark work PASS without reproducible evidence.
- Provider calls, external actions, expanded budgets and releases require explicit authorization.
- Preserve immutable approved revisions and canonical facts.
- If a tool/test is unavailable, report BLOCKED or NOT VERIFIED instead of guessing.


## Autonomous execution readiness — required capability backlog

Detailed definitions and acceptance evidence: [AGENT_EXECUTION_READINESS_ROADMAP.md](AGENT_EXECUTION_READINESS_ROADMAP.md).

### A1 — Executable planning
- [ ] Typed task contract: task ID, input/output schemas, dependency IDs, executor capability, constraints, retry class, acceptance checks and approval policy.
- [ ] Reject duplicate IDs, missing dependencies, cycles and invalid task contracts.
- [ ] Persist immutable plan version and provide deterministic dry-run/topological order.

### A2 — Deterministic operation boundary
- [ ] Register non-AI operations as deterministic application services.
- [ ] Prevent LLM output from directly setting authoritative state or bypassing gates.
- [ ] Add golden/repeatability tests for transforms, validators, hashes, state transitions and package generation.

### A3 — Real worker execution
- [ ] Worker claim/lease/heartbeat/result persistence.
- [ ] Execute a real persisted task in a separate worker process.
- [ ] Distinguish accepted/queued from running and completed.

### A4 — Validation gates
- [ ] Register validators by artifact type.
- [ ] Validate exact output hash/revision before downstream consumption.
- [ ] Block dependent tasks and release when mandatory validation is not PASS.

### A5 — Bounded retry and A6 — checkpoint recovery
- [ ] Classify transient, permanent, permission, policy and invalid-input failures.
- [ ] Enforce attempt caps, backoff/jitter and idempotency keys.
- [ ] Persist checkpoints and recover interrupted jobs after worker/process restart.
- [ ] Test duplicate delivery and crash recovery without duplicate side effects.

### A7 — Revision repair and A8 — consistency propagation
- [ ] Convert findings into scoped repair tasks and immutable child revisions.
- [ ] Revalidate every repaired artifact.
- [ ] Maintain transitive impact graph and mark downstream artifacts STALE after upstream changes.
- [ ] Block release until all affected mandatory descendants are current and validated.

### A9 — Evidence and audit
- [ ] Persist source/plan/task/revision/output hashes, executor version, parameters, validator evidence, approvals and timestamps.
- [ ] Emit attributable audit events for all consequential transitions.
- [ ] Test traceability from source to final package and tamper-resistant audit behavior.

### A10 — Approval enforcement
- [ ] Bind approvals to authenticated actor, role, exact action and exact object revision.
- [ ] Deny unauthorized and prohibited self-approval at service layer.
- [ ] Require approval for canon changes, expanded scope/budget, consequential external actions and final release.

### A11 — Evidence-derived completion
- [ ] Compute completion from mandatory task states, artifact hashes, current dependencies, validator PASS results, approvals and release verification.
- [ ] Return PARTIAL/BLOCKED/FAILED/NOT VERIFIED with outstanding evidence rather than claiming success.

### A12 — Autonomous qualification
- [ ] Run a multi-document end-to-end fixture through a separate worker.
- [ ] Inject retryable failure, worker crash, validation defect and upstream change.
- [ ] Verify repair, dependency invalidation, approval denial and evidence-derived completion.
- [ ] Publish candidate-commit CI and production GO/NO-GO record.

No item is marked complete solely because its schema or documentation exists.


## Seven-engine implementation mapping

- Executable Planning Engine: A1 / AR-01.
- Worker Execution Engine: A3 / AR-02.
- Validation & Deterministic Engine: A2–A4 / AR-03–AR-04.
- Retry & Recovery Engine: A5 / AR-05–AR-06.
- Revision & Consistency Engine: A6 / AR-07–AR-08.
- Evidence & Audit Engine: A7 / AR-09, AR-11.
- Approval & Completion Engine: A8–A9 / AR-10, AR-12.
- A10 autonomous qualification validates the integrated system; no engine is marked PASS without evidence.


## UACE / UUAB execution batches

- UACE-01: Connection profiles, adapters and capability manifests.
- UACE-02: Session/authentication and revocation, securely managed.
- UACE-03: Capability discovery and health.
- UACE-04: Protocol/message gateway.
- UACE-05: Delegation, task lifecycle and return channel.
- UUAB-01: Isolated cloud browser runtime.
- UUAB-02: Scoped browser worker and automation.
- UUAB-03: UI state detector.
- UUAB-04: Task contract, domain/action allowlists.
- UUAB-05: Progress, cancel and human-intervention states.
- UUAB-06: Artifact collection and verification.
- UUAB-07: Evidence, checkpoint, retry and recovery.
- UUAB-08: Security, privacy, site policy and prompt-injection tests.
- UUAB-09: End-to-end qualification for specific site/workflows; site-specific qualification only.

Refer to [AGENT_EXECUTION_READINESS_ROADMAP.md](AGENT_EXECUTION_READINESS_ROADMAP.md) for full contracts and acceptance criteria. No implementation completion is implied.

## B17 — Formal V12 workstream: UACE / UUAB implementation

- [ ] UACE-00: feasibility, client/account support assumptions, site policy review, threat model and browser isolation design.
- [ ] UACE-01: connection registry, profile schema, ownership, capability metadata and revocation.
- [ ] UACE-02: native API/A2A/MCP adapter contract and capability/health discovery.
- [ ] UACE-03: Reviewers-owned isolated cloud browser runtime and worker pool.
- [ ] UACE-04: encrypted sessions, explicit user login handoff, expiry and revocation.
- [ ] UACE-05: site adapter framework, UI state detector and allowlisted action contracts.
- [ ] UACE-06: async browser task lifecycle, cancellation, timeout, checkpoint and recovery.
- [ ] UACE-07: artifact collection, file verification, evidence and status return to MCP client.
- [ ] UACE-08: RBAC, domain/action policy, prompt-injection defenses, approval and audit.
- [ ] UACE-09: qualify one site/workflow individually (Google Flow only if technically feasible and permitted).
- [ ] UACE-10: operations, metrics, backpressure, resource limits, retention and runbooks.
- [ ] UACE-11: compatible MCP client and adapter interoperability qualification.

Depends on the general executable planning, real worker, retry/recovery, evidence/audit, authorization and completion engines. Detailed contracts: [UNIVERSAL_AGENT_CONNECTION_ENGINE_ROADMAP.md](UNIVERSAL_AGENT_CONNECTION_ENGINE_ROADMAP.md).



### UUAB implementation progress — 2026-11-29
- [x] Initial opt-in, read-only Playwright browser runtime and MCP session/navigation/snapshot/UI-state/screenshot/close tools added.
- [x] Exact-host HTTPS allowlist, session TTL/capacity/action limits and fake-browser unit tests added.
- [x] Read-only UI state detector for common auth/MFA/CAPTCHA/access-denied/unknown barriers; human-intervention states fail closed.
- [ ] Cloud deployment, authenticated caller identity, RBAC, tenant isolation and network egress policy.
- [ ] User login handoff, safe UI action adapter, durable task worker, cancellation/recovery and evidence.
- [ ] Secure download collection, artifact verification and site-specific E2E qualification.

The checked items are initial implementation slices only; they do not complete UACE-03 or B17 acceptance criteria. Details: [CLOUD_BROWSER_RUNTIME.md](CLOUD_BROWSER_RUNTIME.md).


### UUAB authenticated MCP endpoint progress — 2026-11-29
- [x] Add a separate `reviewers-browser-mcp` entry point for the browser-only MCP surface.
- [x] Add OAuth resource-server JWT verification using a configured RS256 JWKS endpoint, issuer, audience, expiry, stable `sub` and required browser scope.
- [x] Validate the MCP access-token resource against the configured public resource URL.
- [x] Build and launch the non-root browser image with Chromium plus UI-state detector in the hardened read-only CI container smoke test (run 46245421308).
- [ ] Configure and integrate a real external authorization server and register an MCP client.
- [ ] Prove OAuth discovery/authorization/token refresh and authenticated Streamable HTTP E2E against the selected provider.
- [ ] Deploy behind TLS and egress filtering; test container isolation, revocation and JWKS rotation.

The checked items are code and mocked-test deliverables only. Reviewers does not issue OAuth tokens or provide a login page. The remote service is not deployed or production-qualified. See [CLOUD_BROWSER_RUNTIME.md](CLOUD_BROWSER_RUNTIME.md).

### B17 execution rules and release criteria
- [ ] Treat UACE/UUAB as an adopted V12 workstream, not an optional design draft.
- [ ] Reuse the authoritative Reviewers task DAG, worker, identity/RBAC, evidence, approval and completion services.
- [ ] Implement native protocol adapters separately from UI automation adapters; never label browser interaction as native A2A.
- [ ] Host and operate browser sessions in Reviewers infrastructure; do not depend on or claim access to ChatGPT's internal Cloud Browser.
- [ ] Enable one website/workflow only after feasibility, authorization, site-policy review and a documented adapter qualification.
- [ ] Require explicit user handoff for login, CAPTCHA, MFA, unknown UI state and consequential actions; never bypass access controls.
- [ ] Complete B17 only after an MCP client → Reviewers → real adapter/browser worker → verified artifact → persisted evidence → client result E2E test, plus isolation, security, recovery and operations tests.
- [ ] If a website cannot be safely or permissibly automated, mark that adapter BLOCKED and retain a supported manual handoff; do not silently substitute another execution method.

B17 is a formally adopted roadmap scope and is **PARTIALLY IMPLEMENTED / NOT SITE-QUALIFIED**. The implemented browser runtime and authenticated resource-server code do not satisfy all B17 release criteria.


## B18 — Visual Storyboard & Start/End Keyframe Editor (adopted roadmap work)

**Status: PLANNED / NOT IMPLEMENTED.** This is an adopted implementation batch, not a claim that the editor exists.

### B18.1 — Data model and asset references
- [ ] Define storyboard project, sequence, scene, clip, keyframe, continuity link and immutable revision schemas.
- [ ] Reuse typed asset storage; add safe image metadata inspection and SHA-256 verification.
- [ ] Define sequence aspect ratio, frame rate/timebase and dimension/file-size profiles.
- [ ] Add migration, fixture and backwards-compatibility tests.

### B18.2 — Storyboard workspace and timeline
- [ ] Build sequence/scene navigation and visual clip timeline/strip.
- [ ] Add create, rename, duplicate, delete and deterministic reorder operations.
- [ ] Add incomplete, invalid, review, approved and stale keyframe pair indicators.
- [ ] Add accessible keyboard reorder controls and explicit loading/empty/error states.

### B18.3 — Start/End Keyframe editor
- [ ] Display actual Start and End Keyframe images side by side for the selected clip.
- [ ] Add responsive stacked view, fit, zoom, pan and image metadata inspection.
- [ ] Add import/attach/replace/remove with stable asset-role binding.
- [ ] Store separate start/end prompts, motion/transition, camera, duration and timebase.

### B18.4 — Continuity review and approvals
- [ ] Compare previous End → current Start and current End → next Start.
- [ ] Check character/environment/prop locks and record review findings.
- [ ] Bind approval to exact clip/keyframe revisions; replacing an approved frame marks impacted continuity stale.
- [ ] Keep AI similarity checks advisory; no automatic self-approval.

### B18.5 — Manifest and export
- [ ] Produce deterministic storyboard JSON and human-readable contact sheet.
- [ ] Export referenced keyframe assets with stable paths and SHA-256 manifest.
- [ ] Test missing, altered, duplicate and unreferenced assets plus round-trip import/export.

### B18.6 — Integration and qualification
- [ ] Link clips to Phase 4 generation runs without treating prompt text as generated image evidence.
- [ ] Add MCP/API and UI end-to-end tests.
- [ ] Test at least 20 clips, reorder, replacement, stale propagation, recovery and export.
- [ ] Publish candidate-commit evidence and feature GO/NO-GO.

**Dependencies:** W5 Asset/Storage, W7 Continuity, W8 Independent QC, W9 Revision/Repair, W10 Assembly/Release, W11 MCP/Integrations, W12 Security/Governance and Phase 4 Generation Engine.

**Exit gate:** actual Start/End images display for every clip; assets and hashes validate; ordering persists deterministically; continuity and approval are revision-bound; export includes exact frame assets; all UI/API/accessibility/security/E2E tests pass.

Full scope: [KEYFRAME_EDITOR_ROADMAP.md](KEYFRAME_EDITOR_ROADMAP.md).

