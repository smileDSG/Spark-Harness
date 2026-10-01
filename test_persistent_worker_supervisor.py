"""持久化 worker 队列：claim、接管、取消和执行回归。"""

from pathlib import Path
from tempfile import TemporaryDirectory
import multiprocessing
import time
import sqlite3
from datetime import datetime

import checkpoint_store
import worker_supervisor


def _claim_worker(db_path, barrier, result_queue, worker_id):
    checkpoint_store.DB_FILE = Path(db_path)
    barrier.wait()
    claimed = checkpoint_store.claim_worker_job(worker_id, ttl_seconds=60)
    result_queue.put((worker_id, claimed["job_id"] if claimed else None))


def test_persistent_queue_claims_fifo_and_reclaims_expired_job():
    original_db = checkpoint_store.DB_FILE
    with TemporaryDirectory() as temp_dir:
        checkpoint_store.DB_FILE = Path(temp_dir) / "jobs.db"
        try:
            checkpoint_store.enqueue_worker_job(
                "job-a", kind="agent", payload={"text": "a"}, run_id="run-a",
            )
            checkpoint_store.enqueue_worker_job(
                "job-b", kind="agent", payload={"text": "b"}, run_id="run-b",
            )
            first = checkpoint_store.claim_worker_job("worker-a", ttl_seconds=60)
            second = checkpoint_store.claim_worker_job("worker-b", ttl_seconds=60)
            assert first["job_id"] == "job-a"
            assert second["job_id"] == "job-b"
            assert first["attempt"] == 1
            assert checkpoint_store.complete_worker_job(
                "job-b", "worker-b", {"answer": "b"}
            ) is True
            assert checkpoint_store.complete_worker_job(
                "job-a", "worker-a", {"answer": "a"}
            ) is True

            checkpoint_store.enqueue_worker_job(
                "job-expired", kind="agent", payload={"text": "retry"},
            )
            claimed = checkpoint_store.claim_worker_job("worker-old", ttl_seconds=60)
            assert claimed["attempt"] == 1
            conn = sqlite3.connect(str(checkpoint_store.DB_FILE))
            try:
                with conn:
                    conn.execute(
                        "UPDATE worker_jobs SET lease_expires_at = 0 WHERE job_id = ?",
                        ("job-expired",),
                    )
            finally:
                conn.close()
            takeover = checkpoint_store.claim_worker_job("worker-new", ttl_seconds=60)
            assert takeover["job_id"] == "job-expired"
            assert takeover["attempt"] == 2
            assert takeover["worker_id"] == "worker-new"
        finally:
            checkpoint_store.DB_FILE = original_db


def test_persistent_queue_cancel_marks_queued_job_without_claim():
    original_db = checkpoint_store.DB_FILE
    with TemporaryDirectory() as temp_dir:
        checkpoint_store.DB_FILE = Path(temp_dir) / "jobs.db"
        try:
            checkpoint_store.enqueue_worker_job(
                "job-cancel", kind="agent", payload={"text": "cancel"},
            )
            cancelled = checkpoint_store.cancel_worker_job(
                "job-cancel", reason="用户停止", requested_by="alice",
            )
            assert cancelled["status"] == "cancelled"
            assert cancelled["cancel_requested"] is True
            assert cancelled["cancel_reason"] == "用户停止"
            assert cancelled["cancel_requested_by"] == "alice"
            assert checkpoint_store.claim_worker_job("worker-a", ttl_seconds=60) is None
            events = checkpoint_store.list_worker_job_events("job-cancel")
            assert [event["event_type"] for event in events] == ["queued", "cancelled"]
            assert events[0]["attempt"] == 0
            assert events[0]["worker_id"] == ""
            assert events[1]["attempt"] == 0
            assert events[1]["worker_id"] == ""
        finally:
            checkpoint_store.DB_FILE = original_db


