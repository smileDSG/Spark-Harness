"""RunState 的确定性契约与状态迁移测试。"""

import json
from pathlib import Path
from tempfile import TemporaryDirectory

import agent_loop
import checkpoint_store
import config
import model_client
import tools
from contracts import ModeDecision, PlanStep, RunState, ToolAction, ToolObservation
from run_state import RunStateController


def test_run_state_json_round_trip_preserves_recovery_fields():
    state = RunState(
        run_id="run-1",
        session_id="session-1",
        status="paused",
        goal="读取并整理资料",
        mode_decision=ModeDecision(mode="plan", needs_tools=True),
        plan_version=2,
        steps=[
            PlanStep(id=1, goal="读取资料", status="done", summary="已读取"),
            PlanStep(id=2, goal="整理结论", status="pending", plan_version=2),
        ],
        current_step_id=2,
        pending_action=ToolAction(
            id="action-2", name="write_note", args={"path": "result.md"}, risk="high"
        ),
        last_observation=ToolObservation(
            action_id="action-1", tool="read_note", ok=True, summary="读取成功"
        ),
        action_ids_completed=["action-1"],
        budget_snapshot={"tokens": 120, "stages": {"react": 80}},
        pause_reason="等待用户确认写入",
        pending_user_question="具体要怎么修改？",
        pending_input_kind="edit_instruction",
        target_file="测试笔记.md",
    )

    restored = RunState.model_validate(json.loads(state.to_json()))

    assert restored == state
    assert restored.steps[0].status == "done"
    assert restored.pending_action.id == "action-2"
    assert restored.action_ids_completed == ["action-1"]
    assert restored.pending_input_kind == "edit_instruction"
    assert restored.target_file == "测试笔记.md"


def test_run_state_keeps_intent_task_snapshot_and_versions():
    state = RunState(
        run_id="run-state-fields",
        session_id="session-1",
        task_id="task-1",
        turn_id=3,
        state_version=7,
        workflow_version=2,
        goal="整理并确认报告",
        core_intent={
            "goal": "整理并确认报告",
            "constraints": ["正式语气"],
            "success_criteria": ["用户确认后发送"],
        },
        current_subtask="等待用户确认",
        context_snapshot={"target_group": "技术交流群", "source_ref": "report.md"},
        phase="WAITING_USER",
        mode_decision=ModeDecision(mode="plan", needs_tools=True),
    )

    restored = RunState.model_validate(json.loads(state.to_json()))

    assert restored.task_id == "task-1"
    assert restored.turn_id == 3
    assert restored.state_version == 7
    assert restored.workflow_version == 2
    assert restored.core_intent["success_criteria"] == ["用户确认后发送"]
    assert restored.context_snapshot["target_group"] == "技术交流群"
    assert restored.phase == "WAITING_USER"


def test_controller_versions_pending_tools_and_operation_id():
    state = RunState(
        run_id="run-controller-fields",
        task_id="task-1",
        goal="发送报告",
        mode_decision=ModeDecision(mode="react", needs_tools=True),
    )
    controller = RunStateController(state)
    action = ToolAction(
        id="action-1",
        operation_id="op-send-1",
        name="send_message",
        args={"target": "技术交流群"},
        risk="high",
    )

    assert controller.begin_action(action) is True
    assert state.state_version == 1
    assert state.pending_tools == [action]
    assert state.pending_action == action
    assert action.operation_id == "op-send-1"

    controller.record_observation(
        ToolObservation(action_id="action-1", tool="send_message", ok=True, summary="已发送")
    )
    assert state.state_version == 2
    assert state.pending_tools == []
    assert state.pending_action is None
    assert state.action_ids_completed == ["action-1"]


def test_controller_generates_deterministic_operation_id_from_action_id():
    state = RunState(
        run_id="run-operation-id",
        goal="执行幂等动作",
        mode_decision=ModeDecision(mode="react", needs_tools=True),
    )
    first = ToolAction(id="action-stable", name="append_file", args={"path": "a.md"})

    controller = RunStateController(state)
    assert controller.begin_action(first) is True
    assert first.operation_id == "op-action-stable"
    restored = RunState(
        run_id="run-operation-id",
        goal="执行幂等动作",
        mode_decision=ModeDecision(mode="react", needs_tools=True),
    )
    second = ToolAction(id="action-stable", name="append_file", args={"path": "a.md"})
    assert RunStateController(restored).begin_action(second) is True
    assert second.operation_id == first.operation_id


