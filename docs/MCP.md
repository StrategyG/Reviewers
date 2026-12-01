# Generative Document Engine — MCP Server

The application exposes its full workflow over the [Model Context
Protocol (MCP)](https://modelcontextprotocol.io/) as a **stdio
server** built on the official Python MCP SDK (`mcp==1.21.0`,
FastMCP), and as a **streamable-HTTP endpoint** (`POST /mcp` on the
FastAPI app, with per-request JWT auth — see "HTTP transport"
below). Any MCP client (Claude Desktop, other MCP hosts) can drive
the engine: create a project, write a brief, add sources, propose and
approve a document plan, generate documents, validate them, review
and approve exact revisions, and export a versioned ZIP — without
touching the REST API.

The MCP server is a **thin adapter** over the existing service layer
(`app/services/*`). It duplicates no business logic and reimplements
no domain rule: every tool calls the same service function the HTTP
route calls, and returns the same Pydantic response shape.

Roadmap for this server — advanced text-document generation and
production readiness — lives in
[`MCP_ROADMAP.md`](MCP_ROADMAP.md) (Track A: generation, Track B:
operations). The engine-wide roadmap is
[`../ROADMAP.md`](../ROADMAP.md).

## Run

```bash
# 1. Install (adds mcp==1.21.0; see requirements.txt for the pinned
#    companion versions — pydantic 2.11.9, starlette 0.41.3,
#    sse-starlette 2.3.6 — required to stay compatible with
#    fastapi 0.115.6)
.venv/bin/pip install -r requirements.txt

# 2. Configure the single MCP user (see "Auth model" below)
export GDE_MCP_USER_EMAIL=you@example.com   # must exist in the DB

# 3. Run (stdio transport; stdout is the protocol stream)
.venv/bin/python -m app.mcp_server
# or: python -m app.mcp_server
```

The server prints one startup line to **stderr** (`gde-mcp: running
as <email>`) and fails fast (exit code 2) when `GDE_MCP_USER_EMAIL`
is unset or the user does not exist in the database. Diagnostics
always go to stderr — never stdout, which carries the MCP protocol.

## HTTP transport (streamable-HTTP)

The same FastMCP server (`build_server()`) is mounted on the
FastAPI app at `POST /mcp` (`app/mcp/http.py`, wired in
`app/main.py`). Unlike stdio, every HTTP request is authenticated
**per-request**: the caller sends its own Bearer JWT
(`Authorization: Bearer <token>`, the same token as the REST API)
and the request is resolved to that user, with the same role checks
as the REST API — no token → 401 `missing bearer token`, invalid
token → 401, non-member → `not_found` (404, existence not leaked).

- **Stateful sessions + resumability (P1).** The server keeps
  sessions (`stateless=False`): a client initializes once, then
  reuses its `mcp-session-id` on every POST and opens `GET /mcp`
  for the long-lived SSE stream that carries server-initiated
  messages (push notifications, see below). A session's events are
  stored in a **Redis event store** (`app/mcp/event_store.py`,
  Redis Streams, key `mcp:events:stream:<stream_id>`, capped at
  1000 entries per stream; `REDIS_URL` unset or unreachable →
  events are delivered live but not stored, and resumability
  degrades instead of failing the call). A client that disconnects
  reconnects with `Last-Event-ID` and the transport replays the
  missed messages from the store. Only **one** standalone GET
  stream is allowed per session (a second one is 409).
- **Session ownership is bound in Redis.** On initialize, the
  server records `mcp:session_owner:<session_id> → user_id`
  (TTL 3600 s, refreshed per request). A request carrying another
  user's session id is 401 `mcp session belongs to another user`;
  an unknown session id is 401 `unknown mcp session;
  re-initialize`. The binding means a stolen session id is
  useless to anyone but its owner, and a server restart is
  treated as normal MCP behaviour: the client re-initializes and
  gets a new session.
- **DELETE terminates the session.** `DELETE /mcp` with a valid
  session id ends it (200/202/204); later requests with that id
  are 401.
- **Live sessions are not shared between processes.** The session
  object itself lives in the serving process's memory (the SDK
  keeps sessions in an in-memory dict; there is no session store
  to plug in `mcp==1.21.0`). What IS shared in Redis: the event
  store, the session-owner binding, and the push subscriptions —
  so a client that re-initializes on another process keeps its
  subscriptions and can resume missed events, but must open a new
  transport connection. A deployment that needs session objects
  to survive a process death is not possible with this SDK
  version; run one MCP process per URL, or a load balancer with
  session affinity.
- **Client headers.** A POST must carry
  `Accept: application/json, text/event-stream`; the SDK rejects a
  bare `*/*` with 406. `GET /mcp` opens a long-lived SSE stream
  (no server-initiated messages exist, so it stays open).
- **DNS-rebinding protection is ON.** The SDK compares the `Host`
  header exactly, **including the port**, so the allowlist
  (`settings.mcp_allowed_hosts`, override with `MCP_ALLOWED_HOSTS`
  as a JSON list) carries each loopback host both bare and with a
  wildcard port: default
  `["localhost", "localhost:*", "127.0.0.1", "127.0.0.1:*",
  "testserver"]`. Without the `host:*` entries a real client on
  `127.0.0.1:8123` is rejected with 421 Misdirected Request.
  Override the list when serving under a public hostname.
- **Stdio is unchanged.** The stdio server keeps its single-user
  model; HTTP adds per-request identity on top of the same tools
  and services. One session manager exists per event loop (lazy
  start when the app runs without a lifespan, e.g. under
  `httpx.ASGITransport`).

```bash
# Run the API server (MCP HTTP rides along)
.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000
# Then, from any MCP client that speaks streamable-HTTP:
#   url: http://127.0.0.1:8000/mcp
#   headers: Authorization: Bearer <jwt>  +  Accept: application/json, text/event-stream
```

## Client configuration

### Claude Desktop (`claude_desktop_config.json`)

```json
{
  "mcpServers": {
    "generative-document-engine": {
      "command": "/home/hatch/workspace/generative-document-engine/.venv/bin/python",
      "args": ["-m", "app.mcp_server"],
      "cwd": "/home/hatch/workspace/generative-document-engine",
      "env": {
        "GDE_MCP_USER_EMAIL": "you@example.com",
        "DATABASE_URL": "postgresql+psycopg://gde_app@localhost:5432/gde"
      }
    }
  }
}
```

Adjust the paths and the `DATABASE_URL` to your checkout. The user
in `GDE_MCP_USER_EMAIL` must already exist in that database
(register via `POST /api/v1/auth/register` or `seed_admin`); the
server refuses to start otherwise.

### Any other MCP client

