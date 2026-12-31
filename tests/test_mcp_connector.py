"""MCP stdio 客户端连接器的协议测试（Phase 103）。

用一个**真实子进程**假 MCP server（走 stdin/stdout JSON-RPC 2.0）验证：
initialize 握手 → tools/list 登记 → tools/call 成功/失败/异常路径。
不依赖任何第三方 MCP 库，也不需要网络。

跑法：python -m pytest -q test_mcp_connector.py
"""

import json
import shutil
import sys
import tempfile
import time
from pathlib import Path

import pytest

import connector_manager

TEST_ROOT = Path(__file__).parent / "_tmp_mcp_test"

# 假 MCP server：说最低限度的 JSON-RPC 2.0（initialize / tools/list / tools/call / ping）
FAKE_SERVER = r'''
import json
import sys

TOOLS = [
    {"name": "echo", "description": "回显输入",
     "inputSchema": {"type": "object",
                     "properties": {"text": {"type": "string", "description": "原文"}},
                     "required": ["text"]}},
    {"name": "boom", "description": "总是报告失败",
     "inputSchema": {"type": "object", "properties": {}}},
]

def send(payload):
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stdout.flush()

for raw in sys.stdin:
    raw = raw.strip()
    if not raw:
        continue
    try:
        msg = json.loads(raw)
    except Exception:
        continue
    method = msg.get("method", "")
    req_id = msg.get("id")
    if method == "initialize":
        send({"jsonrpc": "2.0", "id": req_id,
              "result": {"protocolVersion": "2025-06-18",
                         "capabilities": {"tools": {}},
                         "serverInfo": {"name": "fake", "version": "1.0"}}})
    elif method == "notifications/initialized":
        pass
    elif method == "ping":
        send({"jsonrpc": "2.0", "id": req_id, "result": {}})
    elif method == "tools/list":
        send({"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS}})
    elif method == "tools/call":
        name = (msg.get("params") or {}).get("name", "")
        args = (msg.get("params") or {}).get("arguments") or {}
        if name == "echo":
            send({"jsonrpc": "2.0", "id": req_id, "result": {
                "content": [{"type": "text", "text": "echo:" + str(args.get("text", ""))}],
                "isError": False}})
        elif name == "boom":
            send({"jsonrpc": "2.0", "id": req_id, "result": {
                "content": [{"type": "text", "text": "炸了:这是工具自己的错误"}],
                "isError": True}})
        else:
            send({"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": "未知工具"}})
'''


@pytest.fixture()
def connector(tmp_path_factory=None):
    shutil.rmtree(TEST_ROOT, ignore_errors=True)
    server_path = TEST_ROOT / "fake_server.py"
    server_path.parent.mkdir(parents=True)
    server_path.write_text(FAKE_SERVER, encoding="utf-8")
    # 通过环境变量把 client 指向假 server（connector 的 .env 同理）
    import os
    os.environ["MCP_COMMAND"] = sys.executable
    os.environ["MCP_ARGS"] = str(server_path)
    os.environ["MCP_TIMEOUT"] = "15"
    conn = connector_manager  # noqa: F841  （确保契约模块可用）
    from connectors.mcp.connector import McpStdioConnector
    connector_obj = McpStdioConnector()
    yield connector_obj
    if connector_obj._proc is not None and connector_obj._proc.poll() is None:
        connector_obj._proc.kill()
    shutil.rmtree(TEST_ROOT, ignore_errors=True)


def test_initialize_and_list_tools(connector):
    specs = connector.list_tools()  # list_tools 内部完成握手
    names = [s.name for s in specs]
    assert names == ["echo", "boom"]
    echo = specs[0]
    assert echo.description == "回显输入"
    assert echo.required == ["text"]
    assert "text" in echo.parameters


def test_health_check_ping(connector):
    assert connector.health_check() is True


def test_call_tool_success_and_tool_error(connector):
    ok = connector.call_tool("echo", {"text": "你好"})
    assert ok.ok is True and ok.content == "echo:你好"

    bad = connector.call_tool("boom", {})
    assert bad.ok is False
    assert "炸了" in (bad.error or "")  # isError=True → 归为失败，不伪装成功


def test_call_unknown_tool_returns_error(connector):
    result = connector.call_tool("no_such", {})
    assert result.ok is False


def test_process_restart_after_crash(connector):
    connector.list_tools()  # 起进程
    assert connector._proc is not None
    connector._proc.kill()  # 模拟 server 崩溃
    time.sleep(0.2)
    specs = connector.list_tools()  # 下次调用自动重启
    assert [s.name for s in specs] == ["echo", "boom"]


def test_manager_registration_flow(connector):
    """走 connector_manager 的真实登记路径：前缀、元数据、调用归一。"""
    import tools
    import os
    os.environ["MCP_COMMAND"] = sys.executable
    fake_dir = TEST_ROOT / "mcptest"
    fake_dir.mkdir(parents=True, exist_ok=True)
    (fake_dir / "connector.py").write_text(
        (Path(__file__).resolve().parent.parent / "connectors" / "mcp" / "connector.py").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    import config
    old_dir, old_enabled = connector_manager.CONNECTORS_DIR, config.ENABLED_CONNECTORS
    connector_manager.CONNECTORS_DIR = TEST_ROOT
    config.ENABLED_CONNECTORS = "mcptest"
    try:
        result = connector_manager.load_all()
        assert set(result) == {"mcptest"}
        assert "mcp__mcptest__echo" in tools.REGISTRY
        out = tools.REGISTRY["mcp__mcptest__echo"]["func"](text="注册后调用")
        assert out == "echo:注册后调用"
        for name in list(tools.REGISTRY):
            if name.startswith("mcp__mcptest__"):
                tools.REGISTRY.pop(name, None)
    finally:
        connector_manager.CONNECTORS_DIR = old_dir
        config.ENABLED_CONNECTORS = old_enabled