def test_controller_rejects_stale_state_version():
    state = RunState(
        run_id="run-version",
        goal="检查状态",
        mode_decision=ModeDecision(mode="direct"),
    )
    controller = RunStateController(state)
    controller.set_phase("CHECKING", expected_version=0)
    assert state.state_version == 1
    try:
        controller.set_phase("DONE", expected_version=0)
    except ValueError as err:
        assert "state_version" in str(err)
    else:
        raise AssertionError("过期 state_version 必须拒绝写入")


def test_controller_emits_phase_change_after_state_commit():
    state = RunState(
        run_id="run-phase-events",
        goal="观察阶段",
        mode_decision=ModeDecision(mode="react"),
    )
    changes = []
    controller = RunStateController(state, on_phase_change=changes.append)

    controller.set_phase("EXECUTING")

    assert changes == [{
        "from_phase": "IDLE",
        "to_phase": "EXECUTING",
        "state_version": 1,
    }]


def test_controller_resolves_unknown_high_risk_effect_without_blind_retry():
    action = ToolAction(
        id="action-unknown",
        operation_id="op-action-unknown",
        name="append_file",
        args={"path": "a.md", "content": "一次"},
        risk="high",
    )
    state = RunState(
        run_id="run-unknown-effect",
        goal="恢复写入",
        mode_decision=ModeDecision(mode="react", needs_tools=True),
        pending_action=action,
        pending_tools=[action],
    )
    controller = RunStateController(state)

    confirmed = controller.resolve_pending_effect(action.id, succeeded=True)

    assert confirmed is not None
    assert confirmed.operation_id == "op-action-unknown"
    assert confirmed.effect_status == "succeeded"
    assert state.pending_tools == []
    assert state.action_ids_completed == ["action-unknown"]

    retry_action = ToolAction(
        id="action-retry",
        operation_id="op-action-retry",
        name="append_file",
        args={"path": "a.md", "content": "重试"},
        risk="high",
    )
    state.pending_action = retry_action
    state.pending_tools = [retry_action]
    controller.resolve_pending_effect(retry_action.id, succeeded=False)
    assert state.pending_action is None
    assert state.pending_tools == []
    assert controller.should_execute(retry_action) is True


def test_completed_action_is_idempotent_after_resume():
    state = RunState(
        run_id="run-2", goal="读取资料", mode_decision=ModeDecision(mode="react")
    )
    controller = RunStateController(state)
    action = ToolAction(id="action-1", name="read_note", args={"path": "a.md"})
    observation = ToolObservation(
        action_id="action-1", tool="read_note", ok=True, summary="完成"
    )

    controller.begin_action(action)
    controller.record_observation(observation)

    assert controller.should_execute(action) is False
    assert state.pending_action is None
    assert state.action_ids_completed == ["action-1"]
    controller.record_observation(observation)
    assert state.action_ids_completed == ["action-1"]


def test_retryable_failure_does_not_mark_action_completed():
    state = RunState(
        run_id="run-retryable",
        goal="重试锁文件",
        mode_decision=ModeDecision(mode="react", needs_tools=True),
    )
    controller = RunStateController(state)
    action = ToolAction(
        id="retryable-action",
        name="append_file",
        args={"path": "a.md", "content": "x"},
        risk="high",
    )
    assert controller.begin_action(action) is True
    controller.record_observation(ToolObservation(
        action_id=action.id,
        operation_id=action.operation_id,
        tool=action.name,
        ok=False,
        content="文件被系统锁住",
        summary="文件被锁住",
        retryable=True,
        effect_status="failed",
    ))
    assert action.id not in state.action_ids_completed
    assert state.pending_tools == []
    assert controller.should_execute(action) is True


def test_ask_user_saves_paused_checkpoint():
    original_db = checkpoint_store.DB_FILE
    original_reflexion = config.REFLEXION_ON
    with TemporaryDirectory() as temp_dir:
        checkpoint_store.DB_FILE = Path(temp_dir) / "checkpoints.db"
        config.REFLEXION_ON = False
        try:
            outcome = agent_loop.run(
                "改一下那份笔记", session_id="session-ask", verbose=False
            )
            restored = checkpoint_store.load_checkpoint(outcome["run_id"])

            assert outcome["stopped_by"] == "ask_user"
            assert restored.status == "paused"
            assert restored.pause_reason == outcome["answer"]
            assert outcome["run_state"]["status"] == "paused"
        finally:
            config.REFLEXION_ON = original_reflexion
            checkpoint_store.DB_FILE = original_db


