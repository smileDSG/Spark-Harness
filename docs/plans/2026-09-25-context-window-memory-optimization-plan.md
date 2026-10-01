# Context Window 与记忆系统优化完善方案

**日期：** 2026-09-25  
**状态：** 目标方案；2026-09-28 审计结论：M02 第一版部分实施，整份方案未完成  
**适用范围：** M01 Runtime Context / M02 Model & Prompt / M03 Agent Orchestrator / M07 Session-Task-Memory-Reflexion  

> 实施状态审计见：[2026-09-28-context-plan-status-audit](../reports/2026-09-28-context-plan-status-audit.md)。本文仍是目标方案，不应把其中的设计项直接视为已交付能力。

## 1. 背景与结论

当前系统已经具备基础的上下文控制能力：

- `session_store.py` 持久化用户消息、助手回答和工具摘要；
- `agent_loop.py` 通过 `_history_block()` 回放最近几轮对话；
- `agent_loop.py` 通过 `_carried_context()` 在计划步骤之间传递压缩结果；
- `runtime_context.py` 保存一次运行的 request、session、workspace、policy、trace 和状态；
- `budget.py` 已经定义 `system/history/skill/retrieval/tool_result/output` 等预算类别。

这些能力属于：

```text
Session History      会话历史
Working Context      当前模型调用上下文
Task State           当前任务状态
Budget Control       当前运行预算
```

当前还没有完整的长期记忆系统。缺少的部分包括：

- 语义记忆、情节记忆、程序记忆和实体记忆的数据模型；
- 长期记忆的独立存储和检索接口；
- 任务结束后的记忆提炼和写回；
- 记忆相关性、置信度、新鲜度和冲突处理；
- Session、Task Ledger、Reflexion 和 RAG 的统一边界。

因此本方案采用以下原则：

1. M01 只修复上下文边界问题，不提前实现复杂长期记忆。
2. M02 建立统一的 `ContextPack`、token 预算和 Prompt Assembly seam，并预留 memory 区块。
3. M03 实现结构化 Task Ledger，作为当前任务的工作记忆。
4. M07 明确实现 Session / Task / Memory / Reflexion。
5. M08/M09 继续独立负责 RAG，不把 RAG 命中结果直接等同于长期记忆。

## 2. 术语和边界

### 2.1 Session History

保存会话中的用户问题和助手回答，用于恢复会话语境。

```text
保存位置：session_store.py
生命周期：会话级
主要用途：最近对话回放
默认不能作为知识事实引用
```

Session History 不是长期知识库，也不应将完整工具日志全部回放给模型。

### 2.2 Task Ledger

保存当前任务的目标、步骤、状态、证据、错误、审批和下一动作。

```text
保存位置：task_ledger.py
生命周期：任务级
主要用途：卸载短期上下文、支持计划执行和恢复
```

Task Ledger 是工作记忆，不是跨任务长期记忆。

### 2.3 Long-Term Memory

保存跨任务仍有价值的事实、事件、经验和方法。

```text
semantic      稳定事实、规则、偏好
episodic      完整任务事件和结果
procedural    可复用的执行方法
entity        用户、项目、文件、服务等实体信息
```

### 2.4 Reflexion

保存 Agent 的成功和失败经验，重点是“下次如何做得更好”，不是把错误输出当作事实知识。

### 2.5 RAG

从项目资料、笔记、代码库和外部文档中召回可追溯证据。RAG 结果默认属于外部证据，不自动写入长期记忆。

## 3. 当前状态审计

### 3.1 已有能力

| 能力 | 当前实现 | 状态 |
|---|---|---|
| 会话持久化 | `session_store.py` | 已有 |
| 最近历史回放 | `_history_block()` | 已有，按字符预算 |
| 计划步骤传递 | `_carried_context()` | 已有，文本压缩 |
| 运行上下文 | `runtime_context.py` | 已有 |
| 预算账本 | `budget.py` | 已有，但尚未完全接入上下文分段 |
| Prompt 统一组装 | `prompt_builder.py` | 尚未完成 |
| 长期记忆存储 | 无独立模块 | 缺失 |
| 记忆召回 | 无 | 缺失 |
| 记忆写回 | 无 | 缺失 |
| 结构化 Task Ledger | 规划中 | 部分缺失 |
| Reflexion 经验本 | 规划中 | 缺失 |
| RAG | 规划中 | 独立后续模块 |

