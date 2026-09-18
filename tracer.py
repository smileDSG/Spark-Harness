"""组件⑥ trace 观测 —— 助手的"黑匣子"。

（文件名叫 tracer.py，是为了避开 Python 标准库里同名的 trace 模块）

它记录"运行过程"，和组件④记录的"对话历史"是两回事：
    组件④ session ：给模型看的内容（对话历史）
    组件⑥ trace   ：给人看的过程（每次请求怎么跑的）

两张表（和会话共用同一个库文件）：
    traces       一次请求一行（汇总）
    trace_events 这条请求里的每一步

最重要的原则（比功能本身重要）：
    trace 是"旁路"。写记录失败绝不能影响主流程 ——
    不能让"看病的仪器"把病人搞死。所以所有写入都用 try 包住，失败只打印警告。
"""

import json
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

import config

PROJECT_DIR = Path(__file__).parent.resolve()
DB_FILE = (PROJECT_DIR / config.DB_PATH).resolve()

MAX_PREVIEW_CHARS = 80      # 只留预览，不存完整内容（隐私考虑）


def _connect():
    """自己开短连接（不依赖会话模块，保持两个模块互不牵连）。"""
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
                CREATE TABLE IF NOT EXISTS traces (
                    id              TEXT PRIMARY KEY,
                    session_id      TEXT,
                    question        TEXT,
                    rounds          INTEGER,
                    stopped_by      TEXT,
                    tokens          INTEGER,
                    seconds         REAL,
                    answer_preview  TEXT,
                    created_at      TEXT
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS trace_events (
                    id          INTEGER PRIMARY KEY AUTOINCREMENT,
                    trace_id    TEXT NOT NULL,
                    round       INTEGER,
                    event       TEXT,
                    tool        TEXT,
                    detail      TEXT,
                    seconds     REAL,
                    tokens      INTEGER,
                    created_at  TEXT
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_events_trace ON trace_events(trace_id, id)"
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_traces_time ON traces(created_at)")
    finally:
        conn.close()


def _now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _preview(text, limit=MAX_PREVIEW_CHARS):
    one_line = " ".join(str(text or "").split())
    return one_line if len(one_line) <= limit else one_line[:limit] + "..."


def _action_to_event(action):
    """把组件③的动作名翻译成事件类型。"""
    return {
        "tool": "tool_call",
        "answer": "final",
        "loop_detected": "loop",
        "time_budget": "budget",
        "token_budget": "budget",
        "error": "error",
    }.get(action, action or "unknown")


def _describe_event(action, item):
    """把一步动作翻译成一行给人看的说明。"""
    if action == "tool":
        args = json.dumps(item.get("args", {}), ensure_ascii=False)
        return f"{item.get('tool')}({args}) -> {_preview(item.get('result_preview'), 60)}"
    if action == "answer":
        return "模型给出最终回答"
    if action == "loop_detected":
        return "检测到重复调用，判定卡死并跳出"
    if action in ("time_budget", "token_budget"):
        return f"触发预算停止（{action}）"
    if action == "error":
        return f"请求失败：{_preview(item.get('result_preview'), 80)}"
    return str(action)


def record_trace(session_id, question, outcome):
    """把一次请求的运行过程写成一条 trace。失败只警告，绝不抛异常。"""
    try:
        init_db()
        trace_id = outcome.get("trace_id") or ("t" + datetime.now().strftime("%Y%m%d%H%M%S"))
        conn = _connect()
        try:
            with conn:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO traces
                    (id, session_id, question, rounds, stopped_by, tokens, seconds,
                     answer_preview, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        trace_id,
                        session_id,
                        _preview(question, 200),
                        outcome.get("rounds"),
                        outcome.get("stopped_by"),
                        outcome.get("tokens"),
                        outcome.get("seconds"),
                        _preview(outcome.get("answer"), 200),
                        _now(),
                    ),
                )
                for item in outcome.get("tool_trace", []):
                    action = item.get("action")
                    conn.execute(
                        """
                        INSERT INTO trace_events
                        (trace_id, round, event, tool, detail, seconds, tokens, created_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            trace_id,
                            item.get("round"),
                            _action_to_event(action),
                            item.get("tool"),
                            _describe_event(action, item),
                            item.get("seconds"),
                            item.get("tokens"),
                            _now(),
                        ),
                    )
        finally:
            conn.close()
        return trace_id
    except Exception as err:      # 旁路原则：观测失败不能影响业务
        print(f"[trace] 写入失败（不影响本次回答）：{type(err).__name__}: {err}")
        return None


def record_error(session_id, question, error_text, trace_id=None):
    """把一次失败的请求也记下来，方便事后查。"""
    try:
        outcome = {
            "trace_id": trace_id,
            "rounds": 0,
            "stopped_by": "error",
            "tokens": 0,
            "seconds": 0,
            "answer": error_text,
            "tool_trace": [{"round": 0, "action": "error", "result_preview": error_text}],
        }
        return record_trace(session_id, question, outcome)
    except Exception as err:
        print(f"[trace] 记录失败请求时出错：{err}")
        return None


def list_traces(limit=10):
    """最近若干次请求的汇总。"""
    init_db()
    conn = _connect()
    try:
        rows = conn.execute(
            """
            SELECT id, session_id, question, rounds, stopped_by, tokens, seconds, created_at
            FROM traces ORDER BY created_at DESC, rowid DESC LIMIT ?
            """,
            (limit,),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def get_trace(trace_id):
    """一条请求的完整过程（汇总 + 每一步）。"""
    init_db()
    conn = _connect()
    try:
        head = conn.execute("SELECT * FROM traces WHERE id = ?", (trace_id,)).fetchone()
        if not head:
            return None
        events = conn.execute(
            "SELECT round, event, tool, detail, seconds, tokens, created_at "
            "FROM trace_events WHERE trace_id = ? ORDER BY id",
            (trace_id,),
        ).fetchall()
        result = dict(head)
        result["events"] = [dict(e) for e in events]
        return result
    finally:
        conn.close()


def stats(days=7):
    """最近若干天的统计：请求数、平均轮数/耗时、工具调用排行、结束原因分布。

    这就是"trace 不只是日志、还是能分析的数据"的体现。
    """
    init_db()
    since = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")
    conn = _connect()
    try:
        summary = conn.execute(
            """
            SELECT COUNT(*)               AS requests,
                   ROUND(AVG(rounds), 2)  AS avg_rounds,
                   ROUND(AVG(seconds), 2) AS avg_seconds,
                   SUM(tokens)            AS total_tokens,
                   SUM(seconds)           AS total_seconds
            FROM traces WHERE created_at >= ?
            """,
            (since,),
        ).fetchone()

        tools = conn.execute(
            """
            SELECT tool, COUNT(*) AS calls
            FROM trace_events
            WHERE event = 'tool_call' AND tool IS NOT NULL AND created_at >= ?
            GROUP BY tool ORDER BY calls DESC
            """,
            (since,),
        ).fetchall()

        reasons = conn.execute(
            """
            SELECT stopped_by, COUNT(*) AS times
            FROM traces WHERE created_at >= ?
            GROUP BY stopped_by ORDER BY times DESC
            """,
            (since,),
        ).fetchall()

        failed = conn.execute(
            """
            SELECT COUNT(*) AS bad_calls FROM trace_events
            WHERE event = 'tool_call' AND detail LIKE '%工具执行失败%' AND created_at >= ?
            """,
            (since,),
        ).fetchone()

        return {
            "days": days,
            "summary": dict(summary) if summary else {},
            "tool_calls": [dict(t) for t in tools],
            "stopped_by": [dict(r) for r in reasons],
            "failed_tool_calls": (failed["bad_calls"] if failed else 0),
        }
    finally:
        conn.close()


def cleanup_old(days=30):
    """清掉过旧的记录。"""
    init_db()
    deadline = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")
    conn = _connect()
    try:
        with conn:
            conn.execute("DELETE FROM trace_events WHERE created_at < ?", (deadline,))
            cur = conn.execute("DELETE FROM traces WHERE created_at < ?", (deadline,))
        return cur.rowcount
    finally:
        conn.close()


if __name__ == "__main__":
    init_db()
    print("trace 表已就绪  库文件：", DB_FILE)
