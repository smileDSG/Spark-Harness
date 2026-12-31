---
title: Context Window 与记忆系统优化方案
tags:
  - harness/context
  - harness/memory
  - harness/architecture
  - harness/roadmap
status: reference
created: 2026-09-25
updated: 2026-09-25
---

# Context Window 与记忆系统优化方案

> 文档定位：综合学习版，适合建立 Context、Session、Task、Memory、Reflexion 和 RAG 的概念边界。它不是当前完成度报告；实现状态以 [[../reports/2026-09-28-context-plan-status-audit]] 为准，目标设计以 [[../plans/2026-09-25-context-window-memory-optimization-plan]] 为准。

## 关联笔记

- [[04-Spark-Harness模块架构]]
- [[05-分阶段实施路线]]
- [[09-Agent Loop 优化方案：模式路由与质量闭环]]
- [[02-RAG工程手册]]
- [[08-Agent范式-ReAct-Plan-Execute-Reflection]]
- [[18-多轮对话状态与中断恢复]]

## 一句话结论

当前系统已经有 **Session History、当前任务状态和基础预算控制**，但还没有完整的长期记忆系统。

优化目标不是把更多内容塞进 Context Window，而是让每轮模型调用只看到：

```text
当前目标
+ 当前状态
+ 必要证据
+ 相关记忆
+ 可执行的下一步
```

## 1. 当前状态

### 已有能力

| 能力 | 当前实现 | 类型 |
|---|---|---|
| 会话持久化 | `session_store.py` | Session History |
| 最近历史回放 | `agent_loop._history_block()` | 短期上下文 |
| 计划步骤传递 | `agent_loop._carried_context()` | 任务工作记忆 |
| 运行边界 | `runtime_context.py` | Run Context |
| 预算账本 | `budget.py` | Budget Control |
| 工具摘要存档 | `session_store.py` | 执行记录 |

### 当前还没有

- 语义记忆、情节记忆、程序记忆和实体记忆的数据模型；
- 独立的长期记忆存储和检索接口；
- 任务结束后的记忆提炼和写回流程；
- 记忆的置信度、新鲜度、过期和冲突处理；
- Session、Task Ledger、Memory、Reflexion、RAG 的完整边界。

## 2. 概念边界

### Session History

保存用户问题和助手回答，用于恢复会话语境。

```text
生命周期：会话级
默认用途：最近对话回放
默认不能作为知识事实引用
```

当前 `session_store.py` 属于这一层。它是基础的短期会话记忆，不是长期知识库。

### Task Ledger

保存当前任务的目标、步骤、状态、证据、错误、审批和下一动作。

```text
生命周期：任务级
默认用途：卸载短期上下文、支持计划执行和恢复
```

Task Ledger 是工作记忆，不是跨任务长期记忆。

### Long-Term Memory

保存跨任务仍有价值的信息：

| 类型 | 内容示例 |
|---|---|
| semantic | 稳定事实、规则、用户偏好 |
| episodic | 某次任务的完整事件和结果 |
| procedural | 可复用的执行方法和流程 |
| entity | 用户、项目、文件、服务等实体信息 |

### Reflexion

保存 Agent 的成功和失败经验，回答“下次如何做得更好”，不把错误输出直接当作事实知识。

### RAG

从项目资料、笔记、代码库和外部文档中召回可追溯证据。RAG 结果默认属于外部证据，不自动成为长期记忆。

## 3. Context Window 目标结构

```text
Instruction Layer
    System / Developer / Policy

Task State Layer
    当前目标、成功标准、约束、步骤、下一动作

Working Memory Layer
    最近对话、当前工具结果、当前中间状态

Entity Memory Layer
    当前用户、项目、文件、服务

Retrieved Memory Layer
    相关语义记忆、情节记忆、程序记忆

Evidence Layer
    RAG 证据、网页、文件、测试输出
```

每次模型调用前重新构造，而不是不断向旧的 `messages` 追加内容。

## 3.1 多轮状态管理补充

第 18 篇进一步说明：对话历史只是原始证据，结构化任务状态才是当前结论。上下文、记忆和任务状态不能混成一个消息列表。

### 四类状态