def test_cancelled_running_job_is_reclaimed_and_closed_without_handler_call():
    original_db = checkpoint_store.DB_FILE
    with TemporaryDirectory() as temp_dir:
        checkpoint_store.DB_FILE = Path(temp_dir) / "jobs.db"
        called = []
        try:
            checkpoint_store.enqueue_worker_job(
                "job-running-cancel", kind="agent", payload={"text": "stop"},
            )
            claimed = checkpoint_store.claim_worker_job("worker-old", ttl_seconds=1)
            assert claimed["status"] == "running"
            checkpoint_store.cancel_worker_job(
                "job-running-cancel", reason="用户停止", requested_by="alice",
            )
            conn = sqlite3.connect(str(checkpoint_store.DB_FILE))
            try:
                with conn:
                    conn.execute(
                        "UPDATE worker_jobs SET lease_expires_at = 0 WHERE job_id = ?",
                        ("job-running-cancel",),
                    )
            finally:
                conn.close()

            def handler(job):
                called.append(job["job_id"])
                return {"answer": "must not run"}

            supervisor = worker_supervisor.PersistentWorkerSupervisor(
                handler, max_workers=1, poll_interval=0.01,
            )
            try:
                handle = worker_supervisor.PersistentJobHandle("job-running-cancel")
                try:
                    handle.wait(timeout=2)
                    raise AssertionError("取消任务不应返回结果")
                except worker_supervisor.SupervisorJobCancelled:
                    pass
                assert called == []
                assert handle.snapshot()["status"] == "cancelled"
            finally:
                supervisor.shutdown()
            event_types = [
                event["event_type"]
                for event in checkpoint_store.list_worker_job_events("job-running-cancel")
            ]
            assert "lease_expired" in event_types
            assert "reclaimed" in event_types
            assert event_types[-1] == "cancelled"
            events = checkpoint_store.list_worker_job_events("job-running-cancel")
            lease_expired = next(event for event in events if event["event_type"] == "lease_expired")
            reclaimed = next(event for event in events if event["event_type"] == "reclaimed")
            assert lease_expired["attempt"] == 1
            assert lease_expired["worker_id"] == "worker-old"
            assert reclaimed["attempt"] == 2
            assert reclaimed["worker_id"]
            assert reclaimed["worker_id"] != "worker-old"
        finally:
            checkpoint_store.DB_FILE = original_db


def test_persistent_supervisor_reclaims_expired_job_after_restart():
    original_db = checkpoint_store.DB_FILE
    with TemporaryDirectory() as temp_dir:
        checkpoint_store.DB_FILE = Path(temp_dir) / "jobs.db"
        try:
            checkpoint_store.enqueue_worker_job(
                "job-restart", kind="agent", payload={"text": "resume"},
            )
            first = checkpoint_store.claim_worker_job("worker-before-crash", ttl_seconds=1)
            assert first["attempt"] == 1
            time.sleep(1.05)
            supervisor = worker_supervisor.PersistentWorkerSupervisor(
                lambda job: {"answer": job["payload"]["text"].upper()},
                max_workers=1, poll_interval=0.02,
            )
            try:
                handle = worker_supervisor.PersistentJobHandle("job-restart")
                assert handle.wait(timeout=2) == {"answer": "RESUME"}
                assert handle.snapshot()["attempt"] == 2
                assert handle.snapshot()["status"] == "completed"
            finally:
                supervisor.shutdown()
        finally:
            checkpoint_store.DB_FILE = original_db


def test_two_processes_claim_one_persistent_job():
    original_db = checkpoint_store.DB_FILE
    context = multiprocessing.get_context("spawn")
    with TemporaryDirectory() as temp_dir:
        db_path = str(Path(temp_dir) / "jobs.db")
        checkpoint_store.DB_FILE = Path(db_path)
        try:
            checkpoint_store.enqueue_worker_job(
                "job-race", kind="agent", payload={"text": "race"},
            )
            barrier = context.Barrier(2)
            result_queue = context.Queue()
            processes = [
                context.Process(
                    target=_claim_worker,
                    args=(db_path, barrier, result_queue, worker_id),
                )
                for worker_id in ("worker-a", "worker-b")
            ]
            for process in processes:
                process.start()
            for process in processes:
                process.join(timeout=5)
                assert process.exitcode == 0
            results = [result_queue.get(timeout=2) for _ in processes]
            assert sorted(item[1] is not None for item in results) == [False, True]
            job = checkpoint_store.load_worker_job("job-race")
            assert job["attempt"] == 1
            assert job["status"] == "running"
        finally:
            checkpoint_store.DB_FILE = original_db


