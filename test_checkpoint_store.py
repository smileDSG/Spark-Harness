"""SQLite RunState checkpoint 的确定性测试。"""

from pathlib import Path
from tempfile import TemporaryDirectory
import sqlite3
import time

import checkpoint_store
from contracts import ModeDecision, PlanStep, RunState, TaskLedger, ToolAction, ToolObservation


def test_save_and_load_checkpoint_round_trip():
    original_db = checkpoint_store.DB_FILE
    with TemporaryDirectory() as temp_dir:
        checkpoint_store.DB_FILE = Path(temp_dir) / "checkpoints.db"
        try:
            state = RunState(
                run_id="run-save",
                session_id="session-1",
                status="paused",
                goal="整理资料",
                mode_decision=ModeDecision(mode="plan", needs_tools=True),
                plan_version=1,
                steps=[PlanStep(id=1, goal="读取资料", status="done", summary="完成")],
                pause_reason="等待用户补充",
            )

            checkpoint_store.save_checkpoint(state)
            restored = checkpoint_store.load_checkpoint("run-save")

            assert restored == state
        finally:
            checkpoint_store.DB_FILE = original_db


def test_task_ledger_is_persisted_with_checkpoint_and_has_independent_cas():
    original_db = checkpoint_store.DB_FILE
    with TemporaryDirectory() as temp_dir:
        checkpoint_store.DB_FILE = Path(temp_dir) / "checkpoints.db"
        try:
            ledger = TaskLedger(
                task_id="task-ledger",
                run_id="run-ledger-state",
                goal="核对结果",
                status="running",
                state_version=1,
            )
            state = RunState(
                run_id="run-ledger-state",
                task_id="task-ledger",
                goal="核对结果",
                state_version=1,
                mode_decision=ModeDecision(mode="plan"),
                task_ledger=ledger,
            )
            checkpoint_store.save_checkpoint(state)

            embedded = checkpoint_store.load_checkpoint("run-ledger-state")
            independent = checkpoint_store.load_task_ledger("run-ledger-state")
            assert embedded.task_ledger == ledger
            assert independent == ledger

            updated = ledger.model_copy(update={"status": "paused", "state_version": 2})
            checkpoint_store.save_task_ledger(updated, expected_state_version=1)
            assert checkpoint_store.load_task_ledger("run-ledger-state").status == "paused"

            stale = ledger.model_copy(update={"state_version": 2})
            try:
                checkpoint_store.save_task_ledger(stale, expected_state_version=1)
            except checkpoint_store.CheckpointConflictError as err:
                assert err.actual_state_version == 2
            else:
                raise AssertionError("旧 Task Ledger 版本必须被 CAS 拒绝")

            state_v2 = state.model_copy(update={
                "state_version": 2,
                "task_ledger": updated,
            })
            checkpoint_store.save_checkpoint(state_v2, expected_state_version=1)
            assert checkpoint_store.load_task_ledger("run-ledger-state").state_version == 2
        finally:
            checkpoint_store.DB_FILE = original_db


def test_incompatible_version_keeps_raw_snapshot_and_delete_is_explicit():
    original_db = checkpoint_store.DB_FILE
    with TemporaryDirectory() as temp_dir:
        checkpoint_store.DB_FILE = Path(temp_dir) / "checkpoints.db"
        try:
            checkpoint_store.init_db()
            raw_state = '{"future": true}'
            conn = sqlite3.connect(str(checkpoint_store.DB_FILE))
            try:
                with conn:
                    conn.execute(
                        "INSERT INTO run_checkpoints "
                        "(run_id, session_id, version, status, state_json, updated_at) "
                        "VALUES (?, ?, ?, ?, ?, ?)",
                        ("run-future", "s1", 999, "paused", raw_state, "2026-09-25 00:00:00"),
                    )
            finally:
                conn.close()

            try:
                checkpoint_store.load_checkpoint("run-future")
                raise AssertionError("应拒绝不兼容版本")
            except checkpoint_store.CheckpointVersionError as err:
                assert err.raw_state == raw_state

            assert checkpoint_store.delete_checkpoint("run-future") is True
            assert checkpoint_store.load_checkpoint("run-future") is None
            assert checkpoint_store.delete_checkpoint("run-future") is False
        finally:
            checkpoint_store.DB_FILE = original_db


