---
title: PromptContextPack 与上下文压缩实践
date: 2026-09-25
tags:
  - agent-loop
  - context-engineering
  - token-budget
  - compression
  - implementation
  - internship
---

# PromptContextPack 与上下文压缩实践

> 一句话说明：把模型上下文从“临时拼出来的一串 messages”升级成分段、可估算、可裁剪、可追踪的工程对象，并确保压缩时先保留任务目标和失败证据。
>
> 文档定位：实现实践笔记。它记录已落地切片和测试证据；整体方案完成度以 [[../reports/2026-09-28-context-plan-status-audit]] 为准。

## 0. 先看懂：上下文为什么要变成对象

旧逻辑把所有内容拼成一串 `messages`，超长时按字符删除。结果是：不知道哪类内容超预算，也不知道为什么删；最新失败证据还可能被旧成功正文挤掉。

现在先把输入拆成有名字的 `ContextSection`，再组成 `PromptContextPack`：

```text
system / skill / history / summary / retrieval / tool_result / goal
    -> 统一 token 估算
    -> 按优先级压缩
    -> 真正发送给模型的 messages
```

### 0.1 字段设计：每个字段解决什么问题

| 字段 | 谁写入 | 谁使用 | 为什么需要 | 没有它会怎样 |
|---|---|---|---|---|
| `ContextSection.name` | Builder | Trace、预算器 | 知道这段内容属于哪类 | 只能看到总 token，无法定位膨胀来源 |
| `messages` | Builder | Model Client | 保存实际消息 | 只能做统计，不能保证压缩真的生效 |
| `estimated_tokens` | Builder | ContextPolicy | 计算当前大小 | 无法在调用前控制窗口 |
| `original_tokens` | Builder | Trace、评测 | 对比压缩前大小 | 不知道压缩节省了多少 |
| `truncated` | Builder | UI、审计 | 标记是否损失内容 | 压缩会变成静默丢数据 |
| `stage` | Loop | Trace、评测 | 区分 plan/react/reflect 等调用 | 无法比较不同阶段的上下文成本 |
| `output_reserve` | Policy | Builder | 给模型输出预留空间 | 输入可能占满窗口，输出被截断 |
| `compression_actions` | Builder | Trace、调试 | 记录删了什么、为什么删 | 无法解释回答为什么缺信息 |

### 0.2 函数怎么配合

```text
estimate_tokens()
    -> 统一估算入口
PromptContextBuilder.prepare_messages()
    -> 按 section 和优先级生成最终消息
ContextValidator.validate()
    -> 检查预算、必需段和 assistant/tool 配对
_record_prompt_pack()
    -> 把 pack 写入运行结果和 Trace
```

关键源码：

```python
class ContextSection(ContractModel):
    name: str
    messages: list[dict]
    estimated_tokens: int
    original_tokens: int
    truncated: bool


class PromptContextPack(ContractModel):
    stage: Literal["unknown", "direct", "react", "plan", "reflect", "replan", "summary"]
    sections: list[ContextSection]
    output_reserve: int
    total_estimated_tokens: int
    compression_actions: list[str]
```

白话解释：`messages` 不是只给报表看的，它必须是最终发给模型的内容；否则系统可能报告“已经压缩”，实际请求仍然超长。

### 0.3 最后得到什么效果

```text
修改前：按字符粗暴截断，可能丢掉最新失败证据
修改后：按 section 统计，优先保留目标、失败、路径和证据
```

本地估算只用于调用前裁剪，Provider usage 用于调用后校准，两者分开保存，避免 token 双重记账。

## 1. 有什么问题

原来的 Agent Loop 有两套互不一致的上下文控制：

```text
历史消息：按字符数 HISTORY_REPLAY_CHARS 截断
工具结果：按字符数 TOTAL_RESULT_BUDGET 丢旧结果
运行预算：BudgetLedger 按模型返回 token 记账
```

### 1.1 字符预算和 token 预算不是同一种单位

`len(content)` 对中文、英文、JSON 和代码的误差不同。历史按字符裁剪、运行按 token 停止，意味着“允许塞多少”和“认为用了多少”没有统一标准。

### 1.2 最近一条长消息可能让历史完全消失

旧逻辑从最新消息倒序读取：

```python
if total + len(content) > char_budget:
    break
```

如果最新消息本身就超限，循环第一次就退出，模型收到的 history 是空。长错误日志、代码和工具输出很容易触发。

