"""M07 · Connector Source —— 外部能力源的统一协议。

连接器把第三方服务（终端 / 数据库 / MCP / API）的工具登记进 tools.REGISTRY，
让 Agent 像调用内置工具一样调用它们。连接器是「显式启用」的外部来源：
只有 CONNECTORS_ROOT 下、且被 ENABLED_CONNECTORS 点名的连接器才会加载。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from schemas.tool import ToolResult, ToolSpec


class ConnectorError(Exception):
    """连接器加载/调用时的可读错误，文案直接给用户看。"""


class ConnectorSource(ABC):
    """一个外部能力源。子类实现 list_tools / call_tool，可选 tool_metadata / health_check。"""

    id: str = ""

    @abstractmethod
    def list_tools(self) -> list[ToolSpec]:
        """返回这个连接器提供的工具说明书列表。"""

    @abstractmethod
    def call_tool(self, name: str, args: dict[str, Any]) -> ToolResult:
        """执行某个工具，返回结构化结果（ok / content / error）。"""

    def tool_metadata(self, name: str) -> dict[str, Any] | None:
        """可选：返回某个工具的 Capability 覆盖（kind/risk/approval/timeout_seconds/...）。"""
        return None

    def health_check(self) -> bool:
        """可选：启动探活，默认 True。"""
        return True
