# 07 — Project Intake & Requirement Normalization

## 1. Intake goals

Translate user intent into a reviewable brief and atomic requirements before proposing a document tree.

## 2. Intake fields

| Field | Required to save draft | Required to approve brief |
|---|---|---|
| Project title | Yes | Yes |
| Primary objective | No | Yes |
| Context/background | No | When material to scope |
| Intended reader/user | No | Yes or explicitly `NOT_APPLICABLE` |
| Scope | No | Yes |
| Exclusions | No | Yes or explicitly none |
| Required deliverables | No | Yes |
| Output format | No | Yes for each deliverable or system default accepted |
| Constraints | No | Yes or explicitly none |
| Acceptance criteria | No | Yes |
| Source materials | No | If brief depends on sources, yes |
| Language/locale | Default configurable | Yes |
| Risk/approval level | Default policy | Yes for high-impact workflows |

Drafts may be saved partially. Do not force users to answer optional fields before they can save.

## 3. Parsing procedure

Extract:
- objective statements;
- deliverables;
- intended audiences;
- mandatory constraints and prohibitions;
- output formats;
- quality expectations;
- sources and their authority;
- dependencies;
- open questions;
- assumptions;
- acceptance tests.

Each extracted item records the exact brief/source locator that supports it.

## 4. Ambiguity handling

Classify ambiguities:
- `BLOCKING`: prevents choosing a safe or correct architecture;
- `NON_BLOCKING`: can proceed using a labeled conservative default;
- `OPTIONAL`: preference that can remain unset.

For blocking ambiguity, request one decision at a time where possible. For non-blocking ambiguity, record the default and let the owner change it. Never silently turn a suggestion into a binding requirement.

## 5. Requirement normalization

Split compound sentences into atomic requirements. Every requirement must describe one verifiable condition. Preserve original text and normalized statement separately. Record origin, priority, source locator, verification method, and acceptance criteria.

## 6. Requirement traceability

Each requirement is mapped to one or more of:
- document nodes;
- document sections;
- validation rules;
- release checks.

A required requirement with no mapping is a plan defect. A requirement mapped to a document but not verified is not `SATISFIED`.

## 7. Brief approval

A brief can be `APPROVED` only when required intake fields and blocking ambiguities are resolved or explicitly waived by an authorized owner. Approval applies to one exact brief revision.
