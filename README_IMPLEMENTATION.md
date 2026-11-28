# Implementation MVP 0.3

A domain-neutral, text-only MCP server MVP. MCP protocol handling is separated from domain services. The current generation handoff is explicitly host-assisted; the server does not claim to run a model itself.

## Run

    python -m venv .venv
    . .venv/bin/activate
    pip install -e '.[test]'
    reviewers-mcp

The server uses stdio transport and SQLite. Set REVIEWERS_DB to choose the database file.

## Implemented
- Project creation/list/read with persistent state.
- Text source registry with authority labels, locator and SHA-256.
- Atomic requirement registration; inferred items remain proposed.
- Requirement-sensitive starter document plan and dependency validation.
- Plan approval gate.
- Host-assisted generation task with explicit selected sources.
- Immutable context bundle and SHA-256 context snapshot.
- Draft submission as immutable document revision with parent linkage and content hash.
- Baseline Markdown blueprint-section validation, JSON parsing and CSV header/row-width validation.
- Validation and approval bound to the exact current revision.
- Audit records for core project/source/requirement/plan/generation/revision/validation/approval events.

## Local verification

    PYTHONPATH=src pytest -q
    python -m py_compile src/reviewers/*.py

Latest local result: 12 tests passed; syntax compilation passed. MCP runtime/client interoperability has not yet been verified.

## Limitations
- Planner is deterministic and rule-based, not a model-backed semantic architect.
- No server-side LLM provider adapter is configured.
- Validation is a baseline, not full requirement coverage, citation entailment, semantic consistency or cross-document invariants.
- Actor identity is a caller parameter in this local MVP; authentication, role authorization and multi-tenant isolation are not implemented.
- Binary source extraction, remote HTTP transport, release composition, ZIP export, manifest verification and backup/restore are not implemented.
- Production readiness is NOT VERIFIED.
