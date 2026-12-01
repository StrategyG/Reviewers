# GDE as control plane (R4.4)

The pattern for an **external autonomous executor** that holds its
project / brief / plan / approval records in GDE while executing the
stages itself. The executor owns the stage machine; GDE owns the
records, the validation rules, and the approval gates. Nothing in
this pattern lets an executor approve, waive, or release anything.

Status: **implemented as the reference driver**
(`app/control_plane/`, branch `worker/r4-4-control-plane-driver`).
No new MCP tool was needed — every step already existed; R2.5 closed
the last gap (per-node outcomes + revision tasks). Tool count stays
66; the driver uses 17 of them.

## 1. The split

| Lives in GDE (control plane) | Lives in the executor |
| --- | --- |
| Project, brief (+ revisions), plan (+ nodes, dependencies), documents (+ revisions), validation runs + findings, reviews + approvals, revision tasks, audit trail | Stage machine, polling, retry / revision loop, spend + round bounds, resumable run state, stage ↔ node mapping |
| The rules: validation ruleset, plan-approval gate, review binding to one exact revision, template pinning, per-project token budget (P4 hard stop) | The decisions *within* the bounds: which failed nodes to re-run, what revision instruction to write from a task's error + findings, when to escalate |

The executor talks to GDE **only through MCP tools**. It never
imports the service layer, never touches the database, and never
calls the HTTP API. That is what makes the pattern checkable: the
same tool calls the driver makes are the calls any external executor
makes, and every one of them is audited server-side under the
executor's user.

## 2. The pipeline

```
BRIEF -> PLAN -> [HUMAN GATE: approve_plan] -> GENERATE -> REVISE
     -> VALIDATE -> REVIEW -> AWAITING_HUMAN_REVIEW
```

Each stage maps explicitly to GDE plan nodes; the mapping is
recorded in the run result (`stage_node_map`):

| Driver stage | GDE plan nodes | MCP tools |
| --- | --- | --- |
| BRIEF | — (the brief feeds the plan) | `create_project`, `get_project`, `update_brief` |
| PLAN | all nodes of the proposed plan | `propose_plan`, `get_plan` |
| GENERATE | all nodes, in dependency order | `generate_batch`, `get_job`, `get_job_dag`, `list_documents` |
| REVISE | failed nodes + nodes BLOCKED by them | `list_revision_tasks`, `get_document`, `list_findings`, `revise_document`, `generate_batch`, `get_job`, `get_job_dag` |
| VALIDATE | every SUCCEEDED node | `run_validation`, `run_self_validation` |
| REVIEW | every valid document | `list_project_members`, `submit_review` |

Example (the 3-node plan the tests use): `PLAN: [N001, N002,
N003]`, `GENERATE: [N001, N002, N003]`, `REVISE: [N002]`,
`VALIDATE: [N001, N002, N003]`, `REVIEW: [N001, N002, N003]`.

Two identifier facts an executor must get right:

- **Plan nodes are not documents.** A batch job's items and a
  revision task name a document by its stable code (`DOC-001`).
  The document tools (`get_document`, `run_validation`,
  `submit_review`, …) take the Document row UUID. Resolve
  code → UUID with `list_documents(project_id)`, which carries
  both `id` and `document_id` plus `node_id` per document.
- **A revision task is revision work, not a dead letter.** It is
  created when a batch run settles with a FAILED item (R2.5), it
  carries the exact error (`"<code>: <message>"` + `error_code`),
  and it auto-resolves when a later run generates the node
  successfully. The driver never resolves a task manually — manual
  resolution (`resolve_revision_task`) is a human decision.

## 3. The revision loop (R2.5)

After a batch settles, `get_job_dag` gives the per-node outcome
table (`SUCCEEDED` / `FAILED` / `BLOCKED` / `PENDING`) with the
`revision_task` key per node, and `list_revision_tasks(...,
status="OPEN")` lists the work. One round:

1. Read the OPEN tasks for the plan.
2. For each task, read the latest findings for its document
   (`list_findings`) and build a revision instruction from the
   task error + the blocking findings. If the document has no
   current revision (its generation failed before creating one)
   there is nothing to revise — the re-run below regenerates it.
