# Implementation MVP

This is an initial, deliberately limited MCP implementation.

## Run

```bash
python -m venv .venv && . .venv/bin/activate
pip install -e '.[test]'
reviewers-mcp
```

SQLite database path defaults to `reviewers.sqlite3`; override with `REVIEWERS_DB`. MCP server uses stdio transport. Tools: project creation/listing, starter-plan proposal, plan validation, draft document storage/readback.

## Current limitations

- No authentication/tenant isolation or remote transport deployment.
- Plan proposal is a fixed starter blueprint, not yet dynamic AI planning.
- No model provider integration, immutable revision history beyond initial draft, source/requirement registry, approval, release packaging or checksum manifests yet.
- Tests are designed for local execution; CI status has not yet been verified.
