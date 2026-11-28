# Implementation Roadmap — Evidence Status

## Phase 0 — Audit and architecture baseline
**Status: PARTIAL.** Repository and prior branch files inspected. Architecture and scope documented. Full requirement-to-code traceability and risk register remain to be completed.

## Phase 1 — MCP/domain foundation
**Status: PARTIAL.** FastMCP stdio adapter, project CRUD, SQLite persistence and explicit project IDs implemented. MCP runtime/client interoperability, authentication, workspace roles and reconnect acceptance remain NOT VERIFIED/not implemented.

## Phase 2 — Sources and requirements
**Status: PARTIAL.** Text source registry with authority labels, locator and SHA-256; atomic requirement registration with origin/priority; inferred items remain PROPOSED. Binary extraction, full requirement traceability and resolution workflow remain outstanding.

## Phase 3 — Dynamic document architecture
**Status: PARTIAL.** Deterministic starter plan and host-assisted custom plan submission. Plan normalization covers document codes, formats, sections, acceptance criteria, requirement IDs, paths and dependencies. Duplicate/unsafe paths, dangling dependencies and cycles are rejected. Approval is blocked when MUST requirements are unmapped. Model-backed semantic architecture design and full editable plan lifecycle remain outstanding.

## Phase 4 — Generation engine
**Status: PARTIAL.** Host-assisted generation tasks, explicit source selection, immutable context bundles with SHA-256, and draft submission as immutable revisions. SERVER_MODEL provider gateway, deterministic renderer mode, durable asynchronous jobs and batch generation are not implemented.

## Phase 5 — Validation and revision
**Status: PARTIAL.** Baseline checks for Markdown required headings, JSON parsing, CSV header/row widths, non-empty body and NEEDS_INPUT markers. Exact-revision validation and approval are implemented. Cross-document semantic validation, citation entailment and change-impact analysis remain outstanding.

## Phase 6 — Release/export
**Status: NOT STARTED.** Release freeze, package renderer, requirement/source/dependency registers, manifest, checksums and ZIP verification remain outstanding.

## Phase 7 — Hardening
**Status: NOT STARTED.** Authentication, tenant isolation, remote transport, multi-client compatibility, backup/restore, load/security testing and production operations remain outstanding.

## Current verification evidence
- Local test command: PYTHONPATH=src pytest -q — 15 passed.
- Syntax command: python -m py_compile src/reviewers/*.py — passed.
- Previous CI run for MVP 0.3: success.
- CI for current 0.4 commit: pending confirmation.
- MCP runtime/client integration: NOT VERIFIED.

## MVP target
Complete Phases 0–6 with evidence. Production deployment additionally requires Phase 7.

## Priority rule
Do not prioritize dashboards, vector databases, agent frameworks or domain-specific templates before core data integrity, dynamic planning, generation traceability, validation, immutable revisions and export correctness.
