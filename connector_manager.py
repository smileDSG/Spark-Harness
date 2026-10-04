"""M07 · Connector Manager —— 发现、加载、把连接器工具登记进 tools.REGISTRY。

设计边界（复用技能模块的「显式启用 + 不引依赖 + 坏包跳过」策略）：
  * 连接器只在 CONNECTORS_ROOT/<id>/connector.py 里，且 <id> 在 ENABLED_CONNECTORS 才加载；
  * 加载失败的单个连接器不拖垮启动，打印跳过；
  * 连接器工具名统一加前缀 mcp__<id>__<tool>，避免和内置工具撞名；
  * 每个连接器工具带 Capability 元数据（缺省 execute / high / ask），未知默认 deny。
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any

import config
import tools
from connector_source import ConnectorError, ConnectorSource

CONNECTORS_DIR = (Path(__file__).parent / config.CONNECTORS_ROOT).resolve()

# 运行时登记表：工具全名 -> 连接器实例
_LOADED: dict[str, ConnectorSource] = {}
# 工具全名 -> Capability 元数据（供 capability_registry 查询）
CONNECTOR_METADATA: dict[str, dict[str, Any]] = {}

_PREFIX = "mcp__"


def _load_connector_module(connector_dir: Path):
    module_path = connector_dir / "connector.py"
    if not module_path.is_file():
        raise ConnectorError(f"连接器目录缺少 connector.py：{connector_dir.name}")
    spec = importlib.util.spec_from_file_location(
        f"_connector_{connector_dir.name}", module_path
    )
    if spec is None or spec.loader is None:
        raise ConnectorError(f"无法加载连接器模块：{connector_dir.name}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    if not hasattr(module, "build"):
        raise ConnectorError(f"连接器 {connector_dir.name} 的 connector.py 缺少 build()")
    return module


def _register(connector: ConnectorSource) -> list[str]:
    """把一个连接器提供的工具登记进 tools.REGISTRY，返回注册的工具全名。"""
    registered: list[str] = []
    for spec in connector.list_tools():
        full_name = f"{_PREFIX}{connector.id}__{spec.name}"
        if full_name in tools.REGISTRY:
            raise ConnectorError(f"工具名冲突：{full_name} 已存在")
        meta = dict(connector.tool_metadata(spec.name) or {})
        meta.setdefault("kind", "execute")
        meta.setdefault("risk", "high")
        meta.setdefault("approval", "ask")
        meta.setdefault("timeout_seconds", 30)
        meta.setdefault("max_output_tokens", 2000)
        meta.setdefault("idempotent", False)

        def _make_func(c: ConnectorSource, tool_name: str):
            def _func(**kwargs: Any) -> str:
                res = c.call_tool(tool_name, kwargs)
                if res.ok:
                    return res.content
                return f"[工具执行失败] {res.error or res.content}"

            return _func

        tools.REGISTRY[full_name] = {
            "spec": {
                "name": full_name,
                "description": spec.description,
                "parameters": spec.parameters,
                "required": spec.required,
            },
            "func": _make_func(connector, spec.name),
            "connector_id": connector.id,
        }
        CONNECTOR_METADATA[full_name] = meta
        registered.append(full_name)
    return registered


def _enabled_dirs() -> list[Path]:
    """列出已启用连接器的目录（按名字排序）。加载与"能力清单"查询共用这一份发现逻辑。"""
    enabled = {c.strip() for c in config.ENABLED_CONNECTORS.split(",") if c.strip()}
    if not enabled or not CONNECTORS_DIR.is_dir():
        return []
    return [
        entry
        for entry in sorted(CONNECTORS_DIR.iterdir())
        if entry.is_dir()
        and not entry.name.startswith(".")
        and entry.name in enabled
    ]


def bundled_tool_names() -> set[str]:
    """已启用连接器会提供的工具全名（mcp__<id>__<tool>），**不实际加载**。

    为什么需要它：连接器是在 main.py 的 startup 事件里注册的，晚于 tools 模块导入。
    技能包安装时用 tools.known_tool_names() 校验 allowed_tools，那时 REGISTRY 里
    还没有 mcp__* —— 于是「这个技能需要终端」会被误判成"宿主不存在的工具"而装不上。
    这里直接问连接器"你打算提供哪些工具"，绕开注册时序。

    用 build({}) 拿一个临时实例（不写 REGISTRY、不改全局状态），
    拿不到就退化成"按目录名猜一个前缀"，宁可多报也不误杀合法技能。
    """
    names: set[str] = set()
    for entry in _enabled_dirs():
        guessed = False
        try:
            module = _load_connector_module(entry)
            connector = module.build({})
            cid = connector.id or entry.name
            for spec in connector.list_tools():
                names.add(f"{_PREFIX}{cid}__{spec.name}")
            guessed = True
        except Exception as err:  # noqa: BLE001
            print(f"[connectors] 列工具时跳过 {entry.name}：{err}")
        if not guessed:
            # 兜底：至少把这个连接器标成"有一个待定工具"，避免整包被拒
            names.add(f"{_PREFIX}{entry.name}__pending")
    return names


def load_all() -> dict[str, list[str]]:
    """启动时发现并加载所有已启用的连接器；返回 {connector_id: [工具全名]}。"""
    _LOADED.clear()
    CONNECTOR_METADATA.clear()
    result: dict[str, list[str]] = {}
    for entry in _enabled_dirs():
        try:
            module = _load_connector_module(entry)
            connector = module.build({})
            connector.id = connector.id or entry.name
            connector.health_check()
            names = _register(connector)
            _LOADED[connector.id] = connector
            result[connector.id] = names
            print(f"[connectors] 已加载 {connector.id}：{', '.join(names)}")
        except (ConnectorError, OSError, Exception) as err:  # noqa: BLE001
            print(f"[connectors] 跳过连接器 {entry.name}：{err}")
            continue
    return result


def list_connectors() -> list[dict]:
    """给 /connectors 接口用：列出已加载连接器及其工具。"""
    out: list[dict] = []
    for cid, connector in _LOADED.items():
        tools_local = [
            name.split(f"{_PREFIX}{cid}__", 1)[-1]
            for name, item in tools.REGISTRY.items()
            if item.get("connector_id") == cid
        ]
        out.append({"id": cid, "tools": tools_local})
    return out


def loaded_ids() -> list[str]:
    return list(_LOADED.keys())
