# 连接器（Connector）开发与使用文档

> spark-assistant · 组件⑧ · 与 Codex / Claude / Trae / WorkBuddy 对齐的「共有」扩展层
> 状态：已实现并烟测通过（2026-10-02）

---

## 1. 这是什么

spark-assistant 的能力来自**一张统一的能力登记表（Capability Registry）**。「专家 / 技能 / 连接器」是这张表的三个面，不是三套独立插件：

- **技能（Skill）**：能力模块（一段提示词 + 工具子集），可安装/卸载。
- **连接器（Connector）**：**外部能力源**——把第三方服务（终端 / 数据库 / MCP / API）的工具登记进同一张表。
- **专家（Expert）**：角色外壳（人设 + 启用的技能 + 模型 + 预算），**已实现（Phase 1，见 [`docs/experts.md`](./experts.md)）**。

连接器让 Agent 像调用内置工具一样调用外部能力。Codex / Claude / Trae / WorkBuddy 都以类似机制（MCP / 工具插件 / 命令）接入外部能力——这是它们的**共有**地基。

```
[连接器 Connector] ──登记工具──► 能力登记表 ──► 执行循环 agent_loop
                                    ▲
[技能 Skill] ─────────────────────┘（同样汇入登记表）
```

---

## 2. 启用

连接器是**显式启用**的外部来源：只有 `CONNECTORS_ROOT/<id>/connector.py` 且 `<id>` 在 `ENABLED_CONNECTORS` 里的才会加载。空 `ENABLED_CONNECTORS` = 不加载任何连接器（安全默认）。

`.env` 配置：

```ini
# 组件⑧ 连接器
CONNECTORS_ROOT=connectors          # 连接器目录（相对项目根）
ENABLED_CONNECTORS=shell            # 逗号分隔；只加载写在这里的 id
SHELL_WORK_DIR=                     # shell 连接器默认工作根（留空=项目根）
```

启动日志会打印加载情况：

```
[connectors] 已加载 shell：mcp__shell__run
```

---

## 3. 内置 shell 连接器（参照实现）

这是四个编码工具共有、而 spark-assistant 原先没有的能力：**本地终端执行**。

| 项 | 值 |
|---|---|
| 工具全名 | `mcp__shell__run` |
| 参数 | `command`（必填）、`cwd`（选填，相对项目根）、`timeout`（选填，默认 30s） |
| 能力元数据 | `kind=execute` / `risk=high` / `approval=ask` / `timeout=30s` / `idempotent=false` |
| 安全边界 | cwd 只能在项目目录内（越界拒绝）；受 `timeout` 与 `tool_runtime` 双重超时约束 |

调用示例（自然语言）：「在项目里跑一下 `pytest -q`」。Agent 在通用技能（general）下能看到 `mcp__shell__run` 并调用。

> 审批语义：`legacy` 策略下 `ask` 会被宿主自动放行；`strict` 策略下会先问你再执行。嫌每次确认烦就保持 `legacy`，要更稳就切 `strict`。

---

## 4. 自己写一个连接器

目录结构（`<id>` 即连接器名，会出现在工具前缀里）：

```
connectors/
  myapi/
    connector.py        # 必须含 build(cfg) -> ConnectorSource
```

`connector.py` 模板：

```python
from connector_source import ConnectorSource
from schemas.tool import ToolResult, ToolSpec


class MyApiConnector(ConnectorSource):
    id = "myapi"

    def list_tools(self) -> list[ToolSpec]:
        return [
            ToolSpec(
                name="search",
                description="调用 myapi 搜索某关键词，返回命中。",
                parameters={
                    "query": {"type": "string", "description": "搜索词（必填）},
                },
                required=["query"],
            ),
        ]

    def tool_metadata(self, name: str) -> dict:
        # 覆盖能力元数据；不写则用缺省 execute/high/ask
        return {"kind": "external", "risk": "low", "approval": "auto"}

    def call_tool(self, name: str, args: dict) -> ToolResult:
        if name != "search":
            return ToolResult(ok=False, error=f"未知工具：{name}")
        q = args.get("query")
        if not q:
            return ToolResult(ok=False, error="缺少 query")
        # TODO: 真正调用外部服务
        return ToolResult(ok=True, content=f"命中：{q}")


def build(cfg: dict) -> ConnectorSource:
    return MyApiConnector()
```

契约要点：

| 方法 | 必须 | 说明 |
|---|---|---|
| `list_tools()` | ✅ | 返回 `ToolSpec` 列表（name/description/parameters/required） |
| `call_tool(name, args)` | ✅ | 执行并返回 `ToolResult(ok, content, error)`；**永远返回结构，别抛异常** |
| `tool_metadata(name)` | 否 | 返回该工具的 Capability 覆盖（kind/risk/approval/timeout/...） |
| `health_check()` | 否 | 启动探活，默认 `True` |

