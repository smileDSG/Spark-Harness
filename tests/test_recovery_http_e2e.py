"""恢复链路的 HTTP 级验收：session -> pending checkpoint -> resume 请求。"""

from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi.testclient import TestClient

import checkpoint_store
import main
import session_store
from contracts import ModeDecision, RunState


def test_pending_run_can_be_resumed_through_agent_http_endpoint():
    old_session_db = session_store.DB_FILE
    old_checkpoint_db = checkpoint_store.DB_FILE
    old_save_turn = main.session_store.save_turn
    old_record_trace = main.trace_store.record_trace
    old_run = main.agent_loop.run
    original_overrides = dict(main.app.dependency_overrides)
    with TemporaryDirectory() as temp_dir:
        db = Path(temp_dir) / "assistant.db"
        session_store.DB_FILE = db
        checkpoint_store.DB_FILE = db
        captured = {}
        try:
            session_id = session_store.create_session("HTTP 恢复", owner="alice")
            checkpoint_store.save_checkpoint(RunState(
                run_id="run-http-resume",
                session_id=session_id,
                status="paused",
                goal="等待用户补充",
                mode_decision=ModeDecision(mode="react"),
                pending_user_question="请明确文件名",
                pending_input_kind="target_file",
                state_version=3,
            ))

            def fake_run(text, **kwargs):
                captured["text"] = text
                captured.update(kwargs)
                return {
                    "answer": "已恢复并完成",
                    "stopped_by": "done",
                    "run_id": "run-http-resume",
                    "tool_trace": [],
                    "rounds": 1,
                    "tokens": 1,
                    "seconds": 0.01,
                }

            main.agent_loop.run = fake_run
            main.session_store.save_turn = lambda *args, **kwargs: True
            main.trace_store.record_trace = lambda *args, **kwargs: True
            main.app.dependency_overrides[main.require_user] = lambda: {
                "username": "alice"
            }

            with TestClient(main.app) as client:
                pending_response = client.get(f"/sessions/{session_id}/pending-run")
                resume_response = client.post(
                    "/agent",
                    json={
                        "text": "计划.md",
                        "session_id": session_id,
                        "resume_run_id": "run-http-resume",
                        "resume_answer": "计划.md",
                    },
                )
        finally:
            main.app.dependency_overrides.clear()
            main.app.dependency_overrides.update(original_overrides)
            main.agent_loop.run = old_run
            main.session_store.save_turn = old_save_turn
            main.trace_store.record_trace = old_record_trace
            session_store.DB_FILE = old_session_db
            checkpoint_store.DB_FILE = old_checkpoint_db

    assert pending_response.status_code == 200
    assert pending_response.json() == {
        "pending": True,
        "run_id": "run-http-resume",
        "question": "请明确文件名",
        "input_kind": "target_file",
        "state_version": 3,
    }
    assert resume_response.status_code == 200
    assert resume_response.json()["answer"] == "已恢复并完成"
    assert resume_response.json()["session_id"] == session_id
    assert captured["resume_run_id"] == "run-http-resume"
    assert captured["resume_answer"] == "计划.md"
    assert captured["session_id"] == session_id
    assert captured["owner_id"] == "alice"


if __name__ == "__main__":
    test_pending_run_can_be_resumed_through_agent_http_endpoint()
    print("1 passed")
