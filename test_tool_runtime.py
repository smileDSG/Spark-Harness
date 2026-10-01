"""Tool Runtime Slice A 的确定性测试。"""

from __future__ import annotations

import time
import threading
from pathlib import Path
from tempfile import TemporaryDirectory

import agent_loop
import checkpoint_store
import config
import model_client
import tools
from contracts import Capability, ToolAction, ToolError, ToolSpec
from tool_runtime import ConnectorOperationSnapshot, ToolCancelled, ToolRuntime


def test_legacy_runtime_executes_existing_adapter():
    calls = []
    runtime = ToolRuntime(executor=lambda name, args: calls.append((name, args)) or "正文")
    action = ToolAction(id="read-1", name="read_file", args={"path": "a.md"})

    result = runtime.execute(action)

    assert result.status == "executed"
    assert result.decision == "allow"
    assert result.result == "正文"
    assert action.operation_id == "op-read-1"
    assert result.operation_id == "op-read-1"
    assert result.attempt == 1
    assert calls == [("read_file", {"path": "a.md"})]


def test_strict_write_asks_before_calling_adapter():
    calls = []
    runtime = ToolRuntime(
        policy="strict",
        executor=lambda name, args: calls.append((name, args)) or "不应执行",
    )
    action = ToolAction(id="write-1", name="edit_file", args={"path": "a.md"})

    result = runtime.execute(action)

    assert result.status == "approval_required"
    assert result.decision == "ask"
    assert result.approval is not None
    assert calls == []


def test_skill_visibility_is_enforced_at_execution_time():
    calls = []
    runtime = ToolRuntime(
        policy="strict",
        executor=lambda name, args: calls.append((name, args)) or "不应执行",
    )
    action = ToolAction(id="write-2", name="edit_file", args={"path": "a.md"})

    result = runtime.execute(action, skill="files")

    assert result.status == "denied"
    assert result.decision == "deny"
    assert result.error_kind == "approval_denied"
    assert calls == []


def test_drive_accepts_runtime_without_changing_tool_call_contract():
    replies = iter([
        {
            "text": "",
            "tool_calls": [{
                "id": "runtime-call-1",
                "function": {"name": "read_file", "arguments": '{"path":"a.md"}'},
            }],
            "tokens": 2,
            "seconds": 0.1,
        },
        {"text": "读取完成", "tool_calls": [], "tokens": 1, "seconds": 0.1},
    ])
    old_chat = agent_loop.model_client.chat
    agent_loop.model_client.chat = lambda *args, **kwargs: next(replies)
    try:
        trace = []
        result = agent_loop._drive(
            [{"role": "user", "content": "读 a.md"}],
            agent_loop.Budget(),
            trace,
            max_rounds=2,
            tool_runtime=ToolRuntime(executor=lambda name, args: "正文"),
        )
    finally:
        agent_loop.model_client.chat = old_chat

    tool_event = next(item for item in trace if item.get("action") == "tool")
    assert result["text"] == "读取完成"
    assert tool_event["execution_decision"] == "allow"
    assert tool_event["operation_id"]
    assert tool_event["attempt"] == 1


class _ReadRegistry:
    def __init__(self, *, timeout_seconds=30, max_output_tokens=1000):
        self.capability = Capability(
            spec=ToolSpec(name="read_file", required=["path"], parameters={"path": {"type": "string"}}),
            kind="read", risk="low", approval="auto", timeout_seconds=timeout_seconds,
            max_output_tokens=max_output_tokens, idempotent=True,
        )

    def resolve(self, name, policy=None, skill=None):
        return self.capability if name == "read_file" else None


class _WriteRegistry:
    def __init__(self, timeout_seconds=30):
        self.capability = Capability(
            spec=ToolSpec(name="append_file", required=["path", "content"], parameters={
                "path": {"type": "string"}, "content": {"type": "string"},
            }),
            kind="write", risk="high", approval="auto", timeout_seconds=timeout_seconds,
            max_output_tokens=1000, idempotent=False,
        )

    def resolve(self, name, policy=None, skill=None):
        return self.capability if name == "append_file" else None


class _OperationController:
    def __init__(self, status):
        self.status = status
        self.cancelled = []
        self.queried = []

    def query(self, operation_id):
        self.queried.append(operation_id)
        return ConnectorOperationSnapshot(operation_id, self.status)

    def cancel(self, operation_id):
        self.cancelled.append(operation_id)


