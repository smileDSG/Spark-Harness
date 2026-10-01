---
title: Open Source Harness 对比与 Spark Agent Loop 借鉴方案
date: 2026-09-25
status: research-complete
scope: agent_loop
evidence: public-design-review-plus-local-code-verification
---

# Open Source Harness 对比与 Spark Agent Loop 借鉴方案

## 1. 结论先行

OpenClaw、Pi Agent、OpenHands、SWE-agent 和 LangGraph 的共同价值，不在于提供一个应该直接替换当前项目的“更大 Agent 框架”，而在于它们把几个容易混在 `agent_loop.py` 里的概念拆开了：

1. Agent 决策和执行环境分开。
2. 一次工具调用有明确的 Action / Observation 契约。
3. 运行过程是事件流，可以暂停、恢复、回放和评测。
4. Session 不只是聊天历史，还包括运行状态、检查点、待处理输入和上下文压缩信息。
5. 工具能力有元数据和权限等级，不让模型直接拥有模糊的“万能执行权”。

当前项目已经有这些方向的局部基础，但它们还没有贯穿同一条稳定 Interface。最合理的路线是继续保留现有 direct / react / plan 主流程，先补结构化运行协议和恢复能力，再由评测决定是否需要更复杂的图编排或多 Agent。

## 2. 证据边界

### 2.1 本轮已核验

已从本地仓库核验：

- `agent_loop.py` 的动作状态机、受限 ReAct、计划执行、Reflection、Replan 和上下文裁剪。
- `schemas/run.py` 的 `ModeDecision`、`RunContext`、`RunResult`。
- `schemas/tool.py` 的 `ToolSpec`、`ToolCall`、`ToolResult`。
- `schemas/retrieval.py` 的 `ContextPack` 和可追溯 `SearchHit`。
- `runtime_context.py` 的父子上下文、预算事件和快照。
- `session_store.py` 的用户/助手历史与工具摘要存储。
- `tracer.py` 的请求汇总和工具事件旁路记录。
- `budget.py` 的 system/history/skill/retrieval/tool_result/output 类别。

### 2.2 外部资料边界

本轮尝试读取 GitHub 官方 raw URL 时遇到本机 SSL/网络限制，申请只读网络访问也超时。因此外部项目部分按“公开设计方向与稳定架构模式”整理，未把某个具体版本的源码细节标为已核验。后续联网后应优先复核官方仓库的当前目录和 API。

官方入口：

