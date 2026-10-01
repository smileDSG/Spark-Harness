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
import math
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
                    owner           TEXT,
                    question        TEXT,
                    rounds          INTEGER,
                    stopped_by      TEXT,
                    tokens          INTEGER,
                    seconds         REAL,
                    queue_wait_seconds REAL,
                    answer_preview  TEXT,
                    context_json    TEXT,
                    sampled         INTEGER NOT NULL DEFAULT 1,
                    retention_class TEXT NOT NULL DEFAULT 'normal',
                    created_at      TEXT
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS trace_events (
                    id          INTEGER PRIMARY KEY AUTOINCREMENT,
                    trace_id    TEXT NOT NULL,
                    sequence    INTEGER,
                    round       INTEGER,
                    event       TEXT,
                    action_id   TEXT,
                    tool        TEXT,
                    detail      TEXT,
                    classification TEXT,
                    decision    TEXT,
                    streak      INTEGER,
                    seconds     REAL,
                    tokens      INTEGER,
                    created_at  TEXT
                )
                """
            )
            columns = {row[1] for row in conn.execute("PRAGMA table_info(trace_events)")}
            if "sequence" not in columns:
                conn.execute("ALTER TABLE trace_events ADD COLUMN sequence INTEGER")
            if "action_id" not in columns:
                conn.execute("ALTER TABLE trace_events ADD COLUMN action_id TEXT")
            if "classification" not in columns:
                conn.execute("ALTER TABLE trace_events ADD COLUMN classification TEXT")
            if "decision" not in columns:
                conn.execute("ALTER TABLE trace_events ADD COLUMN decision TEXT")
            if "streak" not in columns:
                conn.execute("ALTER TABLE trace_events ADD COLUMN streak INTEGER")
            trace_columns = {row[1] for row in conn.execute("PRAGMA table_info(traces)")}
            if "context_json" not in trace_columns:
                conn.execute("ALTER TABLE traces ADD COLUMN context_json TEXT")
            if "queue_wait_seconds" not in trace_columns:
                conn.execute("ALTER TABLE traces ADD COLUMN queue_wait_seconds REAL")
            if "owner" not in trace_columns:
                conn.execute("ALTER TABLE traces ADD COLUMN owner TEXT")
            if "sampled" not in trace_columns:
                conn.execute("ALTER TABLE traces ADD COLUMN sampled INTEGER NOT NULL DEFAULT 1")
            if "retention_class" not in trace_columns:
                conn.execute(
                    "ALTER TABLE traces ADD COLUMN retention_class TEXT NOT NULL DEFAULT 'normal'"
                )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_events_trace ON trace_events(trace_id, id)"
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_traces_time ON traces(created_at)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_traces_owner_time ON traces(owner, created_at)")
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_traces_retention_time "
                "ON traces(retention_class, created_at)"
            )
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


def _context_summary(context_packs):
    """保留上下文观测指标，不把完整 Prompt 或 Memory 正文写入 Trace。"""
    summaries = []
    for pack in context_packs or []:
        if not isinstance(pack, dict):
            continue
        sections = []
        for section in pack.get("sections") or []:
            if not isinstance(section, dict):
                continue
            messages = section.get("messages") or []
            sections.append({
                "name": str(section.get("name") or "unknown"),
                "estimated_tokens": max(0, int(section.get("estimated_tokens") or 0)),
                "original_tokens": max(0, int(section.get("original_tokens") or 0)),
                "truncated": bool(section.get("truncated")),
                "message_count": len(messages) if isinstance(messages, list) else 0,
            })
        actions = [str(action) for action in (pack.get("compression_actions") or [])]
        policy = pack.get("policy") or {}
        validation = pack.get("validation") or {}
        summaries.append({
            "stage": str(pack.get("stage") or "unknown"),
            "context_build_seconds": max(
                0.0, float(pack.get("context_build_seconds") or 0.0)
            ),
            "total_estimated_tokens": max(0, int(pack.get("total_estimated_tokens") or 0)),
            "output_reserve": max(0, int(pack.get("output_reserve") or 0)),
            "compression_actions": actions,
            "sections": sections,
            "policy": {
                key: policy.get(key)
                for key in (
                    "total_budget", "effective_limit", "input_budget",
                    "output_reserve", "safety_margin", "pressure",
                )
                if key in policy
            },
            "validation": {
                "valid": bool(validation.get("valid", True)),
                "errors": [
                    str(item) for item in validation.get("errors", [])
                ][:5],
                "warnings": [
                    str(item) for item in validation.get("warnings", [])
                ][:5],
            },
        })
    return summaries


def _retention_metadata(outcome):
    explicit = str(outcome.get("retention_class") or "").strip().lower()
    if explicit == "important":
        retention_class = "important"
    elif outcome.get("stopped_by") in {"error", "timeout", "unknown"}:
        retention_class = "error"
    elif explicit in {"error", "slow"}:
        retention_class = explicit
    elif float(outcome.get("seconds") or 0.0) >= config.TRACE_SLOW_SECONDS:
        retention_class = "slow"
    else:
        retention_class = "normal"

    sampled = outcome.get("sampled", True)
    if isinstance(sampled, str):
        sampled = sampled.strip().lower() not in {"", "0", "false", "no"}
    return int(bool(sampled)), retention_class


def record_trace(session_id, question, outcome, *, owner=None):
    """把一次请求的运行过程写成一条 trace。失败只警告，绝不抛异常。"""
    try:
        init_db()
        trace_id = outcome.get("trace_id") or ("t" + datetime.now().strftime("%Y%m%d%H%M%S"))
        conn = _connect()
        try:
            with conn:
                context_json = json.dumps(
                    _context_summary(outcome.get("context_packs")),
                    ensure_ascii=False,
                    separators=(",", ":"),
                )
                sampled, retention_class = _retention_metadata(outcome)
                conn.execute(
                    """
                    INSERT OR REPLACE INTO traces
                    (id, session_id, owner, question, rounds, stopped_by, tokens, seconds,
                     queue_wait_seconds, answer_preview, context_json, sampled,
                     retention_class, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        trace_id,
                        session_id,
                        owner,
                        _preview(question, 200),
                        outcome.get("rounds"),
                        outcome.get("stopped_by"),
                        outcome.get("tokens"),
                        outcome.get("seconds"),
                        outcome.get("queue_wait_seconds"),
                        _preview(outcome.get("answer"), 200),
                        context_json,
                        sampled,
                        retention_class,
                        _now(),
                    ),
                )
                run_events = outcome.get("run_events") or []
                items = run_events if run_events else outcome.get("tool_trace", [])
                for item in items:
                    is_run_event = bool(run_events)
                    action = item.get("action")
                    event_name = item.get("type") if is_run_event else _action_to_event(action)
                    payload = item.get("payload") or {}
                    tool_name = payload.get("name") if is_run_event else item.get("tool")
                    classification = payload.get("classification") if is_run_event else item.get("classification")
                    decision = payload.get("decision") if is_run_event else item.get("decision")
                    streak = payload.get("streak") if is_run_event else item.get("streak")
                    detail = (
                        _preview(json.dumps(payload, ensure_ascii=False), 200)
                        if is_run_event else _describe_event(action, item)
                    )
                    conn.execute(
                        """
                        INSERT INTO trace_events
                        (trace_id, sequence, round, event, action_id, tool, detail,
                         classification, decision, streak, seconds, tokens, created_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            trace_id,
                            item.get("sequence") if is_run_event else None,
                            item.get("step_id") if is_run_event else item.get("round"),
                            event_name,
                            item.get("action_id") if is_run_event else item.get("action_id"),
                            tool_name,
                            detail,
                            classification,
                            decision,
                            streak,
                            item.get("duration_seconds") if is_run_event else item.get("seconds"),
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


def record_error(session_id, question, error_text, trace_id=None, *, owner=None):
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
        return record_trace(session_id, question, outcome, owner=owner)
    except Exception as err:
        print(f"[trace] 记录失败请求时出错：{err}")
        return None


def _table_exists(conn, table_name):
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
        (table_name,),
    ).fetchone() is not None


def _trace_owner_clause(owner, alias="t", conn=None):
    if owner is None:
        return "", []
    if conn is None or not _table_exists(conn, "sessions"):
        return f" WHERE {alias}.owner = ?", [owner]
    return (
        f" WHERE ({alias}.owner = ? OR "
        f"({alias}.owner IS NULL AND EXISTS ("
        f"SELECT 1 FROM sessions s WHERE s.id = {alias}.session_id AND s.owner = ?)))",
        [owner, owner],
    )


def _trace_event_owner_scope(owner, conn, event_alias="e"):
    if owner is None:
        return "", []
    owner_sql, owner_params = _trace_owner_clause(owner, conn=conn)
    return (
        f" AND {event_alias}.trace_id IN ("
        f"SELECT t.id FROM traces t{owner_sql})",
        owner_params,
    )


def list_traces(limit=10, *, owner=None):
    """最近若干次请求的汇总。"""
    init_db()
    conn = _connect()
    try:
        owner_sql, owner_params = _trace_owner_clause(owner, conn=conn)
        rows = conn.execute(
            """
            SELECT t.id, t.session_id, t.question, t.rounds, t.stopped_by,
                   t.tokens, t.seconds, t.queue_wait_seconds, t.created_at,
                   t.sampled, t.retention_class
            FROM traces t
            """ + owner_sql + " ORDER BY t.created_at DESC, t.rowid DESC LIMIT ?",
            (*owner_params, limit),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def get_trace(trace_id, *, owner=None):
    """一条请求的完整过程（汇总 + 每一步）。"""
    init_db()
    conn = _connect()
    try:
        owner_sql, owner_params = _trace_owner_clause(owner, conn=conn)
        head = conn.execute(
            "SELECT t.* FROM traces t WHERE t.id = ?" +
            (owner_sql.replace(" WHERE", " AND", 1) if owner_sql else ""),
            (trace_id, *owner_params),
        ).fetchone()
        if not head:
            return None
        events = conn.execute(
            "SELECT sequence, round, event, action_id, tool, detail, classification, decision, "
            "streak, seconds, tokens, created_at "
            "FROM trace_events WHERE trace_id = ? ORDER BY id",
            (trace_id,),
        ).fetchall()
        result = dict(head)
        result.pop("owner", None)
        try:
            result["context_packs"] = json.loads(result.pop("context_json") or "[]")
        except (TypeError, json.JSONDecodeError):
            result["context_packs"] = []
        result["events"] = [dict(e) for e in events]
        return result
    finally:
        conn.close()


def _latency_summary(values):
    """Return nearest-rank percentiles without inventing precision for small samples."""
    ordered = sorted(
        max(0.0, float(value)) for value in values
        if value is not None
    )
    if not ordered:
        return {"samples": 0, "p50": None, "p95": None, "p99": None, "mean": None}

    def percentile(position):
        index = min(
            len(ordered) - 1,
            max(0, math.ceil(position * len(ordered)) - 1),
        )
        return round(ordered[index], 6)

    return {
        "samples": len(ordered),
        "p50": percentile(0.50),
        "p95": percentile(0.95),
        "p99": percentile(0.99),
        "mean": round(sum(ordered) / len(ordered), 6),
    }


def _event_payload(detail):
    if not detail:
        return {}
    try:
        value = json.loads(detail)
    except (TypeError, json.JSONDecodeError):
        return {}
    return value if isinstance(value, dict) else {}


def _context_seconds(context_json):
    try:
        packs = json.loads(context_json or "[]")
    except (TypeError, json.JSONDecodeError):
        return 0.0
    if not isinstance(packs, list):
        return 0.0
    return sum(
        max(0.0, float(pack.get("context_build_seconds") or 0.0))
        for pack in packs
        if isinstance(pack, dict)
    )


def _critical_path_seconds(event_rows, context_seconds=0.0):
    """Approximate the observed critical path, collapsing parallel tool batches."""
    total = max(0.0, float(context_seconds or 0.0))
    parallel_tools = []

    def flush_parallel():
        nonlocal total
        if parallel_tools:
            total += max(parallel_tools)
            parallel_tools.clear()

    for row in event_rows:
        seconds = row["seconds"]
        event = row["event"]
        payload = _event_payload(row["detail"])
        if event == "model_call":
            flush_parallel()
            if seconds is not None:
                total += max(0.0, float(seconds))
        elif event in ("observation_received", "tool_call") and seconds is not None:
            value = max(0.0, float(seconds))
            if payload.get("parallel"):
                parallel_tools.append(value)
            else:
                flush_parallel()
                total += value
    flush_parallel()
    return round(total, 6)


def stats(days=7, *, owner=None):
    """最近若干天的统计：请求数、平均轮数/耗时、工具调用排行、结束原因分布。

    这就是"trace 不只是日志、还是能分析的数据"的体现。
    """
    init_db()
    since = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")
    conn = _connect()
    try:
        trace_owner_sql, trace_owner_params = _trace_owner_clause(owner, conn=conn)
        trace_owner_condition = trace_owner_sql.replace(" WHERE", " AND", 1)
        event_owner_sql, event_owner_params = _trace_event_owner_scope(owner, conn)
        summary = conn.execute(
            """
            SELECT COUNT(*)               AS requests,
                   ROUND(AVG(rounds), 2)  AS avg_rounds,
                   ROUND(AVG(seconds), 2) AS avg_seconds,
                   SUM(tokens)            AS total_tokens,
                   SUM(seconds)           AS total_seconds
            FROM traces t WHERE t.created_at >= ?
            """ + trace_owner_condition,
            (since, *trace_owner_params),
        ).fetchone()

        tools = conn.execute(
            """
            SELECT e.tool, COUNT(*) AS calls
            FROM trace_events e
            WHERE e.event IN ('tool_call', 'action_requested')
              AND e.tool IS NOT NULL AND e.created_at >= ?
            """ + event_owner_sql + " GROUP BY e.tool ORDER BY calls DESC",
            (since, *event_owner_params),
        ).fetchall()

        reasons = conn.execute(
            """
            SELECT t.stopped_by, COUNT(*) AS times
            FROM traces t WHERE t.created_at >= ?
            """ + trace_owner_condition + " GROUP BY t.stopped_by ORDER BY times DESC",
            (since, *trace_owner_params),
        ).fetchall()

        failed = conn.execute(
            """
            SELECT COUNT(*) AS bad_calls FROM trace_events e
            WHERE e.event IN ('tool_call', 'observation_received')
              AND e.detail LIKE '%工具执行失败%' AND e.created_at >= ?
            """ + event_owner_sql,
            (since, *event_owner_params),
        ).fetchone()

        classifications = conn.execute(
            """
            SELECT e.classification, COUNT(*) AS times
            FROM trace_events e
            WHERE e.event = 'progress_evaluated'
              AND e.classification IS NOT NULL AND e.created_at >= ?
            """ + event_owner_sql + " GROUP BY e.classification ORDER BY times DESC",
            (since, *event_owner_params),
        ).fetchall()

        decisions = conn.execute(
            """
            SELECT e.decision, COUNT(*) AS times
            FROM trace_events e
            WHERE e.event = 'loop_decision'
              AND e.decision IS NOT NULL AND e.created_at >= ?
            """ + event_owner_sql + " GROUP BY e.decision ORDER BY times DESC",
            (since, *event_owner_params),
        ).fetchall()

        latency_traces = conn.execute(
            "SELECT id, seconds, queue_wait_seconds, context_json "
            "FROM traces t WHERE t.created_at >= ?" + trace_owner_condition,
            (since, *trace_owner_params),
        ).fetchall()
        latency_events = conn.execute(
            "SELECT trace_id, event, tool, detail, seconds "
            "FROM trace_events e WHERE e.created_at >= ?" + event_owner_sql +
            " ORDER BY e.id",
            (since, *event_owner_params),
        ).fetchall()

        events_by_trace = {}
        model_by_stage = {}
        tool_by_name = {}
        model_values = []
        tool_values = []
        for event_row in latency_events:
            if event_row["seconds"] is None:
                continue
            value = max(0.0, float(event_row["seconds"]))
            payload = _event_payload(event_row["detail"])
            if event_row["event"] == "model_call":
                model_values.append(value)
                stage = str(payload.get("stage") or "unknown")
                model_by_stage.setdefault(stage, []).append(value)
            elif event_row["event"] in ("observation_received", "tool_call"):
                tool_values.append(value)
                tool = str(event_row["tool"] or payload.get("name") or "unknown")
                tool_by_name.setdefault(tool, []).append(value)
            events_by_trace.setdefault(event_row["trace_id"], []).append(event_row)

        e2e_values = [row["seconds"] for row in latency_traces]
        queue_values = [row["queue_wait_seconds"] for row in latency_traces]
        context_values = [
            _context_seconds(row["context_json"]) for row in latency_traces
        ]
        critical_values = [
            _critical_path_seconds(
                events_by_trace.get(row["id"], []),
                _context_seconds(row["context_json"]),
            )
            for row in latency_traces
        ]
        summary_data = dict(summary) if summary else {}
        summary_data["p50_seconds"] = _latency_summary(e2e_values)["p50"]
        summary_data["p95_seconds"] = _latency_summary(e2e_values)["p95"]
        summary_data["p99_seconds"] = _latency_summary(e2e_values)["p99"]

        return {
            "days": days,
            "summary": summary_data,
            "latency": {
                "e2e_seconds": _latency_summary(e2e_values),
                "queue_wait_seconds": _latency_summary(queue_values),
                "context_seconds": _latency_summary(context_values),
                "model_seconds": _latency_summary(model_values),
                "tool_seconds": _latency_summary(tool_values),
                "critical_path_seconds": _latency_summary(critical_values),
            },
            "stage_latency": {
                "model": {
                    stage: _latency_summary(values)
                    for stage, values in sorted(model_by_stage.items())
                },
                "context": _latency_summary(context_values),
                "tool": {
                    tool: _latency_summary(values)
                    for tool, values in sorted(tool_by_name.items())
                },
            },
            "tool_calls": [dict(t) for t in tools],
            "stopped_by": [dict(r) for r in reasons],
            "failed_tool_calls": (failed["bad_calls"] if failed else 0),
            "progress_classifications": [dict(row) for row in classifications],
            "loop_decisions": [dict(row) for row in decisions],
        }
    finally:
        conn.close()


def cleanup_old(days=None, *, error_days=None, slow_days=None, important_days=None):
    """按保留级别清理 Trace，并保证不会留下孤立事件。"""
    init_db()
    days = config.TRACE_RETENTION_DAYS if days is None else days
    error_days = (
        config.TRACE_ERROR_RETENTION_DAYS if error_days is None else error_days
    )
    slow_days = config.TRACE_SLOW_RETENTION_DAYS if slow_days is None else slow_days
    important_days = (
        config.TRACE_IMPORTANT_RETENTION_DAYS
        if important_days is None else important_days
    )
    now = datetime.now()
    policies = {
        "normal": days,
        "error": error_days,
        "slow": slow_days,
        "important": important_days,
    }
    conn = _connect()
    try:
        with conn:
            conditions = []
            params = []
            for retention_class, keep_days in policies.items():
                deadline = (now - timedelta(days=max(0, keep_days))).strftime(
                    "%Y-%m-%d %H:%M:%S"
                )
                conditions.append(
                    "COALESCE(retention_class, 'normal') = ? AND created_at < ?"
                )
                params.extend((retention_class, deadline))
            stale = conn.execute(
                "SELECT id FROM traces WHERE " + " OR ".join(
                    f"({condition})" for condition in conditions
                ),
                params,
            ).fetchall()
            stale_ids = [row[0] for row in stale]
            deleted = 0
            if stale_ids:
                placeholders = ",".join("?" for _ in stale_ids)
                conn.execute(
                    f"DELETE FROM trace_events WHERE trace_id IN ({placeholders})",
                    stale_ids,
                )
                cur = conn.execute(
                    f"DELETE FROM traces WHERE id IN ({placeholders})",
                    stale_ids,
                )
                deleted = cur.rowcount
            conn.execute(
                "DELETE FROM trace_events "
                "WHERE trace_id NOT IN (SELECT id FROM traces)"
            )
        return deleted
    finally:
        conn.close()


if __name__ == "__main__":
    init_db()
    print("trace 表已就绪  库文件：", DB_FILE)
