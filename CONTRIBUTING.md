# Contributing

## Setup

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env   # fill in APP_SECRET_KEY; DATABASE_URL for local Postgres
scripts/setup_db.sh    # role + gde/gde_test databases (idempotent)
.venv/bin/alembic upgrade head
```

Docker alternative: `docker compose up -d --build`, then
`curl -fsS localhost:8000/health` (see `docs/RUNBOOK.md`).

## Tests

```bash
.venv/bin/python -m pytest tests -q
```

Tests run against the separate `gde_test` PostgreSQL database (derived
from `DATABASE_URL` in `.env`), never the dev `gde` database. CI
(`.github/workflows/ci.yml`) runs the same suite plus a Docker build /
Compose validation job.

## Rules

- Work on a branch; do not push directly to `main`. Open a PR.
- Never commit `.env`, credentials, backups, or `storage/` content.
- No mock/fake provider content as a feature: without a configured
  provider, generation must fail with a clear configuration error.
- MCP tool changes follow `docs/MCP_TOOL_VERSIONS.md` (registry in
  `app/mcp/tool_versions.py`, CHANGELOG entry in the same PR).
- Deployment-affecting changes update `docs/RUNBOOK.md` in the same PR.
- Do not weaken the production secret fail-fast in `app/core/config.py`.
