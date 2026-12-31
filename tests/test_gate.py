"""组件⑤：排队闸门（满→429）+ 全局兜底（异常→500 不泄漏堆栈）的 pytest 测试。

历史：本文件原是手写 `python test_gate.py` 集成脚本，引用 threading.Semaphore 时代的
`main._gpu_gate`，并在模块 import 期直接 `client.post("/agent", ...)` 打真模型。架构已
迁移到 `main._worker_supervisor = WorkerSupervisor(max_workers=1, max_queue=1)`，旧符号
不存在、旧写法又会在收集阶段就发真实请求，所以重写成隔离的 pytest 用例：

* 用 `dependency_overrides[require_user]` 过门禁，不碰真实账号体系；
* 把重活（`_run_agent_request` / `submit`）mock 掉，绝不打模型、不占显卡；
* 只锁两条契约：队列满 → 429 超时话术；未预期异常 → 统一 500 且不把堆栈/内部信息甩给用户。

跑法：python -m pytest -q test_gate.py
"""

import pytest
from fastapi.testclient import TestClient

import errors
import main
from worker_supervisor import SupervisorQueueFull


@pytest.fixture()
def client():
    """过门禁的临时客户端：给 require_user 塞一个固定用户，用完还原 overrides。"""
    original = dict(main.app.dependency_overrides)
    main.app.dependency_overrides[main.require_user] = lambda: {
        "id": 1, "username": "alice",
    }
    try:
        yield TestClient(main.app, raise_server_exceptions=False)
    finally:
        main.app.dependency_overrides.clear()
        main.app.dependency_overrides.update(original)


def test_agent_idle_gate_serves_normally(client, monkeypatch):
    """闸门空闲：/agent 正常排队执行并回 200（结果由替身给出，不跑真模型）。"""
    monkeypatch.setattr(
        main, "_run_agent_request",
        lambda req, user, **kw: {"answer": "笔记目录里有 计划.md。", "session_id": "s1"},
    )
    resp = client.post("/agent", json={"text": "笔记目录里有哪些文件？"})
    assert resp.status_code == 200
    assert "计划.md" in resp.json()["answer"]


def test_agent_queue_full_returns_429_timeout(client, monkeypatch):
    """闸门满：submit 抛 SupervisorQueueFull → 处理器映射成 429 超时话术。"""
    def _full(fn, *, timeout=None, **kw):
        raise SupervisorQueueFull("任务队列已满")

    monkeypatch.setattr(main._worker_supervisor, "submit", _full)
    resp = client.post("/agent", json={"text": "你好"})
    assert resp.status_code == 429
    # 话术来自 errors.MSG_QUEUE_TIMEOUT（"排队等待超过 {seconds} 秒…"），明确让用户稍后重试
    assert "排队等待超过" in resp.json()["detail"]


def test_agent_unexpected_error_returns_500_without_leaking(client, monkeypatch):
    """未预期异常：全局兜底转成统一 500，绝不把堆栈或异常原文甩给用户。"""
    canary = "SECRET_CANARY_db_password_12345"

    def _boom(req, user, **kw):
        raise RuntimeError(canary)

    # worker 线程里的异常会经 handle.wait() 原样重抛（见 worker_supervisor.wait），
    # /agent 的 try 只收 Model/Session/Checkpoint 错，RuntimeError 逃逸到全局处理器。
    monkeypatch.setattr(main, "_run_agent_request", _boom)
    resp = client.post("/agent", json={"text": "你好"})
    assert resp.status_code == 500
    assert resp.json()["detail"] == errors.MSG_INTERNAL
    assert canary not in resp.text
    assert "Traceback" not in resp.text
