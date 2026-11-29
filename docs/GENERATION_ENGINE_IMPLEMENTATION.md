# Phase 4 — Generation Engine Implementation

**Roadmap state:** PARTIAL / NOT PRODUCTION-QUALIFIED  
**Implementation branch:** `spec-v2-universal-document-mcp`  
**Scope basis:** `docs/specification_v2/09_GENERATION_PIPELINE.md`, tool contracts in `14_MCP_INTERFACE_CATALOG.md`, storage rules in `15_STORAGE_AND_API.md`, and acceptance scenarios in `18_TESTING_ACCEPTANCE.md`.

This document describes the implemented slice and separates it from the remaining production requirements.

## 1. Generation modes

### SERVER_MODEL

- Uses the provider-neutral `GenerationProvider.generate(ProviderRequest) -> ProviderResponse` contract.
- A provider adapter must be registered in the application process with `register_provider(name, adapter)`.
- If no provider with the requested name is registered, the run becomes `FAILED` with `PROVIDER_NOT_CONFIGURED`.
- There is no fallback to host-assisted or deterministic generation.
- Provider timeout, attempt count, retry classification, usage/request metadata and returned cost metadata are normalized into the generation run.
- The repository does not ship a production provider adapter or a secure provider credential/configuration service. Tests use fake providers only.

### HOST_ASSISTED

- Reviewers creates a persisted run and immutable context bundle, then returns `AWAITING_HOST_OUTPUT`.
- The MCP host/model receives the explicit context, operation, instructions, format contract and limits.
- The host must call `submit_generation_output_tool` using the exact generation-run ID.
- The submission is parsed/validated and persisted as a DRAFT revision.
- Host-assisted execution is not server-side inference.

### DETERMINISTIC_ONLY

No LLM/provider is invoked. Supported operations:
- `RENDER_TEMPLATE`: scalar `{{ dotted.path }}` placeholders from structured JSON input; no expression evaluation, filters or arbitrary code execution.
- `SERIALIZE_JSON`: stable key ordering and canonical JSON output.
- `SERIALIZE_CSV`: explicit columns and rows, strict width/unknown-column validation.

The deterministic serializers declare their canonical output format. Bytes are never silently relabeled as another format.

## 2. Document operations and base revisions

Model/host modes support:
- `GENERATE`
- `REVISE`
- `EXPAND`
- `SUMMARIZE`
- `TRANSFORM`
- `AUDIT`

`REVISE`, `EXPAND`, `SUMMARIZE`, `TRANSFORM` and `AUDIT` require an exact `base_revision_id`. The engine snapshots that revision into the context as untrusted document data. At persistence time, the core service compares the expected base ID with the current revision pointer. A mismatch fails as `REVISION_CONFLICT`; it does not silently overwrite a concurrent revision.

## 3. Persisted data model

### `generation_runs`

One row per request. Records:
- run/project/plan/task/context/document identifiers;
- mode, operation, provider/model, output format;
- request payload and request SHA-256;
- context SHA-256 and base revision;
- state, attempt count/max attempts, retryable flag;
- error code/message and checkpoint JSON;
- output document/revision IDs and output SHA-256;
- idempotency key and timestamps.

### `generation_batches`

One row per multi-document batch. Records the frozen approved plan ID, mode, ordered per-document item states and request payload.

### `generation_tasks`

Legacy task rows are retained and enriched with run ID, mode, operation, output format, base revision, request snapshot and execution state. Existing host-assisted APIs continue to work.

## 4. Run lifecycle

Typical host-assisted run:

```text
REQUEST_ACCEPTED
  -> CONTEXT_ASSEMBLED
  -> AWAITING_HOST_OUTPUT
  -> OUTPUT_RECEIVED
  -> OUTPUT_PARSED
  -> OUTPUT_VALIDATED
  -> DRAFT_PERSISTED
  -> SUCCEEDED
```

Typical server-model run:

```text
QUEUED
  -> RUNNING
  -> DRAFT_PERSISTED
  -> SUCCEEDED
```

Transient provider errors can transition through `RETRY_WAIT` within the stored attempt budget. Permanent errors become `FAILED`. Explicit cancellation becomes `CANCELLED`. Interrupted server-model runs are detected when resumed in a new process and marked `GENERATION_INTERRUPTED`; when the prior failure is retryable and attempts remain, `retry_generation_run_tool` can explicitly retry the same persisted run.

A run reaching `SUCCEEDED` means a DRAFT revision has been persisted. It does not mean the revision passed all downstream validations, was approved, or is releasable.

## 5. Batch generation

