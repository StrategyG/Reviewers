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
**PLANNED / NOT VERIFIED**
- [ ] Generate, revise, expand, summarize, transform, and audit document artifacts.
- [ ] Multi-document generation using shared canonical facts.
- [ ] Templates, section policies, and configurable output formats.
- [ ] Generation checkpointing, cancellation, retries, and failure recovery.
- [ ] Output naming, safe paths, artifact metadata, and provenance.
- [ ] Model/token/cost/time/resource limits.
- [ ] Provider-neutral interface and explicit generation state.

**Exit gate:** golden test corpus; outputs conform to formats and constraints; partial failures are not misreported as complete.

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

See [UNIVERSAL_AGENT_CONNECTION_ENGINE_ROADMAP.md](UNIVERSAL_AGENT_CONNECTION_ENGINE_ROADMAP.md). This is a planned workstream, not an implemented feature. It does not provide access to ChatGPT's internal Cloud Browser.
