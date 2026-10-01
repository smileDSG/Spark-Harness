"""M00 · Run 契约 —— 一次 Agent 运行的输入/上下文/输出。

对齐现状 agent_loop.run 的真实形状：
  输入 RunRequest：text / session_id / skill；
  输出 RunResult：answer / rounds / stopped_by / tool_trace / tokens / seconds / trace_id
    （另含 mode / plan / replans / complexity / actions / ask，都是 run() 实际返回字段）。
RunContext 承载运行期可变的执行状态（session、owner、workspace、预算），M01 会在此基础上做实。
"""

from __future__ import annotations

from typing import Any

from pydantic import Field

from ._base import ContractModel


class RunRequest(ContractModel):
    """用户下发的运行请求。这是"别的模块不猜、必需字段必须给"的边界。"""

    text: str = Field(description="用户指令原文")
    session_id: str | None = None
    skill: str | None = Field(default=None, description="技能 id；None = 通用助手")


class ModeDecision(ContractModel):
    """一次运行的模式选择结果，供 trace / SSE / 评测回放。"""

    mode: str = Field(description="direct / react / plan")
    complexity: str = "low"
    determinism: str = "exploratory"
    quality_requirement: str = "normal"
    needs_tools: bool = False
    reasons: list[str] = Field(default_factory=list)
    forced: bool = False


class RunContext(ContractModel):
    """一次运行的可变状态：请求 + 归属 + 目录 + 预算。M01 会扩展 budget 等。"""

    request: RunRequest
    session_id: str = ""
    owner: str = ""
    workspace: str = ""
    # 预算占位：M01 以前保持 0 即可，各能力按需保留/压缩
    budget_tokens: int = 0
    budget_seconds: int = 0


class ToolTraceItem(ContractModel):
    """tool_trace 里的一步：动作 + 工具 + 参数预览 + 结果预览 + 耗时。"""

    action: str = ""
    tool: str | None = None
    args: dict[str, Any] = Field(default_factory=dict)
    result_preview: str = ""
    seconds: float = 0


class RunResult(ContractModel):
    """Agent 运行结果。字段与 agent_loop.run() 当前返回对齐。"""

    answer: str
    stopped_by: str
    rounds: int = 1
    tokens: int = 0
    seconds: float = 0.0
    trace_id: str = ""
    tool_trace: list[ToolTraceItem] = Field(default_factory=list)
    mode: str = ""
    plan: list[dict[str, Any]] = Field(default_factory=list)
    replans: int = 0
    complexity: str = ""
    ask: dict[str, Any] | None = None
