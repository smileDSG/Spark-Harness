"""Task Ledger 与 RunState checkpoint/CAS 的确定性回归。"""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory

import checkpoint_store
from contracts import ModeDecision, PlanStep, RunState
from task_ledger import TaskLedgerController


def _state() -> RunState:
    return RunState(
        run_id="run-ledger-checkpoint",
        session_id="session-ledger",
        task_id="task-ledger",
        goal="校验配置",
        mode_decision=ModeDecision(mode="plan", needs_tools=True),
        steps=[PlanStep(id=1, goal="读取配置", acceptance_criteria=["timeout=45"])],
    )


def test_task_ledger_round_trip_uses_persisted_ledger():
    original_db = checkpoint_store.DB_FILE
    with TemporaryDirectory() as temp_dir:
        checkpoint_store.DB_FILE = Path(temp_dir) / "checkpoints.db"
        try:
            state = _state()
            ledger = TaskLedgerController.new(
                task_id=state.task_id,
                run_id=state.run_id,
                goal=state.goal,
                success_criteria=["timeout=45"],
                steps=state.steps,
            )
            ledger.start_step(1)
            ledger.record_step(1, status="done", summary="timeout=45", facts=["timeout=45"])
            ledger.apply_to_run_state(state)
            checkpoint_store.save_checkpoint(state)

            restored = checkpoint_store.load_checkpoint(state.run_id)
            assert restored is not None
            assert restored.task_ledger is not None
            recovered = TaskLedgerController.from_run_state(restored)
            assert recovered.ledger.status == "completed"
            assert recovered.ledger.steps[0].facts == ["timeout=45"]
        finally:
            checkpoint_store.DB_FILE = original_db


def test_task_ledger_commit_is_atomic_with_run_state_cas():
    original_db = checkpoint_store.DB_FILE
    with TemporaryDirectory() as temp_dir:
        checkpoint_store.DB_FILE = Path(temp_dir) / "checkpoints.db"
        try:
            state = _state()
            ledger = TaskLedgerController.new(
                task_id=state.task_id, run_id=state.run_id, goal=state.goal, steps=state.steps
            )
            ledger.apply_to_run_state(state)
            checkpoint_store.save_checkpoint(state)

            loaded = checkpoint_store.load_checkpoint(state.run_id)
            assert loaded is not None
            controller = TaskLedgerController.from_run_state(loaded)
            controller.start_step(1)
            controller.record_step(1, status="done", summary="timeout=45", facts=["timeout=45"])
            committed = controller.commit_to_checkpoint(
                loaded, expected_state_version=loaded.state_version
            )
            assert committed.state_version == 1

            restored = checkpoint_store.load_checkpoint(state.run_id)
            assert restored is not None
            assert restored.state_version == 1
            assert restored.task_ledger is not None
            assert restored.task_ledger.steps[0].status == "done"
        finally:
            checkpoint_store.DB_FILE = original_db


def test_concurrent_ledger_commits_have_one_winner_and_preserve_winner():
    original_db = checkpoint_store.DB_FILE
    with TemporaryDirectory() as temp_dir:
        checkpoint_store.DB_FILE = Path(temp_dir) / "checkpoints.db"
        try:
            state = _state()
            ledger = TaskLedgerController.new(
                task_id=state.task_id, run_id=state.run_id, goal=state.goal, steps=state.steps
            )
            ledger.apply_to_run_state(state)
            checkpoint_store.save_checkpoint(state)
            base = checkpoint_store.load_checkpoint(state.run_id)
            assert base is not None

            controllers = []
            for fact in ("timeout=45", "timeout=60"):
                snapshot = base.model_copy(deep=True)
                controller = TaskLedgerController.from_run_state(snapshot)
                controller.start_step(1)
                controller.record_step(1, status="done", summary=fact, facts=[fact])
                controllers.append((snapshot, controller))

            def commit(item):
                snapshot, controller = item
                try:
                    result = controller.commit_to_checkpoint(
                        snapshot, expected_state_version=snapshot.state_version
                    )
                    return ("committed", result.task_ledger.steps[0].facts)
                except checkpoint_store.CheckpointConflictError:
                    return ("conflict", None)

            with ThreadPoolExecutor(max_workers=2) as pool:
                results = list(pool.map(commit, controllers))

            assert [item[0] for item in results].count("committed") == 1
            assert [item[0] for item in results].count("conflict") == 1
            final_state = checkpoint_store.load_checkpoint(state.run_id)
            assert final_state is not None
            assert final_state.state_version == 1
            assert final_state.task_ledger is not None
            assert final_state.task_ledger.steps[0].facts in (["timeout=45"], ["timeout=60"])
            events = checkpoint_store.load_task_ledger_events(state.run_id)
            assert [event.state_version for event in events] == [0, 1]
            assert len(events) == 2
            assert events[0].event_type == "created"
        finally:
            checkpoint_store.DB_FILE = original_db


