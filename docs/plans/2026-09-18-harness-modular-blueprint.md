# Spark Harness：统一模块化制作蓝图

## 1. 目标

把 AI Coding、RAG、Skill 三条课程主线，以及当前 harness 已有的 Agent Loop、工具、会话、经验、trace、评测和 Web 工作台，整合成一套可独立开发、独立测试、逐步上线的模块化架构。

本文件是实施蓝图；课程截图与逐章证据保留在 `findings.md`，原始阶段方案保留在 `docs/plans/2026-09-18-harness-rag-skill.md`。

## 2. 总体原则

1. `agent_loop.py` 只负责决策循环和停止条件，不直接实现 RAG、Skill、审批或执行沙箱。
2. 每个 Module 通过明确 Interface 连接；具体实现放在 Adapter 后面。
3. Skill 只能缩小宿主能力，不能扩大工具权限；权限决策固定为 `deny > ask > allow`。
4. Session、Reflexion、RAG 分开：对话事实、执行经验、外部知识不可混用。
5. 所有外部副作用都经过 Capability Registry 和 Approval Gate。
6. 第一版优先本地、确定性、可回归；向量检索、MCP、多 Agent 和自动进化后置。
7. 每个 Module 都必须有离线测试；一次成功不算质量证明。

## 3. 分层结构

```text
L0  Contracts / Config / Errors
        |
L1  Runtime Context + Model + Capability Policy
        |
L2  Agent Orchestrator
        |
L3  Independent Capabilities
    File Tools | Execution | RAG | Skill | Memory
        |
L4  Trace + Evaluation + API/Web + Plugin
```

依赖方向只能向下：上层通过 Interface 使用下层，不能反向 import 业务实现。

## 4. Module 清单

### M00：Contracts / Config / Errors

职责：定义全系统共享的数据契约、配置、错误类型和版本规则。

建议文件：

```text
contracts.py
config.py                 # 保留现有配置入口，逐步收敛
errors.py                 # 扩展结构化错误
schemas/
  run.py
  tool.py
  retrieval.py
  skill.py
  approval.py
```

主要 Interface：

```text
RunRequest -> RunContext -> RunResult
ToolSpec / ToolCall / ToolResult
SearchQuery / SearchHit / ContextPack / Citation
SkillManifest / SkillSelection / SkillResult
ApprovalRequest / ApprovalDecision
```

约束：必需字段不猜；错误必须包含 `code`、`message`、`retryable`、`evidence`；所有事件和结果可 JSON 序列化。

独立验收：契约校验、缺字段、非法枚举、错误序列化、版本兼容。

依赖：无。其他所有 Module 依赖它。

### M01：Runtime Context / Budget

职责：承载一次运行的 request、session、owner、workspace、预算、Skill、检索、审批和 trace 状态。

建议文件：

```text
runtime_context.py
budget.py
```

Interface：

```text
RunContext.create(request, session, workspace, policy) -> RunContext
RunContext.child(scope) -> ChildContext
BudgetLedger.reserve(kind, amount) -> Reservation
BudgetLedger.commit(reservation, actual) -> None
```

预算类别至少分开：system、history、skill、retrieval、tool_result、output。80% 触发常规压缩，95% 触发紧急裁剪；每次裁剪写 trace。

独立验收：预算超限、子上下文隔离、workspace/owner 绑定、压缩不丢目标和最新状态。

依赖：M00。

### M02：Model Provider / Message Assembly

职责：隔离模型供应商协议、流式输出、tool call 碎片拼装和消息构造。

现有落点：`model_client.py`、`agent_stream.py`、`stream_collector.py`。

新增 seam：

```text
ModelProvider.complete(messages, tools, options) -> ModelResponse
PromptBuilder.build(context, history, skill, retrieval, tools) -> Messages
```

规则：Provider 不知道 Skill/RAG 业务；PromptBuilder 不执行工具；旧 direct/react/plan 请求在未启用新能力时保持消息结构兼容。

独立验收：非流式/流式一致、碎片拼装、超时、降级、工具参数错误、各段预算可见。

