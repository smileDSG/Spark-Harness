"""自动化流程（Scheduled Automations）—— 定时用自然语言驱动 Agent。

对照 2026-10-06 调研（docs/sources/2026-09-06-harness-features-survey.md 同目录
2026-10-06 版）：Codex / Claude Code / WorkBuddy / ZCode 都有"定时任务=一条 prompt
+ 一个调度"的自动化底线。本模块给 spark-assistant 补齐同款：

  * 调度语法（刻意简单，两种）：
      "every:<分钟>"   —— 固定间隔，如 every:60（每小时）
      "daily:HH:MM"    —— 每天本地时间 HH:MM，如 daily:09:00
  * 执行 = 普通一次 agent_loop.run（owner / 工作根 / 预算门全部与手动请求一致），
    不为自动化开任何特权。
  * 单 worker 串行执行（与全局 GPU 单门一致），到点的任务排队跑，不并发抢模型。

诚实边界：
  * 不支持 cron 全语法（5 域）；上面两种覆盖了"定期干活"的绝大多数真实需求。
  * 调度线程只在 API 进程内存活；API 重启后按 next_run_at 补跑（最多补一次，
    不无限追账）。
"""

from __future__ import annotations

import re
import sqlite3
import threading
import time
import traceback
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable

import config


class AutomationError(Exception):
    """自动化定义不合法。"""


DB_FILE = (Path(__file__).parent / config.DB_PATH).resolve()

INTERVAL_RE = re.compile(r"^every:(\d{1,6})$")
DAILY_RE = re.compile(r"^daily:([01]\d|2[0-3]):([0-5]\d)$")

_SCHEDULER = None
_SCHEDULER_LOCK = threading.Lock()


# ---------------------------------------------------------------- 存储

def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(str(DB_FILE), timeout=5)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    conn = _connect()
    try:
        with conn:
            conn.execute(
                """CREATE TABLE IF NOT EXISTS automations (
                       id INTEGER PRIMARY KEY AUTOINCREMENT,
                       owner TEXT NOT NULL,
                       name TEXT NOT NULL,
                       prompt TEXT NOT NULL,
                       schedule TEXT NOT NULL,
                       enabled INTEGER NOT NULL DEFAULT 1,
                       created_at TEXT NOT NULL,
                       last_run_at TEXT,
                       next_run_at TEXT,
                       run_count INTEGER NOT NULL DEFAULT 0
                   )"""
            )
            conn.execute(
                """CREATE TABLE IF NOT EXISTS automation_runs (
                       id INTEGER PRIMARY KEY AUTOINCREMENT,
                       automation_id INTEGER NOT NULL,
                       started_at TEXT NOT NULL,
                       finished_at TEXT,
                       status TEXT NOT NULL,
                       answer_preview TEXT,
                       trace_id TEXT,
                       error TEXT
                   )"""
            )
    finally:
        conn.close()


# ---------------------------------------------------------------- 调度语义（纯函数）

def parse_schedule(schedule: str) -> dict[str, Any]:
    """解析调度语法；非法直接抛 AutomationError（不猜、不兜底）。"""
    text = str(schedule or "").strip().lower()
    m = INTERVAL_RE.match(text)
    if m:
        minutes = int(m.group(1))
        if minutes < 1:
            raise AutomationError("间隔至少 1 分钟")
        return {"kind": "every", "minutes": minutes}
    m = DAILY_RE.match(text)
    if m:
        return {"kind": "daily", "hour": int(m.group(1)), "minute": int(m.group(2))}
    raise AutomationError(
        f"看不懂的调度写法：{schedule!r}。支持 every:<分钟>（如 every:60）或 daily:HH:MM（如 daily:09:00）"
    )


def next_run_at(schedule: str, *, now: datetime | None = None) -> datetime:
    """给一个调度算下一次触发时间（本地时间）。"""
    spec = parse_schedule(schedule)
    now = now or datetime.now()
    if spec["kind"] == "every":
        return now + timedelta(minutes=spec["minutes"])
    candidate = now.replace(hour=spec["hour"], minute=spec["minute"], second=0, microsecond=0)
    if candidate <= now:
        candidate += timedelta(days=1)
    return candidate