def _cancel_after_start(started):
    def cancel_check():
        if started.is_set():
            raise ToolCancelled("user requested cancellation")

    return cancel_check


def test_connector_cancel_status_is_recorded_as_failed_effect():
    started = threading.Event()
    controller = _OperationController("cancelled")

    def executor(name, args, cancel_token):
        started.set()
        time.sleep(0.3)
        return "connector stopped"

    action = ToolAction(
        id="connector-cancelled", name="append_file",
        args={"path": "a.md", "content": "x"}, risk="high",
    )
    result = ToolRuntime(
        registry=_WriteRegistry(timeout_seconds=5), executor=executor,
        operation_controller=controller,
    ).execute(action, cancel_check=_cancel_after_start(started))

    assert result.status == "cancelled"
    assert result.error is not None and result.error.outcome == "failed"
    assert controller.cancelled == [action.operation_id]
    assert controller.queried == [action.operation_id]


def test_connector_running_status_keeps_write_effect_unknown():
    started = threading.Event()
    controller = _OperationController("running")

    def executor(name, args, cancel_token):
        started.set()
        time.sleep(0.3)
        return "connector may have written"

    action = ToolAction(
        id="connector-running", name="append_file",
        args={"path": "a.md", "content": "x"}, risk="high",
    )
    result = ToolRuntime(
        registry=_WriteRegistry(timeout_seconds=5), executor=executor,
        operation_controller=controller,
    ).execute(action, cancel_check=_cancel_after_start(started))

    assert result.status == "cancelled"
    assert result.error is not None and result.error.outcome == "unknown"


def test_connector_succeeded_status_is_not_reported_as_failed_effect():
    started = threading.Event()
    controller = _OperationController("succeeded")

    def executor(name, args, cancel_token):
        started.set()
        time.sleep(0.3)
        return "connector completed"

    action = ToolAction(
        id="connector-succeeded", name="append_file",
        args={"path": "a.md", "content": "x"}, risk="high",
    )
    result = ToolRuntime(
        registry=_WriteRegistry(timeout_seconds=5), executor=executor,
        operation_controller=controller,
    ).execute(action, cancel_check=_cancel_after_start(started))

    assert result.status == "cancelled"
    assert result.error is not None and result.error.outcome == "succeeded"
    assert "失败" not in result.result


def test_connector_query_failure_keeps_write_effect_unknown():
    started = threading.Event()

    class BrokenController:
        def query(self, operation_id):
            raise RuntimeError("provider unavailable")

        def cancel(self, operation_id):
            raise RuntimeError("provider unavailable")

    def executor(name, args, cancel_token):
        started.set()
        time.sleep(0.3)
        return "connector result unavailable"

    action = ToolAction(
        id="connector-error", name="append_file",
        args={"path": "a.md", "content": "x"}, risk="high",
    )
    result = ToolRuntime(
        registry=_WriteRegistry(timeout_seconds=5), executor=executor,
        operation_controller=BrokenController(),
    ).execute(action, cancel_check=_cancel_after_start(started))

    assert result.status == "cancelled"
    assert result.error is not None and result.error.outcome == "unknown"


def test_no_connector_keeps_write_cancellation_unknown():
    started = threading.Event()

    def executor(name, args, cancel_token):
        started.set()
        time.sleep(0.3)
        return "connector result unavailable"

    result = ToolRuntime(
        registry=_WriteRegistry(timeout_seconds=5), executor=executor,
    ).execute(
        ToolAction(
            id="connector-absent", name="append_file",
            args={"path": "a.md", "content": "x"}, risk="high",
        ),
        cancel_check=_cancel_after_start(started),
    )

    assert result.status == "cancelled"
    assert result.error is not None and result.error.outcome == "unknown"


def test_confirmed_connector_success_is_successful_observation():
    action = ToolAction(
        id="connector-observation", operation_id="op-connector-observation",
        name="append_file", args={"path": "a.md", "content": "x"}, risk="high",
    )
    observation = agent_loop._observation_from_result(
        action,
        "外部操作已确认完成，取消请求未生效。",
        error_kind="cancelled",
        error=ToolError(
            category="control", code="cancelled", outcome="succeeded",
            safe_message="外部操作已确认完成，取消请求未生效。",
        ),
        effect_status="succeeded",
    )

    assert observation.ok is True
    assert observation.effect_status == "succeeded"


