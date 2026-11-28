import uuid, json
from .db import connect

def create_project(title, brief):
    if not title.strip() or not brief.strip(): raise ValueError("title and brief are required")
    pid=str(uuid.uuid4())
    with connect() as c:
        c.execute("INSERT INTO projects(id,title,brief) VALUES(?,?,?)",(pid,title.strip(),brief.strip()))
        c.execute("INSERT INTO audit(project_id,action,detail) VALUES(?,?,?)",(pid,"create_project",title))
    return {"project_id":pid,"status":"SUCCEEDED"}

def list_projects():
    with connect() as c: return [dict(r) for r in c.execute("SELECT id,title,brief,created_at FROM projects ORDER BY created_at DESC")]

def propose_plan(project_id):
    with connect() as c:
        p=c.execute("SELECT * FROM projects WHERE id=?",(project_id,)).fetchone()
    if not p: raise ValueError("project not found")
    brief=p["brief"]
    plan=[{"code":"DOC-01","title":"Project Brief & Objectives","purpose":"Capture scope, goals and constraints","format":"markdown","dependencies":[],"acceptance":["Objectives and constraints are explicit"]},{"code":"DOC-02","title":"Execution Plan","purpose":"Translate brief into ordered execution and risks","format":"markdown","dependencies":["DOC-01"],"acceptance":["Tasks ordered","Risks and acceptance criteria defined"]},{"code":"DOC-03","title":"Verification Plan","purpose":"Define evidence and validation gates","format":"markdown","dependencies":["DOC-01","DOC-02"],"acceptance":["Tests and PASS/BLOCKED criteria defined"]}]
    return {"project_id":project_id,"plan":plan,"status":"PROPOSED","note":"Generic starter plan; owner review required."}

def save_document(project_id, code, title, body):
    if not all(x.strip() for x in [code,title,body]): raise ValueError("code, title, body required")
    did=str(uuid.uuid4())
    with connect() as c:
        if not c.execute("SELECT 1 FROM projects WHERE id=?",(project_id,)).fetchone(): raise ValueError("project not found")
        c.execute("INSERT INTO docs(id,project_id,code,title,body) VALUES(?,?,?,?,?)",(did,project_id,code,title,body))
        c.execute("INSERT INTO audit(project_id,action,detail) VALUES(?,?,?)",(project_id,"save_document",json.dumps({"code":code,"id":did})))
    return {"document_id":did,"revision":1,"status":"SUCCEEDED"}

def get_documents(project_id):
    with connect() as c: return [dict(r) for r in c.execute("SELECT id,code,title,body,revision,created_at FROM docs WHERE project_id=? ORDER BY code",(project_id,))]

def validate_plan(plan):
    nodes=plan.get("plan",plan); codes=[n.get("code") for n in nodes]
    errors=[]
    if len(codes)!=len(set(codes)): errors.append("duplicate document codes")
    if any(not c for c in codes): errors.append("missing document code")
    known=set(codes)
    for n in nodes:
        for d in n.get("dependencies",[]):
            if d not in known: errors.append(f"{n.get('code')}: dangling dependency {d}")
    graph={n.get("code"):n.get("dependencies",[]) for n in nodes}
    visiting=set(); visited=set()
    def dfs(x):
        if x in visiting:return True
        if x in visited:return False
        visiting.add(x)
        for y in graph.get(x,[]):
            if y in graph and dfs(y):return True
        visiting.remove(x);visited.add(x);return False
    if any(dfs(x) for x in graph if x not in visited): errors.append("dependency cycle")
    return {"status":"PASS" if not errors else "FAIL","errors":errors,"node_count":len(nodes)}
