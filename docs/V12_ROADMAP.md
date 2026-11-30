# V12 Roadmap — Autonomous Document Production Engine

**Goal:** evolve the existing document-generation MCP into a controlled autonomous system that plans, generates, validates, revises, coordinates external providers, and produces evidence-backed release packages.

Status is evidence-driven; roadmap/documentation alone never proves implementation.

## Workstreams and gates

| Workstream | Focus | Gate/evidence |
|---|---|---|
| W0 Audit/requirements | traceability, architecture baseline, risk/decision inventory | requirements IDs mapped to code/tests; tests run |
| W1 Canon/data | schemas, canonical state, provenance, conflict handling | schema/migration/integrity tests |
| W2 Planner | intake, clarifications, dynamic DAG, estimates, plan snapshots | planning fixtures, graph tests |
| W3 Document factory | templates/contracts, multi-document generation, selective regeneration | golden outputs and consistency checks |
| W4 Orchestrator | durable tasks, states, queue, leases, idempotency, retries, cancel/recovery | crash/restart, duplicate, retry and cancellation tests |
| W5 Asset/storage | typed assets, storage, hashes, manifests, deduplication | integrity, path and missing asset tests |
| W6 Provider gateway | capability adapters, routing, budgets, credential protection | adapter contracts and failure simulation |
| W7 Continuity | cross-document/asset consistency, timeline/type contracts | seeded mismatch tests |
| W8 Independent QC | structural, semantic, provenance, safety, domain validation | evidence-backed findings; no false PASS |
| W9 Revision/repair | impact graph, stale marking, scoped repairs, diff, rollback | rollback and canon-preservation tests |
| W10 Assembly/release | package assembly, final gates, immutable releases, receipts | reproducible package/hash verification |
| W11 MCP/integrations | tool/resource contracts, client compatibility, handoff | interoperability and verified handoff |
| W12 Security/governance | identity, RBAC, isolation, prompt injection, path/ZIP safety, privacy | security tests and risk review |
| W13 Operations | observability, SLOs, backup/restore, scaling, runbooks | load/recovery evidence |
| W14 Evaluation | gold corpus, quality/cost/latency, regression | reproducible benchmark |
| W15 Deployment | packaging, migration, rollback, readiness | explicit independent GO/NO-GO |
| W16 UACE/UUAB | Native agent connections and Reviewers-owned browser automation | Initial Playwright runtime, scoped ephemeral sessions, domain/network policy, UI state detection, OAuth/JWKS resource-server code and hardened CI Chromium smoke test are implemented; connection registry, native adapters, durable tasks, login handoff, UI actions, artifact pipeline, cloud deployment and site qualification remain open. Exit gate: full client/adapter E2E, browser isolation/security, artifact verification, site-policy and operational approval. |
| W17 Visual Storyboard & Keyframe Editor | Visual sequence/scene/clip workspace with paired Start/End Keyframe image panels, ordering, metadata, continuity review, exact-revision approval and export | At least 20-clip UI/API E2E; both keyframes visibly paired per clip; asset MIME/dimension/aspect/hash checks; deterministic reordering; continuity and stale-revision tests; export manifest/contact sheet with verified asset hashes |


## Autonomy modes
- **ASSISTED:** system drafts plans/tasks and waits for user action.
- **SUPERVISED:** system runs reversible bounded work; approvals for consequential actions.
- **BOUNDED AUTONOMOUS:** executes only pre-authorized scope, provider allowlist, budget and retry limits; approval remains required for canon-sensitive changes, expanded spending, external actions and release.

## Execution sequence
1. B0 traceability and baseline.
2. B1 atomized requirement mapping and architecture decisions.
3. B2 security model, permission boundaries and safe defaults.
4. B3 schema, canonical-state and provenance gaps.
5. B4 planner and DAG validation.
6. B5 document factory and golden tests.
7. B6 task state machine, queue, durable execution and recovery.
8. B7 asset pipeline and storage.
9. B8 provider gateway.
10. B9 independent validators and evidence.
11. B10 revision impact/repair.
12. B11 assembly/release.
13. B12 MCP interoperability/integrations.
14. B13 security implementation and tests.
15. B14 reliability/operations.
16. B15 evaluation/benchmark.
17. B16 deployment and production approval.
18. B17 UACE/UUAB implementation and site qualification.
19. B18 Visual Storyboard & Start/End Keyframe Editor.

