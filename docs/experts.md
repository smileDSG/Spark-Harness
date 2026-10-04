# 专家层（Expert）开发与使用文档

> spark-assistant · 扩展层（与 Codex / Claude / Trae / WorkBuddy 对齐的「共有」能力登记表第三个面）
> 状态：Phase 1（人设可配置 + 技能收窄）已落地；Phase 1.5 已接上模型档位 / token 预算 / 连接器收窄，全部烟测通过（2026-10-02）

---

## 1. 这是什么

spark-assistant 的能力来自**一张统一的能力登记表（Capability Registry）**。「专家 / 技能 / 连接器」是这张表的三个面，不是三套独立插件：

- **技能（Skill）**：能力模块（一段提示词 + 工具子集），可安装/卸载。见 `docs/skills-market.md`。
- **连接器（Connector）**：外部能力源（终端 / 数据库 / MCP / API），把第三方工具登记进同一张表。见 `docs/connectors.md`。
- **专家（Expert）**：角色外壳 = 人设（`system_prompt`）+ 启用的技能集 + 模型档位 + 轮次预算。**Phase 1 实现的是最小可用版**：把原先写死在 `agent_loop.py` 里的单一「笔记管家」人设抽成可配置、可扩展的专家清单，并让前端可以逐条选择。

一句话：专家不生产工具，它**消费并配置**技能和连接器——只收窄、不新增。

```
[技能 Skill] ──┐
              ├──► 能力登记表 ──► 执行循环 agent_loop
[连接器 Connector] ─┘      ▲
                         │ 专家读取并收窄
                    [专家 Expert]
```

---

## 2. 设计边界（为什么这样切）

专家的定义受一条硬规则约束：**专家不能引入任何技能/连接器并集之外的工具，只能收窄**。

- 专家里 `skills: [a, b]`，则这一轮 Agent 能用的工具 = a 与 b 各自 `allowed_tools` 的**并集**。
- 如果某个被引用的技能本身返回 `None`（即「不收窄，给全部工具」），那么整个专家工具集也降级为 `None`——专家不能凭空把「全部工具」收窄成「部分」，它只能从「技能已经收窄过的」再收窄。
- 反过来，专家若 `skills:` 留空，则等价于原「笔记管家」：只靠自己的人设，不绑定任何技能（默认专家 `notes-butler` 就是这种）。
- 连接器走同一套收窄语义：`connectors:` 非空时，只暴露 `mcp__<id>__*` 中 `<id>` 命中列表的**连接**器工具；**留空 = 不收窄**（所有已启用连接器照旧可见，与技能语义一致）。内置工具不受连接器收窄影响，只可能被前面的技能过滤掉。

这条规则保证了：专家是「人设 + 安全收窄」，而不是一个新的权限来源，避免专家把能力悄悄放大。

> 专家可以**指定**不同的模型/端点（`model_name` / `model_url`）和收紧 token 预算（`budget_tokens`），但那是"档位"——它换的是用哪个模型、花多少预算，不会因此多拿到任何工具。

---

## 3. 目录与数据结构

每个专家是一个目录，里面放一份 `expert.md`（frontmatter + 正文人设）：

```
experts/
  notes-butler/
    expert.md        # 必须含 frontmatter（见下）+ 正文=人设 system_prompt
```

`expert.md` 的 frontmatter 字段：

| 字段 | 含义 | 备注 |
|---|---|---|
| `id` | 专家唯一 id（也是目录名） | 必填 |
| `name` | 展示名 | 必填 |
| `description` | 一句话简介（市场卡片 + 选择器 tooltip） | 必填 |
| `system_prompt` | 人设正文（覆盖全局默认人设） | 必填；正文也可直接写在 `---` 之后 |
| `skills` | 启用的技能 id 列表（收窄工具集） | 留空 = 只用人设 |
| `connectors` | 启用的连接器 id 列表 | 预留，当前 Phase 1 未强制收窄连接器 |
| `model_name` | 覆盖模型名（可选） | 缺省用全局 |
| `model_url` | 覆盖模型地址（可选） | 缺省用全局 |
| `max_turns` | 轮次预算（可选） | 缺省用全局 `MAX_ROUNDS` |
| `budget_tokens` | token 预算（可选） | 预留 |

frontmatter 解析复用了 `skill_store.py` 那套**最小解析器**（只认标量 + 字符串列表，不引 YAML 依赖）：列表既支持 `- ` 多行写法，也容忍行内 `[]` / 逗号串。`skills:` 留空即可，不要写 `skills: []`（行内 `[]` 会被当成字符串；解析器虽已做兜底，但建议留空更稳妥）。

---

## 4. 默认专家 notes-butler

`experts/notes-butler/expert.md` 就是原来写死在 `agent_loop.py` 里的「笔记管家」人设原文，原样搬进清单、`skills:` 留空。

- `config.DEFAULT_EXPERT` 默认 `notes-butler`：任何未显式指定专家的请求都回落到它。
- 后端 `_load_default_system_prompt()` 在导入时解析 `DEFAULT_EXPERT`，拿不到就退回字面「笔记管家」常量——**单测/老接口零改动**。

也就是说，Phase 1 上线后，默认行为和改造前**完全等价**，只是人设从「代码里的字符串」变成了「可被 `experts/` 目录覆盖的配置」。

---

## 5. 启用与配置

`.env`：