加载规则：

- 工具在表里登记为 `mcp__<id>__<tool>`，不会和内置工具撞名。
- 单个连接器加载失败只打印跳过，不拖垮启动。
- 凭证放 `connectors/<id>/.env`（不进主 `.env`），由 `build(cfg)` 读取。

---

## 5. 能力元数据与审批

连接器工具的元数据经 `capability_registry` 读取：

- `capability_registry._metadata` 优先读 `connector_manager.CONNECTOR_METADATA`；
- 没显式声明的连接器工具，兜底为 `external / high / deny`（**默认拒绝**）。

`approval` 三档：

| 值 | 含义 |
|---|---|
| `auto` | 直接执行（legacy 策略下 ask 也会降级成 auto） |
| `ask` | strict 策略下先问用户；legacy 下放行 |
| `deny` | 永不执行 |

---

## 6. 与四个工具的共有能力对齐

| 能力 | Codex | Claude Code | Trae | WorkBuddy | spark-assistant |
|---|---|---|---|---|---|
| 文件读写/搜索 | ✅ | ✅ | ✅ | ✅ | ✅ 内置 |
| 终端执行 | ✅ | ✅ | ✅ | ✅ | ✅ shell 连接器 |
| 技能/命令系统 | ✅ 任务 | ✅ skills | ✅ 规则 | ✅ 技能 | ✅ 内置 skill |
| 外部连接器/MCP | ✅ 工具 | ✅ MCP | ✅ MCP | ✅ 连接器 | ✅ 本组件 |
| 角色/专家 | — | — | — | ✅ 专家 | ✅ 专家层 Phase 1（见 [`experts.md`](./experts.md)） |

---

## 7. 接口

`GET /connectors`（需登录）返回已加载连接器及其工具：

```json
{ "connectors": [{"id": "shell", "tools": ["run"]}], "enabled": "shell" }
```

---

## 8. 前端（桌面端 + 移动端）

连接器视图在**桌面和手机两个端共用同一个组件**，与技能市场的双端做法一致：

- 共享组件 `web/src/components/ConnectorMarket.tsx`：只读展示已加载连接器及其工具（id、`mcp__<id>__*` 工具 chip、`.env` 启用名单）。
- 桌面端：左侧栏「连接器」按钮（与「技能市场」「记忆审核」互斥切换），点开后主区替换成 `ConnectorMarket`。入口在 `Workspace.tsx` + `Sidebar.tsx`，数据走 `api.ts` 的 `fetchConnectors()`。
- 移动端：路由 `#/mobile/connectors` → `web/src/components/MobileConnectors.tsx`（外壳沿用 `#/mobile` 顶部返回条，内部套 `ConnectorMarket`）。

> 连接器是**服务端按配置启用**的，前端不做安装/卸载（那是服务器本地文件操作），所以这一屏是只读的。要新增连接器，照第 4 节在服务器上放 `connector.py` + 改 `.env` 即可，前端会自动出现。

---

## 9. 安全边界总结

- 连接器**默认不加载**，必须写进 `ENABLED_CONNECTORS`。
- 未知连接器工具**默认 deny**，显式放行才动。
- 工具名加 `mcp__` 前缀，隔离命名空间。
- shell 连接器 cwd 锁在项目目录内，超时兜底。
- 连接器包内可执行内容由 `build()` 自行负责；宿主只调用 `list_tools` / `call_tool`，不主动加载未知代码。

---

## 附：MCP stdio 客户端连接器（Phase 103，参考实现）

`connectors/mcp/connector.py` 是一个**通用 MCP 客户端**：把任意外部 MCP server
（stdio 传输）的工具登记进能力登记表，协议面为最低公共实现——

```
spawn 子进程 → initialize 握手 → notifications/initialized
→ tools/list（登记为 mcp__<目录名>__<工具名>）→ tools/call
```

零第三方依赖（json + subprocess + 线程），响应按 id 匹配、通知丢弃、单请求超时可配。

启用方式：

1. 复制 `connectors/mcp/connector.py` 到新目录，如 `connectors/mcp-filesystem/`；
2. 同目录放 `.env`：
   ```ini
   MCP_COMMAND=uvx          # MCP server 启动命令
   MCP_ARGS=mcp-server-fetch,--verbose   # 逗号分隔的参数
   MCP_TIMEOUT=30           # 单次请求超时秒（可选）
   ```
3. 主 `.env` 的 `ENABLED_CONNECTORS` 加上 `mcp-filesystem`。

行为要点：server 进程随 API 存活，崩溃后下次调用自动重启一次；`isError=true` 的
调用归为失败（不伪装成功）；工具元数据用缺省 execute/high/ask，未知默认 deny 不变。
测试见 `test_mcp_connector.py`（内置一个真子进程假 server 走完整协议）。
