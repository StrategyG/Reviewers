# MCP Interface Baseline

Use the official Model Context Protocol specification and the chosen SDK. Validate protocol version negotiation, transport, capabilities, authorization and client compatibility before release. Do not hand-roll protocol envelopes.

## Tools (planned)
- create_project
- update_brief / submit_brief_revision
- register_source / inspect_source
- normalize_requirements / map_requirement
- propose_document_plan / revise_document_plan / approve_plan
- start_document_generation / prepare_generation_task / submit_generated_document
- validate_document_revision / validate_plan / validate_release
- revise_document / analyze_impact
- approve_document_revision / request_changes
- compose_release / export_release

## Resources (planned, read-oriented)
- project overview and exact brief revisions
- source/requirement registers
- exact plan versions
- document index and exact revisions
- validation runs and release manifests

## Prompts (optional)
- analyze_project_brief
- design_document_architecture
- draft_document_from_blueprint
- review_document_completeness
- review_cross_document_consistency
- prepare_targeted_revision
- summarize_release

All operations use explicit IDs; resources enforce authorization. Optional capabilities are negotiated, not assumed. The protocol reference is https://modelcontextprotocol.io/specification.


## Implemented read-only resources
- `udg://projects/{project_id}/overview`
- `udg://projects/{project_id}/plans/{plan_id}`
- `udg://projects/{project_id}/contexts/{context_bundle_id}`
- `udg://projects/{project_id}/documents`

Each resource reads persistent state using explicit IDs and returns a bounded JSON snapshot. Reads do not mutate project state.

## Implemented reusable prompts
- `analyze_project_brief_prompt`
- `draft_document_from_context_prompt`
- `review_document_revision_prompt`

Prompts supply reusable task framing to a compatible MCP host. They do not bypass tool authorization, server-side validation, or approval gates.
