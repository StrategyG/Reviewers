# Implementation Roadmap — Universal Document Generation MCP V2

**Repository:** StrategyG/Reviewers  
**Branch:** spec-v2-universal-document-mcp  
**Imported specification:** `docs/specification_v2/`  
**Status labels:** PASS = evidenced; PARTIAL = some evidence; BLOCKED = impediment; NOT VERIFIED = insufficient evidence; PLANNED = not yet implemented.

> Roadmap is not implementation proof. Status must be backed by code, tests, and reproducible evidence.

## Phase 0 — Audit and architecture baseline
**PARTIAL**
- [x] Repository baseline and architecture planning.
- [x] Imported specification copy (41 source files: 34 Markdown, 7 JSON).
- [x] JSON parsing and source archive integrity validation.
- [ ] Requirement-to-code-to-test traceability matrix for all V2 requirements.
- [ ] Resolve ambiguous, conflicting, duplicated, or unverifiable requirements.
- [ ] Define baseline threat model, architecture decisions, and scope boundaries.

**Exit gate:** all requirements have unique IDs, priority, target module, acceptance test, and evidence/status.

## Phase 1 — MCP/domain foundation
**PARTIAL**
- [x] FastMCP stdio server baseline and CI package-import check (evidence from existing CI).
- [x] Project persistence and explicit project IDs.
- [ ] Full MCP client interoperability and transport support verification.
- [ ] Authentication, roles, authorization, and multi-tenant isolation.
- [ ] Strict tool schemas, typed errors, cancellation, timeout, idempotency, and correlation IDs.
- [ ] Server lifecycle, configuration, versioning, and compatibility policies.

**Exit gate:** contract tests against multiple compatible clients; malformed requests fail safely; error behavior is deterministic.

## Phase 2 — Sources and requirements
**PARTIAL**
- [x] Text source intake with authority, locator, and SHA-256 provenance.
- [x] Atomic requirement records with origin and priority.
- [x] Inferred requirements marked as proposed.
- [ ] Binary/document extraction and ingestion reliability.
- [ ] Full traceability, resolution, conflict detection, and requirement lifecycle.
- [ ] Source validity, freshness, access restrictions, and provenance retention.

**Exit gate:** requirement and source traceability survives revisions; ingestion errors are explicit.

## Phase 3 — Dynamic document architecture and planning
**PARTIAL**
- [x] Deterministic starter plan and host-assisted custom plan intake.
- [x] Normalized nodes, required headings, acceptance criteria, requirement links, safe paths, and dependency planning baseline.
- [ ] Planning graph completeness, cycles, dependency impact, and validation.
- [ ] Multi-artifact project plans and controlled plan revision.
- [ ] Clarification protocol for missing/conflicting input.
- [ ] Plan snapshot/versioning and approval checkpoints.

**Exit gate:** plan schemas validated, dependencies checked, and plan changes audited.

## Phase 4 — Generation engine
**PARTIAL / NOT PRODUCTION-QUALIFIED**

Implemented and tested baseline:
- [x] Mode-aware generation run contract for `SERVER_MODEL`, `HOST_ASSISTED`, and `DETERMINISTIC_ONLY`; mode and operation are persisted for every run.
- [x] Operations: `GENERATE`, `REVISE`, `EXPAND`, `SUMMARIZE`, `TRANSFORM`, and `AUDIT` for model/host modes; deterministic template, JSON serialization, and CSV serialization operations.
- [x] Frozen context bundle, context SHA-256, source authority labels, untrusted-source instruction, output contract, and configured input/output limits.
- [x] Required Markdown section, JSON parse, CSV header/width, non-empty output, and maximum character validation before draft persistence.
- [x] Immutable DRAFT revision persistence with output SHA-256, generation-run reference, and exact base-revision compare-and-swap for revision operations.
- [x] Persisted run IDs, statuses, error taxonomy, attempt count, checkpoints, explicit cancellation, bounded transient retry, idempotency keys, and interrupted server-run detection/retry.
- [x] Dependency-aware multi-document batch baseline: deterministic topological order, per-document run IDs, downstream wait until upstream revision is APPROVED, and PARTIAL/FAILED reporting.
- [x] Provider-neutral async adapter contract, explicit provider registration, timeout, usage/request metadata, output-token request limit, and cost metadata/budget check.