def test_independent_ledger_store_projects_compact_incremental_events():
    original_db = checkpoint_store.DB_FILE
    with TemporaryDirectory() as temp_dir:
        checkpoint_store.DB_FILE = Path(temp_dir) / "checkpoints.db"
        try:
            ledger = TaskLedgerController.new(
                task_id="task-events",
                run_id="run-events",
                goal="等待确认",
            ).ledger
            checkpoint_store.save_task_ledger(ledger)
            created = checkpoint_store.load_task_ledger_events("run-events")
            assert len(created) == 1
            assert created[0].event_type == "created"
            assert created[0].payload["status"] == "pending"
            assert checkpoint_store.load_task_ledger_events(
                "run-events", after_event_id=created[0].event_id
            ) == []

            updated = ledger.model_copy(update={
                "status": "paused",
                "next_action": "ask_user",
                "state_version": 1,
            })
            checkpoint_store.save_task_ledger(updated, expected_state_version=0)
            events = checkpoint_store.load_task_ledger_events("run-events")
            assert [event.event_type for event in events] == ["created", "paused"]
            assert events[-1].payload["next_action"] == "ask_user"
            assert "steps" in events[-1].payload
            assert "goal" not in events[-1].payload

            resumed = updated.model_copy(update={
                "status": "running",
                "next_action": "plan",
                "state_version": 2,
            })
            checkpoint_store.save_task_ledger(resumed, expected_state_version=1)
            assert [event.event_type for event in checkpoint_store.load_task_ledger_events(
                "run-events"
            )] == ["created", "paused", "resumed"]
        finally:
            checkpoint_store.DB_FILE = original_db


def test_latest_task_ledger_event_for_session_is_compact():
    original_db = checkpoint_store.DB_FILE
    with TemporaryDirectory() as temp_dir:
        checkpoint_store.DB_FILE = Path(temp_dir) / "checkpoints.db"
        try:
            state = _state()
            ledger = TaskLedgerController.new(
                task_id=state.task_id,
                run_id=state.run_id,
                goal=state.goal,
                steps=state.steps,
            )
            ledger.apply_to_run_state(state)
            checkpoint_store.save_checkpoint(state)

            event = checkpoint_store.load_latest_task_ledger_event_for_session(
                state.session_id
            )
            assert event is not None
            assert event.task_id == state.task_id
            assert event.payload["steps"]
            assert "goal" not in event.payload
            assert "facts" not in event.payload
        finally:
            checkpoint_store.DB_FILE = original_db


def test_recompute_after_conflict_keeps_latest_and_local_facts():
    latest = _state()
    latest_ledger = TaskLedgerController.new(
        task_id=latest.task_id, run_id=latest.run_id, goal=latest.goal, steps=latest.steps
    )
    latest_ledger.start_step(1)
    latest_ledger.record_step(1, status="done", summary="读取到 timeout=45", facts=["timeout=45"])
    latest_ledger.apply_to_run_state(latest)

    local = _state()
    local.steps[0].status = "done"
    local.steps[0].summary = "读取到 retries=3"
    local.steps[0].facts = ["retries=3"]
    merged = TaskLedgerController.recompute_after_conflict(latest, local).ledger

    assert merged.steps[0].status == "done"
    assert merged.steps[0].facts == ["timeout=45", "retries=3"]
    assert merged.steps[0].summary == "读取到 timeout=45"
    assert merged.state_version > latest.task_ledger.state_version


if __name__ == "__main__":
    test_task_ledger_round_trip_uses_persisted_ledger()
    test_task_ledger_commit_is_atomic_with_run_state_cas()
    test_concurrent_ledger_commits_have_one_winner_and_preserve_winner()
    test_independent_ledger_store_projects_compact_incremental_events()
    test_recompute_after_conflict_keeps_latest_and_local_facts()
    print("task ledger checkpoint tests passed")