def test_resume_with_target_file_pauses_again_for_edit_instruction():
    original_db = checkpoint_store.DB_FILE
    original_chat = model_client.chat
    original_run_tool = tools.run_tool
    original_reflexion = config.REFLEXION_ON
    with TemporaryDirectory() as temp_dir:
        checkpoint_store.DB_FILE = Path(temp_dir) / "checkpoints.db"
        config.REFLEXION_ON = False
        tool_calls = []
        replies = iter([
            {
                "text": "",
                "tool_calls": [{
                    "id": "read-target-file",
                    "type": "function",
                    "function": {
                        "name": "read_file",
                        "arguments": '{"path": "notes/测试笔记.md"}',
                    },
                }],
                "tokens": 4,
                "seconds": 0.1,
            },
            {
                "text": "我看到了测试笔记.md，但还不知道具体要改什么。",
                "tool_calls": [],
                "tokens": 4,
                "seconds": 0.1,
            },
        ])

        def fake_chat(messages, tools=None, model_name=None, on_delta=None, **kwargs):
            return next(replies)

        def fake_run_tool(name, args):
            tool_calls.append((name, args))
            return "# 测试笔记\n\n原始内容"

        model_client.chat = fake_chat
        tools.run_tool = fake_run_tool
        try:
            first = agent_loop.run(
                "改一下那份笔记", session_id="session-edit", verbose=False
            )
            resumed = agent_loop.run(
                "测试笔记.md",
                resume_answer="测试笔记.md",
                resume_run_id=first["run_id"],
                session_id="session-edit",
                verbose=False,
            )
            restored = checkpoint_store.load_checkpoint(first["run_id"])
        finally:
            config.REFLEXION_ON = original_reflexion
            tools.run_tool = original_run_tool
            model_client.chat = original_chat
            checkpoint_store.DB_FILE = original_db

    assert resumed["run_id"] == first["run_id"]
    assert resumed["stopped_by"] == "ask_user"
    assert "具体" in resumed["answer"] and "修改" in resumed["answer"]
    assert tool_calls == [("read_file", {"path": "notes/测试笔记.md"})]
    assert restored.status == "paused"
    assert restored.pending_input_kind == "edit_instruction"
    assert restored.target_file == "测试笔记.md"


def test_resume_with_edit_instruction_completes_same_run_after_one_write():
    original_db = checkpoint_store.DB_FILE
    original_chat = model_client.chat
    original_run_tool = tools.run_tool
    original_reflexion = config.REFLEXION_ON
    with TemporaryDirectory() as temp_dir:
        checkpoint_store.DB_FILE = Path(temp_dir) / "checkpoints.db"
        config.REFLEXION_ON = False
        tool_calls = []
        replies = iter([
            {
                "text": "",
                "tool_calls": [{
                    "id": "read-target-file",
                    "type": "function",
                    "function": {
                        "name": "read_file",
                        "arguments": '{"path": "notes/测试笔记.md"}',
                    },
                }],
                "tokens": 4,
                "seconds": 0.1,
            },
            {
                "text": "我看到了文件，但还不知道具体要改什么。",
                "tool_calls": [],
                "tokens": 4,
                "seconds": 0.1,
            },
            {
                "text": "",
                "tool_calls": [{
                    "id": "edit-target-file",
                    "type": "function",
                    "function": {
                        "name": "edit_file",
                        "arguments": (
                            '{"path": "notes/测试笔记.md", '
                            '"old_text": "原始内容", "new_text": "修改后的内容"}'
                        ),
                    },
                }],
                "tokens": 4,
                "seconds": 0.1,
            },
            {
                "text": "已按要求修改测试笔记.md。",
                "tool_calls": [],
                "tokens": 4,
                "seconds": 0.1,
            },
        ])

        def fake_chat(messages, tools=None, model_name=None, on_delta=None, **kwargs):
            return next(replies)

        def fake_run_tool(name, args):
            tool_calls.append((name, args))
            if name == "read_file":
                return "# 测试笔记\n\n原始内容"
            return "已修改 notes/测试笔记.md"

        model_client.chat = fake_chat
        tools.run_tool = fake_run_tool
        try:
            first = agent_loop.run(
                "改一下那份笔记", session_id="session-edit-complete", verbose=False
            )
            second = agent_loop.run(
                "测试笔记.md",
                resume_answer="测试笔记.md",
                resume_run_id=first["run_id"],
                session_id="session-edit-complete",
                verbose=False,
            )
            third = agent_loop.run(
                "把原始内容改成修改后的内容",
                resume_answer="把原始内容改成修改后的内容",
                resume_run_id=first["run_id"],
                session_id="session-edit-complete",
                verbose=False,
            )
            restored = checkpoint_store.load_checkpoint(first["run_id"])
        finally:
            config.REFLEXION_ON = original_reflexion
            tools.run_tool = original_run_tool
            model_client.chat = original_chat
            checkpoint_store.DB_FILE = original_db

    assert second["stopped_by"] == "ask_user"
    assert third["run_id"] == first["run_id"]
    assert third["stopped_by"] == "done"
    assert restored.status == "completed"
    assert restored.edit_instruction == "把原始内容改成修改后的内容"
    assert [name for name, _ in tool_calls] == ["read_file", "edit_file"]


