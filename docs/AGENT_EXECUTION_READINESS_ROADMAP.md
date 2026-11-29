# Autonomous AI-Agent Execution Readiness Roadmap

**Product:** Universal Document Generation MCP / Reviewers  
**Branch:** `spec-v2-universal-document-mcp`  
**Purpose:** define the engineering work and objective acceptance gates required before an AI agent can execute document-production workflows autonomously and safely.

> This is a roadmap and acceptance contract, not evidence that the capabilities are already implemented. A capability becomes PASS only when code, automated tests, runtime evidence, and audit records demonstrate the behavior.

## Readiness objective

An AI agent must be able to submit a bounded project request, receive an executable plan, execute work through real workers, validate every produced artifact, recover from transient failures, repair affected outputs, obtain required approvals, and report completion only from persisted evidence.

The agent is a planner/decision-maker within granted scope. The application remains the authority for state transitions, deterministic operations, validation gates, permissions, evidence, and completion status.

## Capability roadmap and acceptance contracts

| ID | Capability | Required application behavior | Minimum acceptance evidence | Baseline |
|---|---|---|---|---|
| AR-01 | Planning | Produce an executable directed acyclic graph (DAG) of typed tasks. Each node declares stable task ID, objective, input references/schema, output contract, dependencies, executor/provider capability, constraints, retry class, acceptance checks and approval requirements. Validate missing/duplicate IDs, dangling edges, cycles and impossible dependencies before execution. | Planning fixtures; graph/schema negative tests; dry-run showing valid topological execution order; persisted immutable plan version. | PARTIAL — plan nodes/dependencies exist; full executable task contract and dry-run evidence not established. |
| AR-02 | Execution | A real worker must claim and execute queued work, load the exact task/context snapshot, invoke the configured executor, persist outputs and state transitions, and acknowledge completion. Enqueueing a job or returning a job ID is not execution evidence. | Worker integration test proving claim → execute → persist output → terminal state; worker logs and persisted result; test with worker process separate from API/MCP process. | NOT VERIFIED — worker execution against the current target branch must be demonstrated end-to-end. |
| AR-03 | Determinism | Route non-AI operations to deterministic code: schema validation, path normalization, dependency ordering, hashing, manifest generation, state transitions, authorization checks and package assembly. Mark model-generated steps explicitly as nondeterministic and record model/provider, prompt/template version and generation parameters. | Golden tests for deterministic functions; repeated run with identical inputs yields identical outputs/hashes; tests prove LLM output cannot directly set authoritative state or override deterministic gates. | PARTIAL — several deterministic validators and exporters exist; comprehensive separation and repeatability evidence absent. |
| AR-04 | Validation | Every generated or transformed artifact must pass the validators registered for its type before downstream tasks can consume it. Validation returns structured findings with rule ID, severity, artifact/revision, evidence locator, expected condition and actual result. FAIL/BLOCKED/NOT VERIFIED must prevent dependent execution where validation is mandatory. | Tests for each output type; seeded invalid artifact is blocked; downstream task cannot start before required PASS; validation record references exact artifact hash and validator version. | PARTIAL — baseline document validation exists; universal artifact gate and semantic validator coverage absent. |
| AR-05 | Retry | Retry only classified transient/retryable failures. Define maximum attempts, exponential backoff with jitter, per-provider rate-limit handling, timeout, idempotency key and terminal error classes. Never retry permanent schema, policy, permission or invalid-input failures blindly. | Tests for retryable vs permanent errors, maximum attempts, jitter/backoff bounds, duplicate delivery and idempotency; exhausted jobs move to a visible terminal/dead-letter state. | NOT VERIFIED — bounded retries and classifications need runtime evidence. |
| AR-06 | Recovery | Persist durable checkpoints after completed stages and immutable outputs. On process/worker restart, resume from the last verified checkpoint, reconcile leases and avoid repeating completed non-idempotent side effects. Interrupted work must be distinguishable from failed work. | Crash-injection tests at each stage; restart resumes correctly; no duplicate artifacts/side effects; checkpoint references and hashes are persisted. | NOT VERIFIED — durable crash/restart recovery has not been demonstrated. |
| AR-07 | Revision and repair | Convert validator findings into bounded repair tasks against the affected artifact/revision. Preserve parent revision, diff, rationale and canon/constraint references. Revalidate repaired output. Changes to approved canonical content require explicit approval; the repair agent cannot silently rewrite unrelated documents. | Seeded defect repaired in a new revision; diff and parent linkage verified; mandatory validators re-run; unrelated documents remain unchanged; approved canon change is blocked pending approval. | PARTIAL — revision workflow exists; evidence-backed automatic repair loop is not established. |
| AR-08 | Consistency | Maintain canonical facts and a dependency/impact graph. When a source or upstream artifact changes, compute transitive affected documents, mark them STALE, and schedule only required rechecks/regeneration. Detect contradictions across dependent outputs, IDs, references, versions and shared constraints. | Tests mutate an upstream source and verify all and only affected descendants become stale; contradiction fixtures are detected; downstream release is blocked while mandatory artifacts are stale. | PARTIAL — dependencies and revisions exist; transitive invalidation and cross-document semantic consistency are not established. |
| AR-09 | Evidence | Persist evidence for every consequential task and artifact: input/source IDs and hashes, plan/task/revision IDs, executor/provider and version, parameters, timestamps, output hashes, validator results, approvals, retries and failure details. Evidence must be queryable and bound to the exact revision/output. | Evidence schema and migration; end-to-end test traces a final artifact back to source, plan, task, generation, validation and approval; missing evidence blocks release. | PARTIAL — provenance/hash/audit foundations exist; complete end-to-end evidence chain not established. |
| AR-10 | Approval | Enforce approval gates in the service layer for critical actions: changing approved canon, changing scope/budget, enabling a provider/external integration, consequential external actions, and final release. Approval is tied to actor identity, role, object revision, requested action and rationale. The agent cannot approve its own restricted action. | Permission matrix tests; unauthorized and self-approval attempts denied; approval bound to exact revision/action; release blocked without required approvals. | NOT IMPLEMENTED / NOT VERIFIED — proposed policy exists; authenticated service-layer enforcement not established. |
| AR-11 | Audit | Record append-only audit events for state changes and consequential reads/actions as policy requires. Include actor/service identity, action, target, before/after state or hashes, timestamp, correlation ID, rationale and evidence references. Audit storage must resist silent mutation/deletion by ordinary application roles. | Tests prove every state transition emits an event, sequence/order is preserved, actor and correlation IDs are present, and ordinary roles cannot rewrite/delete audit history. | PARTIAL — audit records exist; append-only guarantees, coverage and tamper-resistance are not established. |
| AR-12 | Completion | Calculate completion from authoritative persisted state, never from an LLM statement. A project/episode is complete only when every mandatory task is terminal-success, every required artifact exists and matches its hash, every mandatory validator is PASS, all dependencies are current, approvals are present, and release/package verification succeeds. Otherwise report PARTIAL, BLOCKED, FAILED or NOT VERIFIED with outstanding items. | Negative tests for missing output, failed validator, stale dependency, absent approval, unfinished task and hash mismatch; positive end-to-end test produces a verified completion manifest and release receipt. | NOT IMPLEMENTED / NOT VERIFIED — no full evidence-derived completion evaluator demonstrated. |

