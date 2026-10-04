"""Connector Manager 的定向单测（Phase 92 补账：此前只有 API 烟测）。

覆盖：显式启用/禁用、mcp__ 前缀登记、Capability 缺省元数据、调用结果归一、
坏连接器跳过不拖垮启动、工具名冲突拒绝、bundled_tool_names 的免加载查询。
全部用临时目录 + 写 connector.py 文件，不碰真实 connectors/ 目录。

跑法：python -m pytest -q test_connector_manager.py
"""

import shutil
from pathlib import Path
from uuid import uuid4

import pytest

import config
import connector_manager
import tools

TEST_ROOT = Path(__file__).parent / "_tmp_connector_test"

GOOD_CONNECTOR = '''
from connector_source import ConnectorSource
from schemas.tool import ToolResult, ToolSpec


class EchoConnector(ConnectorSource):
    id = "echo"

    def list_tools(self):
        return [ToolSpec(
            name="ping",
            description="回显输入",
            parameters={"text": {"type": "string", "description": "原文"}},
            required=["text"],
        )]

    def tool_metadata(self, name):
        return {"kind": "external", "risk": "low", "approval": "auto"}

    def call_tool(self, name, args):
        if not args.get("text"):
            return ToolResult(ok=False, error="缺少 text")
        return ToolResult(ok=True, content=f"echo:{args['text']}")


def build(cfg):
    return EchoConnector()
'''

NO_BUILD_CONNECTOR = '''
def not_build():
    return None
'''

BROKEN_CONNECTOR = '''
raise RuntimeError("导入即炸")
'''


def _write_connector(root: Path, cid: str, code: str):
    d = root / cid
    d.mkdir(parents=True)
    (d / "connector.py").write_text(code, encoding="utf-8")


@pytest.fixture()
def connector_env(monkeypatch):
    # 每个测试用唯一子目录：Windows 上 rmtree 可能因文件锁静默失败，
    # 复用同名目录会让上一轮的 connector.py 残留并污染下一轮。
    root = TEST_ROOT / uuid4().hex / "connectors"
    root.mkdir(parents=True)
    monkeypatch.setattr(connector_manager, "CONNECTORS_DIR", root)
    monkeypatch.setattr(config, "ENABLED_CONNECTORS", "echo")
    registry_before = {n: tools.REGISTRY[n] for n in tools.REGISTRY if n.startswith("mcp__")}
    yield root
    for name in list(tools.REGISTRY):
        if name.startswith("mcp__") and name not in registry_before:
            tools.REGISTRY.pop(name, None)
            connector_manager.CONNECTOR_METADATA.pop(name, None)
    connector_manager._LOADED.clear()
    shutil.rmtree(TEST_ROOT, ignore_errors=True)


def _registered_names():
    return {n for n in tools.REGISTRY if n.startswith("mcp__")}


# ---------------- 发现与启用 ----------------

def test_empty_enabled_loads_nothing(connector_env, monkeypatch):
    monkeypatch.setattr(config, "ENABLED_CONNECTORS", "")
    assert connector_manager._enabled_dirs() == []
    assert connector_manager.load_all() == {}


def test_disabled_connector_not_loaded(connector_env):
    _write_connector(connector_env, "echo", GOOD_CONNECTOR)
    _write_connector(connector_env, "disabled", GOOD_CONNECTOR.replace('id = "echo"', 'id = "disabled"'))
    result = connector_manager.load_all()
    assert set(result) == {"echo"}
    assert "mcp__disabled__ping" not in _registered_names()


# ---------------- 登记、元数据与调用 ----------------

def test_load_all_registers_prefixed_tools_with_defaults(connector_env):
    root = connector_env
    _write_connector(root, "echo", GOOD_CONNECTOR)
    result = connector_manager.load_all()
    assert result == {"echo": ["mcp__echo__ping"]}
    entry = tools.REGISTRY["mcp__echo__ping"]
    assert entry["spec"]["name"] == "mcp__echo__ping"
    assert entry["connector_id"] == "echo"
    meta = connector_manager.CONNECTOR_METADATA["mcp__echo__ping"]
    assert meta["kind"] == "external" and meta["risk"] == "low" and meta["approval"] == "auto"
    assert meta["timeout_seconds"] == 30 and meta["idempotent"] is False


def test_registered_tool_callable_ok_and_failure(connector_env):
    root = connector_env
    _write_connector(root, "echo", GOOD_CONNECTOR)
    connector_manager.load_all()
    ok = tools.REGISTRY["mcp__echo__ping"]["func"](text="hi")
    assert ok == "echo:hi"
    bad = tools.REGISTRY["mcp__echo__ping"]["func"](text="")
    assert "[工具执行失败]" in bad and "缺少 text" in bad


def test_list_connectors_shape(connector_env):
    root = connector_env
    _write_connector(root, "echo", GOOD_CONNECTOR)
    connector_manager.load_all()
    assert connector_manager.list_connectors() == [{"id": "echo", "tools": ["ping"]}]
    assert connector_manager.loaded_ids() == ["echo"]


# ---------------- 坏连接器隔离 ----------------

def test_broken_connectors_skipped_others_still_load(connector_env, monkeypatch):
    monkeypatch.setattr(config, "ENABLED_CONNECTORS", "echo,nobuild,boom")
    root = connector_env
    _write_connector(root, "echo", GOOD_CONNECTOR)
    _write_connector(root, "nobuild", NO_BUILD_CONNECTOR)
    _write_connector(root, "boom", BROKEN_CONNECTOR)
    (root / "nofile").mkdir()
    result = connector_manager.load_all()
    assert set(result) == {"echo"}


def test_tool_name_conflict_rejected(connector_env):
    root = connector_env
    _write_connector(root, "echo", GOOD_CONNECTOR)
    tools.REGISTRY["mcp__echo__ping"] = {"spec": {"name": "mcp__echo__ping"}, "func": lambda **k: "x"}
    result = connector_manager.load_all()
    assert "echo" not in result  # 冲突的连接器整包跳过，不覆盖内置/既有工具
    assert tools.REGISTRY["mcp__echo__ping"]["func"](text="x") == "x"
    del tools.REGISTRY["mcp__echo__ping"]


# ---------------- 免加载查询 ----------------

def test_bundled_tool_names_without_loading(connector_env, monkeypatch):
    monkeypatch.setattr(config, "ENABLED_CONNECTORS", "echo,boom")
    root = connector_env
    assert _registered_names() == set()  # 未加载
    _write_connector(root, "echo", GOOD_CONNECTOR)
    _write_connector(root, "boom", BROKEN_CONNECTOR)
    names = connector_manager.bundled_tool_names()
    assert names == {"mcp__echo__ping", "mcp__boom__pending"}  # 坏包兜底为 pending，不误杀技能包


def test_bundled_names_are_cleaned_after_real_load(connector_env, monkeypatch):
    monkeypatch.setattr(config, "ENABLED_CONNECTORS", "echo,boom")
    root = connector_env
    _write_connector(root, "echo", GOOD_CONNECTOR)
    _write_connector(root, "boom", BROKEN_CONNECTOR)
    assert "mcp__boom__pending" in connector_manager.bundled_tool_names()
    assert connector_manager.load_all().get("echo")
    assert "mcp__boom__pending" not in _registered_names()