def test_schema_validation_happens_before_adapter():
    calls = []
    runtime = ToolRuntime(executor=lambda name, args: calls.append((name, args)) or "不应执行")
    result = runtime.execute(ToolAction(id="bad-type", name="read_file", args={"path": 12}))

    assert result.status == "validation_failed"
    assert result.error is not None
    assert result.error.code == "invalid_argument_type"
    assert calls == []


def test_runtime_enforces_output_limit():
    runtime = ToolRuntime(
        registry=_ReadRegistry(max_output_tokens=20),
        executor=lambda name, args: "长" * 100,
    )
    result = runtime.execute(ToolAction(id="long-read", name="read_file", args={"path": "a.md"}))

    assert result.truncated is True
    assert result.output_tokens <= 20
    assert result.result.endswith("…（结果过长已截断）")


def test_retry_budget_turns_repeated_transient_failure_into_terminal_error():
    calls = []
    runtime = ToolRuntime(
        executor=lambda name, args: calls.append(1) or "[工具执行失败] 文件被系统锁住了",
        max_retries=1,
    )
    action = ToolAction(id="locked", name="read_file", args={"path": "a.md"})
    first = runtime.execute(action)
    second = runtime.execute(action)

    assert first.error_kind == "file_locked"
    assert first.error is not None and first.error.retryable is True
    assert first.attempt == 1
    assert second.error_kind == "retry_budget_exhausted"
    assert second.error is not None and second.error.retryable is False
    assert second.attempt == 2
    assert len(calls) == 2


def test_timeout_on_write_is_unknown():
    def slow_executor(name, args):
        time.sleep(1.05)
        return "已经写入"

    runtime = ToolRuntime(
        registry=_WriteRegistry(timeout_seconds=1),
        executor=slow_executor,
    )
    result = runtime.execute(ToolAction(
        id="slow-write", name="append_file", args={"path": "a.md", "content": "x"}, risk="high",
    ))

    assert result.status == "timeout"
    assert result.error is not None
    assert result.error.code == "timeout"
    assert result.error.outcome == "unknown"


def test_read_only_actions_run_in_parallel():
    def slow_read(name, args):
        time.sleep(0.15)
        return args["path"]

    runtime = ToolRuntime(executor=slow_read)
    actions = [
        ToolAction(id="read-a", name="read_file", args={"path": "a.md"}),
        ToolAction(id="read-b", name="read_file", args={"path": "b.md"}),
    ]
    started = time.perf_counter()
    results = runtime.execute_many(actions)
    elapsed = time.perf_counter() - started

    assert [item.result for item in results] == ["a.md", "b.md"]
    assert elapsed < 0.27


def test_drive_uses_parallel_path_for_same_turn_read_calls():
    old_chat = agent_loop.model_client.chat
    replies = iter([
        {
            "text": "",
            "tool_calls": [
                {"id": "parallel-a", "function": {"name": "read_file", "arguments": '{"path":"a.md"}'}},
                {"id": "parallel-b", "function": {"name": "read_file", "arguments": '{"path":"b.md"}'}},
            ],
            "tokens": 2,
            "seconds": 0.01,
        },
        {"text": "读取完成", "tool_calls": [], "tokens": 1, "seconds": 0.01},
    ])

    def slow_read(name, args):
        time.sleep(0.15)
        return args["path"]

    agent_loop.model_client.chat = lambda *args, **kwargs: next(replies)
    try:
        trace = []
        started = time.perf_counter()
        outcome = agent_loop._drive(
            [{"role": "user", "content": "读取两个文件"}],
            agent_loop.Budget(), trace, max_rounds=2,
            tool_runtime=ToolRuntime(executor=slow_read),
        )
        elapsed = time.perf_counter() - started
    finally:
        agent_loop.model_client.chat = old_chat

    parallel_events = [item for item in trace if item.get("parallel")]
    assert outcome["text"] == "读取完成"
    assert len(parallel_events) == 2
    assert elapsed < 0.27


def _write_reply(action_id="write-approved"):
    return {
        "text": "",
        "tool_calls": [{
            "id": action_id,
            "function": {
                "name": "append_file",
                "arguments": '{"path":"a.md","content":"一次"}',
            },
        }],
        "tokens": 1,
        "seconds": 0.01,
    }


