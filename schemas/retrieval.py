"""M00 · Retrieval 契约 —— 检索请求 / 命中 / 上下文包 / 引用。

这些字段来自 M09 (RAG Retrieval) 的设计，M00 先把接口定死：
query、top_k、scope 决定"搜什么、搜多少、在哪搜"；命中与上下文包必须携带
可追溯的 source + 行号，供下游做 chunk 级引用 `[C#] path:line-line`。
"""

from __future__ import annotations

from typing import Any

from pydantic import Field

from ._base import ContractModel


class SearchQuery(ContractModel):
    """一次检索请求。"""

    text: str = Field(description="用户原始问句，不猜改写词")
    top_k: int = Field(default=8, ge=1, le=50)
    scope: str = Field(default="", description="限定检索范围（如某个目录/索引版本）")
    index_version: str | None = None


class SearchHit(ContractModel):
    """一条命中：携带可追溯到文件与行号的信息。"""

    document: str = Field(description="来源文档路径（相对索引根）")
    text: str = Field(default="", description="命中片段正文")
    start_line: int = Field(default=0, ge=1)
    end_line: int = Field(default=0, ge=0)
    score: float = Field(default=0.0)
    section: str = Field(default="", description="所在章节/标题")


class ContextPack(ContractModel):
    """最终塞进模型上下文的检索结果包（去重、带引用）。"""

    chunks: list[SearchHit] = Field(default_factory=list)
    citations: list["Citation"] = Field(default_factory=list)
    truncated: bool = False


class Citation(ContractModel):
    """一条引用：chunk 序号 -> 文件 + 行号区间，供 UI 折叠与跳转。"""

    number: int = Field(ge=1, description="引用序号 [C#]")
    document: str = ""
    start_line: int = 0
    end_line: int = 0
    score: float = 0.0


ContextPack.model_rebuild()