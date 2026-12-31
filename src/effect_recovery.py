"""Connector-side query/revoke contract for uncertain external effects."""

from __future__ import annotations

from dataclasses import dataclass
from threading import RLock
from typing import Literal, Protocol

from contracts import ToolAction


EffectQueryStatus = Literal["succeeded", "failed", "not_found", "unknown"]


@dataclass(frozen=True)
class EffectQueryResult:
    """A connector's bounded answer about one logical operation."""

    status: EffectQueryStatus
    summary: str = ""
    content: str = ""
    evidence: tuple[str, ...] = ()
    retryable: bool = False
    error_code: str = ""
    safe_message: str = ""


class EffectAdapter(Protocol):
    """Connector contract; implementations must use the stable operation_id."""

    def query(self, action: ToolAction) -> EffectQueryResult:
        ...

    def revoke(self, action: ToolAction) -> EffectQueryResult:
        ...


class EffectRecoveryRegistry:
    """Maps tool names to connector recovery adapters without serializing callables."""

    def __init__(self):
        self._adapters: dict[str, EffectAdapter] = {}
        self._lock = RLock()

    def register(self, tool: str, adapter: EffectAdapter, *, replace: bool = False) -> None:
        if not tool or not tool.strip():
            raise ValueError("effect adapter tool 不能为空")
        if not callable(getattr(adapter, "query", None)):
            raise TypeError("effect adapter 必须提供 query()")
        if not callable(getattr(adapter, "revoke", None)):
            raise TypeError("effect adapter 必须提供 revoke()")
        with self._lock:
            if tool in self._adapters and not replace:
                raise ValueError(f"effect adapter {tool} 已经注册")
            self._adapters[tool] = adapter

    def _resolve(self, action: ToolAction) -> EffectAdapter | None:
        with self._lock:
            return self._adapters.get(action.name)

    @staticmethod
    def _safe_call(adapter: EffectAdapter, method: str, action: ToolAction) -> EffectQueryResult:
        try:
            result = getattr(adapter, method)(action)
        except Exception:
            return EffectQueryResult(
                status="unknown",
                summary="connector 恢复查询失败",
                safe_message="无法确认外部操作结果。",
            )
        if not isinstance(result, EffectQueryResult):
            raise TypeError("effect adapter 必须返回 EffectQueryResult")
        return result

    def query(self, action: ToolAction) -> EffectQueryResult | None:
        adapter = self._resolve(action)
        return None if adapter is None else self._safe_call(adapter, "query", action)

    def revoke(self, action: ToolAction) -> EffectQueryResult | None:
        adapter = self._resolve(action)
        return None if adapter is None else self._safe_call(adapter, "revoke", action)

    def describe(self) -> list[str]:
        with self._lock:
            return sorted(self._adapters)