Any client that can spawn a stdio MCP server works the same way:
command = the repo's `.venv/bin/python`, args = `["-m",
"app.mcp_server"]`, working directory = the repo root, environment =
`GDE_MCP_USER_EMAIL` (+ `DATABASE_URL` if it differs from `.env`).

## Tools (70)

All tools return JSON. Errors are returned as MCP tool errors of the
form `[code] message`, using the same codes as the REST API
(`not_found`, `forbidden`, `conflict`, `validation_error`,
`provider_not_configured`, …). Generation failures also carry the
`job_id` so the caller can poll `get_job`.

| Tool | Role | What it does |
|---|---|---|
| `list_projects` | any member | Projects the MCP user belongs to (never the whole table) |
| `get_project` | any member | One project by UUID |
| `create_project` | — | Create a project (creator becomes OWNER) |
| `add_project_member` | OWNER/ADMIN | Add a user (by email) as a project member with a role; audited; same `project_service` as the REST API |
| `list_project_members` | any member | Members of a project with their roles |
| `remove_project_member` | OWNER/ADMIN | Remove a member; removing the last OWNER is rejected (409, guard M2) |
| `get_brief` | any member | Brief + current revision |
| `update_brief` | OWNER/ADMIN/EDITOR | Save a brief; only given fields change, rest carried over; new immutable revision each save |
| `list_sources` | any member | Sources with authority class + checksums |
| `add_source` | OWNER/ADMIN/EDITOR | Add a source: inline `content` (file source) or `reference_url`; `authority` is mandatory (PRIMARY / REFERENCE / EXAMPLE_ONLY / CONSTRAINT / UNTRUSTED); inline content is capped at 10 MB, same as the HTTP upload |
| `propose_plan` | OWNER/ADMIN/EDITOR | Deterministic plan proposal from the active brief (not an AI call) |
| `get_plan` | any member | Plan with nodes, dependencies, summary, validation |
| `approve_plan` | OWNER/ADMIN | Approve a DRAFT plan (frozen; later changes are a new revision). The validation run that justifies the decision is persisted and referenced in the audit/change log |
| `list_plan_validations` | any member | Stored plan-validation runs, newest first; the newest run carries its full per-node findings (empty before the first `POST /validate` or approval attempt) |
| `create_document` | OWNER/ADMIN/EDITOR | Create (or return) the document for a plan node |
| `list_documents` | any member | Project documents with current revisions |
| `get_document` | any member | One document with its current revision |
| `generate_document` | OWNER/ADMIN/EDITOR | Generate one revision (`mode`, `engine="template"` default / `"provider"`, `instruction`, `section`, `allow_unapproved_plan`) — with a provider configured, `"provider"` calls the Gemini adapter (see README). `style` (optional, `{"tone", "heading_depth"}` — see "Style controls (M6)" below; recorded in the revision's provenance). `run_async` (optional, P3): `null` (default) = async-first — queue the generation for a worker when a Redis queue is available and return the QUEUED job immediately (`revision: null` + a `note`); `false` = always run synchronously in-process behind the timeout guard (see "Timeouts (P3)" below). `prompt_text` + `prompt_variant_key` (optional, R2.6, tool 1.1.0): generate from an exact rendered prompt instead of the engine's assembled prompt — the text is stored verbatim in the job parameters so a worker replays the same call; a key without text, or a prompt with `engine="template"`, is rejected. A `prompt_text` without a key is ad-hoc (only its sha is recorded in provenance) |
| `revise_document` | OWNER/ADMIN/EDITOR | REVISE from an explicit instruction; new immutable revision, DRAFT. `style` (optional; omit to keep the current revision's style). `run_async` (optional, P3 — same semantics as `generate_document`) |
| `generate_batch` | OWNER/ADMIN/EDITOR | Generate a whole plan (or a subset of its nodes) as one batch job — the MCP form of `POST /document-plans/{id}/generate-batch`, same service call and job shape. With a Redis queue available the call returns immediately with the job QUEUED (poll `get_job`); without Redis it runs synchronously in-process behind the P3 timeout guard (past the timeout the call returns the still-RUNNING job with `background: true` — poll `get_job`). `node_ids` (default: all nodes, dependency order), `engine` (`"template"` default / `"provider"`), `instruction`, `template_id`/`template_version`, `stop_after` (≥ 1, then PAUSED, resumable), `allow_unapproved_plan` (explicit exception to the approved-plan gate), `style` (optional; stored on the job, so a worker run or a resume keeps it) |
| `generate_long_document` | OWNER/ADMIN/EDITOR | Generate ONE long document section by section (M2) — the MCP form of a sectional batch job: sections are the template sections, then the node's required sections, generated one per step with the already-finished sections attached as surrounding context; a new DRAFT revision holds the sections completed so far, and the job checkpoints after every section (`job.parameters.sections`, visible via `get_job`). `stop_after_sections` (≥ 1, then PAUSED, resumable via `resume_job`). A failed section stops the run; later sections stay PENDING for the next resume. With a Redis queue available the call returns immediately with the job QUEUED; without Redis it runs synchronously behind the P3 timeout guard. `engine` (`"template"` default / `"provider"`), `instruction`, `template_id`/`template_version`, `allow_unapproved_plan`, `style` (optional; stored on the job, so a resume keeps it) |
| `resume_job` | OWNER/ADMIN/EDITOR | Resume a PAUSED or FAILED batch / long-document job. SUCCEEDED documents — and, for a long-document job, SUCCEEDED sections — are never regenerated; only failed, skipped, or not-yet-attempted work runs again. A dead-lettered job cannot be resumed this way (requeue it from the dead-letter queue instead). With a Redis queue available the resumed job is re-enqueued for the worker; otherwise it runs synchronously in-process behind the P3 timeout guard |
| `run_validation` | OWNER/ADMIN/EDITOR | Deterministic validation (layers A–D) + advisory layer E; `semantic_mode="advisory"` (default) / `"provider"` (provider-backed JSON review; findings `E-PROVIDER-*`, always `NOT_VERIFIED`) |
| `run_self_validation` | OWNER/ADMIN/EDITOR | Self-validation loop (M4): validate the document's current revision, deterministically repair the repairable blocking findings (template engine) or re-generate via the provider with the findings as instruction (provider engine), re-validate — at most 3 iterations, then escalate to a human with the exact failing findings attached. The loop never approves anything and never waives anything; every new revision is DRAFT. `engine` (`"template"` default / `"provider"`), `provider_name`, `max_iterations` (1–3). A third outcome, `BACKGROUNDED` (P3): a provider repair that exceeded the synchronous timeout — the job named in `job_id` is still running; poll `get_job`, then re-run the tool |
| `revise_with_provider_feedback` | OWNER/ADMIN/EDITOR | Provider drafting feedback (M7): run a provider semantic review (`semantic_mode="provider"`) on the current revision, then revise the document with the review's `E-PROVIDER-*` findings as the revision instruction — automatically. Advisory only: the findings keep their `NOT_VERIFIED` status, and the findings the revision was written against are recorded in the new revision's `provenance["provider_feedback"]`. No findings → no revision (`feedback_applied: false`). No provider configured → `provider_not_configured`, nothing created. `engine` (`"template"` default / `"provider"`), `provider_name`, `style` (optional; omit to keep the current revision's style). P3: when the revision exceeds the synchronous timeout the call returns `feedback_applied: false` + `background: true` + `job_id` — poll `get_job`, then call the tool again |
| `list_glossary_terms` | any member | The plan's glossary terms, ordered by term |
| `add_glossary_term` | OWNER/ADMIN/EDITOR | Add one term to a plan's glossary (`term`, `definition`, optional `canonical_value` — a number the term must agree with, e.g. "100 requests per minute"); a term that already exists (case/whitespace-insensitive) is rejected (409) |
| `update_glossary_term` | OWNER/ADMIN/EDITOR | Change a term's `definition` and/or `canonical_value` (the term text itself is immutable — rename by remove + add); clearing `canonical_value` with `""` removes the number rule |
| `remove_glossary_term` | OWNER/ADMIN/EDITOR | Remove one glossary term from the plan |
| `list_findings` | any member | Findings of the latest validation run (empty before the first run) |
| `mark_ready_for_export` | OWNER/ADMIN/EDITOR | READY_FOR_EXPORT when the release threshold passes, else 409-style error listing blockers |
| `submit_review` | OWNER/ADMIN/EDITOR | Submit one exact revision for review, assign a reviewer |
| `decide_review` | assigned reviewer or OWNER/ADMIN | APPROVE / REQUEST_CHANGES / COMMENT; APPROVE binds to the exact revision. A reviewer may not approve their own revision (403), except a project OWNER — an OWNER self-approval is recorded explicitly as `self_approval_override` in the audit detail |
| `create_waiver` | OWNER/ADMIN | Waiver with reason + scope (FINDING / RULE / DOCUMENT); optional `target_revision_id` binds the waiver to one exact revision — it never waives the same finding on a later revision |
| `create_export` | OWNER/ADMIN/EXPORTER | Immutable versioned ZIP (real SHA-256 manifest); required docs must be ready or the export is blocked with the blocker list. When Google Drive is configured (see "Google Drive export sync" below) the ZIP is also uploaded to the Drive folder and the response carries `drive_upload` (`uploaded` / `failed` / `disabled` / `skipped`) plus `drive_file_id` / `drive_web_link` on the package |
| `upload_export_to_drive` | OWNER/ADMIN/EXPORTER | Upload one export package's ZIP to the configured Google Drive folder (manual upload / retry). A re-upload UPDATES the existing Drive file instead of creating a duplicate. A failed upload never touches the local export — the ZIP on disk stays the source of truth |
| `get_export` | any member | Export package metadata (manifest, hashes, documents, waivers) — including `drive_file_id` / `drive_web_link` / `drive_uploaded_at` when the package has a Drive copy |
| `get_job` | any member | Generation job status, per-document items, error |
| `get_progress` | any member | Live progress of a batch / long-document job (M8): percent, completed/unfinished document (node) ids, current document/section, cancellation state. 404 when the worker never started tracking the job |
| `request_cancel` | OWNER/ADMIN/EDITOR | Cancel a running batch / long-document job (M8): marks the job CANCELLED (audit `JOB_CANCELLED`) and sets the shared tracker flag the worker checks between documents/sections. Terminal jobs are rejected (409); a second cancel reports `already_cancelled: true` |
| `list_dead_letters` | any member | Dead-lettered jobs of a project, newest first (`state`: DEAD / REQUEUED / ALL, default DEAD; `limit` 1–100) — attempts, last error, full payload snapshot |
| `requeue_dead_letter` | OWNER/ADMIN/EDITOR | Requeue a DEAD job for a fresh attempt (manual human decision; job resumes from checkpoints, attempts reset; row stays REQUEUED as audit trail) |
| `reconcile_stale_running` | OWNER/ADMIN/EDITOR | Find RUNNING jobs of one project presumed orphaned by a dead worker; dry-run by default (`apply: false`), `apply: true` retries/dead-letters them like a worker failure |
| `bulk_job_action` | OWNER/ADMIN/EDITOR | Pause, resume, or cancel a project's jobs in one audited action (R1.8): terminal jobs are never mutated (reported as `skipped_job_ids`), other projects never touched; resume re-enqueues on the project queue; cancel is final (see "Worker watchdog + bulk job operations" below) |
| `get_finding_analytics` | any member | Recurring validation findings + waivers aggregated into advisory template-improvement suggestions (R5.1): strictly advisory (`advisory_only=true`, `auto_applied=false`) — a human applies them as a new template revision |
| `get_approval_latency` | any member | Time-in-review per document with SLA escalation (R5.2): reviews pending longer than `sla_hours` (default 48) escalate to the project owner; escalation never auto-approves |
| `export_audit_trail` | any member | One-click export of the project's full audit trail (R5.3): JSON or CSV (`format`, default `json`), oldest first, with `event_count` |
| `get_template_lifecycle` | any member of the template's project (any user for a global template) | Every revision of a template with its lifecycle state (R5.4): ACTIVE / DEPRECATED / RETIRED; a revision with no stored record is ACTIVE |
| `deprecate_template_version` | OWNER/ADMIN/EDITOR of the template's project (any user for a global template) | Deprecate one template revision (R5.4): ACTIVE → DEPRECATED; requires the replacement revision to exist + a migration guide; audited as `template.deprecated` |
| `retire_template_version` | OWNER/ADMIN/EDITOR of the template's project (any user for a global template) | Retire one template revision (R5.4): DEPRECATED → RETIRED; a never-deprecated revision cannot be retired; audited as `template.retired` |
| `get_template_migration_guide` | any member of the template's project (any user for a global template) | Lifecycle record for one template revision (R5.4): state, replacement version, migration guide |
| `get_priority_queue_depths` | any member | Waiting jobs per priority tier for one project (R1.2): plan_generation / batch / export counts, the pre-wiring per-project queue (drain tier), and the total |
| `get_job_dag` | any member | DAG execution report for one job (R1.3): topological execution order, per-node status (SUCCEEDED / FAILED / BLOCKED / PENDING), and for blocked nodes exactly which upstream nodes failed and why |
| `revalidate_template_documents` | OWNER/ADMIN/EDITOR of the template's project (any user for a global template) | Template-change impact (R2.3): re-validate every document whose current revision pins the template against one of its revisions — one BATCH impact job per affected project; returns job ids + affected document ids per project; zero affected documents creates no job |
| `get_template_impact` | any member | Per-document impact report for an impact job (R2.3): status, failing rules, validation run id and checked template version per document; a regression is a FAIL validation run, not a job failure |
| `list_revision_tasks` | any member | Revision tasks (R2.5): list OPEN/RESOLVED tasks for a project, optionally filtered by plan and status, newest first, with a per-status summary |
| `resolve_revision_task` | OWNER/ADMIN/EDITOR of the task's project | Revision tasks (R2.5): resolve a task manually with an optional note (audited); a task that is already RESOLVED is a conflict |
| `render_prompt` | OWNER/ADMIN/EDITOR | Prompt engine (R2.6): render the exact prompt text for one document — deterministic, from the approved plan's node + pinned template + plan glossary + brief snapshot + sources + upstream documents. Required clauses are reproduced verbatim in a fenced block; forbidden clauses are listed as prohibitions. Idempotent: the same inputs return the same `variant_key` + `prompt_sha256` and the same variant row. Audited (`PROMPT_RENDERED`). Optional `instruction`, `character_tags`, `media_refs`, `mode` (`CREATE` / `REVISE`) |
| `submit_prompt_qc` | OWNER/ADMIN/EDITOR | Prompt engine (R2.6): one iteration of the QC feedback loop. `verdict` (`pass` / `fail`) comes from an external check of a file/frame — `evidence_ref` (the file/frame checked) is required; the engine never invents a verdict. `pass` resolves an open `prompt_qc` task for the node (`resolution="auto_resolved_on_qc_pass"`). `fail` needs at least one `findings` entry (`{rule_id, message, evidence?}`), opens/refreshes a `prompt_qc` revision task, renders a revised prompt variant carrying the findings as QC FEEDBACK, and — unless `regenerate=false` — regenerates from it as a new DRAFT revision (`REGENERATED` / `REGENERATION_BACKGROUNDED` / `REVISED_PROMPT_READY`). `max_retakes` (1–3, default 3): past the bound the outcome is `NEEDS_HUMAN_REVISION` and the task stays OPEN (audited `PROMPT_QC_ESCALATED`). Nothing here approves, waives, or releases |
| `list_prompt_variants` | any member | Prompt engine (R2.6): a project's prompt variants, newest first (optional `node_id` / `document_id` filter): key, renderer version, prompt sha, parent key + attempt, clause/tag/media lists, use + token counters, cost (`cost_usd` is null while the variant is unpriced — `cost_basis` says `not_priced`, never 0), QC counters (passed/failed, last verdict). Prompt text is NOT returned here — use `get_prompt_variant` |
| `get_prompt_variant` | any member | Prompt engine (R2.6): one prompt variant with its full text, QC history (last 20 verdicts with evidence refs), use + token counters, and cost (null while unpriced) |
| `subscribe_to_job` | any member | Subscribe this user to push notifications for one job (see "Push notifications" below) |
| `subscribe_to_project` | any member | Subscribe this user to push notifications for every job of a project |
| `unsubscribe` | any member | Unsubscribe from a job and/or a project (`job_id` and/or `project_id`; both omitted → `validation_error`) |
| `list_subscriptions` | any member | This user's subscriptions; jobs carry their current status for catch-up after a reconnect |
| `create_agent_token` | any user | Create a long-lived agent token for the caller (P6): `name`, `scopes` (`["read"]` or `["read", "write"]` — `write` implies `read`), optional `expires_in_days` (≥ 1). Returns the metadata plus the `secret` — shown ONCE, never stored (only its SHA-256 hash). The secret authenticates as the caller over MCP streamable-HTTP only (`Authorization: Bearer gde_…`) |
| `list_agent_tokens` | any user | The caller's agent tokens (metadata only — secrets are never shown again) |
| `revoke_agent_token` | any user | Revoke one of the caller's tokens; a revoked token is refused immediately (401 at the HTTP edge and in the scope check). Revocation is permanent |
| `rotate_agent_token` | any user | Rotate one of the caller's tokens: the old token is revoked and a new one with the same name, scopes, and expiry is created; returns the new `secret` (shown once). The old secret stops working immediately |
| `get_tool_versions` | any user | Version manifest (P7): every tool with its semantic version + status (`stable` / `deprecated`); see "Tool versioning (P7)" below |

## Push notifications (P2)

Instead of polling `get_job`, a client subscribes and receives a
standard MCP `notifications/message` (level `info`, logger `gde`)
on its **streamable-HTTP GET stream** when a job reaches a terminal
state. The notification `data` is structured:

```json
{"event": "job.completed", "job_id": "<uuid>", "project_id": "<uuid>",
 "status": "SUCCEEDED", "engine": "template", "error_code": null}
