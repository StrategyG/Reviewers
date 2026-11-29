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

## Production gate
GO only when mandatory requirement coverage is evidenced; isolation/security controls are tested; task recovery and reliability meet thresholds; providers are bounded and audited; asset and release integrity are verified; benchmarks are reproducible; operator/migration/rollback documentation exists; and an explicit release approval is recorded. Otherwise status is NO-GO, BLOCKED, PARTIAL or NOT VERIFIED.
