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

- **Stateless.** The server keeps no session: POSTs are answered as
  a single plain JSON object (`json_response=True` — allowed by the
  MCP spec; this server sends no server-initiated messages), and
  `DELETE /mcp` answers 405. There is no `mcp-session-id` to manage.
- **Exact route.** `POST /mcp` is registered as an exact path (no
  trailing slash, no 307 redirect — Starlette's `redirect_slashes`
  would break the MCP client).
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

## Tools (29)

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
| `generate_document` | OWNER/ADMIN/EDITOR | Generate one revision (`mode`, `engine="template"` default / `"provider"`, `instruction`, `section`, `allow_unapproved_plan`) — with a provider configured, `"provider"` calls the Gemini adapter (see README) |
| `revise_document` | OWNER/ADMIN/EDITOR | REVISE from an explicit instruction; new immutable revision, DRAFT |
| `generate_batch` | OWNER/ADMIN/EDITOR | Generate a whole plan (or a subset of its nodes) as one batch job — the MCP form of `POST /document-plans/{id}/generate-batch`, same service call and job shape. With a Redis queue available the call returns immediately with the job QUEUED (poll `get_job`); without Redis it runs synchronously in-process and returns the finished job. `node_ids` (default: all nodes, dependency order), `engine` (`"template"` default / `"provider"`), `instruction`, `template_id`/`template_version`, `stop_after` (≥ 1, then PAUSED, resumable), `allow_unapproved_plan` (explicit exception to the approved-plan gate) |
| `run_validation` | OWNER/ADMIN/EDITOR | Deterministic validation (layers A–D) + advisory layer E; `semantic_mode="advisory"` (default) / `"provider"` (provider-backed JSON review; findings `E-PROVIDER-*`, always `NOT_VERIFIED`) |
| `list_findings` | any member | Findings of the latest validation run (empty before the first run) |
| `mark_ready_for_export` | OWNER/ADMIN/EDITOR | READY_FOR_EXPORT when the release threshold passes, else 409-style error listing blockers |
| `submit_review` | OWNER/ADMIN/EDITOR | Submit one exact revision for review, assign a reviewer |
| `decide_review` | assigned reviewer or OWNER/ADMIN | APPROVE / REQUEST_CHANGES / COMMENT; APPROVE binds to the exact revision. A reviewer may not approve their own revision (403), except a project OWNER — an OWNER self-approval is recorded explicitly as `self_approval_override` in the audit detail |
| `create_waiver` | OWNER/ADMIN | Waiver with reason + scope (FINDING / RULE / DOCUMENT); optional `target_revision_id` binds the waiver to one exact revision — it never waives the same finding on a later revision |
| `create_export` | OWNER/ADMIN/EXPORTER | Immutable versioned ZIP (real SHA-256 manifest); required docs must be ready or the export is blocked with the blocker list |
| `get_export` | any member | Export package metadata (manifest, hashes, documents, waivers) |
| `get_job` | any member | Generation job status, per-document items, error |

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

- **HTTP transport is single-process.** The session manager lives
  per event loop with in-memory state; there is no Redis and no
  server-initiated messages (hence JSON responses). A multi-process
  deployment needs a shared session store — follow-up, not in this
  release. Stdio remains single-user as before.
- **AI provider: Gemini adapter exists; live Gemini not verified.**
  `engine="provider"` and `semantic_mode="provider"` now work when
  `AI_PROVIDER=gemini` + a key are configured (see README), tested
  against a local stub + `httpx.MockTransport`. No live call to the
  real Gemini API has been made yet (no key available); the model
  default (`gemini-3.6-flash`) comes from Google's public docs.
- **No binary download over MCP.** Export ZIPs are fetched via the
  HTTP API (see Resources).
- **Batch generation is async with Redis, synchronous without it.**
  `generate_batch` returns the job QUEUED when a Redis queue is
  available (poll `get_job`; a worker runs it); without Redis the
  job runs in-process and the call returns the finished job, so a
  large batch can block the tool call. Single-document generation
  (`generate_document` / `revise_document`) is always synchronous.
- **Audit log is append-only by convention**, not DB-enforced
  (same as the REST API).

## Tests

`tests/test_mcp_server.py` (in-memory FastMCP client against
`gde_test`):

- exact tool/resource/prompt inventory (29 / 4 / 2);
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

`tests/test_mcp_http.py` (10 tests, real HTTP JSON-RPC + real MCP
client over `httpx.ASGITransport`): 401 without/invalid token,
list/get as a JWT user, second-user isolation (404), member tools +
role enforcement over HTTP, DELETE → 405, real-client initialize +
tool call, Host-with-port regression (421). `tests/test_mcp_members.py`:
each member tool + 409 demote/remove last OWNER.

Run: `.venv/bin/python -m pytest tests/test_mcp_server.py tests/test_mcp_http.py tests/test_mcp_members.py tests/test_mcp_batch.py -q`
(10 + 10 + member tests + 7 batch tests passed). Full suite:
`.venv/bin/python -m pytest tests/ -q` (192 passed, 1 skipped).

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
