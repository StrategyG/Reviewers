# 19 — Implementation Roadmap & Release Gates

## Phase 0 — Repository and requirement audit

Deliverables: repository audit, requirements traceability, architecture decision records, risk register, implementation plan.

Gate `G0`: source specs inspected, gaps mapped, architecture approved.

## Phase 1 — MCP and domain foundation

Implement MCP server baseline, project/workspace persistence, role model, explicit IDs, project CRUD, brief revisions, health and protocol tests.

Gate `G1`: at least one compatible MCP client connects; project can be created/read/updated across reconnect; unauthorized project access is denied.

## Phase 2 — Source and requirement intelligence

Implement source registry, upload/storage, extraction status, authority labels, source locators, requirement normalization, ambiguity handling and requirement traceability.

Gate `G2`: brief/source/requirement data persists with traceability; missing inputs are explicit.

## Phase 3 — Dynamic document architecture

Implement document metamodel, plan proposal, editable tree, dependency graph, coverage checks, plan versioning and approval.

Gate `G3`: a domain-neutral brief can yield an approved, schema-valid document plan with no dangling mandatory dependency or cycle.

## Phase 4 — Document generation

Implement template/schema registry, context assembly, provider gateway, SERVER_MODEL/HOST_ASSISTED/DETERMINISTIC_ONLY modes, run checkpoints, immutable draft revisions and generation errors.

Gate `G4`: at least three interdependent documents generated and provenance attached; provider-unconfigured state fails explicitly.

## Phase 5 — Validation and revision

Implement deterministic validators, cross-reference and canonical fact checks, semantic advisory review, revisions/diffs, impact analysis and approval binding.

Gate `G5`: seeded defects detected; targeted revision fixes defects without altering unrelated/approved revisions.

## Phase 6 — Release and export

Implement release freeze, package renderers, index/registers/manifest, SHA-256, safe ZIP, integrity verification and export history.

Gate `G6`: exported package is portable, internally consistent, hash-verifiable and immutable.

## Phase 7 — Hardening and compatibility

Security tests, multi-client/transport compatibility, job recovery, observability, backup/restore, load and failure tests.

Gate `G7`: production-readiness report with all critical checks passing and remaining limitations explicit.

## MVP scope

A credible MVP requires Phases 0–6 at minimum. Phase 7 is required before production deployment to untrusted or multi-user environments.

## Prioritization rules

Do not implement optional features ahead of core data integrity, document planning, revision immutability, validation and export reliability. Do not introduce agent frameworks, vector DB, dashboard, or platform-specific adapters unless an explicit requirement warrants them.