| 类型 | 生命周期 | 用途 |
|---|---|---|
| 对话历史 | 当前会话 | 保留原话、语气、指代和决策原因 |
| 业务状态 | 当前业务任务 | 保存已确认实体、约束和业务参数 |
| 任务状态 | 一次任务执行 | 控制步骤、工具、暂停、重试和恢复 |
| 长期记忆 | 跨会话/跨任务 | 保存稳定偏好、事实和可复用经验 |

### TaskState 最小字段

```python
TaskState(
    session_id="",
    task_id="",
    turn_id="",
    state_version=0,
    core_intent={},
    current_subtask="",
    pending_tools=[],
    completed_steps=[],
    context_snapshot={},
    phase="IDLE",
    last_error=None,
    updated_at="",
)
```

`core_intent` 不是永远锁死的第一句话。用户明确改需求时，应创建意图新版本或新 `task_id`；模型不能自行静默覆盖目标。

### 状态机和历史的分工

```text
自然语言历史：负责理解语气、原因、指代和细节
结构化状态：保存当前结论和事实
状态机：决定当前允许执行哪些动作
```

建议状态流转：

```text
IDLE -> PLANNING -> EXECUTING -> CHECKING -> DONE
                         |             |
                         v             v
                    WAITING_USER     ERROR
```

模型可以提出状态更新，最终提交必须经过 Schema、权限和状态转换校验。

### 新消息分类

每条新消息先判断属于：

```text
补充约束 / 纠错 / 澄清回复 / 新任务
```

置信度不足时询问用户，不要让模型擅自切换任务。新任务可以暂停旧 `task_id`，用户要求继续时再恢复旧 checkpoint。

### 中断恢复和未知工具调用

Checkpoint 至少要保存：

```text
session_id / task_id / state_version / workflow_version
current phase / pending_tools / completed_steps
```

外部副作用采用“执行前登记、执行后提交”的边界，并为每次操作生成稳定的 `operation_id`。

恢复时：

1. 校验身份、会话和任务归属；
2. 加载最近一次完整 checkpoint；
3. 校验状态版本和工作流版本；
4. 跳过 `succeeded`，按策略重试 `failed`；
5. 对 `unknown` 先查询外部系统，不能直接重跑；
6. 重新组装最小必要 ContextPack；
7. 从合法状态继续，并记录恢复 trace。

如果外部系统不支持查询和幂等，`unknown` 状态必须转人工确认，避免重复发送、重复付款或重复创建订单。

## 4. ContextPack

M02 引入统一上下文对象：

```python
ContextPack(
    instructions=...,       # system/developer/policy
    task_state=...,         # 当前目标、步骤、约束、下一动作
    recent_history=...,     # 最近几轮 Session History
    memory=...,             # 相关长期记忆，可为空
    retrieval=...,          # RAG 证据，可为空
    tool_definitions=...,   # 当前允许暴露的工具
    tool_observations=...,  # 当前任务需要的工具结果
    output_budget=...,      # 预留输出额度
    metadata=...,           # token、裁剪、来源和 trace
)
```

### 推荐消息顺序

```text
1. System / Developer / Policy
2. Selected Skill Instructions
3. Compact Task State
4. Current User Request
5. Recent Session History
6. Relevant Entity and Long-Term Memory
7. Retrieved Evidence
8. Filtered Tool Definitions
9. Current Tool Observations
10. Output Requirements
```

外部网页、代码、RAG 文档和工具结果必须标记为 `Evidence` 或 `Observation`，不能自动获得指令优先级。

## 5. Context Window 预算

### 总预算

```python
input_budget = model_window - max_output_tokens - safety_margin
```

建议保留 15%～25% 的安全余量，覆盖工具 schema、消息包装和序列化开销。

### 初始区块比例

| 区块 | 初始比例 | 说明 |
|---|---:|---|
| instructions | 12% | 稳定规则和策略 |
| task_state | 12% | 当前目标、步骤和约束 |
| recent_history | 18% | 最近对话连续性 |
| memory | 8% | 相关长期记忆 |
| retrieval | 15% | 外部证据 |
| tool_observations | 25% | 当前执行结果 |
| output reserve | 10% | 输出和收口额度 |

