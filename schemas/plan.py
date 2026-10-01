"""M00 · Plan 契约 —— 计划步骤与反思结论。"""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from ._base import ContractModel


class PlanStep(ContractModel):
    """可判断、可压缩、可持久化的一步计划。"""

    id: int = Field(ge=1)
    goal: str
    status: Literal["pending", "running", "done", "failed", "blocked"] = "pending"
    depends_on: list[int] = Field(default_factory=list)
    acceptance_criteria: list[str] = Field(default_factory=list)
    summary: str = ""
    facts: list[str] = Field(default_factory=list)
    evidence: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    unresolved: list[str] = Field(default_factory=list)
    reflection: str = ""
    tool_calls: int = Field(default=0, ge=0)
    retry_count: int = Field(default=0, ge=0)
    plan_version: int = Field(default=1, ge=1)


class ReflectionVerdict(ContractModel):
    """Reflection 对当前任务质量和下一步动作的结构化判断。"""

    enough: bool | None
    reason: str = ""
    missing: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    evidence: list[str] = Field(default_factory=list)
    next_action: Literal["finish", "retry", "replan", "ask_user", "unknown"] = "unknown"
    confidence: Literal["low", "medium", "high"] = "medium"
    trigger: Literal[
        "missing_evidence",
        "precondition_failed",
        "new_fact_changes_plan",
        "blocked_needs_alternative",
        "user_constraint_changed",
    ] | None = None