- [OpenClaw](https://github.com/openclaw/openclaw)
- [Pi monorepo](https://github.com/badlogic/pi-mono)
- [OpenHands](https://github.com/All-Hands-AI/OpenHands)
- [SWE-agent](https://github.com/SWE-agent/SWE-agent)
- [LangGraph](https://github.com/langchain-ai/langgraph)

## 3. 设计对比

| 项目 | 核心抽象 | Session / Context | Tool / Execution | Event / Recovery | 最值得借鉴的部分 | 不应直接照搬 |
|---|---|---|---|---|---|---|
| OpenClaw | 长驻 Gateway 驱动多个消息入口和 Agent 运行 | 会话、后台任务、记忆、Skill 与消息入口分层 | 能力由工具/Skill 暴露，运行时负责调度 | 适合持续运行、异步任务和跨消息恢复 | 把“长驻运行时”和“单次推理循环”分开 | 当前项目是本地笔记助手，不需要先做多渠道 Gateway 或完整后台系统 |
| Pi Agent | 低层 Agent 状态机 + 事件流；上层 coding agent 提供 session 和交互能力 | 会话历史、分支/压缩、用户 steering 和 follow-up | 工具、扩展和 Skill 通过明确注册点进入 Agent | 事件流可驱动终端/UI，并支持中断与继续 | 结构化事件、用户插话、压缩点和轻量核心 | 不直接引入另一套 Agent API；先复用当前 SSE 和 `agent_loop.run()` |
| OpenHands | Agent 产生 Action，Runtime 执行，返回 Observation | 状态和事件轨迹独立于模型实现 | 沙箱/工作区是 Runtime 责任，Agent 不直接掌管执行细节 | 轨迹可回放，执行失败可定位到 Action/Observation | Agent 与执行环境解耦、统一动作协议 | 当前不需要立即引入完整容器编排和远程 Runtime |
| SWE-agent | 面向软件任务的 Agent-Computer Interface | trajectory 是核心评测和复现材料 | 使用窄而稳定的软件操作工具，避免裸 shell 造成不可控性 | 每一步操作与环境反馈都可记录 | 窄工具、轨迹回放、任务基准和失败分类 | 当前是笔记/文件助手，工具集合不能照搬 SWE 的代码编辑语义 |
| LangGraph | 显式状态图和节点执行 | checkpoint、interrupt、human-in-loop、可恢复状态 | 节点通过状态读写协作，工具只是节点能力之一 | 图状态便于暂停、恢复和时间旅行 | 可序列化状态、检查点和中断协议 | 不要在没有 DAG/恢复需求证据时引入完整图框架 |

## 4. 对当前 Agent Loop 的帮助

### 4.1 从“模型返回字典”升级为 Action / Observation

当前 `_drive()` 在 `agent_loop.py:584` 附近直接处理模型返回的 `tool_calls`，再把工具字符串结果塞回消息。它可以工作，但控制器无法稳定区分：

- 模型想做什么；
- 工具是否真正执行；
- 失败是否可重试；
- 结果是否来自可信执行环境；
- 这次结果是否应进入下一步上下文、Session 或 trace。

建议把现有 `ToolCall` / `ToolResult` 扩展为内部统一协议：

```text
Action
  id, kind, tool, args, risk, requested_at

Observation
  action_id, ok, content, facts, evidence, error_kind, retryable,
  files_changed, commands_run, duration, environment
```

`agent_loop.py` 只消费协议，不再依赖工具返回文本中的关键词判断所有状态。现有 `ToolResult` 可以作为兼容输入，逐步增加字段。

收益：

- Reflection 能基于错误类型和证据判断，而不是只看字符串长度。
- Replan 能知道是计划前提改变，还是某个工具临时失败。
- Session 可以只存摘要和事实，避免回放原始工具输出。
- trace 可以完整记录一次动作的生命周期。

### 4.2 从聊天历史升级为可恢复 RunState

当前 `session_store.py` 保存 user/assistant 正文和 tool 摘要，这是正确的历史分工；但它不能单独恢复一个被中断的 plan：当前步骤、已完成步骤、预算、待审批动作、plan version 和 Reflection 结论没有完整落盘。

借鉴 Pi、OpenHands、LangGraph 的共同方向，新增一个可序列化的运行快照，最小字段为：

```text
run_id / session_id / status
goal / mode_decision
plan_version / steps / current_step_id
pending_action / pending_approval
last_observation / last_reflection
budget_snapshot / context_snapshot_id
created_at / updated_at
```

恢复时遵循：

1. 先加载快照并校验版本。
2. 只恢复未完成的状态，不自动重复已经确认的写操作。
3. 对 pending approval 进入 ASK_USER，而不是偷偷继续。
4. 对不可恢复的 Action 标记 failed，并把原因交给 Reflection。

### 4.3 从 trace 摘要升级为事件流

当前 `tracer.py` 已经区分 traces 和 trace_events，且观测失败不影响主流程。这是很好的旁路基础。下一步不是换掉 SQLite，而是统一事件类型和字段：

```text
run_started
mode_decided
plan_created / plan_changed
context_built / context_truncated
action_requested / action_started / observation_received
reflection_started / reflection_verdict
approval_requested / approval_resolved
checkpoint_saved / run_paused / run_resumed
run_finished / run_failed
```

每个事件至少带 `run_id`、`trace_id`、`parent_event_id`、`step_id`、`sequence`、`payload_summary`、`duration` 和 `tokens`。完整原文继续按隐私和预算策略裁剪。

这样可以实现：

- SSE 直接消费事件，而不从打印文本猜状态。
- 失败重放时只重放确定性 Action，不重复不可逆写入。
- 评测可以按事件统计重复调用、压缩、反思和人工介入。
- UI 可以展示“等待审批”“已暂停”“正在压缩”，而不是只显示一段最终答案。

### 4.4 从字符裁剪升级为 ContextPack + Compaction

当前 `_trim()` 和 `_history_block()` 已经在限制工具结果与历史，但主要按字符裁剪。`budget.py` 已经定义了按类别的预算，`schemas/retrieval.py` 也已经有 `ContextPack`，因此最自然的下一步是新建独立的 Context Assembly seam：

```text
ContextPack
  system
  history
  skill
  retrieval
  tool_results
  step_state
  output_budget
  truncation_report
```

压缩优先级：

1. 保留 system、当前目标、当前步骤和安全策略。
2. 保留最后一个 Action 的 Observation、错误事实和文件/行号证据。
3. 保留稳定摘要和未解决问题。
4. 删除重复成功结果、旧的自然语言过程和已完成步骤原文。
5. 仍超限时只保留结构化摘要，明确记录 `truncated=true`。

这能直接解决当前方案里已经识别的“大消息导致历史为空”和“工具结果全部变成省略标记”两个风险。

### 4.5 从工具花名册升级为 Capability Registry

当前 `tools.py` 已有注册表、路径沙箱和统一错误；`schemas/tool.py` 也说明未来需要 `kind / risk / approval`。借鉴 OpenClaw 的能力/Skill 分层、OpenHands 的 Runtime seam 和 SWE-agent 的窄工具思想，工具元数据至少应包含：

```text
name / description / parameters
kind: read | write | execute | external
risk: low | medium | high
approval: auto | ask | deny
workspace_scope / timeout / max_output
idempotency_key / retry_policy
```

`agent_loop.py` 只请求 Capability Registry 给出的工具集合；ApprovalGate 和 RuntimeToolAdapter 负责真正执行。这样写入确认、命令限制和外部系统错误不需要继续堆进主循环。

### 4.6 用户 steering 与 follow-up

Pi 类 Agent 的一个重要交互启发是：运行中的用户输入不一定要等本轮完全结束。对当前 Web/SSE 链路，后续可以增加两个明确入口：

- `steer`：改变当前步骤约束，例如“不要修改文件，只分析”。
- `follow_up`：当前运行结束后排队执行的新请求。

第一版不做并发写入。所有 steering 都在下一个 Action 边界生效，并写入事件流；如果已有不可逆 Action 正在执行，则先完成或取消，再进入新状态。

## 5. 对比当前实现后的优先级

### P0：现在就做

1. 定义 `Action` / `Observation` 内部契约，兼容当前 `ToolCall` / `ToolResult`。
2. 统一 trace/SSE 事件类型，至少覆盖 mode、plan、tool、reflect、replan、finish。
3. 将 `AgentState` 做成可序列化的 `RunState`，保存 plan version、current step、pending approval 和 last observation。
4. 把 `ContextPack` 从检索结果包扩展为完整 Prompt Assembly 输出，或新增 `PromptContextPack` 避免语义冲突。

### P1：完成 P0 后做

1. `Capability Registry`：工具风险、审批、超时、输出预算。
2. Session checkpoint：暂停、恢复、用户回答审批、进程重启后续跑。
3. 轨迹回放器：对确定性假模型重放 Action，验证状态机不重复写。
4. ReflectionVerdict：加入检查维度、evidence、error_kind、next_action、confidence。

### P2：有评测证据再做

1. `depends_on` 和 DAG 校验。
2. 仅只读、无共享写目标步骤的并行。
3. 独立 Critic 或多 Agent。
4. 长驻 Gateway、后台心跳和跨渠道任务。

## 6. 不建议照搬的部分

- 不直接替换当前 `agent_loop.py` 为 OpenClaw/Pi/OpenHands 的运行时。项目目标、工具边界和部署规模不同。
- 不因为 OpenHands/SWE-agent 有沙箱就马上引入容器；当前文件工具已经有工作区边界，先把 Action/Observation 和审批做完整。
- 不因为 LangGraph 支持图就把每一步改成图节点；先确认当前计划任务确实需要暂停/恢复、分支和 DAG。
- 不把 OpenClaw 的长驻、多渠道、心跳、后台任务带进一次请求内循环。
- 不把 Skill、RAG、Reflection、Session 当成一个“记忆模块”。它们分别解决能力编排、知识召回、质量检查和运行历史。

## 7. 实施顺序与文件落点

| 阶段 | 文件/模块 | 具体改造 | 验收 |
|---|---|---|---|
| 1 | `schemas/tool.py`, `contracts.py` | Action/Observation 兼容契约 | 旧工具测试全绿；新对象可 JSON 序列化 |
| 2 | `agent_loop.py` | `_drive()` 将工具调用转成 Action，执行后归一化 Observation | 成功、失败、非法 JSON、重复调用的状态机测试 |
| 3 | `tracer.py`, `agent_stream.py` | 统一事件枚举和序列号 | SSE 与 trace 事件顺序一致 |
| 4 | `runtime_context.py`, `session_store.py` | RunState 快照、保存、恢复、版本校验 | 中断后从当前步骤继续；审批不重复执行 |
| 5 | 新 `prompt_context.py` 或 `prompt_builder.py` | ContextPack 分段、预算、压缩报告 | 超长历史/工具结果仍保留当前目标和最后证据 |
| 6 | `tools.py`, `schemas/approval.py` | Capability metadata、ApprovalGate、幂等键 | 读自动、写询问、危险拒绝；重放不重复写 |
| 7 | `eval_runner.py`, `tracer.py` | trajectory replay 和范式基线 | 能比较 react-only、plan+reflect、plan-no-reflect |

## 8. 验收矩阵

### 确定性单元测试

- Action 参数非法时生成明确 Observation，不抛出未捕获异常。
- Observation 的 `retryable`、`error_kind` 和 `files_changed` 不因文本格式变化而丢失。
- ContextPack 在 token/字符超限时保留 system、goal、current step 和最后错误证据。
- RunState 快照可以序列化、反序列化和版本校验。
- trace event sequence 单调递增，旁路写失败不影响主流程。

### 状态机测试

- 工具失败 -> 可重试 Observation -> 当前步骤重试；不可重试错误 -> Reflection/ASK_USER。
- 运行中断 -> checkpoint -> resume，不重复已经成功的写操作。
- 计划变化 -> `plan_changed` -> 只执行新步骤，不重放旧步骤。
- 用户 steering 在 Action 边界生效，不插入已在执行的不可逆操作。

### 轨迹与评测

- 同一假模型轨迹可以重放并得到同样的状态结论。
- 比较三种模式：ReAct only、Plan + Reflection、Plan without Reflection。
- 记录完成度、证据覆盖、工具错误、重复调用、tokens、耗时、反思和人工介入。
- 真实模型服务未启动时，只报告确定性测试，不把假模型轨迹当成真实模型集成结果。

## 9. 最小下一步

下一次代码切片建议只做 **Action / Observation + 事件归一化**：

1. 扩展 `schemas/tool.py`，保留旧字段。
2. 在 `agent_loop.py` 增加一个纯函数，把当前 `tool_call` 和字符串结果转成 Observation。
3. 不改变工具执行逻辑、不改变 `run()` 返回形状。
4. 新增成功、工具错误、非法 JSON、长结果、重复调用五类测试。
5. 再决定是否进入 RunState checkpoint。

这一步能直接吸收 OpenHands/SWE-agent 的核心工程收益，同时风险小、可回滚、容易用现有测试证明。

