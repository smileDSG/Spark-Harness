"""Durable Agent job 的提交、owner 隔离、事件 cursor 和取消接口测试。"""

from pathlib import Path
from tempfile import TemporaryDirectory
import uuid

from fastapi.testclient import TestClient

import checkpoint_store
import main
import session_store
import worker_supervisor


class _FakePersistentSupervisor:
    def submit(self, kind, payload, **kwargs):
        job_id = kwargs.get("job_id") or "fake-job-" + uuid.uuid4().hex
        checkpoint_store.enqueue_worker_job(
            job_id,
            kind=kind,
            payload=payload,
            run_id=kwargs["run_id"],
            session_id=kwargs["session_id"],
            owner_id=kwargs["owner_id"],
            priority=kwargs["priority"],
            payload_version=kwargs.get("payload_version", 1),
        )
        return worker_supervisor.PersistentJobHandle(job_id)


def test_agent_job_http_owner_cursor_and_cancel_contract():
    old_session_db = session_store.DB_FILE
    old_checkpoint_db = checkpoint_store.DB_FILE
    old_supervisor = main._persistent_worker_supervisor
    original_overrides = dict(main.app.dependency_overrides)
    with TemporaryDirectory() as temp_dir:
        db = Path(temp_dir) / "jobs.db"
        session_store.DB_FILE = db
        checkpoint_store.DB_FILE = db
        main._persistent_worker_supervisor = _FakePersistentSupervisor()
        try:
            main.app.dependency_overrides[main.require_memory_user] = lambda: {
                "id": 1, "username": "alice",
            }
            with TestClient(main.app) as client:
                created = client.post(
                    "/agent/jobs",
                    json={
                        "text": "读取 notes",
                        "priority": 3,
                    },
                )
                assert created.status_code == 202, created.text
                job = created.json()
                assert job["status"] == "queued"
                assert job["priority"] == 3
                job_id = job["job_id"]

                status = client.get(f"/jobs/{job_id}")
                assert status.status_code == 200
                assert status.json()["status"] == "queued"

                events = client.get(f"/jobs/{job_id}/events")
                assert events.status_code == 200
                assert [item["event_type"] for item in events.json()["events"]] == [
                    "queued"
                ]
                assert events.json()["run_events"][0]["type"] == "run_started"
                assert events.json()["run_events"][0]["sequence"] == (
                    events.json()["events"][0]["event_id"]
                )
                assert events.json()["run_events"][0]["payload"]["attempt"] == 0
                cursor = events.json()["events"][0]["event_id"]
                assert client.get(
                    f"/jobs/{job_id}/events?after_event_id={cursor}"
                ).json()["events"] == []
                assert client.get(
                    f"/jobs/{job_id}/events?after_event_id=-1"
                ).status_code == 400
                checkpoint_store.set_worker_job_policy(
                    "owner", "alice", max_inflight=1,
                )
                quota_response = client.post(
                    "/agent/jobs", json={"text": "第二个任务"},
                )
                assert quota_response.status_code == 429
                assert quota_response.json()["detail"]["code"] == (
                    "worker_quota_exceeded"
                )

                cancelled = client.post(
                    f"/jobs/{job_id}/cancel",
                    json={"reason": "用户停止"},
                )
                assert cancelled.status_code == 200
                assert cancelled.json()["status"] == "cancelled"

                main.app.dependency_overrides[main.require_memory_user] = lambda: {
                    "id": 2, "username": "bob",
                }
                assert client.get(f"/jobs/{job_id}").status_code == 404
                assert client.get(
                    f"/jobs/{job_id}/events"
                ).status_code == 404
                assert client.get(
                    f"/jobs/{job_id}/stream"
                ).status_code == 404
        finally:
            main.app.dependency_overrides.clear()
            main.app.dependency_overrides.update(original_overrides)
            main._persistent_worker_supervisor = old_supervisor
            session_store.DB_FILE = old_session_db
            checkpoint_store.DB_FILE = old_checkpoint_db


if __name__ == "__main__":
    test_agent_job_http_owner_cursor_and_cancel_contract()
    print("1 passed")
