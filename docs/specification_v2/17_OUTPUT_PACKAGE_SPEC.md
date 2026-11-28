# 17 — Output Package Specification

## 1. Governing rule

The output tree is generated from the approved document plan. The tree below is a default packaging convention, not a fixed universal template. Empty folders and irrelevant documents must not be created merely to match the example.

## 2. Default tree

```text
<PROJECT_SLUG>_DOCUMENT_PACKAGE/
├── 00_PACKAGE_CONTROL/
│   ├── PACKAGE_README.md
│   ├── PROJECT_OVERVIEW.md
│   ├── DOCUMENT_INDEX.md
│   ├── PACKAGE_MANIFEST.json
│   ├── PACKAGE_SETTINGS.json
│   ├── REQUIREMENT_TRACEABILITY.csv
│   ├── SOURCE_REGISTER.csv
│   ├── DEPENDENCY_REGISTER.csv
│   ├── REVISION_HISTORY.md
│   └── VALIDATION_REPORT.md
├── 01_CORE_DOCUMENTS/
├── 02_SUPPORTING_DOCUMENTS/
├── 03_STRUCTURED_DATA/
│   ├── registries/
│   ├── tables/
│   └── schemas/
├── 04_TEMPLATES_AND_RULES/
├── 05_PROMPT_AND_INSTRUCTION_PACK/
├── 06_REVIEW_AND_APPROVAL/
└── 07_MACHINE_READABLE_EXPORT/
```

## 3. Package control files

### `PACKAGE_README.md`
Purpose, project summary, audience, navigation, output status meanings, requirements for downstream use, warnings and limitations.

### `PROJECT_OVERVIEW.md`
Approved brief summary, scope, objectives, constraints, intended output and project release ID. This is a derivative document and must reference the approved brief revision.

### `DOCUMENT_INDEX.md`
Every included file: document ID, revision ID, title, path, format, status, purpose, and dependencies.

### `PACKAGE_MANIFEST.json`
Must include:
- package ID and version;
- project ID;
- release ID;
- creation timestamp;
- application/build version;
- document plan/version;
- exact included document/revision IDs;
- relative file paths;
- formats and byte sizes;
- SHA-256 of each file;
- validation run IDs/statuses;
- approval IDs;
- waivers;
- warnings and `NOT_VERIFIED` checks;
- package checksum or signing metadata if configured.

### `REQUIREMENT_TRACEABILITY.csv`
Requirement ID, statement, origin, priority, source locator, document/section mapping, validation method, status, and waiver reference.

### `SOURCE_REGISTER.csv`
Source ID, title, type, authority, version/date, locator, checksum, extraction status, usage rights/restrictions, and documents using it.

### `DEPENDENCY_REGISTER.csv`
Dependency ID, upstream document/revision, downstream document, relationship type, mandatory flag, version policy, and resolution status.

### `REVISION_HISTORY.md`
Selected revisions and material changes since prior release, without exposing secrets.

### `VALIDATION_REPORT.md`
Ruleset version, exact targets checked, PASS/FAIL/BLOCKED/NOT_VERIFIED counts, findings, warnings, waivers, limitations and release recommendation.

## 4. Per-document front matter

Every Markdown document must include system-generated front matter:

```yaml
---
document_id: DOC-<generated-id>
revision_id: REV-<generated-id>
project_id: PRJ-<generated-id>
document_code: <stable-project-code>
title: <title>
document_type: <registered-type>
version: <revision-number>
status: DRAFT
language: <configured-language>
format: markdown
plan_version_id: <plan-version-id>
template_version_id: <id-or-null>
schema_version_id: <id-or-null>
created_at: <system-timestamp>
updated_at: <system-timestamp>
source_refs: []
dependency_refs: []
provenance_summary: mixed
---
```

Do not include placeholder strings as final system metadata. The exporter renders actual values from the frozen revision record.

## 5. Supported formats

- Markdown: primary human-readable format.
- TXT: plain text where requested.
- JSON: registries, plans, manifests, schemas and structured content.
- CSV: tabular registers with declared column order, encoding and null policy.
- ZIP: immutable package archive.

PDF/DOCX may be optional renderer plugins but are not part of the core requirement.

## 6. Export procedure

1. Select exact release ID and revision set.
2. Re-check release validity and permissions.
3. Materialize files in isolated temporary storage.
4. Render documents and metadata.
5. Verify unique safe paths, no prohibited files, and no missing required output.
6. Compute each file's SHA-256 and size.
7. Build manifest and registers.
8. Validate manifest against actual tree.
9. Create ZIP.
10. Run ZIP integrity test and extract-to-temp verification.
11. Persist export record and package checksum.
12. Mark export `EXPORTED` only after all checks pass.

A failed export leaves no successful export record; retain a failure record and cleanup temporary files safely.

## 7. Generative readiness semantics

`GENERATIVE_READY` is a project-specific release label that may be used only when:
- the target downstream use is declared;
- all required documents and structured fields exist;
- required references resolve;
- mandatory validations and approvals pass;
- warnings and limitations are disclosed;
- the package is portable and manifest-valid.

It does not mean the downstream model/platform will execute correctly or produce an acceptable result. That requires a separate downstream execution test, outside this product's core scope.
