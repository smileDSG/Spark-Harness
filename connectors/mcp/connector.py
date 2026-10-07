"""MCP stdio 客户端连接器 —— 把任意外部 MCP server 的工具登记进能力登记表。

对照 2026-10-06 harness 调研：六家 harness 全部支持 MCP。本连接器实现最低公共
协议面（stdio + JSON-RPC 2.0，零第三方依赖）：

    spawn 子进程 → initialize 握手 → notifications/initialized
    → tools/list（登记为 mcp__<目录名>__<工具名>）→ tools/call

启用方式（与其他连接器一致，显式启用才加载）：
    1. 建目录 CONNECTORS_ROOT/mcp-xxx/，把本文件复制为 connector.py；
    2. 同目录放 .env：
         MCP_COMMAND=uvx            # 要启动的 MCP server 命令
         MCP_ARGS=--foo,--bar bar   # 参数，逗号分隔（会做逗号拆分）
         MCP_TIMEOUT=30             # 单次请求超时秒数（可选，默认 30）
    3. .env 的 ENABLED_CONNECTORS 里加上 mcp-xxx。

诚实边界：
  * 只实现 stdio 传输 + tools 能力；不实现 resources/prompts/sampling。
  * 每个 connector 目录对应一个 MCP server 进程；进程随 API 存活，
    崩溃后下次调用自动重启一次。
  * 工具能力元数据用缺省（execute / high / ask），未知默认 deny 的安全策略不变。
"""

from __future__ import annotations

import json
import os
import subprocess
import time
import threading
import queue as _queue
from pathlib import Path
from typing import Any

from connector_source import ConnectorError, ConnectorSource
from schemas.tool import ToolResult, ToolSpec

PROTOCOL_VERSION = "2025-06-18"
_CLIENT_INFO = {"name": "spark-assistant", "version": "1.0"}


def _load_local_env() -> dict[str, str]:
    """读同目录 .env（MCP_COMMAND / MCP_ARGS / MCP_TIMEOUT）；环境变量优先。"""
    values: dict[str, str] = {}
    env_path = Path(__file__).with_name(".env")
    if env_path.is_file():
        for raw in env_path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            values[key.strip()] = value.strip()
    merged = dict(values)
    merged.update({k: v for k, v in os.environ.items() if k.startswith("MCP_")})
    return merged


class McpStdioConnector(ConnectorSource):
    """一个 connector 目录 = 一个 MCP server 子进程。

    id 留空：connector_manager 会用目录名补上（目录名即 MCP server 的登记名）。
    请求/响应跨线程串行化（锁），响应靠 id 匹配，通知（无 id）丢弃。
    """

    id = ""  # 由 connector_manager 用目录名补齐

    def __init__(self, command: str = "", args: list[str] | None = None,
                 timeout: float = 30.0):
        cfg = _load_local_env()
        self.command = command or cfg.get("MCP_COMMAND", "")
        self.args = args if args is not None else [
            part for part in (cfg.get("MCP_ARGS", "") or "").split(",") if part.strip()
        ]
        self.timeout = float(cfg.get("MCP_TIMEOUT", "") or timeout)
        self._proc: subprocess.Popen | None = None
        self._lock = threading.Lock()
        self._reader: _queue.Queue | None = None
        self._req_id = 0
        self._tools: list[dict[str, Any]] | None = None

    # ---------- 进程与协议 ----------

    def _start(self) -> None:
        if not self.command:
            raise ConnectorError("MCP_COMMAND 未配置（写在连接器目录的 .env 里）")
        self._proc = subprocess.Popen(
            [self.command, *self.args],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
        self._reader = _queue.Queue()
        threading.Thread(target=self._read_loop, daemon=True).start()

    def _read_loop(self) -> None:
        proc = self._proc
        assert proc and proc.stdout
        for line in proc.stdout:
            line = line.strip()
            if not line:
                continue
            try:
                self._reader.put(json.loads(line.decode("utf-8")))
            except Exception:
                continue  # 非 JSON 行（server 日志混入 stdout）直接丢弃
        self._reader.put(None)  # 进程退出标记

    def _send(self, payload: dict[str, Any]) -> None:
        assert self._proc and self._proc.stdin
        data = json.dumps(payload, ensure_ascii=False) + "\n"
        self._proc.stdin.write(data.encode("utf-8"))
        self._proc.stdin.flush()

    def _recv_response(self, req_id: int) -> dict[str, Any]:
        deadline = time.monotonic() + self.timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise ConnectorError(f"MCP 响应超时（>{self.timeout}s）")
            try:
                msg = self._reader.get(timeout=min(remaining, self.timeout))
            except _queue.Empty:
                raise ConnectorError(f"MCP 响应超时（>{self.timeout}s）")
            if msg is None:
                raise ConnectorError("MCP server 进程已退出")
            if msg.get("id") != req_id:
                continue  # 通知/无关响应丢弃
            if "error" in msg:
                err = msg["error"]
                raise ConnectorError(f"MCP 错误 {err.get('code')}: {err.get('message')}")
            return msg.get("result") or {}

    def _request(self, method: str, params: dict[str, Any] | None = None,
                 *, notify: bool = False) -> dict[str, Any]:
        if notify:
            self._send({"jsonrpc": "2.0", "method": method, "params": params or {}})
            return {}
        self._req_id += 1
        req_id = self._req_id
        self._send({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params or {}})
        return self._recv_response(req_id)

    def _ensure_started(self) -> None:
        if self._proc is not None and self._proc.poll() is None:
            return
        self._start()
        result = self._request("initialize", {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {},
            "clientInfo": _CLIENT_INFO,
        })
        negotiated = str((result or {}).get("protocolVersion") or "")
        if negotiated and negotiated != PROTOCOL_VERSION:
            # 版本不一致不拒绝：MCP 规定按对方声明继续，字段级不兼容交给具体调用报错
            pass
        self._request("notifications/initialized", notify=True)

    # ---------- ConnectorSource 契约 ----------

    def health_check(self) -> bool:
        try:
            with self._lock:
                self._ensure_started()
                self._request("ping")
            return True
        except Exception:
            return False

    def list_tools(self) -> list[ToolSpec]:
        with self._lock:
            self._ensure_started()
            result = self._request("tools/list")
        specs: list[ToolSpec] = []
        for tool in (result or {}).get("tools", []):
            schema = tool.get("inputSchema") or {}
            properties = schema.get("properties") or {}
            specs.append(ToolSpec(
                name=str(tool.get("name") or ""),
                description=str(tool.get("description") or ""),
                parameters=properties,
                required=list(schema.get("required") or []),
            ))
        self._tools = [t for t in (result or {}).get("tools", [])]
        return [s for s in specs if s.name]

    def call_tool(self, name: str, args: dict[str, Any]) -> ToolResult:
        with self._lock:
            try:
                self._ensure_started()
                result = self._request("tools/call", {"name": name, "arguments": args or {}})
            except ConnectorError as err:
                return ToolResult(ok=False, error=str(err))
        text_parts = []
        for block in (result or {}).get("content", []) or []:
            if isinstance(block, dict) and block.get("type") == "text":
                text_parts.append(str(block.get("text") or ""))
        text = "\n".join(part for part in text_parts if part)
        if (result or {}).get("isError"):
            return ToolResult(ok=False, error=text or "MCP 工具报告失败")
        return ToolResult(ok=True, content=text)


def build(cfg: dict) -> ConnectorSource:
    return McpStdioConnector()