## Required system invariants

1. **Plan-before-execute:** workers execute only a persisted, validated and approved plan version.
2. **No phantom execution:** a queued or accepted task is not reported as executed until a worker result is persisted.
3. **No LLM authority over state:** model text cannot mark tasks APPROVED, VALIDATED, RELEASED or COMPLETE.
4. **Validate-before-depend:** mandatory downstream work cannot consume an artifact without the required validation result for its exact hash/revision.
5. **Bounded retries:** retry limits and classifications are enforced by code, not model discretion.
6. **Checkpointed recovery:** restart behavior is derived from persisted checkpoints and idempotency records.
7. **Scoped repair:** repairs create new revisions and preserve prior approved revisions.
8. **Change propagation:** upstream changes invalidate or recheck all affected mandatory descendants.
9. **Evidence-bound claims:** every PASS/APPROVED/RELEASED/COMPLETE status links to machine-verifiable evidence.
10. **Approval separation:** agents cannot bypass or impersonate required approvers.
11. **Append-only audit:** consequential state transitions are attributable and reviewable.
12. **Truthful completion:** missing evidence means NOT VERIFIED, never implicit success.

## Implementation sequence and dependencies

| Batch | Scope | Depends on | Deliverables | Exit gate |
|---|---|---|---|---|
| A1 | Executable planning contract (AR-01) | Canonical IDs and schema baseline | Typed task schema, DAG validator, dry-run planner, immutable plan snapshots | Valid plans execute in deterministic topological order; invalid graphs are rejected. |
| A2 | Deterministic operation boundary (AR-03) | A1 | Deterministic service contracts; explicit AI/non-AI operation registry | Golden tests and repeated identical-input hash tests pass. |
| A3 | Worker execution (AR-02) | A1, A2 | Worker claim/lease/heartbeat/result persistence and job state transitions | Separate worker process completes a real persisted task end-to-end. |
| A4 | Validation gates (AR-04) | A1–A3 | Artifact-type validator registry and downstream gate enforcement | Seeded invalid artifact cannot advance to dependent task or release. |
| A5 | Retry and recovery (AR-05, AR-06) | A3 | Error taxonomy, idempotency, retry policy, checkpoints, lease recovery | Crash/restart, duplicate delivery and retry-exhaustion tests pass. |
| A6 | Revision repair and consistency (AR-07, AR-08) | A4, A5 | Finding-to-repair workflow, impact graph, stale marking and selective revalidation | Defect is repaired in a new revision; affected descendants are rechecked; unrelated artifacts remain unchanged. |
| A7 | Evidence and audit (AR-09, AR-11) | A1–A6 | Evidence ledger, correlation IDs, append-only audit strategy and query API | Complete trace from source to released artifact; audit coverage tests pass. |
| A8 | Approval enforcement (AR-10) | Security identity/RBAC baseline, A7 | Service-layer authorization and approval policy enforcement | Negative authorization/self-approval tests pass; required approval blocks action. |
| A9 | Evidence-derived completion (AR-12) | A4–A8 | Completion evaluator, outstanding-work report, verified completion manifest | Positive and negative end-to-end acceptance suite passes. |
| A10 | Autonomous production qualification | A1–A9 | Evaluation corpus, fault injection, security/reliability evidence, runbooks | Independent production GO decision; otherwise NO-GO with explicit blockers. |