### 1.3 不同内容没有独立预算和压缩事实

模型实际看到的内容包括：

- system 与安全规则；
- Skill 指令；
- 跨请求历史；
- 当前目标和步骤状态；
- 检索结果；
- 工具观察；
- 输出预留。

旧实现只知道一串 messages 的总字符数，无法回答“是哪一类内容变大”“本次删掉了什么”“为什么删”。

### 1.4 工具结果按时间删除，不按任务价值删除

旧 `_trim()` 从较早工具消息开始替换，但没有区分：

- 成功结果还是失败结果；
- 是否包含文件路径和行号；
- 是否是最近一次观察；
- 是否仍有未解决问题。

这样可能保留大量普通成功正文，却丢掉真正影响下一步决策的失败原因。

### 1.5 只有模型实际 token，没有输入结构证据

Provider 返回 `total_tokens`，但它只能说明最后用了多少，不能解释 system、history、tool result 各占多少。反过来，如果把本地估算再计入 `tokens`，又会与 Provider 的 total token 双重记账。

## 2. 用什么思路

采用“统一估算入口 + 分段 Context Pack + 实际消息压缩 + 双账语义”：

```text
原始输入
  ├─ system
  ├─ skill
  ├─ history
  ├─ retrieval
  ├─ tool_result
  ├─ goal / step_state
  └─ output reserve
          |
          v
PromptContextBuilder
  ├─ estimate_tokens
  ├─ priority compression
  ├─ ContextSection[]
  └─ compression_actions
          |
          v
PromptContextPack -> 真正发送给模型的 messages
```

核心原则：

1. 所有本地估算只通过 `estimate_tokens()`；
2. system、当前目标和当前步骤属于固定段，不优先删除；
3. 最新失败、路径和证据优先于旧成功正文；
4. 工具调用必须保持 OpenAI assistant/tool 配对；
5. 压缩动作必须出现在 `compression_actions`，不能静默丢失；
6. Provider 的实际 token 与本地上下文估算分开保存；
7. 每次模型调用都标记 stage，不能只观察 ReAct。

## 3. 怎么解决

### 3.1 新增 Prompt Context 契约

`schemas/context.py` 定义：

```python
class ContextSection(ContractModel):
    name: str
    messages: list[dict]
    estimated_tokens: int
    original_tokens: int
    truncated: bool

class PromptContextPack(ContractModel):
    stage: Literal[
        "unknown", "direct", "react", "plan", "controller",
        "reflect", "replan", "summary"
    ]
    sections: list[ContextSection]
    output_reserve: int
    total_estimated_tokens: int
    compression_actions: list[str]
```

这里没有复用 `schemas/retrieval.py::ContextPack`。检索包回答“找到了哪些资料”，Prompt 包回答“模型最终看到了哪些上下文”，二者语义不同。

### 3.2 建立统一 token 估算入口

`prompt_context.py` 新增：

```python
estimate_tokens(value) -> int
```

第一版是保守启发式：

- ASCII 大致按 4 字符一个 token；
- 非 ASCII 字符保守按一个 token；
- 字典和列表先稳定 JSON 序列化；
- 空内容返回 0。

重点不是第一版绝对精确，而是全项目只保留一个可替换入口。未来接模型 tokenizer 时，不需要修改 Builder、Loop 和测试调用方。

### 3.3 历史按“最近优先”保留

Builder 从最近消息向前选择：

1. 完整消息放得下就保留；
2. 最新消息本身超限时，保留其可容纳片段；
3. 标记 `truncated=True`；
4. 记录 `history:truncate_latest`；
5. 如果是删除更早消息，记录 `history:drop_oldest`。

旧 `_history_block()` 没有立即删除，仍作为兼容 Adapter 保留，并同步修复了超长最新消息返回空的问题。

### 3.4 工具观察按价值排序压缩

对于结构化 `ToolObservation`：

- 最新失败保留正文、错误类型、事实和证据；
- 较早成功结果优先改成 summary；
- 路径和行号证据跟随观察保留；
- 放不下时显式记录 `tool_result:truncate`；
- 旧成功正文压缩时记录 `tool_result:compress_success`。

这解决的是 Builder 接收结构化观察时的策略。

### 3.5 压缩真实 assistant/tool 消息链

Agent 的 ReAct 消息不能简单重组成普通文本，否则会破坏工具协议。`prepare_messages()` 对真实消息执行：