比例放到 `ContextPolicy` 配置，不写死在业务逻辑里。

### 压力等级

| 压力 | 行为 |
|---|---|
| normal | 保留原文，优先注入相关内容 |
| compress | 压缩旧历史、旧工具结果和低优先级记忆 |
| urgent | 只保留目标、当前步骤、错误、最新观察和必要证据 |
| exhausted | 停止新增工具调用，基于现有信息收口 |

### 强制保留

- 最新用户请求；
- 当前任务目标和当前步骤；
- 成功标准和硬约束；
- 未解决错误和待确认事项；
- 最新工具结果；
- 工具调用与工具结果的配对关系。

## 6. 预算和上下文实现

### 统一 token 估算

M02 先定义统一接口，初期可以使用保守估算：

```python
estimate_tokens(text) -> int
estimate_message_tokens(message) -> int
estimate_block_tokens(block) -> int
```

后续接入 tokenizer 时，只替换实现，不改变上层接口。

### 单一预算事实源

当前存在两套预算状态：

```text
RuntimeContext.budget_ledger
agent_loop.BudgetLedger
```

M02 必须统一为一个事实源。推荐：

```python
RuntimeContext.budgets = BudgetLedger(...)
```

PromptBuilder、Agent Loop、工具层、Memory 和 RAG 都使用同一个账本实例。

### Trace

每次构建和裁剪记录：

```text
context_pack_id
各区块输入 token
各区块输出 token
裁剪动作
丢弃项和原因
召回记忆 id
预算压力等级
```

## 7. 长期记忆设计

### MemoryRecord

```python
MemoryRecord(
    memory_id="",
    kind="semantic|episodic|procedural|entity",
    scope="user|workspace|project|session",
    subject="",
    content="",
    facts=[],
    source_type="conversation|task|tool|reflexion",
    source_id="",
    confidence=0.0,
    created_at="",
    updated_at="",
    expires_at=None,
    supersedes=None,
    tags=[],
)
```

### MemoryStore

第一版可以使用 SQLite，不要求立即引入向量数据库：

```python
class MemoryStore:
    def add(self, record): ...
    def search(self, query, scope=None, limit=10): ...
    def update(self, memory_id, patch): ...
    def invalidate(self, memory_id, reason): ...
```

### Memory Writer

任务结束后生成候选记忆：

```python
candidates = memory_writer.extract(
    task_state=task_state,
    outcome=outcome,
    tool_trace=tool_trace,
)
```

写入前检查：

- 是否跨任务仍有价值；
- 是否有明确来源；
- 是否为稳定事实；
- 是否只是临时推测；
- 是否与已有记忆冲突；
- 是否需要过期时间；
- 是否包含不应持久化的敏感信息。

### Memory Retriever

任务开始时按需召回：

```python
memory = memory_retriever.retrieve(
    query=user_text,
    scope=workspace_scope,
    budget=memory_budget,
)
```

召回结果必须带来源、置信度、更新时间和相关性。

## 8. 工具和计划结果结构化

### ToolObservation

```python
ToolObservation(
    tool="read_file",
    status="success|error",
    summary="",
    key_facts=[],
    files_changed=[],
    commands_run=[],
    errors=[],
    source_refs=[],
    full_output_available=False,
)
```

裁剪顺序：

1. 保留错误和最新结果；
2. 保留路径、行号、测试结论和关键事实；
3. 删除重复成功结果；
4. 将旧原文替换为摘要或引用句柄。

### StepResult

```python
StepResult(
    step_id="",
    status="pending|running|done|failed|blocked",
    summary="",
    facts=[],
    evidence=[],
    files_changed=[],
    commands_run=[],
    errors=[],
    next_action="",
)
```

将 `_carried_context()` 从自然语言拼接逐步迁移到 `StepResult` 字段筛选。

## 9. 分阶段实施

### P0：M01 边界修复

- 修复 `_history_block()` 超长最新消息导致历史为空的问题；
- 保留消息头尾或摘要；
- 增加长代码、全部历史超预算和最新消息超预算测试；
- 增加压缩原因和丢弃项 trace；
- 明确 `history` 是 Session History，不是长期 Memory。