3. Re-run the failed nodes **plus the nodes BLOCKED by them**
   with `generate_batch(plan_id, node_ids=[...])`. A BLOCKED node
   has no task of its own; its upstream's task covers the work.
4. Poll `get_job` to terminal, re-read the DAG, re-list OPEN
   tasks. A node that succeeds auto-resolves its task.

The loop is bounded (default 3 rounds). If OPEN tasks remain, the
run ends `NEEDS_HUMAN_REVISION` with the exact task list — valid
documents are still submitted for review, nothing invalid is.

## 4. The gates (G-3 — the autonomy ceiling)

User decision, 2 Des 2026: the autonomy ceiling is **DRAFT valid +
ready for review, forever**. The hard invariants (ROADMAP §0/§9)
stand: content is always DRAFT until a human approves it; a
generator never approves its own output; no auto-approval,
auto-release, or auto-merge — ever.

Concretely, the driver:

- **Stops at the plan gate.** A DRAFT plan ends the run with
  `AWAITING_PLAN_APPROVAL`. The driver never calls `approve_plan`.
  The operator approves (via MCP or any client) and re-runs the
  driver with the same `--plan-id` (or `--state-file`); the run
  resumes after the gate.
- **Stops at the review gate.** Valid documents are submitted for
  review (`submit_review` binds the review to one exact revision)
  and the run ends `AWAITING_HUMAN_REVIEW`. The driver never
  calls `decide_review`, `create_waiver`, `mark_ready_for_export`,
  `create_export`, or `upload_export_to_drive`. A human decides
  the review; release stays human.
- **Never resolves a revision task manually** and never requeues
  a dead letter or resumes a paused job — those are operator /
  human actions. A `PAUSED` / `CANCELLED` job ends the run with
  `BLOCKED`.

The allowlist enforces this in code
(`app/control_plane/driver.py`: `ALLOWED_TOOLS`, 17 tools).
Anything else — including every tool in `FORBIDDEN_TOOLS` —
raises `ForbiddenToolError` before a call is made. The unit tests
assert the disjointness and that no forbidden tool is ever called,
on the happy path and on every failure path.

## 5. The bounds (fail-closed)

| Bound | Default | When exceeded |
| --- | --- | --- |
| Revision rounds | 3 | Run ends `NEEDS_HUMAN_REVISION` with the OPEN tasks listed |
| Generation calls (`generate_batch` + `revise_document` + `run_self_validation`) | 25 | Run ends `BLOCKED` ("budget exhausted"), no further generation |
| Job poll timeout | 300 s | Run ends `BLOCKED` ("did not settle"); the job keeps running and the run is resumable |
| Self-validation iterations | 3 (tool bound, M4) | Document escalates with its blocking findings; never submitted |

A validation finding blocks submission at severity CRITICAL /
MAJOR (the same threshold `list_blocking_findings` uses), or when
the run status is FAIL. A document whose blocking findings survive
the self-validation repair loop is reported with its findings and
its `ESCALATED` outcome — it is never submitted, never waived.

A template draft can legitimately fail validation: a brief with
open questions produces `VAL-PLACEHOLDER` (MAJOR) because the
draft honestly carries `[NEEDS_INPUT]` markers. That is not a
driver failure — it is the run ending `NEEDS_HUMAN_REVISION`
with the exact missing information named. A *complete* brief (no
open questions, every section topic covered) produces a draft
that validates clean and reaches review.

Every step is appended to the run result's `audit` list (stage,
tool, outcome, detail); GDE audits every tool call server-side
as well. The run result is JSON-serialisable and the resumable
state (`project_id`, `plan_id`, `status`, `job_ids`) is written
to the state file on every terminal return.

## 6. The reference driver

`app/control_plane/`:

- `driver.py` — `ControlPlaneDriver` + `DriverConfig` +
  `DriverResult` + `run_driver()`. Depends only on the
  `ControlPlaneClient` protocol (`call_tool(name, arguments) ->
  dict`), so the same stage machine runs over stdio live, over
  the in-memory FastMCP session in tests, or over a fake client
  in unit tests. `job_executor` is an injectable seam for "the
  worker": in production it is `None` (the external worker picks
  up QUEUED jobs); in tests it runs the job thread directly.
- `stdio_client.py` — `StdioMcpClient`: one persistent MCP stdio
  session against `python -m app.mcp_server` (same auth model as
  the `custom.gde` connector client: `GDE_MCP_USER_EMAIL`).
- `__main__.py` — CLI: `python -m app.control_plane run ...`
  (see §7). Exit 0 = clean stop at a human gate; 1 = needs human
  attention; 2 = usage error.

Engine: `template` by default (deterministic local draft, no
provider, no network). `provider` is accepted but still bounded
by the driver's generation-call budget on top of GDE's
per-project token budget (P4 hard stop). Live-provider behaviour
is NOT_VERIFIED (roadmap provider gate) — the driver and its
tests never need a live provider key.

## 7. Operator runbook

```bash
# 1. Create the project + brief, propose the plan. The run stops
#    at the plan gate (exit 0, AWAITING_PLAN_APPROVAL).
GDE_MCP_USER_EMAIL=admin@example.com .venv/bin/python -m app.control_plane run \
  --create-project "Widget API docs" --brief-file brief.json \
  --state-file /tmp/driver-state.json

# 2. A human approves the plan (any MCP client), then resume.
#    Generate -> revise -> validate -> submit for review.
.venv/bin/python -m app.control_plane run --state-file /tmp/driver-state.json

# 3. A human decides the reviews (decide_review) and releases.
#    The driver never does this step.
```

`brief.json` is an object with `update_brief` fields
(`free_text`, `purpose`, `audience`, `scope`,
`required_deliverables`, `formats`, `acceptance_criteria`,
`open_questions`, `assumptions`, …). A `--reviewer-email` may
name the reviewing member; otherwise the project OWNER reviews.

If a run ends `NEEDS_HUMAN_REVISION`, read `open_tasks` and
`blocking_findings` from the printed result: fix the cause
(e.g. supply the missing information, or revise the template
that made nodes fail), then re-run with the same state file —
the next batch re-runs the failed nodes and their tasks
auto-resolve on success.

## 8. Adopting the pattern in another executor

The autonomous production package
(`~/workspace/autonomous-production-package/`, DOCUMENT READY)
already has a stage machine with approval gates
(`tools/orchestrator.py`, Gates A–F). To adopt R4.4 it needs an
adapter that does exactly what the reference driver does, with
its own stage ↔ node mapping:

| Package stage | GDE plan nodes |
| --- | --- |
| Gate A (assets / design locks) | The node(s) whose documents record the asset + lock specs |
| Gate B (story architecture) | The node(s) for the story / episode documents |
| Gate C–D (episode factory) | One node per episode document |
| Gate E (validation / QC) | — (validation runs live in GDE; the package reads `list_findings` / `get_job_dag`) |
| Gate F (release) | — (release stays human in GDE; the package must not call `create_export` / `upload_export_to_drive` on its own) |

The adapter requirements are the same as the driver's: MCP tools
only, the same allowlist discipline (no approve / decide /
waive / release / manual-resolve), the same bounds, the same
resumable state, and every step auditable. The reference driver
is the conformance example: an adapter that cannot pass the
driver's unit tests (gate stop, forbidden tools never called,
bounded rounds, fail-closed escalation) is not an R4.4 executor.

## 9. What is still NOT_VERIFIED

- **Live provider.** The driver runs on the template engine;
  provider-backed generation / semantic review through the
  driver is untested live (same gate as the rest of the engine).
- **External-executor adoption.** The autonomous package has no
  GDE adapter yet (§8 is a mapping, not an implementation).
- **Long-run operation.** The driver has been exercised
  end-to-end in tests and in the live smoke (see the
  IMPLEMENTATION_REPORT addendum); no multi-day / multi-project
  production run has been observed.