1. 复制消息，不修改调用方原始对象；
2. 保留 system；
3. 保留最后一个 user 目标；
4. 保留最后一组 assistant tool call 与 tool observation；
5. 较早工具正文替换成 `[较早的工具结果已省略]`；
6. 仍超限时删除更早普通历史；
7. 必要时截断最后目标正文；
8. 返回真正发送的 messages 和对应 PromptContextPack。

因此 `context_packs` 不是只做统计，压缩结果确实进入下一次模型调用。

### 3.6 分离估算账和实际用量账

`BudgetLedger` 新增：

```python
record_context_estimate(by_category, metadata=...)
```

估算快照记录六类：

```text
system
history
skill
retrieval
tool_result
output
```

其中 `output` 保存输出预留。六类之和等于 `PromptContextPack.total_estimated_tokens`。

但是这份估算不会增加 `ledger.tokens`。原因是模型服务返回的 `total_tokens` 已经包含输入和输出；再次累计本地估算会双重记账。

### 3.7 覆盖每一种模型调用阶段

每个 pack 都带 `stage`：

| stage | 对应调用 |
|---|---|
| `direct` | 直接回答 |
| `react` | 工具循环 |
| `plan` | 初始规划 |
| `controller` | 第三层 Meta 调度 |
| `reflect` | 质量反思 |
| `replan` | 动态补计划 |
| `summary` | 最终汇总 |

以后可以比较“规划花了多少上下文”“Reflection 是否值得”“Replan 后成本增加多少”。

### 3.8 Agent Loop 公开返回

`run()` 原有字段不删除，新增：

```python
"context_packs": [...]
```

其中全部是普通字典，可用于 API、Trace、UI 和离线评测。

### 3.9 新增配置

`config.py` 新增：

```text
PROMPT_CONTEXT_TOKENS=6000
OUTPUT_TOKEN_RESERVE=MAX_TOKENS
TOOL_RESULT_TOKEN_BUDGET=900
```

它们分别控制整包预算、输出预留和 ReAct 工具结果的局部保护线。

## 4. 怎么测试

### 4.1 契约测试

- PromptContextPack 保存 stage、section、输出预留和压缩动作；
- 负 token 被 Pydantic 拦截；
- pack 可以 JSON 序列化。

### 4.2 估算与超长历史测试

- 中文、英文、JSON 和代码都通过同一个 `estimate_tokens()`；
- 最新消息超限时 history 不为空；
- 截断动作显式可见。

### 4.3 压缩优先级测试

- system、goal、当前 step 和未解决项不会先删除；
- 最新失败正文与路径证据保留；
- 旧成功正文先压缩；
- 旧成功摘要仍可供模型参考。

### 4.4 真实消息链测试

构造包含长历史、两次 assistant/tool 调用和最新失败的消息链，验证：

- 实际发送消息低于总预算；
- assistant/tool 配对仍然存在；
- 当前目标和最新失败保留；
- 旧成功正文不再发送；
- pack 报告 `tool_result:compress_oldest`。

### 4.5 Loop 集成测试

- 超长历史通过 `run()` 仍能进入模型上下文；
- `run()` 返回可序列化 `context_packs`；
- 工具执行后的 pack 包含 tool_result section；
- plan/react/reflect/summary 各阶段都有 pack；
- 每个 Loop 生成的 pack 不超过配置预算；
- 本地估算不污染旧 `tokens` 语义。

### 4.6 最终回归

```text
test_contracts.py           38/38
test_prompt_context.py      18/18
test_run_events.py          10 项
test_runtime_budget.py      36/36
test_runtime_context.py     49/49
test_loop.py                116/116，真实模型 1 项跳过
test_stream.py              49/49
test_memory 本地函数         10/10
test_tools.py               自检通过
py_compile                  通过
git diff --check            通过
```

这些测试使用确定性假模型验证上下文构造、压缩顺序和消息协议。真实模型服务没有启动，所以尚未验证真实 tokenizer 误差、真实长任务成功率和压缩后的回答质量。

## 5. 实现后的效果

### 修改前

```text
按字符拼 messages
历史超限可能整段消失
旧工具结果按时间丢弃
只能看到模型 total_tokens
```

### 修改后

```text
每次模型调用 -> PromptContextPack(stage)
每类内容 -> ContextSection + estimated/original tokens
压缩 -> 明确 compression_actions
真实发送 messages -> 按任务价值裁剪
账本 -> 实际 token 与估算快照分离
```

