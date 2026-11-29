"""SQLite persistence adapter for the local MVP."""
from __future__ import annotations
import os, sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator
DB_PATH = Path(os.environ.get("REVIEWERS_DB", "reviewers.sqlite3"))
SCHEMA = """
PRAGMA foreign_keys = ON;
CREATE TABLE IF NOT EXISTS projects(id TEXT PRIMARY KEY,title TEXT NOT NULL,brief TEXT NOT NULL,language TEXT NOT NULL DEFAULT 'en',status TEXT NOT NULL DEFAULT 'DRAFT',created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS sources(id TEXT PRIMARY KEY,project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,title TEXT NOT NULL,authority TEXT NOT NULL,locator TEXT,content TEXT NOT NULL DEFAULT '',sha256 TEXT NOT NULL,created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS requirements(id TEXT PRIMARY KEY,project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,statement TEXT NOT NULL,category TEXT NOT NULL DEFAULT 'CONTENT',priority TEXT NOT NULL DEFAULT 'MUST',origin TEXT NOT NULL DEFAULT 'USER_EXPLICIT',status TEXT NOT NULL DEFAULT 'OPEN',source_id TEXT REFERENCES sources(id),created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS plans(id TEXT PRIMARY KEY,project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,version INTEGER NOT NULL,status TEXT NOT NULL,plan_json TEXT NOT NULL,created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,UNIQUE(project_id,version));
CREATE TABLE IF NOT EXISTS documents(id TEXT PRIMARY KEY,project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,plan_id TEXT REFERENCES plans(id),code TEXT NOT NULL,title TEXT NOT NULL,current_revision_id TEXT,created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,UNIQUE(project_id,code));
CREATE TABLE IF NOT EXISTS revisions(id TEXT PRIMARY KEY,document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,revision INTEGER NOT NULL,parent_revision_id TEXT,body TEXT NOT NULL,content_format TEXT NOT NULL DEFAULT 'markdown',status TEXT NOT NULL DEFAULT 'DRAFT',content_sha256 TEXT NOT NULL,context_json TEXT NOT NULL DEFAULT '{}',created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,UNIQUE(document_id,revision));
CREATE TABLE IF NOT EXISTS context_bundles(id TEXT PRIMARY KEY,project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,target_document_code TEXT NOT NULL,context_json TEXT NOT NULL,context_sha256 TEXT NOT NULL,created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS generation_tasks(id TEXT PRIMARY KEY,project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,plan_id TEXT NOT NULL REFERENCES plans(id),context_bundle_id TEXT REFERENCES context_bundles(id),document_code TEXT NOT NULL,context_json TEXT NOT NULL,status TEXT NOT NULL DEFAULT 'AWAITING_HOST_OUTPUT',created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS generation_runs(
 id TEXT PRIMARY KEY,
 project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
 plan_id TEXT NOT NULL REFERENCES plans(id),
 generation_task_id TEXT REFERENCES generation_tasks(id),
 context_bundle_id TEXT REFERENCES context_bundles(id),
 document_code TEXT NOT NULL,
 mode TEXT NOT NULL,
 operation TEXT NOT NULL,
 status TEXT NOT NULL,
 provider_name TEXT,
 model_name TEXT,
 output_format TEXT NOT NULL,
 request_json TEXT NOT NULL,
 request_sha256 TEXT NOT NULL,
 context_sha256 TEXT,
 base_revision_id TEXT,
 output_document_id TEXT,
 output_revision_id TEXT,
 output_sha256 TEXT,
 attempt_count INTEGER NOT NULL DEFAULT 0,
 max_attempts INTEGER NOT NULL DEFAULT 1,
 retryable INTEGER NOT NULL DEFAULT 0,
 error_code TEXT,
 error_message TEXT,
 checkpoint_json TEXT NOT NULL DEFAULT '{}',
 idempotency_key TEXT,
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 UNIQUE(project_id,idempotency_key)
);
CREATE INDEX IF NOT EXISTS idx_generation_runs_project ON generation_runs(project_id,created_at DESC);
CREATE TABLE IF NOT EXISTS generation_batches(
 id TEXT PRIMARY KEY,
 project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
 plan_id TEXT NOT NULL REFERENCES plans(id),
 mode TEXT NOT NULL,
 status TEXT NOT NULL,
 items_json TEXT NOT NULL,
 request_json TEXT NOT NULL,
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_generation_batches_project ON generation_batches(project_id,created_at DESC);

CREATE INDEX IF NOT EXISTS idx_generation_runs_status ON generation_runs(status,updated_at);
CREATE TABLE IF NOT EXISTS validations(id TEXT PRIMARY KEY,project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,document_id TEXT NOT NULL REFERENCES documents(id),revision_id TEXT NOT NULL REFERENCES revisions(id),status TEXT NOT NULL,findings_json TEXT NOT NULL,created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS approvals(id TEXT PRIMARY KEY,project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,document_id TEXT NOT NULL REFERENCES documents(id),revision_id TEXT NOT NULL REFERENCES revisions(id),actor TEXT NOT NULL,decision TEXT NOT NULL,rationale TEXT NOT NULL,created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS releases(id TEXT PRIMARY KEY,project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,plan_id TEXT NOT NULL REFERENCES plans(id),status TEXT NOT NULL,manifest_json TEXT NOT NULL,created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS release_items(id TEXT PRIMARY KEY,release_id TEXT NOT NULL REFERENCES releases(id) ON DELETE CASCADE,document_id TEXT NOT NULL REFERENCES documents(id),revision_id TEXT NOT NULL REFERENCES revisions(id),document_code TEXT NOT NULL,path TEXT NOT NULL,format TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS exports(id TEXT PRIMARY KEY,release_id TEXT NOT NULL REFERENCES releases(id),status TEXT NOT NULL,archive_path TEXT,archive_sha256 TEXT,manifest_json TEXT NOT NULL DEFAULT '{}',created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY AUTOINCREMENT,project_id TEXT REFERENCES projects(id) ON DELETE SET NULL,action TEXT NOT NULL,detail TEXT NOT NULL DEFAULT '{}',created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE INDEX IF NOT EXISTS idx_sources_project ON sources(project_id);
CREATE INDEX IF NOT EXISTS idx_requirements_project ON requirements(project_id);
CREATE INDEX IF NOT EXISTS idx_docs_project ON documents(project_id);
CREATE INDEX IF NOT EXISTS idx_revisions_document ON revisions(document_id,revision DESC);
CREATE INDEX IF NOT EXISTS idx_audit_project ON audit(project_id,id DESC);
"""
@contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    DB_PATH.parent.mkdir(parents=True,exist_ok=True)
    conn=sqlite3.connect(DB_PATH,timeout=30); conn.row_factory=sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON"); conn.execute("PRAGMA busy_timeout=30000")
    try:
        conn.executescript(SCHEMA)
        migrations={"documents":[("plan_id","TEXT REFERENCES plans(id)")],"revisions":[("content_format","TEXT NOT NULL DEFAULT 'markdown'")],"generation_tasks":[("context_bundle_id","TEXT REFERENCES context_bundles(id)"),("run_id","TEXT"),("mode","TEXT NOT NULL DEFAULT 'HOST_ASSISTED'"),("operation","TEXT NOT NULL DEFAULT 'GENERATE'"),("output_format","TEXT NOT NULL DEFAULT 'markdown'"),("base_revision_id","TEXT"),("request_json","TEXT NOT NULL DEFAULT '{}'")]}
        for table,columns in migrations.items():
            existing={row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
            for name,definition in columns:
                if name not in existing: conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {definition}")
        yield conn
        conn.commit()
    except Exception:
        conn.rollback(); raise
    finally:
        conn.close()
