# 12 — Revision, Dependency & Impact Analysis

## 1. Immutable revision model

Every edit creates a new `DocumentRevision`. Existing revisions are immutable. A revision records its parent revision, editor, change request, content hash, source/context bundle, template/schema versions, generation run, validation runs, and status.

## 2. Section identity

Use stable section IDs within a document lineage. Heading text may change without changing section identity when the logical section remains the same. If a section is split, merged, or deleted, record a section migration map so references can be updated or flagged.

## 3. Dependency types

- `REQUIRES`: mandatory input needed before generation/approval.
- `REFERENCES`: informational relation, does not block generation by itself.
- `DERIVED_FROM`: downstream content derived from upstream facts/content.
- `VALIDATES`: one document/rule set checks another.
- `OPTIONAL_CONTEXT`: useful but not mandatory context.

Each dependency has direction, source/target IDs, mandatory flag, rationale, version policy (`PINNED_REVISION` or `APPROVED_CURRENT`), and status.

## 4. Staleness policy

- `PINNED_REVISION`: downstream content remains tied to an exact upstream revision. It is not silently updated.
- `APPROVED_CURRENT`: downstream depends on the latest approved upstream revision. When that revision changes, downstream is marked `REVIEW_REQUIRED` or `STALE` according to dependency type.

Do not use a floating `latest` reference inside immutable releases.

## 5. Change impact algorithm

1. Capture old and new revision IDs.
2. Compute semantic/structural change summary; preserve raw diff.
3. Identify direct downstream dependencies.
4. Traverse dependency graph to determine transitive affected nodes.
5. Classify impact: `NONE`, `LOW`, `MODERATE`, `HIGH`, `CRITICAL`.
6. Explain the rule causing impact and affected section/document IDs.
7. Recommend actions: no change, review, revalidate, targeted revise, regenerate, or human decision.
8. Obtain authorization before applying a change plan.
9. Create new revisions; do not mutate old revisions or historical releases.

## 6. Revision modes

- `PATCH`: change only explicitly targeted sections.
- `REGENERATE_SECTION`: regenerate selected section with protected surrounding content.
- `REGENERATE_DOCUMENT`: replace full content when authorized.
- `RECONCILE`: propose conflict resolutions without choosing silently.
- `MIGRATE_SCHEMA`: transform document to new schema version with migration record.

## 7. Optimistic concurrency

Every update includes `base_revision_id` or `expected_version`. If the current revision differs, return `REVISION_CONFLICT` with both revision identifiers. Never last-write-wins for approved documents.

## 8. Approval binding

Approval is tied to exact revision ID. A new revision is unapproved by default. Historical approval remains in the audit trail but cannot authorize a different revision.

## 9. Release integrity

A Release contains exact document revision IDs, exact plan version, source register snapshot, validation runs, approval references and waiver references. Any subsequent edit requires a new release candidate.
