"""durable Agent job HTTP 提交、查询、事件和 owner 隔离回归。"""

import time
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi.testclient import TestClient

import checkpoint_store
import main
import session_store


def test_agent_job_http_runs_and_keeps_owner_boundary():
    old_session_db = session_store.DB_FILE
    old_checkpoint_db = checkpoint_store.DB_FILE
    old_run = main.agent_loop.run
    old_save_turn = main.session_store.save_turn
    old_record_trace = main.trace_store.record_trace
    old_supervisor = main._persistent_worker_supervisor
    old_registry = main._persistent_worker_registry
    original_overrides = dict(main.app.dependency_overrides)
    with TemporaryDirectory() as temp_dir:
        db = Path(temp_dir) / "assistant.db"
        session_store.DB_FILE = db
        checkpoint_store.DB_FILE = db
        calls = []
        try:
            def fake_run(text, **kwargs):
                calls.append((text, kwargs))
                return {
                    "answer": "异步完成",
                    "stopped_by": "done",
                    "run_id": "run-job-http",
                    "tool_trace": [],
                    "rounds": 1,
                    "tokens": 1,
                    "seconds": 0.01,
                }

            main.agent_loop.run = fake_run
            main.session_store.save_turn = lambda *args, **kwargs: True
            main.trace_store.record_trace = lambda *args, **kwargs: True
            alice = lambda: {
                "id": 1, "username": "alice",
            }
            main.app.dependency_overrides[main.require_user] = alice
            main.app.dependency_overrides[main.require_memory_user] = alice
            with TestClient(main.app) as client:
                submitted = client.post(
                    "/agent/jobs",
                    json={"text": "异步问题", "priority": 2},
                )
                assert submitted.status_code == 202, (submitted.status_code, submitted.text)
                job_id = submitted.json()["job_id"]

                status = None
                for _ in range(100):
                    status = client.get(f"/jobs/{job_id}")
                    if status.json()["status"] in {"completed", "failed"}:
                        break
                    time.sleep(0.02)
                assert status.status_code == 200
                body = status.json()
                assert body["status"] == "completed"
                assert body["payload_version"] == 1
                assert body["result"]["answer"] == "异步完成"
                assert calls and calls[0][0] == "异步问题"

                events = client.get(f"/jobs/{job_id}/events")
                assert events.status_code == 200
                assert [event["event_type"] for event in events.json()["events"]] == [
                    "queued", "completed",
                ]
                assert [event["type"] for event in events.json()["run_events"]] == [
                    "run_started", "run_finished",
                ]
                assert events.json()["run_events"][0]["payload"]["attempt"] == 0
                assert events.json()["run_events"][1]["payload"]["worker_id"]
                stream = client.get(f"/jobs/{job_id}/stream")
                assert stream.status_code == 200
                assert "event: run_event" in stream.text
                assert '"job_event_type": "completed"' in stream.text
                first_event_id = events.json()["events"][0]["event_id"]
                resumed_stream = client.get(
                    f"/jobs/{job_id}/stream?after_event_id={first_event_id}"
                )
                assert resumed_stream.status_code == 200
                assert '"job_event_type": "queued"' not in resumed_stream.text
                assert '"job_event_type": "completed"' in resumed_stream.text

                bob = lambda: {
                    "id": 2, "username": "bob",
                }
                main.app.dependency_overrides[main.require_user] = bob
                main.app.dependency_overrides[main.require_memory_user] = bob
                assert client.get(f"/jobs/{job_id}").status_code == 404
                assert client.post(f"/jobs/{job_id}/cancel").status_code == 404
        finally:
            if main._persistent_worker_supervisor is not None:
                main._persistent_worker_supervisor.shutdown()
            main._persistent_worker_supervisor = old_supervisor
            main._persistent_worker_registry = old_registry
            main.app.dependency_overrides.clear()
            main.app.dependency_overrides.update(original_overrides)
            main.agent_loop.run = old_run
            main.session_store.save_turn = old_save_turn
            main.trace_store.record_trace = old_record_trace
            session_store.DB_FILE = old_session_db
            checkpoint_store.DB_FILE = old_checkpoint_db


if __name__ == "__main__":
    test_agent_job_http_runs_and_keeps_owner_boundary()
    print("1 passed")