def test_save_checkpoint_uses_state_version_compare_and_swap():
    original_db = checkpoint_store.DB_FILE
    with TemporaryDirectory() as temp_dir:
        checkpoint_store.DB_FILE = Path(temp_dir) / "checkpoints.db"
        try:
            state = RunState(
                run_id="run-cas",
                status="paused",
                goal="等待确认",
                mode_decision=ModeDecision(mode="react"),
                state_version=1,
            )
            checkpoint_store.save_checkpoint(state)

            updated = state.model_copy(update={"state_version": 2, "pause_reason": "新问题"})
            checkpoint_store.save_checkpoint(updated, expected_state_version=1)
            assert checkpoint_store.load_checkpoint("run-cas").state_version == 2

            stale = updated.model_copy(update={"state_version": 3, "pause_reason": "旧写入"})
            try:
                checkpoint_store.save_checkpoint(stale, expected_state_version=1)
                raise AssertionError("旧 state_version 必须被 CAS 拒绝")
            except checkpoint_store.CheckpointConflictError as err:
                assert err.run_id == "run-cas"
                assert err.expected_state_version == 1
                assert err.actual_state_version == 2
        finally:
            checkpoint_store.DB_FILE = original_db


def test_checkpoint_lease_allows_single_owner_and_expired_takeover():
    original_db = checkpoint_store.DB_FILE
    with TemporaryDirectory() as temp_dir:
        checkpoint_store.DB_FILE = Path(temp_dir) / "checkpoints.db"
        try:
            assert checkpoint_store.acquire_lease("run-lease", "worker-a", ttl_seconds=60)
            try:
                checkpoint_store.acquire_lease("run-lease", "worker-b", ttl_seconds=60)
                raise AssertionError("未过期租约不能被第二个 worker 抢占")
            except checkpoint_store.LeaseConflictError:
                pass

            assert checkpoint_store.renew_lease("run-lease", "worker-a", ttl_seconds=60)
            assert checkpoint_store.release_lease("run-lease", "worker-a") is True
            assert checkpoint_store.acquire_lease("run-lease", "worker-b", ttl_seconds=60)
            assert checkpoint_store.release_lease("run-lease", "worker-a") is False
            assert checkpoint_store.release_lease("run-lease", "worker-b") is True
        finally:
            checkpoint_store.DB_FILE = original_db


def test_expired_checkpoint_lease_can_be_taken_over():
    original_db = checkpoint_store.DB_FILE
    with TemporaryDirectory() as temp_dir:
        checkpoint_store.DB_FILE = Path(temp_dir) / "checkpoints.db"
        try:
            checkpoint_store.init_db()
            conn = sqlite3.connect(str(checkpoint_store.DB_FILE))
            try:
                with conn:
                    conn.execute(
                        "INSERT INTO run_leases(run_id, owner_id, expires_at, updated_at) "
                        "VALUES (?, ?, ?, ?)",
                        ("run-expired", "worker-a", 0, "2026-01-01T00:00:00"),
                    )
            finally:
                conn.close()
            assert checkpoint_store.acquire_lease("run-expired", "worker-b", ttl_seconds=60)
        finally:
            checkpoint_store.DB_FILE = original_db


def test_lease_guard_pulses_and_rejects_lost_owner():
    original_db = checkpoint_store.DB_FILE
    with TemporaryDirectory() as temp_dir:
        checkpoint_store.DB_FILE = Path(temp_dir) / "checkpoints.db"
        try:
            assert checkpoint_store.acquire_lease("run-guard", "worker-a", ttl_seconds=60)
            guard = checkpoint_store.LeaseGuard("run-guard", "worker-a", ttl_seconds=60)
            assert guard.pulse() is True

            assert checkpoint_store.release_lease("run-guard", "worker-a") is True
            try:
                guard.pulse()
                raise AssertionError("租约失效后必须停止继续提交")
            except checkpoint_store.LeaseLostError as err:
                assert err.run_id == "run-guard"
                assert err.owner_id == "worker-a"
                assert guard.lost is True
        finally:
            checkpoint_store.DB_FILE = original_db