def test_strict_run_pauses_and_resumes_original_approved_action():
    old_db = checkpoint_store.DB_FILE
    old_chat = model_client.chat
    old_run_tool = tools.run_tool
    old_reflexion = config.REFLEXION_ON
    old_loop_mode = config.LOOP_MODE
    with TemporaryDirectory() as temp_dir:
        checkpoint_store.DB_FILE = Path(temp_dir) / "runtime.db"
        config.REFLEXION_ON = False
        config.LOOP_MODE = "react"
        calls = []
        replies = iter([_write_reply(), {"text": "写入完成", "tool_calls": [], "tokens": 1, "seconds": 0.01}])
        model_client.chat = lambda *args, **kwargs: next(replies)
        tools.run_tool = lambda name, args: calls.append((name, args)) or "追加完成"
        try:
            paused = agent_loop.run("写入一条笔记", session_id="strict-session", verbose=False, tool_policy="strict")
            saved = checkpoint_store.load_checkpoint(paused["run_id"])
            assert paused["stopped_by"] == "ask_user"
            assert saved is not None and saved.status == "paused"
            completed = agent_loop.run(
                "允许执行", resume_answer="允许执行", resume_run_id=paused["run_id"],
                session_id="strict-session", verbose=False, tool_policy="strict",
            )
            restored = checkpoint_store.load_checkpoint(paused["run_id"])
        finally:
            config.REFLEXION_ON = old_reflexion
            config.LOOP_MODE = old_loop_mode
            model_client.chat = old_chat
            tools.run_tool = old_run_tool
            checkpoint_store.DB_FILE = old_db

    assert paused["stopped_by"] == "ask_user"
    assert saved.pending_approval_id
    assert saved.pending_action is not None
    assert completed["stopped_by"] == "done"
    assert restored.status == "completed"
    assert calls == [("append_file", {"path": "a.md", "content": "一次"})]


def test_strict_run_denial_never_calls_adapter():
    old_db = checkpoint_store.DB_FILE
    old_chat = model_client.chat
    old_run_tool = tools.run_tool
    old_reflexion = config.REFLEXION_ON
    old_loop_mode = config.LOOP_MODE
    with TemporaryDirectory() as temp_dir:
        checkpoint_store.DB_FILE = Path(temp_dir) / "runtime-deny.db"
        config.REFLEXION_ON = False
        config.LOOP_MODE = "react"
        calls = []
        replies = iter([_write_reply()])
        model_client.chat = lambda *args, **kwargs: next(replies)
        tools.run_tool = lambda name, args: calls.append((name, args)) or "不应执行"
        try:
            paused = agent_loop.run("写入一条笔记", session_id="strict-deny", verbose=False, tool_policy="strict")
            denied = agent_loop.run(
                "拒绝执行", resume_answer="拒绝执行", resume_run_id=paused["run_id"],
                session_id="strict-deny", verbose=False, tool_policy="strict",
            )
        finally:
            config.REFLEXION_ON = old_reflexion
            config.LOOP_MODE = old_loop_mode
            model_client.chat = old_chat
            tools.run_tool = old_run_tool
            checkpoint_store.DB_FILE = old_db

    assert denied["stopped_by"] == "approval_denied"
    assert calls == []


def test_cooperative_connector_receives_cancellation_token():
    started = threading.Event()
    observed_cancel = threading.Event()

    def executor(name, args, cancel_token):
        started.set()
        while True:
            try:
                cancel_token.raise_if_cancelled()
            except Exception:
                observed_cancel.set()
                raise
            time.sleep(0.01)

    def cancel_check():
        if started.is_set():
            raise ToolCancelled("user requested cancellation")

    runtime = ToolRuntime(
        registry=_ReadRegistry(timeout_seconds=5), executor=executor,
    )
    result = runtime.execute(
        ToolAction(id="cancel-read", name="read_file", args={"path": "a.md"}),
        cancel_check=cancel_check,
    )

    assert result.status == "cancelled"
    assert result.error is not None
    assert result.error.code == "cancelled"
    assert result.error.outcome == "failed"
    assert observed_cancel.wait(timeout=1)


