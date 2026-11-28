# Implementation Roadmap — Evidence Status

## Phase 0 — Audit and architecture baseline
**Status: PARTIAL.** Repository and prior branch files inspected. Architecture and scope documented. Full requirement-to-code traceability and risk register remain to be completed.

## Phase 1 — MCP/domain foundation
**Status: PARTIAL.** FastMCP stdio adapter, project CRUD, SQLite persistence and explicit project IDs implemented. MCP runtime/client interoperability, authentication, workspace roles and reconnect acceptance remain NOT VERIFIED/not implemented.

## Phase 2 — Sources and requirements
**Status: PARTIAL.** Text source registry with authority labels, locator and SHA-256; requirement registration with origin/priority; inferred requirements remain PROPOSED. Binary extraction, full requirement traceability and human resolution workflow remain outstanding.

## Phase 3 — Dynamic document architecture
**Status: PARTIAL.** Requirement-sensitive starter document plan; duplicate code/path, unsafe path, dangling dependency and cycle checks; plan approval state. A model-backed semantic planner, editable plan nodes, complete document metamodel and full requirement coverage are not implemented.

## Phase 4 — Generation engine
**Status: PARTIAL.** Host-assisted task preparation, explicit source selection, immutable context bundles with hashes, and draft submission as immutable revisions. SERVER_MODEL provider gateway, deterministic renderer mode, asynchronous durable jobs and batch generation are not implemented.

## Phase 5 — Validation and revision
**Status: PARTIAL.** Baseline checks for required Markdown headings, JSON parsing, CSV header/row widths, non-empty body and unresolved NEEDS_INPUT markers. Validation is bound to exact revisions; approval requires PASS. Cross-document semantic validation, citation entailment, change-impact analysis and complete revision-diff UI are outstanding.

## Phase 6 — Release/export
**Status: NOT STARTED.** Release freeze, package renderer, requirement/source/dependency registers, manifest, hashes and ZIP verification remain outstanding.

## Phase 7 — Hardening
**Status: NOT STARTED.** Authentication, tenant isolation, remote transport, multi-client compatibility, backup/restore, load/security testing and production operations remain outstanding.

## Current verification evidence
- Local test command: PYTHONPATH=src pytest -q — 12 passed.
- Syntax command: python -m py_compile src/reviewers/*.py — passed.
- MCP runtime/client integration: NOT VERIFIED.
- GitHub Actions result: check branch workflow after latest commit; do not infer from workflow file existence.

## MVP target
Complete Phases 0–6 with evidence. Production deployment additionally requires Phase 7.

## Priority rule
Do not prioritize dashboards, vector databases, agent frameworks, or domain-specific templates before data integrity, dynamic planning, generation traceability, validation, immutable revisions and export correctness.
