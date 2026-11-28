# 09 — Document Generation Pipeline

## 1. Generation modes

### `SERVER_MODEL`
The MCP server invokes a configured provider adapter. Server owns the generation job, retries, output parsing, and draft persistence.

### `HOST_ASSISTED`
The server creates a generation task containing exact context, instructions, and output contract. The MCP host/model generates a response and submits it to the server using a dedicated submission tool. The server validates and persists the submitted draft. Host-assisted mode must not be described as server-side inference.

### `DETERMINISTIC_ONLY`
The server creates content from structured input and templates without an LLM. Use for repeatable formatting, registries, reports, and transforms.

Record mode on every generation run. Do not silently fall back from `SERVER_MODEL` to `HOST_ASSISTED` or deterministic templates.

## 2. Pipeline stages

1. `REQUEST_ACCEPTED`: validate project, target node and permissions.
2. `DEPENDENCIES_RESOLVED`: verify required upstream revisions are approved/current.
3. `CONTEXT_ASSEMBLED`: freeze context bundle and provenance references.
4. `OUTLINE_CREATED`: create outline if blueprint requires it.
5. `OUTLINE_VALIDATED`: verify required sections/order.
6. `CONTENT_GENERATED`: provider or host returns content.
7. `OUTPUT_PARSED`: parse to target canonical content format.
8. `SCHEMA_VALIDATED`: validate structured fields and format.
9. `REFERENCE_RESOLVED`: resolve known references; unresolved references are recorded.
10. `DRAFT_PERSISTED`: create immutable draft revision.
11. `POST_VALIDATION_QUEUED`: schedule remaining checks.
12. `RUN_COMPLETED`: complete only the generation run, not approval.

## 3. Context assembly contract

Context bundle includes:
- target project ID and brief revision;
- plan version/node ID;
- relevant requirement IDs;
- source IDs and selected segment locators;
- upstream document/revision IDs;
- canonical fact IDs/versions;
- template/schema versions;
- language/style constraints;
- explicit unknowns/exclusions;
- maximum context budget and truncation record.

The bundle must be immutable after generation begins. If inputs change, create a new run.

## 4. Output contract

Model output must be parsed against the target document format. The application, not the model, sets system metadata, IDs, hashes, timestamps, and revision state. Structured outputs must validate against the pinned schema. Markdown documents must satisfy required front matter and section blueprint.

## 5. Long-document strategy

- Generate an outline first for complex documents.
- Generate sections in dependency order.
- Preserve a stable terminology/canonical fact bundle.
- Maintain section IDs and document structure.
- Assemble one final revision from accepted section drafts.
- Run full-document validation after assembly.
- Avoid parallel generation of sections that depend on one another unless dependencies are explicitly resolved.

## 6. Batch orchestration

A batch contains a set of document nodes and a frozen plan version. Execute in topological order. Independent nodes may run concurrently within configured limits. Checkpoint after each document. If one fails, preserve successful outputs and report `PARTIAL`; do not mark the whole batch `SUCCEEDED` if mandatory nodes remain failed or pending.

## 7. Retry policy

Retry only transient errors (provider timeout, network interruption, temporary rate limit) within bounded attempts and backoff. Do not retry schema failures with identical input. For content defects, create a revision request containing exact findings. Enforce per-project and per-provider limits.

## 8. Provider gateway

Provider interface must normalize:
- `generate(request) -> response`;
- model/provider identifier;
- structured output support;
- context/output limits;
- timeout/cancellation;
- usage/cost metadata when returned;
- request ID;
- normalized errors.

No provider SDK types may leak into domain models. Provider credentials are server-side. Provider capability registry is based on tested capability declarations, not assumptions.

## 9. Generation failure behavior

Return stable failure codes: `PROVIDER_NOT_CONFIGURED`, `DEPENDENCY_NOT_APPROVED`, `CONTEXT_TOO_LARGE`, `PROVIDER_TIMEOUT`, `PROVIDER_RATE_LIMIT`, `OUTPUT_PARSE_ERROR`, `SCHEMA_VALIDATION_FAILED`, `PERMISSION_DENIED`, `REVISION_CONFLICT`, `CANCELLED`, `INTERNAL_ERROR`.

Each failure includes retryability, run ID, safe message, correlation ID, and remediation. Never fabricate content merely to convert a failed run to success.
