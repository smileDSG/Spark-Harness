"""M00 · Approval 契约 —— 人机确认的请求 / 决定。

字段来自 M06 (Execution/Approval) 的设计。ApprovalRequest 描述"要做什么、风险多高、影响预览"；
ApprovalDecision 是用户的决定。MVP 只落接口，审批逻辑在 M06 实现。
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field

from ._base import ContractModel


class ApprovalRequest(ContractModel):
    """一次需要人确认的动作。"""

    id: str = Field(description="request_id，决定/恢复靠它")
    action: str = Field(description="动作类型：write / execute / delete / network ……")
    risk: Literal["low", "medium", "high"] = "medium"
    target: str = ""
    preview: str = Field(default="", description="将产生影响的预览，给人看清楚")
    extra: dict[str, Any] = Field(default_factory=dict)


class ApprovalDecision(ContractModel):
    """人对一次审批请求的决定。"""

    request_id: str
    decision: Literal["allow", "deny"] = "deny"
    note: str = ""


class ApprovalDenial(ContractModel):
    """Capability 被宿主策略拒绝时的明确结果。

    这不是工具执行错误：动作在进入执行函数前就被拒绝，调用方可以据此
    记录 approval_denied 事件，而不是把它伪装成普通工具失败。
    """

    code: str = "approval_denied"
    action_id: str
    tool: str
    reason: str
