"""Release composition and verified ZIP packaging."""
from __future__ import annotations
import csv, datetime, hashlib, io, json, os, re, zipfile
from pathlib import Path
from .db import connect
from . import core

EXPORT_DIR = Path(os.environ.get("REVIEWERS_EXPORT_DIR", "exports"))

def _id(prefix: str) -> str:
    return core._id(prefix)

def _audit(conn, project_id: str, action: str, detail: dict) -> None:
    core._audit(conn, project_id, action, detail)

def _safe_relative_path(value: str) -> str:
    path = value.replace("\\", "/")
    parts = path.split("/")
    if not path or path.startswith("/") or re.match(r"^[A-Za-z]:", path) or any(p in {"", ".", ".."} for p in parts) or "\x00" in path:
        raise ValueError(f"unsafe export path: {value}")
    return path

def create_release_candidate(project_id: str, plan_id: str) -> dict:
    """Freeze exact approved, validated revisions required by an approved plan."""
    findings = []
    with connect() as conn:
        plan_row = conn.execute("SELECT * FROM plans WHERE id=? AND project_id=?", (plan_id, project_id)).fetchone()
        if not plan_row:
            raise ValueError("plan not found")
        if plan_row["status"] != "APPROVED":
            raise ValueError("document plan must be approved before release")
        plan = json.loads(plan_row["plan_json"])
        unmapped = plan.get("unmapped_must_requirements", [])
        if unmapped:
            findings.append({"code": "UNMAPPED_MUST_REQUIREMENTS", "status": "BLOCKED", "items": unmapped})
        selected, paths = [], set()
        for node in plan.get("nodes", []):
            if node.get("classification", "REQUIRED") in {"OPTIONAL", "INFERRED_OPTIONAL"}:
                continue
            code = node["code"]
            try:
                path = _safe_relative_path(node["path"])
            except ValueError:
                findings.append({"code": "UNSAFE_OUTPUT_PATH", "document_code": code, "status": "BLOCKED"})
                continue
            if path.casefold() in paths:
                findings.append({"code": "DUPLICATE_OUTPUT_PATH", "document_code": code, "path": path, "status": "BLOCKED"})
                continue
            paths.add(path.casefold())
            doc = conn.execute("SELECT id,current_revision_id FROM documents WHERE project_id=? AND code=?", (project_id, code)).fetchone()
            if not doc or not doc["current_revision_id"]:
                findings.append({"code": "REQUIRED_DOCUMENT_MISSING", "document_code": code, "status": "BLOCKED"})
                continue
            rev = conn.execute("SELECT id,status,content_format,content_sha256 FROM revisions WHERE id=? AND document_id=?", (doc["current_revision_id"], doc["id"])).fetchone()
            if not rev or rev["status"] != "APPROVED":
                findings.append({"code": "REVISION_NOT_APPROVED", "document_code": code, "status": "BLOCKED"})
                continue
            validation = conn.execute("SELECT status FROM validations WHERE project_id=? AND document_id=? AND revision_id=? ORDER BY rowid DESC LIMIT 1", (project_id, doc["id"], rev["id"])).fetchone()
            if not validation or validation["status"] != "PASS":
                findings.append({"code": "REVISION_NOT_VALIDATED", "document_code": code, "status": "BLOCKED"})
                continue
            selected.append({"document_id": doc["id"], "revision_id": rev["id"], "document_code": code,
                             "path": path, "format": node.get("format", "md"), "content_sha256": rev["content_sha256"]})
        if findings:
            return {"status": "BLOCKED", "findings": findings, "release_created": False}
        if not selected:
            return {"status": "BLOCKED", "findings": [{"code": "EMPTY_RELEASE", "status": "BLOCKED"}], "release_created": False}
        release_id = _id("rel")
        manifest = {"release_id": release_id, "project_id": project_id, "plan_id": plan_id,
                    "items": selected, "status": "READY",
                    "created_at": datetime.datetime.now(datetime.timezone.utc).isoformat()}
        conn.execute("INSERT INTO releases(id,project_id,plan_id,status,manifest_json) VALUES(?,?,?,?,?)",
                     (release_id, project_id, plan_id, "READY", json.dumps(manifest, ensure_ascii=False)))
        for item in selected:
            conn.execute("INSERT INTO release_items(id,release_id,document_id,revision_id,document_code,path,format) VALUES(?,?,?,?,?,?,?)",
                         (_id("rli"), release_id, item["document_id"], item["revision_id"], item["document_code"], item["path"], item["format"]))
        _audit(conn, project_id, "RELEASE_CANDIDATE_CREATED", {"release_id": release_id, "item_count": len(selected)})
    return {"release_id": release_id, "status": "READY", "item_count": len(selected), "items": selected}