```

`event` is one of `job.completed`, `job.failed`, `job.paused`,
`job.cancelled`, `job.dead_lettered`; `status` is the job's terminal
status, `error_code` the failure code when there is one. Events are
published for every terminal transition: the synchronous path and
the worker path publish from the same choke point
(`_run_batch_sync`), `cancel_job` publishes `job.cancelled`, and
the dead-letter path publishes `job.dead_lettered`.

Rules that matter:

- **Subscriptions are per user, in Redis** (`mcp:subs:user:<id>:jobs`
  / `:projects` plus reverse sets per job/project), so they survive
  a process death and a session re-establishment. Delivery is
  best-effort: without Redis the subscribe tools fail with
  `[service_unavailable]` instead of silently dropping the
  subscription.
- **Delivery needs a live session.** The serving process keeps a
  per-process registry of live sessions (`app/mcp/live_sessions.py`);
  a fan-out loop per process (`app/mcp/fanout.py`) subscribes to
  the Redis channel `gde:mcp:events` and pushes each event to the
  live sessions of its subscribed users. Any tool call re-registers
  the calling session, so a client that re-initializes on a new
  process is deliverable again the moment it calls any tool (its
  natural `list_subscriptions` catch-up does this) — no fresh
  subscribe call is needed.
- **Membership is re-checked at send time.** A user removed from
  the project after subscribing receives nothing; a non-subscriber
  receives nothing. Subscribing is a manual human decision — the
  server never subscribes on the client's behalf and never loops
  a requeue from a notification.
- **Over stdio there is no push.** A stdio session is a one-shot
  process with no GET stream: subscribing records the
  subscription, but nothing can be delivered to it. Use
  streamable-HTTP for notifications.

## Long documents (M2) + source grounding (M3)

`generate_long_document` generates ONE plan node as a long
document, section by section, instead of all at once:

- **Sections.** The section list is the template's sections first,
  then the node's `required_sections` the template does not already
  define — exactly the sequence a whole-document CREATE would
  render. Each section is generated with the already-finished
  sections attached as surrounding context (template engine: a
  continuity line naming them; provider engine: their full text in
  the section prompt), so a later section continues the document
  instead of restarting it.
- **Checkpoint after every section.** Each completed section saves
  a new DRAFT revision whose content is the sections completed so
  far (plus a fresh Provenance section); the job row checkpoints
  the per-section statuses in `job.parameters.sections`
  (`{title, status, revision_id, revision_version, attempts,
  error}`), visible through `get_job`. Intermediate revisions run
  the post-generation checks without the required-section rule
  (later sections do not exist yet); the final section's save runs
  the full check.
- **Resume without regenerating finished sections.** A PAUSED
  (via `stop_after_sections`, or a pause/cancel between sections)
  or FAILED job resumes with `resume_job`. Finished sections are
  recovered from the document's current revision — the revision
  content is the source of truth, so even a crash between the
  revision commit and the checkpoint commit cannot duplicate a
  section. A failed section stops the run (later sections stay
  PENDING); the resume retries from the failed section.
- **Job shape.** A long-document job is a BATCH job with one
  document item and `parameters.sectional=true` — no new job kind,
  no migration. The worker entry point and `resume_job` work
  unchanged, and P2 push events fire for its terminal states from
  the same choke point.

Source grounding (M3) applies to **every** generated revision, not
only long documents:

- Every revision's `provenance["claims"]` carries the structured
  per-claim source record extracted from what was actually
  generated: `{claim, source_id, locator, status}` with status
  `SUPPORTED` (the cited source exists in the project),
  `UNRESOLVED` (the cited source id is unknown — the claim must
  not be trusted), or `NOT_VERIFIED` (the generator labelled the
  line unsupported itself). Template citations (`[SOURCE_FACT]
  Source "…" (…, locator …): "…"`) and provider citations
  (`[SOURCE_FACT: <source_id> @ <locator>]`) are both parsed; a
  factual-looking line with no citation at all is not listed here
  — layer D (`VAL-UNSUPPORTED-CLAIM`) flags those from the raw
  text instead.
- The provider prompt (whole-document and section-scoped) instructs
  the provider to cite every factual claim in the
  `[SOURCE_FACT: <source_id> @ <locator>]` form using only the
  listed sources, and to write unsupported claims as
  `[NOT_VERIFIED] <claim>` instead of inventing a citation.
- Validation layer D has a new rule, `VAL-CLAIM-SOURCE-UNKNOWN`
  (MAJOR): any claim in `provenance["claims"]` with status
  UNRESOLVED fails the run, and the finding names the claim and
  the unknown source id. Together with `VAL-UNSUPPORTED-CLAIM`
  (unlabeled factual lines → `NOT_VERIFIED` with the claim in
  evidence), a provider draft with an unsupported claim is flagged
  by `run_validation` with the claim and the missing source named.
- **Provider gate (honest).** No live provider is configured in
  this deployment, so the provider paths of M2/M3 are designed and
  tested against test-only stub adapters only and remain
  `NOT_VERIFIED (live)` until a real provider call is observed
  with a configured key and the user's approval of the spend.

Invariants (identical to the REST API):

- Generated content is always **DRAFT** until a human approves it.
- An approval binds to **one exact revision**; a later revision is
  unapproved until a human approves it. Generation never approves
  its own output.
- `engine="template"` produces a deterministic draft labelled
  `TEMPLATE_DRAFT` (front matter `generation_mode:
  TEMPLATE_DRAFT`) — not AI output and not mock provider content.
- `engine="provider"` with no provider configured fails with
  `[provider_not_configured]` and creates **no** revision.
- `semantic_mode="provider"` in `run_validation` fails the same way
  when no provider is configured; `"advisory"` is labelled heuristic
  and never PASS.
- Nothing here invents facts, IDs, timestamps, or hashes.
- **Dead-letter operations are manual-only (R1.5, MCP only — no HTTP
  endpoints, no UI).** A dead-lettered job is never retried
  automatically; `requeue_dead_letter` is the human's decision, and
  the tool must never be called in a loop. `reconcile_stale_running`
  is dry-run by default and scoped to one project; a long batch is
  never double-run.

## Self-validation loop (M4) + cross-document consistency (M5)

`run_self_validation` closes the generate → validate → repair loop
inside one tool call (ROADMAP R2.1, implemented in the service layer
— `app/services/self_validation.py` — with the MCP tool as a thin
wrapper):

- **One attempt = one validation run + one repair.** The loop
  validates the document's current revision (semantic mode
  advisory), takes the *blocking* findings only (FAIL, level
  `error`, severity CRITICAL/MAJOR, not waived), and repairs the
  repairable ones. Repairable rules: `VAL-REQUIRED-SECTIONS`
  (missing section is generated and inserted in the right
  required-section position), `VAL-SECTION-ORDER` (required
  sections are reordered), `VAL-TERM-CONFLICT` (the conflicting
  definition line is rewritten to the plan-glossary definition,
  else the sibling's), `VAL-DATE-CONFLICT` (the date value is
  replaced with the canonical one), `VAL-NUMBER-CONFLICT` (the
  number near the term is replaced with the canonical one),
  `VAL-CLAIM-SOURCE-UNKNOWN` (the unsupported citation is
  relabelled `[NOT_VERIFIED]`). `VAL-PLACEHOLDER` is deliberately
  **not** repairable — it needs information from a human.
- **Bounded: at most 3 iterations.** Each repair saves a new DRAFT
  revision (template engine: deterministic text operations on the
  current content; provider engine: a REVISE generation with the
  blocking findings as the instruction, one provider call per
  attempt). A repair that changes nothing escalates immediately
  (no infinite loop). After the third failed attempt the loop
  escalates: outcome `ESCALATED`, the exact failing findings
  attached, the reason naming the bound. The result carries the
  full per-iteration trace (`attempt`, `revision_version`,
  `validation_run_id`, blocking findings, repairs applied) and the
  final revision.
- **The loop never approves anything.** Every revision it writes is
  DRAFT, no approval row is ever created, and it never waives a
  finding. Convergence is recorded as the audit event
  `self_validation.converged`, escalation as
  `self_validation.escalated`. A document with no revision, a
  `max_iterations` outside 1–3, or an unknown engine is rejected
  before the loop starts; a provider error (e.g. no provider
  configured) is a caller error, not an escalation.

Cross-document consistency (M5) is the glossary plus two new
validation rules:

- **Plan glossary.** One canonical term list per plan
  (`glossary_terms` table, unique per plan on the normalized term;
  migration `f4a5b6c7d8e9`). A term has a `definition` and an
  optional `canonical_value` — a value the term must agree with,
  typically a number ("100 requests per minute"). Terms are managed
  through the four glossary tools; every write is audited
  (`glossary.term.added` / `.updated` / `.removed`).
- **Layer C checks against the glossary and across siblings.**
  `VAL-TERM-CONFLICT` now also fires when a document's definition
  differs from the plan glossary (the finding names the glossary
  and carries `glossary_term_id`). New rule `VAL-NUMBER-CONFLICT`
  (MAJOR): for every glossary term whose canonical value contains
  a number, the number near the term in the document must agree
  with the canonical number — and with every sibling document's
  number for the same term (the finding names the sibling by title
  and carries `other_document` + `other_value`). The "number near
  a term" heuristic is documented in the code: the nearest number
  after the term's first mention in the sentence that mentions it,
  else the nearest before it; numeric comparison, so "100" equals
  "100.0". A document with no glossary terms, labelled dates, or
  checked numbers still reports the layer-C pass finding.
- **Provider gate (honest).** No live provider is configured in
  this deployment, so the provider path of the loop is designed
  and tested against a test-only stub adapter only and remains
  `NOT_VERIFIED (live)` until a real provider call is observed
  with a configured key and the user's approval of the spend.

## Style controls (M6) + provider drafting feedback (M7)

**Style (M6).** Every generation tool that creates revisions
(`generate_document`, `revise_document`, `generate_batch`,
`generate_long_document`) accepts an optional `style` object:

```json
{"tone": "formal" | "plain" | "concise", "heading_depth": 1 | 2 | 3}
```

- `tone` selects the register of the template engine's label
  lines. `formal` (default) is the historical wording — a
  `formal` draft is byte-identical to every draft generated
  before M6. `plain` uses short, everyday phrasing
  ("What this document is for: …"); `concise` uses short labels
  ("Purpose: …"). Only the connective labels change — quoted
  facts, markers and section titles never do.
- `heading_depth` controls the heading structure inside each
  section: `1` is flat (historical); `2` groups the body under
  `###` sub-headings (Requirements, Sources, Upstream, Notes);
  `3` adds a `####` heading per source fact / upstream
  reference. Section titles themselves always stay `##`, so the
  required-section checks keep working — a depth-2 draft
  validates clean.
