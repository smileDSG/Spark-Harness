"""组件④ 会话状态 —— 助手的"记性"。

它是跨请求的记忆：上一轮聊了什么、关掉程序再打开还能不能续上。

与组件③的分工：
    组件③ 只管"本次请求内"的消息账本
    组件④ 管"跨请求"的历史，需要时取出一小段交给组件③当开头

设计要点：
  1. 历史只回放"对话正文"（用户问题 + 助手回答）
  2. 工具调用与结果只存摘要、不回放 —— 它们是过程垃圾，回放既占地方，
     还可能让模型误以为要重新执行一遍旧动作
  3. 短连接：每次操作开一次库、用完立刻关（这台机器有文件锁的毛病，
     长连接容易踩坑）
"""

import sqlite3
import time
from datetime import datetime, timedelta
from pathlib import Path

import config

PROJECT_DIR = Path(__file__).parent.resolve()
DB_FILE = (PROJECT_DIR / config.DB_PATH).resolve()

# 回放时单条消息最多留多少字（防止旧的长回答挤爆上下文）
MAX_REPLAY_CHARS = 600

# 工具摘要最多留多少字
MAX_TOOL_SUMMARY_CHARS = 200


class SessionError(Exception):
    """会话层统一抛出的错误，message 是中文提示。"""


def _connect():
    """开一次短连接，顺手保证表存在。"""
    DB_FILE.parent.mkdir(parents=True, exist_ok=True)
    try:
        conn = sqlite3.connect(str(DB_FILE), timeout=5)
    except sqlite3.Error as err:
        raise SessionError(f"打不开会话库文件（{DB_FILE.name}）：{err}")
    conn.row_factory = sqlite3.Row
    return conn


def _run_write(sql, params=(), retries=2):
    """写操作：出错自动重试两次（应对偶发的文件锁）。"""
    last_error = None
    for attempt in range(retries + 1):
        conn = _connect()
        try:
            with conn:
                conn.execute(sql, params)
            return
        except sqlite3.OperationalError as err:
            last_error = err
            if "readonly" in str(err).lower() or "locked" in str(err).lower():
                time.sleep(0.2 * (attempt + 1))
                continue
            raise SessionError(f"写入会话库失败：{err}")
        finally:
            conn.close()

    raise SessionError(
        f"写入会话库失败（可能被文件锁拦住）：{last_error}。"
        f"可把 .env 里的 DB_PATH 换成一个新文件名后重试。"
    )


def _ensure_column(conn, table, column, decl):
    """给老库补一列（幂等）。

    背景：sessions 表最早是"单用户"时代建的，没有 owner 列。
    有了登录之后必须知道"这条会话是谁的"，否则两个人会互相看到对方的聊天记录。
    直接 ALTER 一次就行——已经加过的库再跑一遍没有副作用。
    """
    existing = [row["name"] for row in conn.execute(f"PRAGMA table_info({table})")]
    if column not in existing:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {decl}")


def init_db():
    """建表。可以反复调用，已存在就跳过。"""
    conn = _connect()
    try:
        with conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS sessions (
                    id          TEXT PRIMARY KEY,
                    title       TEXT,
                    owner       TEXT,
                    created_at  TEXT,
                    updated_at  TEXT
                )
                """
            )
            _ensure_column(conn, "sessions", "owner", "TEXT")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS messages (
                    id          INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id  TEXT NOT NULL,
                    role        TEXT NOT NULL,
                    content     TEXT,
                    created_at  TEXT
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_messages_session ON messages(session_id, id)"
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS session_summaries (
                    session_id       TEXT PRIMARY KEY,
                    text              TEXT NOT NULL,
                    version           INTEGER NOT NULL DEFAULT 1,
                    source            TEXT NOT NULL DEFAULT 'deterministic',
                    covered_messages INTEGER NOT NULL DEFAULT 0,
                    covered_message_id INTEGER NOT NULL DEFAULT 0,
                    updated_at        TEXT,
                    fallback          INTEGER NOT NULL DEFAULT 0
                )
                """
            )
            _ensure_column(
                conn, "session_summaries", "covered_message_id",
                "INTEGER NOT NULL DEFAULT 0",
            )
    finally:
        conn.close()