## Production gate
GO only when mandatory requirement coverage is evidenced; isolation/security controls are tested; task recovery and reliability meet thresholds; providers are bounded and audited; asset and release integrity are verified; benchmarks are reproducible; operator/migration/rollback documentation exists; and an explicit release approval is recorded. Otherwise status is NO-GO, BLOCKED, PARTIAL or NOT VERIFIED.


## Autonomous AI-agent execution readiness — mandatory acceptance overlay

The twelve capability contracts and testable exit criteria are maintained in [AGENT_EXECUTION_READINESS_ROADMAP.md](AGENT_EXECUTION_READINESS_ROADMAP.md). These are not optional enhancements: they define the boundary between a document generator and an autonomous execution system.

| Capability | V12 workstream | Required gate |
|---|---|---|
| Planning — executable plan and dependencies | W2 Planner | Typed DAG, dependency validation, immutable plan snapshot and deterministic dry-run |
| Execution — actual worker execution | W4 Orchestrator | Separate worker claims, executes and persists a real task result |
| Determinism — non-AI operations in code | W3/W4 | Golden tests and repeatable outputs/hashes; LLM cannot set authoritative states |
| Validation — every output validated | W8 Independent QC | Exact artifact/revision validation required before downstream use |
| Retry — bounded by failure class | W4/W6 | Retryable/permanent error tests, attempt cap and idempotency |
| Recovery — checkpoint resume | W4/W13 | Crash/restart resumes from last verified checkpoint without duplicate side effects |
| Revision — repair from findings | W9 Revision/Repair | New revision, scoped diff, revalidation and canon protection |
| Consistency — affected documents checked | W7/W9 | Upstream mutation marks transitive descendants stale; release is blocked until revalidated |
| Evidence — results and provenance stored | W8/W10 | Trace from source and plan to exact output hash, validator and approval |
| Approval — critical-action gates | W12/W10 | Authenticated role checks; unauthorized/self-approval denied |
| Audit — every change attributable | W12/W13 | Append-only or tamper-resistant event history with actor, timestamp and correlation ID |
| Completion — no unsupported success claim | W10/W14 | Completion calculated from persisted mandatory task, validation, approval and release evidence |

### Required execution batches

A1 executable planning contract → A2 deterministic operation boundary → A3 real worker execution → A4 universal validation gates → A5 bounded retry and checkpoint recovery → A6 revision repair and consistency propagation → A7 evidence ledger and audit → A8 approval enforcement → A9 evidence-derived completion → A10 autonomous qualification.

Each batch must include implementation, negative and positive tests, test/CI evidence, status update and rollback notes. Detailed dependencies and acceptance tests are defined in the dedicated roadmap.

**Gate:** The label AUTONOMOUS EXECUTION READY is forbidden until all twelve AR-01…AR-12 acceptance contracts pass. PRODUCTION READY additionally requires security, operational, reliability, deployment and independent GO evidence.


## Seven autonomous engine target groups

The twelve AR capability contracts are grouped into seven engines: Executable Planning; Worker Execution; Validation & Deterministic; Retry & Recovery; Revision & Consistency; Evidence & Audit; Approval & Completion. Refer to [AGENT_EXECUTION_READINESS_ROADMAP.md](AGENT_EXECUTION_READINESS_ROADMAP.md) for current baseline and acceptance contracts. These are target capabilities, not implementation claims.


## UACE / UUAB workstream

Add the Universal Agent Connection Engine and Universal UI Agent Bridge as V12 roadmap targets: connection adapters, protocol bridge, capability discovery, scoped browser sessions, cloud browser worker, UI-state detection, task handoff/status, artifact collection/verification, evidence, recovery, human-intervention states and site-policy/security gates. See [AGENT_EXECUTION_READINESS_ROADMAP.md](AGENT_EXECUTION_READINESS_ROADMAP.md). These remain roadmap targets, not verified implementations.

## UACE / UUAB — external agent and browser connectivity

A dedicated workstream now covers **Universal Agent Connection Engine (UACE)** and **Universal UI Agent Bridge (UUAB)**. It supports two explicitly distinct paths: native API/A2A/MCP adapters and Reviewers-owned browser automation for authorized sites that permit it. The roadmap includes ChatGPT-as-MCP-client assumptions, session/login handoff, UI automation, task return channel, artifact capture/verification, policy controls and site-specific qualification.

Detailed design and acceptance criteria: [UNIVERSAL_AGENT_CONNECTION_ENGINE_ROADMAP.md](UNIVERSAL_AGENT_CONNECTION_ENGINE_ROADMAP.md).