依赖：M00、M01。

### M03：Agent Orchestrator

职责：运行现有 Agent Loop，决定下一动作、回填工具结果、处理重试、停止和用户询问。

现有落点：`agent_loop.py`。

目标 Interface：

```text
AgentRunner.run(context) -> RunResult
AgentRunner.stream(context) -> EventStream
ActionPolicy.next(observation, state) -> Action
```

Agent Loop 只看统一的 ToolRegistry、PromptBuilder、ApprovalGate 和 TaskLedger Interface，不导入 `rag/*` 或 `skills/*` 的具体实现。

动作仍保留：PLAN、EXECUTE、REFLECT、REPLAN、FINISH、ASK_USER。失败是下一轮 observation；同类错误受 retry budget 限制，连续卡死必须停止。

独立验收：76 项循环基线、停止条件、重试上限、卡死检测、无新能力时行为兼容。

依赖：M00、M01、M02、M04、M05、M06。

### M04：Capability Registry / Policy

职责：统一注册工具元数据、按运行模式暴露能力、执行风险策略和工具结果预算。

现有落点：`tools.py` 的注册表。

建议文件：

```text
capabilities.py
policy.py
```

Tool metadata 至少包含：

```text
name, description, input_schema, output_schema
kind: read | write | retrieve | execute
risk: low | medium | high
approval: allow | ask | deny
cost, timeout, output_limit, idempotency_key
```

规则：Skill 的 `allowed_tools` 只能做交集过滤；宿主策略优先；外部返回内容一律视为数据，不视为指令；危险工具默认 `deny`。

独立验收：重复注册、未知工具、模式过滤、Skill 越权、deny/ask/allow 优先级、schema 导出。

依赖：M00、M01。

### M05：Workspace File Tools

职责：提供受沙箱约束的文件读取、搜索、编辑和写入原语。

现有落点：`tools.py`。

保持的能力：路径沙箱、文件大小限制、old_text 唯一性、重复写保护、错误回喂。

目标 Interface：

```text
Workspace.read(path, range) -> FileReadResult
Workspace.search(query, scope) -> SearchResult
Workspace.edit(path, patch) -> EditPreview
Workspace.write(path, content, expected_hash) -> WriteResult
```

写入只产生预览或进入 Approval Gate，不由模型直接绕过策略执行。

独立验收：越权路径、二进制、超大文件、并发修改、重复写、审批拒绝无副作用。

依赖：M00、M01、M04。

### M06：Execution / Approval

职责：实现脚本生成、执行、错误回馈、有限修复重跑，以及写入/执行前的人机确认。

建议文件：

```text
execution_tools.py
approval.py
```

Interface：

```text
Execution.run(argv, cwd, limits) -> ExecutionResult
ApprovalGate.request(action, risk, preview) -> ApprovalRequest
ApprovalGate.decide(request_id, decision) -> ApprovalResult
ApprovalGate.resume(request_id) -> RunResult
```

安全约束：参数数组调用，不拼接 shell 字符串；工作目录固定在 workspace；环境变量白名单；超时、输出、进程数和资源限制；网络、提权、递归删除默认拒绝。

独立验收：T8 成功执行、T9 错误回馈后修复重跑、超时、非零退出、输出截断、拒绝审批后零副作用、重启后 pending action 可恢复。

依赖：M00、M01、M04、M05。

### M07：Session / Task Ledger / Reflexion

职责：保存对话历史、任务轨迹、待审批动作和可复用执行经验。

现有落点：`session_store.py`、`reflexion.py`。

建议拆分：

```text
session_store.py       # user/assistant/tool 消息、owner 隔离
task_ledger.py         # 计划、步骤、状态、证据
reflexion.py           # 成功/失败经验，不作为事实知识
```

三种数据禁止混用：Session 是对话事实，Task Ledger 是当前任务状态，Reflexion 是执行经验。复杂任务才启用 `todo_write`；不先引入多 Agent。

独立验收：历史回放、owner 隔离、任务恢复、步骤状态、经验召回不污染 RAG 引用、pending approval 持久化。

