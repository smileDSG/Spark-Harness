"""M02 · Prompt Context 契约。"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field

from ._base import ContractModel


class ContextSection(ContractModel):
    """一类可独立估算、裁剪和记账的模型上下文。"""

    name: str
    messages: list[dict[str, Any]] = Field(default_factory=list)
    estimated_tokens: int = Field(default=0, ge=0)
    original_tokens: int = Field(default=0, ge=0)
    truncated: bool = False


class PromptContextPack(ContractModel):
    """一次模型调用最终使用的分段上下文与压缩报告。"""

    stage: Literal[
        "unknown", "direct", "react", "plan", "controller",
        "reflect", "replan", "summary",
    ] = "unknown"
    sections: list[ContextSection] = Field(default_factory=list)
    output_reserve: int = Field(default=0, ge=0)
    total_estimated_tokens: int = Field(default=0, ge=0)
    compression_actions: list[str] = Field(default_factory=list)
