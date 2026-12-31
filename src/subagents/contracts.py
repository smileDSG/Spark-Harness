"""M11 · Subagent 契约 —— 子任务的输入、输出、状态与合并结果。

对应 docs/obsidian/04-Spark-Harness模块架构.md 的 M11（隔离并行、结构化合并）
与 docs/obsidian/03-Skill工程手册.md「Skill 与 Subagent」一节。

文档要求的子任务契约要素，逐条落到字段上：
  - 输入          -> SubtaskSpec.input
  - 输出 schema   -> SubtaskSpec.output_schema（必填，防止"随便返回点啥"）
  - 可用工具      -> SubtaskSpec.allowed_tools（只能缩窄，不能比宿主更宽）
  - 超时          -> SubtaskSpec.timeout_seconds
  - evidence      -> SubtaskResult.evidence（子任务自证，可验收）

两条硬约束在契约层就表达出来，而不是只写在注释里：
  1. **并行任务不能无协调地写同一目标** -> SubtaskSpec.write_targets 必填且非空时
     才允许写；合并阶段由 merge_results 检测同目标写入冲突。
  2. **部分失败必须可见** -> SubtaskStatus 含 failed/timeout，主流程
     SubagentMergeResult.partial_failure 显式暴露，不允许静默吞掉。
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field

from schemas._base import ContractModel

SubtaskStatus = Literal["ok", "failed", "timeout", "rejected"]
MergeStatus = Literal["ok", "partial", "conflict"]


class SubtaskSpec(ContractModel):
    """一个可独立执行、可独立验收的子任务。"""

    subtask_id: str
    goal: str
    input: dict[str, Any] = Field(default_factory=dict)
    # 输出 schema：至少要声明 result 字段的类型（如 {"type": "object"}）。
    # 故意不做完整 JSON Schema 校验引擎 —— 这里只保证"声明了形状"，够用且零依赖。
    output_schema: dict[str, Any] = Field(default_factory=lambda: {"type": "object"})
    # 允许使用的工具；None = 不额外缩窄（仍受宿主 capability 门限制）。
    allowed_tools: list[str] | None = None
    # 该子任务会写哪些目标（文件路径等）。用于合并期冲突检测。
    # 显式声明 = 无协调的并行写会被拦下；纯读任务留空。
    write_targets: list[str] = Field(default_factory=list)
    timeout_seconds: float = Field(default=60.0, gt=0)
    # 该子任务是否必须产出 evidence（可验收证据）。True 时缺 evidence 判失败。
    require_evidence: bool = True


class SubtaskResult(ContractModel):
    """单个子任务的执行结果。失败也要有结果对象 —— 不能凭空消失。"""

    subtask_id: str
    status: SubtaskStatus
    result: dict[str, Any] = Field(default_factory=dict)
    evidence: list[str] = Field(default_factory=list)
    error: str | None = None
    duration_seconds: float = Field(default=0.0, ge=0)
    tool_calls: int = Field(default=0, ge=0)
    # 该子任务实际写过的目标（用于与 spec 声明核对，防止越权写）。
    wrote_targets: list[str] = Field(default_factory=list)


class SubagentConflict(ContractModel):
    """并行写冲突：两个子任务声称写了同一个目标。"""

    target: str
    subtask_ids: list[str]
    resolution: Literal["first_wins", "last_wins", "needs_review"] = "needs_review"


class SubagentMergeResult(ContractModel):
    """主 Agent 拿到的东西：结构化合并结果，不是原始日志堆。"""

    status: MergeStatus
    results: list[SubtaskResult] = Field(default_factory=list)
    conflicts: list[SubagentConflict] = Field(default_factory=list)
    # 部分失败必须可见：哪个 subtask 失败了、失败在哪
    partial_failure: bool = False
    failed_subtask_ids: list[str] = Field(default_factory=list)
    # 合并后的摘要（只放结论，不回灌子任务的全量上下文）
    summary: dict[str, Any] = Field(default_factory=dict)
    total_duration_seconds: float = Field(default=0.0, ge=0)
