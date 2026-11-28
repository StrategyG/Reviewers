# V2 Implementation Execution Plan

This file defines the next execution batch against the V2 imported specification and existing MVP. Work is evidence-driven and may be re-sequenced if blockers emerge.

## Execution order
1. Requirements traceability matrix and audit evidence.
2. Security gap inventory and safe authentication/authorization model design.
3. MCP tool contract tests and strict input validation.
4. Generation lifecycle improvements (states, idempotency, failure/cancellation).
5. Validation improvements and findings schema.
6. Revision/change-impact model.
7. Provider adapter architecture (without secrets or automatic approval).
8. Observability, resilience, packaging and test coverage.
9. Evaluation harness and production readiness review.

## Batch A — Immediate implementation work
- [ ] Trace every imported specification requirement to current source file, tool/service, tests, or NOT IMPLEMENTED.
- [ ] Add tests for existing workflow invariants and identify gaps.
- [ ] Document risk register and security blockers.
- [ ] Fix highest-priority, low-risk code defects from the audit.
- [ ] Establish CI gates for coverage/quality as evidence, not an arbitrary passing badge.

## Guardrails
- Never change main directly; use branch and PR review.
- Never expose secrets or credentials.
- Do not add remote provider calls until a secure configuration and provider contract are reviewed.
- Do not claim completion of a phase based on documentation alone.
- Each implementation batch must include tests, a changelog, and status update.
- If tool access or CI prevents testing, report BLOCKED and do not infer PASS.


## Batch 2 — Traceability and security baseline
- [x] Create initial operational traceability matrix.
- [ ] Enumerate each individual specification requirement (not only grouped subsystems).
- [ ] Create a threat model covering MCP transport, untrusted source content, project IDs, filesystem paths, authorization, credentials, and external provider actions.
- [ ] Define actor-role-permission matrix.
- [ ] Verify tenant/project isolation tests.

## Batch 3 — Authorization
- [ ] Determine transport/auth model for stdio and future HTTP deployments.
- [ ] Establish identity model and permission checks at service layer, not only tool registration.
- [ ] Ensure actor IDs cannot be self-asserted without authenticated identity.
- [ ] Test unauthorized access to projects, sources, plans, revisions, approvals, and exports.
- [ ] Avoid introducing auth that silently breaks local stdio use; provide explicit configuration and secure defaults.

## Batch 4 — Generation lifecycle
- [ ] Define task states and transition table.
- [ ] Implement durable idempotency keys and retry semantics.
- [ ] Implement cancellation/timeouts and recovery.
- [ ] Add tests for duplicate submission and terminal-state transitions.

## Batch 5 — Semantic validation
- [ ] Validation finding schema and severities.
- [ ] Structural, completeness, cross-document and reference checks.
- [ ] Validator must distinguish unverified claims from pass.
- [ ] Gold fixtures and regression tests.

## Batch 6 — Revision impact
- [ ] Document dependency graph.
- [ ] Mark downstream artifacts stale after source changes.
- [ ] Generate impact report and revision lineage.
- [ ] Test rollback and conflicts.

## Batch 7 — Provider gateway
- [ ] Provider adapter contract and model selection.
- [ ] Secure secrets management and redaction.
- [ ] Usage/time/cost limits, timeout and retries.
- [ ] No provider calls without explicit configuration.

## Batch 8 — Reliability/evaluation/release
- [ ] Structured logs, metrics and trace IDs.
- [ ] backup/restore and load tests.
- [ ] Golden evaluation corpus and reproducible benchmark.
- [ ] Production readiness review, GO/NO-GO evidence.

## Working rules
Every batch is isolated, tested, and documented. No merging into main without review. No unsupported PASS claims.
