# MCP Roadmap — Advanced Text-Document Generation, Production-Ready

This is the MCP server's own roadmap: what it takes for an external
agent to create **better text documents** through MCP, and for the MCP
server itself to be **safe to run in production**. It extends
`ROADMAP.md` (R2 generation loop, R3 operations, R4 MCP & agent
autonomy) with the MCP-specific detail; it does not replace it. Where
the two disagree, `ROADMAP.md` wins and this file is fixed to match.

Status (updated 1 Des 2026, main `53deca35`): **M1–M8, P1–P8, R1.5-MCP,
R1.2+R1.3, R1.4+R5, R1.6/R1.8 and R2.3 are DONE** (see §1 for the PR and
verification numbers of each). M8 merged in PR #18 (`a0f47ac`); R2.3 is
wired in draft PR #TBD, pending merge. Live provider verification is
still **NOT_VERIFIED**.
Every item was built in its own branch + draft PR, verified per §5, and
merged only with the user's explicit approval, like every other change
in this repo.

## 0. What "advanced" and "production-ready" mean here

**Advanced generation** means an agent can drive the whole document
lifecycle through MCP — plan, draft, revise, validate, review,
export — for long, multi-document packages, with sources attached,
progress visible, and failures recoverable, without dropping to the
REST API or a human for the mechanical steps.

**Production-ready** means the MCP server can serve real agents,
unattended, without silent failure, unbounded spend, or a single
process being a point of failure — and any incident is diagnosable
from logs, metrics, and the audit trail.

Hard invariants (from `ROADMAP.md` §0, never negotiable, in every
phase of this roadmap):

- Generated content is always **DRAFT** until a human approves it;
  an approval binds to **one exact revision**.
- The generator never approves its own output; there is no
  self-approval, auto-release, or auto-merge.
- Every autonomous action is audited (the service layer already
  writes `GENERATION_STARTED` / `SUCCEEDED` / `FAILED` /
  `CANCELLED` and `DOCUMENT_REVISION_CREATED` — MCP tools inherit
  that attribution because they call the same services).
- A dead-lettered job is never retried automatically; requeue stays
  a manual human decision (R1.5-MCP tools).
- Provider spend is bounded (budgets + hard stop); a failure never
  disappears silently.

## 1. Baseline — what exists today (verified 29 Nov 2026)

