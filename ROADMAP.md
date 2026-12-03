# GDE Roadmap — Toward an Autonomous Document Engine

> Status: `main` @ `6fd70c5` (PR #1 merged). Draft PR #3: worker redelivery +
> dead-letter queue. This document is the single forward-looking roadmap; it
> supersedes the "next steps" lists in the `IMPLEMENTATION_REPORT.md`
> addenda. Changes to this roadmap go through a PR against this file
> (draft first).

## 0. What "autonomous" means here

GDE already automates the mechanics: plan proposal, generation, validation,
export. The next level is autonomy of *operation*: the engine runs jobs,
retries, validates, revises, and recovers on its own — and asks a human
only where judgment or authority is required. Autonomy grows in the
engine; authority stays with the human.

### Hard invariants (never negotiable, in every phase)

- Generated content stays `DRAFT` until a human approves it.
- Approval binds to an exact revision; approval never transfers across
  revisions.
- The generator never approves its own output. No self-approval, no
  auto-approval, no auto-release, no auto-merge.
- Every autonomous action is written to the audit log with its cause,
  inputs, and outcome.
- A human can pause, resume, or cancel any job at any time; cancellation
  is final and audited.
- Dead-lettered jobs are never retried automatically; only a human
  requeues them.
- Provider spend is bounded: budgets, rate limits, and per-call cost
  tracking. The engine stops — it never silently overspends.
- Failures are never silently dropped: every failure ends in a visible
  state (retry, dead-letter, or a human-facing escalation with the
  evidence attached).

## 1. Baseline — what is done

| Area | State |
|---|---|
| MVP (Fase 0–5) | Done, `main` @ `62967a2`: project → brief → sources → approved plan → generated documents → validation → revision → human approval → immutable ZIP export |
| MCP | Done: stdio + streamable-HTTP transport, 28 tools, per-request JWT auth |
| Provider | Done (stub-tested): Gemini adapter + generic OpenAI-compatible adapter (Fase 1 / G-1, PR pending) + provider semantic review. Live verification pending — needs a user-approved API key + endpoint (any OpenAI-compatible vendor, not only Gemini) |
| Worker (Item A) | Done: Redis LIST queue, Postgres checkpoint store, in-process fallback |
| Plan validation persistence (Item B) | Done: `PlanValidationRun` / `PlanValidationFinding`, Alembic head `c4d5e6f7a8b9` |
| Frontend (Item C) | Done: `npm run dev` / `npm run build` / `npm start` verified; render in browser not verified |
| Review fixes (PR #1) | Done: M1–M3 + m1–m9, CI green |
| Worker redelivery + dead-letter | Done (merged PR #3, `main` @ `62967a2`): max 3 deliveries, backoff 5/15/45 s, Redis retry sorted set, Postgres `dead_letter_jobs`, manual CLI requeue, resume guard 409; post-merge full suite 185 passed, 1 skipped, 0 regressions |
| M8 (progress + cancellation) | Done — Draft PR #18 (wired): `get_progress` / `request_cancel` tools (52 tools total), worker hook (start/sync/report per document + per section, tracker cancel check between documents/sections), export guard (cancelled-unfinished docs excluded/blocked, per-project), fail-safe hooks; tests: 14 wiring + 3 tracker unit (full suite: 346 passed, 1 skipped, 0 failed; live smoke `gde-m8-live-smoke.py`: 16/16 passed) |

## 2. R1 — Autonomous execution (worker 2.0)

Goal: the worker runs unattended, safely, under load.

- **R1.1 Concurrent multi-worker.** N workers with configurable
  concurrency; per-project fairness (no project starves another); job
  claiming is atomic in Postgres — a job is never double-run.
  **Status: DONE** — branch `worker/multi-worker` (evidence:
  `IMPLEMENTATION_REPORT.md` addendum R1.1: 6 new tests, full suite
  320 passed after the rebase + resume fix, live smoke 20/20
  (10/10 across real processes, run twice)).
- **R1.2 Priority queues.** Per-job priority (plan generation > batch >
  export) with a starvation guard so low-priority jobs still finish.
  **Status: MCP DONE** — branch `worker/r1-2-r1-3-priority-dag`
  (evidence: `IMPLEMENTATION_REPORT.md` addendum R1.2+R1.3; 8 wiring
  tests + 9 service tests; live smoke `gde-r1-2-r1-3-live-smoke.py`).
  Wiring decision (user, 1 Des 2026): priority PER PROJECT — each
  project has its own tier queues; the worker keeps round-robin
  fairness across projects.
- **R1.3 Job DAG.** Plan nodes execute as a dependency graph
  (topological order). A node's failure blocks only its dependents and
  reports exactly what is blocked and why.
  **Status: MCP DONE** — same branch/evidence as R1.2 (the batch
  driver runs through `job_dag.execute_dag`; `get_job_dag` rebuilds
  the report from the checkpoints).
- **R1.4 Sync-path redelivery.** The in-process fallback gets the same
  retry/dead-letter semantics as the Redis path. **Status: MCP DONE** —
  branch `roadmap/r1-4-r5-governance` (evidence:
  `IMPLEMENTATION_REPORT.md` addendum R1.4+R5; 9 wiring tests +
  6 service tests; live smoke `gde-r1-4-r5-live-smoke.py`).
- **R1.5 Dead-letter API + MCP + UI.** List/requeue via API, MCP tools,
  and the frontend. Requeue stays manual.
  **Status: MCP DONE** — branch `mcp/dead-letter-tools` (evidence:
  `IMPLEMENTATION_REPORT.md` addendum R1.5-MCP; 9 new tests, full
  suite 329 passed after the rebase to main `8ee5460`, live smoke 14/14
  across the real stdio transport).
  **API + UI explicitly NOT built**, per user decision 29 Nov 2026
  ("tidak menggunakan api, hanya mcp").
- **R1.6 Watchdog.** *(Done — Draft PR #23, wired)* Detects orphaned `RUNNING` jobs (worker died) and
  reconciles them to retry/dead-letter with an audit event. A long batch
  is never silently double-run. Wired: the worker starts a `WatchdogLoop`
  (sweep every `WORKER_WATCHDOG_INTERVAL_SECONDS`, default 60s; stale
  threshold `worker_stale_running_minutes`, default 15 min) — each sweep
  runs `reconcile_stale_running` (apply) + promotes due retries; a failed
  sweep is logged, never crashes the worker. Tests: 4 service unit +
  wiring tests (full suite: 354 passed, 1 skipped, 0 failed; live smoke `gde-r1-6-r1-8-live-smoke.py`: 13/13 passed).
- **R1.7 Shared rate-limit store.** *(Done — Fase 4, PR pending)*
  Redis-backed token bucket shared across processes
  (`app/core/provider_rate_limit.py`: one HASH per provider bucket +
  one per-project bucket; WATCH/MULTI optimistic transaction, no
  Lua; fail-open without Redis, the Postgres budgets are the
  fail-closed backstop); per-provider budgets (see R3.3);
  429 handling with backoff (`Retry-After` wins, capped 60 s, else
  exponential 0.5 s doubling capped 30 s; both adapters map 429 →
  status 429 + `retry_after_seconds`). The bucket is consulted in
  `_call_provider_with_retry` before each attempt and in the
  provider semantic-review path; a bucket that stays empty past
  `PROVIDER_RATE_LIMIT_MAX_WAIT_SECONDS` (default 30 s) raises a
  transient `provider_rate_limited` error. Tests:
  `tests/test_fase4_rate_limit.py` (22 tests) + live smoke
  `~/workspace/gde-smoke/gde-fase4-live-smoke.py` (21/21; two
  independent Redis clients share one bucket). Docs:
  `docs/COST_AND_RATE_LIMITS.md`.
- **R1.8 Bulk job operations.** *(Done — Draft PR #23, wired)* Pause/resume/cancel across a project's
  jobs in one audited action. Wired: `bulk_job_action` MCP tool (53 tools
  total, 35 write) — terminal jobs never mutated, other projects never
  touched, one audit event per operation; resume re-enqueues on the
  project's queue; cancel sets `cancel_requested`, so an in-flight batch
  stops after its current document. Tests: wiring tests in
  `tests/test_mcp_r1_6_r1_8_wiring.py` (full suite: 354 passed, 1 skipped,
  0 failed; live smoke: 13/13 passed).

Acceptance (per item): tests + live smoke against real Redis/Postgres;
no regression in the full suite; docs updated in the same PR.
Dependencies: R1.1–R1.2 need PR #3 merged; R1.7 needs Redis (already
running) and the cost accounting from R3.3 (or a minimal counter first).

## 3. R2 — Autonomous generation loop

Goal: the engine drives a document to "valid" on its own, and escalates
with evidence when it cannot.

- **R2.1 Self-validation loop — MCP DONE (29 Nov 2026, PR draft pending).**
  Generate → validate → findings → auto-revise (bounded revision
  task) → re-validate. Max 3 iterations. On exhaustion, escalate
  to a human with the findings, the diffs tried, and the exact
  blocker. Implemented in the service layer (`self_validation.py`)
  + one MCP tool (`run_self_validation`); the loop never approves
  anything. Template engine: deterministic text repairs for
  `VAL-REQUIRED-SECTIONS`, `VAL-SECTION-ORDER`, `VAL-TERM-CONFLICT`,
  `VAL-DATE-CONFLICT`, `VAL-NUMBER-CONFLICT`,
  `VAL-CLAIM-SOURCE-UNKNOWN` (`VAL-PLACEHOLDER` is not repairable).
  Provider engine: REVISE generation with the findings as the
  instruction, one call per attempt. Provider path stub-tested
  only — live verification still gated on a real provider key +
  cost approval (see the gate below).
- **R2.2 Cross-document consistency — MCP DONE (29 Nov 2026, PR draft pending).**
  A new revision is checked against the brief, the sources, and
  its sibling documents (provider semantic check). Contradictions
  become findings, not silent overwrites. Implemented as a per-plan
  glossary (`glossary_terms`, 4 MCP tools) + layer-C rules:
  `VAL-TERM-CONFLICT` now also checks definitions against the plan
  glossary, and new rule `VAL-NUMBER-CONFLICT` checks numbers that
  must agree (against the glossary's canonical value and against
  every sibling document). The provider semantic check itself is
  still advisory only (layer E, `NOT_VERIFIED`).
- **R2.3 Template-change impact. Status: MCP DONE** — merged PR #28
  (main `93bef31`).
  When a template revision lands, the engine autonomously
  re-validates every document built on it. Regressions are flagged
  per document with the failing rule. (M6's per-call style surface
  does not depend on it; see the M6 note in `docs/MCP.md`.)
- **R2.4 Provider semantic review, first pass — MCP DONE (29 Nov 2026, PR draft pending).**
  Provider review runs as an advisory reviewer; its findings are
  advisory (`NOT_VERIFIED` by default). Human review still gates
  approval. Implemented as `revise_with_provider_feedback`
  (`provider_feedback.py` + one MCP tool): the provider review's
  `E-PROVIDER-*` findings feed the next revision's instruction
  automatically and are recorded in the new revision's
  `provenance["provider_feedback"]`. Provider path stub-tested
  only — live verification still gated on a real provider key +
  cost approval (see the gate below). M6 (style/template controls)
  is also done in the same PR: a per-call `style` object
  (`tone` formal/plain/concise, `heading_depth` 1–3) on the four
  generation tools, recorded in `provenance["style"]`.
- **R2.5 Batch generation orchestration. Status: MCP DONE** — merged
  PR #29 (main `2b4bc0c`). `generate-batch`
  runs nodes in dependency order (R1.3 DAG driver), tolerates partial
  failure — a node that fails terminally becomes a persistent, audited
  revision task (OPEN) and the rest proceed; a later run that generates
  the node successfully auto-resolves its task — and `get_job_dag`
  reports the per-node outcome table including the revision task per
  failed node. (Evidence: `IMPLEMENTATION_REPORT.md` addendum R2.5.)
- **Fase 1 / G-1 Universal provider. Status: MCP DONE (stub-tested,
  PR pending)** — generic `openai_compatible` adapter
  (`AI_PROVIDER=openai_compatible` + `OPENAI_COMPAT_BASE_URL` +
  `OPENAI_COMPAT_API_KEY` + `AI_MODEL`; OpenAI Chat Completions
  format — any vendor or local server; no universal default model).
  User decision 2 Des 2026: the API does not have to be Gemini.
  Acceptance: adapter + registry wiring + 22 MockTransport tests +
  live smoke 11/11 against a local OpenAI-compatible stub server.
  Live vendor verification is still open (needs a user-chosen
  endpoint + key via Secure Vault + spend approval). Dependencies:
  none beyond the existing provider contract (spec §7). Invariants
  touched: none — provider selection stays server config; approval
  gates and the no-mock-content rule are unchanged. (Evidence:
  `IMPLEMENTATION_REPORT.md` addendum G-1.)
- **R2.6 Prompt engine. Status: proposed (roadmap draft PR; implementation follows).**
  The engine renders the exact prompt text a provider call uses —
  deterministically, from the approved plan node + pinned template +
  plan glossary + brief + sources, with required clauses embedded
  verbatim and forbidden text listed as prohibitions — and closes
  the QC feedback loop around it: an external QC verdict (from a
  file/frame, never a claim) that fails opens a revision task
  (R2.5), renders a revised prompt variant, and regenerates with a
  bounded number of retakes; exhaustion escalates to a human
  (`NEEDS_HUMAN_REVISION`). Prompt variants are tracked per node
  (which variant was used, its QC outcomes, its token use; currency
  cost once the R3.3 pricing table lands). New validation rules
  `VAL-REQUIRED-TEXT` / `VAL-FORBIDDEN-TEXT` (layer B, MAJOR,
  blocking, not auto-repairable) check generated output against
  the node's clauses — the provider can no longer silently
  paraphrase a key clause.
  Acceptance: the renderer is byte-identical for identical inputs
  (same variant key + prompt sha); the validation rules block on
  violation; the QC loop creates/refreshes the revision task,
  respects the retake bound, and escalates with evidence; the
  variant ledger reports uses / QC outcomes / tokens per variant;
  full suite green; live smoke against real Postgres/Redis + a
  local provider stub.
  Dependencies: R2.1 (self-validation loop), R2.5 (revision
  tasks); R3.3 for currency cost (minimal token counter first);
  the R4.4 driver is the first consumer.
  Invariants touched: none — output stays DRAFT until a human
  approves; the loop never approves, waives, or releases; every
  render and every QC verdict is audited.

Gate: R2.1–R2.4 need live provider verification (a real provider call
via the generic OpenAI-compatible adapter — any vendor endpoint,
which needs a user-approved API key + endpoint and cost approval)
before any of them can be called verified. Until then they are
stub-tested only.
Dependencies: R2.1 needs R1.3 (DAG) for batch runs; R2.3 needs the plan
validation persistence (done, Item B).

## 4. R3 — Autonomous operations

Goal: the system deploys, monitors, and recovers itself.

- **R3.1 Docker + Compose.** One-command local stack (API, worker,
  frontend, Postgres, Redis); production image with health checks.
- **R3.2 Health, metrics, logs.** `/health` per service, Prometheus
  metrics (jobs, retries, dead-letters, provider latency/cost),
  structured JSON logs.
- **R3.3 Cost tracking.** *(Done — Fase 4, PR pending)* Per-call
  token + cost accounting (`provider_usage.cost_usd` /
  `pricing_version`, migration `0a27331ba8b6`), per-project token
  budget + per-provider token/cost budgets (env JSON, fail-closed,
  hard stop before the provider is called), alerts at 80%/100%
  (one row in `cost_alerts` + one `COST_ALERT` audit event per
  threshold per UTC day per budget; no other channel), and a
  per-project cost report (`get_cost_report` + `list_cost_alerts`
  MCP tools, read, 68 tools total). Prices live in the versioned
  table `app/infra/providers/pricing.json` (2026-12-02 snapshot of
  vendor list prices; unpriced models record `cost_usd NULL`, never
  an invented price). Never a silent overspend. Tests:
  `tests/test_fase4_cost_tracking.py` (25 tests) + live smoke
  `~/workspace/gde-smoke/gde-fase4-live-smoke.py` (21/21; two stub
  calls = $0.040000, the third refused on the provider cost
  budget). Docs: `docs/COST_AND_RATE_LIMITS.md`.
- **R3.4 Backup & restore.** Scheduled `pg_dump` + storage snapshots; a
  documented restore procedure; a restore drill (restore to a scratch
  DB and verify) as part of the release checklist.
- **R3.5 Deployment targets.** Local Docker, single VPS, cloud — each
  with env-based config and a deployment checklist.

Dependencies: R3.3 feeds the R1.7 budgets; R3.1 is a prerequisite for
any hosted deployment.

## 5. R4 — MCP & agent autonomy

Goal: external agents drive GDE autonomously, under the same gates.

- **R4.1 Server-initiated notifications.** Progress, job completion, and
  dead-letter events pushed over streamable HTTP. Clients subscribe per
  job/project instead of polling.
- **R4.2 Job subscriptions.** A client subscribes to a job and receives
  its state transitions without polling.
- **R4.3 MCP tools for operations.** List/requeue dead-letter, list plan
  validations, export status — through the same auth and audit as the
  API.
- **R4.4 GDE as control plane.** Documented pattern for an external
  autonomous executor (for example a production-package orchestrator
  with its own state machine) to hold its project/brief/plan/approval
  records in GDE while executing stages itself. The mapping between
  executor stages and GDE plan nodes is explicit, and the approval gates
  stay in GDE.
- **R4.5 Multi-agent patterns.** Reviewer agent and researcher agent as
  MCP clients; every agent's actions are attributed in the audit log.
- **MCP hardening (docs/MCP_ROADMAP.md Track B, P1–P8 done).**
  P1 shared session store + P2 notifications/subscriptions,
  P4 rate limits + provider token budgets, P5 health/metrics/
  structured logs, P3 timeouts + async-first single generation
  (a lone generation never blocks its caller past
  `mcp_sync_generation_timeout_seconds`), P6 agent tokens
  (`gde_…` bearer credentials with `read`/`write` scopes for MCP
  HTTP clients), P7 tool versioning (47 tools at `1.0.0` in
  `meta.tool_version` + `get_tool_versions` manifest), P8
  deployment + recovery (production Dockerfile + Compose stack,
  pg_dump + storage backup with restore drill, runbook), M8
  progress + cancellation (52 tools: `get_progress` /
  `request_cancel`, worker hook, export guard). Track A and Track B
  complete — the MCP server is production-ready modulo the live
  provider gate (NOT_VERIFIED until a real provider call is
  observed).

Dependencies: R4.1–R4.2 need the HTTP transport (done, Item 2) plus a
subscription store; R4.4 needs the R2.5 per-node outcomes.

Detail: see `docs/MCP_ROADMAP.md` — the MCP server's own roadmap
(Track A: advanced text-document generation, Track B: production
readiness). R4.3 is partially done: dead-letter list/requeue via
MCP (R1.5-MCP, PR #6) and `list_plan_validations` (Item B);
export status via MCP is still open.

## 6. R5 — Learning & governance

Goal: the engine gets better from its own history, under human control.

- **R5.1 Finding/waiver analytics.** Recurring findings and waivers are
  aggregated; the engine proposes template or rule improvements
  (advisory — a human applies them as a new template revision). **Status: MCP DONE** — branch `roadmap/r1-4-r5-governance` (evidence: `IMPLEMENTATION_REPORT.md` addendum R1.4+R5). Suggestions are advisory-only; R2.3 stays open for the apply side.
- **R5.2 Approval-latency metrics + escalation.** Time-in-review per
  document; stale approvals escalate to the project owner. **Status: MCP DONE** — branch `roadmap/r1-4-r5-governance` (evidence: `IMPLEMENTATION_REPORT.md` addendum R1.4+R5). Escalations never auto-approve.
- **R5.3 Audit export.** One-click export of a project's full audit
  trail (JSON/CSV) for compliance. **Status: MCP DONE** — branch `roadmap/r1-4-r5-governance` (evidence: `IMPLEMENTATION_REPORT.md` addendum R1.4+R5).
- **R5.4 Template lifecycle.** Versioning policy, deprecation flow, and
  migration guidance when a template is superseded. **Status: MCP DONE** — branch `roadmap/r1-4-r5-governance` (evidence: `IMPLEMENTATION_REPORT.md` addendum R1.4+R5). State is durable in `template_lifecycle` (the in-memory registry cannot survive MCP stdio calls).

Dependencies: R5.1 needs the validation-run persistence (done, Item B)
and R2.3.

## 7. Sequencing

Order: **R1 → R2 → R3/R4 (in parallel, after R1) → R5.**

Rationale: reliable execution first (R1), then the autonomous loop on
top of it (R2), then operations and agent access (R3/R4), then learning
from the history all of it produces (R5). Live provider verification
(any OpenAI-compatible endpoint) is a gate for R2, not a phase by itself.

## 8. Verification standard (applies to every item)

- Unit + integration tests (fakeredis where applicable; real
  Postgres/Redis for smoke).
- Full suite green in CI on the PR; no item merges with a failing suite.
- Live smoke against real services for worker/provider items.
- Docs updated in the same PR (README / IMPLEMENTATION_REPORT addendum
  or the relevant doc).
- Every autonomous behavior ships with its audit event and a manual
  override (pause / cancel / requeue).

## 9. Non-goals

- No automatic approval, release, or merge — ever.
- No silent failure handling: no dropping, no swallowing, no retry
  without a record.
- No provider call without a budget and a user-approved key.
- No breaking change to the approval/revision invariants to "make
  autonomy easier".
- No second source of truth: Postgres stays the checkpoint store; Redis
  stays the wake-up signal.

## 10. Changing this roadmap

Propose a change as a PR against this file (draft first). A roadmap
change states the item, its acceptance criteria, its dependencies, and
which invariant it touches — or that it touches none.
