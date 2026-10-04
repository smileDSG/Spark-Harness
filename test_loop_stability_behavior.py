"""Behavior-level tests for loop stability decisions in the ReAct driver."""

from __future__ import annotations

import time

import agent_loop
import config
import tools
from capability_registry import CapabilityRegistry
from contracts import Capability, RunState, ToolObservation, ToolSpec
from run_state import RunStateController
from tool_runtime import ToolRuntime


def _tool_call(call_id, name="read_file", **args):
    return {
        "id": call_id,
        "function": {"name": name, "arguments": agent_loop.json.dumps(args, ensure_ascii=False)},
    }


class _FakeModel:
    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []

    def chat(self, messages, tools=None, model_name=None, on_delta=None, **kwargs):
        self.calls.append(messages)
        reply = self.replies.pop(0)
        if callable(reply):
            reply = reply(messages)
        return {
            "text": reply.get("text", ""),
            "tool_calls": reply.get("tool_calls", []),
            "tokens": 1,
            "seconds": 0.01,
        }


def _drive(replies, executor, *, runtime=None, run_controller=None, step=None):
    old_chat = agent_loop.model_client.chat
    fake = _FakeModel(replies)
    agent_loop.model_client.chat = fake.chat
    trace = []
    events = []
    try:
        outcome = agent_loop._drive(
            [{"role": "user", "content": "执行任务"}],
            agent_loop.Budget(),
            trace,
            max_rounds=6,
            emit=events.append,
            run_controller=run_controller,
            tool_runtime=runtime or ToolRuntime(executor=executor),
            step=step,
        )
    finally:
        agent_loop.model_client.chat = old_chat
    return outcome, trace, events, fake


def test_changed_page_observation_continues_instead_of_loop_stop():
    calls = []

    def executor(name, args):
        calls.append(args["path"])
        return "page 1 evidence" if args["path"] == "page-1" else "page 2 evidence"

    outcome, trace, events, fake = _drive([
        {"tool_calls": [_tool_call("page-1", path="page-1")]},
        {"tool_calls": [_tool_call("page-2", path="page-2")]},
        {"text": "分页读取完成"},
    ], executor)

    progress = [item for item in events if item["type"] == "progress_evaluated"]
    assert calls == ["page-1", "page-2"]
    assert [item["classification"] for item in progress] == [
        "progress", "repeat_with_progress"
    ]
    assert outcome["stopped_by"] == "done"
    assert len(fake.calls) == 3
    assert not any(item.get("action") == "loop_detected" for item in trace)


def test_new_successful_read_observation_counts_as_progress_across_tools():
    calls = []

    def executor(name, args):
        calls.append(name)
        if name == "list_files":
            return "目录下有 今日结论.md"
        return "文件 今日结论.md 的内容：第一行正文"

    outcome, _trace, events, fake = _drive([
        {"tool_calls": [_tool_call("list", "list_files", dir="notes")]},
        {"tool_calls": [_tool_call("read", "read_file", path="今日结论.md")]},
        {"text": "已读取并完成回答"},
    ], executor)

    progress = [item for item in events if item["type"] == "progress_evaluated"]
    assert calls == ["list_files", "read_file"]
    assert progress[1]["classification"] == "repeat_with_progress"
    assert outcome["stopped_by"] == "done"
    assert len(fake.calls) == 3


def test_retryable_failure_retries_within_runtime_budget_then_succeeds():
    calls = []

    def executor(name, args):
        calls.append(1)
        return "[工具执行失败] 文件被系统锁住了" if len(calls) == 1 else "文件已读取"

    runtime = ToolRuntime(executor=executor, max_retries=2)
    outcome, _trace, events, _fake = _drive([
        {"tool_calls": [_tool_call("retry", path="a.md")]},
        {"tool_calls": [_tool_call("retry", path="a.md")]},
        {"text": "读取完成"},
    ], executor, runtime=runtime)

    decisions = [item for item in events if item["type"] == "loop_decision"]
    assert calls == [1, 1]
    assert decisions[0]["classification"] == "retryable_failure"
    assert decisions[0]["decision"] == "retry"
    assert decisions[1]["classification"] == "repeat_with_progress"
    assert outcome["stopped_by"] == "done"


def test_permanent_failure_instructs_alternative_and_does_not_retry_adapter():
    calls = []

    def executor(name, args):
        calls.append(1)
        return "[工具执行失败] 文件不存在"

    outcome, trace, _events, fake = _drive([
        {"tool_calls": [_tool_call("missing", path="missing.md")]},
        {"tool_calls": [_tool_call("missing", path="missing.md")]},
    ], executor)

    assert calls == [1]
    assert len(fake.calls) == 2
    assert outcome["stopped_by"] == "loop_detected"
    assert any(
        "不要重复" in str(message.get("content", ""))
        for message in fake.calls[1]
        if message.get("role") == "user"
    )
    assert any(item.get("action") == "loop_detected" for item in trace)


