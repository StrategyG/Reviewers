# 01 — Product Scope & Requirements

## 1. Mission

Build a universal MCP server that transforms a user's brief and approved source materials into structured, coherent, traceable, validated, versioned text-document packages.

## 2. Primary product outcomes

1. Convert natural-language requests into explicit requirements and unresolved questions.
2. Propose the smallest complete document architecture that meets the request.
3. Create a typed blueprint for every deliverable before drafting its content.
4. Generate documents individually, by section, or in dependency order.
5. Preserve a single canonical representation of shared project facts.
6. Detect structural errors, unresolved references, contradictions, stale dependencies, and unsupported claims.
7. Revise only affected content while preserving prior revisions.
8. Record provenance, validation, review, approval, and export history.
9. Export a portable package of exact document revisions.
10. Expose all applicable functions through standard MCP primitives without requiring a particular host/client.

## 3. Explicit non-goals

- Image, audio, video, or 3D generation.
- Browser control or external application automation.
- Executing downstream production tasks.
- Assuming access to an MCP host's hidden conversation/model state.
- Replacing the MCP host's model orchestration logic.
- Automatically approving generated documents.
- Hardcoding one industry-specific document tree.
- Treating model output as factual truth without supporting evidence.

## 4. User roles

| Role | Allowed responsibilities |
|---|---|
| `OWNER` | Project configuration, policy, plan approval, release approval, member management |
| `ADMIN` | Workspace configuration, templates, provider settings, access management |
| `EDITOR` | Brief, sources, plan drafts, document drafting and revision |
| `REVIEWER` | Review assigned revisions; request changes or approve when authorized |
| `VIEWER` | Read project and documents |
| `EXPORTER` | Export approved releases according to policy |

Authorization is enforced by the server for every operation. Role names do not imply unrestricted access to every project.

## 5. Functional requirements

| ID | Requirement | Priority | Verification |
|---|---|---|---|
| UDG-FR-001 | Create/read/update/archive projects | MUST | API + persistence tests |
| UDG-FR-002 | Capture free-form brief and structured constraints | MUST | Intake tests |
| UDG-FR-003 | Register sources with authority, locator, version and checksum | MUST | Source tests |
| UDG-FR-004 | Extract requirements and mark ambiguity | MUST | Requirement fixtures |
| UDG-FR-005 | Propose dynamic document plan before long-form drafting | MUST | Plan generation tests |
| UDG-FR-006 | Allow owner/editor to edit and approve plan version | MUST | Permission/state tests |
| UDG-FR-007 | Generate documents by schema/template | MUST | Generation tests |
| UDG-FR-008 | Support server-model and host-assisted modes | MUST | Mode-specific tests |
| UDG-FR-009 | Store immutable document revisions | MUST | Revision tests |
| UDG-FR-010 | Validate structure, schema and cross-references | MUST | Deterministic validator tests |
| UDG-FR-011 | Run advisory semantic consistency review | SHOULD | Labeled review tests |
| UDG-FR-012 | Perform dependency impact analysis | MUST | Graph tests |
| UDG-FR-013 | Record human review, approval and waiver | MUST | Authorization tests |
| UDG-FR-014 | Export Markdown/JSON/CSV/TXT/ZIP as specified | MUST | Export tests |
| UDG-FR-015 | Produce manifest and hash verification | MUST | Hash verification tests |
| UDG-FR-016 | Expose tools/resources/prompts via MCP | MUST | MCP protocol tests |
| UDG-FR-017 | Support resumable long-running generation through explicit run IDs | SHOULD | Job recovery tests |
| UDG-FR-018 | Provide pagination and deterministic resource/tool ordering | SHOULD | Protocol tests |

## 6. Non-functional requirements

- **Protocol compatibility:** implement one pinned MCP protocol version at release and negotiate only explicitly supported versions/capabilities.
- **Portability:** output files must be readable outside the MCP server.
- **Durability:** project and workflow state persists across process restarts.
- **Traceability:** every revision links to exact inputs, template/schema, generation run and validation run.
- **Determinism:** deterministic validators produce repeatable results for the same input and ruleset version.
- **Security:** tenant/project isolation, secret isolation, safe file handling, and least privilege.
- **Recoverability:** jobs checkpoint and can resume or fail explicitly.
- **Extensibility:** add document types, templates, schemas and model adapters without changing core domain contracts.
- **No false success:** missing evidence remains `NOT_VERIFIED` or `BLOCKED`.

## 7. Success metrics

Track measurable product outcomes:
- first-pass structural validation rate;
- cross-document contradiction rate per release;
- unresolved reference count per release;
- number of manual corrections per document;
- generation retry rate and root causes;
- export integrity pass rate;
- percent of material claims with provenance;
- percentage of plan nodes with clear purpose and acceptance criteria;
- successful recovery rate for transient generation failures.

Do not define success solely by word count, number of files, or model response length.