def test_claim_uses_priority_then_owner_round_robin():
    original_db = checkpoint_store.DB_FILE
    with TemporaryDirectory() as temp_dir:
        checkpoint_store.DB_FILE = Path(temp_dir) / "jobs.db"
        try:
            checkpoint_store.enqueue_worker_job(
                "job-low", kind="agent", payload={}, owner_id="alice", priority=0,
            )
            checkpoint_store.enqueue_worker_job(
                "job-high", kind="agent", payload={}, owner_id="bob", priority=2,
            )
            checkpoint_store.enqueue_worker_job(
                "job-alice-2", kind="agent", payload={}, owner_id="alice", priority=0,
            )
            checkpoint_store.enqueue_worker_job(
                "job-bob-2", kind="agent", payload={}, owner_id="bob", priority=0,
            )
            first = checkpoint_store.claim_worker_job("worker-1", ttl_seconds=60)
            assert first["job_id"] == "job-high"
            second = checkpoint_store.claim_worker_job("worker-2", ttl_seconds=60)
            third = checkpoint_store.claim_worker_job("worker-3", ttl_seconds=60)
            assert second["owner_id"] == "alice"
            assert third["owner_id"] == "bob"
        finally:
            checkpoint_store.DB_FILE = original_db


def test_weighted_owner_policy_preserves_long_term_claim_ratio():
    original_db = checkpoint_store.DB_FILE
    with TemporaryDirectory() as temp_dir:
        checkpoint_store.DB_FILE = Path(temp_dir) / "jobs.db"
        try:
            checkpoint_store.set_worker_job_policy("owner", "alice", weight=2)
            checkpoint_store.set_worker_job_policy("owner", "bob", weight=1)
            for index in range(20):
                checkpoint_store.enqueue_worker_job(
                    f"job-alice-{index:02d}", kind="agent", payload={},
                    owner_id="alice", priority=0,
                )
                checkpoint_store.enqueue_worker_job(
                    f"job-bob-{index:02d}", kind="agent", payload={},
                    owner_id="bob", priority=0,
                )

            claimed_owners = []
            for index in range(30):
                claimed = checkpoint_store.claim_worker_job(
                    f"worker-weight-{index}", ttl_seconds=60,
                )
                assert claimed is not None
                claimed_owners.append(claimed["owner_id"])
                assert checkpoint_store.complete_worker_job(
                    claimed["job_id"], claimed["worker_id"], {"ok": True},
                ) is True

            assert claimed_owners.count("alice") == 20
            assert claimed_owners.count("bob") == 10
        finally:
            checkpoint_store.DB_FILE = original_db


def test_owner_max_active_blocks_second_claim_but_other_owner_can_claim():
    original_db = checkpoint_store.DB_FILE
    with TemporaryDirectory() as temp_dir:
        checkpoint_store.DB_FILE = Path(temp_dir) / "jobs.db"
        try:
            policy = checkpoint_store.set_worker_job_policy(
                "owner", "alice", max_active=1,
            )
            assert policy["max_active"] == 1
            checkpoint_store.enqueue_worker_job(
                "job-alice-1", kind="agent", payload={}, owner_id="alice",
            )
            checkpoint_store.enqueue_worker_job(
                "job-alice-2", kind="agent", payload={}, owner_id="alice",
            )
            checkpoint_store.enqueue_worker_job(
                "job-bob-1", kind="agent", payload={}, owner_id="bob",
            )

            first = checkpoint_store.claim_worker_job("worker-active-1", ttl_seconds=60)
            assert first is not None
            assert first["owner_id"] == "alice"
            second = checkpoint_store.claim_worker_job("worker-active-2", ttl_seconds=60)
            assert second is not None
            assert second["owner_id"] == "bob"
            assert checkpoint_store.claim_worker_job("worker-active-3", ttl_seconds=60) is None
        finally:
            checkpoint_store.DB_FILE = original_db