def _now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def create_session(title=None, owner=None):
    """新建一个会话，返回会话编号。owner 是所属用户名（老调用不传即为公共会话）。"""
    init_db()
    session_id = "s" + datetime.now().strftime("%Y%m%d%H%M%S") + str(int(time.time() * 1000))[-3:]
    _run_write(
        "INSERT INTO sessions (id, title, owner, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
        (session_id, (title or "新会话")[:30], owner, _now(), _now()),
    )
    return session_id


def session_owner(session_id):
    """这条会话属于谁。不存在返回 None（注意和"公共会话的 None"要靠 exists 区分）。"""
    init_db()
    conn = _connect()
    try:
        row = conn.execute("SELECT owner FROM sessions WHERE id = ?", (session_id,)).fetchone()
        return row["owner"] if row else None
    finally:
        conn.close()


def session_exists(session_id, owner=None):
    """会话是否存在；传了 owner 就顺便确认它归这个用户。

    这一步不能省：否则 A 只要猜到 B 的 session_id，就能续聊进 B 的上下文里。
    """
    init_db()
    conn = _connect()
    try:
        row = conn.execute("SELECT owner FROM sessions WHERE id = ?", (session_id,)).fetchone()
        if row is None:
            return False
        if owner is None:
            return True
        return row["owner"] == owner
    finally:
        conn.close()


def _insert_message(session_id, role, content):
    _run_write(
        "INSERT INTO messages (session_id, role, content, created_at) VALUES (?, ?, ?, ?)",
        (session_id, role, content, _now()),
    )


def _touch_session(session_id):
    _run_write("UPDATE sessions SET updated_at = ? WHERE id = ?", (_now(), session_id))


def save_turn(session_id, user_text, outcome):
    """把这一轮完整存档。

    存三类消息：
      user       —— 用户问的话（会回放）
      tool       —— 每次工具调用的摘要（只存档，不回放）
      assistant  —— 助手最终回答（会回放）
    """
    init_db()
    _insert_message(session_id, "user", user_text)

    for item in outcome.get("tool_trace", []):
        if item.get("action") != "tool":
            continue
        summary = (
            f"[调用工具] {item.get('tool')} "
            f"{item.get('args')} → {item.get('result_preview', '')}"
        )
        _insert_message(session_id, "tool", summary[:MAX_TOOL_SUMMARY_CHARS])

    _insert_message(session_id, "assistant", outcome.get("answer", ""))
    summary = outcome.get("history_summary")
    if isinstance(summary, dict) and str(summary.get("text") or "").strip():
        save_summary(
            session_id,
            summary,
            expected_version=outcome.get("history_summary_base_version"),
        )
    _touch_session(session_id)
    return True


