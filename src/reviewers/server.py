"""MCP protocol adapter. Domain logic lives in core.py."""
import json
from mcp.server.fastmcp import FastMCP
from .core import (create_project, list_projects, get_project, register_source, add_requirement,
                   list_requirements, propose_plan, validate_plan, approve_plan,
                   prepare_generation_task, submit_generated_document, get_documents,
                   validate_document, approve_document_revision)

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
def add_requirement_tool(project_id: str, statement: str, category: str = "CONTENT", priority: str = "MUST", origin: str = "USER_EXPLICIT", source_id: str = "") -> dict:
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
def validate_document_plan(plan_json: str) -> dict:
    """Validate document codes, paths, dangling dependencies and dependency cycles."""
    return validate_plan(json.loads(plan_json))

@mcp.tool()
def approve_document_plan_tool(project_id: str, plan_id: str, actor: str) -> dict:
    """Approve an exact plan after validation. Caller identity must be governed by deployment auth."""
    return approve_plan(project_id, plan_id, actor)

@mcp.tool()
def prepare_generation_task_tool(project_id: str, plan_id: str, document_code: str) -> dict:
    """Prepare bounded host-assisted generation context for one approved plan node."""
    return prepare_generation_task(project_id, plan_id, document_code)

@mcp.tool()
def submit_generated_document_tool(project_id: str, generation_task_id: str, title: str, content: str) -> dict:
    """Persist host-generated content as a DRAFT revision; does not approve it."""
    return submit_generated_document(project_id, generation_task_id, title, content)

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

if __name__ == "__main__":
    mcp.run(transport="stdio")