直接收益：

- 上下文为什么变大可以定位；
- 长历史不再悄悄全部消失；
- 最近失败和证据更不容易被旧成功正文挤掉；
- 后续接 RAG、Skill、Checkpoint 时已有稳定分段 Interface；
- 可以按 stage 做成本、延迟和成功率评测；
- 压缩策略可通过确定性测试而不是只靠人工观察。

## 6. 成本与限制

- `estimate_tokens()` 是启发式，不等于特定模型的真实 tokenizer；
- 当前没有模型生成的“稳定历史摘要”，主要采用截断和最近优先；
- `prepare_messages()` 对极端情况下“固定段本身就超过预算”的处理仍是尽量保留并报告，不能凭空压缩安全规则；
- 旧成功工具结果在真实消息链中使用占位符，而不是完整结构化 summary；
- `context_packs` 会增加 `run()` 返回体，长任务后续需要考虑 Trace 持久化、分页或只保存摘要；
- 实际消息快照中，Skill 已经作为 system 消息发送，但后续工具轮次快照无法仅凭 role 完美还原它与基础 system 的边界；初始 Builder pack 仍能区分；
- 尚未实现 RAG 内容注入、自动摘要服务和跨 Session 稳定摘要；
- 没有真实模型测试时，不能宣称压缩后回答质量一定提升。

## 7. 面试怎么讲

### 30 秒版本

> 我的 Agent Loop 原来历史和工具结果按字符数临时裁剪，而运行预算按模型 token 记账，单位不统一，而且最新长消息可能让历史直接变空。我设计了 PromptContextPack 和 ContextSection，把 system、history、skill、retrieval、tool result 与 output reserve 分段估算；通过统一 estimate_tokens 入口和优先级压缩，保留当前目标、最新失败和路径证据，优先压缩旧成功结果。ReAct 的 assistant/tool 消息协议保持不变，压缩后的真实 messages 会进入下一次模型调用。预算账本把本地估算与 Provider 实际 token 分离，避免双重记账，并为每个 plan/react/reflect/summary 阶段记录可评测的上下文包。

### 常见追问

**为什么本地估算不直接加进 tokens？**

模型返回的 `total_tokens` 已包含 prompt 和 completion。本地估算用于调用前决策，Provider 用量用于调用后结算；相加会重复计算。

**为什么不能直接删除旧 tool 消息？**

OpenAI 工具协议要求 assistant tool call 与 tool result 对应。任意删除可能生成非法消息链，所以需要保留配对并压缩 content。

**为什么失败结果优先？**

下一步行动通常由失败原因、路径和未解决项决定。旧成功正文多数可以摘要或重新读取，而丢掉最后失败会导致模型重复同一错误。

**启发式 token 估算有意义吗？**

有。第一步价值在于统一 Interface、稳定测试和可替换性。后续接精确 tokenizer 只需替换一个函数，同时可以用真实 usage 校准误差。

## 8. 我的练手任务

- [x] 设计 ContextSection 与 PromptContextPack。
- [x] 实现统一 estimate_tokens。
- [x] 修复最新长历史导致空上下文。
- [x] 实现结构化观察的优先级压缩。
- [x] 实现真实 assistant/tool 消息链压缩。
- [x] 分离上下文估算与实际 token 用量。
- [x] 为所有模型调用阶段记录 pack。
- [x] 建立可替换 TokenizerAdapter 和误差 P50/P95 统计入口。
- [ ] 接入真实模型 tokenizer 并统计估算误差 P50/P95。
- [ ] 对比无压缩、字符压缩和 PromptContextPack 三组任务成功率。
- [x] 给历史加入稳定摘要 + 最近对话。
- [ ] 在 Trace/UI 展示每段 token 和压缩动作。

## 9. 可写进简历的成果

> 为本地 Agent Harness 设计并实现 PromptContextPack 上下文工程模块，将 system、history、skill、retrieval、tool result 和 output reserve 分段估算与追踪；统一 token 估算入口，修复超长最新消息导致历史丢失的问题，并实现保持 assistant/tool 协议的优先级压缩，优先保留当前目标、最新失败和路径证据。通过独立估算快照避免与模型实际 token 双重记账，并覆盖 plan/react/reflect/replan/summary 全阶段确定性测试。

