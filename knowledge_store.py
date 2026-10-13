"""Owner-scoped project knowledge notes, separate from personal Memory."""

from __future__ import annotations

import sqlite3
import uuid
from datetime import datetime
from pathlib import Path

import config

PROJECT_DIR = Path(__file__).parent.resolve()
DB_FILE = (PROJECT_DIR / config.DB_PATH).resolve()
CATEGORIES = {"overview", "decision", "solution", "pitfall", "workflow"}


class KnowledgeError(Exception):
    pass


def _connect():
    DB_FILE.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_FILE), timeout=5)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    conn = _connect()
    try:
        with conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS project_knowledge (
                    id TEXT PRIMARY KEY,
                    owner_id TEXT NOT NULL,
                    title TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    content TEXT NOT NULL,
                    category TEXT NOT NULL,
                    project TEXT NOT NULL DEFAULT '',
                    source_session_id TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_knowledge_owner_updated "
                "ON project_knowledge(owner_id, updated_at DESC)"
            )
    finally:
        conn.close()


def _validate(data: dict):
    title = str(data.get("title") or "").strip()
    summary = str(data.get("summary") or "").strip()
    content = str(data.get("content") or "").strip()
    category = str(data.get("category") or "solution")
    project = str(data.get("project") or "").strip()
    if not title or not content:
        raise KnowledgeError("标题和笔记内容不能为空。")
    if len(title) > 120 or len(summary) > 300 or len(content) > 30000 or len(project) > 120:
        raise KnowledgeError("笔记内容过长，请精简后保存。")
    if category not in CATEGORIES:
        raise KnowledgeError("笔记分类无效。")
    return title, summary, content, category, project


def list_items(owner_id: str, query: str = "", category: str = "", project: str = ""):
    init_db()
    clauses = ["owner_id=?"]
    params: list[str] = [owner_id]
    if query.strip():
        clauses.append("(title LIKE ? OR summary LIKE ? OR content LIKE ?)")
        term = f"%{query.strip()}%"
        params.extend([term, term, term])
    if category:
        clauses.append("category=?")
        params.append(category)
    if project:
        clauses.append("project=?")
        params.append(project)
    conn = _connect()
    try:
        rows = conn.execute(
            "SELECT * FROM project_knowledge WHERE " + " AND ".join(clauses)
            + " ORDER BY updated_at DESC, id DESC LIMIT 200",
            params,
        ).fetchall()
        projects = conn.execute(
            "SELECT DISTINCT project FROM project_knowledge "
            "WHERE owner_id=? AND project<>'' ORDER BY project COLLATE NOCASE",
            (owner_id,),
        ).fetchall()
        return {"items": [dict(row) for row in rows],
                "projects": [row["project"] for row in projects]}
    finally:
        conn.close()


def create(owner_id: str, data: dict):
    title, summary, content, category, project = _validate(data)
    now = datetime.now().isoformat(timespec="seconds")
    item = {
        "id": "knowledge-" + uuid.uuid4().hex,
        "owner_id": owner_id,
        "title": title,
        "summary": summary,
        "content": content,
        "category": category,
        "project": project,
        "source_session_id": str(data.get("source_session_id") or "") or None,
        "created_at": now,
        "updated_at": now,
    }
    init_db()
    conn = _connect()
    try:
        with conn:
            conn.execute(
                "INSERT INTO project_knowledge "
                "(id, owner_id, title, summary, content, category, project, "
                "source_session_id, created_at, updated_at) VALUES "
                "(:id, :owner_id, :title, :summary, :content, :category, :project, "
                ":source_session_id, :created_at, :updated_at)",
                item,
            )
    finally:
        conn.close()
    return item


def update(owner_id: str, item_id: str, data: dict):
    title, summary, content, category, project = _validate(data)
    init_db()
    conn = _connect()
    try:
        with conn:
            cur = conn.execute(
                "UPDATE project_knowledge SET title=?, summary=?, content=?, category=?, "
                "project=?, updated_at=? WHERE id=? AND owner_id=?",
                (title, summary, content, category, project,
                 datetime.now().isoformat(timespec="seconds"), item_id, owner_id),
            )
            if cur.rowcount == 0:
                return None
            row = conn.execute(
                "SELECT * FROM project_knowledge WHERE id=? AND owner_id=?",
                (item_id, owner_id),
            ).fetchone()
            return dict(row)
    finally:
        conn.close()


def delete(owner_id: str, item_id: str) -> bool:
    init_db()
    conn = _connect()
    try:
        with conn:
            cur = conn.execute(
                "DELETE FROM project_knowledge WHERE id=? AND owner_id=?",
                (item_id, owner_id),
            )
            return cur.rowcount > 0
    finally:
        conn.close()
