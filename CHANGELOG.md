# Changelog — Generative Document Engine

Tool-version history (P7). Every tool-version bump gets one entry
here, in the same PR as the change. See
`docs/MCP_TOOL_VERSIONS.md` for the policy.

## Unreleased

- **R2.6 — prompt engine (PR pending).**
  Four new tools at `1.0.0` (`stable`): `render_prompt` (write),
  `submit_prompt_qc` (write), `list_prompt_variants` (read),
  `get_prompt_variant` (read; 70 tools total); `generate_document`
  is `1.1.0` for its new optional `prompt_text` +
  `prompt_variant_key` (a key without text, or a prompt with
  `engine="template"`, is rejected; a text without a key is ad-hoc —
  only its sha is recorded). Plan nodes carry
  `required_clauses` / `forbidden_clauses` (max 50 per node, max
  2000 chars each); new validation rules `VAL-REQUIRED-TEXT` /
  `VAL-FORBIDDEN-TEXT` (layer B, MAJOR, blocking, ruleset `1.1`,
  deliberately not auto-repairable) check generated output against
  them verbatim, and the same checks run as `GEN-REQUIRED-TEXT` /
  `GEN-FORBIDDEN-TEXT` in post-generation checks. The renderer
  (`prompt-render/1`) is pure and deterministic: required clauses in
  a fenced verbatim block, forbidden clauses as prohibitions, plus
  pinned template, glossary, brief, sources, and upstream; the
  variant key is the SHA-256 of the canonical inputs. `submit_prompt_qc`
  closes the QC loop around it: an external verdict (evidence_ref
  required) that fails opens/refreshes a `prompt_qc` revision task,
  renders a revised variant (attempt + 1, parent = the failed key),
  and regenerates — bounded at 3 retakes, past which the outcome is
  `NEEDS_HUMAN_REVISION` and the task stays OPEN. Variants are
  tracked per node (uses, tokens from the `provider_usage` ledger,
  QC outcomes; currency cost stays NULL until the R3.3 pricing table
  — reported as `not_priced`, never 0). New `prompt_variants` table
  + Alembic migration; new audit events `PROMPT_RENDERED` /
  `PROMPT_QC_SUBMITTED` / `PROMPT_QC_ESCALATED`. The loop never
  approves, waives, or releases — every revision stays DRAFT. No
  breaking changes — every other tool keeps its name and signature.

- **Fase 1 / G-1 — universal provider: generic OpenAI-compatible adapter (PR pending).**
  New built-in provider `openai_compatible` (`AI_PROVIDER=openai_compatible`):
  `OpenAICompatibleAdapter` speaks OpenAI Chat Completions
  (`POST {base_url}/chat/completions`, `Authorization: Bearer`) against any
  vendor or local server (OpenAI, DeepSeek, Groq, OpenRouter, Together,
  Mistral, Ollama / vLLM / LM Studio). New settings `OPENAI_COMPAT_API_KEY`
  + `OPENAI_COMPAT_BASE_URL` (default `https://api.openai.com/v1`); the
  model comes from `AI_MODEL` — there is deliberately no universal default
  model, and a missing key/model/base URL raises `ProviderNotConfiguredError`
  (never a fallback to template or mock). Parameter mapping: `temperature`,
  `top_p`, `max_tokens`, `response_format` passthrough; `usage` /
  request id / `finish_reason` normalized like the Gemini adapter; 429/5xx
  transient, 400/401/403/404 non-transient, timeout 120 s, max retries 2.
  `capabilities` reports `structured_output=True` (response_format
  passthrough is implemented; whether a server honors it is the server's
  contract) and unknown token limits (`None`). The Gemini adapter is
  untouched. No new MCP tools (66 total), no migration, no breaking changes.