def test_resume_continues_from_pending_step_without_repeating_done_step():
    original_db = checkpoint_store.DB_FILE
    original_chat = model_client.chat
    original_reflexion = config.REFLEXION_ON
    with TemporaryDirectory() as temp_dir:
        checkpoint_store.DB_FILE = Path(temp_dir) / "checkpoints.db"
        saved = RunState(
            run_id="run-resume",
            session_id="session-resume",
            status="paused",
            goal="整理两份资料",
            mode_decision=ModeDecision(mode="plan", needs_tools=True),
            plan_version=1,
            steps=[
                PlanStep(
                    id=1, goal="读取 A", status="done",
                    summary="A 已读取，包含完整正文、关键事实、来源位置和可核验的文件路径证据说明。",
                ),
                PlanStep(id=2, goal="整理 B", status="pending"),
            ],
            current_step_id=2,
            pause_reason="进程中断",
        )
        checkpoint_store.save_checkpoint(saved)
        prompts = []
        replies = iter([
            "B 已整理完成，包含完整结论、关键事实、来源路径和后续可验证的证据说明。",
            '{"enough": true, "reason": "信息完整", "missing": [], "next_action": "finish"}',
            "最终整理完成。",
        ])

        def fake_chat(messages, tools=None, model_name=None, on_delta=None, **kwargs):
            prompts.append(messages[-1].get("content", ""))
            return {"text": next(replies), "tool_calls": [], "tokens": 4, "seconds": 0.1}

        model_client.chat = fake_chat
        config.REFLEXION_ON = False
        try:
            outcome = agent_loop.run(
                "整理两份资料", resume_run_id="run-resume", verbose=False
            )
        finally:
            config.REFLEXION_ON = original_reflexion
            model_client.chat = original_chat
            checkpoint_store.DB_FILE = original_db

    assert outcome["run_id"] == "run-resume"
    assert outcome["plan_steps"][0]["status"] == "done"
    assert outcome["plan_steps"][0]["summary"].startswith("A 已读取")
    assert outcome["plan_steps"][1]["status"] == "done"
    assert "当前这一步：整理 B" in prompts[0]
    assert "当前这一步：读取 A" not in prompts[0]
    assert outcome["run_state"]["status"] == "completed"


def test_drive_skips_completed_action_id_after_resume():
    original_chat = model_client.chat
    original_run_tool = tools.run_tool
    replies = iter([
        {
            "text": "",
            "tool_calls": [{
                "id": "action-done",
                "type": "function",
                "function": {"name": "read_file", "arguments": '{"path": "a.md"}'},
            }],
            "tokens": 3,
            "seconds": 0.1,
        },
        {"text": "已基于恢复结果完成", "tool_calls": [], "tokens": 3, "seconds": 0.1},
    ])
    tool_calls = []

    def fake_chat(messages, tools=None, model_name=None, on_delta=None, **kwargs):
        return next(replies)

    model_client.chat = fake_chat
    tools.run_tool = lambda name, args: tool_calls.append((name, args)) or "不应执行"
    durable = RunState(
        run_id="run-dedupe", goal="读取 A",
        mode_decision=ModeDecision(mode="react", needs_tools=True),
        action_ids_completed=["action-done"],
        last_observation=ToolObservation(
            action_id="action-done", tool="read_file", ok=True,
            content="A 的已保存正文", summary="A 的已保存正文",
        ),
    )
    trace = []
    try:
        outcome = agent_loop._drive(
            [{"role": "user", "content": "读取 A"}],
            agent_loop.Budget(),
            trace,
            2,
            run_controller=RunStateController(durable),
        )
    finally:
        tools.run_tool = original_run_tool
        model_client.chat = original_chat

    assert tool_calls == []
    assert outcome["text"] == "已基于恢复结果完成"
    assert any(item.get("status") == "checkpoint_replay" for item in trace)