def test_oscillation_stops_driver_for_replan_without_fourth_tool_call():
    calls = []

    def executor(name, args):
        calls.append(args["keyword"])
        return "没有新增证据"

    outcome, _trace, events, fake = _drive([
        {"tool_calls": [_tool_call("a-1", "search_files", keyword="a")]},
        {"tool_calls": [_tool_call("b-1", "search_files", keyword="b")]},
        {"tool_calls": [_tool_call("a-2", "search_files", keyword="a")]},
        {"text": "不应到达第四次"},
    ], executor)

    decisions = [item for item in events if item["type"] == "loop_decision"]
    assert calls == ["a", "b", "a"]
    assert decisions[-1]["classification"] == "oscillation"
    assert decisions[-1]["decision"] == "replan"
    assert outcome["stopped_by"] == "loop_replan"
    assert len(fake.calls) == 3


def test_checkpoint_replay_reuses_observation_without_adapter_call():
    calls = []
    state = RunState(
        run_id="replay-run",
        goal="读取已完成动作",
        mode_decision=agent_loop._choose_mode_decision("读文件"),
        action_ids_completed=["replayed"],
        last_observation=ToolObservation(
            action_id="replayed",
            operation_id="op-replayed",
            tool="read_file",
            ok=True,
            content="已保存的文件内容",
            summary="已保存的文件内容",
        ),
    )

    def executor(name, args):
        calls.append((name, args))
        return "不应调用"

    outcome, trace, events, _fake = _drive([
        {"tool_calls": [_tool_call("replayed", path="a.md")]},
        {"text": "使用已保存结果完成"},
    ], executor, run_controller=RunStateController(state))

    progress = [item for item in events if item["type"] == "progress_evaluated"]
    assert calls == []
    assert progress[0]["classification"] == "checkpoint_replay"
    assert progress[0]["decision"] == "continue"
    assert any(item.get("status") == "checkpoint_replay" for item in trace)
    assert outcome["stopped_by"] == "done"


class _FastWriteRegistry:
    def resolve(self, name, policy=None, skill=None):
        if name != "append_file":
            return None
        return Capability(
            spec=ToolSpec(
                name="append_file",
                required=["path", "content"],
                parameters={"path": {"type": "string"}, "content": {"type": "string"}},
            ),
            kind="write",
            risk="high",
            approval="auto",
            timeout_seconds=1,
            max_output_tokens=1000,
            idempotent=False,
        )


def test_unknown_write_result_pauses_and_does_not_blindly_retry():
    calls = []

    def slow_write(name, args):
        calls.append(1)
        time.sleep(1.05)
        return "已经写入"

    runtime = ToolRuntime(registry=_FastWriteRegistry(), executor=slow_write)
    outcome, _trace, _events, fake = _drive([
        {"tool_calls": [_tool_call("write-unknown", "append_file", path="a.md", content="x")]},
        {"text": "不应在确认前重写"},
    ], slow_write, runtime=runtime)

    assert calls == [1]
    assert len(fake.calls) == 1
    assert outcome["stopped_by"] == "unknown_operation_result"
    assert outcome["ask"]["input_kind"] == "operation_confirmation"


def test_no_progress_threshold_returns_replan_after_semantic_stall():
    calls = []

    def executor(name, args):
        calls.append(args["path"])
        return "没有新增证据"

    outcome, _trace, events, _fake = _drive([
        {"tool_calls": [_tool_call("q-a", path="a")]},
        {"tool_calls": [_tool_call("q-b", path="b")]},
        {"tool_calls": [_tool_call("q-c", path="c")]},
    ], executor)

    decisions = [item for item in events if item["type"] == "loop_decision"]
    assert calls == ["a", "b", "c"]
    assert decisions[-1]["classification"] == "no_progress"
    assert decisions[-1]["streak"] == 2
    assert decisions[-1]["decision"] == "replan"
    assert outcome["stopped_by"] == "loop_replan"


def test_public_run_preserves_loop_stop_reason_instead_of_reporting_done():
    old_mode = config.LOOP_MODE
    old_reflexion = config.REFLEXION_ON
    fake = _FakeModel([
        {"tool_calls": [_tool_call("public-a-1", "search_files", keyword="a")]},
        {"tool_calls": [_tool_call("public-b-1", "search_files", keyword="b")]},
        {"tool_calls": [_tool_call("public-a-2", "search_files", keyword="a")]},
    ])
    old_chat = agent_loop.model_client.chat
    old_run_tool = tools.run_tool
    config.LOOP_MODE = "react"
    config.REFLEXION_ON = False
    agent_loop.model_client.chat = fake.chat
    tools.run_tool = lambda name, args: "没有新增证据"
    try:
        outcome = agent_loop.run("搜索关键词", verbose=False)
    finally:
        agent_loop.model_client.chat = old_chat
        tools.run_tool = old_run_tool
        config.LOOP_MODE = old_mode
        config.REFLEXION_ON = old_reflexion

    assert outcome["stopped_by"] == "loop_replan"
    assert outcome["run_state"]["status"] == "failed"