- Precedence: an explicit per-call style wins; otherwise the
  brief's `tone` is honoured when it names a known tone;
  otherwise the default. For a REVISE-family call with no
  explicit style, the style the target revision was written in
  is kept (so revising a plain document stays plain). The
  self-validation loop (M4) preserves the revision's style
  through its repairs the same way. The style used is recorded
  in every revision's `provenance["style"]`, and for batch /
  long-document jobs it is stored on the job
  (`job.parameters.style`), so a worker run or a resume keeps it.
- Provider engine: the style is passed to the provider as a
  "Style rule (M6)" paragraph in the prompt (same for the
  section-scoped prompt). The provider is instructed, not
  forced — its output is still checked by the post-generation
  checks. The caller's `instruction` is likewise appended to
  both provider prompts as "Additional instruction" — previously
  the instruction was assembled into the context but never
  reached the prompt, so a provider REVISE could not act on the
  findings it was given (fixed here; this also makes M4's
  provider path real).
- An invalid style (unknown tone, `heading_depth` outside 1–3,
  unknown key, non-object) is rejected with
  `validation_error` before any job row or revision is created.

**Provider feedback (M7).** `revise_with_provider_feedback`
(ROADMAP R2.4) makes the provider semantic review a drafting
input: it runs `run_validation(semantic_mode="provider")` on
the current revision, takes the `E-PROVIDER-*` findings, builds
the revision instruction from them, and generates a REVISE
revision (template engine by default — deterministic; provider
engine when asked, one generation call). The findings the
revision was written against are recorded in the new revision's
`provenance["provider_feedback"]` — that is the acceptance
check. The review run itself is persisted before any
generation, so it survives even if the revision that follows
fails. When the review returns no findings, no revision is
created. When no provider is configured the call fails with
`provider_not_configured` and creates nothing. Advisory only:
the findings keep their `NOT_VERIFIED` status, the tool never
approves and never waives, and the new revision is DRAFT.

**Provider gate (honest).** No live provider is configured in
this deployment, so both provider paths (the M6 style paragraph
in a provider prompt, the M7 review + provider REVISE) are
designed and tested against test-only stub adapters only and
remain `NOT_VERIFIED (live)` until a real provider call is
observed with a configured key and the user's approval of the
spend. R2.3 (template-change impact), which the roadmap lists as
M6's template-side dependency, is NOT implemented here: M6 is
the per-call style surface only; reacting to template changes
remains open work.

## Timeouts + async-first generation (P3) + agent tokens (P6)

**Why P3 exists.** A tool call is a synchronous function the
FastMCP SDK runs on a thread it cannot interrupt, and the MCP
client (this connector: 120 s) times out first. The worst case
before P3 was `generate_single` with a provider: 3 attempts ×
120 s provider timeout ≈ 360 s of silence — the caller never
received a job id and the generation was lost to it. P3 removes
that hole in two ways (adjusted acceptance, agreed with the
user — a literal server-side tool-call timeout cannot be built
on this SDK).

**Async-first single generation.** `generate_document` /
`revise_document` take `run_async` (`null` = auto, like
`generate_batch`): with a Redis queue available the work becomes
a QUEUED one-node BATCH job — mode, section, target format,
target revision, style, and provider feedback travel in
`job.parameters`, and the worker reconstructs the whole call
from them — and the tool returns the job immediately (`revision:
null` + a `note`; poll `get_job`). `run_async: true` always
queues (falling back to synchronous when the enqueue fails);
`run_async: false` always runs synchronously, behind the guard.
REST stays synchronous (`run_async=False`): a backgrounded REST
generation answers 202 with the job instead of timing out.

**Timeout guard.** Without a queue, every generation runs in a
worker thread with its own session and the caller waits at most
`mcp_sync_generation_timeout_seconds` (default 120, env
`MCP_SYNC_GENERATION_TIMEOUT_SECONDS`, `0` forces the
backgrounded path — used by the smoke test). Past the timeout the
call returns the still-RUNNING job with
`parameters.backgrounded=true`; the thread finishes it
in-process and the caller polls `get_job`. A job that finished
between the timeout and the re-read is reported by its real
outcome. The guard covers `generate_single` (both engines),
`generate_batch`, `generate_long_document`, and `resume_job`
(a resumed job is marked RUNNING first, so the worker entry
point — which refuses PAUSED jobs — accepts it).
`run_validation` is NOT guarded: its provider semantic review is
exactly one adapter call, bounded ≈ one provider timeout.
`run_self_validation` (M4) and `revise_with_provider_feedback`
(M7) pass `run_async=False` and report a backgrounded repair
instead of blocking: M4 returns outcome `BACKGROUNDED` with the
`job_id` (no loop-outcome audit event — it is neither a
convergence nor an escalation; poll `get_job`, then re-run the
loop, which is idempotent against the current revision); M7
returns `feedback_applied: false` + `background: true` +
`job_id`.

**Budget pre-flight (P3/P4).** An already-exhausted provider
token budget is refused synchronously, before any job is queued
or any provider is resolved — `generate_single` returns a FAILED
job + `rate_limited`, exactly as the pre-P3 sync path behaved.
A budget that runs out mid-generation is still enforced by the
in-run check in `_generate_one` (worker or guard thread).

**Agent tokens (P6).** Long-lived bearer credentials for MCP
clients (CI jobs, scripts, other agents) over streamable-HTTP
only: `Authorization: Bearer gde_<secret>`. The secret is
`gde_` + 32 URL-safe random bytes; only its SHA-256 hash is
stored, and it is shown exactly once at creation / rotation.
Tokens act as their owner (project roles still apply per tool)
and carry scopes — `read` (read tools only) or `write` (read +
write tools). Scope enforcement is an explicit `WRITE_TOOLS`
set (31 of 47 tools) checked in `_session` after the rate
limit; a read-scoped token calling a write tool gets
`[forbidden]`, a revoked/expired token id gets `[unauthorized]`
(the row is re-loaded in the tool's own session, so a token
revoked after the HTTP middleware authenticated the request is
refused). Token management tools operate on the caller's OWN
tokens only (no `user_id` parameter), and a read-scoped token
cannot create a token (no privilege escalation). The middleware
authenticates a `gde_` bearer by hash lookup (unknown / revoked
/ expired → 401), binds the token id alongside the user id, and
updates `last_used_at` best-effort (a failed touch never breaks
the request). REST still requires a JWT; stdio stays single-user
local (the token tools work there too, so the first token can be
created over stdio). Rotation revokes the old token and creates
a new one with the same name, scopes, and expiry. Tokens have
no project scope — a token's owner still needs a project
membership (with the right role) for every project-scoped tool.

## Progress + cancellation (M8)

The worker reports progress as a batch runs, and an operator can stop
a running batch between documents (or between sections for a
long-document job):

- **Tracking.** At the start of a run the worker opens a progress
  snapshot for the job (document ids = plan node ids, total units =
  document or section count). After every checkpoint commit it
  reports the finished document (batch) or section (long document)
  with its revision id; a resumed run syncs its already-SUCCEEDED
  checkpoints instead of restarting at 0%. The snapshot lives in
  shared Redis (`gde:mcp:progress:{job_id}`, 24 h TTL) with an
  in-process copy, so the MCP server and the worker see the same
  state across processes. A snapshot from a previous SUCCEEDED/FAILED
  run is restarted; a CANCELLED snapshot is kept so the cancel check
  fires instead of silently restarting a cancelled job.
- **`get_progress`** (any member) returns the snapshot: `status`
  (`RUNNING` / `SUCCEEDED` / `FAILED` / `CANCELLED`), `percent`,
  `completed_document_ids` / `completed_revision_ids`,
  `unfinished_document_ids`, `current_document_id` /
  `current_section`, `cancelled` / `cancelled_by` / `cancel_reason`.
  A job the worker never started tracking is 404.
- **`request_cancel`** (OWNER/ADMIN/EDITOR) marks the job CANCELLED
  through the existing cancel path (audit `JOB_CANCELLED`,
  `job.cancelled` event) and sets the tracker flag
  (`gde:mcp:cancel:{job_id}`) the worker checks between documents /
  sections, alongside the DB `cancel_requested` flag — either half
  stops the run at the next checkpoint. Terminal jobs are rejected
  (409); cancelling an already-cancelled job reports
  `already_cancelled: true`. A job the worker never tracked (still
  QUEUED) is cancelled through the DB flag alone.
- **Export guard.** A document left unfinished by a cancelled job
  never ships in an export: `create_export` excludes it (optional
  document, listed in `excluded_documents` with reason
  `cancelled_job_unfinished`) or blocks the export with 409
  (required document, or explicitly selected). Finished revisions
  stay DRAFT and are never auto-released by a cancel. The guard is
  scoped per project — another project's cancelled job never affects
  an export.
- **Fail-safe.** Progress is observability, not the generation
  itself: every worker hook (start / report / cancel check /
  mark-failed) swallows tracker or Redis failures and logs a warning,
  so a tracker outage never fails a generation. A batch that ends
  FAILED marks its snapshot FAILED so `get_progress` stays truthful
  instead of reporting RUNNING forever.

Tests: `tests/test_mcp_m8_wiring.py` (14 tests — tools, worker hook,
failed batch, sectional progress, export guard, cross-project
isolation) on top of the tracker unit tests in
`tests/test_mcp_m8.py`.

## Worker watchdog + bulk job operations (R1.6/R1.8)

- **Watchdog (R1.6).** The long-running worker (`python -m app.worker`)
  also runs a `WatchdogLoop` in a daemon thread: every
  `WORKER_WATCHDOG_INTERVAL_SECONDS` (default 60s) it sweeps for RUNNING
  jobs untouched longer than `worker_stale_running_minutes` (default 15
  min) and reconciles them exactly like a worker failure — retry with
  backoff, or dead-letter when attempts are exhausted — then promotes
  due retries. The staleness threshold is the guard: a legitimately
  long-running batch touches its job row every checkpoint, so it is
  never stale and never double-run. A failed sweep is logged and
  recorded in the loop history; it never crashes the worker. The
  manual `python -m app.worker reconcile` command (and the
  `reconcile_stale_running` tool) expose the same sweep on demand
  (dry-run by default). The loop does not run in `--once` mode.
- **`bulk_job_action`** (OWNER/ADMIN/EDITOR) pauses, resumes, or
  cancels a project's jobs in one audited action. `pause` affects
  QUEUED / RUNNING / RETRY_QUEUED jobs; `resume` affects PAUSED jobs
  only — it never auto-requeues dead-lettered or FAILED jobs
  (requeue a dead-lettered job with `requeue_dead_letter` instead);
  `cancel` affects QUEUED / RUNNING / RETRY_QUEUED / PAUSED jobs and
  is final. Terminal jobs (SUCCEEDED, FAILED, CANCELLED) are never
  mutated and are reported as `skipped_job_ids`; jobs of other
  projects are never touched. The operation is recorded as ONE audit
  event (`job.paused` / `job.resumed` / `job.cancelled` on the
  project, with `operation_id`, affected and skipped ids in the
  detail). Resume re-enqueues on the project's queue (R1.1 fairness,
  not the legacy queue); when Redis is unavailable the resumed jobs
  stay QUEUED in the database and `re_enqueued_count` reports how
  many actually reached the queue. Cancel sets `cancel_requested`
  (mirror of `cancel_job`), so an in-flight batch stops after its
  current document — the worker re-reads the job row between
  documents and checks both the DB flag and the status.

