"""运行取消 HTTP 接口的权限和幂等边界测试。"""

from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi.testclient import TestClient

import checkpoint_store
import main
import session_store
import tracer
from contracts import ModeDecision, RunState


def test_cancel_run_requires_session_owner_and_is_idempotent():
    old_session_db = session_store.DB_FILE
    old_checkpoint_db = checkpoint_store.DB_FILE
    original_overrides = dict(main.app.dependency_overrides)
    with TemporaryDirectory() as temp_dir:
        db = Path(temp_dir) / "assistant.db"
        session_store.DB_FILE = db
        checkpoint_store.DB_FILE = db
        try:
            session_id = session_store.create_session("可取消任务", owner="alice")
            checkpoint_store.save_checkpoint(RunState(
                run_id="run-cancel-http",
                session_id=session_id,
                status="running",
                phase="EXECUTING",
                goal="执行长任务",
                mode_decision=ModeDecision(mode="react"),
            ))
            main.app.dependency_overrides[main.require_user] = lambda: {
                "username": "alice"
            }
            with TestClient(main.app) as client:
                first = client.post(
                    "/runs/run-cancel-http/cancel",
                    json={"reason": "用户主动停止"},
                )
                second = client.post(
                    "/runs/run-cancel-http/cancel",
                    json={"reason": "重复点击"},
                )
                control = checkpoint_store.load_run_control("run-cancel-http")
            assert first.status_code == 200
            assert first.json() == {
                "run_id": "run-cancel-http",
                "cancel_requested": True,
                "reason": "用户主动停止",
                "status": "running",
            }
            assert second.status_code == 200
            assert second.json()["cancel_requested"] is True
            assert control["cancel_requested"] is True
            assert control["cancel_reason"] == "重复点击"
        finally:
            main.app.dependency_overrides.clear()
            main.app.dependency_overrides.update(original_overrides)
            session_store.DB_FILE = old_session_db
            checkpoint_store.DB_FILE = old_checkpoint_db


def test_cancel_run_does_not_cross_session_owner():
    old_session_db = session_store.DB_FILE
    old_checkpoint_db = checkpoint_store.DB_FILE
    original_overrides = dict(main.app.dependency_overrides)
    with TemporaryDirectory() as temp_dir:
        db = Path(temp_dir) / "assistant.db"
        session_store.DB_FILE = db
        checkpoint_store.DB_FILE = db
        try:
            session_id = session_store.create_session("Alice 的任务", owner="alice")
            checkpoint_store.save_checkpoint(RunState(
                run_id="run-private-cancel",
                session_id=session_id,
                status="running",
                phase="EXECUTING",
                goal="私有任务",
                mode_decision=ModeDecision(mode="react"),
            ))
            main.app.dependency_overrides[main.require_user] = lambda: {
                "username": "bob"
            }
            with TestClient(main.app) as client:
                response = client.post(
                    "/runs/run-private-cancel/cancel",
                    json={"reason": "越权"},
                )
            assert response.status_code == 404
            assert checkpoint_store.load_run_control("run-private-cancel")[
                "cancel_requested"
            ] is False
        finally:
            main.app.dependency_overrides.clear()
            main.app.dependency_overrides.update(original_overrides)
            session_store.DB_FILE = old_session_db
            checkpoint_store.DB_FILE = old_checkpoint_db


def test_trace_http_endpoints_do_not_cross_owner():
    old_trace_db = tracer.DB_FILE
    original_overrides = dict(main.app.dependency_overrides)
    with TemporaryDirectory() as temp_dir:
        tracer.DB_FILE = Path(temp_dir) / "trace.db"
        try:
            tracer.record_trace(
                "alice-session", "Alice 的请求", {
                    "trace_id": "trace-private", "rounds": 1,
                    "stopped_by": "done", "tokens": 1, "seconds": 0.1,
                    "answer": "完成", "tool_trace": [],
                },
                owner="alice",
            )
            main.app.dependency_overrides[main.require_user] = lambda: {
                "username": "bob"
            }
            with TestClient(main.app) as client:
                listing = client.get("/traces")
                summary = client.get("/traces/stats")
                detail = client.get("/traces/trace-private")
            assert listing.status_code == 200
            assert listing.json()["traces"] == []
            assert summary.status_code == 200
            assert summary.json()["summary"]["requests"] == 0
            assert detail.status_code == 404
        finally:
            main.app.dependency_overrides.clear()
            main.app.dependency_overrides.update(original_overrides)
            tracer.DB_FILE = old_trace_db


if __name__ == "__main__":
    test_cancel_run_requires_session_owner_and_is_idempotent()
    test_cancel_run_does_not_cross_session_owner()
    test_trace_http_endpoints_do_not_cross_owner()
    print("3 passed")