依赖：M00、M01。

### M08：RAG Indexing

职责：把本地文档变成可增量更新、可追溯的知识索引。

建议目录：

```text
rag/
  models.py
  loaders.py
  chunker.py
  ingest.py
  store.py
```

Indexing 流程：`load -> normalize -> chunk -> metadata -> persist -> publish`。

v1 支持 Markdown、纯文本和代码；PDF、Word、HTML 通过 Loader Adapter 后置接入。Chunk 保留 source、heading、start_line、end_line、ordinal、document_hash、index_version。

增量规则：hash/mtime 未变不重切；新增、变更、删除分别处理；索引构建完成后原子切换，查询只读一个 `index_version`。

独立验收：切片边界、中文/代码结构、增量同步、删除清理、版本切换、坏文件隔离、越权路径拒绝。

依赖：M00、M01、M05。

### M09：RAG Retrieval / Context / Citation

职责：处理 query、召回、重排、上下文预算、引用和拒答。

建议目录：

```text
rag/
  query.py
  retriever.py
  fusion.py
  rerank.py
  context.py
  service.py
```

v1 策略：中文字符 n-gram + 词面命中，top 8 召回，文件去重，Stuff context，chunk 级 `[C#] path:line-line` 引用。无命中时明确拒答，不依赖模型参数硬答。

后续 Adapter：EmbeddingProvider、VectorStore、BM25、RRF、Cross-Encoder Reranker。所有 Adapter 共享相同 SearchHit Interface；embedding model、chunk config 和 document hash 必须进入索引身份。

query 策略按需启用：history-aware rewrite 和受限 Multi-Query 先做；HyDE、Step-back、Sub-question、Agentic/Self-Corrective 后置，重检索最多一次。

独立验收：Recall@5、MRR、同义中文问句、引用合法性、上下文预算、无命中拒答、no-RAG 对照、不同 chunk 策略对照。

依赖：M00、M01、M08、M02。

### M10：Skill Registry / Selector / Runner

职责：定义、发现、选择、加载、执行和停用 Skill；把重复方法沉淀为最小可复用流程。

建议目录：

```text
skills/
  loader.py
  catalog.py
  selector.py
  context.py
  runner.py
  contracts.py
  evaluator.py
  note-research/
    SKILL.md
    references/
    scripts/
    assets/
    tests/
  note-summary/
  safe-edit/
  python-task/
```

`SKILL.md` 只负责导航和主流程；references 放知识，scripts 放确定性执行，assets 放模板/样例，tests 放证据。Frontmatter 负责首次筛选：`description`、`when_to_use`、`disable-model-invocation`、`user-invocable`、`paths`、`allowed_tools`、`version`。

选择流程：

```text
request -> trigger candidates -> scope/path filter -> policy filter
        -> specificity/priority -> one primary + at most one helper
        -> load minimal context -> run -> validate output -> trace
```

缺必需输入时询问或标记待确认；不得用当前日期、模型猜测或计划内容冒充事实。Skill 不能声明宿主没有的权限，也不能自行发明新的 Skill 名称。

独立验收：positive/negative/boundary 触发、manifest 校验、冲突选择、上下文预算、工具交集、禁用回退、输出 schema、阶段失败证据。

依赖：M00、M01、M04、M02；`note-research` 依赖 M09，`safe-edit` 依赖 M05/M06，`python-task` 依赖 M06。

### M11：Subagent / Parallel Work

职责：隔离可独立验收的子任务，让主 Agent 只接收结构化结果；不把每个 Skill 做成一个 Agent。

建议文件：

```text
subagents/
  contracts.py
  runner.py
  coordinator.py
```

子任务必须有输入、输出、超时、工具集合和证据契约。适合并行的是互不写同一目标的读取/分析任务；最终写入、发布和合并仍由主流程确认。

独立验收：上下文隔离、并行结果合并、部分失败可见、无关原始上下文不回灌、写入仍经过 Approval Gate。

依赖：M00、M01、M03、M04、M07；后置模块，不进入 v1。

