"""未知外部副作用结果的恢复测试。"""

from pathlib import Path
from tempfile import TemporaryDirectory

import agent_loop
import checkpoint_store
import config
import model_client
import tools
from budget import BudgetLedger
from contracts import ModeDecision, RunState, ToolAction
from contracts import ToolObservation
from run_state import RunStateController


def test_resume_unknown_write_pauses_for_confirmation_then_records_success():
    old_db = checkpoint_store.DB_FILE
    old_chat = model_client.chat
    old_reflexion = config.REFLEXION_ON
    with TemporaryDirectory() as temp_dir:
        checkpoint_store.DB_FILE = Path(temp_dir) / "checkpoints.db"
        config.REFLEXION_ON = False
        action = ToolAction(
            id="write-before-crash",
            operation_id="op-write-before-crash",
            name="append_file",
            args={"path": "notes/a.md", "content": "一次"},
            risk="high",
        )
        checkpoint_store.save_checkpoint(RunState(
            run_id="run-effect-recovery",
            session_id="session-effect",
            status="running",
            goal="追加一次",
            mode_decision=ModeDecision(mode="react", needs_tools=True),
            pending_action=action,
            pending_tools=[action],
            state_version=2,
        ))
        model_client.chat = lambda *args, **kwargs: {
            "text": "已确认",
            "tool_calls": [],
            "tokens": 1,
            "seconds": 0.01,
        }
        try:
            paused = agent_loop.run(
                "继续",
                resume_run_id="run-effect-recovery",
                resume_answer=None,
                session_id="session-effect",
                verbose=False,
            )
            assert paused["stopped_by"] == "ask_user"
            assert "已完成" in paused["answer"] and "未完成" in paused["answer"]

            confirmed = agent_loop.run(
                "已完成",
                resume_run_id="run-effect-recovery",
                resume_answer="已完成",
                session_id="session-effect",
                verbose=False,
            )
            restored = checkpoint_store.load_checkpoint("run-effect-recovery")
        finally:
            config.REFLEXION_ON = old_reflexion
            model_client.chat = old_chat
            checkpoint_store.DB_FILE = old_db

    assert confirmed["run_id"] == "run-effect-recovery"
    assert restored.action_ids_completed == ["write-before-crash"]
    assert restored.pending_tools == []


def test_resume_unknown_write_keeps_asking_for_ambiguous_answer():
    old_db = checkpoint_store.DB_FILE
    old_reflexion = config.REFLEXION_ON
    with TemporaryDirectory() as temp_dir:
        checkpoint_store.DB_FILE = Path(temp_dir) / "checkpoints.db"
        config.REFLEXION_ON = False
        action = ToolAction(
            id="write-ambiguous",
            operation_id="op-write-ambiguous",
            name="edit_file",
            args={"path": "notes/a.md", "old_text": "a", "new_text": "b"},
            risk="high",
        )
        checkpoint_store.save_checkpoint(RunState(
            run_id="run-ambiguous",
            session_id="session-ambiguous",
            status="paused",
            goal="修改一次",
            mode_decision=ModeDecision(mode="react", needs_tools=True),
            pending_action=action,
            pending_tools=[action],
            pending_user_question="确认操作结果",
            pending_input_kind="operation_confirmation",
            state_version=2,
        ))
        try:
            outcome = agent_loop.run(
                "我不知道",
                resume_run_id="run-ambiguous",
                resume_answer="我不知道",
                session_id="session-ambiguous",
                verbose=False,
            )
            restored = checkpoint_store.load_checkpoint("run-ambiguous")
        finally:
            config.REFLEXION_ON = old_reflexion
            checkpoint_store.DB_FILE = old_db

    assert outcome["stopped_by"] == "ask_user"
    assert "已完成" in outcome["answer"] and "未完成" in outcome["answer"]
    assert restored.pending_input_kind == "operation_confirmation"
    assert restored.pending_tools[0].operation_id == "op-write-ambiguous"


def test_resume_replays_operation_ledger_without_asking_again():
    old_db = checkpoint_store.DB_FILE
    old_reflexion = config.REFLEXION_ON
    with TemporaryDirectory() as temp_dir:
        checkpoint_store.DB_FILE = Path(temp_dir) / "checkpoints.db"
        config.REFLEXION_ON = False
        action = ToolAction(
            id="write-known",
            operation_id="op-write-known",
            name="append_file",
            args={"path": "notes/a.md", "content": "一次"},
            risk="high",
        )
        checkpoint_store.save_checkpoint(RunState(
            run_id="run-known-effect",
            session_id="session-known",
            status="running",
            goal="追加一次",
            mode_decision=ModeDecision(mode="react", needs_tools=True),
            pending_action=action,
            pending_tools=[action],
            state_version=2,
        ))
        checkpoint_store.record_operation_started("run-known-effect", action)
        checkpoint_store.record_operation_observation(
            "run-known-effect",
            ToolObservation(
                action_id=action.id,
                operation_id=action.operation_id,
                tool=action.name,
                ok=True,
                content="已追加",
                summary="已追加",
                effect_status="succeeded",
            ),
        )
        try:
            outcome = agent_loop.run(
                "继续",
                resume_run_id="run-known-effect",
                session_id="session-known",
                verbose=False,
            )
            restored = checkpoint_store.load_checkpoint("run-known-effect")
        finally:
            config.REFLEXION_ON = old_reflexion
            checkpoint_store.DB_FILE = old_db

    assert outcome["stopped_by"] != "ask_user"
    assert restored.pending_tools == []
    assert restored.action_ids_completed == ["write-known"]