def test_noncooperative_write_cancellation_is_unknown():
    started = threading.Event()
    finished = threading.Event()

    def executor(name, args, cancel_token):
        started.set()
        time.sleep(0.3)
        finished.set()
        return "已经写入"

    def cancel_check():
        if started.is_set():
            raise ToolCancelled("user requested cancellation")

    runtime = ToolRuntime(
        registry=_WriteRegistry(timeout_seconds=5), executor=executor,
    )
    result = runtime.execute(
        ToolAction(
            id="cancel-write", name="append_file",
            args={"path": "a.md", "content": "x"}, risk="high",
        ),
        cancel_check=cancel_check,
    )

    assert result.status == "cancelled"
    assert result.error is not None
    assert result.error.code == "cancelled"
    assert result.error.outcome == "unknown"
    assert finished.wait(timeout=1)


def test_agent_loop_cooperative_cancellation_stops_serial_tool_path():
    old_chat = agent_loop.model_client.chat
    started = threading.Event()
    replies = iter([{
        "text": "",
        "tool_calls": [{
            "id": "cancel-serial",
            "function": {"name": "read_file", "arguments": '{"path":"a.md"}'},
        }],
        "tokens": 1,
        "seconds": 0.01,
    }])

    def executor(name, args, cancel_token):
        started.set()
        while True:
            cancel_token.raise_if_cancelled()
            time.sleep(0.01)

    def run_guard():
        if started.is_set():
            raise checkpoint_store.RunCancelledError("run-serial", "user_requested")

    agent_loop.model_client.chat = lambda *args, **kwargs: next(replies)
    try:
        outcome = agent_loop._drive(
            [{"role": "user", "content": "读 a.md"}],
            agent_loop.Budget(),
            [],
            max_rounds=1,
            tool_runtime=ToolRuntime(registry=_ReadRegistry(), executor=executor),
            run_guard=run_guard,
        )
    finally:
        agent_loop.model_client.chat = old_chat

    assert outcome["stopped_by"] == "cancelled"


def test_agent_loop_cooperative_cancellation_stops_parallel_read_path():
    old_chat = agent_loop.model_client.chat
    started = threading.Event()
    replies = iter([{
        "text": "",
        "tool_calls": [
            {"id": "cancel-parallel-a", "function": {"name": "read_file", "arguments": '{"path":"a.md"}'}},
            {"id": "cancel-parallel-b", "function": {"name": "read_file", "arguments": '{"path":"b.md"}'}},
        ],
        "tokens": 1,
        "seconds": 0.01,
    }])

    def executor(name, args, cancel_token):
        started.set()
        while True:
            cancel_token.raise_if_cancelled()
            time.sleep(0.01)

    def run_guard():
        if started.is_set():
            raise checkpoint_store.RunCancelledError("run-parallel", "user_requested")

    agent_loop.model_client.chat = lambda *args, **kwargs: next(replies)
    try:
        outcome = agent_loop._drive(
            [{"role": "user", "content": "读两个文件"}],
            agent_loop.Budget(),
            [],
            max_rounds=1,
            tool_runtime=ToolRuntime(registry=_ReadRegistry(), executor=executor),
            run_guard=run_guard,
        )
    finally:
        agent_loop.model_client.chat = old_chat

    assert outcome["stopped_by"] == "cancelled"


if __name__ == "__main__":
    test_legacy_runtime_executes_existing_adapter()
    test_strict_write_asks_before_calling_adapter()
    test_skill_visibility_is_enforced_at_execution_time()
    test_drive_accepts_runtime_without_changing_tool_call_contract()
    test_schema_validation_happens_before_adapter()
    test_runtime_enforces_output_limit()
    test_retry_budget_turns_repeated_transient_failure_into_terminal_error()
    test_timeout_on_write_is_unknown()
    test_read_only_actions_run_in_parallel()
    test_drive_uses_parallel_path_for_same_turn_read_calls()
    test_strict_run_pauses_and_resumes_original_approved_action()
    test_strict_run_denial_never_calls_adapter()
    test_cooperative_connector_receives_cancellation_token()
    test_noncooperative_write_cancellation_is_unknown()
    test_connector_cancel_status_is_recorded_as_failed_effect()
    test_connector_running_status_keeps_write_effect_unknown()
    test_connector_succeeded_status_is_not_reported_as_failed_effect()
    test_connector_query_failure_keeps_write_effect_unknown()
    test_no_connector_keeps_write_cancellation_unknown()
    test_confirmed_connector_success_is_successful_observation()
    test_agent_loop_cooperative_cancellation_stops_serial_tool_path()
    test_agent_loop_cooperative_cancellation_stops_parallel_read_path()
    print("22 passed")
