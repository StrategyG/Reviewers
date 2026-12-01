"""Domain enums (spec section 5).

State values are used verbatim from the spec and must never be collapsed
into a single generic success flag.
"""

import enum


class Role(str, enum.Enum):
    OWNER = "OWNER"
    ADMIN = "ADMIN"
    EDITOR = "EDITOR"
    REVIEWER = "REVIEWER"
    VIEWER = "VIEWER"
    EXPORTER = "EXPORTER"


class ProjectState(str, enum.Enum):
    SETUP = "SETUP"
    SOURCE_REVIEW = "SOURCE_REVIEW"
    PLAN_DRAFT = "PLAN_DRAFT"
    PLAN_APPROVED = "PLAN_APPROVED"
    GENERATING = "GENERATING"
    VALIDATING = "VALIDATING"
    REVISION = "REVISION"
    IN_REVIEW = "IN_REVIEW"
    RELEASE_CANDIDATE = "RELEASE_CANDIDATE"
    EXPORTED = "EXPORTED"
    ARCHIVED = "ARCHIVED"
    BLOCKED = "BLOCKED"


class BriefStatus(str, enum.Enum):
    DRAFT = "DRAFT"
    COMPLETE = "COMPLETE"


class PlanStatus(str, enum.Enum):
    DRAFT = "DRAFT"
    APPROVED = "APPROVED"
    SUPERSEDED = "SUPERSEDED"


class DocumentStatus(str, enum.Enum):
    """Document states (spec section 5). A generated document starts
    DRAFT; APPROVED is set only by a human review action (Fase 4)."""

    DRAFT = "DRAFT"
    IN_REVIEW = "IN_REVIEW"
    REVISION_REQUIRED = "REVISION_REQUIRED"
    APPROVED = "APPROVED"
    READY_FOR_EXPORT = "READY_FOR_EXPORT"
    EXPORTED = "EXPORTED"
    SUPERSEDED = "SUPERSEDED"
    BLOCKED = "BLOCKED"
    NOT_VERIFIED = "NOT_VERIFIED"


class GenerationMode(str, enum.Enum):
    CREATE = "CREATE"
    REVISE = "REVISE"
    EXPAND = "EXPAND"
    SUMMARIZE = "SUMMARIZE"
    TRANSFORM = "TRANSFORM"
    RECONCILE = "RECONCILE"
    REGENERATE_SECTION = "REGENERATE_SECTION"


class GenerationJobStatus(str, enum.Enum):
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    RETRY_QUEUED = "RETRY_QUEUED"
    # Extra state (decision D18): spec section 5 lists six job states,
    # but section 7 requires pause/resume for batch jobs; PAUSED is the
    # checkpointed state a batch job enters when paused (or when a
    # caller-supplied stop_after limit is reached) and from which it
    # can be resumed without repeating completed documents.
    PAUSED = "PAUSED"


class GenerationJobKind(str, enum.Enum):
    SINGLE = "SINGLE"
    BATCH = "BATCH"


class JobPriority(str, enum.Enum):
    """Queue priority tier (R1.2).

    Moved here from ``app.services.priority_queue`` during the R1.2
    wiring (PR #21) so both the queue and the services that choose a
    tier can share one enum without an import cycle. Order is
    highest-first: PLAN_GENERATION > BATCH > EXPORT.

    Wiring decision (user, 1 Des 2026): PRIORITY PER PROJECT — the
    tier applies WITHIN each project's queues; the worker still
    round-robins across projects (R1.1 fairness). The branch built
    GLOBAL tier queues; those would let one busy project monopolize
    the worker.
    """

    PLAN_GENERATION = "plan_generation"
    BATCH = "batch"
    EXPORT = "export"


