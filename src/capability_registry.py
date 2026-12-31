"""Capability Registry：把旧工具花名册升级为可查询的能力元数据。

第一阶段只做 Adapter，不接管执行：

* `tools.REGISTRY` 仍然是工具说明和函数实现的来源；
* Registry 只增加 kind/risk/approval/timeout/output/idempotent 元数据；
* `legacy` 策略保持当前产品行为，写工具不会因为本模块上线而突然暂停；
* `strict` 策略为后续 ApprovalGate 接入提供明确的 ask/deny 语义。

这样可以先测试能力决策，再把真实执行路径迁移到 Tool Runtime。
"""

from __future__ import annotations

from typing import Literal

import tools
from contracts import Capability, ToolSpec, from_registry_spec


PolicyName = Literal["legacy", "strict"]
DEFAULT_POLICY: PolicyName = "legacy"

_READ_TOOLS = {"list_files", "read_file", "glob_files", "search_files", "rag_search"}
_WRITE_TOOLS = {"write_note", "edit_file", "append_file"}
_EXECUTE_TOOLS = {"run_python"}


def _validate_policy(policy: str | None) -> PolicyName:
    value = policy or DEFAULT_POLICY
    if value not in ("legacy", "strict"):
        raise ValueError(f"未知 capability policy {value!r}，支持 legacy 或 strict")
    return value  # type: ignore[return-value]


def _allowed_names(skill: str | None) -> set[str] | None:
    """复用 tools 的技能可见性规则，避免 Registry 和旧接口分叉。

    技能可能是内置的，也可能是后装的（见 skill_store.py），
    所以这里必须问 tools 要统一的视图，而不是自己去读 SKILLS 字典。
    """
    return tools.get_skill_tools(skill)


def _metadata(name: str) -> dict[str, object]:
    if name in _READ_TOOLS:
        return {
            "kind": "read",
            "risk": "low",
            "approval": "auto",
            "timeout_seconds": 30,
            "max_output_tokens": 1000,
            "idempotent": True,
        }
    if name in _WRITE_TOOLS:
        return {
            "kind": "write",
            "risk": "medium",
            "approval": "ask",
            "timeout_seconds": 30,
            "max_output_tokens": 1000,
            "idempotent": False,
        }
    if name in _EXECUTE_TOOLS:
        return {
            "kind": "execute",
            "risk": "high",
            "approval": "ask",
            "timeout_seconds": 60,
            "max_output_tokens": 4000,
            "idempotent": False,
        }
    # 连接器工具：读 connector_manager 在启动时登记的元数据（显式放行才动）。
    try:
        from connector_manager import CONNECTOR_METADATA

        if name in CONNECTOR_METADATA:
            return dict(CONNECTOR_METADATA[name])
    except Exception:  # noqa: BLE001
        pass
    # 新工具没有登记到分类表时宁可保守处理，避免被默认为可写或可执行。
    return {
        "kind": "external",
        "risk": "high",
        "approval": "deny",
        "timeout_seconds": 30,
        "max_output_tokens": 1000,
        "idempotent": False,
    }


def _build_capability(name: str, policy: PolicyName) -> Capability | None:
    item = tools.REGISTRY.get(name)
    if item is None:
        return None
    spec: ToolSpec = from_registry_spec(item["spec"])
    metadata = _metadata(name)
    # legacy 是兼容开关，不修改 strict 元数据，只把已有写工具视为旧路径自动放行。
    if policy == "legacy" and metadata["approval"] == "ask":
        metadata["approval"] = "auto"
    return Capability(spec=spec, **metadata)


class CapabilityRegistry:
    """对现有工具花名册提供能力查询的深 Module。"""

    def __init__(self, policy: PolicyName = DEFAULT_POLICY):
        self.policy = _validate_policy(policy)

    def resolve(
        self,
        name: str,
        policy: str | None = None,
        skill: str | None = None,
    ) -> Capability | None:
        """解析一个工具；未知或当前 Skill 不可见时返回 None。"""
        allowed = _allowed_names(skill)
        if allowed is not None and name not in allowed:
            return None
        return _build_capability(name, _validate_policy(policy or self.policy))

    def list_for(self, skill: str | None = None, policy: str | None = None) -> list[Capability]:
        """按 Skill 可见集合列出能力，顺序沿用旧 REGISTRY。"""
        effective_policy = _validate_policy(policy or self.policy)
        allowed = _allowed_names(skill)
        result = []
        for name in tools.REGISTRY:
            if allowed is not None and name not in allowed:
                continue
            capability = _build_capability(name, effective_policy)
            if capability is not None:
                result.append(capability)
        return result

    def list_capabilities(self, skill: str | None = None, policy: str | None = None) -> list[Capability]:
        """语义更直观的别名，便于 API 层调用。"""
        return self.list_for(skill=skill, policy=policy)


default_registry = CapabilityRegistry()


def resolve(
    name: str,
    policy: str | None = None,
    skill: str | None = None,
) -> Capability | None:
    return default_registry.resolve(name, policy=policy, skill=skill)


def list_capabilities(skill: str | None = None, policy: str | None = None) -> list[Capability]:
    return default_registry.list_for(skill=skill, policy=policy)

