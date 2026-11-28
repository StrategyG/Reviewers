# V2 Batch 2 — Granular Requirement Traceability

Audit scope: imported V2 spec documents and the current branch source/tests at the time of review. This is an initial mapping; items marked PARTIAL or NOT VERIFIED are not acceptance proof.

| Requirement ID | Requirement | Evidence location | Test evidence | Status | Next action |
|---|---|---|---|---|---|
| RT-001 | Project lifecycle | core/db/server | project CRUD tests | PARTIAL | lifecycle/state matrix |
| RT-002 | Source registry | core/db | source provenance tests | PARTIAL | ingestion formats |
| RT-003 | Requirement registry | core/db | requirement tests | PARTIAL | full source trace |
| RT-004 | Plan proposal | plan_engine | planning tests | PARTIAL | plan versioning |
| RT-005 | Plan submit/approval | plan_engine/core | submit tests | PARTIAL | role approval |
| RT-006 | Dependency validation | plan_engine | cycle/dangling tests | PARTIAL | graph edge cases |
| RT-007 | Generation workflow | core/server | task workflow tests | PARTIAL | complete generation modes |
| RT-008 | Context/provenance | core | context snapshot tests | PARTIAL | provenance retention |
| RT-009 | Artifact revision | core/db | revision tests | PARTIAL | conflict/impact detection |
| RT-010 | Validation | core | validator tests | PARTIAL | semantic validators |
| RT-011 | Release | release_engine | release tests | PARTIAL | release immutability |
| RT-012 | Export | release_engine | ZIP tests | PARTIAL | manifest verification |
| RT-013 | MCP resource exact lookup | server/plan_engine | resource regression test | PASS | interoperability matrix |
| RT-014 | Authentication | server | none | NOT IMPLEMENTED | auth design/implementation |
| RT-015 | RBAC | server/domain | none | NOT IMPLEMENTED | permission matrix |
| RT-016 | Tenant/project isolation | DB/service | none adequate | NOT VERIFIED | isolation tests |
| RT-017 | Provider gateway | generation subsystem | none | NOT IMPLEMENTED | adapter contract |
| RT-018 | Semantic consistency | validator | none adequate | NOT IMPLEMENTED | rules/evaluator |
| RT-019 | Change-impact analysis | revision subsystem | none | NOT IMPLEMENTED | dependency graph |
| RT-020 | Worker retry/cancel | task lifecycle | none adequate | NOT VERIFIED | durable execution |
| RT-021 | Observability | runtime | import CI only | NOT VERIFIED | structured telemetry |
| RT-022 | Backup/restore | persistence | none | NOT VERIFIED | recovery test |
| RT-023 | Security threat model | governance | no comprehensive evidence | NOT VERIFIED | threat review |
| RT-024 | MCP client interoperability | protocol layer | import check only | NOT VERIFIED | client matrix |
| RT-025 | Evaluation corpus | evaluation | no benchmark evidence | NOT IMPLEMENTED | golden corpus |
| RT-026 | Production release gate | roadmap/docs | no full gate evidence | NOT VERIFIED | evidence collection |

## Limitation
The imported specification comprises many detailed requirements; this matrix groups the implementation surface into 26 operational traceability IDs. It does not replace a formal one-to-one trace against every numbered requirement in every specification document.