def test_claim_does_not_hide_later_owner_behind_quota_blocked_jobs():
    original_db = checkpoint_store.DB_FILE
    with TemporaryDirectory() as temp_dir:
        checkpoint_store.DB_FILE = Path(temp_dir) / "jobs.db"
        try:
            checkpoint_store.set_worker_job_policy(
                "owner", "alice", max_active=1,
            )
            checkpoint_store.enqueue_worker_job(
                "job-alice-running", kind="agent", payload={}, owner_id="alice",
            )
            first = checkpoint_store.claim_worker_job("worker-blocking", ttl_seconds=60)
            assert first is not None
            assert first["owner_id"] == "alice"

            now = datetime.now().isoformat()
            conn = sqlite3.connect(str(checkpoint_store.DB_FILE))
            try:
                with conn:
                    for index in range(1000):
                        conn.execute(
                            """
                            INSERT INTO worker_jobs(
                                job_id, run_id, session_id, owner_id, kind, priority,
                                payload_version, payload_json, status, attempt,
                                cancel_requested, cancel_reason, cancel_requested_by,
                                created_at, updated_at
                            ) VALUES (?, '', '', 'alice', 'agent', 0, 1, '{}',
                                      'queued', 0, 0, '', '', ?, ?)
                            """,
                            (f"job-alice-blocked-{index:04d}", now, now),
                        )
                    conn.execute(
                        """
                        INSERT INTO worker_jobs(
                            job_id, run_id, session_id, owner_id, kind, priority,
                            payload_version, payload_json, status, attempt,
                            cancel_requested, cancel_reason, cancel_requested_by,
                            created_at, updated_at
                        ) VALUES ('job-bob-later', '', '', 'bob', 'agent', 0, 1, '{}',
                                  'queued', 0, 0, '', '', ?, ?)
                        """,
                        (now, now),
                    )
            finally:
                conn.close()

            second = checkpoint_store.claim_worker_job("worker-bob", ttl_seconds=60)
            assert second is not None
            assert second["job_id"] == "job-bob-later"
            assert second["owner_id"] == "bob"
        finally:
            checkpoint_store.DB_FILE = original_db


def test_worker_policy_survives_database_reopen():
    original_db = checkpoint_store.DB_FILE
    with TemporaryDirectory() as temp_dir:
        checkpoint_store.DB_FILE = Path(temp_dir) / "jobs.db"
        try:
            checkpoint_store.set_worker_job_policy(
                "owner", "alice", weight=3, max_active=2,
            )
            checkpoint_store.init_db()
            policy = checkpoint_store.get_worker_job_policy("owner", "alice")
            assert policy["weight"] == 3
            assert policy["max_active"] == 2
        finally:
            checkpoint_store.DB_FILE = original_db


def test_dynamic_policy_changes_are_audited_and_apply_to_future_claims():
    original_db = checkpoint_store.DB_FILE
    with TemporaryDirectory() as temp_dir:
        checkpoint_store.DB_FILE = Path(temp_dir) / "jobs.db"
        try:
            checkpoint_store.set_worker_job_policy(
                "owner", "alice", max_active=1, actor_id="quota-admin",
            )
            checkpoint_store.enqueue_worker_job(
                "job-dynamic-1", kind="agent", payload={}, owner_id="alice",
            )
            checkpoint_store.enqueue_worker_job(
                "job-dynamic-2", kind="agent", payload={}, owner_id="alice",
            )
            first = checkpoint_store.claim_worker_job("worker-dynamic-1", ttl_seconds=60)
            assert first is not None
            assert checkpoint_store.claim_worker_job("worker-dynamic-blocked", ttl_seconds=60) is None

            checkpoint_store.set_worker_job_policy(
                "owner", "alice", max_active=2, actor_id="quota-admin",
            )
            second = checkpoint_store.claim_worker_job("worker-dynamic-2", ttl_seconds=60)
            assert second is not None

            checkpoint_store.set_worker_job_policy(
                "owner", "alice", max_active=1, actor_id="quota-admin",
            )
            assert checkpoint_store.claim_worker_job("worker-dynamic-after-shrink", ttl_seconds=60) is None

            assert checkpoint_store.clear_worker_job_policy(
                "owner", "alice", actor_id="quota-admin",
            ) is True
            events = checkpoint_store.list_worker_job_policy_events(
                "owner", "alice", limit=10,
            )
            assert [event["event_type"] for event in events] == [
                "created", "updated", "updated", "deleted",
            ]
            assert events[0]["actor_id"] == "quota-admin"
            assert events[1]["previous"]["max_active"] == 1
            assert events[1]["current"]["max_active"] == 2
            assert events[-1]["current"] is None
        finally:
            checkpoint_store.DB_FILE = original_db