```ini
# 扩展层 · 专家
EXPERTS_ROOT=experts            # 专家目录（相对项目根）
DEFAULT_EXPERT=notes-butler     # 缺省专家 id；请求不带 expert 时用它
```

加载规则（与技能/连接器一致的最小 frontmatter 解析）：

- `expert_store._list_manifests()` 扫描 `EXPERTS_ROOT`，跳过解析失败或引用了不存在技能的专家（不拖垮启动）。
- 引用了未知技能 id 的专家会被过滤掉，并在启动日志提示。

---

## 6. 优先级：专家盖过技能

一条请求里 `expert` 和 `skill` **二选一生效**，规则：

- 前端选中某个专家 → 发送 `expert=<id>`，同时 `skill=null`。后端用专家的 `system_prompt` + 专家 `skills` 的并集作为工具/提示来源。
- 前端不选中专家（走「默认」chip 或根本不选）→ 发送 `skill=<id>`（或 null），`expert=null`，走原技能/全局逻辑。
- 专家内的 `skills` 并集决定工具可见性；技能选择器此时被专家「接管」，前端在专家选中时会把技能发成 null（见 `Workspace.tsx` / `MobileChat.tsx` 的 `send` 调用）。

> 为什么专家放在「输入框上方的选择条」而不是侧栏面板？因为专家是**每条消息可选**的人设（和技能一样是 per-query 选择），不像连接器是只读的基础设施清单。所以专家沿用了技能的「composer chip 条」交互，而不是连接器的侧栏面板。

---

## 7. 接口

`GET /experts`（需登录）返回可选专家清单 + 默认专家：

```json
{
  "experts": [
    {"id": "notes-butler", "name": "笔记管家", "description": "…", "skills": [], "model_name": null, "max_turns": null}
  ],
  "default": "notes-butler"
}
```

`POST /agent`、`POST /agent/jobs`、`POST /agent/stream` 的请求体增加可选字段 `expert`（字符串 id 或 `null`）。带了 `expert` 但查不到对应专家 → 返回 `400 没有这个专家：<id>`（与技能校验对称）。

---

## 8. 前端（桌面端 + 移动端）

专家视图与技能选择器同构，但**不**走连接器的侧栏面板：

- 桌面端：`web/src/components/Chat.tsx` 的 composer 里，在技能条**之上**多了一条「专家条」：一个「默认」chip（选中 = `null`）+ 每个专家一个 chip。数据走 `api.ts` 的 `fetchExperts()`，状态在 `Workspace.tsx`。
- 移动端：`web/src/components/MobileChat.tsx` 同样在技能行之上加了一行专家 chip；另有一个只读的「专家市场」页，路由 `#/mobile/experts` → `MobileExperts.tsx` 套 `ExpertMarket.tsx`（与 `MobileConnectors`/`ConnectorMarket` 同构，只展示不安装）。
- 共享组件 `web/src/components/ExpertMarket.tsx`：只读展示专家的人设 / 技能 chip / 预算，复用技能市场的 `.skill-*` 样式。

---

## 9. 与四个工具的共有能力对齐

| 能力 | Codex | Claude Code | Trae | WorkBuddy | spark-assistant |
|---|---|---|---|---|---|
| 角色/专家 | — | — | — | ✅ 专家 | ✅ 专家层（人设 + 技能收窄 + 模型档位 + token 预算 + 连接器收窄 + 默认回落） |

已接线的四处（Phase 1.5）：

| manifest 字段 | 生效位置 | 缺省行为 |
|---|---|---|
| `model_name` | 该轮全部 `model_client.chat` 调用（ReAct / 计划 / 反思 / 重规划 / 汇总 / 直接作答） | 回落 `config.MODEL_NAME` |
| `model_url` | 同上，覆盖的是模型端点（`_post` / `_post_stream` 的 base_url） | 回落 `config.MODEL_URL` |
| `max_turns` | `_execute` 的轮次预算（ReAct 用 `MAX_ROUNDS`、计划步用 `STEP_ROUNDS`） | 回落全局 |
| `budget_tokens` | `_run_impl` 构造 `Budget` 时的 `token_budget` | 回落 `config.MAX_TOKENS_BUDGET` |
| `connectors` | `tools.get_tool_specs(..., connectors=...)` 过滤 `mcp__` 工具 | 空 = 不收窄 |

> 设计上「专家不换模型就不生效」是刻意的：默认专家 `notes-butler` 所有档位字段都是空的，因此**改造前后默认行为完全一致**（烟测已验证 `model_override=(None, None)` → 展开成空 dict、`Budget()` 仍为 12000）。

---

## 10. 安全边界总结

- 专家**只能收窄**工具集，不能放大到技能/连接器并集之外。
- 模型档位只影响"用哪个模型/端点、花多少预算"，**不扩任何工具权限**；且只对显式选中该专家的那一条请求生效，不污染全局配置。
- 连接器收窄只作用于 `mcp__` 前缀的外部工具，内置工具不受影响（`get_tool_specs` 已验证零误伤）。
- 引用未知技能的专家会被过滤，不会静默带着错误配置上线。
- 默认专家回落到写死的「笔记管家」常量，配置缺失也不至于无人设。
- 专家是 per-query 选择，不持久化改全局状态；同一会话不同消息可切不同专家。
- 前端不安装/卸载专家（那是服务器本地文件操作），市场页只读。
