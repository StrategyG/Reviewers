# Batch 0 — Requirement Traceability and Audit Baseline

**Audit branch:** `spec-v2-universal-document-mcp`
**Audit scope:** imported `docs/specification_v2/` specification (27 numbered documents plus supplemental catalogs, schemas and contracts).
**Method:** specification-based mapping to implementation surfaces and test expectations; statuses are conservative and do not assert runtime validation beyond evidence already recorded in `docs/STATUS.md`.

| ID | Requirement group | Spec | Implementation area | Test/evidence | Status | Next action |
|---|---|---|---|---|---|---|
| B0-01 | Product scope, roles and boundaries | 01 | project/auth/service | project CRUD tests; role tests absent | PARTIAL | clarify supported scope; implement authorization |
| B0-02 | MCP protocol contract | 02 | server/gateway | import CI; compatibility matrix absent | PARTIAL | client and transport matrix |
| B0-03 | Architecture boundaries | 03 | app/domain/infrastructure | architecture test absent | NOT VERIFIED | dependency enforcement |
| B0-04 | Subsystem contracts | 04 | domain modules | subsystem tests | NOT VERIFIED | contract tests per module |
| B0-05 | Persistence/domain model | 05 | DB/repositories | existing persistence tests | PARTIAL | constraint and migration tests |
| B0-06 | Document metamodel | 06 | schema/rendering | schema tests | PARTIAL | coverage of schema contract |
| B0-07 | Intake and requirement normalization | 07 | source/brief/requirements | existing workflow tests | PARTIAL | extraction formats and ambiguity |
| B0-08 | Dynamic plan graph | 08 | plan engine | plan validation tests | PARTIAL | graph coverage, cycles, impact |
| B0-09 | Generation modes and pipeline | 09 | generation/workflow | host-assisted workflow only; provider unconfigured | PARTIAL | lifecycle and mode tests |
| B0-10 | Context and provenance | 10 | source/context | context snapshot tests | PARTIAL | immutable provenance trace |
| B0-11 | Validation and QA | 11 | validators | baseline format/blueprint tests | PARTIAL | semantic and cross-document checks |
| B0-12 | Revision and dependency impact | 12 | revision/dependency | revision tests | PARTIAL | stale dependency and impact analysis |
| B0-13 | State machines | 13 | workflow/task state | workflow tests | PARTIAL | explicit transition table and terminal tests |
| B0-14 | MCP interface catalog | 14 | tools/resources/prompts | import and resource regression | PARTIAL | contract/interoperability tests |
| B0-15 | Storage and API | 15 | DB/storage | persistence tests | PARTIAL | concurrency/idempotency |
| B0-16 | Security/governance | 16 | policy/auth/file handling | preliminary threat model only | NOT VERIFIED | controls and security tests |
| B0-17 | Output package/release | 17 | release/export | release/export integration tests | PARTIAL | manifest, ZIP, path integrity |
| B0-18 | Testing and acceptance | 18 | test suite | existing CI/tests | PARTIAL | end-to-end acceptance fixture |
| B0-19 | Implementation roadmap | 19 | release engineering | roadmap documentation | DOCUMENTED | use gates as execution policy |
| B0-20 | Master build prompt | 20 | planning/build process | prompt document | DOCUMENTED | verify prompt alignment |
| B0-21 | Error taxonomy | 21 | errors/recovery | error tests incomplete | NOT VERIFIED | map errors to typed recovery |
| B0-22 | Decision records | 22 | architecture governance | decision doc | DOCUMENTED | resolve pending decisions |
| B0-23 | Canonical invariants | 23 | services/database | invariant tests incomplete | PARTIAL | property/invariant coverage |
| B0-24 | Configuration and limits | 24 | config/runtime | config tests incomplete | NOT VERIFIED | bounded runtime defaults |
| B0-25 | Traceability matrix | 25 | governance/docs | group-level mapping exists | PARTIAL | link each ID to code/test evidence |
| B0-26 | Implementation checklist | 26 | execution | checklist document | DOCUMENTED | update per batch |
| B0-27 | Protocol/reference baseline | 27 | protocol/docs | references document | DOCUMENTED | pin supported version/compatibility |
| B0-28 | Schema contracts | schemas/* | schema validation | existing schema parsing evidence | PARTIAL | contract and negative tests |
| B0-29 | Tool input contracts | contracts/* | MCP input validation | contract documentation | PARTIAL | runtime validation tests |
| B0-30 | Prompt/resource contracts | contracts/* | MCP server | docs and regression test | PARTIAL | client interoperability |

## Audit notes
- Initial atomic audit slice created at `docs/V12_ATOMIC_TRACEABILITY.md`; it is explicitly not a full atomization and mapped test evidence was inspected, not freshly executed.
- This is a specification-to-subsystem mapping, not exhaustive atomic traceability within every paragraph.
- Status labels reflect evidence noted in the current repository documentation; this batch has not executed the repository's test suite.
- A status of DOCUMENTED or PARTIAL is not a production readiness claim.
- Authentication, RBAC, project isolation, model-provider execution, full semantic validation, durable autonomous workers, and benchmark evaluation remain unresolved per the existing status report.

## Batch 0 acceptance criteria
- [x] Identify the full numbered specification inventory.
- [x] Map numbered specification areas and supplemental schema/contracts to implementation surfaces and test expectations.
- [x] Record conservative statuses and next actions.
- [x] Create an initial atomic MUST/SHOULD traceability slice (`docs/V12_ATOMIC_TRACEABILITY.md`) and inspect mapped source/test paths.
- [ ] Expand atomization to every requirement in specs 02–27 and supplemental schemas/contracts.
- [ ] Execute mapped tests on the candidate commit and capture commit-linked evidence.