def test_observation_facts_and_evidence_are_written_to_current_plan_step():
    step = agent_loop.Step(id=1, goal="读取资料")
    old_observation = agent_loop._observation_from_result

    def enriched_observation(action, result, **kwargs):
        observation = old_observation(action, result, **kwargs)
        return observation.model_copy(update={
            "facts": ["负责人是小林"],
            "evidence": ["资料.md:12"],
        })

    old_converter = agent_loop._observation_from_result
    agent_loop._observation_from_result = enriched_observation
    try:
        outcome, _trace, _events, _fake = _drive([
            {"tool_calls": [_tool_call("facts-1", path="资料.md")]},
            {"text": "资料已读取"},
        ], lambda name, args: "已读取资料", step=step)
    finally:
        agent_loop._observation_from_result = old_converter

    assert outcome["stopped_by"] == "done"
    assert step.facts == ["负责人是小林"]
    assert step.evidence == ["资料.md:12"]


def test_retryable_failure_updates_step_retry_count_and_unresolved():
    calls = []
    step = agent_loop.Step(id=1, goal="读取被锁定的资料")

    def executor(name, args):
        calls.append(1)
        return "[工具执行失败] 文件被系统锁住了" if len(calls) == 1 else "资料已读取"

    outcome, _trace, _events, _fake = _drive([
        {"tool_calls": [_tool_call("step-retry-1", path="资料.md")]},
        {"tool_calls": [_tool_call("step-retry-2", path="资料.md")]},
        {"text": "读取完成"},
    ], executor, runtime=ToolRuntime(executor=executor, max_retries=2), step=step)

    assert outcome["stopped_by"] == "done"
    assert step.retry_count == 1
    assert step.errors
    assert step.unresolved


def test_acceptance_criteria_prevent_done_when_evidence_is_missing():
    step = agent_loop.Step(
        id=1,
        goal="读取资料",
        acceptance_criteria=["资料.md:12"],
    )
    state = agent_loop.AgentState(goal="读取资料", mode="plan", plan=[step])
    old_chat = agent_loop.model_client.chat

    def fake_chat(messages, tools=None, model_name=None, on_delta=None, **kwargs):
        return {"text": "资料已读取，但没有来源位置", "tool_calls": [], "tokens": 1, "seconds": 0.01}

    agent_loop.model_client.chat = fake_chat
    try:
        agent_loop._execute(state, agent_loop.Budget(), [], verbose=False)
    finally:
        agent_loop.model_client.chat = old_chat

    assert step.status == "blocked"
    assert "资料.md:12" in step.unresolved


def test_replan_uses_unresolved_context_and_filters_failed_equivalent_path():
    state = agent_loop.AgentState(
        goal="整理资料", mode="plan",
        plan=[agent_loop.Step(
            1, "读取 A 笔记", status="blocked",
            errors=["文件不存在"], unresolved=["A 笔记路径未找到"],
        )],
    )
    state.last_reflection = agent_loop.ReflectionVerdict(
        enough=False, reason="原路径失败", missing=["A 笔记内容"],
        next_action="replan", trigger="precondition_failed",
    )
    prompts = []
    old_chat = agent_loop.model_client.chat

    def fake_chat(messages, tools=None, model_name=None, on_delta=None, **kwargs):
        prompts.append(messages[-1]["content"])
        return {
            "text": '{"steps": ["再次读取 A 笔记", "换用索引查找 A 笔记"]}',
            "tool_calls": [], "tokens": 1, "seconds": 0.01,
        }

    agent_loop.model_client.chat = fake_chat
    try:
        changed = agent_loop._replan(state, agent_loop.Budget(), [], verbose=False)
    finally:
        agent_loop.model_client.chat = old_chat

    assert changed is True
    assert "A 笔记路径未找到" in prompts[0]
    assert [item.goal for item in state.plan] == ["读取 A 笔记", "换用索引查找 A 笔记"]


if __name__ == "__main__":
    test_changed_page_observation_continues_instead_of_loop_stop()
    test_retryable_failure_retries_within_runtime_budget_then_succeeds()
    test_permanent_failure_instructs_alternative_and_does_not_retry_adapter()
    test_oscillation_stops_driver_for_replan_without_fourth_tool_call()
    test_checkpoint_replay_reuses_observation_without_adapter_call()
    test_unknown_write_result_pauses_and_does_not_blindly_retry()
    test_no_progress_threshold_returns_replan_after_semantic_stall()
    test_public_run_preserves_loop_stop_reason_instead_of_reporting_done()
    print("8 passed")