def test_high_risk_action_stops_when_pre_action_checkpoint_fails():
    original_chat = model_client.chat
    original_run_tool = tools.run_tool
    tool_calls = []

    def fake_chat(messages, tools=None, model_name=None, on_delta=None, **kwargs):
        return {
            "text": "",
            "tool_calls": [{
                "id": "write-1",
                "type": "function",
                "function": {
                    "name": "write_note",
                    "arguments": '{"title": "结果", "content": "正文"}',
                },
            }],
            "tokens": 3,
            "seconds": 0.1,
        }

    def broken_checkpoint(strict=False):
        assert strict is True
        raise checkpoint_store.CheckpointError("磁盘不可写")

    model_client.chat = fake_chat
    tools.run_tool = lambda name, args: tool_calls.append((name, args)) or "不应执行"
    durable = RunState(
        run_id="run-write", goal="写笔记",
        mode_decision=ModeDecision(mode="react", needs_tools=True),
    )
    try:
        try:
            agent_loop._drive(
                [{"role": "user", "content": "写笔记"}],
                agent_loop.Budget(),
                [],
                1,
                run_controller=RunStateController(durable),
                checkpoint_callback=broken_checkpoint,
            )
            raise AssertionError("高风险动作的 checkpoint 失败时必须停止")
        except checkpoint_store.CheckpointError:
            pass
    finally:
        tools.run_tool = original_run_tool
        model_client.chat = original_chat

    assert tool_calls == []
    assert durable.pending_action is not None
    assert durable.pending_action.risk == "high"


def test_agent_loop_reloads_and_retries_after_checkpoint_conflict():
    original_db = checkpoint_store.DB_FILE
    original_mode = config.LOOP_MODE
    original_reflexion = config.REFLEXION_ON
    original_chat = model_client.chat
    original_save = checkpoint_store.save_checkpoint
    with TemporaryDirectory() as temp_dir:
        checkpoint_store.DB_FILE = Path(temp_dir) / "checkpoints.db"
        config.LOOP_MODE = "direct"
        config.REFLEXION_ON = False
        saved = RunState(
            run_id="run-auto-reload",
            session_id="session-auto-reload",
            status="paused",
            goal="继续任务",
            mode_decision=ModeDecision(mode="direct"),
            pause_reason="等待恢复",
        )
        checkpoint_store.save_checkpoint(saved)
        calls = []

        def fake_chat(messages, tools=None, model_name=None, on_delta=None, **kwargs):
            return {"text": "任务已完成，证据已经保存。", "tool_calls": [], "tokens": 2, "seconds": 0.1}

        def flaky_save(state, *, expected_state_version=None, lease_owner=None):
            if expected_state_version == 0 and not calls:
                calls.append("conflict")
                raise checkpoint_store.CheckpointConflictError(
                    state.run_id, expected_state_version, 0
                )
            calls.append("saved")
            return original_save(
                state,
                expected_state_version=expected_state_version,
                lease_owner=lease_owner,
            )

        model_client.chat = fake_chat
        checkpoint_store.save_checkpoint = flaky_save
        try:
            outcome = agent_loop.run(
                "继续任务", resume_answer="继续", resume_run_id=saved.run_id,
                session_id=saved.session_id, verbose=False,
            )
            restored = checkpoint_store.load_checkpoint(saved.run_id)
        finally:
            checkpoint_store.save_checkpoint = original_save
            model_client.chat = original_chat
            config.REFLEXION_ON = original_reflexion
            config.LOOP_MODE = original_mode
            checkpoint_store.DB_FILE = original_db

    assert calls[:2] == ["conflict", "saved"]
    assert outcome["stopped_by"] == "done"
    assert restored is not None
    assert restored.status == "completed"
    assert any(item.get("status") == "reloaded" for item in outcome["tool_trace"])


if __name__ == "__main__":
    test_run_state_json_round_trip_preserves_recovery_fields()
    test_completed_action_is_idempotent_after_resume()
    test_ask_user_saves_paused_checkpoint()
    test_resume_with_target_file_pauses_again_for_edit_instruction()
    test_resume_with_edit_instruction_completes_same_run_after_one_write()
    test_resume_continues_from_pending_step_without_repeating_done_step()
    test_drive_skips_completed_action_id_after_resume()
    test_high_risk_action_stops_when_pre_action_checkpoint_fails()
    test_agent_loop_reloads_and_retries_after_checkpoint_conflict()
    print("9 passed")