def test_lease_guard_heartbeat_has_explicit_lifecycle():
    original_db = checkpoint_store.DB_FILE
    with TemporaryDirectory() as temp_dir:
        checkpoint_store.DB_FILE = Path(temp_dir) / "checkpoints.db"
        try:
            assert checkpoint_store.acquire_lease("run-heartbeat", "worker-a", ttl_seconds=60)
            guard = checkpoint_store.LeaseGuard("run-heartbeat", "worker-a", ttl_seconds=60)
            guard.start(interval_seconds=0.01)
            assert guard._thread is not None
            guard.stop()
            assert guard._thread is None
            assert checkpoint_store.release_lease("run-heartbeat", "worker-a") is True
        finally:
            checkpoint_store.DB_FILE = original_db


def test_load_latest_paused_checkpoint_is_scoped_to_session():
    original_db = checkpoint_store.DB_FILE
    with TemporaryDirectory() as temp_dir:
        checkpoint_store.DB_FILE = Path(temp_dir) / "checkpoints.db"
        try:
            for run_id, session_id, status in (
                ("run-old", "session-a", "paused"),
                ("run-done", "session-a", "completed"),
                ("run-other", "session-b", "paused"),
            ):
                checkpoint_store.save_checkpoint(RunState(
                    run_id=run_id,
                    session_id=session_id,
                    status=status,
                    goal=run_id,
                    mode_decision=ModeDecision(mode="react"),
                ))
            restored = checkpoint_store.load_latest_paused_checkpoint("session-a")
            assert restored is not None
            assert restored.run_id == "run-old"
            assert checkpoint_store.load_latest_paused_checkpoint("missing") is None
        finally:
            checkpoint_store.DB_FILE = original_db


def test_operation_ledger_records_started_and_replays_observation():
    original_db = checkpoint_store.DB_FILE
    with TemporaryDirectory() as temp_dir:
        checkpoint_store.DB_FILE = Path(temp_dir) / "checkpoints.db"
        try:
            action = ToolAction(
                id="action-ledger",
                operation_id="op-ledger",
                name="append_file",
                args={"path": "a.md", "content": "一次"},
                risk="high",
            )
            checkpoint_store.record_operation_started("run-ledger", action)
            started = checkpoint_store.load_operation("op-ledger")
            assert started["status"] == "started"
            assert started["observation"] is None

            from contracts import ToolObservation
            observation = ToolObservation(
                action_id=action.id,
                operation_id=action.operation_id,
                tool=action.name,
                ok=True,
                content="追加成功",
                summary="追加成功",
                effect_status="succeeded",
            )
            checkpoint_store.record_operation_observation("run-ledger", observation)
            restored = checkpoint_store.load_operation("op-ledger")
            assert restored["status"] == "succeeded"
            assert restored["observation"] == observation
        finally:
            checkpoint_store.DB_FILE = original_db


def test_operation_ledger_preserves_success_and_scopes_run_id():
    original_db = checkpoint_store.DB_FILE
    with TemporaryDirectory() as temp_dir:
        checkpoint_store.DB_FILE = Path(temp_dir) / "checkpoints.db"
        try:
            action = ToolAction(
                id="action-terminal",
                operation_id="op-terminal",
                name="append_file",
                args={"path": "a.md", "content": "一次"},
                risk="high",
            )
            checkpoint_store.record_operation_started("run-owner", action)
            success = ToolObservation(
                action_id=action.id,
                operation_id=action.operation_id,
                tool=action.name,
                ok=True,
                content="已追加",
                summary="已追加",
                effect_status="succeeded",
            )
            checkpoint_store.record_operation_observation("run-owner", success)

            # 迟到的 started 不得把成功终态降级，跨 run 也不得回放。
            checkpoint_store.record_operation_started("run-owner", action)
            restored = checkpoint_store.load_operation("op-terminal", run_id="run-owner")
            assert restored["status"] == "succeeded"
            try:
                checkpoint_store.load_operation("op-terminal", run_id="run-other")
            except checkpoint_store.OperationConflictError:
                pass
            else:
                raise AssertionError("跨 run 查询 operation 应失败")
        finally:
            checkpoint_store.DB_FILE = original_db