def test_session_weight_is_fairness_identity_when_owner_is_missing():
    original_db = checkpoint_store.DB_FILE
    with TemporaryDirectory() as temp_dir:
        checkpoint_store.DB_FILE = Path(temp_dir) / "jobs.db"
        try:
            checkpoint_store.set_worker_job_policy("session", "session-a", weight=2)
            checkpoint_store.set_worker_job_policy("session", "session-b", weight=1)
            for index in range(20):
                checkpoint_store.enqueue_worker_job(
                    f"job-session-a-{index:02d}", kind="agent", payload={},
                    session_id="session-a", priority=0,
                )
                checkpoint_store.enqueue_worker_job(
                    f"job-session-b-{index:02d}", kind="agent", payload={},
                    session_id="session-b", priority=0,
                )

            claimed_sessions = []
            for index in range(30):
                claimed = checkpoint_store.claim_worker_job(
                    f"worker-session-weight-{index}", ttl_seconds=60,
                )
                assert claimed is not None
                claimed_sessions.append(claimed["session_id"])
                assert checkpoint_store.complete_worker_job(
                    claimed["job_id"], claimed["worker_id"], {"ok": True},
                ) is True

            assert claimed_sessions.count("session-a") == 20
            assert claimed_sessions.count("session-b") == 10
        finally:
            checkpoint_store.DB_FILE = original_db


def test_max_inflight_is_admission_quota():
    original_db = checkpoint_store.DB_FILE
    with TemporaryDirectory() as temp_dir:
        checkpoint_store.DB_FILE = Path(temp_dir) / "jobs.db"
        try:
            checkpoint_store.set_worker_job_policy(
                "owner", "alice", max_inflight=1,
            )
            checkpoint_store.enqueue_worker_job(
                "job-inflight-1", kind="agent", payload={}, owner_id="alice",
            )
            try:
                checkpoint_store.enqueue_worker_job(
                    "job-inflight-2", kind="agent", payload={}, owner_id="alice",
                )
                raise AssertionError("超过 max_inflight 必须拒绝入队")
            except checkpoint_store.WorkerQuotaExceeded as err:
                assert err.scope_type == "owner"
                assert err.limit_name == "max_inflight"
                assert err.current == 1
        finally:
            checkpoint_store.DB_FILE = original_db


def test_session_max_inflight_applies_without_owner_identity():
    original_db = checkpoint_store.DB_FILE
    with TemporaryDirectory() as temp_dir:
        checkpoint_store.DB_FILE = Path(temp_dir) / "jobs.db"
        try:
            checkpoint_store.set_worker_job_policy(
                "session", "session-limited", max_inflight=1,
            )
            checkpoint_store.enqueue_worker_job(
                "job-session-1", kind="agent", payload={}, session_id="session-limited",
            )
            try:
                checkpoint_store.enqueue_worker_job(
                    "job-session-2", kind="agent", payload={}, session_id="session-limited",
                )
                raise AssertionError("session max_inflight 必须限制无 owner 的任务")
            except checkpoint_store.WorkerQuotaExceeded as err:
                assert err.scope_type == "session"
                assert err.scope_id == "session-limited"
        finally:
            checkpoint_store.DB_FILE = original_db


def test_aging_prevents_starvation_under_sustained_high_priority_stream():
    original_db = checkpoint_store.DB_FILE
    with TemporaryDirectory() as temp_dir:
        checkpoint_store.DB_FILE = Path(temp_dir) / "jobs.db"
        try:
            checkpoint_store.enqueue_worker_job(
                "job-aged-low", kind="agent", payload={}, owner_id="alice", priority=0,
            )
            conn = sqlite3.connect(str(checkpoint_store.DB_FILE))
            try:
                with conn:
                    conn.execute(
                        "UPDATE worker_jobs SET created_at = ? WHERE job_id = ?",
                        (datetime.fromtimestamp(time.time() - 180).isoformat(), "job-aged-low"),
                    )
            finally:
                conn.close()

            for index in range(40):
                checkpoint_store.enqueue_worker_job(
                    f"job-high-{index}", kind="agent", payload={},
                    owner_id="bob", priority=2,
                )

            claimed_ids = []
            for index in range(41):
                claimed = checkpoint_store.claim_worker_job(
                    f"worker-{index}", ttl_seconds=60,
                )
                assert claimed is not None
                claimed_ids.append(claimed["job_id"])
                assert checkpoint_store.complete_worker_job(
                    claimed["job_id"], claimed["worker_id"], {"ok": True},
                ) is True

            assert claimed_ids[0] == "job-aged-low"
            assert len(claimed_ids) == 41
        finally:
            checkpoint_store.DB_FILE = original_db