### M02：Prompt Assembly 和分段预算

- 新增 `prompt_builder.py`；
- 新增 `ContextPack` 和 `ContextBlock`；
- 新增 `estimate_tokens()`；
- 统一 `BudgetLedger` 所有权；
- 分别记录 `system/history/skill/retrieval/tool_result/output`；
- 预留 `memory` 区块，即使第一版为空；
- 保持 direct/react/plan 和 Tool Call/Tool Result 兼容。

### M03：Task Ledger 和工作记忆

- 新增结构化 `TaskLedger`；
- 记录目标、约束、步骤、状态、证据、错误和下一动作；
- 将 `_carried_context()` 迁移为 `StepResult`；
- 支持任务中断后的状态恢复。

### M04～M06：工具观察和执行状态

- 统一 `ToolResult` 和 `ToolObservation`；
- 增加 evidence 字段；
- 大输出外置保存，Context 只保留摘要；
- 错误结果和最新结果优先保留。

### M07：Session / Task / Memory / Reflexion

- 保持 `SessionStore` 负责对话事实；
- 持久化 `TaskLedger`；
- 新增 `MemoryRecord`、`MemoryStore`、`MemoryWriter`、`MemoryRetriever`；
- 增加实体级和项目级 scope；
- 增加置信度、新鲜度、过期和 supersedes；
- 新增 Reflexion，保存成功/失败经验；
- 禁止直接把完整对话和完整工具日志写入长期记忆。

### M08/M09：RAG 独立接入

- RAG 证据进入 `retrieval` 区块；
- 召回带 chunk、路径、行号和版本；
- RAG 与 Memory 分别存储、分别召回、分别进 trace；
- RAG 命中默认不自动写入长期记忆。

## 10. 验收标准

### Context Window

- 最新用户消息超预算时仍保留；
- 所有历史超预算时仍保留最新状态；
- system、task_state 和当前请求不会被一起裁掉；
- 工具调用和工具结果始终成对；
- 错误结果不会被普通成功结果替换；
- direct 模式不暴露工具；
- plan 模式只携带当前步骤和必要摘要；
- 各区块 token 消耗可单独查看；
- 输出预算始终预留。

### Memory

- Session、Task Ledger、Memory、Reflexion、RAG 可以独立清空；
- 用户级、项目级和工作区级记忆隔离；
- 低置信度和过期记忆不会默认优先注入；
- 新事实可以 supersede 旧事实；
- 任务结束后不会把完整工具日志写入长期记忆；
- 无相关记忆时不生成假的 Memory Context；
- 记忆来源可追溯到 session、task 或 tool evidence。

## 11. 非目标

第一阶段不做：

- 全自动长期记忆写入；
- 远程向量数据库；
- 多 Agent 共享记忆；
- 自动修改生产 Skill；
- 用完整历史替代 Task Ledger；
- 把 Reflection、Reflexion、RAG 和 Memory 合并成一个模块；
- 为了精确 tokenizer 同时重写所有裁剪逻辑。

## 12. 设计决策

```text
Context Window = 当前决策所需的最小工作集
Session        = 对话事实
Task Ledger    = 当前任务状态
Memory         = 跨任务可复用事实与经验
RAG            = 外部可追溯证据
Reflexion      = Agent 的成功失败经验
```

### 当前执行顺序

```text
现在：修复超长历史边界 + 回归测试
M02：ContextPack + PromptBuilder + estimate_tokens + 单一 BudgetLedger
M03：TaskLedger + 结构化 StepResult
M04-M06：ToolObservation + 证据引用
M07：MemoryRecord + MemoryStore + MemoryWriter + MemoryRetriever + Reflexion
M08/M09：RAG 独立接入
```

## 待决问题

- 第一版长期记忆是否只使用 SQLite，还是同时保留向量检索 adapter？
- `MemoryWriter` 初期是否只允许规则和显式用户确认写入？
- 用户记忆和工作区记忆是否采用不同的保留周期？
- M07 的 `TaskLedger` 是否从 M03 的临时结构直接迁移，还是保留 adapter？
- ContextPack 是否需要支持外部大文件引用句柄？
