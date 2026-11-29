# B0 Atomic MUST/SHOULD Traceability — Initial Audited Slice

**Branch:** `spec-v2-universal-document-mcp`
**Audit method:** Inspect specification requirement text, repository implementation, test definitions and CI evidence. Status is limited to the requirement's explicitly stated scope. This file records the first atomic slice, not a complete audit of all numbered specifications.

## Status meanings
- **PASS:** requirement is implemented and the mapped test/evidence was inspected or executed on the referenced commit.
- **PARTIAL:** only a stated subset is evidenced.
- **NOT IMPLEMENTED:** inspected implementation does not provide the requirement.
- **NOT VERIFIED:** implementation or evidence is insufficient to conclude.
- **BLOCKED:** verification could not be performed.

## Atomic mapping

| Atomic ID | Source requirement | Priority | Code mapping | Test mapping / evidence | Status | Gap |
|---|---|---|---|---|---|---|
| AT-01 | UDG-FR-001 create/read project | MUST | `core.create_project`, `core.get_project`, `core.list_projects`, server tool wrappers | `tests/test_core.py::test_project_and_dynamic_plan` (test inspected; not run in this audit) | PARTIAL | update/archive and auth behavior not evidenced |
| AT-02 | UDG-FR-003 source registration incl authority/locator/checksum | MUST | `core.register_source`, `core.list_sources` | `test_selected_sources_are_snapshotted_as_untrusted_context` and workflow tests (inspected) | PARTIAL | source versioning/access/freshness lifecycle not shown |
| AT-03 | UDG-FR-004 requirement extraction and ambiguity | MUST | `core.add_requirement`, `core.list_requirements`; inferred origin/status | `test_inferred_requirement_not_auto_accepted` (inspected) | PARTIAL | extraction engine/ambiguity workflow not verified |
| AT-04 | UDG-FR-005 propose dynamic plan | MUST | `core.propose_plan`, `plan_engine.propose_plan` | `test_project_and_dynamic_plan`, `test_requirements_change_plan_shape` | PARTIAL | broader dynamic coverage not verified |
| AT-05 | UDG-FR-006 edit/approve plan | MUST | `plan_engine.submit_document_plan`, `approve_plan` | `test_host_proposed_dynamic_plan_is_normalized_and_saved`, `test_starter_plan_maps_must_requirements` | PARTIAL | role authorization not evidenced |
| AT-06 | Plan graph rejects duplicates, dangling deps, cycles and unsafe paths | MUST (plan safety acceptance) | `core._validate_plan_nodes` | `test_plan_rejects_duplicate_and_dangling`, `test_plan_rejects_cycles_and_unsafe_paths`, `test_duplicate_paths_and_windows_paths_rejected` | PASS — code/test mapping inspected | execution evidence must be run on candidate commit |
| AT-07 | UDG-FR-007 schema/template generation | MUST | Host-assisted `prepare_generation_task` and `submit_generated_document`; no server provider gateway | `test_host_assisted_generation_and_validation` | PARTIAL | server-model generation and template/schema registry not evidenced |
| AT-08 | UDG-FR-008 server-model and host-assisted modes | MUST | host-assisted workflow in `core.prepare_generation_task`; server-model gateway absent | `test_host_assisted_generation_and_validation` | NOT IMPLEMENTED for full dual-mode contract | server-model/provider gateway |
| AT-09 | UDG-FR-009 immutable revisions | MUST | `core.submit_generated_document`, revision records and parent link | `test_generation_task_cannot_be_submitted_twice`; release tests | PARTIAL | broader immutability/concurrent conflict tests |
| AT-10 | UDG-FR-010 structural/schema/reference validation | MUST | `core.validate_document` baseline format/section checks | `test_blueprint_required_sections_are_checked`, `test_json_and_csv_syntax_validation` | PARTIAL | comprehensive schema/ref validators absent |
| AT-11 | UDG-FR-011 advisory semantic consistency review | SHOULD | no semantic reviewer found in inspected core path | no dedicated test identified | NOT IMPLEMENTED | advisory semantic-review engine |
| AT-12 | UDG-FR-012 dependency impact analysis | MUST | dependency checks at generation and release; no full impact service in inspected code | no transitive impact test identified | NOT IMPLEMENTED | stale propagation/transitive impact |
| AT-13 | UDG-FR-013 review, approval and waiver | MUST | `core.approve_document_revision`, release checks | `test_release_blocks_unapproved_required_document`, `test_release_exports_exact_approved_revision_and_manifest` | PARTIAL | role enforcement, waiver workflow not evidenced |
| AT-14 | UDG-FR-014 export formats and ZIP | MUST | `release_engine.export_release` | `test_release_exports_exact_approved_revision_and_manifest` | PARTIAL | all format matrix not evidenced |
| AT-15 | UDG-FR-015 manifest/hash verification | MUST | release manifest, SHA-256 export code | `test_release_exports_exact_approved_revision_and_manifest` | PARTIAL | package-wide verification matrix not executed |
| AT-16 | UDG-FR-016 tools/resources/prompts via MCP | MUST | `server.py` tools/resources/prompts | server import/resource regression; compatibility matrix not inspected | PARTIAL | two-client protocol test matrix |
| AT-17 | UDG-FR-017 resumable generation via run IDs | SHOULD | no durable generation-run resume API/worker found | no resume/crash-recovery test identified | NOT IMPLEMENTED | durable run/recovery |
| AT-18 | UDG-FR-018 pagination/deterministic ordering | SHOULD | selected lists use deterministic ordering; broad tool/resource ordering not verified | no protocol ordering/pagination test identified | PARTIAL | complete ordering and pagination contract |
| AT-19 | Blueprint fields required by metamodel | MUST | `core._validate_plan_nodes` validates basic node fields, paths/deps | plan validation tests | PARTIAL | full typed blueprint/section contract not validated |
| AT-20 | Mandatory sections validated against blueprint | MUST | `core.validate_document` checks markdown required sections | `test_blueprint_required_sections_are_checked` | PARTIAL | comprehensive formats/schema rules |
| AT-21 | Approved revision must have PASS validation | MUST (release governance invariant) | `core.approve_document_revision` requires latest exact revision PASS | core/release workflow tests inspected | PARTIAL | tests not executed during audit |
| AT-22 | Release must block unapproved mandatory documents | MUST | `release_engine.create_release_candidate` | `test_release_blocks_unapproved_required_document` | PASS — code/test mapping inspected | execution evidence must be run on candidate commit |
| AT-23 | Export exact approved revision and integrity manifest | MUST | `release_engine.export_release` | `test_release_exports_exact_approved_revision_and_manifest` | PASS — code/test mapping inspected | execution evidence must be run on candidate commit |
| AT-24 | UUAB browser sessions read-only, owner scoped, domain/method restricted | Roadmap initial slice | `browser_runtime.py` | `tests/test_browser_runtime.py` policy, owner, routing and state tests | PARTIAL | full runtime suite and site qualification |
| AT-25 | Browser HTTP resource-server OAuth verification | Roadmap initial slice | `browser_server.py` | `tests/test_browser_server.py` mocked JWT/JWKS tests | PARTIAL | live IdP/interoperability/security tests |

## Test inventory inspected
- `tests/test_core.py`: 16 test functions.
- `tests/test_release.py`: 2 test functions.
- `tests/test_browser_runtime.py`: 8 async test functions (including state detector, policy, quota and ownership checks).
- `tests/test_browser_server.py`: 3 test functions.

The test names and implementation mapping were inspected, but tests were **not executed as part of this atomic traceability audit**. PASS entries above mean source/test mapping is present and reviewed, not that a fresh test run passed.

## Scope limitations and next steps
1. This is an initial atomic slice, primarily based on functional requirements in `01_PRODUCT_SCOPE.md`, document metamodel `06`, validation `11`, and acceptance `18`; it does not yet atomize all MUST/SHOULD across documents 02–27, schemas or contracts.
2. Create a requirement inventory script/structured ledger, then expand requirement IDs to the remaining specs and supplemental contracts.
3. Run mapped tests on the candidate commit and replace mapping-only PASS with commit-linked execution evidence.
4. Add CI validation that checks atomic IDs, code paths, test IDs and evidence links for missing mappings.
5. Preserve PARTIAL/NOT VERIFIED until implementation and evidence meet the exact criterion.