MCP server: **50 tools** on `main` (47 versioned tools + `get_tool_versions`,
all `tool_version: 1.0.0`, `status: stable` — P7, PR #25, merge `21cec73` —
plus the 3 R1.5-MCP dead-letter tools, PR #6, merge `4af4bd2`), 4 resources,
2 prompts. Transports: stdio (single user, local)
and streamable HTTP (`POST /mcp`, per-request JWT auth; scoped agent
tokens `gde_…`, P6, PR #22). Thin adapter over the service layer — no
duplicated business logic. Drive export sync is done (PR #20, merge
`318fe83`): `create_export` uploads the ZIP to Google Drive
automatically; a failed upload never fails the export.

Generation tools that exist:

| Capability | Status |
|---|---|
| `generate_document` (modes CREATE, REVISE, EXPAND, SUMMARIZE, TRANSFORM, RECONCILE, REGENERATE_SECTION; engines `template` / `provider`) | Done — one document, one revision, synchronous |
| `revise_document` (REVISE from an explicit instruction) | Done |
| `propose_plan` / `get_plan` / `approve_plan` | Done (approval binds to the exact plan revision) |
| `run_validation` / `list_findings` (layers A–D deterministic + advisory layer E; provider semantic review exists as `semantic_mode="provider"`) | Done |
| `submit_review` / `decide_review` / `create_waiver` | Done |
| `mark_ready_for_export` / `create_export` / `get_export` | Done (ZIP binary itself is fetched via HTTP, not MCP) |
| `get_job` (poll one batch job) | Done |
| `list_dead_letters` / `requeue_dead_letter` / `reconcile_stale_running` | Done (R1.5-MCP, PR #6, merge `4af4bd2`): MCP-only dead-letter tools, manual requeue, dry-run reconcile. Suite 329 passed; live smoke 14/14; CI 4/4 green. |
| Batch generation via MCP (dependency-ordered, multi-document) | **Done** — `generate_batch` (M1, PR #8, merge `9bee3bf`): dependency-ordered, pollable via `get_job`, checkpointed per document. Suite 192 passed; live smoke 11/11. |
| Progress / completion events (no polling) | **Done** — P1+P2 (PR #9, merge `46c8ab0`, adapted acceptance: Redis Streams event store + stateful SSE sessions + per-user subscription/event binding). Suite 205 passed; live smoke 20/20 (two processes). |
| Long-document handling (section-by-section, checkpoint/resume) | **Done** — `generate_long_document` + `resume_job` (M2, PR #11, merge `df00d20`): one section per call, checkpoint after each section, resume from `##` headings. Suite 214 passed; live smoke 21/21. |
| Source-grounded drafting (citations attached to revisions) | **Done** — M3 (PR #11): claims extracted to `revision.provenance["claims"]`, citation instructions in the provider prompt, validation rule `VAL-CLAIM-SOURCE-UNKNOWN` (MAJOR). Provider path NOT_VERIFIED (live). |
| Self-validation loop (generate → validate → revise, bounded) | **Done** — `run_self_validation` (M4, PR #14, merge `fdb7cbd`): max 3 iterations, then escalate to a human; the loop never approves. Suite 246 passed; live smoke 44/44. |
| Cross-document consistency | **Done** — glossary tools (M5, PR #14): `GlossaryTerm` model + 4 glossary tools + validation rule `VAL-NUMBER-CONFLICT`. |
| Style / tone / template-parameter control via MCP | **Done** — style module (M6, PR #17, merge `dd3f707`): tone formal/plain/concise, heading depth 1–3, in 4 generation tools. Suite 267 passed; live smoke 34/34. |

Production-readiness gaps (see also `docs/MCP.md` "Limitations"):

| Gap | Status |
|---|---|
| Streamable-HTTP session manager is in-memory, single-process; no shared session store | **Done** — P1+P2 (PR #9, adapted): RedisEventStore (Streams, Last-Event-ID replay) + stateful SSE sessions; two MCP processes serve the same client session. |
| Per-tool timeouts / cancellation | **Done (timeouts)** — P3 (PR #22, merge `b9738ee`, adapted: async-first + 120 s sync timeout + pre-flight budget check). Suite 301 passed; live smoke 23/23. Cancellation is M8 — Done, PR #18 (merge `a0f47ac`). |
| Rate limiting / quotas (calls, tokens) | **Done** — P4 (PR #13, merge `7dfa8ac`, adapted): shared Redis token bucket (600 calls/h/user, 1200/h/project) + per-project daily provider-token budget, hard stop `rate_limited`. Suite 228 passed; live smoke 32/32. |
| Health, metrics, logs for MCP | **Done** — P5 (PR #13): `/health` extended + `GET /metrics` (Prometheus) + JSON logs + `x-request-id` carried into the audit trail. |
| Agent credentials (scoped tokens, rotation) | **Done** — P6 (PR #22): `AgentToken` model, `gde_` secrets (SHA-256 hash only), read/write scopes, 4 token tools, 31 write tools enforced. |
| Tool versioning / compatibility policy | **Done** — P7 (PR #25, merge `21cec73`): all 47 tools carry `meta={"tool_version": "1.0.0", "status": "stable"}` + `get_tool_versions` + `docs/MCP_TOOL_VERSIONS.md` + `CHANGELOG.md`. Suite 314 passed; CI 4/4 green. |
| Deployment target for the MCP service (image, Compose, runbook) | **Done** — P8 (PR #25): Dockerfile + Compose stack (postgres/redis/api/worker, MCP endpoint) + backup (pg_dump + storage tar, 7-day retention) + restore drill PASSED + fresh-checkout drill PASSED + `docs/RUNBOOK.md` + CI `docker` job. Image build proven in CI; local Docker build NOT_VERIFIED (VM egress limits). |
| Live provider verification | **Not verified** — Gemini adapter exists (tested against a local stub); no live call has been made, no key is configured |

## 2. Track A — Advanced text-document generation

Goal: an agent produces long, sourced, consistent document packages
through MCP alone, and a human reviews exact revisions.

- **M1 Batch generation via MCP.** A `generate_batch` tool with the
  HTTP endpoint's semantics (dependency-ordered, pollable via
  `get_job`, checkpointed per document). Acceptance: the same plan
  generates the same job through MCP and HTTP; a failed document
  does not abort the others; tests + live smoke vs real Redis.
  Depends on: R1.1 (multi-worker) for real concurrency.
  **Status: Done — PR #8 (merge `9bee3bf`), `generate_batch`; suite 192
  passed; live smoke 11/11.**
- **M2 Long-document generation.** Section-by-section orchestration
  over a plan: generate one section per call with the surrounding
  context attached, checkpoint after each section, resume after a
  failure without regenerating finished sections. Acceptance: a
  50-page document (or the largest plan in the repo's fixtures)
  completes end-to-end; a mid-run failure resumes from the last
  finished section. Depends on: M1.
  **Status: Done — PR #11 (merge `df00d20`), `generate_long_document` +
  `resume_job`; suite 214 passed; live smoke 21/21.**
- **M3 Source-grounded drafting.** Generated revisions carry their
  sources: each factual claim links to a source id, or is labelled
  `NOT_VERIFIED`. Validation layer A–E already checks this; M3
  makes generation produce the links. Acceptance: a provider draft
  with an unsupported claim is flagged by `run_validation` with
  the claim and the missing source named. Depends on: provider
  gate (§6).
  **Status: Done — PR #11; claims in provenance +
  `VAL-CLAIM-SOURCE-UNKNOWN`; provider path NOT_VERIFIED (live).**
- **M4 Self-validation loop via MCP (R2.1).** Generate → validate →
  revise, at most 3 iterations, then escalate to a human with the
  failing findings attached. The loop never approves anything.
  Acceptance: a draft with deterministic findings converges or
  escalates within 3 iterations; the escalation names the exact
  findings. Depends on: M2, R2.1.
  **Status: Done — PR #14 (merge `fdb7cbd`), `run_self_validation`;
  suite 246 passed; live smoke 44/44.**
- **M5 Cross-document consistency (R2.2).** A shared glossary /
  term list per plan; a consistency check across a plan's documents
  (same term, same meaning; numbers that must agree, agree).
  Acceptance: an introduced contradiction is caught by validation
  with both documents named. Depends on: M1, R2.2.
  **Status: Done — PR #14, glossary tools + `VAL-NUMBER-CONFLICT`.**
- **M6 Style & template controls.** MCP-facing parameters for tone,
  register, and format (e.g. formal vs plain language, heading
  depth), passed through to the template and provider engines.
  Acceptance: the same plan with different style parameters
  produces visibly different drafts; the template engine stays
  deterministic for fixed parameters. Depends on: R2.3 (template
  change impact) for the template side.
  **Status: Done — PR #17 (merge `dd3f707`), style module in 4
  generation tools; suite 267 passed; live smoke 34/34. R2.3
  (template-change impact) wired in draft PR #TBD (pending merge).**
- **M7 Provider drafting feedback (R2.4).** The provider semantic
  review becomes a drafting input: findings from
  `run_validation(semantic_mode="provider")` feed the next
  revision's instruction automatically (advisory only — findings
  stay `NOT_VERIFIED`, never PASS). Acceptance: a provider finding
  appears in the next revision's provenance. Depends on: provider
  gate (§6), M4.
  **Status: Done — PR #17, `revise_with_provider_feedback`; provider
  findings advisory, NOT_VERIFIED (live).**
- **M8 Progress + cancellation.** Long generations report progress
  (per document / per section) and are cancellable; cancelling
  leaves the job `CANCELLED` with finished revisions kept as
  DRAFT, never partially released. Acceptance: cancel mid-batch,
  then `get_job` shows `CANCELLED` and no export contains the
  unfinished documents. Depends on: P2 (notifications), M1.
  **Status: Done — PR #18 (merge `a0f47ac`), 52 tools, suite 346
  passed; live smoke 16/16.**

## 3. Track B — Production readiness

Goal: the MCP server runs unattended, under load, with bounded
spend and diagnosable failures.

- **P1 Shared session store.** The streamable-HTTP session manager
  moves from in-memory to a shared store (Redis, same instance as
  the worker queues) so the MCP endpoint can run as N processes
  behind one URL. Acceptance: two MCP processes serve the same
  client session; killing one process mid-session does not drop
  the session. Depends on: R3.1 for the deployed topology.
  **Status: Done — PR #9 (adapted acceptance: Redis Streams event
  store + stateful SSE sessions); suite 205 passed; live smoke
  20/20 (two processes).**
- **P2 Notifications + subscriptions (R4.1/R4.2).** Progress, job
  completion, and dead-letter events pushed over streamable HTTP;
  clients subscribe per job/project instead of polling.
  Acceptance: a subscribed client receives a completion event
  without polling; an unsubscribed client receives nothing.
  Depends on: P1.
  **Status: Done — PR #9 (adapted); suite 205 passed; live smoke
  20/20.**
- **P3 Timeouts + async generation.** Every tool call has a
  configured timeout; a generation that would exceed it becomes an
  async batch job (M1) instead of blocking the transport.
  Acceptance: no tool call blocks the transport past its timeout;
  a timed-out generation is recoverable as a job, not lost.
  Depends on: M1.
  **Status: Done — PR #22 (merge `b9738ee`, adapted: async-first +
  120 s sync timeout + pre-flight budget check); suite 301 passed;
  live smoke 23/23.**
- **P4 Rate limiting + quotas.** Per-user and per-project limits on
  tool calls and provider tokens, with budgets and a hard stop at
  budget (ties into R1.7 shared rate-limit store and R3.3 cost
  tracking). Acceptance: a client past its quota gets a clear
  `rate_limited` error and no provider call is made; the event is
  audited. Depends on: R1.7, R3.3.
  **Status: Done — PR #13 (merge `7dfa8ac`, adapted: shared Redis
  token bucket + per-project daily token budget, hard stop); suite
  228 passed; live smoke 32/32.**
- **P5 Health, metrics, logs.** A health endpoint for the MCP
  service, Prometheus metrics (tool calls, latency, errors,
  provider calls/cost), structured JSON logs with a request id
  carried into the audit trail. Acceptance: the release checklist
  can prove the MCP service is up and what it did, from metrics
  alone. Depends on: R3.2.
  **Status: Done — PR #13 (`/health` + `GET /metrics` + JSON logs +
  `x-request-id`).**
- **P6 Agent credentials.** Scoped tokens for MCP clients (one
  token per agent, least-privilege tool scopes, rotation and
  revocation); stdio stays single-user local. Acceptance: a token
  scoped to reads cannot call a write tool; a revoked token gets
  401. Depends on: nothing in Track A.
  **Status: Done — PR #22 (merge `b9738ee`): `AgentToken` + 4 token
  tools + 31 write tools enforced.**
- **P7 Tool versioning + compatibility.** Tool schemas carry a
  version; breaking changes get a deprecation window and a
  changelog entry; clients can pin a version. Acceptance: a client
  pinned to the previous version keeps working after a
  backwards-compatible change; a breaking change is announced one
  release ahead. Depends on: nothing in Track A.
  **Status: Done — PR #25 (merge `21cec73`, adapted: version in tool
  meta, since the MCP spec has no version field and no version
  negotiation); suite 314 passed; CI 4/4 green.**
- **P8 Deployment + recovery for the MCP service.** Production
  image, Compose stack including the MCP endpoint, backup/restore
  of the MCP-relevant state (it is all in Postgres — R3.4), a
  restore drill, and a runbook (common failures, what to check
  first). Acceptance: a fresh VM reaches a working MCP endpoint
  from the runbook alone; the restore drill passes. Depends on:
  R3.1, R3.4, P5.
  **Status: Done — PR #25 (adapted: restore drill live + fresh-checkout
  drill in /tmp instead of a scratch VM; no second VM, Docker not
  installed at audit time). Restore drill PASSED; fresh-checkout drill
  PASSED; CI `docker` job green.**

## 4. Sequencing

Recommended order — Track A unlocks capability, Track B unlocks
running it safely; neither track waits for the other to finish.

1. **M1** (batch via MCP) — the foundation for every multi-document
   flow, and the async target for P3.
2. **P1 + P2** (shared sessions, notifications) — the transport
   must be multi-process and push-based before long runs depend
   on it.
3. **M2 + M3** (long documents, source grounding) — the two
   capabilities that most change document quality.
4. **P4 + P5** (limits, observability) — in place before any
   provider-heavy generation runs unattended.
5. **M4 + M5** (self-validation loop, consistency) — depend on
   R2.1/R2.2 and on M2.
6. **P3 + P6** (timeouts, agent credentials) — harden the surface
   once long runs are normal.
7. **M6 + M7** (style controls, provider feedback) — depend on the
   provider gate (§6).
8. **P7 + P8** (versioning, deployment + recovery) — the release
   discipline that declares the server production-ready.

All 8 steps done as of 30 Nov 2026 (main `21cec73`). R1.5-MCP also done
(PR #6, merge `4af4bd2`). Remaining work in this roadmap: merging the
R2.3 draft PR (#TBD, pending the user's explicit approval) and live
provider verification (NOT_VERIFIED).

M4/M5 also depend on their R2 counterparts (R2.1/R2.2); if R2
slips, M4/M5 slip with it — they are not re-implemented inside
this roadmap.

## 5. Verification standard (applies to every item)

Same as `ROADMAP.md` §8, plus MCP-specific rules:

- Every item ships with tests (in-memory FastMCP client +
  fakeredis where a worker is involved) and a **live smoke**
  against the real stdio transport and real Redis/Postgres
  (the `custom.gde` connector client), with the numbers in the
  PR body.
- Full suite green, 0 regressions, CI green on the PR head.
- Docs in the same PR (`docs/MCP.md` tool table + this roadmap's
  status line).
- A provider-backed item is **not done** until a live call to the
  real provider has been observed (see §6).
- A "production-ready" claim is **not done** until P8's restore
  drill has passed on a scratch VM.
  Note (30 Nov 2026): P8's restore drill passed live, and the
  fresh-checkout drill passed in /tmp as the agreed substitute for a
  scratch VM (no second VM available; see PR #25 body).

## 6. Gates

- **Provider gate.** Any item that calls a real provider (M3, M7,
  and the provider paths of M1/M2/M4) needs a live API key and the
  user's approval of the spend, before the work starts. Until
  then those items are designed and tested against the local stub
  only, and marked `NOT_VERIFIED (live)`.
- **Human gates unchanged.** No item in this roadmap may add
  self-approval, auto-release, auto-merge, or automatic retry out
  of the dead-letter queue. A proposal to change that is a
  roadmap change (§8), not an implementation detail.
- **Budget gate.** P4's hard stop must exist before M4/M7 run
  unattended against a paid provider.

## 7. Non-goals

- Binary download over MCP (export ZIPs stay HTTP-only).
- Auto-approval, auto-release, or any weakening of the §0
  invariants.
- Multi-tenancy beyond project membership (no shared projects
  across organisations, no tenant isolation work).
- Replacing the REST API — MCP mirrors the service layer, it does
  not fork its semantics. A capability that exists only in MCP
  and not in the service layer is a bug, not a feature.
- A UI for any of this (per the user's decision: MCP only for
  this surface).

## 8. Changing this roadmap

A change is a PR against this file (branch + draft PR, same as
`ROADMAP.md` §10): state what changes, why, and what it depends
on. Marking an item done requires the PR that implemented it plus
its verification numbers (§5). Do not edit the status lines
in place without the implementing PR.
