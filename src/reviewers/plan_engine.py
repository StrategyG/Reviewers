"""Host-assisted dynamic document-plan intake and coverage gates."""
from __future__ import annotations
import json
from .db import connect
from . import core

def _normalise_nodes(raw_nodes: list) -> list[dict]:
    normalized=[]
    for index,item in enumerate(raw_nodes):
        if not isinstance(item,dict):
            raise ValueError(f"document node {index} must be an object")
        code=item.get("code") or item.get("document_code")
        fmt={"markdown":"md","text":"txt"}.get(item.get("format","md"),item.get("format","md"))
        deps=item.get("dependencies",[])
        if deps and isinstance(deps[0],dict):
            deps=[d.get("target_document_code") for d in deps]
        sections=item.get("required_sections")
        if sections is None:
            sections=[s.get("heading") for s in item.get("sections",[]) if isinstance(s,dict) and s.get("required")]
        acceptance=item.get("acceptance",item.get("acceptance_criteria",[]))
        requirement_ids=item.get("requirement_ids",[])
        if not isinstance(acceptance,list) or not acceptance or any(not isinstance(v,str) or not v.strip() for v in acceptance):
            raise ValueError(f"{code or index}: at least one acceptance criterion is required")
        if not isinstance(sections,list) or any(not isinstance(v,str) for v in sections):
            raise ValueError(f"{code or index}: required_sections must be a string array")
        if not isinstance(requirement_ids,list) or any(not isinstance(v,str) for v in requirement_ids):
            raise ValueError(f"{code or index}: requirement_ids must be a string array")
        normalized.append({"code":code,"title":item.get("title",""),"purpose":item.get("purpose",""),
            "format":fmt,"path":item.get("path",""),"dependencies":deps or [],
            "required_sections":sections or [],"acceptance":acceptance,"requirement_ids":requirement_ids})
    return normalized

def submit_document_plan(project_id: str, plan_json: str) -> dict:
    """Persist a host-proposed dynamic document plan as DRAFT after normalization and validation."""
    try:
        raw=json.loads(plan_json)
    except json.JSONDecodeError as exc:
        raise ValueError(f"invalid plan JSON: {exc.msg}") from exc
    nodes_raw=raw.get("nodes",raw.get("document_nodes",[])) if isinstance(raw,dict) else None
    if not isinstance(nodes_raw,list) or not nodes_raw:
        raise ValueError("plan JSON must contain a non-empty nodes/document_nodes array")
    nodes=_normalise_nodes(nodes_raw)
    validation=core.validate_plan(nodes)
    if validation["status"]!="PASS":
        return {"status":"FAIL","validation":validation,"plan_saved":False}
    with connect() as conn:
        if not conn.execute("SELECT 1 FROM projects WHERE id=?",(project_id,)).fetchone():
            raise ValueError("project not found")
        requirements=[dict(r) for r in conn.execute("SELECT id,priority FROM requirements WHERE project_id=?",(project_id,))]
        known={r["id"] for r in requirements}
        mapped={rid for n in nodes for rid in n["requirement_ids"]}
        unknown=sorted(mapped-known)
        if unknown:
            return {"status":"FAIL","validation":{"status":"FAIL","errors":[f"unknown requirement IDs: {unknown}"]},"plan_saved":False}
        unmapped_must=sorted(r["id"] for r in requirements if r["priority"]=="MUST" and r["id"] not in mapped)
        latest=conn.execute("SELECT COALESCE(MAX(version),0) AS v FROM plans WHERE project_id=?",(project_id,)).fetchone()["v"]
        plan_id=core._id("plan")
        plan={"project_id":project_id,"version":latest+1,"nodes":nodes,"source":"HOST_ASSISTED_PLAN_PROPOSAL",
              "unmapped_must_requirements":unmapped_must,
              "requirement_coverage":[{"requirement_id":r["id"],"mapped":r["id"] in mapped,"priority":r["priority"]} for r in requirements],
              "validation":validation,"status":"DRAFT"}
        conn.execute("INSERT INTO plans(id,project_id,version,status,plan_json) VALUES(?,?,?,?,?)",
                     (plan_id,project_id,latest+1,"DRAFT",json.dumps(plan,ensure_ascii=False)))
        core._audit(conn,project_id,"HOST_DOCUMENT_PLAN_SUBMITTED",{"plan_id":plan_id,"unmapped_must_requirements":unmapped_must})
    return {"plan_id":plan_id,**plan,"plan_saved":True,"approval_eligible":not unmapped_must,
            "coverage_status":"PASS" if not unmapped_must else "BLOCKED"}

def propose_plan(project_id: str) -> dict:
    """Create deterministic starter plan and enrich it with explicit requirement coverage."""
    proposal=core.propose_plan(project_id)
    with connect() as conn:
        reqs=[dict(r) for r in conn.execute("SELECT id,priority FROM requirements WHERE project_id=?",(project_id,))]
        row=conn.execute("SELECT plan_json FROM plans WHERE id=?",(proposal["plan_id"],)).fetchone()
        plan=json.loads(row["plan_json"])
        codes={n["code"]:n for n in plan["nodes"]}
        register=codes.get("REQUIREMENTS_REGISTER")
        validation=codes.get("VALIDATION_PLAN")
        for req in reqs:
            if register:
                register.setdefault("requirement_ids",[]).append(req["id"])
            elif validation:
                validation.setdefault("requirement_ids",[]).append(req["id"])
        plan["unmapped_must_requirements"]=[]
        plan["requirement_coverage"]=[{"requirement_id":r["id"],"mapped":True,"priority":r["priority"]} for r in reqs]
        conn.execute("UPDATE plans SET plan_json=? WHERE id=?",(json.dumps(plan,ensure_ascii=False),proposal["plan_id"]))
    proposal.update(plan)
    proposal["approval_eligible"]=True
    return proposal

def approve_plan(project_id: str, plan_id: str, actor: str) -> dict:
    with connect() as conn:
        row=conn.execute("SELECT plan_json FROM plans WHERE id=? AND project_id=?",(plan_id,project_id)).fetchone()
        if not row:
            raise ValueError("plan not found")
        plan=json.loads(row["plan_json"])
        if plan.get("unmapped_must_requirements"):
            raise ValueError("plan does not map all MUST requirements")
        for item in plan.get("requirement_coverage",[]):
            if item.get("priority")=="MUST" and not item.get("mapped"):
                raise ValueError("plan does not map all MUST requirements")
    return core.approve_plan(project_id,plan_id,actor)


def get_document_plan(project_id: str, plan_id: str) -> dict:
    """Read one exact persisted plan version for an MCP resource."""
    with connect() as conn:
        row = conn.execute(
            "SELECT id, project_id, version, status, plan_json, created_at FROM plans WHERE id=? AND project_id=?",
            (plan_id, project_id),
        ).fetchone()
    if not row:
        raise ValueError("plan not found")
    result = dict(row)
    result["plan"] = json.loads(result.pop("plan_json"))
    return result