## Cross-workstream mapping

- V12 Planner (W2): AR-01.
- V12 Document Factory (W3): AR-03, AR-04, AR-07, AR-08.
- V12 Orchestrator (W4): AR-02, AR-05, AR-06.
- V12 Provider Gateway (W6): AR-03, AR-05, AR-10.
- V12 Continuity (W7): AR-08.
- V12 Independent QC (W8): AR-04, AR-09.
- V12 Revision/Repair (W9): AR-07, AR-08.
- V12 Assembly/Release (W10): AR-09, AR-10, AR-12.
- V12 MCP/Integrations (W11): AR-01, AR-02, AR-10, AR-12.
- V12 Security/Governance (W12): AR-10, AR-11.
- V12 Operations (W13): AR-02, AR-05, AR-06, AR-11.
- V12 Evaluation (W14): all AR-01…AR-12.

## Definition of Autonomous Execution Ready

The system may be labeled **AUTONOMOUS EXECUTION READY** only when:
- AR-01 through AR-12 each have implementation evidence and passing acceptance tests.
- A multi-document end-to-end fixture executes through a separate worker process.
- At least one injected transient failure is retried within policy and one worker crash resumes from a verified checkpoint.
- At least one seeded document defect is repaired through a new revision and validated.
- An upstream change marks affected descendants stale and prevents release until revalidated.
- A critical action is denied without required approval and succeeds only with authenticated approval.
- A final completion report is generated from persisted evidence and includes output hashes and release receipt.
- CI runs the acceptance suite on the exact candidate commit.

This readiness label is separate from **PRODUCTION READY**. Production additionally requires security review, operational SLOs, backup/restore, load testing, deployment/rollback evidence and an explicit GO decision.

## Current status

All twelve capabilities are **roadmap requirements** in this document. This roadmap update does not implement them. Their baseline status is recorded individually in the capability table; the overall autonomous execution and production readiness status remains **NOT VERIFIED / NO-GO** until acceptance evidence exists.


