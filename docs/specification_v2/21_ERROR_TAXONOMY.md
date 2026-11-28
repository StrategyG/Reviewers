# 21 — Error Taxonomy & Recovery Contracts

## 1. Error envelope

Every application error uses the same logical envelope:

```json
{
  "code": "DEPENDENCY_NOT_APPROVED",
  "message": "A required upstream document revision is not approved.",
  "category": "STATE_CONFLICT",
  "retryable": false,
  "correlation_id": "req_<generated>",
  "target_id": "doc_<id>",
  "details": {},
  "remediation": "Approve the required upstream revision or select an eligible revision."
}
```

Do not expose stack traces, secrets, provider credentials, or unauthorized object existence.

## 2. Error categories

| Code | Category | Retryable by default | Meaning |
|---|---|---:|---|
| `INVALID_ARGUMENT` | INPUT | No | Request failed input/schema validation |
| `UNAUTHENTICATED` | AUTH | No | Caller identity missing/invalid |
| `PERMISSION_DENIED` | AUTH | No | Principal lacks operation/resource permission |
| `PROJECT_NOT_FOUND` | RESOURCE | No | Project unavailable to caller |
| `RESOURCE_NOT_FOUND` | RESOURCE | No | Target object missing/unavailable |
| `BRIEF_NOT_APPROVED` | STATE_CONFLICT | No | Brief gate incomplete |
| `PLAN_NOT_APPROVED` | STATE_CONFLICT | No | Generation requires approved plan |
| `DEPENDENCY_NOT_APPROVED` | STATE_CONFLICT | No | Mandatory dependency unavailable |
| `DEPENDENCY_CYCLE` | VALIDATION | No | Mandatory dependency graph contains cycle |
| `REVISION_CONFLICT` | CONCURRENCY | No | Base revision stale |
| `IDEMPOTENCY_CONFLICT` | CONCURRENCY | No | Same idempotency key reused with different input |
| `SCHEMA_VALIDATION_FAILED` | VALIDATION | No | Output does not satisfy pinned schema |
| `REFERENCE_UNRESOLVED` | VALIDATION | No | Required cross-reference cannot resolve |
| `SOURCE_CONFLICT` | CONTENT_CONFLICT | No | Authoritative source values conflict |
| `SOURCE_UNAVAILABLE` | DEPENDENCY | Conditional | Required source cannot be retrieved |
| `PROVIDER_NOT_CONFIGURED` | PROVIDER | No | Server-side generation mode has no provider configured |
| `PROVIDER_TIMEOUT` | PROVIDER | Yes | Provider timed out |
| `PROVIDER_RATE_LIMIT` | PROVIDER | Yes, bounded | Provider rate limit reached |
| `PROVIDER_UNAVAILABLE` | PROVIDER | Yes, bounded | Provider temporarily unavailable |
| `OUTPUT_PARSE_ERROR` | GENERATION | No by identical retry | Provider/host output could not be parsed |
| `CONTEXT_TOO_LARGE` | GENERATION | No | Context bundle exceeds configured limit |
| `JOB_NOT_CANCELLABLE` | JOB | No | Job passed cancellation point |
| `JOB_ALREADY_TERMINAL` | JOB | No | Job already reached terminal state |
| `COST_LIMIT_EXCEEDED` | POLICY | No | Configured budget limit reached |
| `EXPORT_BLOCKED` | RELEASE | No | Release gate not satisfied |
| `EXPORT_INTEGRITY_FAILED` | EXPORT | No | File/hash/ZIP verification failed |
| `UNSUPPORTED_PROTOCOL_VERSION` | PROTOCOL | No | No compatible negotiated protocol version |
| `INTERNAL_ERROR` | INTERNAL | No automatic retry | Unexpected server error |

## 3. Retry policy

Retry only when `retryable=true`, within configured attempt and cost limits. Use exponential backoff with jitter for provider/network errors. Never retry authorization failures, dependency failures, schema failures, source conflicts, or revision conflicts without changed inputs or state.

## 4. Partial batch semantics

A batch may return `PARTIAL` when some document tasks are completed and others fail or are blocked. Completed document revisions remain persisted. The batch must list each target and exact status. A later resume call targets the same run ID and only eligible unfinished tasks.
