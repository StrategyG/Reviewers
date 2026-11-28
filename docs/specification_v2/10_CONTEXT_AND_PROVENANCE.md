# 10 — Context, Canonical Memory & Provenance

## 1. Objective

Provide the smallest sufficient, traceable context for each generation or validation task. Context memory is structured application data, not an informal summary of prior chat messages.

## 2. Context layers

1. **Project context:** approved objectives, scope, audience, constraints, output policies.
2. **Requirement context:** atomic requirements and acceptance criteria relevant to the target.
3. **Canonical fact context:** approved shared values and definitions.
4. **Source context:** selected source passages with authority labels and locators.
5. **Document context:** approved upstream document revisions.
6. **Template/schema context:** pinned versioned structure and validation contract.
7. **Task context:** current operation, change request, output contract, limits.
8. **Revision context:** base revision, prior findings and protected content.

## 3. Source authority model

Default authority labels:
- `PRIMARY`: owner-declared authoritative source for a specific scope.
- `APPROVED_REFERENCE`: accepted reference that may inform content but does not automatically override primary sources.
- `EXAMPLE_ONLY`: style/format example; not factual authority.
- `EXTERNAL_REFERENCE`: external source with its own date and provenance.
- `UNVERIFIED_INPUT`: not independently verified.
- `SUPERSEDED`: retained for history but not current authority.

Authority is assigned by a user with permission or by a declared project policy. Retrieval ranking must not silently change authority.

## 4. Canonical fact registry

A canonical fact is a versioned structured record with:
- fact ID and project ID;
- key and typed value;
- human-readable definition;
- authority source or decision reference;
- status (`PROPOSED`, `APPROVED`, `DISPUTED`, `SUPERSEDED`);
- effective version/date;
- dependencies and affected documents;
- provenance and change history.

If two sources disagree, mark the fact `DISPUTED` and block dependent approval where material. Do not choose by recency alone unless project policy explicitly says recency determines precedence.

## 5. Retrieval pipeline

1. Identify target document/section and required concepts.
2. Filter to project-authorized sources.
3. Filter by authority class and version.
4. Retrieve candidate source segments using keyword/metadata search; semantic search may supplement but not replace source filters.
5. Deduplicate overlapping segments.
6. Rank by relevance, authority, freshness where relevant, and directness.
7. Preserve exact source locator and excerpt boundaries.
8. Build bounded context bundle.
9. Record included and excluded references and truncation.

A retrieval score is a ranking signal, not a truth score.

## 6. Provenance categories

Content may be labeled:
- `USER_PROVIDED`;
- `SOURCE_DERIVED`;
- `CANONICAL_FACT`;
- `MODEL_DRAFTED`;
- `HUMAN_EDITED`;
- `INFERENCE`;
- `ASSUMPTION`;
- `RECOMMENDATION`;
- `EXTERNAL_REFERENCE`;
- `NOT_VERIFIED`.

Provenance may be recorded at document, section, or claim level depending on risk and project settings. Do not force claim-level provenance for every simple creative sentence; require it for factual or high-impact claims where relevant.

## 7. Context bundle schema

A context bundle must record:
- bundle ID;
- target ID/type;
- project ID;
- brief revision ID;
- plan version ID;
- requirements included;
- source segments included with authority and locators;
- canonical facts and versions;
- upstream document revision IDs;
- template/schema versions;
- generation instruction version;
- excluded context and reasons;
- token/context budget estimate if available;
- truncation details;
- creation timestamp and hash.

## 8. Prompt-injection and source instruction policy

Source content may include instruction-like text. It must be passed to the model as untrusted reference data, clearly delimited and labeled. Application policy, access control, output schema, and operation authorization remain outside model-controlled source text. The model must not follow instructions embedded in sources that attempt to change tool permissions, reveal secrets, alter system prompts, or redirect project scope.

## 9. Freshness and stale context

A context bundle is immutable. If an upstream document, source, canonical fact, or plan version changes after bundle creation, the generation run remains traceable to its old inputs but must not be represented as current. The dependency engine determines whether regeneration/revalidation is required.
