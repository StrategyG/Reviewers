from mcp.server.fastmcp import FastMCP
from .core import create_project,list_projects,propose_plan,save_document,get_documents,validate_plan

mcp=FastMCP("Universal Document Generation MCP")
@mcp.tool()
def create_project_tool(title:str, brief:str)->dict: """Create a persisted project from title and brief."""; return create_project(title,brief)
@mcp.tool()
def list_projects_tool()->list: """List projects in the local database."""; return list_projects()
@mcp.tool()
def propose_document_plan(project_id:str)->dict: """Propose a domain-neutral starter plan. It is not auto-approved."""; return propose_plan(project_id)
@mcp.tool()
def validate_document_plan(plan_json:str)->dict: """Validate plan JSON for unique codes, dangling dependencies and cycles."""; import json; return validate_plan(json.loads(plan_json))
@mcp.tool()
def save_document_tool(project_id:str,code:str,title:str,body:str)->dict: """Persist an initial document draft. Drafts are not approved."""; return save_document(project_id,code,title,body)
@mcp.tool()
def get_project_documents(project_id:str)->list: """Read project document drafts."""; return get_documents(project_id)
if __name__=="__main__": mcp.run()