def export_release(project_id: str, release_id: str) -> dict:
    """Render an immutable release ZIP, then verify paths, file hashes and archive integrity."""
    with connect() as conn:
        release = conn.execute("SELECT * FROM releases WHERE id=? AND project_id=?", (release_id, project_id)).fetchone()
        if not release:
            raise ValueError("release not found")
        if release["status"] != "READY":
            raise ValueError("release is not ready for export")
        project = conn.execute("SELECT title,language FROM projects WHERE id=?", (project_id,)).fetchone()
        plan_row = conn.execute("SELECT plan_json FROM plans WHERE id=?", (release["plan_id"],)).fetchone()
        plan = json.loads(plan_row["plan_json"])
        rows = conn.execute("SELECT ri.document_code,ri.path,ri.format,d.title,r.id AS revision_id,r.revision,r.body,r.content_format,r.content_sha256 FROM release_items ri JOIN documents d ON d.id=ri.document_id JOIN revisions r ON r.id=ri.revision_id WHERE ri.release_id=? ORDER BY ri.document_code", (release_id,)).fetchall()
        sources = conn.execute("SELECT id,title,authority,locator,sha256 FROM sources WHERE project_id=? ORDER BY id", (project_id,)).fetchall()
    if not rows:
        raise ValueError("release contains no documents")
    files: dict[str, bytes] = {}
    index_lines = ["# Document Index", "", "| Code | Title | Path | Revision | Format |", "|---|---|---|---:|---|"]
    manifest_items = []
    for row in rows:
        path = _safe_relative_path(row["path"])
        body = row["body"]
        if row["content_format"] == "markdown" or row["format"] == "md":
            front = ("---\n" f"project_id: {project_id}\n" f"document_id: {row['document_code']}\n"
                     f"revision_id: {row['revision_id']}\n" f"title: {row['title']}\n"
                     f"version: {row['revision']}\nstatus: APPROVED\n" f"language: {project['language']}\n---\n\n")
            body = front + body
        data = body.encode("utf-8")
        if path in files:
            raise ValueError(f"duplicate export path: {path}")
        files[path] = data
        manifest_items.append({"document_code": row["document_code"], "revision_id": row["revision_id"],
                               "path": path, "format": row["format"], "size_bytes": len(data),
                               "source_content_sha256": row["content_sha256"],
                               "exported_file_sha256": hashlib.sha256(data).hexdigest()})
        index_lines.append(f"| {row['document_code']} | {row['title']} | {path} | {row['revision']} | {row['format']} |")
    if "00_PACKAGE_CONTROL/DOCUMENT_INDEX.md" in files:
        raise ValueError("document path collides with reserved package-control path")
    files["00_PACKAGE_CONTROL/DOCUMENT_INDEX.md"] = ("\n".join(index_lines) + "\n").encode("utf-8")
    files["00_PACKAGE_CONTROL/PACKAGE_README.md"] = (f"# {project['title']}\n\nRelease: {release_id}\nProject: {project_id}\n\nThis archive contains exact approved document revisions.\n").encode("utf-8")
    source_csv = io.StringIO(newline="")
    writer = csv.writer(source_csv)
    writer.writerow(["source_id", "title", "authority", "locator", "sha256"])
    for src in sources:
        writer.writerow([src["id"], src["title"], src["authority"], src["locator"] or "", src["sha256"]])
    files["00_PACKAGE_CONTROL/SOURCE_REGISTER.csv"] = source_csv.getvalue().encode("utf-8")
    dep_csv = io.StringIO(newline="")
    writer = csv.writer(dep_csv)
    writer.writerow(["upstream_document", "downstream_document", "dependency_type"])
    for node in plan.get("nodes", []):
        for dep in node.get("dependencies", []):
            writer.writerow([dep, node["code"], "REQUIRES"])
    files["00_PACKAGE_CONTROL/DEPENDENCY_REGISTER.csv"] = dep_csv.getvalue().encode("utf-8")
    manifest = {"package_id": _id("pkg"), "project_id": project_id, "release_id": release_id,
                "plan_id": release["plan_id"], "created_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                "documents": manifest_items, "validation_scope": "exact approved revisions included in release"}
    files["00_PACKAGE_CONTROL/PACKAGE_MANIFEST.json"] = json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8")
    sums = [f"{hashlib.sha256(data).hexdigest()}  {path}" for path, data in sorted(files.items())]
    files["00_PACKAGE_CONTROL/SHA256SUMS.txt"] = ("\n".join(sums) + "\n").encode("utf-8")
    EXPORT_DIR.mkdir(parents=True, exist_ok=True)
    safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", project["title"]).strip("._-") or "project"
    target = EXPORT_DIR / f"{safe_name}_{release_id}.zip"
    temp = target.with_suffix(".zip.tmp")
    try:
        with zipfile.ZipFile(temp, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for path, data in sorted(files.items()):
                archive.writestr(path, data)
        with zipfile.ZipFile(temp, "r") as archive:
            bad = archive.testzip()
            if bad:
                raise ValueError(f"ZIP integrity check failed at {bad}")
            for info in archive.infolist():
                _safe_relative_path(info.filename)
        os.replace(temp, target)
    except Exception:
        temp.unlink(missing_ok=True)
        raise
    archive_sha = hashlib.sha256(target.read_bytes()).hexdigest()
    export_id = _id("exp")
    export_manifest = {"export_id": export_id, **manifest, "archive_sha256": archive_sha,
                       "archive_size_bytes": target.stat().st_size, "files": sorted(files)}
    with connect() as conn:
        conn.execute("INSERT INTO exports(id,release_id,status,archive_path,archive_sha256,manifest_json) VALUES(?,?, 'EXPORTED', ?, ?, ?)",
                     (export_id, release_id, str(target), archive_sha, json.dumps(export_manifest, ensure_ascii=False)))
        _audit(conn, project_id, "RELEASE_EXPORTED", {"export_id": export_id, "release_id": release_id, "sha256": archive_sha})
    return {"export_id": export_id, "release_id": release_id, "status": "EXPORTED", "archive_path": str(target),
            "archive_sha256": archive_sha, "archive_size_bytes": target.stat().st_size, "document_count": len(rows)}
