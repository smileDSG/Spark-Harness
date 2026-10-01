"""M01 · Runtime Context。

RunContext 是一次 Agent 运行的边界对象：它把 request、session、owner、workspace、
policy、Skill/RAG/审批状态和 trace 状态放在同一个可传递的上下文里。

这个模块只负责上下文生命周期和隔离，不执行工具、不调用模型。
"""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from typing import Any
from uuid import uuid4

from pydantic import Field, PrivateAttr

from budget import BudgetLedger
from contracts import ContractModel, RunRequest


_VALID_MODES = {"auto", "direct", "react", "plan"}


def normalize_workspace(workspace: str | Path | None = None) -> str:
    """返回稳定的绝对工作区路径。"""
    return str(Path(workspace or ".").expanduser().resolve())


class RuntimeContext(ContractModel):
    """一次运行的上下文。"""

    request: RunRequest
    session_id: str = ""
    owner: str = ""
    workspace: str = ""
    policy: dict[str, Any] = Field(default_factory=dict)
    skill_state: dict[str, Any] = Field(default_factory=dict)
    retrieval_state: dict[str, Any] = Field(default_factory=dict)
    approval_state: dict[str, Any] = Field(default_factory=dict)
    trace_state: dict[str, Any] = Field(default_factory=dict)
    state: dict[str, Any] = Field(default_factory=dict)
    context_id: str = ""
    parent_id: str | None = None
    scope: str = "root"
    budget_tokens: int = 0
    budget_seconds: int = 0
    mode: str = "auto"
    budget_ledger: dict[str, dict[str, int]] = Field(default_factory=dict)
    budget_events: list[dict[str, Any]] = Field(default_factory=list)
    _budget: BudgetLedger | None = PrivateAttr(default=None)

    def attach_budget(self, budget: BudgetLedger) -> "RuntimeContext":
        """绑定本次运行唯一的 BudgetLedger，并刷新兼容快照字段。"""
        if not isinstance(budget, BudgetLedger):
            raise TypeError("budget 必须是 BudgetLedger")
        self._budget = budget
        self.sync_budget()
        return self

    @property
    def budget(self) -> BudgetLedger | None:
        return self._budget

    def sync_budget(self) -> None:
        """把绑定账本同步到可序列化字段；不复制另一套计费逻辑。"""
        if self._budget is None:
            return
        snapshot = self._budget.snapshot()
        self.budget_tokens = int(snapshot.get("token_budget") or 0)
        self.budget_seconds = int(snapshot.get("seconds_budget") or 0)
        self.budget_ledger = deepcopy(snapshot.get("by_category") or {})
        self.budget_events = deepcopy(snapshot.get("events") or [])

    @classmethod
    def create(
        cls,
        request: RunRequest,
        session: str = "",
        workspace: str = "",
        policy: dict[str, Any] | None = None,
        *,
        owner: str = "",
        budget_tokens: int = 0,
        budget_seconds: int = 0,
        mode: str = "auto",
    ) -> "RuntimeContext":
        if not isinstance(request, RunRequest):
            request = RunRequest.model_validate(request)
        if mode not in _VALID_MODES:
            raise ValueError(f"不支持的运行模式：{mode}")
        if budget_tokens < 0 or budget_seconds < 0:
            raise ValueError("预算不能为负数")
        return cls(
            request=request,
            session_id=session or request.session_id or "",
            owner=owner,
            workspace=workspace,
            policy=deepcopy(policy or {}),
            context_id=uuid4().hex,
            budget_tokens=budget_tokens,
            budget_seconds=budget_seconds,
            mode=mode,
        )

    def child(self, scope: str, *, token_budget: int | None = None) -> "RuntimeContext":
        if not scope or not scope.strip():
            raise ValueError("scope 不能为空")
        child = self.__class__(
            request=self.request,
            session_id=self.session_id,
            owner=self.owner,
            workspace=self.workspace,
            policy=deepcopy(self.policy),
            skill_state=deepcopy(self.skill_state),
            retrieval_state=deepcopy(self.retrieval_state),
            approval_state=deepcopy(self.approval_state),
            trace_state=deepcopy(self.trace_state),
            state=deepcopy(self.state),
            context_id=uuid4().hex,
            parent_id=self.context_id,
            scope=scope.strip(),
            budget_tokens=self.budget_tokens,
            budget_seconds=self.budget_seconds,
            mode=self.mode,
            budget_ledger=deepcopy(self.budget_ledger),
            budget_events=deepcopy(self.budget_events),
        )
        if self._budget is not None:
            child.attach_budget(self._budget.fork(token_budget, scope=scope.strip()))
        return child

    def merge_child_budget(self, child: "RuntimeContext") -> None:
        """把一个直接子上下文的局部预算合并回当前上下文。"""
        if not isinstance(child, RuntimeContext) or child.parent_id != self.context_id:
            raise ValueError("只能合并当前上下文的直接子上下文")
        if self._budget is None or child.budget is None:
            return
        self._budget.merge_child(child.budget)
        self.sync_budget()

    def record_budget(
        self,
        category: str,
        *,
        tokens: int = 0,
        seconds: int = 0,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        if not category or not category.strip():
            raise ValueError("budget category 不能为空")
        if tokens < 0 or seconds < 0:
            raise ValueError("预算消耗不能为负数")
        category = category.strip()
        if self._budget is not None:
            if tokens:
                self._budget.record_usage(category, tokens, metadata=metadata)
            self.sync_budget()
            return
        usage = self.budget_ledger.setdefault(category, {"tokens": 0, "seconds": 0})
        usage["tokens"] += tokens
        usage["seconds"] += seconds
        self.budget_events.append({
            "category": category,
            "tokens": tokens,
            "seconds": seconds,
            "metadata": deepcopy(metadata or {}),
        })

    @property
    def is_root(self) -> bool:
        return self.parent_id is None

    def record_state(self, key: str, value: Any) -> None:
        if not key:
            raise ValueError("state key 不能为空")
        self.state[key] = value

    def identity(self) -> dict[str, str]:
        return {
            "owner": self.owner,
            "session_id": self.session_id,
            "workspace": self.workspace,
            "context_id": self.context_id,
        }

    def snapshot(self) -> dict[str, Any]:
        """返回不暴露内部可变状态的 JSON 安全快照。"""
        self.sync_budget()
        return {
            "context_id": self.context_id,
            "parent_id": self.parent_id,
            "scope": self.scope,
            "mode": self.mode,
            "request": self.request.model_dump(mode="json"),
            "session_id": self.session_id,
            "owner": self.owner,
            "workspace": self.workspace,
            "policy": deepcopy(self.policy),
            "state": deepcopy(self.state),
            "skill_state": deepcopy(self.skill_state),
            "retrieval_state": deepcopy(self.retrieval_state),
            "approval_state": deepcopy(self.approval_state),
            "trace_state": deepcopy(self.trace_state),
            "budget_tokens": self.budget_tokens,
            "budget_seconds": self.budget_seconds,
            "budget_ledger": deepcopy(self.budget_ledger),
            "budget_events": deepcopy(self.budget_events),
        }


def build_run_context(
    request: RunRequest | str | dict[str, Any],
    *,
    session_id: str = "",
    owner: str = "",
    workspace: str = "",
    mode: str = "auto",
    policy: dict[str, Any] | None = None,
    token_budget: int = 0,
    seconds_budget: int = 0,
    budget: BudgetLedger | None = None,
) -> RuntimeContext:
    """兼容现有 Loop 测试和调用方的上下文工厂。"""
    if isinstance(request, str):
        request = RunRequest(text=request)
    context = RuntimeContext.create(
        request,
        session=session_id,
        workspace=normalize_workspace(workspace),
        policy=policy,
        owner=owner,
        budget_tokens=token_budget,
        budget_seconds=seconds_budget,
        mode=mode,
    )
    if budget is not None:
        context.attach_budget(budget)
    return context


RunContext = RuntimeContext
