"""长期 Memory 的 SQLite 存储与确定性检索。"""

from __future__ import annotations

import re
import sqlite3
import uuid
import json
from datetime import datetime
from pathlib import Path

import config
from contracts import MemoryItem

PROJECT_DIR = Path(__file__).parent.resolve()
DB_FILE = (PROJECT_DIR / config.DB_PATH).resolve()


class MemoryError(Exception):
    """Memory 存储边界错误。"""


def _connect():
    DB_FILE.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_FILE), timeout=5)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    conn = _connect()
    try:
        with conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS memory_items (
                    id TEXT PRIMARY KEY,
                    owner_id TEXT NOT NULL,
                    scope TEXT NOT NULL,
                    scope_id TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    key TEXT NOT NULL,
                    content TEXT NOT NULL,
                    source_type TEXT NOT NULL,
                    source_ref TEXT,
                    confidence REAL NOT NULL,
                    importance REAL NOT NULL,
                    tags_json TEXT NOT NULL,
                    metadata_json TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    expires_at TEXT
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_memory_owner_status "
                "ON memory_items(owner_id, status, updated_at)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_memory_key "
                "ON memory_items(owner_id, scope, scope_id, key)"
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS memory_candidates (
                    id TEXT PRIMARY KEY,
                    owner_id TEXT NOT NULL,
                    item_json TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    reviewed_at TEXT
                )
                """
            )
    except sqlite3.Error as err:
        raise MemoryError(f"初始化 Memory 存储失败：{err}") from err
    finally:
        conn.close()


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _tokens(text: str) -> list[str]:
    normalized = str(text or "").lower()
    chunks = re.findall(r"[a-z0-9_]+|[\u4e00-\u9fff]", normalized)
    stopwords = {"我", "你", "他", "她", "的", "是", "什", "么", "吗", "呢",
                 "my", "your", "what", "is", "the", "a", "an"}
    return list(dict.fromkeys(chunk for chunk in chunks if chunk not in stopwords))


def _validate_item(item: MemoryItem) -> None:
    if not item.owner_id.strip() or not item.key.strip() or not item.content.strip():
        raise MemoryError("Memory 必须有 owner_id、key 和 content")
    if item.scope != "user" and not item.scope_id.strip():
        raise MemoryError("project/session Memory 必须提供 scope_id")

def _save_in_conn(conn, item: MemoryItem, now: str) -> None:
    existing = conn.execute(
        "SELECT owner_id, scope, scope_id, key FROM memory_items WHERE id=?",
        (item.id,),
    ).fetchone()
    if existing is not None and (
        existing["owner_id"], existing["scope"], existing["scope_id"], existing["key"]
    ) != (item.owner_id, item.scope, item.scope_id, item.key):
        raise MemoryError("Memory id 已属于其他 owner、范围或 key")
    conn.execute(
        """
        UPDATE memory_items SET status='superseded', updated_at=?
        WHERE owner_id=? AND scope=? AND scope_id=? AND key=?
          AND status='active' AND id != ?
        """,
        (now, item.owner_id, item.scope, item.scope_id, item.key, item.id),
    )
    conn.execute(
        """
        INSERT INTO memory_items
        (id, owner_id, scope, scope_id, kind, key, content, source_type, source_ref,
         confidence, importance, tags_json, metadata_json, status,
         created_at, updated_at, expires_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(id) DO UPDATE SET
            content=excluded.content, kind=excluded.kind,
            source_type=excluded.source_type, source_ref=excluded.source_ref,
            confidence=excluded.confidence, importance=excluded.importance,
            tags_json=excluded.tags_json, metadata_json=excluded.metadata_json,
            status=excluded.status, updated_at=excluded.updated_at,
            expires_at=excluded.expires_at
        """,
        (
            item.id, item.owner_id, item.scope, item.scope_id, item.kind, item.key,
            item.content, item.source_type, item.source_ref, item.confidence,
            item.importance, json.dumps(item.tags, ensure_ascii=False),
            json.dumps(item.metadata, ensure_ascii=False), item.status,
            item.created_at, item.updated_at, item.expires_at,
        ),
    )


def save(item: MemoryItem) -> MemoryItem:
    """保存用户确认的记忆；同范围同 key 的旧值转为 superseded。"""
    if not isinstance(item, MemoryItem):
        item = MemoryItem.model_validate(item)
    _validate_item(item)
    if item.source_type != "user_confirmed" or item.status != "active":
        raise MemoryError("直接写入只接受用户确认的 active Memory")
    init_db()
    now = _now()
    item = item.model_copy(update={
        "id": item.id or "mem-" + uuid.uuid4().hex,
        "created_at": item.created_at or now,
        "updated_at": now,
    })
    conn = _connect()
    try:
        with conn:
            _save_in_conn(conn, item, now)
    except MemoryError:
        raise
    except sqlite3.Error as err:
        raise MemoryError(f"保存 Memory 失败：{err}") from err
    finally:
        conn.close()
    return item


def propose(item: MemoryItem) -> str:
    """暂存未确认内容；候选不会被 search 返回。"""
    if not isinstance(item, MemoryItem):
        item = MemoryItem.model_validate(item)
    _validate_item(item)
    init_db()
    candidate_id = "candidate-" + uuid.uuid4().hex
    conn = _connect()
    try:
        with conn:
            existing = conn.execute(
                "SELECT id, item_json FROM memory_candidates "
                "WHERE owner_id=? AND status='pending'",
                (item.owner_id,),
            ).fetchall()
            for row in existing:
                prior = MemoryItem.model_validate_json(row["item_json"])
                if (prior.scope, prior.scope_id, prior.key, prior.content) == (
                    item.scope, item.scope_id, item.key, item.content,
                ):
                    return row["id"]
            conn.execute(
                "INSERT INTO memory_candidates (id, owner_id, item_json, status, created_at) "
                "VALUES (?, ?, ?, 'pending', ?)",
                (candidate_id, item.owner_id, item.to_json(), _now()),
            )
    except sqlite3.Error as err:
        raise MemoryError(f"保存候选 Memory 失败：{err}") from err
    finally:
        conn.close()
    return candidate_id


def list_candidates(owner_id: str, *, limit: int = 50) -> list[dict]:
    """Return only the owner's pending candidates for human review."""
    if not owner_id or limit < 1:
        return []
    init_db()
    conn = _connect()
    try:
        rows = conn.execute(
            "SELECT id, item_json, created_at FROM memory_candidates "
            "WHERE owner_id=? AND status='pending' "
            "ORDER BY created_at DESC, id DESC LIMIT ?",
            (owner_id, min(limit, 100)),
        ).fetchall()
        return [{
            "id": row["id"],
            "item": MemoryItem.model_validate_json(row["item_json"]).to_dict(),
            "created_at": row["created_at"],
        } for row in rows]
    except sqlite3.Error as err:
        raise MemoryError(f"读取候选 Memory 失败：{err}") from err
    finally:
        conn.close()


def has_active(item: MemoryItem) -> bool:
    """Avoid proposing a fact the owner already approved in this scope."""
    init_db()
    conn = _connect()
    try:
        row = conn.execute(
            "SELECT 1 FROM memory_items WHERE owner_id=? AND scope=? AND scope_id=? "
            "AND key=? AND content=? AND status='active' "
            "AND (expires_at IS NULL OR expires_at > ?) LIMIT 1",
            (item.owner_id, item.scope, item.scope_id, item.key, item.content, _now()),
        ).fetchone()
        return row is not None
    except sqlite3.Error as err:
        raise MemoryError(f"检查现有 Memory 失败：{err}") from err
    finally:
        conn.close()


def review(owner_id: str, candidate_id: str, *, approve: bool) -> MemoryItem | None:
    """审核候选；批准和同 key 替换在同一个 SQLite 事务中完成。"""
    init_db()
    conn = _connect()
    try:
        with conn:
            row = conn.execute(
                "SELECT item_json, status FROM memory_candidates WHERE id=? AND owner_id=?",
                (candidate_id, owner_id),
            ).fetchone()
            if row is None or row["status"] != "pending":
                raise MemoryError("候选不存在、已审核或不属于当前 owner")
            now = _now()
            item = None
            if approve:
                proposed = MemoryItem.model_validate_json(row["item_json"])
                item = proposed.model_copy(update={
                    "id": "mem-" + uuid.uuid4().hex,
                    "source_type": "user_confirmed",
                    "metadata": {**proposed.metadata, "review_candidate_id": candidate_id},
                    "status": "active",
                    "created_at": now,
                    "updated_at": now,
                })
                _save_in_conn(conn, item, now)
            conn.execute(
                "UPDATE memory_candidates SET status=?, reviewed_at=? WHERE id=?",
                ("approved" if approve else "rejected", now, candidate_id),
            )
        return item
    except MemoryError:
        raise
    except (sqlite3.Error, ValueError) as err:
        raise MemoryError(f"审核候选 Memory 失败：{err}") from err
    finally:
        conn.close()


def _from_row(row) -> MemoryItem:
    return MemoryItem(
        id=row["id"], owner_id=row["owner_id"], scope=row["scope"], scope_id=row["scope_id"],
        kind=row["kind"],
        key=row["key"], content=row["content"], source_type=row["source_type"],
        source_ref=row["source_ref"] or "", confidence=row["confidence"],
        importance=row["importance"], tags=json.loads(row["tags_json"]),
        metadata=json.loads(row["metadata_json"]), status=row["status"],
        created_at=row["created_at"], updated_at=row["updated_at"], expires_at=row["expires_at"],
    )


def search(owner_id: str, query: str, *, scope: str | None = None,
           scope_id: str | None = None, limit: int = 5) -> list[MemoryItem]:
    """按 owner 隔离的轻量词法检索；过期、superseded、deleted 不返回。"""
    if limit < 1:
        return []
    init_db()
    words = _tokens(query)
    if str(query or "").strip() and not words:
        return []
    conn = _connect()
    try:
        sql = """
            SELECT * FROM memory_items
            WHERE owner_id=? AND status='active'
              AND (expires_at IS NULL OR expires_at > ?)
        """
        params: list[str] = [owner_id, _now()]
        if scope:
            sql += " AND scope=?"
            params.append(scope)
        if scope_id:
            sql += " AND scope_id=?"
            params.append(scope_id)
        rows = conn.execute(sql, params).fetchall()
    except sqlite3.Error as err:
        raise MemoryError(f"检索 Memory 失败：{err}") from err
    finally:
        conn.close()
    # 相关度用共享 BM25（rag.scoring）：语料 = 该 owner 当前 active 未过期的记忆条目。
    # 只替换 score 这一维；owner/scope 隔离、status/expires 过滤、importance/confidence/
    # updated_at/scope/key 次级 tiebreak 全部保持原样，审核门(pending 不入 search)不受影响。
    # 函数内 import 避免把整个 RAG service 拉进 memory_store 的模块加载路径。
    from rag import scoring

    docs = []
    for row in rows:
        item = _from_row(row)
        haystack = " ".join([item.key, item.content, *item.tags]).lower()
        docs.append((item, set(_tokens(haystack))))
    q_terms = set(words)
    n = len(docs) or 1
    avgdl = (sum(len(toks) for _, toks in docs) / len(docs)) if docs else 1.0
    df_map = {t: sum(1 for _, toks in docs if t in toks) for t in q_terms}
    idf, _idf_total = scoring.idf_table(q_terms, df_map, n)

    scored = []
    for item, toks in docs:
        matched = q_terms & toks
        if words:
            if not matched:
                continue
            score = scoring.bm25_score(matched, {}, idf, dl=len(toks), avgdl=avgdl)
        else:
            score = 0
        scored.append((score, item.importance, item.confidence, item.updated_at,
                       item.scope, item.scope_id, item.key, item))
    scored.sort(key=lambda value: value[:7], reverse=True)
    return [value[7] for value in scored[:limit]]


def list_active(owner_id: str, *, limit: int = 100) -> list[MemoryItem]:
    """List review-approved memories without requiring a search query."""
    if not owner_id or limit < 1:
        return []
    init_db()
    conn = _connect()
    try:
        rows = conn.execute(
            "SELECT * FROM memory_items WHERE owner_id=? AND status='active' "
            "AND (expires_at IS NULL OR expires_at > ?) "
            "ORDER BY updated_at DESC, id DESC LIMIT ?",
            (owner_id, _now(), min(limit, 100)),
        ).fetchall()
        return [_from_row(row) for row in rows]
    except sqlite3.Error as err:
        raise MemoryError(f"列出 Memory 失败：{err}") from err
    finally:
        conn.close()


def delete(owner_id: str, memory_id: str) -> bool:
    init_db()
    conn = _connect()
    try:
        with conn:
            cursor = conn.execute(
                "UPDATE memory_items SET status='deleted', updated_at=? "
                "WHERE id=? AND owner_id=? AND status != 'deleted'",
                (_now(), memory_id, owner_id),
            )
        return cursor.rowcount == 1
    except sqlite3.Error as err:
        raise MemoryError(f"删除 Memory 失败：{err}") from err
    finally:
        conn.close()
