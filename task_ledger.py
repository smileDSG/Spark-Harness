"""M03 Task Ledger 第一切片：确定性状态迁移和 RunState 适配。"""

from __future__ import annotations

from typing import Any, Iterable

from contracts import (
    LedgerError, LedgerEvidence, PlanStep, RunState, TaskLedger, ToolObservation,
)


class TaskLedgerError(ValueError):
    """任务账本状态迁移不合法。"""


def _unique(values: Iterable[str]) -> list[str]:
    result: list[str] = []
    for value in values:
        text = " ".join(str(value or "").split()).strip()
        if text and text not in result:
            result.append(text)
    return result


class TaskLedgerController:
    """维护任务级事实；完整消息和工具正文不进入账本。"""

    def __init__(self, ledger: TaskLedger):
        self.ledger = ledger

    @classmethod
    def new(
        cls,
        *,
        task_id: str,
        goal: str,
        run_id: str = "",
        success_criteria: Iterable[str] = (),
        constraints: Iterable[str] = (),
        steps: Iterable[PlanStep] = (),
    ) -> "TaskLedgerController":
        normalized_steps = [step.model_copy(deep=True) for step in steps]
        return cls(TaskLedger(
            task_id=task_id,
            run_id=run_id,
            goal=goal,
            success_criteria=_unique(success_criteria),
            constraints=_unique(constraints),
            steps=normalized_steps,
            status="pending" if not normalized_steps else "running",
            next_action="plan" if not normalized_steps else "execute",
        ))

    @classmethod
    def from_run_state(
        cls, state: RunState, *, prefer_embedded: bool = True
    ) -> "TaskLedgerController":
        if prefer_embedded and state.task_ledger is not None:
            ledger = state.task_ledger.model_copy(deep=True)
            if ledger.run_id and ledger.run_id != state.run_id:
                raise TaskLedgerError(
                    f"账本 run_id 与 RunState 不一致：{ledger.run_id} != {state.run_id}"
                )
            if not ledger.run_id:
                ledger.run_id = state.run_id
            return cls(ledger)
        intent = dict(state.core_intent or {})
        status = {
            "running": "running", "paused": "paused", "completed": "completed",
            "failed": "failed",
        }.get(state.status, "running")
        next_action = "finish" if status == "completed" else (
            "ask_user" if status == "paused" else ("replan" if status == "failed" else "execute")
        )
        evidence: list[LedgerEvidence] = []
        errors: list[LedgerError] = []
        for step in state.steps:
            evidence.extend(
                LedgerEvidence(value=value, source="step", step_id=step.id)
                for value in [*step.facts, *step.evidence]
            )
            errors.extend(
                LedgerError(message=value, step_id=step.id)
                for value in step.errors
            )
        return cls(TaskLedger(
            task_id=state.task_id or f"task-{state.run_id}",
            run_id=state.run_id,
            goal=state.goal,
            success_criteria=_unique(intent.get("success_criteria") or ()),
            constraints=_unique(intent.get("constraints") or ()),
            steps=[step.model_copy(deep=True) for step in state.steps],
            status=status,
            current_step_id=state.current_step_id,
            evidence=evidence,
            errors=errors,
            next_action=next_action,
            state_version=state.state_version,
            metadata={"source": "run_state", "phase": state.phase},
        ))

    @classmethod
    def from_runtime_state(
        cls, state: Any, *, run_id: str = ""
    ) -> "TaskLedgerController":
        """从 Agent Loop 的兼容运行时状态建立账本。

        这里故意只依赖 duck typing：Task Ledger 不能反向 import agent_loop，
        否则恢复路径会形成循环依赖。运行时 Step 只需提供 to_plan_step()。
        """
        steps = [
            step.to_plan_step() if hasattr(step, "to_plan_step") else step
            for step in list(getattr(state, "plan", []) or [])
        ]
        core_intent = dict(getattr(state, "core_intent", {}) or {})
        controller = cls.new(
            task_id=str(getattr(state, "task_id", "") or (f"task-{run_id}" if run_id else "task-runtime")),
            run_id=run_id,
            goal=str(getattr(state, "goal", "") or ""),
            success_criteria=core_intent.get(
                "success_criteria", ["完成用户请求并返回可验证结果"]
            ),
            constraints=core_intent.get("constraints", ()),
            steps=steps,
        )
        controller._refresh_status()
        return controller

    @classmethod
    def restore(cls, snapshot: dict[str, Any]) -> "TaskLedgerController":
        return cls(TaskLedger.model_validate(snapshot))

    @classmethod
    def recompute_after_conflict(
        cls, latest_state: RunState, local_state: RunState
    ) -> "TaskLedgerController":
        """基于最新 checkpoint 重算本地尚未提交的账本变化。

        CAS 冲突后不能把旧的本地快照直接重放。最新快照作为基线，
        本地步骤只补充新的事实、证据、错误和终态；终态不会被较旧的
        pending/running 状态回退。这样既保留并发 writer 的提交，也不丢
        本轮已经拿到的结构化结论。
        """
        latest = cls.from_run_state(latest_state, prefer_embedded=True).ledger
        local = cls.from_run_state(local_state, prefer_embedded=False).ledger
        merged = latest.model_copy(deep=True)

        if local.goal and local.goal != latest.goal:
            merged.goal = local.goal
        merged.success_criteria = _unique(
            [*latest.success_criteria, *local.success_criteria]
        )
        merged.constraints = _unique([*latest.constraints, *local.constraints])

        latest_steps = {step.id: step for step in merged.steps}
        for local_step in local.steps:
            target = latest_steps.get(local_step.id)
            if target is None:
                copied = local_step.model_copy(deep=True)
                merged.steps.append(copied)
                latest_steps[copied.id] = copied
                continue
            for field in ("facts", "evidence", "errors", "unresolved"):
                setattr(target, field, _unique([
                    *getattr(target, field), *getattr(local_step, field)
                ]))
            target.retry_count = max(target.retry_count, local_step.retry_count)
            target.tool_calls = max(target.tool_calls, local_step.tool_calls)
            if local_step.summary and not target.summary:
                target.summary = local_step.summary
            if local_step.reflection and not target.reflection:
                target.reflection = local_step.reflection
            if target.status in ("pending", "running") and local_step.status in (
                "done", "failed", "blocked"
            ):
                target.status = local_step.status

        controller = cls(merged)
        controller.ledger.evidence = controller._collect_evidence()
        controller.ledger.errors = controller._collect_errors()
        controller._refresh_status()
        controller.ledger.state_version = max(
            latest.state_version, local.state_version
        ) + 1
        return controller

    def snapshot(self) -> dict[str, Any]:
        return self.ledger.to_dict()

    def _step(self, step_id: int) -> PlanStep:
        for step in self.ledger.steps:
            if step.id == step_id:
                return step
        raise TaskLedgerError(f"不存在计划步骤：{step_id}")

    def start_step(self, step_id: int) -> PlanStep:
        step = self._step(step_id)
        if step.status not in ("pending", "running"):
            raise TaskLedgerError(f"步骤 {step_id} 当前状态不能执行：{step.status}")
        for dependency in step.depends_on:
            dependency_step = self._step(dependency)
            if dependency_step.status != "done":
                raise TaskLedgerError(f"步骤 {step_id} 依赖未完成：{dependency}")
        step.status = "running"
        self.ledger.status = "running"
        self.ledger.current_step_id = step_id
        self.ledger.next_action = "execute"
        self.ledger.state_version += 1
        return step

    def record_step(
        self,
        step_id: int,
        *,
        status: str,
        summary: str = "",
        facts: Iterable[str] = (),
        evidence: Iterable[str] = (),
        errors: Iterable[str] = (),
        unresolved: Iterable[str] = (),
        retry_count: int | None = None,
        tool_calls: int | None = None,
        reflection: str | None = None,
    ) -> PlanStep:
        if status not in {"pending", "running", "done", "failed", "blocked"}:
            raise TaskLedgerError(f"非法步骤状态：{status}")
        step = self._step(step_id)
        step.status = status
        if summary:
            step.summary = summary
        step.facts = _unique([*step.facts, *facts])
        step.evidence = _unique([*step.evidence, *evidence])
        step.errors = _unique([*step.errors, *errors])
        step.unresolved = _unique([*step.unresolved, *unresolved])
        if retry_count is not None:
            if retry_count < 0:
                raise TaskLedgerError("retry_count 不能为负数")
            step.retry_count = retry_count
        if tool_calls is not None:
            if tool_calls < 0:
                raise TaskLedgerError("tool_calls 不能为负数")
            step.tool_calls = tool_calls
        if reflection is not None:
            step.reflection = " ".join(str(reflection).split())[:400]
        self.ledger.evidence = self._collect_evidence()
        self.ledger.errors = self._collect_errors()
        self._refresh_status()
        self.ledger.state_version += 1
        return step

    def record_observation(self, step_id: int, observation: ToolObservation) -> PlanStep:
        """把工具观察压缩成账本字段，作为运行时唯一观察写入口。"""
        step = self._step(step_id)
        errors: list[str] = []
        unresolved: list[str] = []
        if not observation.ok:
            error_text = ""
            if observation.error is not None:
                error_text = observation.error.safe_message
            error_text = error_text or observation.summary or observation.content
            error_text = " ".join(str(error_text or "").split()).strip()[:200]
            if error_text:
                errors.append(error_text)
            unresolved_text = observation.error_kind or "工具执行失败"
            if error_text:
                unresolved_text += "：" + error_text
            unresolved.append(unresolved_text)
        return self.record_step(
            step_id,
            status=step.status,
            facts=observation.facts,
            evidence=observation.evidence,
            errors=errors,
            unresolved=unresolved,
            retry_count=step.retry_count + (1 if observation.retryable else 0),
        )

    def pause(self, reason: str) -> None:
        self.ledger.status = "paused"
        self.ledger.next_action = "ask_user"
        self.ledger.metadata["pause_reason"] = str(reason)
        self.ledger.state_version += 1

    def resume(self) -> None:
        if self.ledger.status != "paused":
            raise TaskLedgerError("只有 paused 账本可以恢复")
        self.ledger.status = "running"
        if any(step.status in ("failed", "blocked") for step in self.ledger.steps):
            self.ledger.next_action = "replan"
        else:
            self.ledger.next_action = "execute" if self.ledger.current_step_id else "plan"
        self.ledger.state_version += 1

    def _collect_evidence(self) -> list[LedgerEvidence]:
        result: list[LedgerEvidence] = []
        for step in self.ledger.steps:
            for value in [*step.facts, *step.evidence]:
                item = LedgerEvidence(value=value, source="step", step_id=step.id)
                if item not in result:
                    result.append(item)
        return result

    def _collect_errors(self) -> list[LedgerError]:
        result: list[LedgerError] = []
        for step in self.ledger.steps:
            for value in step.errors:
                item = LedgerError(message=value, step_id=step.id)
                if item not in result:
                    result.append(item)
        return result

    def _refresh_status(self) -> None:
        if any(step.status in ("failed", "blocked") for step in self.ledger.steps):
            self.ledger.status = "running"
            self.ledger.next_action = "replan"
            return
        if self.ledger.steps and all(step.status == "done" for step in self.ledger.steps):
            corpus = " ".join(
                value
                for step in self.ledger.steps
                for value in [step.summary, *step.facts, *step.evidence]
                if value
            )
            missing = [criterion for criterion in self.ledger.success_criteria if criterion not in corpus]
            if missing:
                self.ledger.status = "running"
                self.ledger.next_action = "check"
                self.ledger.metadata["missing_success_criteria"] = missing
                return
            self.ledger.status = "completed"
            self.ledger.current_step_id = None
            self.ledger.next_action = "finish"
            return
        pending = next((step for step in self.ledger.steps if step.status in ("pending", "running")), None)
        self.ledger.status = "running" if self.ledger.steps else "pending"
        self.ledger.current_step_id = pending.id if pending else None
        self.ledger.next_action = "execute" if pending else "plan"

    def apply_to_run_state(self, state: RunState) -> RunState:
        """把账本结论写回恢复快照；CAS/version 由调用方控制。"""
        if self.ledger.run_id and state.run_id and self.ledger.run_id != state.run_id:
            raise TaskLedgerError(
                f"账本 run_id 与 RunState 不一致：{self.ledger.run_id} != {state.run_id}"
            )
        persisted_ledger = self.ledger.model_copy(deep=True)
        if not persisted_ledger.run_id:
            persisted_ledger.run_id = state.run_id
        state.task_id = self.ledger.task_id
        state.core_intent = {
            **state.core_intent,
            "goal": self.ledger.goal,
            "constraints": list(self.ledger.constraints),
            "success_criteria": list(self.ledger.success_criteria),
        }
        state.steps = [step.model_copy(deep=True) for step in self.ledger.steps]
        state.current_step_id = self.ledger.current_step_id
        current = next((step for step in state.steps if step.id == state.current_step_id), None)
        state.current_subtask = current.goal if current else ""
        state.status = {
            "pending": "running", "running": "running", "paused": "paused",
            "completed": "completed", "failed": "failed",
        }[self.ledger.status]
        state.task_ledger = persisted_ledger
        state.budget_snapshot["task_ledger"] = self.snapshot()
        return state

    def commit_to_checkpoint(
        self,
        state: RunState,
        *,
        expected_state_version: int,
        lease_owner: str | None = None,
    ) -> RunState:
        """把账本和 RunState 作为一个 CAS 单元保存。

        外层 state_version 是 checkpoint 的并发版本；账本自己的 state_version
        只表示账本内部迁移次数。提交成功后返回下一版本的状态，冲突由
        checkpoint_store.CheckpointConflictError 原样抛出。
        """
        if state.state_version != expected_state_version:
            raise TaskLedgerError(
                "提交账本前的 RunState 版本不匹配："
                f"期望 {expected_state_version}，实际 {state.state_version}"
            )
        next_state = state.model_copy(deep=True)
        self.apply_to_run_state(next_state)
        next_state.state_version = expected_state_version + 1
        from checkpoint_store import save_checkpoint

        save_checkpoint(
            next_state,
            expected_state_version=expected_state_version,
            lease_owner=lease_owner,
        )
        return next_state


