"""RunState 的 SQLite checkpoint 存储。"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from datetime import datetime
from pathlib import Path

import config
from contracts import RunState, TaskLedger, TaskLedgerEvent, ToolAction, ToolObservation

PROJECT_DIR = Path(__file__).parent.resolve()
DB_FILE = (PROJECT_DIR / config.DB_PATH).resolve()
CHECKPOINT_VERSION = 1
TASK_LEDGER_VERSION = 1


class CheckpointError(Exception):
    """Checkpoint 读写失败。"""


class WorkerQuotaExceeded(CheckpointError):
    """worker job 触发了 owner/session 的持久化配额。"""

    def __init__(self, scope_type: str, scope_id: str, limit_name: str, limit: int, current: int):
        super().__init__(
            f"{scope_type} {scope_id} 的 {limit_name} 配额已满："
            f"{current}/{limit}"
        )
        self.scope_type = scope_type
        self.scope_id = scope_id
        self.limit_name = limit_name
        self.limit = limit
        self.current = current


class CheckpointVersionError(CheckpointError):
    """数据库快照版本与当前代码不兼容。"""

    def __init__(self, run_id: str, version: int, raw_state: str):
        super().__init__(
            f"运行 {run_id} 的 checkpoint 版本 {version} 不受支持，"
            f"当前版本是 {CHECKPOINT_VERSION}"
        )
        self.run_id = run_id
        self.version = version
        self.raw_state = raw_state


class CheckpointConflictError(CheckpointError):
    """Checkpoint 的 state_version 已被其他 writer 推进。"""

    def __init__(self, run_id: str, expected_state_version: int, actual_state_version: int | None):
        super().__init__(
            f"运行 {run_id} 的 state_version 已变化："
            f"期望 {expected_state_version}，实际 {actual_state_version}"
        )
        self.run_id = run_id
        self.expected_state_version = expected_state_version
        self.actual_state_version = actual_state_version


class LeaseConflictError(CheckpointError):
    """运行仍被其他 worker 持有恢复租约。"""

    def __init__(self, run_id: str, owner_id: str):
        super().__init__(f"运行 {run_id} 已被 worker {owner_id} 持有")
        self.run_id = run_id
        self.owner_id = owner_id


class LeaseLostError(CheckpointError):
    """当前 worker 的租约已经失效，禁止继续提交运行状态。"""

    def __init__(self, run_id: str, owner_id: str):
        super().__init__(f"运行 {run_id} 的 worker {owner_id} 未能续租")
        self.run_id = run_id
        self.owner_id = owner_id


class RunCancelledError(CheckpointError):
    """运行收到取消请求，禁止继续发起模型或工具动作。"""

    def __init__(self, run_id: str, reason: str = "user_requested"):
        super().__init__(f"运行 {run_id} 已取消：{reason}")
        self.run_id = run_id
        self.reason = reason


class OperationConflictError(CheckpointError):
    """operation_id 已属于另一个 run，禁止跨运行回放或覆盖。"""

    def __init__(self, operation_id: str, expected_run_id: str, actual_run_id: str):
        super().__init__(
            f"operation {operation_id} 属于运行 {actual_run_id}，"
            f"不能在运行 {expected_run_id} 中使用"
        )
        self.operation_id = operation_id
        self.expected_run_id = expected_run_id
        self.actual_run_id = actual_run_id


class TaskLedgerVersionError(CheckpointError):
    """独立 Task Ledger 快照版本与当前代码不兼容。"""

    def __init__(self, run_id: str, version: int, raw_ledger: str):
        super().__init__(
            f"运行 {run_id} 的 Task Ledger 版本 {version} 不受支持，"
            f"当前版本是 {TASK_LEDGER_VERSION}"
        )
        self.run_id = run_id
        self.version = version
        self.raw_ledger = raw_ledger


def _connect():
    DB_FILE.parent.mkdir(parents=True, exist_ok=True)
    try:
        conn = sqlite3.connect(str(DB_FILE), timeout=5)
    except sqlite3.Error as err:
        raise CheckpointError(f"打不开 checkpoint 数据库：{err}") from err
    conn.row_factory = sqlite3.Row
    return conn


def _add_column_if_missing(conn, table: str, column: str, definition: str) -> None:
    """并发冷启动时允许另一个连接先完成同一列迁移。"""
    columns = {
        row["name"] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()
    }
    if column in columns:
        return
    try:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
    except sqlite3.OperationalError as err:
        if "duplicate column name" not in str(err).lower():
            raise


def init_db() -> None:
    conn = _connect()
    try:
        with conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS run_checkpoints (
                    run_id TEXT PRIMARY KEY,
                    session_id TEXT,
                    version INTEGER NOT NULL,
                    status TEXT NOT NULL,
                    state_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            _add_column_if_missing(
                conn, "run_checkpoints", "state_version",
                "INTEGER NOT NULL DEFAULT 0",
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS run_leases (
                    run_id TEXT PRIMARY KEY,
                    owner_id TEXT NOT NULL,
                    expires_at REAL NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS run_controls (
                    run_id TEXT PRIMARY KEY,
                    cancel_requested INTEGER NOT NULL DEFAULT 0,
                    cancel_reason TEXT NOT NULL DEFAULT '',
                    requested_by TEXT NOT NULL DEFAULT '',
                    requested_at TEXT,
                    updated_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS worker_jobs (
                    job_id TEXT PRIMARY KEY,
                    run_id TEXT,
                    session_id TEXT,
                    owner_id TEXT,
                    kind TEXT NOT NULL,
                    priority INTEGER NOT NULL DEFAULT 0,
                    payload_version INTEGER NOT NULL DEFAULT 1,
                    payload_json TEXT NOT NULL,
                    status TEXT NOT NULL,
                    attempt INTEGER NOT NULL DEFAULT 0,
                    worker_id TEXT,
                    lease_expires_at REAL,
                    cancel_requested INTEGER NOT NULL DEFAULT 0,
                    cancel_reason TEXT NOT NULL DEFAULT '',
                    cancel_requested_by TEXT NOT NULL DEFAULT '',
                    result_json TEXT,
                    error TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            _add_column_if_missing(
                conn, "worker_jobs", "cancel_reason", "TEXT NOT NULL DEFAULT ''",
            )
            _add_column_if_missing(
                conn, "worker_jobs", "cancel_requested_by", "TEXT NOT NULL DEFAULT ''",
            )
            _add_column_if_missing(
                conn, "worker_jobs", "priority", "INTEGER NOT NULL DEFAULT 0",
            )
            _add_column_if_missing(
                conn, "worker_jobs", "payload_version", "INTEGER NOT NULL DEFAULT 1",
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_worker_jobs_claim "
                "ON worker_jobs(status, created_at)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_worker_jobs_run "
                "ON worker_jobs(run_id, updated_at)"
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS worker_job_owner_state (
                    owner_key TEXT PRIMARY KEY,
                    last_claim_at REAL NOT NULL DEFAULT 0,
                    dispatch_count INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS worker_job_policies (
                    scope_type TEXT NOT NULL,
                    scope_id TEXT NOT NULL,
                    weight INTEGER NOT NULL DEFAULT 1,
                    max_inflight INTEGER NOT NULL DEFAULT 0,
                    max_active INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY(scope_type, scope_id)
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS worker_job_policy_events (
                    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    scope_type TEXT NOT NULL,
                    scope_id TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    previous_json TEXT,
                    current_json TEXT,
                    actor_id TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_worker_job_policy_events_scope "
                "ON worker_job_policy_events(scope_type, scope_id, event_id)"
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS worker_job_events (
                    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    job_id TEXT NOT NULL,
                    run_id TEXT,
                    attempt INTEGER NOT NULL DEFAULT 0,
                    worker_id TEXT NOT NULL DEFAULT '',
                    event_type TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
                """
            )
            _add_column_if_missing(
                conn, "worker_job_events", "attempt", "INTEGER NOT NULL DEFAULT 0",
            )
            _add_column_if_missing(
                conn, "worker_job_events", "worker_id", "TEXT NOT NULL DEFAULT ''",
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_worker_job_events_job "
                "ON worker_job_events(job_id, event_id)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_run_checkpoints_session "
                "ON run_checkpoints(session_id, updated_at)"
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS operation_records (
                    operation_id TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL,
                    action_id TEXT NOT NULL,
                    tool TEXT NOT NULL,
                    status TEXT NOT NULL,
                    observation_json TEXT,
                    updated_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS task_ledgers (
                    run_id TEXT PRIMARY KEY,
                    task_id TEXT NOT NULL,
                    ledger_version INTEGER NOT NULL,
                    state_version INTEGER NOT NULL,
                    status TEXT NOT NULL,
                    ledger_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_task_ledgers_task "
                "ON task_ledgers(task_id, updated_at)"
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS task_ledger_events (
                    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id TEXT NOT NULL,
                    task_id TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    state_version INTEGER NOT NULL,
                    ledger_version INTEGER NOT NULL,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    UNIQUE(run_id, state_version, ledger_version, event_type)
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_task_ledger_events_run "
                "ON task_ledger_events(run_id, event_id)"
            )
    except sqlite3.Error as err:
        raise CheckpointError(f"初始化 checkpoint 数据库失败：{err}") from err
    finally:
        conn.close()


def _ledger_event_type(
    ledger: TaskLedger, *, existing: bool, previous_status: str | None = None
) -> str:
    if not existing:
        return "created"
    if previous_status == "paused" and ledger.status == "running":
        return "resumed"
    if ledger.status == "paused":
        return "paused"
    if ledger.status == "completed":
        return "completed"
    if ledger.status == "failed":
        return "failed"
    if ledger.next_action == "replan":
        return "replanned"
    return "updated"


def _ledger_event_payload(ledger: TaskLedger) -> dict:
    return {
        "status": ledger.status,
        "next_action": ledger.next_action,
        "current_step_id": ledger.current_step_id,
        "steps": [{"id": step.id, "status": step.status} for step in ledger.steps],
        "evidence_count": len(ledger.evidence),
        "error_count": len(ledger.errors),
    }


def _insert_task_ledger_event_conn(
    conn,
    ledger: TaskLedger,
    *,
    event_type: str,
    state_version: int | None = None,
) -> None:
    event = TaskLedgerEvent(
        run_id=ledger.run_id,
        task_id=ledger.task_id,
        event_type=event_type,
        state_version=ledger.state_version if state_version is None else state_version,
        ledger_version=TASK_LEDGER_VERSION,
        payload=_ledger_event_payload(ledger),
    )
    conn.execute(
        """
        INSERT OR IGNORE INTO task_ledger_events
            (run_id, task_id, event_type, state_version, ledger_version, payload_json, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            event.run_id, event.task_id, event.event_type, event.state_version,
            event.ledger_version, event.to_json(), datetime.now().isoformat(),
        ),
    )


def _upsert_task_ledger_conn(
    conn, ledger: TaskLedger
) -> tuple[bool, bool, str | None]:
    if not ledger.run_id:
        raise CheckpointError("Task Ledger 必须带 run_id 才能持久化")
    previous = conn.execute(
        "SELECT state_version, status, ledger_json FROM task_ledgers WHERE run_id = ?",
        (ledger.run_id,),
    ).fetchone()
    existed = previous is not None
    previous_status = previous["status"] if previous is not None else None
    changed = not existed or (
        previous["state_version"] != ledger.state_version
        or previous["ledger_json"] != ledger.to_json()
    )
    conn.execute(
        """
        INSERT INTO task_ledgers
            (run_id, task_id, ledger_version, state_version, status, ledger_json, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(run_id) DO UPDATE SET
            task_id=excluded.task_id,
            ledger_version=excluded.ledger_version,
            state_version=excluded.state_version,
            status=excluded.status,
            ledger_json=excluded.ledger_json,
            updated_at=excluded.updated_at
        """,
        (
            ledger.run_id,
            ledger.task_id,
            TASK_LEDGER_VERSION,
            ledger.state_version,
            ledger.status,
            ledger.to_json(),
            datetime.now().isoformat(),
        ),
    )
    return changed, existed, previous_status


def save_checkpoint(
    state: RunState,
    *,
    expected_state_version: int | None = None,
    lease_owner: str | None = None,
) -> None:
    if not isinstance(state, RunState):
        state = RunState.model_validate(state)
    init_db()
    conn = _connect()
    try:
        if lease_owner is not None:
            conn.execute("BEGIN IMMEDIATE")
            _assert_lease_owner_conn(conn, state.run_id, lease_owner)
        with conn:
            now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            if expected_state_version is None:
                conn.execute(
                    """
                    INSERT INTO run_checkpoints
                        (run_id, session_id, version, state_version, status, state_json, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(run_id) DO UPDATE SET
                        session_id=excluded.session_id,
                        version=excluded.version,
                        state_version=excluded.state_version,
                        status=excluded.status,
                        state_json=excluded.state_json,
                        updated_at=excluded.updated_at
                    """,
                    (
                        state.run_id, state.session_id, CHECKPOINT_VERSION, state.state_version,
                        state.status, state.to_json(), now,
                    ),
                )
            else:
                cursor = conn.execute(
                    """
                    UPDATE run_checkpoints
                    SET session_id = ?, version = ?, state_version = ?, status = ?,
                        state_json = ?, updated_at = ?
                    WHERE run_id = ? AND state_version = ?
                    """,
                    (
                        state.session_id, CHECKPOINT_VERSION, state.state_version, state.status,
                        state.to_json(), now, state.run_id, expected_state_version,
                    ),
                )
                if cursor.rowcount != 1:
                    row = conn.execute(
                        "SELECT state_version FROM run_checkpoints WHERE run_id = ?",
                        (state.run_id,),
                    ).fetchone()
                    raise CheckpointConflictError(
                        state.run_id,
                        expected_state_version,
                        row["state_version"] if row else None,
                    )
            if state.task_ledger is not None:
                changed, existed, previous_status = _upsert_task_ledger_conn(
                    conn, state.task_ledger
                )
                if changed:
                    _insert_task_ledger_event_conn(
                        conn,
                        state.task_ledger,
                        event_type=_ledger_event_type(
                            state.task_ledger,
                            existing=existed,
                            previous_status=previous_status,
                        ),
                        state_version=state.state_version,
                    )
    except sqlite3.Error as err:
        raise CheckpointError(f"保存 checkpoint 失败：{err}") from err
    finally:
        conn.close()


def save_task_ledger(
    ledger: TaskLedger,
    *,
    expected_state_version: int | None = None,
    lease_owner: str | None = None,
) -> None:
    """独立保存 Task Ledger；expected_state_version 提供账本级 CAS。"""
    if not isinstance(ledger, TaskLedger):
        ledger = TaskLedger.model_validate(ledger)
    init_db()
    conn = _connect()
    try:
        if lease_owner is not None:
            conn.execute("BEGIN IMMEDIATE")
            _assert_lease_owner_conn(conn, ledger.run_id, lease_owner)
        with conn:
            if expected_state_version is None:
                changed, existed, previous_status = _upsert_task_ledger_conn(conn, ledger)
                if changed:
                    _insert_task_ledger_event_conn(
                        conn,
                        ledger,
                        event_type=_ledger_event_type(
                            ledger, existing=existed, previous_status=previous_status
                        ),
                    )
                return
            previous = conn.execute(
                "SELECT status FROM task_ledgers WHERE run_id = ?",
                (ledger.run_id,),
            ).fetchone()
            cursor = conn.execute(
                """
                UPDATE task_ledgers
                SET task_id = ?, ledger_version = ?, state_version = ?, status = ?,
                    ledger_json = ?, updated_at = ?
                WHERE run_id = ? AND state_version = ?
                """,
                (
                    ledger.task_id,
                    TASK_LEDGER_VERSION,
                    ledger.state_version,
                    ledger.status,
                    ledger.to_json(),
                    datetime.now().isoformat(),
                    ledger.run_id,
                    expected_state_version,
                ),
            )
            if cursor.rowcount != 1:
                row = conn.execute(
                    "SELECT state_version FROM task_ledgers WHERE run_id = ?",
                    (ledger.run_id,),
                ).fetchone()
                raise CheckpointConflictError(
                    ledger.run_id,
                    expected_state_version,
                    row["state_version"] if row else None,
                )
            _insert_task_ledger_event_conn(
                conn,
                ledger,
                event_type=_ledger_event_type(
                    ledger,
                    existing=previous is not None,
                    previous_status=previous["status"] if previous is not None else None,
                ),
            )
    except CheckpointConflictError:
        raise
    except sqlite3.Error as err:
        raise CheckpointError(f"保存 Task Ledger 失败：{err}") from err
    finally:
        conn.close()


def load_task_ledger(run_id: str) -> TaskLedger | None:
    """读取独立 Task Ledger；checkpoint 中的嵌入副本仍可作为兼容回退。"""
    init_db()
    conn = _connect()
    try:
        row = conn.execute(
            "SELECT ledger_version, state_version, ledger_json "
            "FROM task_ledgers WHERE run_id = ?",
            (run_id,),
        ).fetchone()
    except sqlite3.Error as err:
        raise CheckpointError(f"读取 Task Ledger 失败：{err}") from err
    finally:
        conn.close()
    if row is None:
        return None
    if row["ledger_version"] != TASK_LEDGER_VERSION:
        raise TaskLedgerVersionError(run_id, row["ledger_version"], row["ledger_json"])
    try:
        ledger = TaskLedger.model_validate(json.loads(row["ledger_json"]))
    except (json.JSONDecodeError, ValueError) as err:
        raise CheckpointError(f"Task Ledger 内容损坏：{err}") from err
    if ledger.state_version != row["state_version"]:
        raise CheckpointError(f"运行 {run_id} 的 Task Ledger 版本元数据与快照不一致")
    return ledger


def delete_task_ledger(run_id: str) -> bool:
    init_db()
    conn = _connect()
    try:
        with conn:
            cursor = conn.execute("DELETE FROM task_ledgers WHERE run_id = ?", (run_id,))
            conn.execute("DELETE FROM task_ledger_events WHERE run_id = ?", (run_id,))
        return cursor.rowcount == 1
    except sqlite3.Error as err:
        raise CheckpointError(f"删除 Task Ledger 失败：{err}") from err
    finally:
        conn.close()


def load_task_ledger_events(
    run_id: str, *, after_event_id: int | None = None
) -> list[TaskLedgerEvent]:
    """按 event_id 增量读取账本事件，正文只保留紧凑状态摘要。"""
    init_db()
    conn = _connect()
    try:
        query = (
            "SELECT event_id, run_id, task_id, event_type, state_version, "
            "ledger_version, payload_json FROM task_ledger_events WHERE run_id = ?"
        )
        params: list[object] = [run_id]
        if after_event_id is not None:
            query += " AND event_id > ?"
            params.append(after_event_id)
        query += " ORDER BY event_id"
        rows = conn.execute(query, params).fetchall()
    except sqlite3.Error as err:
        raise CheckpointError(f"读取 Task Ledger 事件失败：{err}") from err
    finally:
        conn.close()
    events: list[TaskLedgerEvent] = []
    for row in rows:
        try:
            raw = json.loads(row["payload_json"])
            event = TaskLedgerEvent.model_validate(raw)
            if event.event_id != row["event_id"]:
                event.event_id = row["event_id"]
            events.append(event)
        except (json.JSONDecodeError, ValueError) as err:
            raise CheckpointError(f"Task Ledger 事件内容损坏：{err}") from err
    return events


def load_latest_task_ledger_event_for_session(
    session_id: str,
) -> TaskLedgerEvent | None:
    """读取会话最新的紧凑账本事件，不暴露完整账本正文。"""
    init_db()
    conn = _connect()
    try:
        row = conn.execute(
            """
            SELECT event_id, run_id, task_id, event_type, state_version,
                   ledger_version, payload_json
            FROM task_ledger_events
            WHERE run_id IN (
                SELECT run_id FROM run_checkpoints WHERE session_id = ?
            )
            ORDER BY event_id DESC
            LIMIT 1
            """,
            (session_id,),
        ).fetchone()
    except sqlite3.Error as err:
        raise CheckpointError(f"读取会话最新 Task Ledger 事件失败：{err}") from err
    finally:
        conn.close()
    if row is None:
        return None
    try:
        event = TaskLedgerEvent.model_validate(json.loads(row["payload_json"]))
        event.event_id = row["event_id"]
        return event
    except (json.JSONDecodeError, ValueError) as err:
        raise CheckpointError(f"Task Ledger 事件内容损坏：{err}") from err


def load_checkpoint(run_id: str) -> RunState | None:
    init_db()
    conn = _connect()
    try:
        row = conn.execute(
            "SELECT version, state_version, state_json FROM run_checkpoints WHERE run_id = ?", (run_id,)
        ).fetchone()
    except sqlite3.Error as err:
        raise CheckpointError(f"读取 checkpoint 失败：{err}") from err
    finally:
        conn.close()
    if row is None:
        return None
    if row["version"] != CHECKPOINT_VERSION:
        raise CheckpointVersionError(run_id, row["version"], row["state_json"])
    try:
        state = RunState.model_validate(json.loads(row["state_json"]))
        if state.state_version != row["state_version"]:
            raise CheckpointError(
                f"运行 {run_id} 的 state_version 元数据与快照不一致"
            )
        return state
    except (json.JSONDecodeError, ValueError) as err:
        raise CheckpointError(f"checkpoint 内容损坏：{err}") from err


def load_latest_paused_checkpoint(session_id: str) -> RunState | None:
    """返回会话最新的 paused checkpoint，供刷新后的 UI 水合恢复状态。"""
    init_db()
    conn = _connect()
    try:
        row = conn.execute(
            """
            SELECT run_id FROM run_checkpoints
            WHERE session_id = ? AND status = 'paused'
            ORDER BY updated_at DESC, state_version DESC, run_id DESC
            LIMIT 1
            """,
            (session_id,),
        ).fetchone()
    except sqlite3.Error as err:
        raise CheckpointError(f"查询暂停 checkpoint 失败：{err}") from err
    finally:
        conn.close()
    return load_checkpoint(row["run_id"]) if row is not None else None


def record_operation_started(
    run_id: str,
    action: ToolAction,
    *,
    lease_owner: str | None = None,
) -> None:
    """在外部副作用前登记 started，崩溃后可识别未知结果窗口。"""
    init_db()
    conn = _connect()
    try:
        if lease_owner is not None:
            conn.execute("BEGIN IMMEDIATE")
            _assert_lease_owner_conn(conn, run_id, lease_owner)
        with conn:
            existing = conn.execute(
                "SELECT run_id, status FROM operation_records WHERE operation_id = ?",
                (action.operation_id,),
            ).fetchone()
            if existing is not None and existing["run_id"] != run_id:
                raise OperationConflictError(
                    action.operation_id, run_id, existing["run_id"]
                )
            # 成功是终态。重复恢复/重试不能把它降级成 started，避免再次执行
            # 已确认的外部副作用；failed 则允许以同一 operation_id 开始一次重试。
            conn.execute(
                """
                INSERT INTO operation_records
                    (operation_id, run_id, action_id, tool, status, observation_json, updated_at)
                VALUES (?, ?, ?, ?, 'started', NULL, ?)
                ON CONFLICT(operation_id) DO UPDATE SET
                    action_id=excluded.action_id, tool=excluded.tool,
                    status='started', observation_json=NULL, updated_at=excluded.updated_at
                WHERE operation_records.status != 'succeeded'
                """,
                (action.operation_id, run_id, action.id, action.name, datetime.now().isoformat()),
            )
    except OperationConflictError:
        raise
    except sqlite3.Error as err:
        raise CheckpointError(f"记录 operation started 失败：{err}") from err
    finally:
        conn.close()


def record_operation_observation(
    run_id: str,
    observation: ToolObservation,
    *,
    lease_owner: str | None = None,
) -> None:
    """保存工具结果，使恢复时可以回放已确认的外部副作用。"""
    if not observation.operation_id:
        return
    init_db()
    conn = _connect()
    status = "unknown" if observation.effect_status == "unknown" else ("succeeded" if observation.ok else "failed")
    try:
        if lease_owner is not None:
            conn.execute("BEGIN IMMEDIATE")
            _assert_lease_owner_conn(conn, run_id, lease_owner)
        with conn:
            existing = conn.execute(
                "SELECT run_id, status FROM operation_records WHERE operation_id = ?",
                (observation.operation_id,),
            ).fetchone()
            if existing is not None and existing["run_id"] != run_id:
                raise OperationConflictError(
                    observation.operation_id, run_id, existing["run_id"]
                )
            # succeeded 是单调终态，旧 worker 的迟到失败结果不能覆盖它；
            # failed -> succeeded 则允许，因为重试可能已经真正成功。
            conn.execute(
                """
                INSERT INTO operation_records
                    (operation_id, run_id, action_id, tool, status, observation_json, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(operation_id) DO UPDATE SET
                    status=excluded.status, observation_json=excluded.observation_json,
                    updated_at=excluded.updated_at
                WHERE operation_records.status != 'succeeded'
                """,
                (
                    observation.operation_id, run_id, observation.action_id, observation.tool,
                    status, observation.to_json(), datetime.now().isoformat(),
                ),
            )
    except OperationConflictError:
        raise
    except sqlite3.Error as err:
        raise CheckpointError(f"记录 operation 结果失败：{err}") from err
    finally:
        conn.close()


def load_operation(operation_id: str, *, run_id: str | None = None) -> dict | None:
    """查询 operation ledger；返回 started/succeeded/failed/unknown 和观察。"""
    init_db()
    conn = _connect()
    try:
        row = conn.execute(
            """
            SELECT operation_id, run_id, action_id, tool, status, observation_json, updated_at
            FROM operation_records WHERE operation_id = ?
            """,
            (operation_id,),
        ).fetchone()
    except sqlite3.Error as err:
        raise CheckpointError(f"查询 operation 失败：{err}") from err
    finally:
        conn.close()
    if row is None:
        return None
    result = dict(row)
    if run_id is not None and result["run_id"] != run_id:
        raise OperationConflictError(operation_id, run_id, result["run_id"])
    if result["observation_json"]:
        try:
            result["observation"] = ToolObservation.model_validate(
                json.loads(result["observation_json"])
            )
        except (json.JSONDecodeError, ValueError) as err:
            raise CheckpointError(f"operation 结果损坏：{err}") from err
    else:
        result["observation"] = None
    return result


def delete_checkpoint(run_id: str) -> bool:
    init_db()
    conn = _connect()
    try:
        with conn:
            cursor = conn.execute(
                "DELETE FROM run_checkpoints WHERE run_id = ?", (run_id,)
            )
        return cursor.rowcount > 0
    except sqlite3.Error as err:
        raise CheckpointError(f"删除 checkpoint 失败：{err}") from err
    finally:
        conn.close()


def acquire_lease(run_id: str, owner_id: str, *, ttl_seconds: int = 30) -> bool:
    """获取运行租约；未过期租约只能由原 owner 续租。"""
    if ttl_seconds < 1:
        raise ValueError("ttl_seconds 必须 >= 1")
    init_db()
    conn = _connect()
    now = time.time()
    try:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT owner_id, expires_at FROM run_leases WHERE run_id = ?", (run_id,)
        ).fetchone()
        if row is not None and row["expires_at"] > now and row["owner_id"] != owner_id:
            conn.rollback()
            raise LeaseConflictError(run_id, row["owner_id"])
        conn.execute(
            """
            INSERT INTO run_leases(run_id, owner_id, expires_at, updated_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(run_id) DO UPDATE SET
                owner_id=excluded.owner_id,
                expires_at=excluded.expires_at,
                updated_at=excluded.updated_at
            """,
            (run_id, owner_id, now + ttl_seconds, datetime.now().isoformat()),
        )
        conn.commit()
        return True
    except sqlite3.Error as err:
        conn.rollback()
        raise CheckpointError(f"获取 checkpoint 租约失败：{err}") from err
    finally:
        conn.close()


def renew_lease(run_id: str, owner_id: str, *, ttl_seconds: int = 30) -> bool:
    if ttl_seconds < 1:
        raise ValueError("ttl_seconds 必须 >= 1")
    init_db()
    conn = _connect()
    try:
        with conn:
            cursor = conn.execute(
                """
                UPDATE run_leases SET expires_at = ?, updated_at = ?
                WHERE run_id = ? AND owner_id = ? AND expires_at > ?
                """,
                (time.time() + ttl_seconds, datetime.now().isoformat(), run_id, owner_id, time.time()),
            )
        return cursor.rowcount == 1
    except sqlite3.Error as err:
        raise CheckpointError(f"续租 checkpoint 失败：{err}") from err
    finally:
        conn.close()


def release_lease(run_id: str, owner_id: str) -> bool:
    init_db()
    conn = _connect()
    try:
        with conn:
            cursor = conn.execute(
                "DELETE FROM run_leases WHERE run_id = ? AND owner_id = ?",
                (run_id, owner_id),
            )
        return cursor.rowcount == 1
    except sqlite3.Error as err:
        raise CheckpointError(f"释放 checkpoint 租约失败：{err}") from err
    finally:
        conn.close()


def _assert_lease_owner_conn(conn, run_id: str, owner_id: str) -> None:
    """在持有 SQLite 写事务时校验 owner，阻止旧 worker 迟到写入。"""
    row = conn.execute(
        "SELECT owner_id, expires_at FROM run_leases WHERE run_id = ?",
        (run_id,),
    ).fetchone()
    if row is None or row["owner_id"] != owner_id or row["expires_at"] <= time.time():
        raise LeaseLostError(run_id, owner_id)


def assert_lease_owner(run_id: str, owner_id: str) -> None:
    """检查当前 worker 是否仍持有未过期租约。"""
    init_db()
    conn = _connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        _assert_lease_owner_conn(conn, run_id, owner_id)
        conn.rollback()
    except LeaseLostError:
        conn.rollback()
        raise
    except sqlite3.Error as err:
        conn.rollback()
        raise CheckpointError(f"检查 checkpoint 租约失败：{err}") from err
    finally:
        conn.close()


def request_run_cancel(
    run_id: str,
    *,
    reason: str = "user_requested",
    requested_by: str = "",
) -> None:
    """写入幂等取消请求；worker 在模型/工具边界消费它。"""
    init_db()
    conn = _connect()
    now = datetime.now().isoformat()
    try:
        with conn:
            conn.execute(
                """
                INSERT INTO run_controls
                    (run_id, cancel_requested, cancel_reason, requested_by, requested_at, updated_at)
                VALUES (?, 1, ?, ?, ?, ?)
                ON CONFLICT(run_id) DO UPDATE SET
                    cancel_requested=1,
                    cancel_reason=excluded.cancel_reason,
                    requested_by=excluded.requested_by,
                    requested_at=excluded.requested_at,
                    updated_at=excluded.updated_at
                """,
                (run_id, reason or "user_requested", requested_by or "", now, now),
            )
    except sqlite3.Error as err:
        raise CheckpointError(f"写入运行取消请求失败：{err}") from err
    finally:
        conn.close()


def load_run_control(run_id: str) -> dict:
    """读取运行控制面；正文不含用户输入和工具结果。"""
    init_db()
    conn = _connect()
    try:
        row = conn.execute(
            """
            SELECT cancel_requested, cancel_reason, requested_by, requested_at, updated_at
            FROM run_controls WHERE run_id = ?
            """,
            (run_id,),
        ).fetchone()
    except sqlite3.Error as err:
        raise CheckpointError(f"读取运行控制状态失败：{err}") from err
    finally:
        conn.close()
    if row is None:
        return {
            "cancel_requested": False,
            "cancel_reason": "",
            "requested_by": "",
            "requested_at": None,
            "updated_at": None,
        }
    return {
        "cancel_requested": bool(row["cancel_requested"]),
        "cancel_reason": row["cancel_reason"] or "",
        "requested_by": row["requested_by"] or "",
        "requested_at": row["requested_at"],
        "updated_at": row["updated_at"],
    }


def _worker_job_from_row(row) -> dict:
    try:
        payload = json.loads(row["payload_json"])
        result = json.loads(row["result_json"]) if row["result_json"] else None
    except (json.JSONDecodeError, TypeError) as err:
        raise CheckpointError(f"worker job 内容损坏：{err}") from err
    return {
        "job_id": row["job_id"],
        "run_id": row["run_id"] or "",
        "session_id": row["session_id"] or "",
        "owner_id": row["owner_id"] or "",
        "kind": row["kind"],
        "priority": int(row["priority"] or 0),
        "payload_version": int(row["payload_version"] or 1),
        "payload": payload,
        "status": row["status"],
        "attempt": row["attempt"],
        "worker_id": row["worker_id"] or "",
        "lease_expires_at": row["lease_expires_at"],
        "cancel_requested": bool(row["cancel_requested"]),
        "cancel_reason": row["cancel_reason"] or "",
        "cancel_requested_by": row["cancel_requested_by"] or "",
        "result": result,
        "error": row["error"] or "",
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _record_worker_job_event_conn(
    conn, job_id: str, run_id: str, event_type: str, payload: dict | None = None,
    *, attempt: int = 0, worker_id: str = "",
) -> None:
    payload = dict(payload or {})
    if not worker_id:
        worker_id = str(payload.get("worker_id") or "")
    if not attempt:
        try:
            attempt = int(payload.get("attempt") or 0)
        except (TypeError, ValueError):
            attempt = 0
    conn.execute(
        """
        INSERT INTO worker_job_events(
            job_id, run_id, attempt, worker_id, event_type, payload_json, created_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            job_id,
            run_id or "",
            max(0, attempt),
            worker_id or "",
            event_type,
            json.dumps(payload, ensure_ascii=False, default=str),
            datetime.now().isoformat(),
        ),
    )


def list_worker_job_events(
    job_id: str, *, after_event_id: int = 0, limit: int = 100,
) -> list[dict]:
    """读取任务生命周期事件；只返回紧凑元数据，不返回任务正文。"""
    if limit < 1:
        return []
    init_db()
    conn = _connect()
    try:
        rows = conn.execute(
            """
            SELECT event_id, job_id, run_id, attempt, worker_id,
                   event_type, payload_json, created_at
            FROM worker_job_events
            WHERE job_id = ? AND event_id > ?
            ORDER BY event_id
            LIMIT ?
            """,
            (job_id, max(0, after_event_id), limit),
        ).fetchall()
    except sqlite3.Error as err:
        raise CheckpointError(f"查询 worker job 事件失败：{err}") from err
    finally:
        conn.close()
    events = []
    for row in rows:
        try:
            payload = json.loads(row["payload_json"])
        except (json.JSONDecodeError, TypeError) as err:
            raise CheckpointError(f"worker job 事件内容损坏：{err}") from err
        events.append({
            "event_id": row["event_id"],
            "job_id": row["job_id"],
            "run_id": row["run_id"] or "",
            "attempt": int(row["attempt"] or 0),
            "worker_id": row["worker_id"] or "",
            "event_type": row["event_type"],
            "payload": payload,
            "created_at": row["created_at"],
        })
    return events


_WORKER_POLICY_SCOPES = {"owner", "session"}


def _validate_worker_policy(
    scope_type: str, scope_id: str, weight: int, max_inflight: int, max_active: int,
) -> None:
    if scope_type not in _WORKER_POLICY_SCOPES:
        raise ValueError("worker policy scope_type 必须是 owner 或 session")
    if not scope_id:
        raise ValueError("worker policy scope_id 不能为空")
    if not isinstance(weight, int) or isinstance(weight, bool) or weight < 1:
        raise ValueError("worker policy weight 必须是 >= 1 的整数")
    for name, value in (("max_inflight", max_inflight), ("max_active", max_active)):
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            raise ValueError(f"worker policy {name} 必须是 >= 0 的整数，0 表示不限制")


def set_worker_job_policy(
    scope_type: str,
    scope_id: str,
    *,
    weight: int = 1,
    max_inflight: int = 0,
    max_active: int = 0,
    actor_id: str = "",
) -> dict:
    """设置持久化队列策略；weight 控制同优先级调度，0 配额表示不限制。"""
    _validate_worker_policy(scope_type, scope_id, weight, max_inflight, max_active)
    init_db()
    now = datetime.now().isoformat()
    conn = _connect()
    try:
        with conn:
            previous_row = conn.execute(
                "SELECT weight, max_inflight, max_active, updated_at "
                "FROM worker_job_policies WHERE scope_type = ? AND scope_id = ?",
                (scope_type, scope_id),
            ).fetchone()
            previous = None if previous_row is None else {
                "scope_type": scope_type,
                "scope_id": scope_id,
                "weight": int(previous_row["weight"] or 1),
                "max_inflight": int(previous_row["max_inflight"] or 0),
                "max_active": int(previous_row["max_active"] or 0),
                "updated_at": previous_row["updated_at"],
            }
            conn.execute(
                """
                INSERT INTO worker_job_policies(
                    scope_type, scope_id, weight, max_inflight, max_active, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(scope_type, scope_id) DO UPDATE SET
                    weight = excluded.weight,
                    max_inflight = excluded.max_inflight,
                    max_active = excluded.max_active,
                    updated_at = excluded.updated_at
                """,
                (scope_type, scope_id, weight, max_inflight, max_active, now),
            )
            current = {
                "scope_type": scope_type,
                "scope_id": scope_id,
                "weight": weight,
                "max_inflight": max_inflight,
                "max_active": max_active,
                "updated_at": now,
            }
            _record_worker_job_policy_event_conn(
                conn,
                scope_type,
                scope_id,
                "created" if previous is None else "updated",
                previous,
                current,
                actor_id=actor_id,
                created_at=now,
            )
    except sqlite3.Error as err:
        raise CheckpointError(f"写入 worker job 策略失败：{err}") from err
    finally:
        conn.close()
    return current  # type: ignore[return-value]


def get_worker_job_policy(scope_type: str, scope_id: str) -> dict | None:
    if scope_type not in _WORKER_POLICY_SCOPES or not scope_id:
        return None
    init_db()
    conn = _connect()
    try:
        row = conn.execute(
            "SELECT scope_type, scope_id, weight, max_inflight, max_active, updated_at "
            "FROM worker_job_policies WHERE scope_type = ? AND scope_id = ?",
            (scope_type, scope_id),
        ).fetchone()
    except sqlite3.Error as err:
        raise CheckpointError(f"读取 worker job 策略失败：{err}") from err
    finally:
        conn.close()
    if row is None:
        return None
    return {
        "scope_type": row["scope_type"],
        "scope_id": row["scope_id"],
        "weight": int(row["weight"] or 1),
        "max_inflight": int(row["max_inflight"] or 0),
        "max_active": int(row["max_active"] or 0),
        "updated_at": row["updated_at"],
    }


def clear_worker_job_policy(
    scope_type: str, scope_id: str, *, actor_id: str = "",
) -> bool:
    if scope_type not in _WORKER_POLICY_SCOPES or not scope_id:
        return False
    init_db()
    conn = _connect()
    try:
        with conn:
            previous_row = conn.execute(
                "SELECT weight, max_inflight, max_active, updated_at "
                "FROM worker_job_policies WHERE scope_type = ? AND scope_id = ?",
                (scope_type, scope_id),
            ).fetchone()
            if previous_row is None:
                return False
            previous = {
                "scope_type": scope_type,
                "scope_id": scope_id,
                "weight": int(previous_row["weight"] or 1),
                "max_inflight": int(previous_row["max_inflight"] or 0),
                "max_active": int(previous_row["max_active"] or 0),
                "updated_at": previous_row["updated_at"],
            }
            cursor = conn.execute(
                "DELETE FROM worker_job_policies WHERE scope_type = ? AND scope_id = ?",
                (scope_type, scope_id),
            )
            if cursor.rowcount == 1:
                _record_worker_job_policy_event_conn(
                    conn,
                    scope_type,
                    scope_id,
                    "deleted",
                    previous,
                    None,
                    actor_id=actor_id,
                    created_at=datetime.now().isoformat(),
                )
            return cursor.rowcount == 1
    except sqlite3.Error as err:
        raise CheckpointError(f"删除 worker job 策略失败：{err}") from err
    finally:
        conn.close()


def _record_worker_job_policy_event_conn(
    conn,
    scope_type: str,
    scope_id: str,
    event_type: str,
    previous: dict | None,
    current: dict | None,
    *,
    actor_id: str = "",
    created_at: str | None = None,
) -> None:
    conn.execute(
        """
        INSERT INTO worker_job_policy_events(
            scope_type, scope_id, event_type, previous_json, current_json,
            actor_id, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            scope_type,
            scope_id,
            event_type,
            json.dumps(previous, ensure_ascii=False, sort_keys=True) if previous else None,
            json.dumps(current, ensure_ascii=False, sort_keys=True) if current else None,
            actor_id or "",
            created_at or datetime.now().isoformat(),
        ),
    )


def list_worker_job_policy_events(
    scope_type: str | None = None,
    scope_id: str | None = None,
    *,
    limit: int = 100,
) -> list[dict]:
    """返回策略变更审计；只含配额元数据，不含任务 payload。"""
    if limit < 1:
        return []
    init_db()
    conn = _connect()
    try:
        clauses = []
        params: list[object] = []
        if scope_type is not None:
            clauses.append("scope_type = ?")
            params.append(scope_type)
        if scope_id is not None:
            clauses.append("scope_id = ?")
            params.append(scope_id)
        where = "WHERE " + " AND ".join(clauses) if clauses else ""
        rows = conn.execute(
            "SELECT event_id, scope_type, scope_id, event_type, previous_json, "
            "current_json, actor_id, created_at FROM worker_job_policy_events "
            f"{where} ORDER BY event_id LIMIT ?",
            (*params, limit),
        ).fetchall()
    except sqlite3.Error as err:
        raise CheckpointError(f"读取 worker job 策略审计失败：{err}") from err
    finally:
        conn.close()
    result = []
    for row in rows:
        try:
            previous = json.loads(row["previous_json"]) if row["previous_json"] else None
            current = json.loads(row["current_json"]) if row["current_json"] else None
        except (TypeError, json.JSONDecodeError) as err:
            raise CheckpointError(f"worker job 策略审计内容损坏：{err}") from err
        result.append({
            "event_id": row["event_id"],
            "scope_type": row["scope_type"],
            "scope_id": row["scope_id"],
            "event_type": row["event_type"],
            "previous": previous,
            "current": current,
            "actor_id": row["actor_id"] or "",
            "created_at": row["created_at"],
        })
    return result


def _worker_job_policy_conn(conn, scope_type: str, scope_id: str) -> dict:
    if not scope_id:
        return {"weight": 1, "max_inflight": 0, "max_active": 0, "configured": False}
    row = conn.execute(
        "SELECT weight, max_inflight, max_active FROM worker_job_policies "
        "WHERE scope_type = ? AND scope_id = ?",
        (scope_type, scope_id),
    ).fetchone()
    if row is None:
        return {"weight": 1, "max_inflight": 0, "max_active": 0, "configured": False}
    return {
        "weight": int(row["weight"] or 1),
        "max_inflight": int(row["max_inflight"] or 0),
        "max_active": int(row["max_active"] or 0),
        "configured": True,
    }


def _worker_scope_count_conn(conn, scope_type: str, scope_id: str, *, active: bool) -> int:
    if not scope_id:
        return 0
    column = "owner_id" if scope_type == "owner" else "session_id"
    if active:
        return int(conn.execute(
            f"SELECT COUNT(*) FROM worker_jobs WHERE {column} = ? "
            "AND status = 'running' AND lease_expires_at IS NOT NULL "
            "AND lease_expires_at > ?",
            (scope_id, time.time()),
        ).fetchone()[0])
    return int(conn.execute(
        f"SELECT COUNT(*) FROM worker_jobs WHERE {column} = ? "
        "AND status IN ('queued', 'running')",
        (scope_id,),
    ).fetchone()[0])


def _worker_job_fairness_key(row) -> str:
    """选择持久化调度的长期份额身份；无 owner/session 时退化到单任务。"""
    return row["owner_id"] or row["session_id"] or f"job:{row['job_id']}"


def enqueue_worker_job(
    job_id: str,
    *,
    kind: str,
    payload: dict,
    run_id: str = "",
    session_id: str = "",
    owner_id: str = "",
    priority: int = 0,
    payload_version: int = 1,
) -> dict:
    """持久化一个可重建的任务描述；不保存 Python callable。"""
    if not job_id or not kind:
        raise ValueError("job_id 和 kind 不能为空")
    if not isinstance(payload, dict):
        raise TypeError("worker job payload 必须是 dict")
    if not isinstance(priority, int):
        raise TypeError("worker job priority 必须是 int")
    if payload_version < 1:
        raise ValueError("payload_version 必须 >= 1")
    init_db()
    now = datetime.now().isoformat()
    conn = _connect()
    try:
        with conn:
            for scope_type, scope_id in (("owner", owner_id), ("session", session_id)):
                policy = _worker_job_policy_conn(conn, scope_type, scope_id)
                if policy["max_inflight"]:
                    current = _worker_scope_count_conn(
                        conn, scope_type, scope_id, active=False,
                    )
                    if current >= policy["max_inflight"]:
                        raise WorkerQuotaExceeded(
                            scope_type, scope_id, "max_inflight",
                            policy["max_inflight"], current,
                        )
            conn.execute(
                """
                INSERT INTO worker_jobs(
                    job_id, run_id, session_id, owner_id, kind, priority,
                    payload_version, payload_json,
                    status, attempt, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'queued', 0, ?, ?)
                """,
                (
                    job_id, run_id or "", session_id or "", owner_id or "", kind,
                    priority, payload_version, json.dumps(payload, ensure_ascii=False), now, now,
                ),
            )
            _record_worker_job_event_conn(
                conn, job_id, run_id or "", "queued", {"kind": kind}, attempt=0,
            )
    except sqlite3.IntegrityError as err:
        raise CheckpointError(f"worker job {job_id} 已存在") from err
    except sqlite3.Error as err:
        raise CheckpointError(f"写入 worker job 失败：{err}") from err
    finally:
        conn.close()
    return load_worker_job(job_id)


def load_worker_job(job_id: str) -> dict | None:
    init_db()
    conn = _connect()
    try:
        row = conn.execute(
            "SELECT * FROM worker_jobs WHERE job_id = ?", (job_id,)
        ).fetchone()
    except sqlite3.Error as err:
        raise CheckpointError(f"读取 worker job 失败：{err}") from err
    finally:
        conn.close()
    return _worker_job_from_row(row) if row is not None else None


def list_worker_jobs(*, status: str | None = None, limit: int = 100) -> list[dict]:
    if limit < 1:
        return []
    init_db()
    conn = _connect()
    try:
        if status:
            rows = conn.execute(
                "SELECT * FROM worker_jobs WHERE status = ? "
                "ORDER BY created_at, job_id LIMIT ?",
                (status, limit),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM worker_jobs ORDER BY created_at, job_id LIMIT ?",
                (limit,),
            ).fetchall()
    except sqlite3.Error as err:
        raise CheckpointError(f"查询 worker job 失败：{err}") from err
    finally:
        conn.close()
    return [_worker_job_from_row(row) for row in rows]


def claim_worker_job(worker_id: str, *, ttl_seconds: int = 60) -> dict | None:
    """原子领取最早任务；running 租约过期后允许新 worker 接管。"""
    if not worker_id:
        raise ValueError("worker_id 不能为空")
    if ttl_seconds < 1:
        raise ValueError("ttl_seconds 必须 >= 1")
    init_db()
    now = time.time()
    conn = _connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        rows = conn.execute(
            """
            SELECT * FROM worker_jobs
            WHERE (status = 'queued' AND cancel_requested = 0)
               OR (status = 'running' AND lease_expires_at IS NOT NULL
                   AND lease_expires_at <= ?)
            ORDER BY priority DESC, created_at, job_id
            """,
            (now,),
        ).fetchall()
        if not rows:
            conn.commit()
            return None
        owner_states = {}
        owner_dispatch_counts = {}
        owner_policies = {}
        session_policies = {}
        eligible_rows = []
        for candidate in rows:
            owner_key = _worker_job_fairness_key(candidate)
            if owner_key not in owner_states:
                state = conn.execute(
                    "SELECT last_claim_at, dispatch_count FROM worker_job_owner_state "
                    "WHERE owner_key = ?",
                    (owner_key,),
                ).fetchone()
                owner_states[owner_key] = float(state["last_claim_at"]) if state else 0.0
                owner_dispatch_counts[owner_key] = int(state["dispatch_count"] or 0) if state else 0
                owner_policies[owner_key] = _worker_job_policy_conn(
                    conn, "owner", candidate["owner_id"] or "",
                )
            session_key = candidate["session_id"] or ""
            if session_key not in session_policies:
                session_policies[session_key] = _worker_job_policy_conn(
                    conn, "session", session_key,
                )
            owner_policy = owner_policies[owner_key]
            session_policy = session_policies[session_key]
            if owner_policy["max_active"]:
                if _worker_scope_count_conn(
                    conn, "owner", candidate["owner_id"] or "", active=True,
                ) >= owner_policy["max_active"]:
                    continue
            if session_policy["max_active"]:
                if _worker_scope_count_conn(
                    conn, "session", session_key, active=True,
                ) >= session_policy["max_active"]:
                    continue
            eligible_rows.append(candidate)

        if not eligible_rows:
            conn.commit()
            return None

        def _age_seconds(created_at: str) -> float:
            try:
                return max(0.0, now - datetime.fromisoformat(created_at).timestamp())
            except (TypeError, ValueError, OverflowError):
                return 0.0

        # Priority is dominant for normal waits; aging eventually lets a lower
        # priority task overtake a perpetually newer high-priority stream.
        row = min(
            eligible_rows,
            key=lambda candidate: (
                -(int(candidate["priority"] or 0) + int(_age_seconds(candidate["created_at"]) // 60)),
                owner_dispatch_counts[_worker_job_fairness_key(candidate)] /
                float(max(1, (
                    owner_policies[_worker_job_fairness_key(candidate)]["weight"]
                    if owner_policies[_worker_job_fairness_key(candidate)].get("configured")
                    else session_policies[candidate["session_id"] or ""]["weight"]
                ))),
                owner_states[_worker_job_fairness_key(candidate)],
                -_age_seconds(candidate["created_at"]),
                candidate["job_id"],
            ),
        )
        updated_at = datetime.now().isoformat()
        was_reclaimed = row["status"] == "running"
        previous_worker_id = row["worker_id"] or ""
        conn.execute(
            """
            UPDATE worker_jobs
            SET status = 'running', attempt = attempt + 1, worker_id = ?,
                lease_expires_at = ?, updated_at = ?
            WHERE job_id = ?
            """,
            (worker_id, now + ttl_seconds, updated_at, row["job_id"]),
        )
        owner_key = _worker_job_fairness_key(row)
        conn.execute(
            """
            INSERT INTO worker_job_owner_state(owner_key, last_claim_at, dispatch_count, updated_at)
            VALUES (?, ?, 1, ?)
            ON CONFLICT(owner_key) DO UPDATE SET
                last_claim_at = excluded.last_claim_at,
                dispatch_count = worker_job_owner_state.dispatch_count + 1,
                updated_at = excluded.updated_at
            """,
            (owner_key, now, updated_at),
        )
        if was_reclaimed:
            _record_worker_job_event_conn(
                conn,
                row["job_id"],
                row["run_id"] or "",
                "lease_expired",
                {
                    "previous_worker_id": previous_worker_id,
                    "previous_lease_expires_at": row["lease_expires_at"],
                },
                attempt=int(row["attempt"] or 0), worker_id=previous_worker_id,
            )
            _record_worker_job_event_conn(
                conn,
                row["job_id"],
                row["run_id"] or "",
                "reclaimed",
                {"worker_id": worker_id, "attempt": row["attempt"] + 1},
                attempt=int(row["attempt"] or 0) + 1, worker_id=worker_id,
            )
        claimed = conn.execute(
            "SELECT * FROM worker_jobs WHERE job_id = ?", (row["job_id"],)
        ).fetchone()
        conn.commit()
        job = _worker_job_from_row(claimed)
        job["reclaimed"] = was_reclaimed
        job["previous_worker_id"] = previous_worker_id if was_reclaimed else ""
        return job
    except sqlite3.Error as err:
        conn.rollback()
        raise CheckpointError(f"领取 worker job 失败：{err}") from err
    finally:
        conn.close()


def renew_worker_job(job_id: str, worker_id: str, *, ttl_seconds: int = 60) -> bool:
    if ttl_seconds < 1:
        raise ValueError("ttl_seconds 必须 >= 1")
    init_db()
    conn = _connect()
    try:
        with conn:
            cursor = conn.execute(
                """
                UPDATE worker_jobs SET lease_expires_at = ?, updated_at = ?
                WHERE job_id = ? AND worker_id = ? AND status = 'running'
                  AND lease_expires_at > ?
                """,
                (
                    time.time() + ttl_seconds, datetime.now().isoformat(),
                    job_id, worker_id, time.time(),
                ),
            )
        return cursor.rowcount == 1
    except sqlite3.Error as err:
        raise CheckpointError(f"续租 worker job 失败：{err}") from err
    finally:
        conn.close()


def complete_worker_job(job_id: str, worker_id: str, result=None) -> bool:
    init_db()
    conn = _connect()
    try:
        with conn:
            row = conn.execute(
                "SELECT run_id, attempt, cancel_requested FROM worker_jobs "
                "WHERE job_id = ? AND worker_id = ? AND status = 'running'",
                (job_id, worker_id),
            ).fetchone()
            if row is None:
                return False
            cancelled = bool(row["cancel_requested"])
            cursor = conn.execute(
                """
                UPDATE worker_jobs
                SET status = ?, result_json = ?, error = NULL,
                    lease_expires_at = NULL, updated_at = ?
                WHERE job_id = ? AND worker_id = ? AND status = 'running'
                """,
                (
                    "cancelled" if cancelled else "completed",
                    json.dumps(result, ensure_ascii=False, default=str),
                    datetime.now().isoformat(), job_id, worker_id,
                ),
            )
            if cursor.rowcount == 1:
                _record_worker_job_event_conn(
                    conn,
                    job_id,
                    row["run_id"] or "",
                    "cancelled" if cancelled else "completed",
                    {"worker_id": worker_id, "result_available": result is not None},
                    attempt=int(row["attempt"] or 0), worker_id=worker_id,
                )
        return cursor.rowcount == 1
    except sqlite3.Error as err:
        raise CheckpointError(f"完成 worker job 失败：{err}") from err
    finally:
        conn.close()


def fail_worker_job(job_id: str, worker_id: str, error: str) -> bool:
    init_db()
    conn = _connect()
    try:
        with conn:
            row = conn.execute(
                "SELECT run_id, attempt, cancel_requested FROM worker_jobs "
                "WHERE job_id = ? AND worker_id = ? AND status = 'running'",
                (job_id, worker_id),
            ).fetchone()
            if row is None:
                return False
            cancelled = bool(row["cancel_requested"])
            cursor = conn.execute(
                """
                UPDATE worker_jobs
                SET status = ?, error = ?, lease_expires_at = NULL,
                    updated_at = ?
                WHERE job_id = ? AND worker_id = ? AND status = 'running'
                """,
                (
                    "cancelled" if cancelled else "failed",
                    str(error)[:1000], datetime.now().isoformat(), job_id, worker_id,
                ),
            )
            if cursor.rowcount == 1:
                _record_worker_job_event_conn(
                    conn,
                    job_id,
                    row["run_id"] or "",
                    "cancelled" if cancelled else "failed",
                    {"worker_id": worker_id, "error": str(error)[:240]},
                    attempt=int(row["attempt"] or 0), worker_id=worker_id,
                )
        return cursor.rowcount == 1
    except sqlite3.Error as err:
        raise CheckpointError(f"标记 worker job 失败：{err}") from err
    finally:
        conn.close()


def retry_worker_job(
    job_id: str, worker_id: str, error: str, *, max_attempts: int = 3,
) -> bool:
    """只把显式可重试错误重新排队；超过 attempt 后转成 failed。"""
    if max_attempts < 1:
        raise ValueError("max_attempts 必须 >= 1")
    init_db()
    conn = _connect()
    try:
        with conn:
            row = conn.execute(
                "SELECT run_id, attempt, cancel_requested FROM worker_jobs "
                "WHERE job_id = ? AND worker_id = ? AND status = 'running'",
                (job_id, worker_id),
            ).fetchone()
            if row is None:
                return False
            message = str(error)[:1000]
            if row["cancel_requested"]:
                next_status = "cancelled"
                event_type = "cancelled"
                payload = {"phase": "retry_suppressed", "error": message}
            elif row["attempt"] >= max_attempts:
                next_status = "failed"
                event_type = "failed"
                payload = {"worker_id": worker_id, "error": message, "attempt": row["attempt"]}
            else:
                next_status = "queued"
                event_type = "retry_scheduled"
                payload = {
                    "worker_id": worker_id,
                    "error": message,
                    "attempt": row["attempt"],
                    "next_attempt": row["attempt"] + 1,
                }
            cursor = conn.execute(
                """
                UPDATE worker_jobs
                SET status = ?, worker_id = CASE WHEN ? = 'queued' THEN NULL ELSE worker_id END,
                    lease_expires_at = NULL, error = ?, updated_at = ?
                WHERE job_id = ? AND worker_id = ? AND status = 'running'
                """,
                (
                    next_status, next_status, message, datetime.now().isoformat(),
                    job_id, worker_id,
                ),
            )
            if cursor.rowcount == 1:
                _record_worker_job_event_conn(
                    conn, job_id, row["run_id"] or "", event_type, payload,
                    attempt=int(row["attempt"] or 0), worker_id=worker_id,
                )
        return cursor.rowcount == 1
    except sqlite3.Error as err:
        raise CheckpointError(f"重新排队 worker job 失败：{err}") from err
    finally:
        conn.close()


def cancel_worker_job(
    job_id: str, *, reason: str = "user_requested", requested_by: str = ""
) -> dict | None:
    init_db()
    conn = _connect()
    try:
        with conn:
            before = conn.execute(
                "SELECT run_id, status, attempt, worker_id, cancel_requested FROM worker_jobs "
                "WHERE job_id = ?",
                (job_id,),
            ).fetchone()
            if before is None:
                return None
            conn.execute(
                """
                UPDATE worker_jobs
                SET cancel_requested = 1,
                    status = CASE WHEN status = 'queued' THEN 'cancelled' ELSE status END,
                    cancel_reason = ?, cancel_requested_by = ?,
                    updated_at = ?
                WHERE job_id = ?
                """,
                (
                    (reason or "user_requested")[:200], (requested_by or "")[:120],
                    datetime.now().isoformat(), job_id,
                ),
            )
            row = conn.execute(
                "SELECT * FROM worker_jobs WHERE job_id = ?", (job_id,)
            ).fetchone()
            if not before["cancel_requested"]:
                _record_worker_job_event_conn(
                    conn,
                    job_id,
                    before["run_id"] or "",
                    "cancelled",
                    {
                        "phase": "queued" if before["status"] == "queued" else "requested",
                        "reason": (reason or "user_requested")[:200],
                        "requested_by": (requested_by or "")[:120],
                    },
                    attempt=int(before["attempt"] or 0), worker_id=before["worker_id"] or "",
                )
    except sqlite3.Error as err:
        raise CheckpointError(f"取消 worker job 失败：{err}") from err
    finally:
        conn.close()
    return _worker_job_from_row(row) if row is not None else None


def mark_worker_job_cancelled(job_id: str, worker_id: str) -> bool:
    """由接管 worker 在执行前收口已取消任务。"""
    init_db()
    conn = _connect()
    try:
        with conn:
            row = conn.execute(
                "SELECT run_id, attempt FROM worker_jobs WHERE job_id = ? AND worker_id = ? "
                "AND status = 'running' AND cancel_requested = 1",
                (job_id, worker_id),
            ).fetchone()
            if row is None:
                return False
            cursor = conn.execute(
                """
                UPDATE worker_jobs
                SET status = 'cancelled', lease_expires_at = NULL, updated_at = ?
                WHERE job_id = ? AND worker_id = ? AND status = 'running'
                """,
                (datetime.now().isoformat(), job_id, worker_id),
            )
            if cursor.rowcount == 1:
                _record_worker_job_event_conn(
                    conn,
                    job_id,
                    row["run_id"] or "",
                    "cancelled",
                    {"phase": "worker_observed", "worker_id": worker_id},
                    attempt=int(row["attempt"] or 0), worker_id=worker_id,
                )
        return cursor.rowcount == 1
    except sqlite3.Error as err:
        raise CheckpointError(f"收口取消 worker job 失败：{err}") from err
    finally:
        conn.close()


def load_lease(run_id: str) -> dict | None:
    """读取紧凑租约状态，供 owner 内部状态查询使用。"""
    init_db()
    conn = _connect()
    try:
        row = conn.execute(
            "SELECT owner_id, expires_at, updated_at FROM run_leases WHERE run_id = ?",
            (run_id,),
        ).fetchone()
    except sqlite3.Error as err:
        raise CheckpointError(f"读取运行租约失败：{err}") from err
    finally:
        conn.close()
    if row is None:
        return None
    return {
        "owner_id": row["owner_id"],
        "expires_at": row["expires_at"],
        "active": row["expires_at"] > time.time(),
        "updated_at": row["updated_at"],
    }


def raise_if_cancelled(run_id: str) -> None:
    control = load_run_control(run_id)
    if control["cancel_requested"]:
        raise RunCancelledError(run_id, control["cancel_reason"] or "user_requested")


class LeaseGuard:
    """在动作/ checkpoint 边界续租，并在受控生命周期内提供 heartbeat。"""

    def __init__(self, run_id: str, owner_id: str, *, ttl_seconds: int = 60):
        self.run_id = run_id
        self.owner_id = owner_id
        self.ttl_seconds = ttl_seconds
        self.lost = False
        self.error = None
        self._stop_event = threading.Event()
        self._thread = None

    @property
    def interval_seconds(self) -> float:
        return max(0.1, min(self.ttl_seconds / 3, 5.0))

    def start(self, *, interval_seconds: float | None = None):
        """启动后台续租；调用方必须在 worker finally 中调用 stop()。"""
        if self._thread is not None and self._thread.is_alive():
            return self
        self._stop_event.clear()
        interval = interval_seconds or self.interval_seconds
        self._thread = threading.Thread(
            target=self._heartbeat,
            args=(interval,),
            name=f"lease-heartbeat:{self.run_id}",
            daemon=True,
        )
        self._thread.start()
        return self

    def _heartbeat(self, interval: float) -> None:
        while not self._stop_event.wait(interval):
            try:
                self.pulse()
            except LeaseLostError as err:
                self.error = err
                return
            except CheckpointError as err:
                self.lost = True
                self.error = LeaseLostError(self.run_id, self.owner_id)
                self.error.__cause__ = err
                return

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(timeout=max(1.0, self.interval_seconds + 0.5))
        self._thread = None

    def ensure_active(self) -> None:
        if self.error is not None:
            raise self.error
        if self.lost:
            raise LeaseLostError(self.run_id, self.owner_id)

    def pulse(self) -> bool:
        self.ensure_active()
        try:
            renewed = renew_lease(
                self.run_id, self.owner_id, ttl_seconds=self.ttl_seconds,
            )
        except CheckpointError as err:
            self.lost = True
            raise LeaseLostError(self.run_id, self.owner_id) from err
        if not renewed:
            self.lost = True
            raise LeaseLostError(self.run_id, self.owner_id)
        return True