- **R2.5 — batch generation orchestration / revision tasks (PR #29, wired).**
  Two new tools at `1.0.0` (`stable`): `list_revision_tasks` (read),
  `resolve_revision_task` (write; `WRITE_TOOLS` 38 → 39; 66 tools
  total). A batch node that fails terminally now becomes a persistent,
  audited revision task (new `revision_tasks` table + Alembic
  migration): one OPEN task per (plan, node) — a repeated failure
  refreshes it, a resolved task is never reopened, a later failure
  opens a new one. Tasks are created when a batch run settles with a
  FAILED item (normal end or clean pause/cancel); failures the engine
  recovers from on its own (bounded provider retries, redelivery
  retries) create none, and SKIPPED dependents get none. A later run
  that generates the node successfully auto-resolves its task
  (`auto_resolved_on_success`); a human may also resolve it manually
  via the new tool (audited; resolving a RESOLVED task is a conflict).
  `get_job_dag` gains a `revision_task` key per node result (null
  unless the node failed). Bookkeeping is fail-safe: it can never
  fail the run. No breaking changes — every other tool keeps its name
  and signature.

- **R2.3 — template-change impact (PR #28, wired).**
  Two new tools at `1.0.0` (`stable`): `revalidate_template_documents`
  (write), `get_template_impact` (read; `WRITE_TOOLS` 37 → 38;
  64 tools total). When a template revision lands, the engine
  autonomously re-validates every document built on it — one BATCH
  impact job per affected project (no new enum, no new table, no
  migration; marker `parameters["template_impact"]`). A regression
  is a FAIL validation run against the new template, recorded per
  document with the failing rule ids; the document itself is never
  rewritten and stays DRAFT. `run_validation` gains an optional
  `template_revision_id` override (layer B + schema layer A checked
  against the new revision; checked vs pinned version recorded in
  `run.evidence["template_impact"]`). Impact jobs ride the BATCH
  tier even with one document (marker checked before the shape
  rule), resume re-checks only PENDING/FAILED items, pause/cancel
  stop cleanly between documents, and `get_job_dag` refuses impact
  jobs (no plan DAG). Manual trigger + report via the two new MCP
  tools. No breaking changes — every other tool keeps its name and
  signature.

- **R1.2+R1.3 — per-project priority queues + Job DAG driver (PR #21, wired).**
  Two new tools at `1.0.0` (`stable`): `get_priority_queue_depths`,
  `get_job_dag` (read; `WRITE_TOOLS` stays 37; 62 tools total). R1.2:
  each project has its own tier queues
  (`{queue_key}:{project_id}:priority:{plan_generation|batch|export}`),
  popped highest-tier first with a per-project starvation guard
  (4 consecutive plan-tier pops force a lower tier); the worker still
  round-robins across projects (R1.1 fairness kept). The tier is
  derived from the job shape — SINGLE-kind and one-node BATCH jobs
  (async-first single generation) ride PLAN_GENERATION, multi-node
  BATCH jobs ride BATCH; retries keep their tier. Pre-wiring payloads
  drain as the lowest tier; the legacy single queue still drains
  last. R1.3: the batch driver runs through `job_dag.execute_dag`
  (topological order; a failure BLOCKs only its dependents, with the
  exact reason; cycles fail closed before any generation; pause /
  cancel / `stop_after` stop cleanly via `DagStop`, leaving nodes
  PENDING). No breaking changes — every other tool keeps its name
  and signature; the worker pop changes from one `BLMPOP` to a
  polling pop with the same timeout contract.

- **R1.4+R5 — sync-path redelivery + governance (PR #24, wired).**
  Seven new tools at `1.0.0` (`stable`): `get_finding_analytics`,
  `get_approval_latency`, `export_audit_trail` (read),
  `get_template_lifecycle`, `get_template_migration_guide` (read),
  `deprecate_template_version`, `retire_template_version` (write;
  `WRITE_TOOLS` 35 → 37; 60 tools total). R1.4: the in-process sync
  fallback now retries like the Redis path (`worker_max_attempts`,
  `worker_backoff_seconds`) and dead-letters directly on exhaustion
  (no Redis queue on the sync path); cancelled/paused jobs are never
  resurrected; single jobs stay RUNNING across retries (the worker
  never claims singles). R5.1 suggestions are advisory-only; R5.2
  escalations never auto-approve; R5.3 is the first read surface over
  the audit log; R5.4 lifecycle state is durable in the new
  `template_lifecycle` table (Alembic `59eec2d58166`) because the
  in-memory registry cannot survive across MCP stdio calls. No
  breaking changes — every other tool keeps its name and signature.

- **R1.6/R1.8 — worker watchdog + bulk job operations (PR #23, wired).**
  One new tool at `1.0.0` (`stable`): `bulk_job_action` (write,
  `WRITE_TOOLS` 34 → 35; 53 tools total). The worker starts a
  `WatchdogLoop` (sweep every `WORKER_WATCHDOG_INTERVAL_SECONDS`,
  default 60s; stale threshold `worker_stale_running_minutes`,
  default 15 min) that reconciles orphaned RUNNING jobs and promotes
  due retries. `bulk_job_action` pauses/resumes/cancels a project's
  jobs in one audited action (terminal jobs never mutated, resume
  re-enqueues on the project queue, cancel sets `cancel_requested`
  so an in-flight batch stops at the next checkpoint). No breaking
  changes — every other tool keeps its name and signature.

- **M8 — progress + cancellation (PR #18, wired).** Two new tools
  at `1.0.0` (`stable`): `get_progress` (read) and `request_cancel`
  (write, `WRITE_TOOLS` 33 → 34). Worker reports progress per
  document / per section; `request_cancel` stops a running batch at
  the next checkpoint; unfinished documents of a cancelled job are
  excluded from exports. No breaking changes — every other tool
  keeps its name and signature.

## 1.0.0 — P7/P8 (PR #25, 30 Nov 2026)

- **P7 — tool versioning (baseline).** All 47 MCP tools stamped
  `1.0.0` (`stable`) in their `meta.tool_version`; new read-only
  tool `get_tool_versions` returns the version manifest. Client
  pinning is a client-side check (`is_compatible`: same MAJOR,
  actual >= pinned). No breaking changes in this release — every
  tool keeps its pre-P7 name and signature.
- **P8 — deployment + recovery.** Production `Dockerfile` +
  `docker-compose.yml` (api, worker, postgres:16, redis:7; MCP
  endpoint `http://localhost:8000/mcp`; frontend as opt-in profile
  — Phase 0 placeholder only). `scripts/backup_db.sh` now backs up
  `storage/` alongside the database (same timestamp, retention 7)
  and the restore drill verifies the storage snapshot too.
  New `scripts/setup_db.sh` (idempotent role/database setup) and
  `docs/RUNBOOK.md` (fresh-machine setup, backup/restore, restore
  drill, common failures). CI `docker` job
  (`docker compose config` + image builds) — staged in
  `.github/workflows/ci.yml`, lands via GitHub web UI (the PAT
  lacks the `workflow` scope needed to push workflow files).
