"""Approval Gate：只判断动作能否进入执行，不执行工具也不修改文件。"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Literal
from uuid import uuid4

from contracts import ApprovalDenial, ApprovalDecision, ApprovalRequest, Capability, ToolAction


PolicyName = Literal["legacy", "strict"]


class ApprovalGate:
    """把 Capability 的 approval 策略转换为 allow/ask/deny 结果。

    `check()` 的返回协议很小：
    * `None`：允许进入执行；
    * `ApprovalRequest`：需要保存 pending 状态并询问用户；
    * `ApprovalDenial`：明确拒绝，调用方不得执行工具。

    本轮只实现判断和 request 记录；真正的暂停、恢复和持久化仍由 RunState/Checkpoint
    负责，避免把状态迁移偷偷塞进权限模块。
    """

    def __init__(
        self,
        policy: PolicyName = "legacy",
        request_id_factory: Callable[[], str] | None = None,
    ):
        if policy not in ("legacy", "strict"):
            raise ValueError(f"未知 approval policy {policy!r}，支持 legacy 或 strict")
        self.policy = policy
        self._request_id_factory = request_id_factory or (lambda: f"approval-{uuid4().hex[:12]}")
        self._pending: dict[str, ApprovalRequest] = {}

    @staticmethod
    def _target(action: ToolAction, context: dict[str, Any] | None) -> str:
        context = context or {}
        if context.get("target"):
            return str(context["target"])
        for key in ("path", "title", "command", "url"):
            if action.args.get(key):
                return str(action.args[key])
        return action.name

    def check(
        self,
        action: ToolAction,
        capability: Capability | None,
        context: dict[str, Any] | None = None,
        *,
        approved: bool = False,
    ) -> ApprovalRequest | ApprovalDenial | None:
        if capability is None:
            return ApprovalDenial(
                action_id=action.id,
                tool=action.name,
                reason="找不到该工具的能力说明，未知能力默认拒绝执行。",
            )
        if capability.spec.name != action.name:
            return ApprovalDenial(
                action_id=action.id,
                tool=action.name,
                reason="动作名称与能力说明不一致，拒绝执行。",
            )

        if capability.approval == "deny":
            return ApprovalDenial(
                action_id=action.id,
                tool=action.name,
                reason="该能力被宿主策略明确禁止。",
            )
        if approved or capability.approval == "auto" or self.policy == "legacy":
            return None

        target = self._target(action, context)
        request = ApprovalRequest(
            id=self._request_id_factory(),
            action=capability.kind,
            risk=capability.risk,
            target=target,
            preview=f"即将调用 {action.name}，目标：{target}",
            extra={
                "tool": action.name,
                "action_id": action.id,
                "idempotent": capability.idempotent,
            },
        )
        self._pending[request.id] = request
        return request

    def pending(self) -> list[ApprovalRequest]:
        return list(self._pending.values())

    def resolve(self, decision: ApprovalDecision) -> ApprovalRequest | None:
        """消费一条决定；本轮只维护内存 pending，持久化由 Checkpoint 负责。"""
        request = self._pending.pop(decision.request_id, None)
        if request is None:
            raise KeyError(f"找不到待审批请求 {decision.request_id!r}")
        return request if decision.decision == "allow" else None
