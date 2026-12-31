"""RunState 的受控状态迁移。"""

from __future__ import annotations

from contracts import RunState, ToolAction, ToolObservation


class RunStateController:
    """集中维护恢复相关的不变量，避免调用方直接拼状态。"""

    _PHASE_TRANSITIONS = {
        "IDLE": {
            "PLANNING", "EXECUTING", "WAITING_USER", "WAITING_CONFIRMATION",
            "CHECKING", "DONE", "ERROR",
        },
        "PLANNING": {"PLANNING", "EXECUTING", "WAITING_USER", "ERROR", "DONE"},
        "EXECUTING": {
            "EXECUTING", "WAITING_USER", "WAITING_CONFIRMATION", "CHECKING",
            "DONE", "ERROR",
        },
        "WAITING_USER": {"EXECUTING", "PLANNING", "ERROR"},
        "WAITING_CONFIRMATION": {"EXECUTING", "WAITING_USER", "ERROR"},
        "CHECKING": {"EXECUTING", "WAITING_USER", "DONE", "ERROR"},
        "DONE": set(),
        "ERROR": {"EXECUTING", "ERROR"},
    }

    def __init__(self, state: RunState, on_phase_change=None):
        self.state = state
        self._on_phase_change = on_phase_change

    def should_execute(self, action: ToolAction) -> bool:
        if action.id in self.state.action_ids_completed:
            return False
        return not any(item.id == action.id for item in self.state.pending_tools)

    def _check_version(self, expected_version: int | None) -> None:
        if expected_version is not None and expected_version != self.state.state_version:
            raise ValueError(
                "state_version mismatch: "
                f"expected {expected_version}, actual {self.state.state_version}"
            )

    def _touch(self, expected_version: int | None = None) -> None:
        self._check_version(expected_version)
        self.state.state_version += 1

    def set_phase(
        self,
        phase: str,
        *,
        expected_version: int | None = None,
    ) -> None:
        """通过一个入口迁移阶段，并拒绝旧版本覆盖当前状态。"""
        if phase not in self._PHASE_TRANSITIONS:
            raise ValueError(f"unknown phase: {phase}")
        current = self.state.phase
        if phase != current and phase not in self._PHASE_TRANSITIONS[current]:
            raise ValueError(f"illegal phase transition: {current} -> {phase}")
        self._check_version(expected_version)
        if phase != current:
            self.state.phase = phase
            self.state.state_version += 1
            if self._on_phase_change is not None:
                try:
                    self._on_phase_change({
                        "from_phase": current,
                        "to_phase": phase,
                        "state_version": self.state.state_version,
                    })
                except Exception as err:
                    # 观测是旁路能力，不能让状态迁移因消费者失败而回滚。
                    print(
                        f"[state] phase 事件回调失败（不影响状态）："
                        f"{type(err).__name__}: {err}"
                    )

    def begin_action(self, action: ToolAction) -> bool:
        if not self.should_execute(action):
            return False
        if not action.operation_id:
            action.operation_id = f"op-{action.id}"
        previous_phase = self.state.phase
        self.state.pending_action = action
        self.state.pending_tools.append(action)
        self.set_phase("EXECUTING")
        if previous_phase == self.state.phase:
            # set_phase only increments on a real transition; every accepted
            # action is still a state commit and must advance its version.
            self._touch()
        return True

    def record_observation(self, observation: ToolObservation) -> None:
        self.state.last_observation = observation
        # 写操作超时或响应丢失时，结果仍可能已经生效；保留 pending action，
        # 让恢复流程先查询/确认，而不是把 unknown 当成普通失败后重做。
        if observation.effect_status == "unknown":
            self._touch()
            return
        # 可重试失败只结束本次尝试，不能把 action_id 记成完成；这样恢复或
        # 后续调度仍可用同一个 operation_id 重试。不可重试失败和成功都终结动作。
        terminal = observation.ok or not observation.retryable
        if terminal and observation.action_id not in self.state.action_ids_completed:
            self.state.action_ids_completed.append(observation.action_id)
        self.state.pending_tools = [
            item for item in self.state.pending_tools
            if item.id != observation.action_id
        ]
        if (
            self.state.pending_action is not None
            and self.state.pending_action.id == observation.action_id
        ):
            self.state.pending_action = None
        self._touch()

    def set_pending_approval(self, request_id: str, fingerprint: str, operation_id: str) -> None:
        self.state.pending_approval_id = request_id
        self.state.pending_approval_fingerprint = fingerprint
        self.state.pending_approval_operation_id = operation_id
        self._touch()

    def clear_pending_approval(self) -> None:
        self.state.pending_approval_id = None
        self.state.pending_approval_fingerprint = None
        self.state.pending_approval_operation_id = None
        self._touch()

    def resolve_pending_effect(self, action_id: str, *, succeeded: bool) -> ToolObservation | None:
        """处理崩溃窗口中的未知副作用。

        succeeded=True 表示用户/外部查询确认副作用已经发生；False 只清理
        pending 状态，让稳定 operation_id 的动作可以安全重试。
        """
        action = next((item for item in self.state.pending_tools if item.id == action_id), None)
        if action is None:
            return None
        if succeeded:
            observation = ToolObservation(
                action_id=action.id,
                operation_id=action.operation_id,
                tool=action.name,
                ok=True,
                content="[恢复确认] 外部副作用已由用户确认生效。",
                summary="恢复确认：副作用已生效",
                effect_status="succeeded",
            )
            self.record_observation(observation)
            return observation
        self.state.pending_tools = [item for item in self.state.pending_tools if item.id != action_id]
        if self.state.pending_action is not None and self.state.pending_action.id == action_id:
            self.state.pending_action = None
        self._touch()
        return None

    def pause(
        self, reason: str, *, pending_user_question: str | None = None,
        pending_input_kind: str | None = None,
    ) -> None:
        previous_phase = self.state.phase
        self.state.status = "paused"
        self.state.pause_reason = reason
        self.state.pending_user_question = pending_user_question
        self.state.pending_input_kind = pending_input_kind
        self.set_phase("WAITING_USER")
        if previous_phase == self.state.phase:
            self._touch()

    def resume(self) -> None:
        previous_phase = self.state.phase
        self.state.status = "running"
        self.state.pause_reason = ""
        self.state.pending_user_question = None
        self.state.pending_input_kind = None
        self.set_phase("EXECUTING")
        if previous_phase == self.state.phase:
            self._touch()

    def complete(self) -> None:
        previous_phase = self.state.phase
        self.state.status = "completed"
        self.state.pause_reason = ""
        self.state.pending_user_question = None
        self.state.pending_input_kind = None
        self.state.pending_action = None
        self.state.pending_tools = []
        self.set_phase("DONE")
        if previous_phase == self.state.phase:
            self._touch()

    def fail(self, reason: str) -> None:
        previous_phase = self.state.phase
        self.state.status = "failed"
        self.state.pause_reason = reason
        self.set_phase("ERROR")
        if previous_phase == self.state.phase:
            self._touch()
