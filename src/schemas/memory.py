"""长期记忆契约：跨 session 仍有价值、可检索、可撤销的结构化事实。"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field

from ._base import ContractModel


class MemoryItem(ContractModel):
    """一条长期记忆；原始对话、工具输出和 RAG 文档不直接等同于它。"""

    id: str = ""
    owner_id: str
    scope: Literal["user", "project", "session"] = "user"
    scope_id: str = ""
    kind: Literal["semantic", "episodic", "procedural", "entity"]
    key: str
    content: str
    source_type: Literal["user_confirmed", "agent_derived", "tool", "reflection"] = "user_confirmed"
    source_ref: str = ""
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    importance: float = Field(default=0.5, ge=0.0, le=1.0)
    tags: list[str] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)
    status: Literal["active", "superseded", "deleted"] = "active"
    created_at: str = ""
    updated_at: str = ""
    expires_at: str | None = None
