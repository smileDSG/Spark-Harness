"""自动化流程的定向测试（Phase 103）。

覆盖：调度语法解析/下一次触发时间、CRUD 与 owner 隔离、到点执行（桩 run_fn，
不连模型）、手动触发不改调度节奏、API CRUD。独立于模型服务。

跑法：python -m pytest -q test_automations.py
"""

import shutil
import tempfile
from datetime import datetime
from pathlib import Path

import pytest

import automations
from automations import (
    AutomationError,
    AutomationScheduler,
    next_run_at,
    parse_schedule,
)


@pytest.fixture()
def temp_db():
    tmp = Path(tempfile.mkdtemp(prefix="spark_auto_test_"))
    old = automations.DB_FILE
    automations.DB_FILE = tmp / "assistant.db"
    automations.init_db()
    yield automations.DB_FILE
    automations.DB_FILE = old
    shutil.rmtree(tmp, ignore_errors=True)


# ---------------- 调度语义（纯函数） ----------------

def test_parse_schedule_two_forms():
    assert parse_schedule("every:60") == {"kind": "every", "minutes": 60}
    assert parse_schedule("DAILY:09:05") == {"kind": "daily", "hour": 9, "minute": 5}
    with pytest.raises(AutomationError):
        parse_schedule("每小时")          # 不猜自然语言
    with pytest.raises(AutomationError):
        parse_schedule("every:0")        # 0 分钟拒绝
    with pytest.raises(AutomationError):
        parse_schedule("daily:25:00")    # 非法小时
    with pytest.raises(AutomationError):
        parse_schedule("0 9 * * 1-5")    # 不支持 cron 全语法（诚实边界）


def test_next_run_at_every_and_daily():
    now = datetime(2026, 10, 6, 10, 0, 0)
    assert next_run_at("every:30", now=now) == datetime(2026, 10, 6, 10, 30)
    assert next_run_at("daily:09:00", now=now) == datetime(2026, 10, 7, 9, 0)   # 今天的 9 点已过→明天
    assert next_run_at("daily:23:00", now=now) == datetime(2026, 10, 6, 23, 0)  # 今天还没到→今天


# ---------------- CRUD 与 owner 隔离 ----------------

def test_crud_and_owner_isolation(temp_db):
    a = automations.create_automation("alice", "早报", "把今天的笔记整理成早报", "daily:09:00")
    assert a["name"] == "早报" and a["next_run_at"]
    automations.create_automation("bob", "周报", "总结本周", "every:10080")

    assert len(automations.list_automations("alice")) == 1
    assert automations.get_automation(a["id"], "bob") is None        # 别人读不到
    assert automations.update_automation(a["id"], "bob", enabled=False) is None
    assert automations.delete_automation(a["id"], "bob") is False

    updated = automations.update_automation(a["id"], "alice", enabled=False, schedule="every:10")
    assert updated["enabled"] == 0 and updated["schedule"] == "every:10"
    assert automations.delete_automation(a["id"], "alice") is True
    assert automations.list_runs(a["id"], "alice") is None            # 自动化删除后运行历史一并消失


def test_create_rejects_empty_and_bad_schedule(temp_db):
    with pytest.raises(AutomationError):
        automations.create_automation("alice", "", "提示词", "every:10")
    with pytest.raises(AutomationError):
        automations.create_automation("alice", "名字", "  ", "every:10")
    with pytest.raises(AutomationError):
        automations.create_automation("alice", "名字", "提示词", "cron:0 9 * * 1")


# ---------------- 到点执行（桩 run_fn，不连模型） ----------------

def test_run_due_executes_and_reschedules(temp_db):
    calls = []
    automations.create_automation("alice", "问好", "向用户问好", "every:1")
    rows = automations.list_automations("alice")
    # 把 next_run_at 拨到过去,模拟"到点"
    import sqlite3
    conn = sqlite3.connect(str(temp_db))
    with conn:
        conn.execute("UPDATE automations SET next_run_at='2026-01-01 00:00:00' WHERE id=?", (rows[0]["id"],))
    conn.close()

    def fake_run(owner, prompt, name):
        calls.append((owner, prompt, name))
        return {"answer": f"{name} 完成", "stopped_by": "done", "trace_id": "t1"}

    results = automations.run_due_automations(run_fn=fake_run)
    assert results == [{"automation": "问好", "status": "ok"}]
    assert calls == [("alice", "向用户问好", "问好")]

    runs = automations.list_automations("alice")[0]
    assert runs["run_count"] == 1 and runs["last_run_at"]
    # next_run_at 被重排到未来
    from datetime import datetime as dt
    assert dt.strptime(runs["next_run_at"], "%Y-%m-%d %H:%M:%S") > dt.now()
    history = automations.list_runs(runs["id"], "alice")
    assert history[0]["status"] == "ok" and history[0]["answer_preview"] == "问好 完成"


def test_run_due_skips_disabled_and_future(temp_db):
    automations.create_automation("alice", "停用的", "不发火", "every:5")
    rows = automations.list_automations("alice")
    import sqlite3
    conn = sqlite3.connect(str(temp_db))
    with conn:
        conn.execute("UPDATE automations SET enabled=0 WHERE id=?", (rows[0]["id"],))
    conn.close()
    assert automations.run_due_automations(run_fn=lambda *a: {"answer": "x"}) == []


def test_run_failure_recorded_not_raised(temp_db):
    automations.create_automation("alice", "会炸的", "炸一下", "every:1")
    rows = automations.list_automations("alice")
    import sqlite3
    conn = sqlite3.connect(str(temp_db))
    with conn:
        conn.execute("UPDATE automations SET next_run_at='2026-01-01 00:00:00' WHERE id=?", (rows[0]["id"],))
    conn.close()

    def boom(owner, prompt, name):
        raise RuntimeError("模型挂了")

    results = automations.run_due_automations(run_fn=boom)
    assert results[0]["status"] == "error" and "模型挂了" in results[0]["error"]
    history = automations.list_runs(rows[0]["id"], "alice")
    assert history[0]["status"] == "error" and "RuntimeError" in history[0]["error"]


def test_manual_run_does_not_shift_schedule(temp_db):
    automations.create_automation("alice", "手动触发", "跑一次", "every:60")
    before = automations.list_automations("alice")[0]["next_run_at"]
    result = automations.run_one_now(automations.list_automations("alice")[0],
                                     run_fn=lambda o, p, n: {"answer": "手动完成", "stopped_by": "done"})
    assert result["status"] == "ok" and result["answer_preview"] == "手动完成"
    after = automations.list_automations("alice")[0]
    assert after["next_run_at"] == before  # 手动触发不动调度节奏
    assert after["run_count"] == 1


# ---------------- 调度线程 ----------------

def test_scheduler_start_idempotent(temp_db, monkeypatch):
    monkeypatch.setattr(automations, "DB_FILE", temp_db)
    sched = AutomationScheduler(tick_seconds=0.05)
    sched.start()
    t1 = sched._thread
    sched.start()
    assert sched._thread is t1  # 重复 start 不再起线程
    sched.stop()
