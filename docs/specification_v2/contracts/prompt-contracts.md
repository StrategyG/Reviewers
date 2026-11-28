# MCP Prompt Contracts

Prompts are optional reusable templates exposed to clients. They help a host structure an interaction but do not enforce server-side business rules.

| Prompt name | Arguments | Intended use |
|---|---|---|
| `analyze_project_brief` | `project_id`, `brief_revision_id` | Review brief coverage and ambiguity |
| `design_document_architecture` | `project_id`, `brief_revision_id` | Explain and review proposed plan |
| `draft_document_from_blueprint` | `project_id`, `plan_version_id`, `document_code`, `context_bundle_id` | Draft a document from exact context |
| `review_document_completeness` | `project_id`, `document_id`, `revision_id` | Advisory review of one revision |
| `review_cross_document_consistency` | `project_id`, `revision_set_id` | Advisory cross-document review |
| `prepare_targeted_revision` | `project_id`, `document_id`, `base_revision_id`, `finding_ids` | Prepare a bounded change request |
| `summarize_release` | `project_id`, `release_id` | Explain a frozen release and its limitations |

Prompt templates must declare required arguments and avoid implicit selection of the current project. The prompt handler must not issue approvals or bypass tools/state transitions.