Tests: `tests/test_mcp_r1_6_r1_8_wiring.py` (4 tests — bulk tool
pause/resume/cancel with audit + queue routing, roles/errors, and
the watchdog loop reconciling a stale job on its own + surviving a
failed sweep) on top of the service unit tests in
`tests/test_worker_r1_6_r1_8.py`.

## Sync-path redelivery + governance (R1.4+R5)

- **R1.4 — sync-path redelivery.** When Redis is down, `generate_batch`
  / `generate_document` run in-process behind the P3 timeout guard.
  That path used to fail a job at the first unexpected exception; it
  now gets the same retry / dead-letter semantics as the Redis path:
  the sync thread wraps the run in `execute_sync_with_redelivery`
  (`worker_max_attempts`, default 3; `worker_backoff_seconds`,
  default `5,15,45`). Each failed attempt records `RETRY_QUEUED` +
  `next_retry_at` + a `JOB_RETRIED` audit (batch jobs are re-claimed
  by the next attempt; single jobs stay RUNNING — the worker never
  claims singles, so parking one as `RETRY_QUEUED` would strand it).
  A job cancelled / paused mid-run is never resurrected by a retry
  or dead-lettered. On the last attempt the job is dead-lettered
  directly (same row + `worker_attempts_exhausted` code +
  `JOB_DEAD_LETTERED` audit as the worker path) — there is no Redis
  queue to schedule a retry through. A job that fails once and then
  succeeds has its stale retry error fields cleared, so a SUCCEEDED
  row never carries an error. The P3 timeout guard is unchanged:
  worst-case backoff (5 + 15s) fits inside the 120s guard; past the
  guard the thread keeps retrying in the background like any other
  backgrounded run. Scope note: the wrapper retries exceptions
  escaping to the thread entry — the same scope as the worker's
  `handle_worker_failure`. Failures handled inside a run (a
  deterministic validation failure, a per-item failure) keep their
  existing handling and are not retried by the wrapper.
- **R5.1 — finding/waiver analytics** (`get_finding_analytics`).
  Findings and waivers of a project are aggregated by (rule, section)
  and recurring ones (count ≥ `recurrence_threshold`, default 2) are
  proposed as template improvements — strictly advisory. Waivers map
  by scope: RULE → the waived rule (section `general`), FINDING → the
  finding's rule/section, DOCUMENT → rule `UNKNOWN` / section
  `general`.
- **R5.2 — approval latency** (`get_approval_latency`). Time-in-review
  per document; submitted time is the review's `created_at`. Reviews
  pending longer than `sla_hours` (default 48) escalate to the project
  owner (`escalated_to_owner_id`, `auto_approved: false`) — escalation
  only notifies, it never approves.
- **R5.3 — audit export** (`export_audit_trail`). The first read
  surface over the audit log: every `AuditEvent` of the project,
  oldest first, as JSON or CSV.
- **R5.4 — template lifecycle** (`get_template_lifecycle`,
  `deprecate_template_version`, `retire_template_version`,
  `get_template_migration_guide`). Lifecycle state is durable: the
  in-memory `TemplateLifecycleRegistry` (pure transition logic) is
  hydrated from `template_lifecycle` rows and persisted back — it
  cannot survive across MCP stdio calls on its own, so a database
  table (`alembic 59eec2d58166`) is the store. A revision with no row
  is ACTIVE. `deprecate` requires ACTIVE + an existing replacement
  revision + a migration guide; `retire` requires DEPRECATED. Both
  writes are audited (`template.deprecated` / `template.retired`,
  actor recorded). Access: project-scoped templates require project
  membership (WRITE_ROLES for writes, READ_ROLES for reads); global
  templates are shared infrastructure — any authenticated MCP user
  may act on them.

Tests: `tests/test_mcp_r1_4_r5_wiring.py` (9 tests — sync batch
retry-then-succeed, sync batch exhaust-into-dead-letter, redelivery
guards, sync single retry-keeping-RUNNING, analytics advisory-only,
latency escalation without auto-approval, audit JSON+CSV export,
lifecycle persistence + transition enforcement + roles/errors) on top
of the service unit tests in `tests/test_r1_4_r5_governance.py`
(6 tests) and the redelivery helpers in `app/services/redelivery.py`.

## Priority queues + Job DAG (R1.2+R1.3)

- **R1.2 — priority queues, PER PROJECT.** Each project has its own
  set of tier LISTs in Redis
  (`{queue_key}:{project_id}:priority:{plan_generation|batch|export}`),
  popped highest-tier first with a per-project starvation guard
  (after 4 consecutive PLAN_GENERATION pops for a project, the next
  pop is forced from a lower tier of that project). The worker still
  round-robins ACROSS projects (R1.1 fairness is kept): priority
  never lets one project jump another project's turn. The tier for a
  job is derived from its shape — SINGLE-kind jobs and one-node BATCH
  jobs (the async-first single generation, P3, creates a one-node
  BATCH job, not a SINGLE row) ride PLAN_GENERATION; multi-node
  BATCH jobs ride BATCH; EXPORT is reserved (exports are synchronous
  today, so the tier is normally empty). Retries keep their original
  tier: promotion resolves it from the job row
  (`redelivery.resolve_job_priority`, used by the worker loop and the
  watchdog sweep alike). Payloads enqueued before the wiring sit in
  the old per-project queue and drain as the project's lowest tier;
  the legacy single queue still drains last, globally. The old
  `BLMPOP`-over-project-queues pop is replaced by a polling pop
  (same `dequeue_job_id` contract: None on timeout, malformed
  payloads logged and skipped) because a single blocking pop cannot
  express a guard that depends on per-project state.
