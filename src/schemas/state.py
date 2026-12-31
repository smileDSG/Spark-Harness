"""可持久化的 Agent 运行状态契约。"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field

from ._base import ContractModel
from .plan import PlanStep, ReflectionVerdict
from .run import ModeDecision
from .task import TaskLedger
from .tool import ToolAction, ToolObservation


class RunState(ContractModel):
    """一次运行可保存、可恢复的最小状态快照。"""

    run_id: str
    session_id: str = ""
    task_id: str = ""
    turn_id: int = Field(default=0, ge=0)
    state_version: int = Field(default=0, ge=0)
    workflow_version: int = Field(default=1, ge=1)
    status: Literal["running", "paused", "completed", "failed"] = "running"
    goal: str
    core_intent: dict[str, Any] = Field(default_factory=dict)
    current_subtask: str = ""
    context_snapshot: dict[str, Any] = Field(default_factory=dict)
    phase: Literal[
        "IDLE",
        "PLANNING",
        "EXECUTING",
        "WAITING_USER",
        "WAITING_CONFIRMATION",
        "CHECKING",
        "DONE",
        "ERROR",
    ] = "IDLE"
    mode_decision: ModeDecision
    plan_version: int = Field(default=0, ge=0)
    steps: list[PlanStep] = Field(default_factory=list)
    # 当前任务的结论账本；完整对话仍由 Session/History 保存。
    task_ledger: TaskLedger | None = None
    current_step_id: int | None = None
    pending_action: ToolAction | None = None
    pending_tools: list[ToolAction] = Field(default_factory=list)
    pending_approval_id: str | None = None
    pending_approval_fingerprint: str | None = None
    pending_approval_operation_id: str | None = None
    last_observation: ToolObservation | None = None
    last_reflection: ReflectionVerdict | None = None
    action_ids_completed: list[str] = Field(default_factory=list)
    budget_snapshot: dict[str, Any] = Field(default_factory=dict)
    pause_reason: str = ""
    pending_user_question: str | None = None
    pending_input_kind: Literal[
        "target_file", "edit_instruction", "path_confirmation", "operation_confirmation",
        "tool_approval",
    ] | None = None
    target_file: str | None = None
    edit_instruction: str | None = None