## 相关笔记

- [[10-Agent Loop 优化方案：上下文工程、任务拆分与反思闭环]]
- [[12-Agent Loop具体修改方案]]
- [[14-RunEvent实践]]
- [[15-PlanStep与ReflectionVerdict实践]]
- [[06-质量评测与安全策略]]
## 2026-09-28 追加：策略、稳定摘要与最终校验

### ContextPolicy

`ContextPolicy` 把一次模型调用拆成三层额度：

```text
模型原始窗口 total_budget
  - 输出预留 output_reserve
  - 序列化与估算误差 safety_margin
  = 有效硬上限 / 可用输入额度
```

当前提供 3k、4k、6k 档位。压力级别按有效硬上限计算：normal 保持原文，compress 先压缩旧成功结果和旧历史，urgent 只留当前目标/错误/最新证据，exhausted 停止继续增加上下文。

默认 `CONTEXT_POLICY_PROFILE=legacy`，用于兼容已有部署；压测或明确部署策略时再切换档位。

### ContextValidator

压缩完成后不能只看估算 token，还要校验：

- system、goal 等必需段存在；
- `total_estimated_tokens` 与分段之和一致且不超过有效硬上限；
- assistant 的 tool call 与 tool result 一一配对；
- 必要路径、行号或错误证据仍在最终 messages 中。

校验器只返回结构化 `valid/errors/warnings`，不偷偷修改 Prompt；Trace 只保留校验摘要和策略元数据，不保存完整 Prompt 正文。

### summary section 与稳定摘要

移动窗口淘汰旧消息前，`RollingSummaryBuilder` 生成确定性摘要，记录：

```text
text / version / source / covered_messages / covered_message_id / updated_at / fallback
```

摘要作为独立 `summary` ContextSection 和预算类别注入，最近窗口继续保留原始问答。摘要超预算时保留头部稳定事实和尾部最近结论，中间用省略标记；摘要服务失败时优先使用上一个摘要，再退回确定性压缩。

当前已完成单次运行的摘要 section、回退、SessionStore 跨请求持久化、消息游标增量合并、版本 CAS 和 8 路并发测试；模型摘要质量评测、质量回滚和跨 Agent 收口仍属于后续 Task/Session 模块。

### 单一预算事实源

Agent Loop 使用的 `BudgetLedger` 绑定到 `RuntimeContext`；RuntimeContext 的字典字段只作为序列化快照。直接子上下文现在通过局部 `BudgetLedger.fork()` 和一次性 `merge_child_budget()` 汇总；跨 Agent 自动收口和全局预算隔离仍待 Orchestrator。

### Provider usage 校准入口

`model_client.chat()` 保留兼容的 `tokens` 字段，同时透出 `prompt_tokens`、`completion_tokens` 和 `total_tokens`。本地 `estimate_tokens()` 负责调用前裁剪，provider usage 负责调用后校准；两者不能直接相加，否则会把输入 token 重复计费。

当前 Spark smoke 已拿到一组 `22/47/69` usage，但还没有形成多样本 P50/P95 误差报告，所以 `TokenizerAdapter` 仍按 `exact=false` 处理。

## 2026-09-28 M02 收口第一切片

### 增量摘要

SessionStore 在摘要表中保存 `covered_message_id`。API 内部用 `load_history(include_ids=True)` 把消息主键传给摘要器：第一次覆盖旧窗口，下一次只追加游标之后新淘汰的消息；没有新消息时不递增版本，避免重复摘要。

### 摘要 CAS

`agent_loop.run()` 返回读取时的 `history_summary_base_version`。`save_turn()` 将它交给 `save_summary(expected_version=...)`，SQLite 用 `BEGIN IMMEDIATE` 做条件写入。并发旧请求失败时不覆盖新摘要，下一次请求会基于新版本重算。

### 父子预算

`RuntimeContext.child()` 不再把父账本事件历史当作自己的运行期账本，而是创建局部子账本；父上下文显式调用 `merge_child_budget()` 汇总，重复合并直接报错。这样既降低复制成本，也能在 Trace 中看到子 scope 的预算归因。

### 验证

ContextSummary 18/18、Runtime/Agent 58/58、PromptContext 26/26、RunEvent 10 passed、Loop A 116/116；M02 closure 并发/CAS 测试通过。真实 Spark tokenizer、复杂场景和独立留出集质量 A/B 仍未完成。
