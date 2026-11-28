# Generative Document Engine — MCP Server

The application exposes its full workflow over the [Model Context
Protocol (MCP)](https://modelcontextprotocol.io/) as a **stdio
server** built on the official Python MCP SDK (`mcp==1.21.0`,
FastMCP). Any MCP client (Claude Desktop, other MCP hosts) can drive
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

## Tools (24)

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
| `get_brief` | any member | Brief + current revision |
| `update_brief` | OWNER/ADMIN/EDITOR | Save a brief; only given fields change, rest carried over; new immutable revision each save |
| `list_sources` | any member | Sources with authority class + checksums |
| `add_source` | OWNER/ADMIN/EDITOR | Add a source: inline `content` (file source) or `reference_url`; `authority` is mandatory (PRIMARY / REFERENCE / EXAMPLE_ONLY / CONSTRAINT / UNTRUSTED); inline content is capped at 10 MB, same as the HTTP upload |
| `propose_plan` | OWNER/ADMIN/EDITOR | Deterministic plan proposal from the active brief (not an AI call) |
| `get_plan` | any member | Plan with nodes, dependencies, summary, validation |
| `approve_plan` | OWNER/ADMIN | Approve a DRAFT plan (frozen; later changes are a new revision) |
| `create_document` | OWNER/ADMIN/EDITOR | Create (or return) the document for a plan node |
| `list_documents` | any member | Project documents with current revisions |
| `get_document` | any member | One document with its current revision |
| `generate_document` | OWNER/ADMIN/EDITOR | Generate one revision (`mode`, `engine="template"` default / `"provider"`, `instruction`, `section`, `allow_unapproved_plan`) |
| `revise_document` | OWNER/ADMIN/EDITOR | REVISE from an explicit instruction; new immutable revision, DRAFT |
| `run_validation` | OWNER/ADMIN/EDITOR | Deterministic validation (layers A–D) + advisory layer E; `semantic_mode="advisory"` (default) / `"provider"` |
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

Stdio has no per-request bearer token, so the server acts as **one
configured user**:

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
| `GDE_MCP_USER_EMAIL` | yes | Email of the user the server acts as |
| `DATABASE_URL` | no (defaults to `.env` / built-in dev value) | PostgreSQL connection string |

No secret is ever sent to the MCP client. The server never logs
document bodies.

## Limitations (honest)

- **Single-user stdio only.** There is no per-client identity and
  no OAuth. HTTP/SSE transport with per-request auth is an explicit
  follow-up; `app/mcp/server.py` builds the FastMCP app in
  `build_server()`, so a streamable-HTTP entry point can reuse it.
- **No AI provider by default.** `engine="provider"` and
  `semantic_mode="provider"` fail with `provider_not_configured`
  until a real provider adapter is configured (same as the REST
  API). The template engine is the only working generator.
- **No binary download over MCP.** Export ZIPs are fetched via the
  HTTP API (see Resources).
- **Synchronous generation.** Batch generation runs in-process
  (same MVP limitation as the REST API); there is no Redis worker
  yet. Long generations block the tool call — keep documents small
  or use the HTTP batch job endpoints for large packages.
- **Audit log is append-only by convention**, not DB-enforced
  (same as the REST API).

## Tests

`tests/test_mcp_server.py` (10 tests, in-memory FastMCP client
against `gde_test`):

- exact tool/resource/prompt inventory (24 / 4 / 2);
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

Run: `.venv/bin/python -m pytest tests/test_mcp_server.py -q`
(10 passed). Full suite: `.venv/bin/python -m pytest tests/ -q`.

## Verifikasi live

Selain tes in-memory, server stdio ASLI pernah dijalankan sebagai
subprocess dan dihubungkan dengan MCP client ASLI
(`ClientSession` + `stdio_client`) terhadap DB dev, lalu hasilnya
diverifikasi langsung di DB (proyek/dokumen/export benar-benar
tercipta) dan data uji dibersihkan sesudahnya. Detail + angka ada di
`IMPLEMENTATION_REPORT.md` (addendum MCP).