Remaining Phase 4 work:
- [ ] Production provider adapters and secure provider credential/configuration management. No real provider is registered by default; `SERVER_MODEL` returns `PROVIDER_NOT_CONFIGURED` until an adapter is registered.
- [ ] Durable worker queue/process, worker lease/heartbeat, cancellation of in-flight provider I/O, and multi-process recovery. Current server-model calls execute in the MCP request process; recovery state is single-process and explicit.
- [ ] Full canonical-fact registry/version bundle, per-section long-document generation/outline assembly, selective regeneration, and concurrent execution of independent batch nodes.
- [ ] Pinned schema/template registry, comprehensive format/section policies, reference resolution, and post-validation queue.
- [ ] Provider-enforced token/cost ceilings and real usage/cost accounting; current token limit is passed to adapter and cost is checked against returned metadata.
- [ ] Golden corpus, provider contract/integration tests with a real configured provider, load/failure benchmarks, and end-to-end qualification.

**Exit gate:** not yet met. The current CI proves the implemented test slice only; it does not qualify a real provider, durable worker, complete multi-document canonical pipeline, or production deployment.

## Phase 5 — Canonical state, revisions, and provenance
**PLANNED / NOT VERIFIED**
- [ ] Stable project, document, artifact, and revision identity.
- [ ] Parent revision, rationale, change log, and diff.
- [ ] Claim/input/source provenance and generation trace.
- [ ] Dependency graph and change-impact analysis.
- [ ] Approved checkpoints, rollback, and stale-artifact detection.
- [ ] Conflict handling and revision reconciliation.

**Exit gate:** revision history is auditable and rollback/impact tests pass.

## Phase 6 — Quality and validation gate
**PLANNED / NOT VERIFIED**
- [ ] Structural and format validation.
- [ ] Completeness and semantic consistency validation.
- [ ] Cross-document canonical consistency.
- [ ] Citation/reference verification where applicable.
- [ ] Safety/policy and domain-specific validation.
- [ ] Quality rubric, thresholds, and confidence/uncertainty reporting.
- [ ] Independent validation where practical; do not rely solely on the generator.
- [ ] Configurable human review for high-impact documents.

**Exit gate:** regression/adversarial suite; validation results trace to findings; no fabricated PASS.

## Phase 7 — Provider/model gateway
**PLANNED / NOT VERIFIED**
- [ ] Provider-neutral adapter contracts.
- [ ] Secure credential configuration and redaction.
- [ ] Model routing and fallback policies.
- [ ] Rate limits, timeout, retry/backoff, and circuit breakers.
- [ ] Usage, latency, and cost accounting.
- [ ] Provider outage and error simulation.
- [ ] Optional local/hosted providers supported through adapters.

**Exit gate:** provider contract tests; secrets not logged; failure and fallback states explicit.

## Phase 8 — MCP workflow and external handoff
**PLANNED / NOT VERIFIED**
- [ ] Stable document workflow tools and resources.
- [ ] Artifact export and handoff manifest.
- [ ] Integrations through isolated, permission-scoped adapters.
- [ ] External workflow instructions and progress tracking.
- [ ] Explicit approval gates for consequential or irreversible actions.
- [ ] Handoff receipt/result verification; MCP must not claim external work is complete without evidence.

**Exit gate:** handoff and integration actions auditable, status evidence captured.

## Phase 9 — Security and governance
**PLANNED / NOT VERIFIED**
- [ ] Threat model and attack surface.
- [ ] Authentication, authorization, RBAC, and least privilege.
- [ ] Prompt injection and untrusted source handling.
- [ ] Secret management/redaction and safe configuration.
- [ ] Rate limiting, quotas, and abuse protections.
- [ ] Audit logging, privacy, retention, deletion, and access control.
- [ ] Dependency scanning, SBOM, and security CI.
- [ ] Data isolation and security tests.

**Exit gate:** critical/high security issues remediated or explicitly risk-accepted; evidence and threat model reviewed.

## Phase 10 — Reliability and observability
**PLANNED / NOT VERIFIED**
- [ ] Structured logs, trace/correlation IDs, metrics, and diagnostics.
- [ ] Health/readiness checks.
- [ ] Graceful shutdown, cancellation, and recovery.
- [ ] Persistence, backup, and restore testing where applicable.
- [ ] Resource limits, load testing, and resilience scenarios.
- [ ] Operational runbooks and incident recovery.
- [ ] SLOs and operational thresholds.

**Exit gate:** failure/recovery tests and documented SLO evidence.

