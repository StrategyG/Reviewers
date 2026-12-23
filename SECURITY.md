# Security Policy

## Supported versions

Only the latest commit on `main` is supported. There are no maintained
release branches yet.

## Reporting a vulnerability

Do not open a public issue for a suspected vulnerability. Contact the
repository owner privately (GitHub profile of the owning account) with:
affected file/endpoint, reproduction steps, and impact. Allow a reasonable
fix window before any public disclosure.

## Deployment rules (enforced or required)

- Production (`APP_ENV=production`) refuses to start with the shipped
  default signing secret or a secret shorter than 32 characters
  (`app/core/config.py`, fail-fast validator). Generate one with
  `openssl rand -hex 32` and set `APP_SECRET_KEY` (or `JWT_SECRET_KEY`).
- Secrets live only in `.env` / the host secret store — never in git,
  never in a Docker image layer, never in logs or chat. `.env.example`
  contains placeholders only.
- The local-development defaults in `docker-compose.yml`
  (database passwords, dev secret) are for a loopback dev stack only.
  Before any non-loopback deployment, set real `APP_SECRET_KEY`,
  `POSTGRES_PASSWORD`, and `GDE_APP_PASSWORD`, and set
  `APP_ENV=production`.
- No AI provider key is required to run the engine. Without one,
  provider-backed generation fails with `provider_not_configured`;
  it never falls back to fabricated/mock content.
- Backups (`scripts/backup_db.sh`) contain the full database and file
  storage. Store them with the same access controls as the database,
  and verify restores with `scripts/backup_db.sh --test-restore`
  (see `docs/RUNBOOK.md` §4).
