# Implementation MVP 0.4

A domain-neutral, text-only MCP server MVP. MCP protocol handling is separated from domain services. The implemented generation handoff is host-assisted; the server does not claim to run model inference itself.

## Run

    python -m venv .venv
    . .venv/bin/activate
    pip install -e '.[test]'
    reviewers-mcp

The server uses stdio transport and SQLite. Set REVIEWERS_DB to choose the database file.

## Implemented
- Project create/list/read with persistent state.
- Text source registry with authority labels, locator and SHA-256.
- Atomic requirement registration; inferred requirements remain proposed.
- Requirement-sensitive deterministic starter plan.
- Host-proposed dynamic plan intake: accepts nodes/document_nodes, normalizes format/dependencies/sections, validates path/code/dependency graph and maps requirement IDs.
- Plan approval gate blocks plans that leave MUST requirements unmapped.
- Host-assisted generation task with explicit source selection.
- Immutable context bundle and SHA-256 context snapshot.
- Draft submission as immutable document revision with parent linkage and content hash.
- Baseline Markdown blueprint-section validation, JSON parsing and CSV header/row-width validation.
- Validation and approval bound to the exact current revision.
- Audit records for core project/source/requirement/plan/generation/revision/validation/approval events.

## Local verification

    PYTHONPATH=src pytest -q
    python -m py_compile src/reviewers/*.py

Latest local result: 15 tests passed; syntax compilation passed. Latest GitHub Actions run must be checked separately for the newest commit. MCP runtime/client interoperability is not yet verified.

## Limitations
- Planner is rule-based plus host-assisted plan intake; no server-side model provider gateway is configured.
- Validation is baseline, not full requirement entailment, citation verification, semantic consistency, or arbitrary cross-document invariants.
- Actor identity is a caller parameter in this local MVP; production authentication, role authorization and multi-tenant isolation are not implemented.
- Binary source extraction, remote HTTP transport, release composition, ZIP export, manifest verification and backup/restore are not implemented.
- Production readiness is NOT VERIFIED.