### 3.2 现有风险

1. `_history_block()` 在最新单条消息超过预算时可能直接返回空历史。
2. 上下文裁剪使用字符预算，而 `BudgetLedger` 使用 token 预算，口径不一致。
3. `RuntimeContext.budget_ledger` 与 `agent_loop` 使用的 `BudgetLedger` 实例尚未形成单一事实源。
4. `system/history/skill/retrieval/tool_result/output` 尚未由 Prompt Builder 分段组装和独立记账。
5. `_carried_context()` 只保存自然语言摘要，无法区分事实、证据、错误和下一动作。
6. 当前 Session History、Task State、工具观察和未来长期记忆的边界还没有通过接口固定。

## 4. 目标架构

```text
User Request
    |
    v
RunContext
    |
    +--> SessionStore ---------> recent_history
    +--> TaskLedger ------------> task_state
    +--> MemoryRetriever -------> memory
    +--> RetrievalCoordinator --> retrieval/evidence
    +--> CapabilityRegistry ----> tool_definitions
    +--> Tool Runtime ----------> tool_observations
    |
    v
PromptBuilder
    |
    v
ContextPack
    |
    v
Model Provider
    |
    +--> State Update
    +--> Tool Observation Update
    +--> Memory Writer
    +--> Trace / Budget Events
```

### 4.1 ContextPack

M02 引入统一的上下文对象：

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

每个区块都必须支持：

- token 估算；
- 优先级；
- 是否必需；
- 压缩和裁剪；
- 来源追踪；
- 独立预算记账。

### 4.2 消息顺序

建议保持以下顺序，避免破坏当前 direct/react/plan 兼容性：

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

## 5. Context Window 预算方案

### 5.1 总预算公式

```python
input_budget = model_window - max_output_tokens - safety_margin
```

建议保留 15%～25% 安全余量，避免工具 schema、消息包装和序列化开销导致实际超限。

### 5.2 初始区块比例

第一版使用可调配置，不将比例硬编码到业务逻辑：

| 区块 | 初始比例 | 说明 |
|---|---:|---|
| instructions | 12% | 稳定规则和策略 |
| task_state | 12% | 当前目标、步骤和约束 |
| recent_history | 18% | 最近对话连续性 |
| memory | 8% | 相关长期记忆，初期保持较小 |
| retrieval | 15% | 外部证据 |
| tool_observations | 25% | 当前执行结果 |
| output reserve | 10% | 输出和收口额度 |

当某区块没有内容时，额度可以动态转移给其他区块，但必须保留输出安全余量。

### 5.3 压力等级

| 压力 | 行为 |
|---|---|
| normal | 保留原文，优先注入相关内容 |
| compress | 压缩旧历史、旧工具结果和低优先级记忆 |
| urgent | 只保留当前目标、当前步骤、错误、最新观察和必要证据 |
| exhausted | 停止新增工具调用，基于现有信息收口 |

### 5.4 强制保留内容

无论压力等级如何，以下内容不能被完全删除：

- 最新用户请求；
- 当前任务目标；
- 当前步骤；
- 成功标准和硬约束；
- 未解决错误；
- 待确认事项；
- 最新工具结果；
- 工具调用与工具结果的配对关系。

## 6. 统一 token 估算和预算账本

### 6.1 统一估算接口

M02 先定义统一接口，初期允许使用保守近似：

```python
estimate_tokens(text) -> int
estimate_message_tokens(message) -> int
estimate_block_tokens(block) -> int
```

后续接入模型 tokenizer 时，只替换实现，不改变上层接口。

### 6.2 单一预算事实源

当前存在两套预算状态：

```text
RuntimeContext.budget_ledger
agent_loop.BudgetLedger
```