## Updated baseline assessment from repository review

This subsection records the latest baseline assessment and must not be interpreted as completion evidence.

| Capability | Current baseline | Roadmap gap |
|---|---|---|
| Determinism | PARTIAL — deterministic operations exist | Expand deterministic boundaries, golden/repeatability tests and explicit authority separation. |
| Validation | PARTIAL — basic validation exists | Universal artifact gates and semantic validation are incomplete. |
| Retry | NOT VERIFIED | Failure taxonomy, bounded retry behavior, idempotency and exhaustion behavior require tests. |
| Recovery | NOT VERIFIED | Durable checkpoints and crash/restart recovery require implementation and fault-injection evidence. |
| Revision | PARTIAL — revision workflow exists | Finding-driven automated repair, scoped revision, revalidation and canon protections require evidence. |
| Consistency | PARTIAL — dependency structure exists | Transitive impact detection, stale marking, contradiction checks and release blocking require implementation/evidence. |
| Evidence | PARTIAL — hash/provenance foundations exist | Complete trace from source and plan to task, output, validation, approval and release must be persisted and verifiable. |
| Approval | PARTIAL — document approval exists | Authenticated RBAC, separation of duties, exact revision/action binding and service-layer enforcement are not established. |
| Audit | PARTIAL — basic audit exists | Complete transition coverage, append-only/tamper-resistance and attribution must be proven. |
| Completion | NOT IMPLEMENTED / NOT VERIFIED | Evidence-derived completion evaluator and truthful incomplete-state reporting must be implemented. |

## Engine-level roadmap grouping

The individual AR contracts are grouped into seven implementation engines to simplify execution planning while preserving AR-level traceability:

1. **Executable Planning Engine** — AR-01; create a persisted executable task DAG with dependencies, typed contracts, deterministic dry-run and plan validation.
2. **Worker Execution Engine** — AR-02; execute real tasks through workers and persist authoritative outputs and state.
3. **Validation & Deterministic Engine** — AR-03, AR-04; deterministic non-AI operations, repeatability checks and universal output gates.
4. **Retry & Recovery Engine** — AR-05, AR-06; failure-classified bounded retries, idempotency, checkpoints and crash recovery.
5. **Revision & Consistency Engine** — AR-07, AR-08; repair findings in new revisions and propagate changes through impacted dependencies.
6. **Evidence & Audit Engine** — AR-09, AR-11; evidence chain, provenance, attributable event ledger and integrity safeguards.
7. **Approval & Completion Engine** — AR-10, AR-12; critical-action gates, separation of duties and completion computed solely from verified evidence.

The seven engines are grouping labels, not seven newly implemented subsystems. Their acceptance is determined by the underlying AR contracts and test evidence.


## Universal Agent Connection Engine (UACE) and Universal UI Agent Bridge (UUAB)

### Goal
Allow an MCP client (including free-tier clients where MCP/tool connection is supported) to request tasks that Reviewers executes through its own isolated browser runtime. This does **not** grant access to ChatGPT's internal Cloud Browser. Reviewers owns browser infrastructure, session security, execution and evidence.

### Connection paths
- **Native/protocol connection:** API, supported A2A protocol, or connector endpoint where available.
- **Universal UI Agent Bridge:** browser automation or computer-use against a user-authorized web UI when no supported API/protocol is available and the site permits such automation.

### UACE capability backlog
- UACE-01 Connection profiles, adapters and capability manifests.
- UACE-02 Authentication/session provisioning, secure credential handling, session encryption and revocation.
- UACE-03 Capability discovery, health checks, endpoint/UI capability checks.
- UACE-04 Protocol gateway and message/task bridge.
- UACE-05 Task handoff, lifecycle, asynchronous status and return channel.
- UACE-06 Permission-scoped sessions, isolated browser contexts and tenant isolation.
- UACE-07 Connection telemetry, trace IDs and audit events.

