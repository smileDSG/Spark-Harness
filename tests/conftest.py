"""测试隔离：连接器注册写的是进程级全局，必须逐测试还原。

`main.py` 的 startup 事件会调 `connector_manager.load_all()`，凡是用
`TestClient(app)` 的用例都会触发它，把真实连接器（本机 `ENABLED_CONNECTORS=shell`）
的工具 `mcp__shell__run` 注册进 `tools.REGISTRY` / `CONNECTOR_METADATA` / `_LOADED`。
startup 没有对应的 teardown，这些登记就泄漏到后续用例，让"工具数==9""未加载应为空"
这类断言随机挂——单跑全过、全量顺序跑才挂。autouse 前后快照/还原这三个全局，
把连接器登记限制在各自用例内。用 clear+update 原地还原，保持字典对象身份不变
（各处都以 `tools.REGISTRY[...]` 访问，不能重新绑定新字典）。
"""

import pytest

import connector_manager
import tools


@pytest.fixture(autouse=True)
def _isolate_connector_registry():
    registry_before = dict(tools.REGISTRY)
    metadata_before = dict(connector_manager.CONNECTOR_METADATA)
    loaded_before = dict(connector_manager._LOADED)

    yield

    tools.REGISTRY.clear()
    tools.REGISTRY.update(registry_before)
    connector_manager.CONNECTOR_METADATA.clear()
    connector_manager.CONNECTOR_METADATA.update(metadata_before)
    connector_manager._LOADED.clear()
    connector_manager._LOADED.update(loaded_before)