M02 必须统一为一个事实源。推荐：

```python
RuntimeContext.budgets = BudgetLedger(...)
```

PromptBuilder、Agent Loop、工具层和后续 Memory/RAG 层都使用同一个账本实例。

如果迁移期间无法立即替换旧字段，必须提供 adapter，禁止两个账本各自累计。

### 6.3 预算事件

每次构建和裁剪都写入 trace：

```python
{
    "event": "context_packed",
    "run_id": "...",
    "sections": {
        "system": {"input_tokens": 320, "output_tokens": 320, "trimmed": False},
        "history": {"input_tokens": 1200, "output_tokens": 650, "trimmed": True},
        "memory": {"input_tokens": 0, "output_tokens": 0, "trimmed": False},
    },
    "pressure": "compress",
    "dropped": ["old_tool_result_3"],
}
```

## 7. 记忆系统设计

### 7.1 MemoryRecord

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

### 7.2 MemoryStore

第一版可以使用 SQLite，不要求立即接入向量数据库：

```python
class MemoryStore:
    def add(self, record: MemoryRecord) -> str: ...
    def search(self, query: str, scope: str | None, limit: int = 10): ...
    def update(self, memory_id: str, patch: dict): ...
    def invalidate(self, memory_id: str, reason: str): ...
```

后续需要语义召回时，再接 lexical、embedding 或混合检索 adapter。

### 7.3 Memory Writer

任务结束后生成候选记忆：

```python
candidates = memory_writer.extract(
    task_state=task_state,
    outcome=outcome,
    tool_trace=tool_trace,
)
```

写入前必须经过规则检查：

- 是否跨任务仍有价值；
- 是否有明确来源；
- 是否为稳定事实；
- 是否只是临时推测；
- 是否与已有记录冲突；
- 是否需要设置过期时间；
- 是否包含敏感或不应持久化的信息。

### 7.4 Memory Retriever

新任务开始时按需召回：

```python
memory = memory_retriever.retrieve(
    query=user_text,
    scope=workspace_scope,
    budget=memory_budget,
)
```

召回结果必须带来源、置信度、更新时间和相关性，不应直接把完整历史对话塞入 Prompt。

## 8. 工具观察和计划结果结构化

### 8.1 ToolObservation

将当前工具结果逐步迁移为结构化对象：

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

### 8.2 StepResult

将 `_carried_context()` 从字符串逐步迁移为：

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

当前步骤只读取相关字段，避免重复注入前序步骤的全部自然语言结果。

## 9. 分阶段实施计划

### P0：M01 边界修复

**范围：** 只修复已有上下文实现，不引入长期记忆。

任务：

1. 修复 `_history_block()`：最新消息超预算时仍保留头尾或摘要。
2. 增加最新单条超预算、全部历史超预算和长代码消息测试。
3. 保留错误结果和最新工具观察。
4. 增加压缩原因、输入输出长度和丢弃项 trace。
5. 在文档和类型中明确 `history` 是 Session History，不是长期 Memory。

完成标志：历史不会因单条超长消息变成空列表，现有测试保持兼容。

### M02：Prompt Assembly 和分段预算

任务：

1. 新增 `prompt_builder.py`。
2. 新增 `ContextPack` 和 `ContextBlock`。
3. 新增统一 `estimate_tokens()`。
4. 统一 `BudgetLedger` 所有权。
5. 把 system/history/skill/retrieval/tool_result/output 分段记账。
6. 预留 `memory` 区块，即使第一版为空。
7. 保持 direct/react/plan 消息顺序和 Tool Call/Tool Result 成对。

完成标志：Agent Loop 只消费 ContextPack，不再自行拼装所有 Prompt。

### M03：Task Ledger 和工作记忆

任务：

1. 新增结构化 `TaskLedger`。
2. 记录目标、成功标准、约束、步骤、状态、证据、错误和下一动作。
3. 将 `_carried_context()` 逐步迁移为 `StepResult`。
4. plan 模式只注入当前步骤和必要前序结果。
5. 支持任务中断后的状态恢复接口。

