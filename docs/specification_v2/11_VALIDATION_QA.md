# 11 — Validation & Quality Assurance

## 1. Validation philosophy

Validation must be layered and evidence-aware. Deterministic checks and model-assisted semantic reviews are separate systems with separate authority. No validation process may modify the document it is checking.

## 2. Layers and rules

### L0 — File/encoding
- safe relative paths;
- no path traversal;
- unique filenames;
- valid UTF-8 where expected;
- allowed file extension and size;
- no prohibited binary payloads in text-only export unless explicitly allowed.

### L1 — Syntax/schema
- Markdown/front matter parse;
- JSON parse and JSON Schema validation;
- CSV header, column order, encoding, delimiter, quoting, row length and type checks;
- template metadata validity;
- document schema version pinned and available.

### L2 — Document structure
- all mandatory sections exist;
- section IDs and ordering match blueprint;
- mandatory tables/blocks exist;
- metadata fields are present;
- unresolved placeholders are flagged;
- no duplicate required section IDs;
- word/size constraints respected where explicitly configured.

### L3 — Requirement coverage
- every MUST requirement maps to at least one document section/check;
- evidence or content exists for mapped requirements;
- status is not `SATISFIED` merely because a requirement is mentioned;
- unmet requirements remain visible.

### L4 — Reference/dependency
- source IDs exist and are authorized;
- document references resolve to exact revision or approved current pointer according to policy;
- section anchors exist;
- dependencies are compatible and not stale;
- no circular mandatory dependency;
- every external locator includes enough metadata to identify it.

### L5 — Canonical consistency
- named entities/IDs match canonical registry;
- quantities, dates, units, definitions and terminology match approved facts;
- disputed facts are not presented as settled;
- superseded source values are not used as current without an explicit exception.

### L6 — Semantic review (advisory)
- clarity and unambiguous wording;
- completeness against intent;
- internal logic and cause/effect;
- unsupported assumptions;
- audience suitability;
- contradictory instructions;
- actionable operational detail.

AI-assisted semantic output must be tagged `MODEL_ASSISTED_ADVISORY`. It is not a deterministic truth check and cannot alone authorize release where human review is required.

### L7 — Release/package
- required documents have approved exact revisions;
- no mandatory finding remains failed or blocked;
- required waivers are approved;
- manifest paths/revisions/hashes match actual files;
- ZIP integrity passes;
- package index and registers match contents.

## 3. Finding contract

Each finding:
- `finding_id`;
- `validation_run_id`;
- `target_type`, `target_id`, `revision_id` where applicable;
- `rule_id` and `ruleset_version`;
- `layer` and severity;
- status `PASS|FAIL|BLOCKED|NOT_VERIFIED`;
- evidence locator;
- expected condition;
- observed condition;
- explanation;
- recommended action;
- human disposition/waiver reference if any.

Severity: `CRITICAL`, `MAJOR`, `MODERATE`, `MINOR`, `INFO`.

## 4. Status aggregation

Do not calculate a single score that hides a critical blocker. Aggregate status rules:
- Any unresolved `CRITICAL` failure → release `NO_GO`.
- Any required rule `BLOCKED` → release `BLOCKED` unless an authorized waiver is permitted by policy.
- Any required check `NOT_VERIFIED` → cannot claim full validation pass.
- Warnings may yield `GO_WITH_WARNINGS` only if policy permits and no required blocker exists.
- All required deterministic checks passing is not equivalent to semantic perfection.

## 5. Waivers

A waiver must include finding/rule ID, scope, reason, authority, approver, timestamp, expiry/review condition if applicable. A waiver does not rewrite the finding; it records an authorized exception.

## 6. Validator separation

- Structural validators are code-based.
- Schema validators use pinned schemas.
- Reference/dependency validators use registries and graph queries.
- Canonical consistency checks use typed facts and exact comparisons where possible.
- Semantic validators may use an LLM, but must return evidence and uncertainty.
- Human review decisions are stored separately.

## 7. Acceptance rule

A document is `VALIDATED` only relative to a named ruleset and exact revision. A release is `READY_FOR_RELEASE` only when all configured mandatory validation/approval gates pass. The phrase `GENERATIVE READY` must always be qualified as text-package readiness for a stated target/use, never as guaranteed downstream success.
