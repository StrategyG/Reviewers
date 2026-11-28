import sqlite3, os
from pathlib import Path

DB_PATH = Path(os.environ.get("REVIEWERS_DB", "reviewers.sqlite3"))

def connect():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    c=sqlite3.connect(DB_PATH); c.row_factory=sqlite3.Row; c.execute("PRAGMA foreign_keys=ON")
    c.executescript("""CREATE TABLE IF NOT EXISTS projects(id TEXT PRIMARY KEY,title TEXT NOT NULL,brief TEXT NOT NULL,created_at TEXT DEFAULT CURRENT_TIMESTAMP);
    CREATE TABLE IF NOT EXISTS docs(id TEXT PRIMARY KEY,project_id TEXT NOT NULL REFERENCES projects(id),code TEXT NOT NULL,title TEXT NOT NULL,body TEXT NOT NULL,revision INTEGER NOT NULL DEFAULT 1,created_at TEXT DEFAULT CURRENT_TIMESTAMP,UNIQUE(project_id,code));
    CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY,project_id TEXT,action TEXT,detail TEXT,created_at TEXT DEFAULT CURRENT_TIMESTAMP);"""); c.commit(); return c