class TemplateLifecycleState(str, enum.Enum):
    """Lifecycle state of one template revision (R5.4).

    The state lives in the database (``template_lifecycle`` rows), NOT
    in memory: the MCP server is spawned fresh per stdio call, so an
    in-memory registry would forget every transition. A revision with
    no row is ACTIVE. ``deprecate`` requires ACTIVE and a replacement
    version + migration guide; ``retire`` requires DEPRECATED.
    """

    ACTIVE = "ACTIVE"
    DEPRECATED = "DEPRECATED"
    RETIRED = "RETIRED"


class RevisionTaskStatus(str, enum.Enum):
    """Lifecycle of a revision task (R2.5).

    OPEN: the node still needs a human revision (fix the brief,
    template, source, or instruction, then re-run the node).
    RESOLVED: the node generated successfully in a later run
    (``resolution="auto_resolved_on_success"``), or a human resolved
    the task explicitly (``resolution="manual"``). A resolved task is
    never reopened: a later failure of the same node creates a NEW
    task (the partial unique index only guards the OPEN one).
    """

    OPEN = "OPEN"
    RESOLVED = "RESOLVED"


class DeadLetterState(str, enum.Enum):
    """State of a dead-lettered job row (worker redelivery).

    DEAD: the job exhausted all worker delivery attempts; it is never
    retried automatically. REQUEUED: a human requeued the job manually
    from the dead-letter queue; the row is kept as the audit trail of
    the dead-letter episode.
    """

    DEAD = "DEAD"
    REQUEUED = "REQUEUED"


class TemplateScope(str, enum.Enum):
    GLOBAL = "GLOBAL"
    WORKSPACE = "WORKSPACE"
    PROJECT = "PROJECT"


class GenerationEngine(str, enum.Enum):
    """Which engine produced a revision. TEMPLATE = the deterministic
    local draft generator (not AI, not a mock provider); PROVIDER = a
    configured AI provider adapter."""

    TEMPLATE = "TEMPLATE"
    PROVIDER = "PROVIDER"


class DependencyDirection(str, enum.Enum):
    """Direction of a dependency edge, read from the source node.

    DEPENDS_ON: source node needs the target node to exist/be done first.
    REQUIRED_BY: source node is needed by the target node (reverse view
    of the same edge, stored explicitly when the author states it so).
    """

    DEPENDS_ON = "DEPENDS_ON"
    REQUIRED_BY = "REQUIRED_BY"


class DependencyType(str, enum.Enum):
    REQUIRES = "REQUIRES"  # target must exist / be complete before source
    DERIVES_FROM = "DERIVES_FROM"  # source reuses canonical facts from target
    REFERENCES = "REFERENCES"  # source cites target, no ordering force
    INFORMS = "INFORMS"  # target informs source content, soft ordering
    ITERATIVE = "ITERATIVE"  # explicitly declared two-way iteration loop


class DependencyStatus(str, enum.Enum):
    ACTIVE = "ACTIVE"
    SATISFIED = "SATISFIED"
    WAIVED = "WAIVED"
    BLOCKED = "BLOCKED"


class DocumentNodeType(str, enum.Enum):
    OVERVIEW = "OVERVIEW"
    GUIDE = "GUIDE"
    SPECIFICATION = "SPECIFICATION"
    REPORT = "REPORT"
    POLICY = "POLICY"
    REFERENCE = "REFERENCE"
    INDEX = "INDEX"
    OTHER = "OTHER"


class SourceAuthority(str, enum.Enum):
    PRIMARY = "PRIMARY"
    REFERENCE = "REFERENCE"
    EXAMPLE_ONLY = "EXAMPLE_ONLY"
    CONSTRAINT = "CONSTRAINT"
    UNTRUSTED = "UNTRUSTED"


class ExtractionStatus(str, enum.Enum):
    PENDING = "PENDING"
    EXTRACTED = "EXTRACTED"
    UNSUPPORTED = "UNSUPPORTED"
    FAILED = "FAILED"