- The batch is created from an approved plan and sorted deterministically using the plan dependency graph.
- Independent nodes can be prepared in the same batch advance.
- A node with dependencies is not started until every required upstream current revision is `APPROVED`.
- Draft-only upstream output is insufficient; the caller must validate and approve the exact upstream revision, then advance the batch.
- If an upstream node fails, downstream items become `BLOCKED_DEPENDENCY`.
- Aggregate status distinguishes `AWAITING_OUTPUT`, `WAITING_DEPENDENCIES`, `RUNNING`, `PARTIAL`, `FAILED`, `CANCELLED` and `SUCCEEDED`.
- Batch `SUCCEEDED` means all child generation runs have persisted their drafts; it is not a release or approval status.

Current limitation: the batch runner does not yet concurrently execute server-model provider calls. It is an explicit persisted orchestration baseline, not a distributed scheduler.

## 6. Output validation and provenance

Before a draft is persisted, the engine checks:
- non-empty textual output;
- max output character budget;
- valid JSON syntax for JSON;
- non-empty CSV header and consistent row width for CSV;
- required Markdown headings from the approved plan node.

The application owns document/revision IDs, state, hashes and timestamps. Each output revision stores the frozen context JSON and SHA-256 content hash. The generation run stores the resulting document/revision IDs and the same output hash. Audit events are written for run creation, failure, success, cancellation, retry request, batch creation and batch advancement.

This is baseline structural parsing/validation only. There is no full pinned JSON Schema registry, cross-document reference resolver, citation validator, semantic QC or post-validation queue in this phase slice.

## 7. Limits and retry behavior

Default limits:
- input context: 200,000 characters;
- output: 120,000 characters;
- requested output tokens: 8,000;
- provider timeout: 90 seconds;
- attempts: 2 (hard maximum 5).

Callers may set lower/higher values within hard caps. The adapter receives token/time/cost limits in `ProviderRequest`. The generation engine checks output characters and validates returned cost metadata against an optional max-cost budget. A provider adapter must itself enforce token and spend ceilings during the provider call; a post-response check cannot prevent spend already incurred.

Only errors marked retryable (for example temporary rate limit or timeout) are retried automatically, within the attempt cap. Schema/input/permission/provider-configuration errors are not blindly retried. There is no generalized exponential jitter policy or per-project/provider quota manager yet.

## 8. MCP tools

Generation run:
- `start_document_generation_tool`
- `submit_generation_output_tool`
- `get_generation_run_tool`
- `resume_generation_run_tool`
- `retry_generation_run_tool`
- `cancel_generation_run_tool`

Batch:
- `start_generation_batch_tool`
- `advance_generation_batch_tool`
- `get_generation_batch_tool`
- `cancel_generation_batch_tool`

Tool IDs are explicit. No implicit server session is used to identify a prior run.

## 9. Test evidence

Focused tests: `tests/test_generation_engine.py`.

Coverage includes:
- HOST_ASSISTED create/submit/resume/cancel and invalid output;
- deterministic template, JSON and CSV;
- unconfigured SERVER_MODEL explicit failure;
- fake provider success and bounded transient retry;
- idempotency conflict;
- base-revision conflict;
- output and input-context limits;
- multi-document dependency gating and failure propagation;
- cleanup of task/context rows when a context budget is rejected;
- interrupted SERVER_MODEL run recovery and attempt budget.

At the last verified CI checkpoint before the context-budget cleanup test was added, the repository suite reported **49 passed** on [run 46270597117](https://github.com/StrategyG/Reviewers/actions/runs/46270597117), commit `6499f522a6b0e9c58db5155078ec1b5fbf086838`. The newer context-cleanup test must pass on the final candidate CI run before claiming the updated test count.

## 10. Remaining Phase 4 gaps

1. No production provider adapter is configured/registered by default.
2. No provider secret store, credential rotation or real provider integration test.
3. SERVER_MODEL calls execute within the MCP request process; no durable queue, separate worker, lease, heartbeat or multi-process recovery.
4. Active-run tracking is process-local; multi-replica concurrency is not qualified.
5. Cancellation prevents draft commit where possible but does not yet guarantee cancellation of in-flight provider I/O.
6. No section-level long-document outline/assembly engine, selective regeneration or full canonical-fact registry/versioning.
7. Batch generation does not yet concurrently schedule independent SERVER_MODEL nodes.
8. No pinned template/schema registry, reference resolver, post-validation queue, full usage/cost accounting, golden corpus or load benchmarks.
9. No production acceptance run against a configured provider.

**Phase 4 status remains PARTIAL / NOT PRODUCTION-QUALIFIED.**