class TaskLedgerRuntimeAdapter:
    """让旧 AgentState/Step 通过 controller 写入 Task Ledger。

    controller 是运行时的写入口，Step 只是为了兼容现有 prompt、Trace 和返回值
    的投影视图。每次 controller 迁移后立即同步视图，避免两套状态在同一轮内漂移。
    """

    def __init__(self, runtime_state: Any, *, run_id: str = ""):
        self.runtime_state = runtime_state
        self.run_id = run_id
        self.controller = TaskLedgerController.from_runtime_state(
            runtime_state, run_id=run_id
        )

    def sync_from_runtime(self) -> TaskLedgerController:
        """仅在计划新建/恢复后重建 controller；正常字段更新不要调用它。"""
        self.controller = TaskLedgerController.from_runtime_state(
            self.runtime_state, run_id=self.run_id
        )
        return self.controller

    def _runtime_step(self, step_id: int):
        for step in list(getattr(self.runtime_state, "plan", []) or []):
            if step.id == step_id:
                return step
        return None

    def sync_to_runtime(self) -> None:
        """把账本步骤同步为旧 Step 的可读视图，不产生新的账本写入。"""
        for ledger_step in self.controller.ledger.steps:
            runtime_step = self._runtime_step(ledger_step.id)
            if runtime_step is None:
                continue
            runtime_step.status = ledger_step.status
            runtime_step.result = ledger_step.summary or (
                ledger_step.errors[0] if ledger_step.errors else ""
            )
            runtime_step.reflection = ledger_step.reflection
            runtime_step.tool_calls = ledger_step.tool_calls
            runtime_step.acceptance_criteria = list(ledger_step.acceptance_criteria)
            runtime_step.facts = list(ledger_step.facts)
            runtime_step.evidence = list(ledger_step.evidence)
            runtime_step.errors = list(ledger_step.errors)
            runtime_step.unresolved = list(ledger_step.unresolved)
            runtime_step.retry_count = ledger_step.retry_count
            runtime_step.plan_version = ledger_step.plan_version

    def record_step(self, step_id: int, **kwargs: Any) -> PlanStep:
        step = self.controller.record_step(step_id, **kwargs)
        self.sync_to_runtime()
        return step

    def record_observation(self, step_id: int, observation: ToolObservation) -> PlanStep:
        step = self.controller._step(step_id)
        self.controller.record_observation(step_id, observation)
        self.sync_to_runtime()
        return step
