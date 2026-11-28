# 13 — State Machines & Transition Contracts

## 1. Project lifecycle

```mermaid
stateDiagram-v2
  [*] --> DRAFT
  DRAFT --> INTAKE_REVIEW
  INTAKE_REVIEW --> DRAFT: changes requested
  INTAKE_REVIEW --> PLAN_DRAFT: brief approved
  PLAN_DRAFT --> PLAN_APPROVED: owner approval
  PLAN_DRAFT --> BLOCKED: blocking ambiguity
  BLOCKED --> PLAN_DRAFT: blocker resolved
  PLAN_APPROVED --> GENERATING
  GENERATING --> VALIDATING
  VALIDATING --> REVISION_REQUIRED: failures found
  REVISION_REQUIRED --> GENERATING: revision accepted for regeneration
  VALIDATING --> IN_REVIEW: mandatory checks satisfied
  IN_REVIEW --> REVISION_REQUIRED: reviewer requests changes
  IN_REVIEW --> RELEASE_CANDIDATE: required approvals complete
  RELEASE_CANDIDATE --> RELEASED: release validation passes
  RELEASED --> ARCHIVED
```

The project may remain active after a release; subsequent changes create a new plan/release version. `BLOCKED` can be entered from any operational state when a mandatory gate fails, with a recorded `blocked_from_state`.

## 2. Document revision lifecycle

`DRAFT → IN_REVIEW → APPROVED → SUPERSEDED`

Alternate transitions:
- `IN_REVIEW → REVISION_REQUIRED → DRAFT` for a new revision, not mutation of the submitted revision.
- `DRAFT → BLOCKED` when required dependencies or inputs are unavailable.
- `APPROVED` remains immutable; a later edit creates a new `DRAFT` revision.

## 3. Generation run lifecycle

`QUEUED → RUNNING → SUCCEEDED | PARTIAL | FAILED | CANCELLED`

Rules:
- `SUCCEEDED` means the requested generation operation returned and the draft was persisted; it does not imply validation/approval.
- `PARTIAL` means some target items succeeded and others failed/skipped/blocked.
- `FAILED` means no acceptable generation result was persisted for the requested target scope.
- Cancellation must be best-effort and recorded.

## 4. Validation run lifecycle

`QUEUED → RUNNING → COMPLETED | FAILED | CANCELLED`

Individual findings use `PASS`, `FAIL`, `BLOCKED`, or `NOT_VERIFIED`. A run may be `COMPLETED` while containing failed findings; run completion is not a pass status.

## 5. Approval lifecycle

`PENDING → APPROVED | CHANGES_REQUESTED | REJECTED | WAIVED`

Approval decision must bind to target type, target ID, exact revision/plan version, approver, timestamp, and rationale.

## 6. Release lifecycle

`DRAFT → VALIDATING → READY → EXPORTED → SUPERSEDED`

A release cannot become `READY` until all mandatory document revisions, validation results, dependencies, approvals and waiver conditions are satisfied.

## 7. Transition enforcement

Transitions must be implemented in domain services, not left to UI state. Every transition validates actor permission, current state, required inputs and preconditions, then writes an audit event in the same transaction where feasible.
