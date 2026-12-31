"""刷新后查询 paused checkpoint 的接口测试。"""

from pathlib import Path
from tempfile import TemporaryDirectory

import agent_loop
import checkpoint_store
import config
import main
import model_client
import session_store
from contracts import ModeDecision, RunState


def test_session_pending_run_returns_latest_paused_state():
    old_session_db = session_store.DB_FILE
    old_checkpoint_db = checkpoint_store.DB_FILE
    with TemporaryDirectory() as temp_dir:
        db = Path(temp_dir) / "assistant.db"
        session_store.DB_FILE = db
        checkpoint_store.DB_FILE = db
        try:
            session_id = session_store.create_session("恢复测试", owner="alice")
            checkpoint_store.save_checkpoint(RunState(
                run_id="run-paused",
                session_id=session_id,
                status="paused",
                goal="等待用户补充",
                mode_decision=ModeDecision(mode="react"),
                pending_user_question="请告诉我文件名",
                pending_input_kind="target_file",
                state_version=4,
            ))
            result = main.session_pending_run(session_id, {"username": "alice"})
            assert result["pending"] is True
            assert result["run_id"] == "run-paused"
            assert result["question"] == "请告诉我文件名"
            assert result["input_kind"] == "target_file"
            assert result["state_version"] == 4
        finally:
            session_store.DB_FILE = old_session_db
            checkpoint_store.DB_FILE = old_checkpoint_db


def test_session_pending_run_hides_completed_and_other_owner_state():
    old_session_db = session_store.DB_FILE
    old_checkpoint_db = checkpoint_store.DB_FILE
    with TemporaryDirectory() as temp_dir:
        db = Path(temp_dir) / "assistant.db"
        session_store.DB_FILE = db
        checkpoint_store.DB_FILE = db
        try:
            session_id = session_store.create_session("已完成", owner="alice")
            checkpoint_store.save_checkpoint(RunState(
                run_id="run-completed",
                session_id=session_id,
                status="completed",
                goal="已完成",
                mode_decision=ModeDecision(mode="direct"),
            ))
            result = main.session_pending_run(session_id, {"username": "alice"})
            assert result == {"pending": False, "run_id": None}

            try:
                main.session_pending_run(session_id, {"username": "bob"})
                raise AssertionError("其他用户不应读取会话 pending 状态")
            except main.HTTPException as err:
                assert err.status_code == 404
        finally:
            session_store.DB_FILE = old_session_db
            checkpoint_store.DB_FILE = old_checkpoint_db


def test_cancelled_resume_stops_before_model_call_and_persists_terminal_state():
    old_session_db = session_store.DB_FILE
    old_checkpoint_db = checkpoint_store.DB_FILE
    old_mode = config.LOOP_MODE
    old_chat = model_client.chat
    calls = {"chat": 0}

    def unexpected_chat(*args, **kwargs):
        calls["chat"] += 1
        raise AssertionError("已取消的恢复运行不应再次调用模型")

    with TemporaryDirectory() as temp_dir:
        db = Path(temp_dir) / "assistant.db"
        session_store.DB_FILE = db
        checkpoint_store.DB_FILE = db
        config.LOOP_MODE = "direct"
        model_client.chat = unexpected_chat
        try:
            session_id = session_store.create_session("取消测试", owner="alice")
            checkpoint_store.save_checkpoint(RunState(
                run_id="run-cancelled",
                session_id=session_id,
                status="paused",
                goal="等待恢复",
                mode_decision=ModeDecision(mode="direct"),
                state_version=1,
            ))
            checkpoint_store.request_run_cancel(
                "run-cancelled", reason="用户停止", requested_by="alice",
            )
            outcome = agent_loop.run(
                "继续",
                verbose=False,
                session_id=session_id,
                resume_run_id="run-cancelled",
                owner_id="alice",
            )
            assert outcome["stopped_by"] == "cancelled"
            assert calls["chat"] == 0
            restored = checkpoint_store.load_checkpoint("run-cancelled")
            assert restored is not None
            assert restored.status == "failed"
            assert restored.pause_reason == "cancelled"
        finally:
            model_client.chat = old_chat
            config.LOOP_MODE = old_mode
            session_store.DB_FILE = old_session_db
            checkpoint_store.DB_FILE = old_checkpoint_db


def test_run_control_api_is_session_scoped_and_compact():
    old_session_db = session_store.DB_FILE
    old_checkpoint_db = checkpoint_store.DB_FILE
    with TemporaryDirectory() as temp_dir:
        db = Path(temp_dir) / "assistant.db"
        session_store.DB_FILE = db
        checkpoint_store.DB_FILE = db
        try:
            session_id = session_store.create_session("状态查询", owner="alice")
            checkpoint_store.save_checkpoint(RunState(
                run_id="run-api-control",
                session_id=session_id,
                task_id="task-api-control",
                status="running",
                goal="不应通过接口返回",
                mode_decision=ModeDecision(mode="react"),
            ))
            status = main.run_status("run-api-control", {"username": "alice"})
            assert status["task_id"] == "task-api-control"
            assert "goal" not in status
            cancelled = main.cancel_run(
                "run-api-control",
                main.CancelRunRequest(reason="用户点击停止"),
                {"username": "alice"},
            )
            assert cancelled["cancel_requested"] is True
            assert checkpoint_store.load_run_control("run-api-control")["cancel_requested"] is True
            try:
                main.run_status("run-api-control", {"username": "bob"})
                raise AssertionError("其他用户不能查询运行状态")
            except main.HTTPException as err:
                assert err.status_code == 404
        finally:
            session_store.DB_FILE = old_session_db
            checkpoint_store.DB_FILE = old_checkpoint_db


if __name__ == "__main__":
    test_session_pending_run_returns_latest_paused_state()
    test_session_pending_run_hides_completed_and_other_owner_state()
    print("2 passed")