def _fmt(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%d %H:%M:%S")


# ---------------------------------------------------------------- CRUD

def list_automations(owner: str) -> list[dict[str, Any]]:
    conn = _connect()
    try:
        rows = conn.execute(
            "SELECT * FROM automations WHERE owner=? ORDER BY id DESC", (owner,)
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def get_automation(auto_id: int, owner: str) -> dict[str, Any] | None:
    conn = _connect()
    try:
        row = conn.execute(
            "SELECT * FROM automations WHERE id=? AND owner=?", (auto_id, owner)
        ).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def create_automation(owner: str, name: str, prompt: str, schedule: str) -> dict[str, Any]:
    name = str(name or "").strip()
    prompt = str(prompt or "").strip()
    if not name or not prompt:
        raise AutomationError("名称和提示词都不能为空")
    parse_schedule(schedule)  # 先校验
    conn = _connect()
    try:
        with conn:
            cur = conn.execute(
                "INSERT INTO automations (owner, name, prompt, schedule, enabled, created_at, next_run_at)"
                " VALUES (?,?,?,?,1,?,?)",
                (owner, name, prompt, schedule.strip().lower(), _fmt(datetime.now()),
                 _fmt(next_run_at(schedule))),
            )
            auto_id = cur.lastrowid
    finally:
        conn.close()
    return get_automation(auto_id, owner)


def update_automation(auto_id: int, owner: str, *, enabled: bool | None = None,
                      name: str | None = None, prompt: str | None = None,
                      schedule: str | None = None) -> dict[str, Any] | None:
    current = get_automation(auto_id, owner)
    if current is None:
        return None
    sets, params = [], []
    if name is not None and str(name).strip():
        sets.append("name=?"); params.append(str(name).strip())
    if prompt is not None and str(prompt).strip():
        sets.append("prompt=?"); params.append(str(prompt).strip())
    if schedule is not None:
        parse_schedule(schedule)
        sets.append("schedule=?"); params.append(str(schedule).strip().lower())
        sets.append("next_run_at=?"); params.append(_fmt(next_run_at(schedule)))
    if enabled is not None:
        sets.append("enabled=?"); params.append(1 if enabled else 0)
        if enabled:
            # 重新启用时从现在起算下一次，避免把停用期间积压的账一次追完
            sets.append("next_run_at=?"); params.append(_fmt(next_run_at(current["schedule"])))
    if not sets:
        return current
    conn = _connect()
    try:
        with conn:
            conn.execute(f"UPDATE automations SET {', '.join(sets)} WHERE id=?", (*params, auto_id))
    finally:
        conn.close()
    return get_automation(auto_id, owner)


def delete_automation(auto_id: int, owner: str) -> bool:
    conn = _connect()
    try:
        with conn:
            cur = conn.execute("DELETE FROM automations WHERE id=? AND owner=?", (auto_id, owner))
            conn.execute("DELETE FROM automation_runs WHERE automation_id=?", (auto_id,))
        return cur.rowcount > 0
    finally:
        conn.close()


def list_runs(auto_id: int, owner: str, limit: int = 20) -> list[dict[str, Any]] | None:
    if get_automation(auto_id, owner) is None:
        return None
    conn = _connect()
    try:
        rows = conn.execute(
            "SELECT * FROM automation_runs WHERE automation_id=? ORDER BY id DESC LIMIT ?",
            (auto_id, max(1, min(int(limit), 100))),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


# ---------------------------------------------------------------- 执行

def _record_run(conn: sqlite3.Connection, auto_id: int, **fields: Any) -> int:
    cols = ", ".join(fields)
    marks = ", ".join("?" for _ in fields)
    cur = conn.execute(
        f"INSERT INTO automation_runs (automation_id, {cols}) VALUES (?, {marks})",
        (auto_id, *fields.values()),
    )
    return cur.lastrowid


def run_due_automations(*, now: datetime | None = None,
                        run_fn: Callable[[str, str, str], dict] | None = None,
                        limit: int = 5) -> list[dict[str, Any]]:
    """把到点的自动化各跑一次（串行、限流）。

    run_fn(owner, prompt, name) -> outcome dict：由调用方注入（生产=agent_loop.run，
    测试=桩），本模块不 import agent_loop，避免循环依赖和测试连模型。
    """
    run_fn = run_fn or _default_run_fn
    now = now or datetime.now()
    conn = _connect()
    claimed: list[dict[str, Any]] = []
    try:
        with conn:
            rows = conn.execute(
                "SELECT * FROM automations WHERE enabled=1 AND next_run_at IS NOT NULL "
                "AND next_run_at <= ? ORDER BY next_run_at LIMIT ?",
                (_fmt(now), max(1, int(limit))),
            ).fetchall()
            for row in rows:
                nxt = next_run_at(row["schedule"], now=now)
                conn.execute(
                    "UPDATE automations SET next_run_at=?, last_run_at=?, run_count=run_count+1 "
                    "WHERE id=?",
                    (_fmt(nxt), _fmt(now), row["id"]),
                )
                claimed.append(dict(row))
    finally:
        conn.close()

    results = []
    for auto in claimed:
        started = datetime.now()
        conn = _connect()
        try:
            with conn:
                run_id = _record_run(conn, auto["id"], started_at=_fmt(started), status="running")
            try:
                outcome = run_fn(auto["owner"], auto["prompt"], auto["name"]) or {}
                answer = str(outcome.get("answer") or "")
                conn = _connect()
                with conn:
                    conn.execute(
                        "UPDATE automation_runs SET finished_at=?, status=?, answer_preview=?, trace_id=? "
                        "WHERE id=?",
                        (_fmt(datetime.now()), "ok" if outcome.get("stopped_by") != "error" else "error",
                         answer[:200], str(outcome.get("trace_id") or ""), run_id),
                    )
                results.append({"automation": auto["name"], "status": "ok"})
            except Exception as err:  # 自动化失败不能拖垮调度线程
                conn = _connect()
                with conn:
                    conn.execute(
                        "UPDATE automation_runs SET finished_at=?, status=?, error=? WHERE id=?",
                        (_fmt(datetime.now()), "error", f"{type(err).__name__}: {err}", run_id),
                    )
                results.append({"automation": auto["name"], "status": "error", "error": str(err)})
        finally:
            conn.close()
    return results


def _default_run_fn(owner: str, prompt: str, name: str) -> dict[str, Any]:
    """生产执行路径：与手动请求完全一致的一次 agent_loop.run。"""
    import agent_loop
    import session_store
    import tools as _tools
    import tracer
    import main as _main

    # 会话复用：按标题找回这条自动化的既有会话（create_session 生成的是新 id,
    # 不能当确定性键用——否则每次执行都新建会话,列表被刷屏）。
    title = f"自动化：{name}"
    session_id = ""
    for item in session_store.list_sessions(limit=50, owner=owner):
        if item.get("title") == title:
            session_id = item["id"]
            break
    if not session_id:
        session_id = session_store.create_session(title=title, owner=owner)
    user = {"id": 1, "username": owner}
    history = session_store.load_history(session_id, include_ids=True)
    with _tools.use_work_dir(_main._user_work_root(user)):
        outcome = agent_loop.run(prompt, history=history, verbose=False,
                                 session_id=session_id, owner_id=owner)
    session_store.save_turn(session_id, prompt, outcome)
    tracer.record_trace(session_id, prompt, outcome, owner=owner)
    return outcome


def run_one_now(item: dict[str, Any], *, run_fn: Callable[[str, str, str], dict] | None = None) -> dict[str, Any]:
    """立即执行一条自动化（手动触发）；不改 next_run_at，调度节奏不受影响。"""
    run_fn = run_fn or _default_run_fn
    started = datetime.now()
    conn = _connect()
    try:
        with conn:
            run_id = _record_run(conn, item["id"], started_at=_fmt(started), status="running")
            conn.execute(
                "UPDATE automations SET last_run_at=?, run_count=run_count+1 WHERE id=?",
                (_fmt(started), item["id"]),
            )
        try:
            outcome = run_fn(item["owner"], item["prompt"], item["name"]) or {}
            answer = str(outcome.get("answer") or "")
            status = "ok" if outcome.get("stopped_by") != "error" else "error"
            conn = _connect()
            with conn:
                conn.execute(
                    "UPDATE automation_runs SET finished_at=?, status=?, answer_preview=?, trace_id=? "
                    "WHERE id=?",
                    (_fmt(datetime.now()), status, answer[:200], str(outcome.get("trace_id") or ""), run_id),
                )
            return {"automation": item["name"], "status": status, "answer_preview": answer[:200]}
        except Exception as err:  # 手动触发失败也只记录,不外抛
            conn = _connect()
            with conn:
                conn.execute(
                    "UPDATE automation_runs SET finished_at=?, status=?, error=? WHERE id=?",
                    (_fmt(datetime.now()), "error", f"{type(err).__name__}: {err}", run_id),
                )
            return {"automation": item["name"], "status": "error", "error": str(err)}
    finally:
        conn.close()


# ---------------------------------------------------------------- 调度线程

class AutomationScheduler:
    """后台轮询线程：每 tick 把到点的自动化串行跑掉。"""

    def __init__(self, *, tick_seconds: float = 20.0):
        self.tick_seconds = tick_seconds
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        init_db()
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="automation-scheduler", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        while not self._stop.wait(self.tick_seconds):
            try:
                run_due_automations()
            except Exception:
                # 调度线程绝不能死：打日志继续轮询
                traceback.print_exc()


def get_scheduler() -> AutomationScheduler:
    global _SCHEDULER
    with _SCHEDULER_LOCK:
        if _SCHEDULER is None:
            _SCHEDULER = AutomationScheduler()
        return _SCHEDULER
