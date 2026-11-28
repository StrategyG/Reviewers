# 25 — Requirements Traceability Matrix

| Requirement group | Authoritative specification | Main implementation modules | Primary tests |
|---|---|---|---|
| Product scope and roles | `01_PRODUCT_SCOPE.md` | project, auth | project CRUD, authorization |
| MCP protocol | `02_MCP_PROTOCOL_CONTRACT.md` | MCP gateway | protocol compatibility |
| Architecture boundaries | `03_SYSTEM_ARCHITECTURE.md` | application/domain/infrastructure | dependency architecture tests |
| Subsystem boundaries | `04_SUBSYSTEM_CATALOG.md` | all domain modules | module contract tests |
| Persistence model | `05_DOMAIN_MODEL.md` | repositories/migrations | DB constraint tests |
| Document schema | `06_DOCUMENT_METAMODEL.md` | document model/renderers | schema tests |
| Intake and requirements | `07_PROJECT_INTAKE.md` | brief/source/requirement | normalization/ambiguity tests |
| Dynamic document tree | `08_DYNAMIC_ARCHITECTURE_ENGINE.md` | plan service/graph | plan coverage/cycle tests |
| Generation modes | `09_GENERATION_PIPELINE.md` | provider gateway/worker | mode-specific tests |
| Context and provenance | `10_CONTEXT_AND_PROVENANCE.md` | context builder/source registry | source provenance tests |
| Validation | `11_VALIDATION_QA.md` | validators | seeded defect tests |
| Revision and dependencies | `12_REVISION_DEPENDENCY.md` | revision/dependency service | conflict/impact tests |
| State transitions | `13_STATE_MACHINES.md` | domain state machine | transition tests |
| Tools/resources/prompts | `14_MCP_INTERFACE_CATALOG.md` | MCP gateway | MCP tests |
| Persistence and APIs | `15_STORAGE_AND_API.md` | repositories/storage | transaction/idempotency tests |
| Security and governance | `16_SECURITY_GOVERNANCE.md` | auth/policy/file handling | security tests |
| Export | `17_OUTPUT_PACKAGE_SPEC.md` | release/export services | manifest/hash/ZIP tests |
| Quality gates | `18_TESTING_ACCEPTANCE.md` | test suite | end-to-end suite |
| Delivery plan | `19_IMPLEMENTATION_ROADMAP.md` | release engineering | gate review |
| Error semantics | `21_ERROR_TAXONOMY.md` | error mapping/recovery | retry/error contract tests |
| Architecture decisions | `22_DECISION_RECORDS.md` | architecture governance | ADR compliance review |
| System invariants | `23_CANONICAL_INVARIANTS.md` | domain services/database | invariant/property tests |
| Configuration | `24_CONFIGURATION_AND_LIMITS.md` | config/policy/limits | defaults/limit tests |

A requirement is not complete merely because its specification row exists. Implementation status must be recorded separately as `PASS`, `PARTIAL`, `FAIL`, `BLOCKED`, or `NOT_VERIFIED` with code/test evidence.
