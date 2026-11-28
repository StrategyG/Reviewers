# Implementation MVP 0.5

A universal, domain-neutral, text-only MCP server. The MCP protocol adapter is transport-facing; document planning, generation handoff, validation, revision and release logic live in separate services.

## Run

    python -m venv .venv
    . .venv/bin/activate
    pip install -e '.[test]'
    reviewers-mcp

The current server transport is stdio and persistence is SQLite. Configure `REVIEWERS_DB` and `REVIEWERS_EXPORT_DIR` for database/export locations.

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
- Export to ZIP with document index, package readme, source/dependency registers, manifest, file SHA-256 list and archive SHA-256.
- GitHub Actions verifies MCP server import and runs unit tests.

## Verification

Latest local domain test command: `PYTHONPATH=src pytest -q` — 17 passed before release/export integration tests were added. Release/export tests are included in the current branch update and must be re-run by CI. Python syntax compilation passed locally. MCP package import is checked in CI because the local environment does not have the MCP SDK installed.

## Limitations

- Dynamic plan proposals are host-assisted or deterministic; no server-side model provider gateway is configured.
- Semantic and cross-document validation remain limited; current validation checks document format, mandatory headings, placeholders, and exact revision state.
- Actor identity is supplied as a parameter in this local MVP. Production authentication, role authorization and tenant isolation are not implemented.
- Source registry currently accepts text content; binary extraction is not implemented.
- No remote HTTP transport, release lifecycle UI, backup/restore or production hardening yet.
- Production readiness remains NOT VERIFIED.