- **R1.3 — Job DAG.** The batch driver (`_run_batch_items`) runs the
  job's items through `job_dag.execute_dag`: nodes in topological
  order (same edge rules as `generation_service.topological_order` —
  only REQUIRES / DERIVES_FROM / INFORMS count, REQUIRED_BY flips
  the edge, dependencies on nodes outside the job are dropped), a
  node's failure BLOCKs only its dependents (with the exact reason:
  which upstream failed and its error), and a dependency cycle fails
  closed with `ValidationError` before any generation. Pause /
  cancel / `stop_after` raise `DagStop` — a clean stop, not a node
  failure — so the remaining nodes stay PENDING for a later resume.
  The persisted checkpoint vocabulary stays SKIPPED for blocked
  nodes (their error carries the DAG's exact reason); `get_job_dag`
  rebuilds the report from the checkpoints (SKIPPED reads as
  BLOCKED), so it works for finished, running, and never-started
  jobs. Sectional (M2) jobs still dispatch to the section runner —
  the DAG applies to the plain batch path only.

Tests: `tests/test_mcp_r1_2_r1_3_wiring.py` (8 tests — worker
round-robin fairness across projects, guard within one project,
enqueue tier mapping single-vs-batch, retry promotion keeping the
single tier, DAG failure blocking only dependents with the exact
reason, DAG failure leaving an independent branch running, cycle
fail-closed, pause stopping cleanly with remaining nodes PENDING,
plus the two MCP tools' roles/errors) on top of the service unit
tests in `tests/test_worker_r1_2_r1_3.py` (9 tests, incl. the
per-project guard isolation and the legacy-queue drain tier).

## Template-change impact (R2.3)

- **Automatic.** When a template revision lands (`create_template_revision`), the engine re-validates every document built on it: one BATCH impact job per affected project (the per-project queues of R1.2 — a global template can touch many projects), each job checking the CURRENT revision of every document whose current revision pins the template (any version). Zero affected documents creates no job. If the queue is down, the revision call runs the impact jobs synchronously in-process behind the P3 timeout guard instead of failing — the revision itself never fails because the impact path broke (fail-safe try/except around the auto-enqueue).
- **The check.** `run_validation` takes an optional `template_revision_id` override: layer B (front matter / data blocks / length) and the schema part of layer A are checked against the NEW template revision (its `content.schema_id` / `schema_version`, falling back to the newest schema revision, then the pinned schema), while the pinned template version is recorded alongside the checked one in `run.evidence["template_impact"] = {template_id, checked_version, pinned_version}`. No new table, no migration — the override is a call parameter, the record is JSONB evidence.
- **A regression is a finding, not a failure.** An item whose validation run FAILS (with `failing_rules` naming the rules the new template broke) is itself SUCCEEDED — the check ran — and the job SUCCEEDS when every document was checked. Only a validation that could not run fails its item (and the job, `template_impact_partial_failure`). Re-validation never rewrites a document: no new revision, status stays DRAFT.
- **Manual.** `revalidate_template_documents(template_id, template_version?=latest, semantic_mode?="advisory")` creates the same fan-out on demand (provider mode refuses with `provider_not_configured` when no provider is configured); `get_template_impact(job_id)` reads the per-document report. `get_job_dag` refuses an impact job — it has no plan DAG — and points at `get_template_impact`.
- **Priority + resume.** The marker `parameters["template_impact"]` is checked BEFORE the shape rule in `priority_for_job`, so even a one-document impact job rides the BATCH tier (and `redelivery.resolve_job_priority` keeps the tier on retry). The driver runs sequentially per document with a checkpoint commit after each one and checks pause/cancel BETWEEN documents (never from inside a validation call — a second session's UPDATE on the job row mid-run would deadlock, PR #21 lesson). Resume re-checks only PENDING/FAILED items and never re-validates a SUCCEEDED one.

Tests: `tests/test_r2_3_template_impact.py` (12 tests — validation override flags a new front-matter field / compatible change is silent, discovery spans projects and only counts current revisions, auto-enqueue fan-out per project on the BATCH tier, zero-affected creates nothing, sync fallback without a queue, one-document tier, driver end-to-end + isolated item failure with resume + pause between documents) and `tests/test_mcp_r2_3_wiring.py` (6 tests — the two tools end-to-end incl. reviewer read, zero-affected, argument/provider errors, `get_template_impact` refusing a non-impact job, `get_job_dag` refusing an impact job, 66-tool inventory).

## Revision tasks (R2.5)

- **What a revision task is.** A failed batch node is revision work, not a dead letter: the engine records it as a row in `revision_tasks` — `plan_id`, `node_id`, `document_id`, the surfacing `job_id`, the exact error (`"<code>: <message>"` plus `error_code`), the attempt count, and a lifecycle `OPEN` → `RESOLVED` with `resolution` (`auto_resolved_on_success` | `manual`), `resolved_by_id`, `resolved_job_id`, and timestamps. One OPEN task per (plan, node) — a partial unique index — so a node that fails again refreshes the same task (latest error + job) instead of duplicating it; a RESOLVED task is never reopened, a later failure creates a new one. Creation and resolution both write audit events (`revision_task.created` / `revision_task.resolved`).
- **When it is created.** When a batch run SETTLES with a FAILED item — a normal end (`batch_partial_failure`) or a clean `DagStop` (pause/cancel). A failure the engine recovers from on its own creates no task: bounded provider retries inside `_generate_one`, and a run that raises unexpectedly (redelivery retries it, up to 3 deliveries) never reaches the creation point. SKIPPED dependents get no task — they never ran; the upstream failure's task covers the work. Sectional (M2) failures are a different entity and stay out of scope.
- **When it resolves.** Automatically, when a later run (resume or a new job) generates that node successfully — `resolution="auto_resolved_on_success"`, `resolved_job_id` naming the resolving run. Or manually, via `resolve_revision_task` (OWNER/ADMIN/EDITOR, optional note, audited); resolving an already-RESOLVED task is a conflict.
- **Fail-safe.** The bookkeeping never fails the run: both sync points catch all exceptions, roll back only their own work, and log. A run that cannot reach a sync point creates nothing.
- **The outcome table.** `get_job_dag` now carries a `revision_task` key on every node result — null for a node that never failed, the task (id, status, resolution) for a FAILED node, including a task resolved by a later successful run. BLOCKED/SKIPPED nodes carry none (they have no task of their own).

Tests: `tests/test_r2_5_revision_tasks.py` (9 tests — failed node creates an OPEN task with the exact error, skipped dependents get none, a transient failure that recovers creates none, resume success auto-resolves, a repeated failure refreshes instead of duplicating, a resolved task is not reopened by a later failure, manual resolve + double-resolve conflict, pause after a failed node still creates the task, list filters + unknown task + bad status) and `tests/test_mcp_r2_5_wiring.py` (5 tests — the two tools end-to-end incl. reviewer read / reviewer cannot resolve, filters, `get_job_dag` carrying the task id per node, manual resolve + conflict, resume success auto-resolving via MCP, 66-tool inventory).

## Prompt engine (R2.6)

- **Clauses live on the plan node.** `DocumentNode.required_clauses` / `forbidden_clauses` (JSONB, max 50 per node, max 2000 chars each, stripped, empties dropped) are the per-document verbatim contract, set via `add_node` / `update_node` while the plan is DRAFT, carried through `revise_plan`, and surfaced in the generation context. The deterministic proposer does not infer clauses.
- **Validation rules.** `VAL-REQUIRED-TEXT` / `VAL-FORBIDDEN-TEXT` (layer B, MAJOR, blocking; ruleset `validation-ruleset-1.1`) check generated output against the node's clauses with whitespace-collapsed, case-sensitive substring matching — a paraphrase does not satisfy a required clause, and a line-wrap does not hide a forbidden one. They are deliberately NOT in `REPAIRABLE_RULES` (like `VAL-PLACEHOLDER`): where a clause belongs in the text is a meaning decision, so the fix is a provider revise / the QC loop, never deterministic surgery. The same checks run as `GEN-REQUIRED-TEXT` / `GEN-FORBIDDEN-TEXT` in `run_post_generation_checks`, blocking the revision when provider content violates the contract (the template draft emits required clauses verbatim by construction, so it passes by design).
- **Renderer (`app/services/prompt_render.py`, `prompt-render/1`).** Pure and deterministic: the same canonical inputs always render the same text. Required clauses sit in a fenced verbatim block (the fence lengthens past any backtick run inside a clause); forbidden clauses are listed as prohibitions; then required sections, acceptance criteria, sorted glossary, brief snapshot (sorted-key JSON), sources (per locator), upstream documents (per document id), character tags and media refs (only when the caller supplies them), style, QC feedback, and the instruction. `variant_key` is the SHA-256 of the canonical input JSON (renderer version, document/node, template + schema pins, clauses, instruction, style, tags, refs, QC feedback, mode — no timestamps, no row ids, no job ids); `prompt_sha256` is the SHA-256 of the rendered text.
- **Variant ledger (`prompt_variants`).** One row per variant key per project: the exact prompt text, parent key + attempt, clause/tag/media lists, QC feedback, `uses` + `tokens_total` (from the same `provider_usage` ledger Fase 4 uses — a rejected generation still counts, its tokens were spent), `qc_passed` / `qc_failed`, `last_qc_verdict`, QC history (last 20). `cost_amount_usd` stays NULL until the R3.3 pricing table exists — reported as `cost_basis: "not_priced"`, never 0. Rendering is idempotent: a re-render resolves to the existing row.
- **QC feedback loop (`submit_prompt_qc`, one call = one iteration).** The verdict is external (a file/frame the caller checked — `evidence_ref` is required). `pass` resolves only an open `prompt_qc` task for the node (`auto_resolved_on_qc_pass`); a batch-failure task is NOT resolved by a QC pass, and a batch success does NOT auto-resolve a `prompt_qc` task — a verdict is not a generation. `fail` opens/refreshes the node's `prompt_qc` task (one OPEN task per node), renders a revised variant (same inputs + the findings as QC FEEDBACK, attempt + 1, parent = the failed key), and regenerates when asked (`generate_single` REVISE, `run_async=False`): `REGENERATED` (new DRAFT revision), `REGENERATION_BACKGROUNDED` (provider repair exceeded the sync timeout — poll `get_job`), or `REVISED_PROMPT_READY` (regenerate=False — the caller regenerates). A provider regeneration reuses the judged revision's `provider_name` (the loop has no other provider to choose); a template revision judged with `engine="provider"` has none, so that path resolves the default provider and fails honestly with `provider_not_configured` when nothing is configured. The retake bound is 3 (`MAX_PROMPT_QC_RETAKES`): when the failed variant's attempt is past it, the outcome is `NEEDS_HUMAN_REVISION`, the task stays OPEN, and the exhaustion is audited (`PROMPT_QC_ESCALATED`). The chain survives both engines: a provider revision carries `prompt_variant_key` in provenance; a template regeneration is stamped `qc_variant_key` so the next verdict finds the chain instead of falling back to the baseline (attempt 1) and losing the bound. Every render and every verdict is audited (`PROMPT_RENDERED` / `PROMPT_QC_SUBMITTED` / `PROMPT_QC_ESCALATED`).
- **Generate seam.** `generate_single` / `generate_document` accept `prompt_text` + `prompt_variant_key`: the provider receives that text verbatim (stored whole in `job.parameters` so a worker replays the same call), the usage is attributed to the variant, and the revision provenance records the key + sha. A key without text, or a prompt with `engine="template"`, is rejected; a text without a key is ad-hoc (only its sha is recorded). Batch and M2 sectional generation ignore the seam.
- **Not in this PR.** Currency cost (needs the R3.3 pricing table — the ledger is ready for it); the R4.4 driver integration (update its allowlist to the 4 new tools after this PR merges); a live vendor call (stub-tested only — the provider in the live smoke is a local stub server).

Tests: `tests/test_prompt_engine.py` (13 tests — renderer determinism + key sensitivity, fenced verbatim clause block + fence escaping, QC feedback block, whitespace-collapse matching, clause schema caps, VAL pass/fail via seeded revisions + the GEN gate, rules not repairable, template REVISE twice without a duplicate "Revision Notes" section) and `tests/test_mcp_prompt_engine_wiring.py` (8 tests — 70-tool inventory + versions, render determinism/idempotence, QC loop fail → revise → pass resolving the task, exhaustion after 3 retakes, QC validation errors, provider generation from the exact prompt with variant attribution, seam mismatches, GEN gate blocking provider content that dropped the clause).

## Tool versioning (P7) + deployment & recovery (P8)

**Tool versioning (P7).** Every tool carries a semantic version
in its FastMCP `meta` (`meta.tool_version`, e.g. `1.0.0`, plus
`meta.status`: `stable` or `deprecated`) — the MCP spec has no
`version` field on tools, so the version rides in `meta`
(verified against the FastMCP 1.21 decorator signature). The
registry `app/mcp/tool_versions.py` is the single source of truth
(a tool without a registry entry fails fast at import); the
read-only tool `get_tool_versions` (any user, no project needed)
returns the manifest. Baseline `1.0.0` was stamped on all 47
tools when P7 landed. Backwards-compatible changes bump MINOR,
breaking changes bump MAJOR — and a breaking change must first
spend one release as `deprecated` (with `replaced_by` +
`removal_version`), announced in `CHANGELOG.md`. Clients pin by
reading `meta.tool_version` from `list_tools` and applying
`is_compatible` (same MAJOR, actual >= pinned); the server never
rejects a call for a version mismatch, because the protocol has
no version negotiation. Full policy:
`docs/MCP_TOOL_VERSIONS.md`.

**Deployment & recovery (P8).** Production image `Dockerfile`
(Python 3.12-slim, non-root, `/health` healthcheck) and
`docker-compose.yml` (api, worker, postgres:16, redis:7; the MCP
endpoint is `http://<host>:8000/mcp` on the api service;
frontend is an opt-in `frontend` profile — Phase 0 placeholder
only). Backups: `scripts/backup_db.sh` writes a pg_dump +
a `storage/` tarball with one shared timestamp (retention 7);
`scripts/backup_db.sh --test-restore` is the restore drill
(scratch DB `gde_restore_test` + storage-snapshot verification,
never touches live data). `scripts/setup_db.sh` creates the
role/databases idempotently on a bare-metal machine. The whole
fresh-machine procedure — Compose path and bare-metal path,
backup/restore, drill, common failures, rollback — is
`docs/RUNBOOK.md`. Adjusted acceptance (agreed with the user):
no second/scratch VM exists, so the "fresh VM" acceptance is a
fresh checkout + scratch DB drill run from the runbook alone,
and the image build is proven in the CI `docker` job
(`docker compose config` + `docker build` for both images).

## Google Drive export sync

Export packages are immutable ZIPs on local disk by default. When
Google Drive is configured, every created package is *also* uploaded
to a Drive folder, so Drive becomes the repository copy of the
release — the local ZIP stays the source of truth either way.

**Configuration** (env vars, no `GDE_` prefix; all three live in
`.env.example`):

| Setting | Meaning |
|---|---|
| `DRIVE_SERVICE_ACCOUNT_FILE` | Path to a service-account JSON key (Google Cloud → IAM → service account → key). Read from disk at upload time; never logged, never stored in the DB |
| `DRIVE_FOLDER_ID` | The Drive folder the ZIPs go into. The folder must be **shared with the service account's email** (Drive → folder → Share) — the account can only write where it has been granted access |
| `DRIVE_UPLOAD_ON_EXPORT` | `true` (default): upload automatically on every `create_export`. `false`: skip the automatic upload; manual upload via `upload_export_to_drive` still works |

When either of the first two is unset, Drive is **disabled** and
exports behave exactly as before (local-only, no behaviour change).
The server never acts as the user's own Google account: uploads run
under the service account, with the least-privilege `drive.file`
scope (only files this app creates or opens).

**Behaviour.**

- `create_export` (REST + MCP) uploads the ZIP right after writing
  it locally, and the response carries `drive_upload`:
  `uploaded` (with `drive_file_id` / `drive_web_link` /
  `updated_existing`), `failed` (with a short `error`), `disabled`
  (Drive not configured), or `skipped`
  (`drive_upload_on_export=false`). The package row records
  `drive_file_id` / `drive_web_link` / `drive_uploaded_at`, visible
  via `get_export` and the REST export endpoints.
- A failed upload **never fails the export**: the local ZIP is
  created and downloadable as usual, the failure is audited
  (`export.drive.upload_failed`, with the short error), and the
  caller retries with `upload_export_to_drive`.
- A re-upload of a package that already has a `drive_file_id`
  **updates that Drive file** (same id + link) instead of creating
  a duplicate, so one package version never litters the folder.
- An idempotent `create_export` repeat never re-uploads: it reports
  `already_uploaded` (or `not_uploaded` when the package predates
  the Drive configuration — upload it manually).
- `delete_export` removes the local ZIP + row but **does not**
  delete the Drive copy: the repository keeps its history. The
  retained audit detail carries `drive_file_id` /
  `drive_web_link` so the Drive copy can be found (and removed by
  hand) later.

**Live verification status.** The upload path is verified against
a fake Drive API in the test suite (`tests/test_drive_export.py`)
and against the real server with a *missing* credential file (the
fail-soft path: export 201 + `drive_upload=failed` + audit, 9/9
smoke checks). A successful upload against real Drive is
**NOT_VERIFIED (live)** until a service-account key + shared
folder are configured and an upload is observed end to end.

## Rate limits, quotas, health, metrics, logs (P4/P5)

No new MCP tool was added for this (still 35 tools at that time; M4/M5 later added 5 more, total 40). The limits
apply to every tool / prompt / resource call through the one choke
point (`_session()`), on both transports, because both share one
Redis counter per user / per project.

**P4 — rate limiting + token quotas (hard stop).** All settings
are env vars; `0` disables that limit. Defaults are loose on
purpose — a single local user should never notice them.

| Setting (env var — no `GDE_` prefix) | Default | Scope |
|---|---|---|
| `MCP_TOOL_CALLS_PER_HOUR_PER_USER` | 600 | per user, per UTC hour |
| `MCP_TOOL_CALLS_PER_HOUR_PER_PROJECT` | 1200 | per project, per UTC hour |
| `MCP_PROVIDER_TOKENS_PER_DAY_PER_PROJECT` | 0 (off) | per project, per UTC day |

- Tool-call limit: Redis fixed-window counter
  (`SET NX EX` + `INCR`, key
  `gde:mcp:ratelimit:{user,project}:{id}:{YYYYMMDDHH}`), shared
  across processes. A breach raises `[rate_limited]` (429) **before
  the tool body runs** and is audited in its own transaction
  (`RATE_LIMITED`, detail: scope, limit, count, window_seconds,
  tool, request_id). The per-project check runs once per project
  per call, only after membership is proven (non-members get 404,
  never a rate limit). Redis down or erroring → **fail-open** (the
  call proceeds; one warning is logged per process) — a Redis
  outage must not take the MCP service down.
- Token budget: every provider call records its usage
  (`ProviderResponse.usage`) in the `provider_usage` table
  (project, user, job, provider, model, prompt/completion/total
  tokens; migration `e3f4a5b6c7d8`). Before any provider call,
  `check_token_budget` sums today's tokens for the project; at or
  over budget it raises `[rate_limited]` (429) **and the provider
  is never called** — the check runs before adapter resolution,
  so an over-budget project is refused even with no provider
  configured. The breach is audited (`RATE_LIMITED`, scope
  `project_tokens`). There is deliberately **no currency cost
  accounting** in this step — tokens only; no REST quota endpoint
  and no UI.

**P5 — health, metrics, logs.** The release checklist can prove
the MCP service is up and what it did from these alone:

- `GET /health` (no auth): `status` (DB only, as before) plus
  `database`, `redis` (`ok` / `unavailable` / error text),
  `queue_mode` (`redis` / `in-process`), `redis_queue_depth`
  (null without Redis), `version`.
- `GET /metrics` (operator auth — any valid JWT): hand-rolled
  Prometheus text exposition, no new dependency. Series:
  `gde_mcp_tool_calls_total{tool,status}`,
  `gde_mcp_tool_call_duration_seconds{tool}` (histogram),
  `gde_provider_calls_total{provider,model,status}`,
  `gde_provider_tokens_total{provider,model,kind}`,
  `gde_provider_call_duration_seconds{provider}`. **Metrics are
  per-process**: a `/metrics` scrape only sees the calls that
  process served (HTTP transport + REST). Stdio calls are metered
  inside their own stdio server process and are visible there in
  the audit trail and the JSON log, not in another process's
  scrape — the same caveat as any multi-process Prometheus setup.
- Structured JSON logs (one object per line on stderr: `ts` UTC
  ISO, `level`, `logger`, `message`, `request_id`, plus whitelisted
  extras `event` / `tool` / `status` / `code`): enabled at the
  entry points (`app.main` lifespan, `app.worker`, `app.mcp_server`),
  not at import time. Every MCP tool call logs one line
  (`event: tool_call`, tool, outcome status). HTTP carries the
  request id in the `x-request-id` header (echoed when the client
  sends one, generated otherwise); the same id lands in
  `AuditEvent.detail` and in the JSON log lines, so one id traces
  a call across HTTP, log, and audit.

## Resources (4 URI templates)

| URI | Content |
|---|---|
| `gde://projects/{project_id}` | Project metadata as JSON |
| `gde://documents/{document_id}` | Current revision content as Markdown |
| `gde://documents/{document_id}/revisions/{version}` | One exact revision's content as Markdown |
| `gde://exports/{export_id}` | Export manifest as JSON |

Resources enforce the same membership check as the tools (a
non-member gets `not_found`).

Note: resources are text. The export **ZIP binary** is not served
over MCP — download it via the HTTP API:
`GET /api/v1/exports/{id}/download` (response header
`X-Package-SHA256`).

## Prompts (2)

| Prompt | Arguments | What it does |
|---|---|---|
| `plan-from-brief` | `project_id` | Builds a plan-proposal prompt from the active brief (deliverables, audience, criteria, open questions); instructs the model to call `propose_plan` and to flag unknowns as NEEDS_INPUT instead of inventing them |
| `review-document` | `document_id` | Builds a review prompt from the current revision (content truncated at 12,000 chars) with a checklist; instructs the model to use `run_validation`/`list_findings` for evidence and never to approve content itself |

## Auth model

**HTTP transport: per-request identity.** Each HTTP request carries
its own Bearer JWT; the server resolves that token to a user for
that request only (ContextVar, reset after the request), then
enforces that user's project roles exactly like the REST API. Two
different clients can use the same server at the same time as
different users, and neither can touch the other's projects.

**Stdio: one configured user.** Stdio has no per-request bearer
token, so the server acts as **one configured user**:

- `GDE_MCP_USER_EMAIL` (env or `.env`) — the email of the user the
  server acts as. Required; startup fails fast when unset or when
  the user does not exist.
- That user's **project roles are enforced on every call**, exactly
  like the REST API: non-members get `not_found` (project existence
  is not leaked), members with an insufficient role get
  `forbidden`. Role requirements per tool are listed in the table
  above.
- Every action is recorded in the **audit log as that user**,
  because the tools call the same services with `actor=<mcp user>`.

Environment variables:

| Variable | Required | Purpose |
|---|---|---|
| `GDE_MCP_USER_EMAIL` | yes (stdio only) | Email of the user the server acts as |
| `DATABASE_URL` | no (defaults to `.env` / built-in dev value) | PostgreSQL connection string |
| `REDIS_URL` | no (event store + push disabled without it) | Redis for the MCP event store, session-owner binding, and push subscriptions; same instance as the worker queues |
| `MCP_ALLOWED_HOSTS` | no (HTTP only; JSON list) | Host allowlist for DNS-rebinding protection on `/mcp`; default `["localhost", "localhost:*", "127.0.0.1", "127.0.0.1:*", "testserver"]` |

No secret is ever sent to the MCP client. The server never logs
document bodies.

> Note for stdio clients: `mcp`'s `stdio_client` only inherits an
> allowlisted set of environment variables
> (`get_default_environment()`), so `GDE_MCP_USER_EMAIL` must be
> passed explicitly in `StdioServerParameters(env={...})` — with
> `env=None` the server fails fast at startup because the variable
> never arrives. The Claude Desktop example above does this
> correctly.

## Limitations (honest)

- **HTTP transport is stateful but single-process for live
  sessions.** Sessions, the event store, the owner binding, and
  subscriptions are shared in Redis (see "HTTP transport" above),
  so a client can re-initialize on another process and resume —
  but a live session object cannot move between processes with
  `mcp==1.21.0`, so run one MCP process per URL or use session
  affinity. Without Redis there is no resumability and no push
  (calls still work; subscribing fails with
  `[service_unavailable]`).
- **AI provider: Gemini adapter exists; live Gemini not verified.**
  `engine="provider"` and `semantic_mode="provider"` now work when
  `AI_PROVIDER=gemini` + a key are configured (see README), tested
  against a local stub + `httpx.MockTransport`. No live call to the
  real Gemini API has been made yet (no key available); the model
  default (`gemini-3.6-flash`) comes from Google's public docs.
- **No binary download over MCP.** Export ZIPs are fetched via the
  HTTP API (see Resources).
- **Batch generation is async with Redis, synchronous without it —
  behind a timeout guard (P3).** `generate_batch` returns the job
  QUEUED when a Redis queue is available (poll `get_job`; a worker
  runs it); without Redis the job runs in-process behind the guard:
  past `mcp_sync_generation_timeout_seconds` (default 120) the call
  returns the still-RUNNING job (`background: true` in the result)
  instead of blocking, and the thread finishes it in-process.
  Single-document generation (`generate_document` /
  `revise_document`) is async-first the same way: with a queue it
  returns the QUEUED one-node BATCH job immediately; `run_async:
  false` forces the synchronous guarded run. A job that finishes
  between the timeout and the re-read is reported by its real
  outcome, never as backgrounded. REST stays synchronous and
  answers 202 when a generation is backgrounded. `run_validation`
  stays synchronous (one bounded provider call, no guard).
  SINGLE jobs now publish their terminal push event too
  (`job.completed` / `job.failed`), like batch jobs.
- **Audit log is append-only by convention**, not DB-enforced
  (same as the REST API).

## Tests

`tests/test_mcp_server.py` (in-memory FastMCP client against
`gde_test`):

- exact tool/resource/prompt inventory (64 / 4 / 2);
- full happy path: project → brief → plan → approve → generate
  (template, TEMPLATE_DRAFT) → validate → waive placeholder
  finding → submit review → decide APPROVE as the assigned
  reviewer → ready-for-export → export (SHA-256 present, project
  EXPORTED), plus resource + prompt reads;
- `provider_not_configured` on `generate_document(engine="provider")`
  with **no** revision created;
- role denial (EDITOR cannot approve a plan, VIEWER cannot edit,
  non-member gets `not_found`);
- approval binds to the exact revision (new revision after approval
  is DRAFT; old approval no longer valid);
- template drafts are labelled, never mock content;
- source authority validation (bad authority / missing content
  rejected; UNTRUSTED stored verbatim);
- brief merge semantics + revision versioning;
- `semantic_mode="provider"` validation fails without a provider;
- entry point fails fast (exit 2) without `GDE_MCP_USER_EMAIL`.

`tests/test_mcp_batch.py` (7 tests, in-memory FastMCP client +
fakeredis worker path): `generate_batch` creates a QUEUED BATCH job
through MCP and the real worker path (`process_next`) completes it
(3 DRAFT revisions); subset `node_ids`, `stop_after` → PAUSED →
resume via HTTP → SUCCEEDED, pollable via `get_job`; REVIEWER
forbidden, non-member `not_found`; DRAFT plan 409 unless
`allow_unapproved_plan`; unknown node / bad engine / `stop_after`
0 → `validation_error`.

`tests/test_mcp_http.py` (11 tests, real HTTP JSON-RPC + real MCP
client over `httpx.ASGITransport`): 401 without/invalid token,
list/get as a JWT user, second-user isolation (404), member tools +
role enforcement over HTTP, session-owner binding (another user's
session id → 401, unknown id → 401), DELETE terminates the
session, real-client initialize + tool call, Host-with-port
regression (421). `tests/test_mcp_members.py`: each member tool +
409 demote/remove last OWNER.

`tests/test_mcp_dead_letter.py` (9 tests, same in-memory client +
fakeredis worker driving real dead-letter rows): list with state
filters (DEAD/REQUEUED/ALL) + bad-state validation; non-member 404;
REVIEWER may list but may not requeue/reconcile (`forbidden`);
requeue resets the job to QUEUED with attempts 0 and leaves the row
REQUEUED as audit trail; second requeue 404; requeue of a never
dead-lettered job 404; reconcile dry-run (default) changes nothing,
apply retries the stale job, and reconcile never touches another
project's stale jobs.

`tests/test_mcp_p3.py` (9 tests): async-first single generation
(QUEUED one-node BATCH job → real worker → SUCCEEDED, parameters
reconstructed by the worker), `run_async=false` stays synchronous,
timeout guard backgrounds a 3 s provider past a 1 s timeout
(single + batch; thread finishes in-process), SINGLE terminal
push event (`job.completed` over fakeredis pub/sub),
`run_validation` stays synchronous, M4 `BACKGROUNDED` + re-run
converges (no loop-outcome audit event), M7 backgrounded
feedback application, REST `POST /documents/{id}/generate`
answers 202 when backgrounded.

`tests/test_mcp_p6.py` (14 tests): token service (create/list/
revoke/rotate, hash-only storage, `write` implies `read`,
validation + conflict errors, expired/other-user refusal),
inventory (`WRITE_TOOLS` = exactly the 39 write tools of 66),
scope enforcement via the token ContextVar (read token reads but
gets `[forbidden]` on writes, write token passes, revoked token
`[unauthorized]`), HTTP bearer flow (unknown/revoked/expired
`gde_` → 401, read token forbidden on writes, write token
generates, rotation invalidates the old secret immediately,
`last_used_at` advances on auth).

`tests/test_mcp_tool_versions.py` (6 tests, P7, in-memory FastMCP
client): every registered tool exposes `meta.tool_version` (valid
semver) + `meta.status` via `list_tools`, registry == live tool
set (47 tools); `get_tool_versions` manifest matches the registry;
an old-shape call (only the originally required arguments) still
works after the versioning change; `is_compatible` pin check
(same MAJOR, actual >= pinned; rejects major bumps and older
servers); deprecation entry shape (`deprecated_since` /
`replaced_by` / `removal_version`); `tool_meta` fails fast on an
unknown tool.

`tests/test_p8_deployment.py` (7 tests, P8, static — no Docker
daemon): Compose file parses with all four core services +
healthchecks, pinned images, MCP endpoint wiring (`/mcp` on the
api service), opt-in frontend profile; Dockerfile is
production-shaped (python:3.12-slim, non-root, `/health`
healthcheck, no baked secrets); `.dockerignore` excludes secrets
and state; postgres-init creates the app role; backup script
covers storage + retention 7; runbook covers fresh-machine setup,
backup/restore and the restore drill. Image build + `docker
compose config` are proven by the CI `docker` job, and the
restore drill by `scripts/backup_db.sh --test-restore` (live).

`tests/test_mcp_event_store.py` (5 tests, fakeredis): store +
replay in order, unknown/synthetic ids → no replay, stream cap,
degradation without Redis / with unreachable Redis.
`tests/test_mcp_subscriptions.py` (7 tests, in-memory FastMCP
client + shared fakeredis): subscribe/list/unsubscribe (job and
project), role checks, no-Redis → `service_unavailable`, push
delivery only to subscribers, membership re-checked at send time,
and the reconnect regression — after the live-session registry is
cleared (process death), a plain `list_subscriptions` call
re-registers the session and the next event is delivered without
a fresh subscribe call.

Note: the in-process ASGI transports (Starlette `TestClient`,
`httpx.ASGITransport`) block forever on an infinite SSE GET
stream — they cannot hold it open — so the GET stream itself is
covered only by the live smoke below, not by pytest.

`tests/test_mcp_long_document.py` (9 tests, in-memory FastMCP
client): M2 end-to-end — a 17-section document (5 template + 12
node-required) completes with one revision per section (versions
1..17) and all sections in order; `stop_after_sections=2` →
PAUSED with a partial revision holding exactly the first two
sections → `resume_job` → SUCCEEDED without regenerating them;
a provider stub failing on one section (transient timeout, 3
bounded attempts) → job FAILED with earlier sections SUCCEEDED
and later ones PENDING → resume with a healthy stub completes
without calling the stub for the finished sections; unknown node
/ `stop_after_sections` 0 rejected; `resume_job` on a SINGLE job
rejected. M3 — template generation carries structured
`provenance["claims"]` (SUPPORTED, source id + locator of the
uploaded source); a provider draft with an unlabeled numeric claim
→ `run_validation` flags `VAL-UNSUPPORTED-CLAIM` (NOT_VERIFIED,
claim in evidence); a provider draft citing a nonexistent source
id → claims UNRESOLVED → `VAL-CLAIM-SOURCE-UNKNOWN` names the
claim and the unknown source id; section-scoped provider
citations land in provenance as SUPPORTED.

`tests/test_mcp_rate_limits.py` (7 tests, in-memory FastMCP
client + fakeredis): per-user limit blocks the third call at a
2/hour limit and audits it (`RATE_LIMITED`, scope
`user_tool_calls`, request_id in the detail); per-project limit
blocks once per project per call; fail-open without Redis (the
call succeeds); limit `0` disables; token budget is a hard stop —
a second provider call with 5/5 tokens spent is refused with
`rate_limited` and the stub is never called again, the usage row
is in `provider_usage`, and the job FAILS with error code
`rate_limited`; budget off by default (two calls succeed, two
usage rows); the budget is checked **before** provider
resolution (over-budget + no provider → `rate_limited`, not
`provider_not_configured`); a REST breach surfaces as 429 with
`error.code == "rate_limited"` and the job id.

`tests/test_metrics_health.py` (7 tests): the Prometheus renderer
(unit — counters, histograms, label order); `JsonFormatter`
carries the request id; the extended `/health` shape; `/metrics`
401 without a token and the tool series after a real MCP call;
provider series from a stub generation; `x-request-id` echoed
when sent and generated when absent.

`tests/test_self_validation.py` (9 tests, pure unit — no DB, no
MCP): the deterministic template repairs on crafted findings —
missing section inserted at the right required-section position,
out-of-order sections reordered, a term line rewritten to the
canonical definition, a date value replaced with the canonical
one, a number near a term replaced with the canonical one, an
unresolved claim relabelled `[NOT_VERIFIED]`; the number-near-term
heuristic (nearest after the term's first mention, else nearest
before); a repair that changes nothing reports no change; an
unrepairable finding is left alone.

`tests/test_mcp_m4_m5.py` (9 tests, in-memory FastMCP client):
glossary CRUD through the tools (add / list / duplicate rejected /
update / remove, reviewer write forbidden, reviewer read allowed);
`run_validation` flags a glossary term conflict (finding names the
plan glossary, evidence carries `glossary_term_id`) and a number
conflict naming both documents (`other_document` + `this_value` /
`other_value`); the loop converges on a section-order draft in 2
iterations with the sections reordered and the document still
DRAFT (no approval row, `SELF_VALIDATION_CONVERGED` audited);
converges on a missing section (generated, no `[NEEDS_INPUT]`);
converges on both glossary contradictions (term + number repaired,
sibling untouched, re-validation clean); escalates on a
placeholder after 1 iteration with no repair and the escalation
audit event; escalates after exactly 3 provider attempts against
a stub that always returns out-of-order content (3 provider
calls, never more); bad parameters and a document with no revision
are rejected.

`tests/test_style.py` (9 tests, pure unit — no DB, no MCP):
`resolve_style` (defaults, explicit-over-brief-tone precedence,
unknown brief tone ignored, invalid explicit values rejected);
the style prompt text; the template engine — formal + depth 1 is
byte-identical to a style-less render, the three tones change
only the labels (quoted facts and section titles unchanged),
heading depth 2 groups sections under `###` (depth 3 adds a
`####` per source fact), and the same style renders
deterministically.

`tests/test_mcp_m6_m7.py` (12 tests, in-memory FastMCP client):
M6 — the three tones produce visibly different drafts and no
style equals formal; heading depth 2 groups sections and the
grouped draft validates with no `VAL-REQUIRED-SECTIONS`
failure; depth 3 adds `#### Source:` headings; the style is
recorded in `provenance["style"]` (`provider_feedback` is `[]`
when none was fed in); invalid styles are rejected with no
revision created; the style rule and the caller instruction
reach the provider prompt (recording stub); batch and
long-document jobs keep the style (`job.parameters.style`, and
the revisions carry it); a revise with no style keeps the
revision's style, an explicit style overrides it. M7 — the
feedback tool revises against the stub review's two findings
(`feedback_applied`, revision v2, both rule ids in
`provenance["provider_feedback"]`, findings still
`NOT_VERIFIED`, revision DRAFT, review run persisted with
`semantic_mode="provider"`); with `engine="provider"` the
generation prompt carries the findings as its instruction;
no findings → no revision; no provider →
`provider_not_configured` with no revision; REVIEWER forbidden.

`tests/test_drive_export.py` (11 tests): Google Drive export sync
against a fake Drive API service object (the real Drive API is
never touched): create with Drive unconfigured → local-only,
`drive_upload=disabled`; create with Drive configured → one
`files.create` into the configured folder with the ZIP bytes,
`drive_file_id`/`drive_web_link`/`drive_uploaded_at` on the row
and an `export.drive.uploaded` audit event; a failing Drive call →
export still 201, `drive_upload=failed`, `export.drive.upload_failed`
audited; re-upload updates the existing Drive file (no duplicate);
idempotent repeat does not re-upload (`already_uploaded`);
`drive_upload_on_export=false` skips the upload; MCP
`upload_export_to_drive` (update path) + REVIEWER forbidden;
`DriveClient` unit behaviour (missing key file → `DriveError`,
transport errors wrapped).

Run: `.venv/bin/python -m pytest tests/test_mcp_server.py tests/test_mcp_http.py tests/test_mcp_members.py tests/test_mcp_dead_letter.py tests/test_mcp_batch.py tests/test_mcp_long_document.py tests/test_mcp_event_store.py tests/test_mcp_subscriptions.py tests/test_mcp_rate_limits.py tests/test_metrics_health.py tests/test_self_validation.py tests/test_mcp_m4_m5.py tests/test_style.py tests/test_mcp_m6_m7.py tests/test_drive_export.py -q`
Full suite: `.venv/bin/python -m pytest tests/ -q` (346 passed, 1 skipped).

## Verifikasi live

Selain tes in-memory, server stdio ASLI pernah dijalankan sebagai
subprocess dan dihubungkan dengan MCP client ASLI
(`ClientSession` + `stdio_client`) terhadap DB dev, lalu hasilnya
diverifikasi langsung di DB (proyek/dokumen/export benar-benar
tercipta) dan data uji dibersihkan sesudahnya. Detail + angka ada di
`IMPLEMENTATION_REPORT.md` (addendum MCP).

**Roadmap 29 Nov 2026 — transport HTTP + member tools, live:**
server dev (`uvicorn`, port 8123) + client MCP asli
(`streamablehttp_client`): tanpa token → 401; initialize +
`list_projects`/`get_project` sebagai user A jalan; user B list
kosong + get proyek A → `not_found`; `add_project_member` sebagai
OWNER jalan, B lalu bisa membaca, B `add_project_member` →
`forbidden`; stdio sebagai A (subprocess, `GDE_MCP_USER_EMAIL`
dilewat `env={...}`) list proyek jalan. Provider: generate
`engine="provider"` via stub Gemini lokal → revisi
`PROVIDER_DRAFT` (201); semantic review provider → 1 temuan
`E-PROVIDER-*` advisory `NOT_VERIFIED`. Total **11/11 cek smoke
live PASS**; server dimatikan + data uji dihapus sesudahnya.
Detail + angka ada di `IMPLEMENTATION_REPORT.md` (addendum Roadmap).