def test_low_priority_job_has_bounded_wait_during_dynamic_high_priority_burst():
    """用可重复的时间推进模拟高优先级持续进入，验证低任务有服务上界。"""
    original_db = checkpoint_store.DB_FILE
    with TemporaryDirectory() as temp_dir:
        checkpoint_store.DB_FILE = Path(temp_dir) / "jobs.db"
        try:
            checkpoint_store.enqueue_worker_job(
                "job-burst-low", kind="agent", payload={},
                owner_id="alice", priority=0,
            )
            low_claim_index = None
            for index in range(12):
                checkpoint_store.enqueue_worker_job(
                    f"job-burst-high-{index:02d}", kind="agent", payload={},
                    owner_id="bob", priority=5,
                )
                conn = sqlite3.connect(str(checkpoint_store.DB_FILE))
                try:
                    with conn:
                        conn.execute(
                            "UPDATE worker_jobs SET created_at = ? WHERE job_id = ?",
                            (
                                datetime.fromtimestamp(
                                    time.time() - index * 60,
                                ).isoformat(),
                                "job-burst-low",
                            ),
                        )
                finally:
                    conn.close()

                claimed = checkpoint_store.claim_worker_job(
                    f"worker-burst-{index}", ttl_seconds=60,
                )
                assert claimed is not None
                assert checkpoint_store.complete_worker_job(
                    claimed["job_id"], claimed["worker_id"], {"ok": True},
                ) is True
                if claimed["job_id"] == "job-burst-low":
                    low_claim_index = index
                    break

            assert low_claim_index is not None
            # priority gap is 5; the sixth simulated minute makes aging tie it.
            assert low_claim_index <= 6
        finally:
            checkpoint_store.DB_FILE = original_db


def test_aging_bound_holds_with_high_priority_jobs_arriving_one_by_one():
    original_db = checkpoint_store.DB_FILE
    with TemporaryDirectory() as temp_dir:
        checkpoint_store.DB_FILE = Path(temp_dir) / "jobs.db"
        try:
            checkpoint_store.enqueue_worker_job(
                "job-continuous-low", kind="agent", payload={},
                owner_id="alice", priority=0,
            )
            conn = sqlite3.connect(str(checkpoint_store.DB_FILE))
            try:
                with conn:
                    conn.execute(
                        "UPDATE worker_jobs SET created_at = ? WHERE job_id = ?",
                        (
                            datetime.fromtimestamp(time.time() - 120).isoformat(),
                            "job-continuous-low",
                        ),
                    )
            finally:
                conn.close()

            low_claim_index = None
            for index in range(40):
                checkpoint_store.enqueue_worker_job(
                    f"job-continuous-high-{index:02d}", kind="agent", payload={},
                    owner_id="bob", priority=2,
                )
                claimed = checkpoint_store.claim_worker_job(
                    f"worker-continuous-{index}", ttl_seconds=60,
                )
                assert claimed is not None
                assert checkpoint_store.complete_worker_job(
                    claimed["job_id"], claimed["worker_id"], {"ok": True},
                ) is True
                if claimed["job_id"] == "job-continuous-low":
                    low_claim_index = index
                    break

            assert low_claim_index is not None
            assert low_claim_index <= 1
        finally:
            checkpoint_store.DB_FILE = original_db