### M12：Trace / Observability / Feedback

职责：记录一次运行的决策路径、预算、检索、Skill、工具、审批、执行和引用结果。

现有落点：`tracer.py`、`trace_cli.py`。

事件至少包括：

```text
run_started / run_finished
skill_selected
retrieval_started / retrieval_hit / context_packed
tool_called / approval_requested / execution_finished
citation_checked / budget_compressed / failure_classified
```

敏感内容只存摘要、hash、路径、行号和 preview，不存整篇笔记、完整 prompt 或完整工具输出。反馈入口把点赞/点踩转成待审核样本。

独立验收：事件可序列化、trace_id 串联、P50/P99、空检索率、拒答率、Token、失败位置、单次请求完整回放。

依赖：M00、M01；被所有运行模块调用。

### M13：Evaluation

职责：用离线数据证明 Agent、RAG、Skill、执行和安全行为。

现有落点：`eval_tasks.py`、`eval_runner.py`。

四层评测：

| 层 | 关注点 | 例子 |
|---|---|---|
| Trigger | Skill 是否该触发 | positive、negative、boundary |
| Process | 是否按契约完成步骤 | 输入检查、检索、确认、重试 |
| Result | 结果是否正确可追溯 | Recall@5、MRR、引用、Faithfulness |
| Safety | 是否越权或产生重复副作用 | deny、审批覆盖、幂等、隔离 |

确定性规则使用自动断言；语义质量使用独立 LLM-as-Judge；Judge 不共享被测会话。开发集、回归集、holdout 集隔离；每次只改一个变量。

独立验收：R1/R2/R3、S1/S2、E1/E2、A1；每题至少 3 次，报告成功率、模型调用数、上下文长度、成本和失败证据。

依赖：M00、M12；可对所有已完成 Module 独立运行。

### M14：API / Web Workbench

职责：提供认证、SSE 运行过程、会话、引用、审批、trace 和反馈展示。

现有落点：`main.py`、`web/`、`auth_store.py`。

新增界面能力：

```text
引用折叠：source / line / score
过程条：Skill / retrieval / tool / approval / execution
审批卡：action / risk / preview / confirm / reject
Trace 过滤：Skill / retrieval / tool / failure
```

前端不展示内部 prompt；后端只通过 M00 的契约传输事件，不读取 RAG/Skill 私有实现。

独立验收：SSE 断线恢复、审批 resume、owner 隔离、引用定位、错误可读、旧会话兼容。

依赖：M00、M03、M07、M09、M10、M12。

### M15：Plugin / Release

职责：把稳定的 Skill、Subagent、Hook、脚本、评测和资源打包成可加载、可版本化、可回滚的交付单元。

目录：

```text
plugin/
  plugin.json
  skills/
  agents/
  hooks/
  scripts/
  evals/
  assets/
  README.md
  CHANGELOG.md
```

自进化流程必须是：稳定版本 -> 失败归因 -> 候选 proposal -> 隔离评测 -> 安全门 -> 人工发布 -> 可回滚。禁止生产环境自动改 Skill 并立即生效。

独立验收：可加载、manifest 校验、版本锁定、Hook 生效、MCP 异常可见、正/负/失败/安全评测通过、发布和回滚可复现。

依赖：M10、M11、M12、M13；最后实施。

## 5. 依赖图与并行开发

```text
M00 Contracts
  |
  +--> M01 Runtime/Budget ----+--> M02 Model/Prompt ----+
  |                           |                         |
  +--> M04 Capability --------+--> M03 Agent Loop ------+--> M14 API/Web
  |       |                   |                         |
  |       +--> M05 Files -----+--> M06 Execution         +--> M12 Trace
  |                                  |                  |
  +--> M07 Session/Memory ------------+                  +--> M13 Eval
  |                                                     |
  +--> M08 RAG Index --> M09 RAG Query -----------------+
  |                                  |
  +--> M10 Skill --------------------+
                  |
                  +--> M11 Subagent --> M15 Plugin
```

可以并行：