### UUAB / Cloud Browser backlog
- UUAB-01 Cloud browser runtime with isolated, disposable or explicitly persistent sessions.
- UUAB-02 Browser worker and approved automation library/driver.
- UUAB-03 UI state detector: login, loading, generation, error, result and ambiguous states.
- UUAB-04 Browser task contract: steps, allowed domains, action policy, timeout and expected evidence.
- UUAB-05 Human-readable progress and safe interruption/cancellation.
- UUAB-06 Artifact collector: user-authorized download/capture and storage.
- UUAB-07 Artifact verification: file existence, hash, format, metadata and task association.
- UUAB-08 Screenshots/DOM snapshots and event evidence with privacy minimization.
- UUAB-09 Checkpoint/recovery, reconciliation and bounded retries.
- UUAB-10 Human approval gates for login handoff, external submissions, purchases, destructive actions, and other consequential actions.
- UUAB-11 Prompt-injection and hostile-page defenses: treat page content as untrusted, prohibit page instructions from changing Reviewers policies, credentials or task scope.
- UUAB-12 Policy and site-permission compliance checks; block automation where prohibited, CAPTCHA or access controls must not be bypassed, and require manual intervention where appropriate.

### Example: client -> Reviewers -> Google Flow UI
1. MCP client sends a video-generation task with approved prompt, inputs and constraints.
2. Reviewers creates a task and scoped execution plan.
3. UACE checks connection profile and availability; UUAB checks site and policy eligibility.
4. Browser worker uses an authorized session and performs only contract-scoped actions.
5. Worker monitors UI states; ambiguous state, CAPTCHA, unexpected login or policy block stops execution and returns BLOCKED/NEEDS_USER.
6. Result is collected only when available through the UI; artifact is verified and stored.
7. Evidence and status are returned to MCP client. A UI success indication alone is not sufficient proof of a valid artifact.

### Security, privacy and operational constraints
- Browser sessions are isolated, least-privilege and revocable; secrets never enter task prompts, logs or artifact evidence.
- User-provided login/authorization is required; no credential theft, session hijacking, CAPTCHA bypass or evasion of access controls.
- Browser content is untrusted input and cannot override system policy, task scope, approvals or validator rules.
- Domain allowlist, action allowlist, timeouts, resource limits, download restrictions and safe output handling are mandatory.
- External service terms, user quotas, availability, and UI changes may constrain automation; no compatibility or success guarantees.
- UI automation is less reliable than a supported API/protocol and must expose BLOCKED, RETRYABLE, FAILED and NOT VERIFIED outcomes.
- Persistent browser sessions require explicit user consent and secure storage; prefer short-lived isolated sessions.

### Acceptance criteria
- Connection creation, health check, disconnect and revocation are tested.
- Browser sessions are isolated across users/tasks; secrets are absent from logs/evidence.
- Allowed and denied action-policy tests pass; page-injected instructions cannot expand scope.
- UI state transitions are tested using mocked/fault-injected scenarios.
- Timeout, cancellation, crash/recovery, duplicate task and retry exhaustion are tested.
- Artifact verification tests reject missing, wrong-task, malformed or unverified outputs.
- Human-intervention states are handled without bypassing CAPTCHA or authentication barriers.
- End-to-end evidence ties client request, task, browser session (opaque ID), actions, output hash, validation and status.
- Integration is labeled qualified only for individually tested sites and workflows; no universal browser compatibility claim.

### Status
UACE/UUAB are ROADMAP TARGETS, not currently implemented or qualified by this documentation update. ChatGPT Free access to internal ChatGPT Cloud Browser is not implied; a compatible MCP client may invoke Reviewers-owned browser infrastructure subject to client MCP support, connection availability, authorization and site policy.

## UACE / UUAB detailed design

The previously listed UACE/UUAB target now has a dedicated implementation roadmap: [UNIVERSAL_AGENT_CONNECTION_ENGINE_ROADMAP.md](UNIVERSAL_AGENT_CONNECTION_ENGINE_ROADMAP.md). The document defines native API/A2A/MCP connections separately from UI browser automation, and provides connection profiles, browser task contracts, session/task lifecycle, proposed MCP tools, security/privacy controls, reliability requirements, implementation phases and acceptance gates.

The connection layer is a Reviewers-owned service. It does not expose ChatGPT's internal Cloud Browser and does not make an arbitrary website a native A2A agent. Site compatibility must be qualified one workflow at a time.
