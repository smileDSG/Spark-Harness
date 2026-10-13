"""M00 · RunEvent 契约 —— 一次 Agent 运行中的标准事件。"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field

from ._base import ContractModel


RunEventType = Literal[
    "run_started",
    "phase_changed",
    "mode_decided",
    "plan_created",
    "plan_changed",
    "action_requested",
    "observation_received",
    "progress_evaluated",
    "loop_decision",
    "reflection_verdict",
    "approval_requested",
    "checkpoint_saved",
    "output_delta",
    "user_input_requested",
    "task_ledger_changed",
    "model_call",
    "skill_invoked",
    "rag_retrieved",
    "citation_emitted",
    # citation_audit 是引用对齐审计的汇总事件（一次回答里引用发生时发一条）。
    # 漏加它的代价实测过：模型第一次真的输出 [C#] 时整条 run 直接 ValidationError 崩掉——
    # 此前 0/9 回答带引用，事件从不触发，缺陷一直潜伏。
    "citation_audit",
    "run_finished",
    "run_failed",
]


class RunEvent(ContractModel):
    """Trace、流式输出和测试共享的内部事件信封。"""

    type: RunEventType
    sequence: int = Field(ge=1)
    trace_id: str
    run_id: str
    step_id: int | None = None
    action_id: str | None = None
    payload: dict[str, Any] = Field(default_factory=dict)
    tokens: int = Field(default=0, ge=0)
    duration_seconds: float = Field(default=0.0, ge=0)
