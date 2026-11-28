# Implementation Roadmap

## Phase 0 — Audit and architecture baseline
Audit repository, specs, requirements, risks, data boundaries and traceability. Gate G0: source audit and architecture decisions reviewed.

## Phase 1 — MCP/domain foundation
Implement project/workspace, authorization, persistent IDs, brief revisions, MCP transport and protocol tests. Gate G1: compatible client can connect and project state persists across reconnect; unauthorized access denied.

## Phase 2 — Sources and requirements
Source registry, extraction, authority/provenance, requirement normalization, ambiguity/assumption tracking and traceability. Gate G2: inputs and requirement origins are traceable.

## Phase 3 — Dynamic document architecture
Document metamodel, dynamic plan, dependency graph, cycle/coverage checks, plan versions and approval. Gate G3: schema-valid approved plan without dangling mandatory dependencies or cycles.

## Phase 4 — Generation engine
Templates/schemas, context assembly, provider gateway, all three modes, durable runs, checkpoint/retry and draft revisions. Gate G4: interdependent documents generated with provenance; missing provider configuration fails explicitly.

## Phase 5 — Validation and revision
Deterministic checks, cross-document validation, advisory semantic review, diffs, targeted revisions, impact analysis and approval. Gate G5: seeded defects detected and targeted revisions preserve unaffected revisions.

## Phase 6 — Release/export
Release freeze, renderers, index/registers, manifest, checksums, ZIP safety and export history. Gate G6: portable and integrity-verifiable package.

## Phase 7 — Hardening
Security, multi-client/transport compatibility, job recovery, observability, backup/restore, load and failure testing. Gate G7: critical production gates pass and limitations are recorded.

## MVP
Phases 0–6. Phase 7 is required before production deployment to untrusted or multi-user environments.

## Priority rule
Do not add dashboard, vector DB, agent frameworks or downstream adapters ahead of domain integrity, planning, immutable revisions, validation and export.