def test_retryable_failed_operation_can_start_again_with_same_operation_id():
    original_db = checkpoint_store.DB_FILE
    with TemporaryDirectory() as temp_dir:
        checkpoint_store.DB_FILE = Path(temp_dir) / "checkpoints.db"
        try:
            action = ToolAction(
                id="action-retry-ledger",
                operation_id="op-retry-ledger",
                name="append_file",
                args={"path": "a.md", "content": "一次"},
                risk="high",
            )
            checkpoint_store.record_operation_started("run-retry", action)
            checkpoint_store.record_operation_observation(
                "run-retry",
                ToolObservation(
                    action_id=action.id,
                    operation_id=action.operation_id,
                    tool=action.name,
                    ok=False,
                    content="文件被系统锁住",
                    summary="文件被锁住",
                    retryable=True,
                    effect_status="failed",
                ),
            )
            assert checkpoint_store.load_operation("op-retry-ledger")["status"] == "failed"
            checkpoint_store.record_operation_started("run-retry", action)
            assert checkpoint_store.load_operation("op-retry-ledger")["status"] == "started"
        finally:
            checkpoint_store.DB_FILE = original_db


def test_checkpoint_write_is_fenced_after_lease_takeover():
    original_db = checkpoint_store.DB_FILE
    with TemporaryDirectory() as temp_dir:
        checkpoint_store.DB_FILE = Path(temp_dir) / "checkpoints.db"
        try:
            state = RunState(
                run_id="run-fenced",
                status="running",
                goal="所有权测试",
                mode_decision=ModeDecision(mode="react"),
                state_version=1,
            )
            checkpoint_store.acquire_lease("run-fenced", "worker-a", ttl_seconds=60)
            checkpoint_store.save_checkpoint(state, lease_owner="worker-a")
            checkpoint_store.release_lease("run-fenced", "worker-a")
            checkpoint_store.acquire_lease("run-fenced", "worker-b", ttl_seconds=60)

            stale = state.model_copy(update={"state_version": 2, "goal": "旧 worker 不应覆盖"})
            try:
                checkpoint_store.save_checkpoint(stale, lease_owner="worker-a")
                raise AssertionError("失去租约的 worker 不得写 checkpoint")
            except checkpoint_store.LeaseLostError:
                pass
            assert checkpoint_store.load_checkpoint("run-fenced").goal == "所有权测试"
        finally:
            checkpoint_store.DB_FILE = original_db


def test_run_control_is_idempotent_and_exposes_only_cancel_metadata():
    original_db = checkpoint_store.DB_FILE
    with TemporaryDirectory() as temp_dir:
        checkpoint_store.DB_FILE = Path(temp_dir) / "checkpoints.db"
        try:
            checkpoint_store.request_run_cancel(
                "run-cancel", reason="用户停止", requested_by="alice",
            )
            checkpoint_store.request_run_cancel(
                "run-cancel", reason="用户停止后确认", requested_by="alice",
            )
            control = checkpoint_store.load_run_control("run-cancel")
            assert control["cancel_requested"] is True
            assert control["requested_by"] == "alice"
            assert control["cancel_reason"] == "用户停止后确认"
            try:
                checkpoint_store.raise_if_cancelled("run-cancel")
                raise AssertionError("取消请求必须被 worker 看到")
            except checkpoint_store.RunCancelledError as err:
                assert err.reason == "用户停止后确认"
        finally:
            checkpoint_store.DB_FILE = original_db


def test_background_lease_heartbeat_detects_takeover():
    original_db = checkpoint_store.DB_FILE
    with TemporaryDirectory() as temp_dir:
        checkpoint_store.DB_FILE = Path(temp_dir) / "checkpoints.db"
        try:
            checkpoint_store.acquire_lease("run-heartbeat", "worker-a", ttl_seconds=60)
            guard = checkpoint_store.LeaseGuard("run-heartbeat", "worker-a", ttl_seconds=60)
            guard.start(interval_seconds=0.02)
            checkpoint_store.release_lease("run-heartbeat", "worker-a")
            checkpoint_store.acquire_lease("run-heartbeat", "worker-b", ttl_seconds=60)
            deadline = time.time() + 1
            while not guard.lost and time.time() < deadline:
                time.sleep(0.01)
            guard.stop()
            assert guard.lost is True
        finally:
            checkpoint_store.DB_FILE = original_db


if __name__ == "__main__":
    test_save_and_load_checkpoint_round_trip()
    test_incompatible_version_keeps_raw_snapshot_and_delete_is_explicit()
    print("2 passed")
