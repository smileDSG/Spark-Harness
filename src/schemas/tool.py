"""M00 · Tool 契约 —— 工具元数据 / 一次调用 / 一次结果。

对齐现状 tools.py 的花名册：
  ToolSpec  = tools.py 里每个工具的 "spec"（name / description / parameters / required）；
  ToolCall  = 模型点名调用时的参数；ToolResult = 工具执行后那句话 + 元信息。
M04 Capability Registry 会把 ToolSpec 扩展成带 kind / risk / approval 的完整元数据。
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field

from ._base import ContractModel


class ToolSpec(ContractModel):
    """一份工具的"说明书"：模型只看 description 判断什么时候用，参数给 JSON Schema。"""

    name: str
    description: str = ""
    parameters: dict[str, Any] = Field(default_factory=dict)
    required: list[str] = Field(default_factory=list)


class Capability(ContractModel):
    """工具说明书之外的宿主执行策略。

    ToolSpec 回答“模型怎么调用工具”，Capability 回答“宿主允许工具怎么运行”。
    两者分开后，Skill 只能缩小工具集合，不能绕过宿主的风险和审批策略。
    """

    spec: ToolSpec
    kind: Literal["read", "write", "execute", "external"] = "read"
    risk: Literal["low", "medium", "high"] = "low"
    approval: Literal["auto", "ask", "deny"] = "auto"
    timeout_seconds: int = Field(default=30, ge=1)
    max_output_tokens: int = Field(default=1000, ge=1)
    idempotent: bool = True


class ToolCall(ContractModel):
    """模型点名调用某工具的这次动作。"""

    name: str
    args: dict[str, Any] = Field(default_factory=dict)


class ToolResult(ContractModel):
    """工具执行结果：一段人/模型可读文字 + 是否成功 + 是否可重试的证据。"""

    ok: bool = True
    content: str = ""
    error: str | None = None
    retryable: bool = False


class ToolError(ContractModel):
    """宿主可消费、且可以安全回填模型的工具错误信封。"""

    category: str = "tool"
    code: str
    retryable: bool = False
    outcome: Literal["not_started", "failed", "unknown", "succeeded"] = "failed"
    retry_after_ms: int | None = Field(default=None, ge=0)
    safe_message: str = "工具执行失败。"


class ToolAction(ContractModel):
    """Agent 请求执行的一次工具动作。"""

    id: str
    operation_id: str = ""
    name: str
    args: dict[str, Any] = Field(default_factory=dict)
    step_id: int | None = None
    risk: Literal["low", "medium", "high"] = "low"


class ToolObservation(ContractModel):
    """工具动作执行后的结构化观察结果。"""

    action_id: str
    operation_id: str = ""
    tool: str
    ok: bool
    content: str = ""
    summary: str = ""
    error_kind: str | None = None
    error: ToolError | None = None
    retryable: bool = False
    facts: list[str] = Field(default_factory=list)
    evidence: list[str] = Field(default_factory=list)
    files_changed: list[str] = Field(default_factory=list)
    file_effect: dict[str, str] = Field(default_factory=dict)
    duration_seconds: float = 0.0
    truncated: bool = False
    effect_status: Literal["not_started", "unknown", "succeeded", "failed"] = "succeeded"


def from_registry_spec(spec: dict[str, Any]) -> ToolSpec:
    """把 tools.py 花名册里的 spec 字典转成契约（渐进接入用，不改 tools.py）。

    tools.py 的结构：{"name":..., "description":..., "parameters":..., "required":...}
    """
    return ToolSpec(
        name=spec["name"],
        description=spec.get("description", ""),
        parameters=spec.get("parameters", {}),
        required=spec.get("required", []),
    )