def test_low_priority_wait_p99_proxy_under_sustained_stream():
    """用确定性服务窗口估算低优先级任务的最坏等待上界。"""
    original_db = checkpoint_store.DB_FILE
    with TemporaryDirectory() as temp_dir:
        checkpoint_store.DB_FILE = Path(temp_dir) / "jobs.db"
        try:
            low_count = 20
            for index in range(low_count):
                checkpoint_store.enqueue_worker_job(
                    f"job-p99-low-{index:02d}", kind="agent", payload={},
                    owner_id="low", priority=0,
                )

            claim_windows = []
            for window in range(40):
                checkpoint_store.enqueue_worker_job(
                    f"job-p99-high-{window:02d}", kind="agent", payload={},
                    owner_id="high", priority=5,
                )
                conn = sqlite3.connect(str(checkpoint_store.DB_FILE))
                try:
                    with conn:
                        conn.execute(
                            "UPDATE worker_jobs SET created_at = ? "
                            "WHERE owner_id = ? AND status = 'queued'",
                            (
                                datetime.fromtimestamp(
                                    time.time() - (window + 1) * 60,
                                ).isoformat(),
                                "low",
                            ),
                        )
                finally:
                    conn.close()

                claimed = checkpoint_store.claim_worker_job(
                    f"worker-p99-{window:02d}", ttl_seconds=60,
                )
                assert claimed is not None
                assert checkpoint_store.complete_worker_job(
                    claimed["job_id"], claimed["worker_id"], {"ok": True},
                ) is True
                if claimed["owner_id"] == "low":
                    claim_windows.append(window)
                if len(claim_windows) == low_count:
                    break

            assert len(claim_windows) == low_count
            # n=20 时 P99 采用最大观测值；这是当前确定性模型的 worst-case proxy。
            assert max(claim_windows) <= 25
        finally:
            checkpoint_store.DB_FILE = original_db


def test_retryable_worker_error_requeues_then_completes():
    original_db = checkpoint_store.DB_FILE
    with TemporaryDirectory() as temp_dir:
        checkpoint_store.DB_FILE = Path(temp_dir) / "jobs.db"
        calls = []

        def handler(job):
            calls.append(job["attempt"])
            if len(calls) == 1:
                raise worker_supervisor.RetryableWorkerError("temporary connector error")
            return {"answer": "ok"}

        supervisor = worker_supervisor.PersistentWorkerSupervisor(
            handler, max_workers=1, max_attempts=2, poll_interval=0.01,
        )
        try:
            handle = supervisor.submit(
                "agent", {}, job_id="job-retry", owner_id="alice",
            )
            assert handle.wait(timeout=2) == {"answer": "ok"}
            assert calls == [1, 2]
            assert handle.snapshot()["attempt"] == 2
            event_types = [
                event["event_type"]
                for event in checkpoint_store.list_worker_job_events("job-retry")
            ]
            assert "retry_scheduled" in event_types
            assert event_types[-1] == "completed"
        finally:
            supervisor.shutdown()
            checkpoint_store.DB_FILE = original_db


def test_retryable_worker_error_stops_at_max_attempts():
    original_db = checkpoint_store.DB_FILE
    with TemporaryDirectory() as temp_dir:
        checkpoint_store.DB_FILE = Path(temp_dir) / "jobs.db"
        calls = []

        def handler(job):
            calls.append(job["attempt"])
            raise worker_supervisor.RetryableWorkerError("still temporary")

        supervisor = worker_supervisor.PersistentWorkerSupervisor(
            handler, max_workers=1, max_attempts=2, poll_interval=0.01,
        )
        try:
            handle = supervisor.submit("agent", {}, job_id="job-retry-limit")
            try:
                handle.wait(timeout=2)
                raise AssertionError("超过最大 attempt 后必须失败")
            except worker_supervisor.SupervisorError as err:
                assert "still temporary" in str(err)
            assert calls == [1, 2]
            assert handle.snapshot()["status"] == "failed"
            event_types = [
                event["event_type"]
                for event in checkpoint_store.list_worker_job_events("job-retry-limit")
            ]
            assert event_types[-1] == "failed"
        finally:
            supervisor.shutdown()
            checkpoint_store.DB_FILE = original_db


