"""MCP protocol adapter. Domain logic lives in service modules."""
import json
from mcp.server.fastmcp import FastMCP
from .core import (create_project, list_projects, get_project, register_source, list_sources, add_requirement,
                   list_requirements, validate_plan, prepare_generation_task, get_context_bundle,
                   submit_generated_document, get_documents, validate_document, approve_document_revision)
from .plan_engine import propose_plan, submit_document_plan, approve_plan
from .release_engine import create_release_candidate, export_release

mcp = FastMCP("Universal Document Generation MCP")

@mcp.tool()
def create_project_tool(title: str, brief: str, language: str = "en") -> dict:
    """Create a persistent universal document-generation project."""
    return create_project(title, brief, language)

@mcp.tool()
def list_projects_tool() -> list:
    """List projects available to this local server instance."""
    return list_projects()

@mcp.tool()
def get_project_tool(project_id: str) -> dict:
    """Read a project by explicit ID."""
    return get_project(project_id)

@mcp.tool()
def register_source_tool(project_id: str, title: str, content: str, authority: str = "UNVERIFIED_INPUT", locator: str = "") -> dict:
    """Register text source with explicit authority label and SHA-256."""
    return register_source(project_id, title, content, authority, locator)

@mcp.tool()
def list_project_sources(project_id: str) -> list:
    """List source metadata; source content is exposed only through explicit generation context selection."""
    return list_sources(project_id)

@mcp.tool()
def add_requirement_tool(project_id: str, statement: str, category: str = "CONTENT", priority: str = "MUST",
                         origin: str = "USER_EXPLICIT", source_id: str = "") -> dict:
    """Add one atomic requirement. Inferred requirements remain proposed."""
    return add_requirement(project_id, statement, category, priority, origin, source_id or None)

@mcp.tool()
def list_requirements_tool(project_id: str) -> list:
    """List normalized requirements for a project."""
    return list_requirements(project_id)

@mcp.tool()
def propose_document_plan(project_id: str) -> dict:
    """Propose a project-specific starter plan based on explicit requirements; not auto-approved."""
    return propose_plan(project_id)

@mcp.tool()
def submit_document_plan_tool(project_id: str, plan_json: str) -> dict:
    """Submit a host-proposed dynamic document plan as a DRAFT; server normalizes and validates it."""
    return submit_document_plan(project_id, plan_json)

@mcp.tool()
def validate_document_plan(plan_json: str) -> dict:
    """Validate document codes, paths, dangling dependencies and dependency cycles."""
    return validate_plan(json.loads(plan_json))

@mcp.tool()
def approve_document_plan_tool(project_id: str, plan_id: str, actor: str) -> dict:
    """Approve an exact plan only when mandatory requirements are mapped."""
    return approve_plan(project_id, plan_id, actor)

@mcp.tool()
def prepare_generation_task_tool(project_id: str, plan_id: str, document_code: str, source_ids: list[str] = []) -> dict:
    """Prepare immutable host-assisted context for one approved plan node and selected sources."""
    return prepare_generation_task(project_id, plan_id, document_code, source_ids)

@mcp.tool()
def get_context_bundle_tool(project_id: str, context_bundle_id: str) -> dict:
    """Read the exact immutable context bundle prepared for a generation task."""
    return get_context_bundle(project_id, context_bundle_id)

@mcp.tool()
def submit_generated_document_tool(project_id: str, generation_task_id: str, title: str, content: str,
                                   content_format: str = "markdown") -> dict:
    """Persist host-generated content as a DRAFT revision; does not approve it."""
    return submit_generated_document(project_id, generation_task_id, title, content, content_format)

@mcp.tool()
def get_project_documents(project_id: str) -> list:
    """Read current document revisions for a project."""
    return get_documents(project_id)

@mcp.tool()
def validate_document_revision_tool(project_id: str, document_id: str, revision_id: str) -> dict:
    """Run deterministic baseline checks against an exact document revision."""
    return validate_document(project_id, document_id, revision_id)

@mcp.tool()
def approve_document_revision_tool(project_id: str, document_id: str, revision_id: str, actor: str, rationale: str) -> dict:
    """Approve an exact revision only after the latest validation for it is PASS."""
    return approve_document_revision(project_id, document_id, revision_id, actor, rationale)

@mcp.tool()
def create_release_candidate_tool(project_id: str, plan_id: str) -> dict:
    """Freeze exact approved and validated document revisions for an approved plan."""
    return create_release_candidate(project_id, plan_id)

@mcp.tool()
def export_release_tool(project_id: str, release_id: str) -> dict:
    """Build an immutable ZIP for a READY release and verify archive integrity."""
    return export_release(project_id, release_id)

if __name__ == "__main__":
    mcp.run(transport="stdio")