## Phase 11 — Evaluation and benchmarks
**PLANNED / NOT VERIFIED**
- [ ] Gold corpus across document types, complexity, and edge cases.
- [ ] Evaluator rubric, calibration, and reproducible test methodology.
- [ ] Requirements coverage and tool contract coverage.
- [ ] Quality regression testing and consistency measurements.
- [ ] Performance/load and cost benchmarks.
- [ ] Adversarial and failure-mode tests.
- [ ] Provider/model comparisons and documented limitations.

**Exit gate:** reproducible results with methodology, sample size, and artifacts; no unsupported benchmark claims.

## Phase 12 — Release and production readiness
**PLANNED / NOT VERIFIED**
- [ ] Packaging and deployment instructions.
- [ ] Installation, configuration, compatibility, and upgrade testing.
- [ ] Migration and rollback procedure.
- [ ] User and operator documentation.
- [ ] Production readiness review and independent audit.
- [ ] Release decision, known limitations, and support plan.

**Exit gate:** production gate passed and release explicitly approved.

## Milestone sequence

| Milestone | Scope | Exit evidence |
|---|---|---|
| M0 | Baseline audit | Traceability matrix |
| M1 | MCP contract | Client contract tests |
| M2 | Requirements/source system | Source and requirement trace tests |
| M3 | Dynamic planning | Plan validation tests |
| M4 | Generation engine | Golden output tests |
| M5 | Revision/provenance | Diff, trace, rollback tests |
| M6 | Quality gate | Validator suite |
| M7 | Provider gateway | Adapter/resilience tests |
| M8 | Handoff/integrations | Verified handoff evidence |
| M9 | Security | Security review/remediation |
| M10 | Reliability | Load/recovery/observability |
| M11 | Evaluation | Reproducible benchmark |
| M12 | Release | Production gate |
| M13 | UACE/UUAB connectivity | Native adapter and site-specific browser end-to-end qualification, security review and artifact evidence |
| M14 | Visual Storyboard & Keyframe Editor | 20-clip storyboard editor E2E; Start/End frame pairing, continuity review, approval and hash-verified export |


## Phase 13 — Universal Agent Connection & Cloud Browser Bridge (UACE/UUAB)
**ADOPTED ROADMAP SCOPE — PARTIALLY IMPLEMENTED / NOT RELEASE-QUALIFIED**

This is a formal product workstream in the Reviewers roadmap, not an optional concept or draft. It provides two governed connection paths:

1. **Native Agent Connectivity (UACE):** connection profiles and adapters for supported API, A2A and MCP endpoints, with capability discovery, authentication, authorization and task handoff.
2. **Reviewers-owned UI Agent Bridge (UUAB):** isolated cloud-browser workers and site-specific UI adapters for user-authorized web applications when no suitable supported API/protocol exists and automation is permitted.

### Current implementation baseline (verified on branch HEAD 469a634)

