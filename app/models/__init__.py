"""ORM model registry.

Importing this package registers every model with ``Base.metadata``
(Alembic autogenerate + test ``create_all`` depend on it).
"""

from app.models.audit import AuditEvent  # noqa: F401
from app.models.agent_token import AgentToken  # noqa: F401
from app.models.brief import Brief, BriefRevision  # noqa: F401
from app.models.dead_letter import DeadLetterJob  # noqa: F401
from app.models.document import Document, DocumentRevision  # noqa: F401
from app.models.export import ExportPackage  # noqa: F401
from app.models.glossary import GlossaryTerm, normalize_term  # noqa: F401
from app.models.job import GenerationJob  # noqa: F401
from app.models.plan import Dependency, DocumentNode, DocumentPlan, PlanChangeLog  # noqa: F401
from app.models.plan_validation import PlanValidationFinding, PlanValidationRun  # noqa: F401
from app.models.project import Project, ProjectMember  # noqa: F401
from app.models.prompt_variant import PromptVariant  # noqa: F401
from app.models.provider_usage import ProviderUsage  # noqa: F401
from app.models.revision_task import RevisionTask  # noqa: F401
from app.models.review import Approval, Review, Waiver  # noqa: F401
from app.models.source import Source, SourceChunk  # noqa: F401
from app.models.template import SchemaDefinition, SchemaRevision, Template, TemplateLifecycle, TemplateRevision  # noqa: F401
from app.models.user import User  # noqa: F401
from app.models.validation import ValidationFinding, ValidationRun  # noqa: F401
from app.models.workspace import Workspace  # noqa: F401

__all__ = [
    "Approval",
    "AuditEvent",
    "Brief",
    "BriefRevision",
    "DeadLetterJob",
    "Dependency",
    "Document",
    "DocumentNode",
    "DocumentPlan",
    "DocumentRevision",
    "ExportPackage",
    "GenerationJob",
    "GlossaryTerm",
    "PlanChangeLog",
    "PlanValidationFinding",
    "PlanValidationRun",
    "Project",
    "ProjectMember",
    "PromptVariant",
    "ProviderUsage",
    "RevisionTask",
    "Review",
    "SchemaDefinition",
    "SchemaRevision",
    "Source",
    "SourceChunk",
    "Template",
    "TemplateLifecycle",
    "TemplateRevision",
    "User",
    "ValidationFinding",
    "ValidationRun",
    "Waiver",
    "Workspace",
]