def test_persistent_supervisor_runs_handler_and_handle_can_wait():
    original_db = checkpoint_store.DB_FILE
    with TemporaryDirectory() as temp_dir:
        checkpoint_store.DB_FILE = Path(temp_dir) / "jobs.db"
        seen = []

        def handler(job):
            seen.append(job["payload"]["text"])
            return {"answer": job["payload"]["text"].upper()}

        supervisor = worker_supervisor.PersistentWorkerSupervisor(
            handler, max_workers=1, lease_ttl_seconds=1, poll_interval=0.01,
        )
        try:
            handle = supervisor.submit(
                "agent", {"text": "hello"}, job_id="job-handler",
            )
            assert handle.wait(timeout=2) == {"answer": "HELLO"}
            snapshot = handle.snapshot()
            assert snapshot["status"] == "completed"
            assert snapshot["attempt"] == 1
            assert seen == ["hello"]
        finally:
            supervisor.shutdown()
            checkpoint_store.DB_FILE = original_db


def test_handler_registry_routes_kind_and_payload_version():
    registry = worker_supervisor.WorkerHandlerRegistry()
    registry.register(
        "agent", lambda job: {"answer": job["payload"]["text"].upper()},
    )
    registry.register(
        "agent", lambda job: {"answer": "v2:" + job["payload"]["text"]},
        payload_version=2,
    )
    assert registry.dispatch({
        "kind": "agent", "payload_version": 1, "payload": {"text": "hi"},
    }) == {"answer": "HI"}
    assert registry.dispatch({
        "kind": "agent", "payload_version": 2, "payload": {"text": "hi"},
    }) == {"answer": "v2:hi"}
    assert registry.describe() == [
        {"kind": "agent", "payload_version": 1},
        {"kind": "agent", "payload_version": 2},
    ]
    try:
        registry.resolve("missing")
        raise AssertionError("未知 handler 必须失败")
    except worker_supervisor.WorkerHandlerNotFound:
        pass


def test_persistent_supervisor_accepts_handler_registry_and_persists_version():
    original_db = checkpoint_store.DB_FILE
    with TemporaryDirectory() as temp_dir:
        checkpoint_store.DB_FILE = Path(temp_dir) / "jobs.db"
        registry = worker_supervisor.WorkerHandlerRegistry()
        registry.register(
            "agent", lambda job: {"answer": job["payload"]["text"].upper()},
            payload_version=2,
        )
        supervisor = worker_supervisor.PersistentWorkerSupervisor(
            registry, max_workers=1, poll_interval=0.01,
        )
        try:
            handle = supervisor.submit(
                "agent", {"text": "hello"}, job_id="job-versioned",
                payload_version=2,
            )
            assert handle.wait(timeout=2) == {"answer": "HELLO"}
            snapshot = handle.snapshot()
            assert snapshot["payload_version"] == 2
            assert snapshot["status"] == "completed"
        finally:
            supervisor.shutdown()
            checkpoint_store.DB_FILE = original_db


if __name__ == "__main__":
    test_persistent_queue_claims_fifo_and_reclaims_expired_job()
    test_persistent_queue_cancel_marks_queued_job_without_claim()
    test_cancelled_running_job_is_reclaimed_and_closed_without_handler_call()
    test_persistent_supervisor_reclaims_expired_job_after_restart()
    test_two_processes_claim_one_persistent_job()
    test_claim_uses_priority_then_owner_round_robin()
    test_weighted_owner_policy_preserves_long_term_claim_ratio()
    test_owner_max_active_blocks_second_claim_but_other_owner_can_claim()
    test_claim_does_not_hide_later_owner_behind_quota_blocked_jobs()
    test_worker_policy_survives_database_reopen()
    test_dynamic_policy_changes_are_audited_and_apply_to_future_claims()
    test_session_weight_is_fairness_identity_when_owner_is_missing()
    test_max_inflight_is_admission_quota()
    test_session_max_inflight_applies_without_owner_identity()
    test_aging_prevents_starvation_under_sustained_high_priority_stream()
    test_aging_bound_holds_with_high_priority_jobs_arriving_one_by_one()
    test_low_priority_wait_p99_proxy_under_sustained_stream()
    test_low_priority_job_has_bounded_wait_during_dynamic_high_priority_burst()
    test_retryable_worker_error_requeues_then_completes()
    test_retryable_worker_error_stops_at_max_attempts()
    test_persistent_supervisor_runs_handler_and_handle_can_wait()
    test_handler_registry_routes_kind_and_payload_version()
    test_persistent_supervisor_accepts_handler_registry_and_persists_version()
    print("23 passed")
