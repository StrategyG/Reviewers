# Implementation MVP 0.3

A domain-neutral, text-only MCP server MVP. The MCP protocol adapter is separated from domain services.

## Run

```bash
python -m venv .venv
. .venv/bin/activate
pip install -e '.[test]'
reviewers-mcp
```

The server currently uses stdio transport and SQLite. Set `REVIEWERS_DB` to choose a database file.

## Implemented
- Project creation/list/read with persistent state.
- Text source registry with explicit authority and SHA-256.
- Atomic requirement registration; inferred items remain proposed.
- Requirement-sensitive starter document plan and dependency validation.
- Plan approval gate.
- Host-assisted generation task and immutable, hashed context bundle with explicit source selection.
- Draft submission as immutable document revision with parent linkage and content hash.
- Baseline format validation (Markdown blueprint sections, JSON parse, CSV header/row-width).
- Validation and approval bound to the exact current revision.

## Limitations
- Planner remains deterministic/rule-based; it is not yet a model-backed semantic architect.
- No server-side LLM provider adapter is configured.
- Validation is baseline only; no full requirement coverage, citation entailment, semantic consistency or cross-document invariant engine yet.
- Actor identity is a caller argument for this local MVP; production authentication and role authorization are not yet implemented.
- Binary source extraction, remote HTTP transport, multi-tenant security, release composition, ZIP export and backup/restore are not implemented.
- MCP runtime/client interoperability remains NOT VERIFIED in this environment.