Do not equate browser UI automation with native A2A. Do not claim access to ChatGPT's internal Cloud Browser. The workstream is adopted and partially implemented: the initial read-only Playwright runtime, UI-state detector, OAuth/JWKS resource-server code and hardened CI Chromium smoke test exist; live cloud deployment, user handoff, UI actions, persistent task execution, artifacts and site qualification remain incomplete.


## W16 — Universal Agent Connection & Cloud Browser Bridge (UACE/UUAB)
**ADOPTED V12 WORKSTREAM — PARTIALLY IMPLEMENTED / NOT SITE-QUALIFIED**

W16 is an official V12 delivery workstream. It is not an optional draft. Its deliverables are:
- Native API/A2A/MCP connection adapters and versioned capability contracts.
- Connection registry, authenticated caller identity, authorization, health, trust and revocation.
- Reviewers-owned isolated cloud-browser runtime and session lifecycle.
- UI Agent Bridge with site-specific adapters, UI-state detection, action/domain allowlists and explicit user handoff.
- Async browser task lifecycle integrated with the executable task DAG and real worker engine.
- Artifact collector/verifier, task-bound evidence, audit, retry/recovery and result return to the MCP client.
- Security, privacy, site-policy, observability, concurrency and operational controls.
- Qualification of one specific target website/workflow at a time; Google Flow is a candidate subject to feasibility, authorization and applicable policy.

**Dependencies:** W2 Planner, W4 Orchestrator, W6 Provider Gateway/adapter contracts, W11 MCP/integrations, W12 Security, W13 Operations and W8 Independent QC.

**Exit gate:** one compatible MCP client submits an authorized task; Reviewers selects a qualified connection; a real adapter/isolated browser worker executes; task state, artifact and evidence persist; artifact verification passes; status is returned to the client; security and site-policy tests pass. CAPTCHA/MFA/unknown state must stop for human intervention, never be bypassed.

This workstream uses Reviewers-owned browser infrastructure. It does not expose ChatGPT internal Cloud Browser. UI automation is not native A2A. W16 is adopted and **PARTIALLY IMPLEMENTED / NOT SITE-QUALIFIED**. The initial read-only browser runtime does not satisfy the W16 exit gate.


## W17 — Visual Storyboard & Start/End Keyframe Editor
**FORMALLY ADOPTED V12 WORKSTREAM — PLANNED / NOT IMPLEMENTED**

W17 adds a visual production editor that arranges scenes and clips and displays an actual Start Keyframe and End Keyframe pair for every clip.

Deliverables:
- Storyboard project/sequence workspace with ordered scenes and clip timeline.
- Clip create/rename/duplicate/delete and deterministic reorder.
- Side-by-side Start Keyframe and End Keyframe image preview for the selected clip, responsive on smaller screens.
- Image attach/import/replace/remove, zoom/fit/pan and verified metadata (role, asset ID, timecode, dimensions, aspect ratio, MIME, size, SHA-256).
- Separate start/end prompts, action/motion/transition, camera, duration/timebase and character/environment/prop references.
- Previous End → current Start and current End → next Start continuity review.
- Exact-revision approval/rejection and stale propagation after changes.
- Storyboard JSON manifest, human-readable contact sheet and hash-verified asset package.
- Accessible UI controls, APIs/MCP tools, migration/security/E2E/performance tests.

Dependencies: W5 Asset/Storage, W7 Continuity, W8 Independent QC, W9 Revision/Repair, W10 Assembly/Release, W11 MCP/Integrations, W12 Security/Governance and Phase 4 Generation Engine.

Initial release is an asset-arrangement/review editor and must work with imported/existing images. Image generation, video interpolation/rendering and lip-sync are separate future integrations; prompts alone never count as keyframe assets.

Execution batches: B18.1 data model/assets; B18.2 storyboard/timeline workspace; B18.3 keyframe pair editor; B18.4 continuity/approval; B18.5 manifest/export; B18.6 integration/qualification. Full requirements: [KEYFRAME_EDITOR_ROADMAP.md](KEYFRAME_EDITOR_ROADMAP.md).

Exit gate: user can create/reorder at least 20 clips; every clip displays its exact Start/End pair; metadata/hash validation passes; continuity and approval bind to exact revisions; replacing a frame invalidates prior approval; deterministic export preserves order and assets; UI/API/accessibility/security/E2E tests pass.

**Status:** PLANNED / NOT IMPLEMENTED. No editor implementation is implied by roadmap adoption.

