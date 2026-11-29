# Implementation MVP 0.5.1

A universal, domain-neutral, text-only MCP server. The MCP protocol adapter is transport-facing; document planning, generation handoff, validation, revision and release logic live in separate services.

## Run

    python -m venv .venv
    . .venv/bin/activate
    pip install -e '.[test]'
    reviewers-mcp

The document-generation server (`reviewers-mcp`) uses stdio and SQLite persistence. Configure REVIEWERS_DB and REVIEWERS_EXPORT_DIR for database/export locations. The separate browser-only server (`reviewers-browser-mcp`) supports authenticated Streamable HTTP as an OAuth resource server when configured with an external identity provider. The MCP Python SDK constraint is `mcp>=1.30.0,<2.0.0` (see `pyproject.toml`).

## Implemented
- Persistent project create/list/read.
- Text source registry with explicit authority, locator and SHA-256.
- Atomic requirements with origin and priority; inferred requirements remain proposed.
- Deterministic starter plan and host-assisted custom plan submission.
- Plan normalization, path/dependency validation and MUST requirement coverage gate.
- Plan approval before generation.
- Host-assisted generation task with explicitly selected sources.
- Immutable context bundles with SHA-256.
- Draft document revisions with revision numbers, parent linkage and content hashes.
- Baseline Markdown blueprint-section, JSON syntax and CSV structure validation.
- Validation and human approval bound to the exact current revision.
- Release candidate composition requiring each mandatory document revision to be approved and validated.
- ZIP export with document index, package readme, source/dependency registers, manifest, file hashes and archive hash.

## Verification
GitHub Actions checks MCP server import and runs the unit/integration test suite. See the branch's latest Actions run for the authoritative result. Local domain tests and syntax compilation were also run; runtime integration uses the pinned SDK in CI.

## Limitations
- Dynamic plan proposals are host-assisted or deterministic; no server-side model provider gateway is configured.
- Semantic and cross-document validation remain limited; current validation checks document format, mandatory headings, placeholders, and exact revision state.
- Actor identity is supplied as a parameter in this local MVP. Production authentication, role authorization and tenant isolation are not implemented.
- Source registry currently accepts text content; binary extraction is not implemented.
- No remote HTTP transport for the document-generation MCP, release lifecycle UI, backup/restore or full production hardening yet. The separate browser MCP HTTP entry point is not a cloud deployment or a production-qualified integration.
- Production readiness remains NOT VERIFIED.
