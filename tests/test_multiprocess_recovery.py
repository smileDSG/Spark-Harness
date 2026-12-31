"""多进程恢复竞争测试：验证 CAS 和 lease 的进程间边界。"""

from __future__ import annotations

import multiprocessing
import sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory

import checkpoint_store
from contracts import ModeDecision, RunState


def _configure_db(db_path: str) -> None:
    checkpoint_store.DB_FILE = Path(db_path)


def _cas_worker(db_path: str, barrier, queue, worker_id: str) -> None:
    _configure_db(db_path)
    state = checkpoint_store.load_checkpoint("run-mp-cas")
    state = state.model_copy(update={
        "state_version": 2,
        "pause_reason": f"{worker_id} 写入",
    })
    barrier.wait()
    try:
        checkpoint_store.save_checkpoint(state, expected_state_version=1)
    except checkpoint_store.CheckpointConflictError as err:
        queue.put((worker_id, "conflict", err.actual_state_version))
    else:
        queue.put((worker_id, "saved", None))


def _lease_worker(db_path: str, barrier, queue, worker_id: str) -> None:
    _configure_db(db_path)
    barrier.wait()
    try:
        checkpoint_store.acquire_lease("run-mp-lease", worker_id, ttl_seconds=60)
    except checkpoint_store.LeaseConflictError:
        queue.put((worker_id, "conflict"))
    else:
        queue.put((worker_id, "acquired"))


def _join_all(processes) -> None:
    for process in processes:
        process.join(15)
        assert process.exitcode == 0


def test_two_processes_cas_only_one_writer_succeeds():
    context = multiprocessing.get_context("spawn")
    with TemporaryDirectory() as temp_dir:
        db_path = str(Path(temp_dir) / "checkpoints.db")
        old_db = checkpoint_store.DB_FILE
        checkpoint_store.DB_FILE = Path(db_path)
        try:
            checkpoint_store.save_checkpoint(RunState(
                run_id="run-mp-cas",
                status="paused",
                goal="并发 CAS",
                mode_decision=ModeDecision(mode="react"),
                state_version=1,
            ))
        finally:
            checkpoint_store.DB_FILE = old_db

        barrier = context.Barrier(2)
        queue = context.Queue()
        processes = [context.Process(
            target=_cas_worker,
            args=(db_path, barrier, queue, worker_id),
        ) for worker_id in ("worker-a", "worker-b")]
        for process in processes:
            process.start()
        _join_all(processes)
        results = [queue.get(timeout=3) for _ in processes]

        checkpoint_store.DB_FILE = Path(db_path)
        try:
            restored = checkpoint_store.load_checkpoint("run-mp-cas")
        finally:
            checkpoint_store.DB_FILE = old_db

    assert sorted(item[1] for item in results) == ["conflict", "saved"]
    assert restored.state_version == 2


def test_two_processes_lease_only_one_owner_acquires():
    context = multiprocessing.get_context("spawn")
    with TemporaryDirectory() as temp_dir:
        db_path = str(Path(temp_dir) / "checkpoints.db")
        old_db = checkpoint_store.DB_FILE
        barrier = context.Barrier(2)
        queue = context.Queue()
        processes = [context.Process(
            target=_lease_worker,
            args=(db_path, barrier, queue, worker_id),
        ) for worker_id in ("worker-a", "worker-b")]
        for process in processes:
            process.start()
        _join_all(processes)
        results = [queue.get(timeout=3) for _ in processes]

        checkpoint_store.DB_FILE = Path(db_path)
        try:
            conn = sqlite3.connect(str(checkpoint_store.DB_FILE))
            try:
                row = conn.execute(
                    "SELECT owner_id FROM run_leases WHERE run_id = ?",
                    ("run-mp-lease",),
                ).fetchone()
            finally:
                conn.close()
        finally:
            checkpoint_store.DB_FILE = old_db

    assert sorted(item[1] for item in results) == ["acquired", "conflict"]
    assert row[0] in {"worker-a", "worker-b"}


if __name__ == "__main__":
    test_two_processes_cas_only_one_writer_succeeds()
    test_two_processes_lease_only_one_owner_acquires()
    print("2 passed")