def save_summary(session_id, summary, *, expected_version=None):
    """保存会话级滚动摘要；可用版本号做 CAS，防止旧请求覆盖新摘要。"""
    if not session_id or not isinstance(summary, dict):
        return False
    text = str(summary.get("text") or "").strip()
    if not text:
        return False
    init_db()
    version = int(summary.get("version") or 1)
    covered_message_id = int(summary.get("covered_message_id") or 0)
    conn = _connect()
    try:
        # IMMEDIATE 锁让“读取当前版本 -> 条件写入”成为一个真正的 CAS。
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT version FROM session_summaries WHERE session_id = ?",
            (session_id,),
        ).fetchone()
        current_version = int(row["version"] or 0) if row else 0
        if expected_version is not None and current_version != int(expected_version):
            conn.rollback()
            return False
        if expected_version is None and current_version > version:
            conn.rollback()
            return False
        params = (
            text,
            version,
            str(summary.get("source") or "deterministic"),
            int(summary.get("covered_messages") or 0),
            covered_message_id,
            str(summary.get("updated_at") or _now()),
            1 if summary.get("fallback") else 0,
            session_id,
        )
        if row is None:
            conn.execute(
                """
                INSERT INTO session_summaries
                    (session_id, text, version, source, covered_messages,
                     covered_message_id, updated_at, fallback)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (session_id, text, version, params[2], params[3], covered_message_id, params[5], params[6]),
            )
        else:
            conn.execute(
                """
                UPDATE session_summaries
                SET text=?, version=?, source=?, covered_messages=?,
                    covered_message_id=?, updated_at=?, fallback=?
                WHERE session_id=?
                """,
                params,
            )
        conn.commit()
    except sqlite3.OperationalError as err:
        conn.rollback()
        raise SessionError(f"写入会话摘要失败：{err}") from err
    finally:
        conn.close()
    return True


def load_summary(session_id):
    """读取会话滚动摘要；不存在时返回 None。"""
    if not session_id:
        return None
    init_db()
    conn = _connect()
    try:
        row = conn.execute(
            """
            SELECT text, version, source, covered_messages, covered_message_id,
                   updated_at, fallback
            FROM session_summaries WHERE session_id = ?
            """,
            (session_id,),
        ).fetchone()
    finally:
        conn.close()
    if row is None:
        return None
    return {
        "text": row["text"],
        "version": int(row["version"] or 1),
        "source": row["source"] or "deterministic",
        "covered_messages": int(row["covered_messages"] or 0),
        "covered_message_id": int(row["covered_message_id"] or 0),
        "updated_at": row["updated_at"] or "",
        "fallback": bool(row["fallback"]),
    }


def load_history(session_id, turns=None, *, include_ids=False):
    """取出最近几轮"对话正文"，整理成组件③认识的账本格式。

    注意：只取 user / assistant 两类消息，工具消息一律跳过（不回放）。
    """
    init_db()
    turns = turns or config.HISTORY_TURNS
    limit = max(1, turns) * 2   # 一轮 = 一问一答

    conn = _connect()
    try:
        rows = conn.execute(
            """
            SELECT id, role, content, created_at FROM messages
            WHERE session_id = ? AND role IN ('user', 'assistant')
            ORDER BY id DESC LIMIT ?
            """,
            (session_id, limit),
        ).fetchall()
    finally:
        conn.close()

    history = []
    for row in reversed(rows):          # 倒着取出来的，要翻回正常顺序
        content = (row["content"] or "").strip()
        if not content:
            continue
        if len(content) > MAX_REPLAY_CHARS:
            content = content[:MAX_REPLAY_CHARS] + "…（历史消息已截断）"
        item = {"role": row["role"], "content": content}
        if include_ids:
            item["message_id"] = int(row["id"])
            item["created_at"] = row["created_at"] or ""
        history.append(item)
    return history


def list_sessions(limit=20, owner=None):
    """列出最近的会话。

    owner 传 None = 不按人过滤（保留给 trace_cli 之类的本地工具用）。
    """
    init_db()
    conn = _connect()
    try:
        if owner is None:
            rows = conn.execute(
                """
                SELECT s.id, s.title, s.owner, s.updated_at,
                       (SELECT COUNT(*) FROM messages m WHERE m.session_id = s.id) AS msg_count
                FROM sessions s ORDER BY s.updated_at DESC LIMIT ?
                """,
                (limit,),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT s.id, s.title, s.owner, s.updated_at,
                       (SELECT COUNT(*) FROM messages m WHERE m.session_id = s.id) AS msg_count
                FROM sessions s WHERE s.owner = ? ORDER BY s.updated_at DESC LIMIT ?
                """,
                (owner, limit),
            ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def get_messages(session_id, limit=50):
    """看某个会话里存了哪些消息（含工具摘要），用于调试和观测。"""
    init_db()
    conn = _connect()
    try:
        rows = conn.execute(
            "SELECT role, content, created_at FROM messages WHERE session_id = ? ORDER BY id LIMIT ?",
            (session_id, limit),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def cleanup_old(days=30):
    """删掉太久没动过的会话，避免库无限长大。返回删掉的会话数。"""
    init_db()
    deadline = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")
    conn = _connect()
    try:
        with conn:
            old_ids = [
                r["id"]
                for r in conn.execute("SELECT id FROM sessions WHERE updated_at < ?", (deadline,))
            ]
            for sid in old_ids:
                conn.execute("DELETE FROM messages WHERE session_id = ?", (sid,))
                conn.execute("DELETE FROM session_summaries WHERE session_id = ?", (sid,))
            conn.execute("DELETE FROM sessions WHERE updated_at < ?", (deadline,))
        return len(old_ids)
    finally:
        conn.close()


if __name__ == "__main__":
    print("库文件：", DB_FILE)
    init_db()
    print("已建表 ✅")
    sid = create_session("自检会话")
    print("新建会话：", sid)
    save_turn(sid, "你好", {"answer": "你好，我是笔记管家。", "tool_trace": []})
    print("回放到的历史：", load_history(sid))
    print("最近会话：", list_sessions(3))
