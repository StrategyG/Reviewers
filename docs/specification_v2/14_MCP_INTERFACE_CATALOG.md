# 14 — MCP Interface Catalog

## 1. Naming and interface conventions

- Tool names use lowercase `snake_case` and a stable prefix/category where useful.
- One tool represents one coherent operation; avoid a universal `do_everything` tool.
- Input and output contracts are versioned independently from MCP protocol version.
- All project-scoped tools require explicit `project_id` unless operating on a project-creation request.
- Mutating tools require authorization and idempotency/optimistic-concurrency rules.
- Tool descriptions explain effect, target, required permissions, and potential side effects.
- Use structured output where supported by the negotiated protocol/SDK, while retaining a clear textual summary for clients.
- Tool lists should be deterministic and expose only capabilities authorized for the requester.

## 2. Tool families

### Project and brief
- `create_project`
- `get_project`
- `update_project`
- `archive_project`
- `create_brief_revision`
- `get_brief`
- `analyze_brief`
- `approve_brief_revision`

### Sources and requirements
- `register_source`
- `get_source`
- `list_sources`
- `extract_source_text`
- `normalize_requirements`
- `get_requirement_matrix`
- `resolve_requirement`

### Document plan
- `propose_document_plan`
- `get_document_plan`
- `revise_document_plan`
- `validate_document_plan`
- `approve_document_plan`
- `get_document_dependency_graph`

### Documents
- `create_document_from_blueprint`
- `get_document`
- `list_documents`
- `get_document_revision`
- `prepare_generation_task`
- `submit_generated_document`
- `start_document_generation`
- `start_generation_batch`
- `get_generation_run`
- `cancel_generation_run`
- `resume_generation_run`
- `revise_document`
- `compare_document_revisions`
- `lock_document_revision`

### Validation and review
- `validate_document_revision`
- `validate_document_set`
- `validate_cross_document_consistency`
- `get_validation_run`
- `list_validation_findings`
- `submit_document_review`
- `record_review_decision`
- `create_waiver`

### Release and export
- `create_release_candidate`
- `validate_release`
- `approve_release`
- `export_release`
- `get_export_status`
- `verify_export_package`

## 3. Tool call lifecycle

For every tool call:
1. Validate MCP request and input JSON Schema.
2. Resolve authenticated principal.
3. Authorize operation against workspace/project/target.
4. Validate state and dependencies.
5. Check idempotency or concurrency token.
6. Execute use case.
7. Persist result and audit event.
8. Return stable structured result or typed application error.

## 4. Tools with side effects

Read tools must not mutate domain state. Mutating tools must make side effects clear in descriptions. Create/update/approve/export calls must be separate. A generation call creates draft content, not approval. `export_release` may create a package and write files; it must require an authorized release and idempotency key or explicit new package version.

## 5. Resources

Suggested resource URI templates:
- `udg://projects/{project_id}/overview`
- `udg://projects/{project_id}/brief/{brief_revision_id}`
- `udg://projects/{project_id}/requirements`
- `udg://projects/{project_id}/sources`
- `udg://projects/{project_id}/plans/{plan_version_id}`
- `udg://projects/{project_id}/documents`
- `udg://projects/{project_id}/documents/{document_id}/revisions/{revision_id}`
- `udg://projects/{project_id}/validation/{validation_run_id}`
- `udg://projects/{project_id}/releases/{release_id}/manifest`

Resources are read-oriented and must be authorization checked. Large resources must be paginated or split into bounded resources. Use exact revision IDs when historical reproducibility is required.

## 6. Prompts

Expose reusable prompts such as:
- `analyze_project_brief`
- `design_document_architecture`
- `draft_document_from_blueprint`
- `review_document_for_completeness`
- `review_cross_document_consistency`
- `prepare_revision_request`
- `prepare_release_summary`

Prompts are reusable templates, not mandatory enforcement. Tool implementation and server-side rules remain authoritative.

## 7. Explicit persistent handles

Because protocol state is not a durable workflow store, tools must return IDs and require them for follow-on calls. Example:
- `start_generation_batch` returns `generation_run_id`;
- `get_generation_run` requires that ID;
- `submit_generated_document` requires task ID, document ID, plan version, context bundle ID and base revision ID.

Do not assume a prior request establishes hidden server context.

## 8. Optional protocol features

Cancellation, progress, elicitation, subscriptions, tasks extensions or other optional protocol features may be used only after capability negotiation and compatibility testing. Core persistence and job polling must work even when such extensions are unavailable.