def test_high_risk_effect_records_pending_then_started_before_tool():
    old_db = checkpoint_store.DB_FILE
    old_chat = model_client.chat
    old_run_tool = tools.run_tool
    with TemporaryDirectory() as temp_dir:
        checkpoint_store.DB_FILE = Path(temp_dir) / "checkpoints.db"
        events = []
        state = RunState(
            run_id="run-order",
            session_id="session-order",
            goal="追加一次",
            mode_decision=ModeDecision(mode="react", needs_tools=True),
        )
        controller = RunStateController(state)
        responses = iter([
            {
                "text": "",
                "tool_calls": [{
                    "id": "order-action",
                    "function": {
                        "name": "append_file",
                        "arguments": '{"path":"a.md","content":"一次"}',
                    },
                }],
                "tokens": 1,
                "seconds": 0.01,
            },
            {"text": "完成", "tool_calls": [], "tokens": 1, "seconds": 0.01},
        ])
        model_client.chat = lambda *args, **kwargs: next(responses)

        def persist(strict=False):
            events.append("pending_checkpoint" if strict else "completed_checkpoint")

        # 调用真实 ledger 写入，同时把顺序记录下来。
        real_started = checkpoint_store.record_operation_started
        checkpoint_store.record_operation_started = lambda run_id, action: (
            events.append("operation_started"), real_started(run_id, action)
        )[1]
        tools.run_tool = lambda name, args: (events.append("tool"), "追加成功")[1]
        try:
            agent_loop._drive(
                [{"role": "user", "content": "追加"}],
                BudgetLedger(limit=100), [], 3,
                run_controller=controller, checkpoint_callback=persist,
                operation_ledger=True,
            )
        finally:
            checkpoint_store.record_operation_started = real_started
            tools.run_tool = old_run_tool
            model_client.chat = old_chat
            checkpoint_store.DB_FILE = old_db

    assert events[:3] == ["pending_checkpoint", "operation_started", "tool"]


def test_resume_retries_known_retryable_failure():
    old_db = checkpoint_store.DB_FILE
    old_chat = model_client.chat
    old_run_tool = tools.run_tool
    old_reflexion = config.REFLEXION_ON
    with TemporaryDirectory() as temp_dir:
        checkpoint_store.DB_FILE = Path(temp_dir) / "checkpoints.db"
        config.REFLEXION_ON = False
        action = ToolAction(
            id="retry-after-crash",
            operation_id="op-retry-after-crash",
            name="append_file",
            args={"path": "notes/retry.md", "content": "重试"},
            risk="high",
        )
        checkpoint_store.save_checkpoint(RunState(
            run_id="run-retry-after-crash",
            session_id="session-retry-after-crash",
            status="running",
            goal="重试追加",
            mode_decision=ModeDecision(mode="react", needs_tools=True),
            pending_action=action,
            pending_tools=[action],
            state_version=2,
        ))
        checkpoint_store.record_operation_started("run-retry-after-crash", action)
        checkpoint_store.record_operation_observation(
            "run-retry-after-crash",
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
        responses = iter([
            {
                "text": "",
                "tool_calls": [{
                    "id": action.id,
                    "function": {
                        "name": action.name,
                        "arguments": '{"path":"notes/retry.md","content":"重试"}',
                    },
                }],
                "tokens": 1,
                "seconds": 0.01,
            },
            {"text": "重试成功", "tool_calls": [], "tokens": 1, "seconds": 0.01},
        ])
        model_client.chat = lambda *args, **kwargs: next(responses)
        tools.run_tool = lambda name, args: "追加成功"
        try:
            outcome = agent_loop.run(
                "继续",
                resume_run_id="run-retry-after-crash",
                session_id="session-retry-after-crash",
                verbose=False,
            )
            restored = checkpoint_store.load_checkpoint("run-retry-after-crash")
        finally:
            config.REFLEXION_ON = old_reflexion
            model_client.chat = old_chat
            tools.run_tool = old_run_tool
            checkpoint_store.DB_FILE = old_db

    assert outcome["stopped_by"] != "ask_user"
    assert restored.action_ids_completed == [action.id]
    assert restored.pending_tools == []


if __name__ == "__main__":
    test_resume_unknown_write_pauses_for_confirmation_then_records_success()
    print("1 passed")
