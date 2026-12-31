"""M00 · Skill 契约 —— 技能清单 / 选择结果 / 执行结果。

字段来自 M10 (Skill Registry/Selector/Runner) 与课程核验的 SKILL.md frontmatter：
description、when_to_use、disable-model-invocation、user-invocable、paths、
allowed_tools、version。Skill 只能缩窄宿主能力，allowed_tools 由 M04 做交集过滤。
"""

from __future__ import annotations

from typing import Any

from pydantic import Field

from ._base import ContractModel


class SkillManifest(ContractModel):
    """一份 SKILL.md 的元数据清单：负责首次筛选，不内嵌正文。"""

    name: str
    description: str = ""
    when_to_use: str = ""
    disable_model_invocation: bool = False
    user_invocable: bool = True
    paths: list[str] = Field(default_factory=list)
    allowed_tools: list[str] | None = Field(default=None, description="None = 不额外缩窄")
    version: str = "1"
    max_length: int = Field(default=0, ge=0)


class SkillSelection(ContractModel):
    """选择结果：一个主 Skill + 至多一个 helper，附选择原因与证据。"""

    skill: str = ""
    helper: str | None = None
    reason: str = ""
    matched_rule: str = ""
    evidence: list[str] = Field(default_factory=list)


class SkillResult(ContractModel):
    """一次 Skill 运行的输出。必须是结构化可校验结果，不是一段自由散文。"""

    ok: bool = True
    skill: str = ""
    summary: str = ""
    output: Any = None
    error: str | None = None
    citations: list[str] = Field(default_factory=list)