完成标志：复杂任务不依赖完整对话历史维持执行状态。

### M04～M06：工具观察和执行状态

任务：

1. 统一 `ToolResult` 和 `ToolObservation`。
2. 增加错误、路径、行号、exit code、测试结论等 evidence 字段。
3. 大输出保存到外部引用，只在 Context 中保留摘要。
4. 工具结果按重要性和新鲜度裁剪。
5. 所有工具调用与结果保持成对。

完成标志：工具输出不会因为原文过长挤掉当前任务状态。

### M07：Session / Task / Memory / Reflexion

任务：

1. 保持 `SessionStore` 负责对话事实。
2. 持久化 `TaskLedger`。
3. 新增 `MemoryRecord`、`MemoryStore`、`MemoryWriter` 和 `MemoryRetriever`。
4. 新增实体记忆和项目级记忆的 scope 隔离。
5. 增加置信度、新鲜度、过期和 supersedes 关系。
6. 新增 Reflexion，用于保存成功/失败经验。
7. 记忆写回经过规则过滤，不直接保存整段对话。

完成标志：任务结束后能提炼长期记忆，新任务开始时能按需召回。

### M08/M09：RAG 独立接入

任务：

1. 文档和代码增量索引。
2. 召回带 chunk、路径、行号和版本。
3. RAG 证据进入 `retrieval` 区块。
4. RAG 和 Memory 分别存储、分别召回、分别进入 trace。
5. 默认不将 RAG 命中自动写入长期记忆。

## 10. 测试和验收

### 10.1 Context Window 测试

- 最新用户消息超预算时仍保留；
- 所有历史消息都超预算时仍保留最新状态；
- 裁剪后 system 和当前任务状态仍存在；
- 工具调用和结果始终成对；
- 错误结果不会被普通成功结果替换；
- direct 模式不暴露工具；
- plan 模式只携带当前步骤和必要摘要；
- 分段 token 消耗可单独查看；
- 输出预算始终预留。

### 10.2 Memory 测试

- Session、Task Ledger、Memory、Reflexion、RAG 可以独立清空；
- 用户级、项目级和工作区级记忆隔离；
- 低置信度记忆不会默认注入；
- 过期记忆不会优先召回；
- 新事实可以 supersede 旧事实；
- 任务结束后不会把完整工具日志写入长期记忆；
- 无相关记忆时不生成假的 Memory Context；
- 记忆来源可以追溯到 session、task 或 tool evidence。

### 10.3 可观测性

每次模型调用至少记录：

```text
run_id
context_pack_id
各区块 token
裁剪动作
召回记忆 id
丢弃记忆 id 和原因
工具观察数量
输出预留
预算压力等级
```

## 11. 非目标

第一阶段不做：

- 全自动长期记忆写入；
- 远程向量数据库；
- 多 Agent 共享记忆；
- 自动修改生产 Skill；
- 用完整历史替代 Task Ledger；
- 把 Reflection、Reflexion、RAG 和 Memory 合并成一个模块；
- 为了精确 tokenizer 同时重写所有裁剪逻辑。

## 12. 最终决策

### 立即执行

```text
修复超长历史边界
补回归测试
增加压缩 trace
```

### M02 执行

```text
ContextPack
PromptBuilder
estimate_tokens
单一 BudgetLedger
memory 区块接口
```

### M03 执行

```text
TaskLedger
结构化 StepResult
工作记忆和任务恢复
```

### M07 执行

```text
MemoryRecord
MemoryStore
MemoryWriter
MemoryRetriever
Reflexion
实体和项目记忆
```

### 设计原则

```text
Context Window = 当前决策所需的最小工作集
Session        = 对话事实
Task Ledger    = 当前任务状态
Memory         = 跨任务可复用事实与经验
RAG            = 外部可追溯证据
Reflexion      = Agent 的成功失败经验
```

最终目标不是把更多内容塞进 Context Window，而是让每轮模型调用只看到：

```text
当前目标
+ 当前状态
+ 必要证据
+ 相关记忆
+ 可执行的下一步
```
