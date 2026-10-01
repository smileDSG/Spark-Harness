"""M03 Task Ledger 第一切片的确定性回归。"""

from contracts import ModeDecision, PlanStep, RunState, ToolObservation
from task_ledger import TaskLedgerController, TaskLedgerError, TaskLedgerRuntimeAdapter
import agent_loop


def _steps():
    return [
        PlanStep(id=1, goal="读取配置", acceptance_criteria=["timeout=45"]),
        PlanStep(id=2, goal="校验结果", depends_on=[1], acceptance_criteria=["verified"]),
    ]


def run_all():
    ledger = TaskLedgerController.new(
        task_id="task-1", run_id="run-1", goal="完成配置校验",
        success_criteria=["timeout=45", "verified"], constraints=["只读"], steps=_steps(),
    )
    assert ledger.ledger.status == "running"
    ledger.start_step(1)
    ledger.record_step(1, status="done", summary="timeout=45", facts=["timeout=45"])
    try:
        ledger.start_step(2)
    except TaskLedgerError:
        raise AssertionError("步骤 2 应允许在步骤 1 完成后启动")
    ledger.record_step(2, status="done", summary="verified", evidence=["verified"])
    assert ledger.ledger.status == "completed"
    assert ledger.ledger.next_action == "finish"
    assert {item.value for item in ledger.ledger.evidence} == {"timeout=45", "verified"}

    observed = TaskLedgerController.new(
        task_id="task-observation", run_id="run-observation", goal="读取文件",
        steps=[PlanStep(id=1, goal="读取")],
    )
    observed.start_step(1)
    observed.record_observation(1, ToolObservation(
        action_id="read-1", tool="read_file", ok=False,
        summary="文件不存在", error_kind="not_found", retryable=True,
        facts=["目标路径已检查"], evidence=["notes/a.md"],
    ))
    observation_step = observed.ledger.steps[0]
    assert observation_step.facts == ["目标路径已检查"]
    assert observation_step.evidence == ["notes/a.md"]
    assert observation_step.errors == ["文件不存在"]
    assert observation_step.unresolved == ["not_found：文件不存在"]
    assert observation_step.retry_count == 1

    runtime = agent_loop.AgentState(
        goal="读取文件",
        mode="plan",
        plan=[agent_loop.Step(id=1, goal="读取", status="running")],
    )
    runtime_adapter = TaskLedgerRuntimeAdapter(runtime, run_id="run-runtime-adapter")
    runtime_adapter.record_observation(1, ToolObservation(
        action_id="read-2", tool="read_file", ok=True,
        facts=["读取成功"], evidence=["notes/b.md"],
    ))
    assert runtime.plan[0].facts == ["读取成功"]
    assert runtime_adapter.controller.ledger.steps[0].evidence == ["notes/b.md"]

    blocked = TaskLedgerController.new(task_id="task-2", goal="失败任务", steps=[PlanStep(id=1, goal="查找")])
    blocked.record_step(1, status="blocked", unresolved=["missing_evidence"], errors=["没有来源"])
    assert blocked.ledger.next_action == "replan"
    blocked.pause("等待用户补充")
    snapshot = blocked.snapshot()
    restored = TaskLedgerController.restore(snapshot)
    assert restored.ledger.status == "paused"
    restored.resume()
    assert restored.ledger.next_action == "replan"

    state = RunState(
        run_id="run-3", task_id="task-3", goal="读取文件",
        mode_decision=ModeDecision(mode="react", complexity="medium", determinism="exploratory",
                                   quality_requirement="normal", needs_tools=True),
        core_intent={"success_criteria": ["read"], "constraints": ["readonly"]},
        steps=[PlanStep(id=1, goal="读取", status="done", summary="read")],
        current_step_id=None,
    )
    adapted = TaskLedgerController.from_run_state(state)
    assert adapted.ledger.task_id == "task-3"
    adapted.apply_to_run_state(state)
    assert state.task_ledger is not None
    assert state.task_ledger.task_id == "task-3"
    assert state.budget_snapshot["task_ledger"]["task_id"] == "task-3"
    print("task ledger tests passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(run_all())