class AuditEventType(str, enum.Enum):
    USER_REGISTERED = "user.registered"
    USER_LOGIN = "user.login"
    PROJECT_CREATED = "project.created"
    PROJECT_UPDATED = "project.updated"
    PROJECT_ARCHIVED = "project.archived"
    PROJECT_RESTORED = "project.restored"
    PROJECT_MEMBER_ADDED = "project.member.added"
    PROJECT_MEMBER_REMOVED = "project.member.removed"
    PROJECT_MEMBER_ROLE_CHANGED = "project.member.role_changed"
    BRIEF_REVISION_CREATED = "brief.revision.created"
    SOURCE_ADDED = "source.added"
    SOURCE_REMOVED = "source.removed"
    SOURCE_UPDATED = "source.updated"
    PLAN_PROPOSED = "plan.proposed"
    PLAN_UPDATED = "plan.updated"
    PLAN_NODE_CHANGED = "plan.node.changed"
    PLAN_DEPENDENCY_CHANGED = "plan.dependency.changed"
    PLAN_VALIDATED = "plan.validated"
    PLAN_APPROVED = "plan.approved"
    PLAN_REVISED = "plan.revised"
    BRIEF_COMPLETED = "brief.completed"
    TEMPLATE_CREATED = "template.created"
    TEMPLATE_REVISION_CREATED = "template.revision.created"
    TEMPLATE_DEPRECATED = "template.deprecated"
    TEMPLATE_RETIRED = "template.retired"
    SCHEMA_CREATED = "schema.created"
    SCHEMA_REVISION_CREATED = "schema.revision.created"
    DOCUMENT_CREATED = "document.created"
    DOCUMENT_REVISION_CREATED = "document.revision.created"
    GENERATION_STARTED = "generation.started"
    GENERATION_SUCCEEDED = "generation.succeeded"
    GENERATION_FAILED = "generation.failed"
    GENERATION_CANCELLED = "generation.cancelled"
    JOB_PAUSED = "job.paused"
    JOB_RESUMED = "job.resumed"
    JOB_CANCELLED = "job.cancelled"
    # Worker redelivery: a job that failed with an unexpected worker-side
    # exception and was scheduled for another attempt, and a job that
    # exhausted its delivery attempts and entered the dead-letter queue.
    JOB_RETRIED = "job.retried"
    JOB_DEAD_LETTERED = "job.dead_lettered"
    # P4: a caller past a rate limit or token budget — the call was
    # refused before any provider spend, and the refusal is audited.
    RATE_LIMITED = "rate_limited"
    # M4: a self-validation loop finished (converged) or gave up and
    # escalated to a human with the exact failing findings.
    SELF_VALIDATION_CONVERGED = "self_validation.converged"
    SELF_VALIDATION_ESCALATED = "self_validation.escalated"
    # M5: plan-glossary maintenance — the shared term list changed.
    GLOSSARY_TERM_ADDED = "glossary.term.added"
    GLOSSARY_TERM_UPDATED = "glossary.term.updated"
    GLOSSARY_TERM_REMOVED = "glossary.term.removed"
    # Fase 4 (spec sections 9, 10): validation / review / approval /
    # waiver / release-gate events.
    VALIDATION_COMPLETED = "validation.completed"
    REVIEW_SUBMITTED = "review.submitted"
    REVIEW_DECISION = "review.decision"
    APPROVAL_GRANTED = "approval.granted"
    WAIVER_CREATED = "waiver.created"
    DOCUMENT_READY_FOR_EXPORT = "document.ready_for_export"
    # Fase 5 (spec sections 10, 11, 14): export lifecycle events.
    EXPORT_CREATED = "export.created"
    EXPORT_DOWNLOADED = "export.downloaded"
    EXPORT_DELETED = "export.deleted"
    # Google Drive export sync: a package ZIP was uploaded to Drive,
    # or the upload was attempted and failed (the local export is
    # unaffected — the ZIP on disk stays the source of truth).
    EXPORT_DRIVE_UPLOADED = "export.drive.uploaded"
    EXPORT_DRIVE_UPLOAD_FAILED = "export.drive.upload_failed"
    # R2.5: a batch node that failed terminally becomes a revision
    # task; resolving it is a human decision (manual) or follows a
    # later successful run of the same node (automatic).
    REVISION_TASK_CREATED = "revision_task.created"
    REVISION_TASK_RESOLVED = "revision_task.resolved"
    # R2.6 (prompt engine): a prompt was rendered deterministically
    # (exact text + variant recorded); a QC verdict was submitted on
    # a generated revision; the QC loop exhausted its retakes and
    # escalated to a human instead of silently revising again.
    PROMPT_RENDERED = "prompt.rendered"
    PROMPT_QC_SUBMITTED = "prompt.qc.submitted"
    PROMPT_QC_ESCALATED = "prompt.qc.escalated"
    # P6: agent-token lifecycle — a scoped MCP credential was
    # created, revoked, or rotated (rotation audits ROTATED on the
    # old token and CREATED on the new one).
    AGENT_TOKEN_CREATED = "agent_token.created"
    AGENT_TOKEN_REVOKED = "agent_token.revoked"
    AGENT_TOKEN_ROTATED = "agent_token.rotated"


