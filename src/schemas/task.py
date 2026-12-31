"""M03 Task Ledger 契约。"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field

from ._base import ContractModel
from .plan import PlanStep


class LedgerEvidence(ContractModel):
    """任务账本中的可追溯证据摘要。"""

    value: str
    source: Literal["step", "tool", "user", "checkpoint", "system"] = "step"
    step_id: int | None = Field(default=None, ge=1)


class LedgerError(ContractModel):
    """任务级错误；完整工具正文仍保留在 ToolObservation/Trace。"""

    message: str
    code: str = "task_error"
    step_id: int | None = Field(default=None, ge=1)
    retryable: bool = False


class TaskLedger(ContractModel):
    """当前任务的工作记忆，不包含完整对话历史。"""

    ledger_version: int = Field(default=1, ge=1)
    task_id: str
    run_id: str = ""
    goal: str
    success_criteria: list[str] = Field(default_factory=list)
    constraints: list[str] = Field(default_factory=list)
    steps: list[PlanStep] = Field(default_factory=list)
    status: Literal["pending", "running", "paused", "completed", "failed"] = "pending"
    current_step_id: int | None = Field(default=None, ge=1)
    evidence: list[LedgerEvidence] = Field(default_factory=list)
    errors: list[LedgerError] = Field(default_factory=list)
    next_action: Literal["plan", "execute", "check", "replan", "ask_user", "finish"] = "plan"
    state_version: int = Field(default=0, ge=0)
    metadata: dict[str, Any] = Field(default_factory=dict)


class TaskLedgerEvent(ContractModel):
    """Task Ledger 的紧凑变更投影，不保存完整工具正文。"""

    event_id: int | None = Field(default=None, ge=1)
    run_id: str
    task_id: str
    event_type: Literal[
        "created", "updated", "paused", "resumed", "replanned", "completed", "failed"
    ] = "updated"
    state_version: int = Field(default=0, ge=0)
    ledger_version: int = Field(default=1, ge=1)
    payload: dict[str, Any] = Field(default_factory=dict)