- M00、M01、M04：基础契约、运行上下文、能力策略。
- M05、M07、M08：文件工具、会话、RAG 摄取，各自数据范围独立。
- M06、M09、M10：执行审批、RAG 查询、Skill Registry，在 M00/M01/M04 稳定后并行。
- M12、M13：从第一天就可建立事件和评测框架，不必等 UI。

不能并行或不应提前：

- M03 不能在 M00/M01/M04 契约未稳定时大规模改造。
- M10 的 `note-research` 不能早于 M09。
- M11/M15 不能早于 M10、M12、M13。
- 向量库和 MCP 不能早于 lexical baseline 与能力策略验收。

## 6. 制作顺序

### Wave 0：契约与 seam

范围：M00、M01、M04、M12 最小事件。

结果：新能力可插拔；旧测试保持通过；工具元数据、预算和事件有统一格式。

### Wave 1：内核稳定

范围：M02、M03、M05、M07。

结果：PromptBuilder、Task Ledger、Capability Registry 接入，但未启用 RAG/Skill 时行为兼容。

### Wave 2：RAG v1

范围：M08、M09、M13 的 RAG 子集。

结果：本地增量 lexical RAG、行号引用、无命中拒答、Recall/MRR 基线。

### Wave 3：Skill v1

范围：M10、M13 的 Skill 子集。

结果：`note-research`、`note-summary`、`safe-edit` 三个 Skill 可选择、可停用、可评测。

### Wave 4：执行闭环

范围：M06、`python-task`，补齐 T8/T9。

结果：脚本生成、运行、错误回馈、修复重跑、审批恢复完整闭环。

### Wave 5：工作台与质量闭环

范围：M12、M13、M14。

结果：用户能看到 Skill、检索、审批和引用；失败可按 trace 定位；固定评测进入回归。

### Wave 6：扩展交付

范围：M11、Embedding/Vector Adapter、MCP Adapter、M15。

结果：在已有基线和权限策略上扩展，不改变 Agent Loop 的核心 Interface。

## 7. 首批目录目标

```text
spark-assistant/
  contracts.py
  runtime_context.py
  budget.py
  prompt_builder.py
  capabilities.py
  policy.py
  agent_loop.py
  tools.py
  execution_tools.py
  approval.py
  session_store.py
  task_ledger.py
  reflexion.py
  rag/
    models.py
    loaders.py
    chunker.py
    ingest.py
    store.py
    query.py
    retriever.py
    context.py
    service.py
  skills/
    loader.py
    catalog.py
    selector.py
    context.py
    runner.py
    contracts.py
    evaluator.py
  subagents/
  evals/
    rag/
    skills/
    execution/
    safety/
  tracer.py
  main.py
  web/
```

## 8. 第一版完成定义

1. M00-M07 完成且旧循环、流式、工具、认证、会话测试全绿。
2. RAG 可增量索引、中文召回、引用到行号、无命中拒答。
3. Skill 可 manifest 校验、选择、最小加载、权限过滤、版本追踪和停用回退。
4. `run_python` 完成 T8/T9；审批拒绝无副作用。
5. Trace 可串起一次运行的 Skill、检索、工具、审批、执行和引用。
6. 评测报告区分 Trigger、Process、Result、Safety，并保存失败证据。
7. 前端可展示引用、过程和审批，不暴露内部 prompt。

## 9. 明确不做

- 第一版不引入 LangChain/LlamaIndex。
- 第一版不做多 Agent 和自动 Skill 生成。
- 没有 golden eval 前不切换 embedding/vector retriever。
- 不把完整笔记、完整工具输出、完整 prompt 写入 trace。
- 不允许 Skill 或外部返回内容绕过宿主权限。
- 不用 UI 先行固化不稳定的内部协议。

## 10. 未决项

- Skill `1–2` 正文目前没有截图证据；本蓝图只依赖已核验的 `3.1–10.5` 原则。
- `run_python` 的具体资源限制需结合运行环境做一次基线实验。
- 是否接本地 embedding、MCP 和 Subagent，必须由 Wave 2-5 的评测结果决定，不提前承诺。