class ValidationStatus(str, enum.Enum):
    """Finding / run status (spec section 5, 9)."""

    PASS = "PASS"
    FAIL = "FAIL"
    BLOCKED = "BLOCKED"
    NOT_VERIFIED = "NOT_VERIFIED"


class ValidationSeverity(str, enum.Enum):
    CRITICAL = "CRITICAL"
    MAJOR = "MAJOR"
    MODERATE = "MODERATE"
    MINOR = "MINOR"
    INFO = "INFO"


class ReviewStatus(str, enum.Enum):
    PENDING = "PENDING"
    DECIDED = "DECIDED"


class ReviewDecision(str, enum.Enum):
    APPROVE = "APPROVE"
    REQUEST_CHANGES = "REQUEST_CHANGES"
    COMMENT = "COMMENT"


class WaiverScopeType(str, enum.Enum):
    FINDING = "FINDING"
    RULE = "RULE"
    DOCUMENT = "DOCUMENT"


# Roles allowed to write project content (briefs, sources) in Fase 1.
WRITE_ROLES = frozenset({Role.OWNER, Role.ADMIN, Role.EDITOR})
# Roles allowed to approve a document plan (spec section 1 + 6).
# REVIEWER may approve only with an explicit assignment, which does not
# exist yet — so approval is OWNER/ADMIN only in Fase 2 (see D13).
APPROVE_PLAN_ROLES = frozenset({Role.OWNER, Role.ADMIN})
# Roles allowed to manage project membership.
MEMBER_MANAGE_ROLES = frozenset({Role.OWNER, Role.ADMIN})
# Every project member may read.
READ_ROLES = frozenset({Role.OWNER, Role.ADMIN, Role.EDITOR, Role.REVIEWER, Role.VIEWER, Role.EXPORTER})
# Roles allowed to create/delete an export (spec section 1 + 11; D27):
# EXPORTER when the project policy permits it, plus OWNER/ADMIN.
# The project policy in this version is: EXPORTER members may export;
# VIEWER/EDITOR/REVIEWER may not (403).
EXPORT_ROLES = frozenset({Role.OWNER, Role.ADMIN, Role.EXPORTER})
# Roles allowed to submit a document for review (spec 10, 13).
# The decision itself is restricted further: only the assigned
# reviewer or OWNER/ADMIN may decide (see review_service, D24).
REVIEW_SUBMIT_ROLES = frozenset({Role.OWNER, Role.ADMIN, Role.EDITOR})
# Roles allowed to create a waiver (spec 9, 10).
WAIVER_CREATE_ROLES = frozenset({Role.OWNER, Role.ADMIN})
# Roles that may be assigned as a reviewer on a review.
REVIEWER_ASSIGNABLE_ROLES = frozenset({Role.REVIEWER, Role.OWNER, Role.ADMIN})
