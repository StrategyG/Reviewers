# Implementation MVP 0.2

A domain-neutral, text-only MCP server MVP. The MCP protocol adapter is separated from domain services.

## Local run

```bash
python -m venv .venv
. .venv/bin/activate
pip install -e '.[test]'
reviewers-mcp
```

The server currently uses stdio transport and SQLite. Set `REVIEWERS_DB` to choose a database file.

## Implemented capabilities

- Persistent project creation/list/read.
- Text source registration with authority labels and SHA-256.
- Atomic requirement registration; inferred requirements remain proposed.
- Project-specific starter document plan based on explicit requirements.
- Plan validation for required fields, duplicate codes/paths, unsafe paths, dangling dependencies and cycles.
- Plan approval gate.
- Host-assisted document generation task preparation and draft submission.
- Immutable revision rows with content SHA-256 and parent revision linkage.
- Baseline document validation and approval bound to an exact revision.
- Project document readback.

## Important limitations

- Host-assisted mode is implemented as the current generation path; no server-side model provider is configured.
- The planner is deterministic and rule-based, not an autonomous semantic architecture model.
- Baseline document validation currently checks non-empty body and unresolved NEEDS_INPUT markers only; full blueprint/section/requirement/reference validation remains outstanding.
- Actor identity is accepted as a parameter for this local MVP; production authentication and role authorization are not yet implemented.
- Source extraction for uploaded binary files, multi-tenant isolation, release composition, ZIP export, and remote HTTP transport are not yet implemented.
- MCP runtime interoperability is not yet verified in this environment. Unit tests cover domain services only.