| Capability slice | Status | Evidence |
|---|---|---|
| Opt-in Playwright Chromium runtime and ephemeral contexts | Implemented | `src/reviewers/browser_runtime.py` |
| Exact-host HTTPS allowlist, GET/HEAD-only requests and WebSocket denial | Implemented | Browser runtime policy and tests |
| Bounded snapshots, screenshots and SHA-256 metadata | Implemented | Browser runtime and unit tests |
| Heuristic UI state detector for login/MFA/CAPTCHA/access-denied/unknown | Implemented | `uuab_browser_detect_state` and CI smoke test |
| OAuth/JWKS-protected browser-only Streamable HTTP entry point | Code implemented; live provider not configured | `src/reviewers/browser_server.py`; mocked JWT/JWKS tests |
| Container image and Chromium startup in hardened CI container | CI smoke test PASS | [Container CI](https://github.com/StrategyG/Reviewers/actions/runs/46245421308) |
| Cloud deployment, external IdP, egress firewall, login handoff, UI actions, durable tasks, artifact collection and site adapters | NOT VERIFIED / NOT IMPLEMENTED | Release gates remain open |

### Required scope
- [ ] Connection registry: profiles, owner/tenant, protocol, endpoint, version, capabilities, health, trust and revocation.
- [ ] Protocol adapter framework: API, A2A and MCP adapters with explicit compatibility contracts.
- [ ] Capability discovery and routing based on verified capability, policy, health, cost and latency.
- [ ] Reviewers-owned cloud browser runtime, isolated browser contexts and bounded worker pool.
- [ ] Session lifecycle: explicit user login handoff, encrypted session state, expiry and revocation; persistent sessions disabled by default.
- [ ] Site adapter framework with versioned selectors, UI-state detector and allowlisted navigation/actions.
- [ ] Asynchronous task lifecycle: create, queue, run, pause, resume, cancel, timeout, block and reconcile.
- [ ] Human-intervention states for authentication, CAPTCHA, MFA, ambiguous UI and consequential actions; no bypass of access controls.
- [ ] Artifact collection, safe download handling, file/type/hash verification, task association and return channel to MCP client.
- [ ] Evidence, audit, checkpoint, retry, recovery, rate-limit handling and browser resource controls.
- [ ] Security: caller authentication, RBAC, tenant/project isolation, domain/action allowlists, prompt-injection defense, secrets redaction and retention policy.
- [ ] First site-specific adapter qualification; Google Flow is a candidate only and must pass technical feasibility, authorization and site-policy review.

### Dependencies
Phase 1 security/identity and MCP contracts; Phase 4 generation/task lifecycle; Phase 7 provider/adapter contracts; Phase 8 external handoff; Phase 9 security/governance; Phase 10 reliability/observability. UACE/UUAB must reuse the general task DAG, worker, evidence, approval and completion engines rather than creating a parallel state authority.

### Acceptance / exit gate
- Authenticated MCP caller can create, test, use and revoke only authorized connections.
- Native protocol adapters pass contract and interoperability tests.
- Browser tasks execute in isolated Reviewers-owned processes; cross-user/session leakage tests pass.
- Domain/action allowlists, user handoff, CAPTCHA/MFA stop states and prompt-injection defenses pass adversarial tests.
- Worker lifecycle, cancellation, timeout, crash recovery, bounded retry and duplicate-submission tests pass.
- Artifacts are captured and verified by file metadata/hash and are bound to the exact task and evidence record.
- The first target site/workflow is qualified against a documented UI version; no universal site compatibility is claimed.
- End-to-end test proves MCP request → authorized connection → task execution → artifact capture → validation → evidence → result returned to the caller.
- Security, privacy, site-policy and operations reviews approve the specific deployment.

**Limitations:** this workstream operates a browser owned by Reviewers. It does not expose ChatGPT's internal Cloud Browser. ChatGPT Free may act as an MCP client only where its actual client/account supports the connection. UI automation is not native A2A and must be reported as UI automation. The feature is formally adopted and **PARTIALLY IMPLEMENTED / NOT SITE-QUALIFIED**. The initial runtime slice does not pass the Phase 13 exit gate.

## Production GO/NO-GO gate

GO only when:
1. Critical requirements are implemented and tested with traceable evidence.
2. Security/privacy review is complete and critical/high issues resolved or formally accepted.
3. Reliability and recovery meet published thresholds.
4. Evaluation/benchmark results are reproducible.
5. Operator, upgrade, migration, and rollback documentation exists.
6. External action claims are supported by verified evidence.

Otherwise report **NO-GO**, **BLOCKED**, **PARTIAL**, or **NOT VERIFIED**.

## Current evidence baseline
- Specification import: **PASS** — validated by import workflow.
- Existing codebase baseline: **PARTIAL** — previous roadmap records FastMCP stdio, persistence, project IDs, source/requirement records, and plan baseline; evidence must be checked against the current HEAD.
- Full V2 implementation: **NOT VERIFIED**.
- Production readiness: **NOT VERIFIED**.



## Autonomous AI-agent execution readiness

The twelve execution capabilities are specified with individual acceptance contracts in [AGENT_EXECUTION_READINESS_ROADMAP.md](AGENT_EXECUTION_READINESS_ROADMAP.md). This is a required execution-readiness layer across planning, generation, orchestration, validation, revision, governance and release.

The required capabilities are: executable dependency-aware planning; real worker execution; deterministic non-AI operations; validation gates for every output; failure-classified bounded retries; checkpoint recovery; evidence-driven revision/repair; dependency-aware consistency checks; persisted evidence; critical-action approval; attributable audit history; and evidence-derived completion.

**This roadmap addition does not claim implementation.** Autonomous execution readiness and production readiness remain NOT VERIFIED until the acceptance contracts pass on the candidate commit.


## Autonomous engine architecture targets

The seven engine groups—Executable Planning, Worker Execution, Validation & Deterministic, Retry & Recovery, Revision & Consistency, Evidence & Audit, and Approval & Completion—are now explicit roadmap targets. Detailed AR-01…AR-12 acceptance contracts and baseline status are defined in [AGENT_EXECUTION_READINESS_ROADMAP.md](AGENT_EXECUTION_READINESS_ROADMAP.md). These are target capabilities; current implementation status remains PARTIAL or NOT VERIFIED as recorded in that document.


## Universal Agent Connection & Cloud Browser Bridge

Roadmap target: **Universal Agent Connection Engine (UACE)** and **Universal UI Agent Bridge (UUAB)**. These enable compatible MCP clients to invoke Reviewers-owned browser infrastructure, connecting to authorized external agent/web interfaces through supported protocols or UI automation. This does not expose ChatGPT internal Cloud Browser. Detailed UACE/UUAB contracts, security controls and qualification tests are in [AGENT_EXECUTION_READINESS_ROADMAP.md](AGENT_EXECUTION_READINESS_ROADMAP.md).

## Universal Agent Connection Engine (UACE) / Universal UI Agent Bridge (UUAB)

Added a dedicated roadmap for connecting external agents and web applications to Reviewers. It defines native API/A2A/MCP adapters and a Reviewers-owned cloud browser path for authorized UI automation when no supported API exists. It includes connection registry, session manager, browser workers, UI state detection, artifact verification, security, task lifecycle and site-specific qualification.

See [UNIVERSAL_AGENT_CONNECTION_ENGINE_ROADMAP.md](UNIVERSAL_AGENT_CONNECTION_ENGINE_ROADMAP.md). The workstream is formally adopted and partially implemented: the initial read-only browser runtime, UI-state detector, OAuth/JWKS resource-server code and hardened CI Chromium smoke test exist. Cloud deployment, native adapters, task workers, login handoff, artifact pipeline and site qualification remain open. It does not provide access to ChatGPT's internal Cloud Browser.


## Phase 14 — Visual Storyboard & Start/End Keyframe Editor
**FORMALLY ADOPTED / PLANNED / NOT IMPLEMENTED**

Build a first-class visual editor so users can organize stories into ordered scenes and clips, then arrange and display an actual Start Keyframe and End Keyframe for each clip.

- [ ] Storyboard workspace with project/sequence selector, ordered scene list and visual clip timeline/strip.
- [ ] Create, rename, duplicate, delete and reorder scenes/clips with deterministic order and confirmation for destructive actions.
- [ ] Per-clip editor showing Start Keyframe and End Keyframe image previews simultaneously, side by side on desktop and responsive on narrow screens.
- [ ] Import/attach/replace/remove keyframe image assets; show actual preview, role, frame/timecode, dimensions, aspect ratio, file size, MIME type and SHA-256.
- [ ] Fit/zoom/pan inspection without changing source image; explicit missing/loading/invalid/stale/rejected/approved states.
- [ ] Separate Start prompt, End prompt, action/motion/transition, camera, duration/timebase and character/environment/prop references.
- [ ] Continuity viewer comparing previous End → current Start and current End → next Start against locked character/environment/prop references.
- [ ] Immutable clip/keyframe revisions, exact-revision approval/rejection and stale propagation after asset/canon changes.
- [ ] Deterministic storyboard JSON manifest, human-readable contact sheet/overview and keyframe asset package with hash verification.
- [ ] UI, API/MCP, accessibility, migration, security, 20-clip performance, reorder, replacement, continuity and export E2E tests.

**Dependencies:** W5 Asset/Storage, W7 Continuity, W8 Independent QC, W9 Revision/Repair, W10 Assembly/Release, W11 MCP/Integrations, W12 Security/Governance and Phase 4 Generation Engine.

**Non-goal for the initial release:** this editor does not imply AI image generation, automatic video interpolation, final video rendering, or lip-sync. It must work with manually imported/existing images first. Optional generation integrations must return actual asset IDs and verified evidence before a keyframe is considered present.

**Execution plan:** B18.1 data model/assets → B18.2 storyboard workspace/timeline → B18.3 Start/End Keyframe viewer → B18.4 continuity/approval → B18.5 manifest/export → B18.6 integration/qualification. Full scope and acceptance criteria: [KEYFRAME_EDITOR_ROADMAP.md](KEYFRAME_EDITOR_ROADMAP.md).

**Exit gate:** a user can create and reorder a sequence of at least 20 clips; every clip displays its exact Start/End Keyframe pair; image metadata and hashes validate; continuity findings bind to exact revisions; approval becomes stale after replacement; deterministic export preserves ordering and both frames; candidate-commit UI/API/security/accessibility/E2E tests pass.

**Current status:** PLANNED / NOT IMPLEMENTED. No storyboard editor or keyframe viewer is claimed to exist until code and acceptance evidence are committed.

