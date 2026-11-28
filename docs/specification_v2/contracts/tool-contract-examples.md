# MCP Tool Contract Examples

These are application-level examples. Exact MCP envelope/metadata is supplied by the selected SDK and negotiated protocol version. Do not hand-roll or assume a protocol envelope from this file.

## 1. `create_project`

Purpose: create a project and initial brief draft. Mutating operation.

Input:
```json
{
  "title": "Example Project",
  "description": "A domain-neutral document production project.",
  "language": "en",
  "workspace_id": "ws_...",
  "idempotency_key": "create-project-0001"
}
```

Output:
```json
{
  "project_id": "prj_...",
  "brief_id": "brf_...",
  "project_status": "DRAFT"
}
```

## 2. `propose_document_plan`

Purpose: propose a dynamic document tree. Does not approve the plan. Potentially long-running; returns a run ID if background processing is required.

Input:
```json
{
  "project_id": "prj_...",
  "brief_revision_id": "brv_...",
  "source_ids": ["src_..."],
  "preferences": {
    "default_format": "md",
    "include_machine_readable_exports": true
  }
}
```

Output:
```json
{
  "plan_id": "pln_...",
  "plan_version_id": "plv_...",
  "status": "DRAFT",
  "node_count": 5,
  "blocking_findings": [],
  "requires_owner_approval": true
}
```

## 3. `start_document_generation`

Purpose: start one generation run using a pinned approved plan node.

Input:
```json
{
  "project_id": "prj_...",
  "plan_version_id": "plv_...",
  "document_code": "DOC-OVERVIEW",
  "mode": "SERVER_MODEL",
  "generation_operation": "CREATE",
  "output_format": "md",
  "provider_profile_id": "provider-default",
  "idempotency_key": "generate-overview-0001"
}
```

Output:
```json
{
  "generation_run_id": "gen_...",
  "status": "QUEUED",
  "target_document_code": "DOC-OVERVIEW"
}
```

## 4. `prepare_generation_task`

Purpose: create a bounded task contract for `HOST_ASSISTED` mode. Does not generate or persist final document content.

Input:
```json
{
  "project_id": "prj_...",
  "plan_version_id": "plv_...",
  "document_code": "DOC-OVERVIEW",
  "generation_operation": "CREATE"
}
```

Output:
```json
{
  "generation_task_id": "gtask_...",
  "context_bundle_id": "ctx_...",
  "output_schema_ref": "udg://schemas/document-content/v1",
  "instructions_resource": "udg://generation-tasks/gtask_.../instructions",
  "status": "AWAITING_HOST_OUTPUT"
}
```

## 5. `submit_generated_document`

Purpose: submit content produced by the MCP host/model. The server parses, checks schema and stores a draft revision; it does not approve it.

Input:
```json
{
  "project_id": "prj_...",
  "generation_task_id": "gtask_...",
  "context_bundle_id": "ctx_...",
  "document_code": "DOC-OVERVIEW",
  "base_revision_id": null,
  "content_format": "markdown",
  "content": "# Project Overview\n...",
  "idempotency_key": "submit-host-draft-0001"
}
```

Output:
```json
{
  "document_id": "doc_...",
  "revision_id": "rev_...",
  "status": "DRAFT",
  "schema_validation": "PASS"
}
```

## 6. `validate_document_revision`

Input:
```json
{
  "project_id": "prj_...",
  "document_id": "doc_...",
  "revision_id": "rev_...",
  "ruleset_version": "1.0.0",
  "layers": ["FILE", "SCHEMA", "STRUCTURE", "REQUIREMENT", "REFERENCE", "CANONICAL"]
}
```

Output:
```json
{
  "validation_run_id": "val_...",
  "run_status": "COMPLETED",
  "summary": {"PASS": 18, "FAIL": 1, "BLOCKED": 0, "NOT_VERIFIED": 2},
  "release_eligible": false
}
```

## 7. `export_release`

Purpose: materialize an already approved and validated immutable release. This is a side-effecting file operation.

Input:
```json
{
  "project_id": "prj_...",
  "release_id": "rel_...",
  "format_options": ["md", "json", "csv", "zip"],
  "idempotency_key": "export-release-0001"
}
```

Output:
```json
{
  "export_id": "exp_...",
  "status": "QUEUED",
  "release_id": "rel_..."
}
```

## Contract rules

- IDs shown with `...` are illustrative only; the server creates real IDs.
- A real tool schema must set required fields, enums, ranges, descriptions, and `additionalProperties` policy.
- Every mutation checks authorization, state, idempotency, and optimistic concurrency where applicable.
- Tool output must distinguish run completion from content validation and approval.
- The tool handler returns a stable application error code on failure.
