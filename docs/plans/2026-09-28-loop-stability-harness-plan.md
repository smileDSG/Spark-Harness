---
title: 循环稳定性与 Harness 治理方案
date: 2026-09-28
status: implemented
scope: agent-loop
source: https://xiaolinnote.com/ai/agent/20_loop_stability.html
related_sources:
  - https://xiaolinnote.com/ai/tools/1_function_calling.html
  - https://xiaolinnote.com/ai/tools/17_tool_routing.html
  - https://xiaolinnote.com/ai/tools/18_tool_reliability.html
---

# 循环稳定性与 Harness 治理方案

## 1. 结论先行

这篇文章对当前 Harness 有直接帮助，但不是让它再加一个“最大步数”。它真正提供的是一套判断框架：

> 工具动作重复只是预警；只有动作、结果和任务状态都长期没有向完成标准推进，才应该判为无进展循环。

当前 Harness 已经有 exact-repeat 检测、动作数 guard、预算止损、结构化 ToolObservation、Replan、Checkpoint 和 Trace。本轮已把这些能力合成为可回放的 `ProgressSignal`，并接入 `_drive()` 的标准事件流；后续只需在此基础上深化 PlanStep/Replan 约束和轨迹阈值评测。

方案先于代码落盘；后续实施结果记录在第 14 节，前面的差距表保留为实施前基线。

## 2. 当前实现与文章的差距

| 文章关注点 | 当前实现 | 判断 |
|---|---|---|
| 动作重复 | `_same_call_twice()` 比较相邻轮次工具名和原始参数字符串 | 有保险丝，但不规范化参数，也不跨步骤观察 |
| 结果是否变化 | `ToolObservation.summary`、`ok`、`error_kind`、`retryable` | 有字段，但没有通用 digest 和前后 diff |
| 任务状态是否推进 | `Step.status/result`、`RunState`、`state_version` | 有存储，没有统一语义增量 |
| 完成标准 | `RunState.core_intent.success_criteria` 有默认值；计划主要是字符串 goal | 太泛，Checker 无法稳定验收 |
| 错误分流 | 有 `error_kind/retryable`，Reflection 有 `retry/replan/ask_user` | 能表达，尚未由统一策略消费 |
| Replan 避免旧路 | 只对已完成步骤做目标文本去重 | 未记录“已证明无效的路径” |
| Checkpoint/副作用 | `action_id`、`operation_id`、已完成动作和 pending effect | 能防恢复重放，不等于无进展检测 |
| Trace | 有标准事件、tool trace、预算和预览 | 缺 progress/loop verdict，难以按原因统计 |

## 3. 目标与非目标

### 目标

1. 区分合法重复、临时错误重试、重复失败、参数变化但无进展、真正的路径震荡。
2. 让每次判断都有结构化理由：动作指纹、观察摘要、状态差分、预算和路由决定。
3. 保留现有 direct/react/plan、Reflection、Replan、Checkpoint、`run()` 返回和前端兼容性。
4. 用离线轨迹回放校准阈值，避免把深度研究或分页任务误判为死循环。

### 非目标

- 本阶段不引入 Multi-Agent，也不为当前单 Agent 虚构 Handoff 图。
- 不直接把 `MAX_SAME_CALL` 改大或改小。
- 不把所有重复动作都强制终止。
- 不把网页文章中的示例阈值当作生产配置。

## 4. 建议的目标结构

```text
ToolCall
  -> canonical action fingerprint
  -> ToolObservation
  -> observation digest / error class
  -> semantic state snapshot
  -> ProgressSignal
  -> Retry / Alternative / Replan / Pause / Finish
  -> RunEvent + Trace + Checkpoint
```

### 4.1 `ProgressSignal` 契约

建议新增 `schemas/progress.py`，先做最小可序列化契约：

- `action_fingerprint`：工具名 + 规范化参数 + 当前 step/plan version 的稳定哈希。
- `observation_digest`：`ok/error_kind/retryable/summary/facts/evidence/files_changed/effect_status` 的稳定摘要；不把完整工具结果塞进状态。
- `state_delta`：新增完成步骤、新增 evidence、待办数量变化、当前 step 变化、阻塞原因变化、关键字段变化。
- `classification`：`progress`、`repeat_with_progress`、`retryable_failure`、`no_progress`、`oscillation`、`checkpoint_replay`。
- `streak`：同一分类在当前任务内的连续次数。
- `reason`：给 Trace 和最终停止原因使用的短理由。

`state_version` 只能作为并发/恢复版本，不能直接当作“任务有进展”；否则每次写 checkpoint 都会制造假进展。

### 4.2 规范化与差分

- JSON 参数按 key 排序、统一空白、稳定处理缺省值；参数键顺序和搜索词空格变化不应制造假动作。
- 结果比较优先用结构化字段；文本只比较短摘要或摘要哈希，避免把隐私和大结果写进 Trace。
- 文件工具沿用当前 `file_effect` 和 sha256；检索工具以后可增加 cursor/page、hit IDs、evidence IDs 等增量字段。
- 状态快照只放可判断的结论：步骤状态、已完成 action IDs、evidence keys、unresolved、当前子任务和副作用状态。

## 5. 分阶段实施

### P0：把进展信号做成纯函数

修改：`schemas/progress.py`、`schemas/__init__.py`、`contracts.py`、`agent_loop.py`、新增 `test_progress.py`。

工作内容：

1. 实现 `canonicalize_args()`、`action_fingerprint()`、`observation_digest()`。
2. 实现前后状态快照与 `diff_progress()`。
3. 把现有 exact-repeat 检测保留为最后一道保险，但先由新函数给出信号。
4. 明确 `checkpoint_replay` 不算新的失败，也不重复执行副作用。

验收：

- 同一 JSON 参数换 key 顺序/空白后指纹相同。
- 分页参数或 cursor 变化且 evidence 增加时判 `repeat_with_progress`，不能判死循环。
- 同动作返回可重试的文件锁/限流错误时判 `retryable_failure`。
- 相同不可重试错误重复出现且状态无变化时判 `no_progress`。

### P0：把信号接入 `_drive()` 与现有错误策略

修改：`agent_loop.py`、`test_loop.py`、必要时 `errors.py`。

工作内容：

- 统一记录每次 action、observation、状态差分和信号。
- 只有 `retryable_failure` 且未超出该 action/error 的 retry budget 才允许原路重试。
- 参数错误、权限错误、路径越界、资源不存在不原样重试；交给换参数、换工具、ASK_USER 或收口。
- 参数略有变化但没有新证据、没有完成步骤、没有缩小 unresolved 时，进入 `no_progress`，再决定 alternative 或 replan。
- 原有 `MAX_SAME_CALL` 保留为快速保险丝，避免新判断自身失效时无限调用。

验收：

- 限流/文件锁的一次合法重试不会被 exact-repeat 误杀。
- 同一失败动作超过 retry budget 后停止，Trace 中有明确分类。
- “搜索词每次改一点但结果为空”最终能停止或换路径，而不是只因参数不同一直运行。

### P1：让计划和 Replan 真正携带完成标准

修改：`agent_loop.py`、`schemas/plan.py`、`run_state.py`、`test_loop.py`、`test_run_state.py`。

工作内容：

- 扩展计划输出，使每步可选地带 `acceptance_criteria`、预期 evidence 和失败出口。
- 把 `ToolObservation` 中可验证的 facts/evidence/errors 写回当前 `PlanStep`。
- 实际维护 `retry_count`、`unresolved`，而不是只维护 `result` 字符串。
- Replan prompt 增加“已尝试但无效的动作/路径”和当前缺口；禁止只改写原步骤名称后重复执行。
- 将 Reflection 的 `next_action` 与 `ProgressSignal` 对齐：`retry` 受 retry budget 约束，`replan` 必须有新缺口或替代路径。

验收：

- 计划步骤能回答“完成了吗、依据是什么、还缺什么”。
- Replan 生成与已证明失败路径等价的步骤时被过滤或转为停止/询问。
- 正常的“执行 -> 检查 -> 修改 -> 再检查”只要状态变化，不能误判为震荡。

### P1：补标准事件与 Trace 统计

修改：`schemas/event.py`、`run_events.py`、`tracer.py`、`trace_cli.py`、`test_run_events.py`。

工作内容：

- 增加 `progress_evaluated` 和 `loop_decision` 事件，携带 classification、streak、state_delta、reason、budget snapshot。
- `run_finished` 的 payload/结果补充终止分类；保留旧的 `loop_detected` 和 `stopped_by`。
- Trace 仍只保存摘要和哈希，不保存完整敏感工具结果。
- 增加按 `no_progress/retryable_failure/oscillation/budget_guard` 统计的查询能力。

验收：

- SSE、Trace、离线回放看到同一 action_id、sequence 和 progress verdict。
- 观测旁路失败不影响主循环。
- 单次运行可以解释“为什么继续、为什么换路、为什么停止”。

### P2：轨迹回放与阈值校准

新增建议：`tests/fixtures/loop_stability/`、`eval_loop_stability.py`、对应测试和报告。

固定五类轨迹：

1. 分页搜索：同一工具，页码/evidence 持续增加。
2. 临时限流：相同动作，错误可重试，退避后成功。
3. 永久错误：相同不可重试错误，必须停止或询问。
4. 伪变化：搜索词每次变化，但结果、状态和 evidence 都不变。
5. 计划震荡：A -> B -> A；分别测试有状态变化和无状态变化两种版本。

恢复专项再加入：checkpoint replay、已知副作用、未知副作用确认和跨进程 CAS。

指标：误杀率、漏检率、平均浪费 tool calls、平均额外 token、停止原因可解释率、恢复后副作用重复率。阈值由这些轨迹校准，不由文章示例直接决定。

## 6. 优先级与依赖

```text
P0 ProgressSignal
  -> P0 _drive 分流
  -> P1 PlanStep / Replan 约束
  -> P1 Event / Trace 统计
  -> P2 轨迹评测和阈值校准
```

先做纯函数和确定性测试，再接入运行时；每个垂直切片完成后停止并报告，避免循环治理本身引入新的隐式循环。

## 7. 风险与决策

- 风险：把相同工具调用误判为循环。决策：动作指纹只预警，必须叠加 observation 和 semantic state delta。
- 风险：把 state_version 当作业务进展。决策：单独定义语义快照，版本号只服务 CAS/恢复。
- 风险：工具层、模型层、控制层各自重试。决策：保留一个统一 retry budget，由调度层消费 `retryable`。
- 风险：Plan/Replan 只改文字不改路径。决策：持久化失败路径摘要和 observation digest，并在回放中断言不重复。
- 风险：无进展检测泄漏大段工具结果。决策：Trace 使用摘要/哈希/结构化字段，原始正文仍只在当前模型上下文按预算使用。
- 风险：当前系统没有 Multi-Agent handoff。决策：本期只定义未来事件/接口边界，不实现虚假的 Agent 调用图。

## 8. 完成定义

- 五类固定轨迹全部有确定性测试。
- 旧 `test_loop.py`、RunState、Checkpoint、Event/Trace 回归保持通过。
- 正常分页、限流重试、检查后修改不被误杀；永久错误、无证据伪变化和无状态 Replan 环能止损。
- 每次停止都能从 `stopped_by + loop_decision + trace` 解释原因。
- 方案验证前不调整生产阈值，不把实验结果写成泛化性能结论。

## 9. LLM 工具调用专题对 Harness 的补充

小林 Note 的工具调用专题中，真正对当前 Harness 有直接帮助的是 Function Calling、Tool Routing 和工具调用容错三部分。它们不是重做 Agent Loop 或 Context 的理由，而是为下一阶段的执行边界、错误协议和恢复规则提供验收标准。

### 9.1 Function Calling：模型决策，宿主执行

来源：

- [1. 什么是 Function Calling](https://xiaolinnote.com/ai/tools/1_function_calling.html)

需要保留的原则：

```text
provider tool_calls
  -> ToolAction
  -> 宿主校验/授权/执行
  -> ToolObservation
  -> 通过 tool_call_id 回填模型
```

当前 `_drive()` 已经有基本闭环：能接收 `tool_calls`、保留 `tool_call_id`、生成 `ToolAction`、生成 `ToolObservation`，并把结果继续放回上下文。当前仍有三个缺口：

- 参数只校验了 JSON 对象，尚未完整执行 JSON Schema、业务约束和权限校验。
- 同一轮返回多个工具调用时，当前执行路径仍是串行循环，没有区分可并行只读动作和有依赖的动作。
- provider 流式输出的参数拼装边界需要固定在 Model Client/Adapter 内，`_drive()` 只接收完整、可验证的调用契约。

### 9.2 Tool Routing：Skill 缩小候选集，但不能授予权限

来源：

- [17. 工具很多时，Agent 如何做 Tool Routing](https://xiaolinnote.com/ai/tools/17_tool_routing.html)

当前阶段不先做 Embedding 工具路由。应先建立确定性边界：

1. 按 Skill、产品、租户、用户角色、环境和当前任务状态做硬过滤。
2. 通过 `CapabilityRegistry` 解析工具风险、审批、超时、输出上限和幂等属性。
3. 由 `ApprovalGate` 决定 allow、ask 或 deny。
4. 只有得到允许的 `ToolAction` 才进入执行器。

Skill 只能缩小工具集合，不能绕过宿主鉴权；工具相似度只能用于召回候选，不能直接等于允许执行。当前 Skill 过滤已存在，`CapabilityRegistry` 和 `ApprovalGate` 仍主要是兼容旁路，尚未接入 `_drive()` 的真实执行路径。

### 9.3 工具容错：先分类，再决定是否重试

来源：

- [18. 工具调用格式非法、参数错误、超时或失败时如何容错](https://xiaolinnote.com/ai/tools/18_tool_reliability.html)

工具调用必须区分以下故障：

| 故障 | 处理 | 是否允许原样重试 |
|---|---|---|
| 工具名不存在、JSON 非法、缺少参数 | 结构化反馈，重新生成或询问 | 否 |
| 业务参数不合法、资源不存在 | 修参数、换工具或结束 | 否 |
| 鉴权/权限失败 | 刷新凭证或拒绝并审计 | 否 |
| 429、连接失败、部分 5xx | 有界退避，且必须安全重放 | 有条件允许 |
| 写操作超时、响应丢失 | 标记 `unknown`，按幂等键查询状态 | 不允许盲重试 |
| 下游明确回滚 | 按业务规则降级、换路或结束 | 有条件允许 |

当前已有 `error_kind`、`retryable`、`operation_id`、Checkpoint 和部分恢复逻辑，但还缺统一错误信封。下一阶段建议新增 `ToolError` 或等价字段，至少表达 `category`、`code`、`retryable`、`outcome`、`retry_after_ms` 和脱敏的 `safe_message`。原始异常只留在受控 Trace，不直接回填模型。

### 9.4 MCP、Skill 和网关的边界

MCP 适合作为远程工具发现和通信的适配协议，最终仍应转换成内部 `ToolAction -> ToolObservation`。它不是当前 Tool Runtime 的前置条件。

Skill 是任务流程和知识的渐进式加载；它不是执行权限。LLM 网关则主要解决多模型统一接口、密钥、配额、成本和模型级故障转移，暂时不属于当前 Harness 的下一模块。

文章把 MCP 简化为 Function Calling 之上的一层，便于面试表达，但实现时不应把两者强耦合。MCP 是工具服务的协议边界，Function Calling 是模型向宿主表达调用意图的消息机制。

## 10. 下一模块：Tool Runtime / Execution / Approval

下一阶段目标是把现在 `_drive()` 中的直接执行路径收敛为一个可测试、可审批、可恢复的执行入口：

```text
provider tool_calls
  -> ToolAction
  -> CapabilityRegistry.resolve
  -> Schema/业务/权限校验
  -> ApprovalGate
  -> ToolRuntime.execute
  -> ToolObservation / ToolError
  -> RunState / Checkpoint / Trace
```

### 10.1 实施顺序

1. 新增 `tool_runtime.py`，先包装现有 `tools.run_tool()`，保留 `legacy` 行为。
2. 将 `CapabilityRegistry` 和 `ApprovalGate` 接入真实执行路径，先记录 allow/ask/deny Trace。
3. 接入结构化参数校验、单次 timeout、输出上限和取消传播。
4. 统一 retry budget，禁止模型层、工具层和调度层各自叠加重试。
5. 对有副作用的动作落实稳定 `operation_id`、Checkpoint、`unknown` 状态查询和恢复。
6. 只读工具的并行执行放在上述闭环稳定后再做。

### 10.2 完成标准

- 未通过 Schema、权限或审批的动作不会进入工具函数。
- `read` 工具可自动执行，`write/execute/external` 按风险进入 ask 或 deny。
- 429/连接失败等瞬时错误只在安全重放且预算充足时重试。
- 写操作超时不会被默认当成失败重做；恢复逻辑会先查询状态。
- 每次工具调用都能关联 `run_id`、`step_id`、`action_id`、`operation_id` 和错误分类。
- 旧 `run()`、SSE、Trace 和现有工具测试保持兼容。


## 11. Tool Runtime 实现分析

### 11.1 Module 职责

`ToolRuntime` 负责一次工具动作从“准备执行”到“得到观察结果”的完整过程，但不拥有 Agent 的整体状态迁移。职责拆分如下：

| Module | 应负责 | 不应负责 |
|---|---|---|
| `model_client.py` | 拼装流式 tool call，统一 provider 返回结构 | 判断权限、执行工具、决定是否重试工具副作用 |
| `agent_loop.py` | 决定什么时候调用模型、消费执行结果、推进循环 | 直接解析能力策略、直接调用每个工具、拼装错误分支 |
| `CapabilityRegistry` | 提供 ToolSpec 之外的 kind/risk/approval/limits/idempotent 元数据 | 执行工具、保存运行状态 |
| `ApprovalGate` | 把能力策略转换为 allow/ask/deny | 执行工具、独立持久化 RunState |
| `ToolRuntime` | 校验、授权、调用 Adapter、限制输出、归一化结果 | 生成计划、修改 Agent 的整体状态 |
| `RunState/Checkpoint` | 保存 pending action、审批、operation 和恢复位置 | 判断工具本身是否有权限 |
| `tracer/EventSink` | 记录动作、审批、观察和恢复事件 | 改变执行结果 |

这个拆分的核心是建立一个真正的 Seam：`_drive()` 不再知道工具函数如何实现，只提交 `ToolAction` 并消费执行结果或暂停决定。工具实现通过 Adapter 接入，未来本地文件工具和 MCP 远程工具可以共享同一套运行规则。

### 11.2 迁移后的执行路径

```text
provider tool_calls
  -> ToolAction
  -> CapabilityRegistry.resolve(skill, policy)
  -> 参数 Schema 校验
  -> 业务/工作区/身份校验
  -> ApprovalGate.check
  -> 保存 pending action 或进入 Tool Adapter
  -> 超时/取消/输出限制
  -> ToolObservation + ToolError
  -> RunState/Checkpoint/Trace
  -> tool_call_id 回填模型
```

当前 `_tool_action_from_call()` 只负责 provider 字典到 `ToolAction` 的转换，这个职责应保留。流式参数片段的拼装继续留在 `model_client.py`，不要让 Runtime 处理半成品 JSON。

### 11.3 文件级实施切片

#### Slice A：兼容执行 Seam

新增 `tool_runtime.py` 和 `test_tool_runtime.py`：

- 复用 `tools.REGISTRY` 的函数实现，不复制工具代码。
- 通过 `CapabilityRegistry` 解析动作能力。
- 通过 `ApprovalGate` 得到 allow、ask 或 deny。
- 在 `legacy` 策略下保持现有读写行为。
- 将原本 `_drive()` 中的 `tools.run_tool()` 替换为 Runtime 调用。
- 先把 capability、approval 和执行结果写入 Trace，再改变用户可见行为。

验收重点：所有原有工具仍能执行，未知工具不会进入 Adapter，策略拒绝时 Adapter 调用次数为 0。

#### Slice B：结构化错误和限制

扩展 `schemas/tool.py` 或新增 `schemas/tool_error.py`，并修改 `tools.py`、`errors.py`、`test_tool_runtime.py`：

- 将工具异常从纯文本升级为稳定的 `category/code/retryable/outcome/retry_after_ms/safe_message`。
- 保留旧的模型可读文本，避免破坏当前上下文回填。
- 把结果裁剪移动到 Runtime，使 `Capability.max_output_tokens` 真正生效。
- 记录原始异常的脱敏摘要，不把路径、凭证和内部堆栈直接回填模型。
- 对 `unknown` 结果保留副作用状态，不能把它伪装成普通失败。

验收重点：格式错、权限错、业务失败、429、明确失败和未知副作用分别走不同策略。

#### Slice C：审批暂停与恢复

修改 `agent_loop.py`、`run_state.py`、`checkpoint_store.py`、`schemas/event.py`、`test_pending_run.py`、`test_effect_recovery.py`：

- ask 时保存 `pending_action`、`pending_approval_id`、动作指纹和 `operation_id`。
- 状态进入 `WAITING_CONFIRMATION`，写入 checkpoint，发出 `approval_requested`。
- 恢复时校验 approval、action 参数和能力版本没有漂移。
- allow 后使用同一个 `run_id` 和 `operation_id` 执行；deny 后产生 `not_started` 观察结果。
- 审批 pending 不能只依赖 `ApprovalGate` 的内存字典。

验收重点：进程重启、重复确认、过期确认、参数被改写和拒绝后重试都不会越权或重复副作用。

#### Slice D：重试、幂等和超时

修改 `budget.py`、`run_state.py`、`checkpoint_store.py`、Runtime 及其测试：

- 由一个统一 retry budget 控制同一动作的重试次数和时间。
- 模型连接器的传输重试与工具动作重试分开记账。
- `operation_id` 表示一次逻辑副作用，跨重试和恢复保持稳定；每次 attempt 单独记录。
- 写操作超时先进入 `unknown`，通过状态查询或人工确认收敛。
- 只有 Adapter 能够合作取消时，Runtime 才可以声称执行已被取消；线程超时只能停止等待，不能假装停止了底层副作用。

验收重点：可重试限流能恢复，不可重试错误不循环，写操作响应丢失不会盲目执行第二次。

#### Slice E：并行只读动作

在 A-D 通过后再修改 `_drive()`：

- 只允许 `read + auto approval + 无依赖` 的动作并行。
- 写、execute、external 或需要审批的动作保持串行。
- 每个动作仍有独立 `action_id`、`operation_id`、超时和观察结果。
- 模型只有在收到全部相关观察结果后才进入下一轮。

并行不是第一阶段目标，因为它不能掩盖执行、审批和恢复语义尚未稳定的问题。

### 11.4 最小测试矩阵

| 测试 | 必须证明 |
|---|---|
| unknown tool | 不创建虚假 Capability，不调用函数 |
| invalid JSON/schema | 生成结构化失败，函数调用次数为 0 |
| strict write | 确认前不执行，能从 checkpoint 恢复 |
| deny | 返回 `not_started`，不产生文件效果 |
| retryable 429/锁 | 只在 retry budget 内重试 |
| permission/business error | 不原样重试，保留明确分类 |
| timeout after side effect | 进入 `unknown`，先查询状态 |
| same operation recovery | 相同 `operation_id` 不产生重复副作用 |
| long output | Runtime 截断模型输入，Trace 保留脱敏摘要 |
| multi-call | 只读无依赖可并行，有依赖或副作用保持顺序 |

## 12. 实现前的架构决策

以下问题在进入代码前固定，避免实现过程中反复改变 Module 职责：

1. Tool Runtime 是否保存 RunState？不保存。Runtime 产出执行结果和暂停原因，由 Agent Loop 调用 `RunState/Checkpoint` 完成状态迁移。
2. 谁负责参数校验？Runtime 负责 JSON Schema 和通用字段；具体工具 Adapter 负责业务约束、工作区边界和外部系统规则。
3. 谁负责重试？统一由调度侧的 retry policy 消费预算；工具 Adapter 不自行无限重试，Model Client 的网络重试也不计入工具副作用重试。
4. ApprovalGate 是否负责持久化？不负责。它负责确定性决策；pending action、审批 ID、动作指纹和恢复状态由 RunState/Checkpoint 保存。
5. operation_id 什么时候生成？在第一次可能产生副作用之前生成，并在重试、进程重启和人工恢复中复用。
6. 超时后能否自动重试？只有确认没有副作用，或 Adapter 支持幂等查询和安全重放时才允许；否则必须进入 `unknown`。
7. 是否立即做 MCP？不做。先把本地函数 Adapter 跑通，之后 MCP 只作为第二个 Adapter 验证 Seam 是否真实。
8. 是否立即做 Embedding Tool Routing？不做。先完成 Skill/租户/角色/环境/状态的确定性过滤，工具规模不足以证明检索层的收益。
9. 是否把全部原始结果保存到 Trace？不保存。模型上下文、用户展示和审计日志使用不同的摘要、裁剪和脱敏策略。
10. 是否立即启用 strict？先 legacy 兼容接入和 shadow trace，再对写工具开启 strict，避免一次改变 Loop、UI、审批和恢复四个维度。

## 13. Slice A 实施记录

状态：已完成，默认行为保持 `legacy`。

已完成：

- 新增 `tool_runtime.py`，收口 Capability 解析、ApprovalGate 决策和旧 `tools.run_tool()` Adapter。
- `CapabilityRegistry.resolve()` 在执行时也检查 Skill 可见性，避免“模型看不到但宿主仍允许执行”的分叉。
- `_drive()` 支持注入 Runtime，并为工具 Trace 增加 execution decision、capability kind 和 risk。
- strict 写工具在审批前不会调用底层 Adapter；未知能力和 Skill 不可见工具也不会执行。
- 新增 `test_tool_runtime.py`，覆盖 legacy 执行、strict ask、Skill 拒绝和 `_drive()` 兼容调用。

验证结果：

- `test_tool_runtime.py`：4/4；
- `test_capability_registry.py`：7/7；
- `test_approval_gate.py`：5/5；
- `test_loop.py --only-a`：116/116；
- `test_tools.py`：8/8；
- `test_stream.py`：57/57；
- `test_run_state.py`：8/8；
- `test_checkpoint_store.py`：2/2；
- `test_effect_recovery.py`：1/1。

以上“尚未完成”是 Slice A 完成时的历史记录；Slice B-E 已在后续实施记录中完成，下面的 ProgressSignal P0 记录是当前状态。

## 14. ProgressSignal P0 实施记录

状态：已完成；保留旧 `legacy` 执行路径和 `MAX_SAME_CALL` 作为最后一道保险。

已完成：

- 新增 `schemas/progress.py`，提供 `canonicalize_args()`、进度动作指纹、结构化 observation digest、语义状态快照和 `diff_progress()`。
- 新增 `ProgressSignal`/`ProgressTracker`，区分 `progress`、`repeat_with_progress`、`retryable_failure`、`no_progress`、`oscillation` 和 `checkpoint_replay`。
- 新增纯函数 `loop_decision()`，把信号映射为 `continue`、`retry`、`alternative`、`replan` 或 `pause`；它只给调度提示，不执行工具，也不拥有 Runtime retry budget。
- `_drive()` 的串行、只读并行、审批恢复和 checkpoint replay 路径统一记录 progress signal；原始工具正文不进入信号 digest，Trace 只保存摘要、哈希和有界状态差分。
- `RunEventType`/`EventSink` 增加 `progress_evaluated` 与 `loop_decision`，继续保留旧 SSE/legacy callback 映射；同一工具动作的 action ID 在工具开始、观察结果、进度信号和决策事件中保持关联。
- exact-repeat 只作为最后保险：若同一动作上一次确实产生新进展，允许再观察一次；观察无变化后才回到原有快速止损路径。

验证：

- `test_progress.py`：6/6；
- `test_run_events.py`：12/12；
- `test_tool_runtime.py`：12/12；
- 循环/状态/Checkpoint/恢复定向回归：80/80；
- `git diff --check`：通过。

全量 `pytest -q` 的结果是 207 passed、3 failed、2 errors。失败属于既有环境基线：两个测试缺少项目自定义 fixture，三个认证测试依赖持久化数据库中的邀请码/用户初始状态；本轮 P0 定向回归未复现这些问题。

尚存边界：`loop_decision=replan` 仍只负责把控制权交给上层，完整计划由 Reflection/Replan 生成；无进展窗口也还没有通过离线轨迹正式校准。PlanStep 的完成标准、facts/evidence/retry_count/unresolved 回写和失败路径过滤已在下一切片完成。

## 14. Slice B-E 实施记录

状态：已完成。默认策略仍为 `legacy`；strict 通过 `TOOL_RUNTIME_POLICY=strict` 或 `run(..., tool_policy="strict")` 启用。

### Slice B：结构化错误和限制

- `schemas.tool.ToolError` 统一表达 `category/code/retryable/outcome/retry_after_ms/safe_message`；`ToolObservation.error` 保留安全错误契约。
- `ToolRuntime` 在进入 Adapter 前执行必填字段、类型、枚举和基础范围校验；非法 JSON 直接返回 `not_started`，底层调用次数为 0。
- `Capability.max_output_tokens` 已执行，Runtime 先按保守的 4 字符/token 估算裁剪，再由旧的 `MAX_RESULT_CHARS` 做兼容上限。
- strict 错误只回填脱敏 `safe_message`；legacy 保留旧工具文本，避免破坏现有模型上下文兼容性。

### Slice C：审批暂停与恢复

- strict 写动作在 Adapter 前返回 `approval_required`，保存 `pending_action`、`pending_approval_id`、动作指纹和 `operation_id` 到 checkpoint。
- 恢复时校验动作指纹和 operation ID；批准后直接执行 checkpoint 中的原动作，模型不会重新猜参数；拒绝生成 `not_started` 观察，Adapter 调用次数为 0。
- `ApprovalGate` 仍是内存决策模块，跨进程恢复依赖 RunState/Checkpoint，而不是依赖 Gate 的 pending 字典。

### Slice D：重试、幂等和 unknown

- Runtime 按稳定 operation ID 维护统一的 transient retry budget，默认 2 次；预算耗尽后错误变成不可重试的 `retry_budget_exhausted`。
- 写/外部动作超时或异常响应丢失进入 `unknown`；`RunState` 保留 pending action，operation ledger 支持 `unknown`，恢复时先查询或让用户确认，不能盲目重做。
- 实际线程超时只能停止等待，不能声称已经杀死底层线程；因此 high-risk timeout 的语义固定为 unknown。

### Slice E：并行只读

- 同一轮中只有 `read + auto approval` 且当前没有已完成动作依赖的调用进入 `execute_many()` 并行路径。
- 写、外部、需审批或无法确定依赖的动作回退串行；每个动作仍保留独立 action ID、operation ID、timeout 和 observation。

### 验证结果

- `test_tool_runtime.py`：12/12；覆盖 Schema、输出上限、重试预算、超时 unknown、Runtime 批量并行、主循环并行、审批允许恢复和拒绝零调用。
- `pytest -q test_tool_runtime.py test_effect_recovery.py test_run_state.py test_checkpoint_store.py test_pending_run.py`：43/43。
- `test_loop.py --only-a`：116/116；`test_stream.py`：57/57；`test_tools.py`：8 个场景全部通过；`test_capability_registry.py`：7/7；`test_approval_gate.py`：5/5。

### 实现中固定的问题答案

1. **Schema 校验是否完全替代 Adapter 校验？** 不替代。Runtime 负责通用类型/必填/枚举/范围，Adapter 继续负责工作区边界、文件唯一性和业务状态。
2. **审批是否应该等参数全部正确后才出现？** Provider 非法 JSON 不能审批；为兼容现有“先让人看到写动作”的流程，strict 写动作先通过审批闸门，批准后再做完整字段校验，仍不会调用 Adapter。
3. **线程超时是否等于取消？** 不是。Runtime 只停止等待；有副作用的动作必须写 unknown 并等待查询/人工确认。
4. **同一个 operation ID 是否意味着所有参数变化都重用？** 不是。当前 `_drive()` 按工具名和规范化参数生成稳定 ID；参数变化代表新逻辑动作，恢复 checkpoint 仍只允许原指纹。
5. **为什么没有直接把 MCP 或 Embedding Routing 加进来？** MCP 后续作为第二个 Adapter，Embedding 只能召回候选，不能授予权限；当前工具规模先用确定性 Skill/Capability/Approval 过滤。
6. **为什么并行只读仍是保守白名单？** 因为只读动作可以安全并发，写入、审批和未知依赖会把恢复语义复杂化；不满足条件就串行。

### 尚存边界

- 当前 retry budget 是 Runtime 实例内的确定性预算，不是跨进程的全局账本；若要跨重启限制次数，需要把 attempt 记录进一步持久化。
- 当前工具元数据来自本地 7 个工具；远程 MCP Adapter 仍需提供请求级 deadline、取消和状态查询，不能直接复用本地线程超时声明。
- 事件/Trace 已新增 `progress_evaluated`/`loop_decision` 事件；尚存边界是这些事件目前作为调度提示和可观测证据，不直接替代 PlanStep/Replan 的业务决策。

## 15. 行为级接入与验收（Phase 60）

状态：已完成第一版行为接入。当前用户不需要先读懂实现，先看本节的验收结论即可。

### 15.1 本轮实际修改

- `schemas/progress.py`：把“动作已执行”与“任务有语义进展”分开。`action_ids_completed` 继续用于恢复去重和审计，但单独增加 action ID 不再算任务进展；首次 `effect_status=None -> succeeded` 也不再制造假进展。
- `tool_runtime.py`：暴露当前逻辑操作剩余的 retry budget，让 `loop_decision` 能真实解释“为什么允许重试”。
- `agent_loop.py`：
  - retryable failure 在预算内允许下一轮原路重试；exact-repeat 保险丝不会提前拦截这一次合法重试；
  - `alternative` 会向下一轮模型追加换参数/换工具/换路径的约束，不会继续无提示地重复同一动作；
  - `replan` / `pause` 会停止当前 `_drive()`，返回 `loop_replan` / `loop_pause`；
  - 该停止原因向上透传到公开 `run()`，不会把循环治理停止错误报告为普通 `done`；
  - 同轮并行只读动作也消费 `alternative/replan/pause`，并为每个动作保存自己的状态快照。
- 新增 `test_loop_stability_behavior.py`，从 Adapter 调用次数、模型轮数、停止原因、暂停输入和标准事件验证外部行为。

### 15.2 场景验收表

| 场景 | 真实行为 | 关键断言 |
|---|---|---|
| 分页/游标变化且有新观察 | 继续执行 | `repeat_with_progress`，不触发 loop stop |
| 临时锁/限流 | 在 Runtime 预算内重试 | Adapter 调用次数有上限，事件为 `retry` |
| 永久错误 | 给下一轮换路提示；相同动作继续出现时由保险丝停止 | 不无限重做，Trace 有 `loop_guidance` / `loop_detected` |
| A -> B -> A 且无新证据 | 停止当前路径，交给上层重规划 | `oscillation` + `decision=replan` + `stopped_by=loop_replan` |
| checkpoint replay | 复用已保存观察 | Adapter 调用次数为 0，分类为 `checkpoint_replay` |
| 写操作 timeout/unknown | 暂停并要求确认 | `unknown_operation_result`，不盲目再次写入 |
| 连续无语义进展 | 达到 streak 阈值后停当前路径 | `no_progress`、`streak=2`、`decision=replan` |

### 15.3 你需要掌握的三条原则

1. 同一个工具再次调用不一定是死循环；只要新一轮带来新证据、状态差分或完成步骤，就应该继续。
2. `action_id` 增长、`state_version` 增长、checkpoint 保存成功，都只是系统记账，不等于任务完成了更多内容。
3. 写操作超时不能直接当失败重做，因为下游可能已经写成功；正确路径是 `unknown -> 查询/确认 -> 再决定`。

### 15.4 当前边界

`loop_replan` 已经是可执行的上层信号，但底层 `_drive()` 不直接生成完整新计划。完整 Replan 仍由现有 `Reflection -> decide_action -> _replan()` 状态机负责；本轮已把步骤状态和失败路径约束接上，离线轨迹阈值校准仍是后续工作。

### 15.5 验证结果

- `test_loop_stability_behavior.py`：12/12；
- `test_progress.py`：6/6；
- `test_run_events.py`：10/10；
- `test_tool_runtime.py`：12/12；
- `test_loop.py --only-a`：116/116；
- AST 语法检查和 `git diff --check` 作为最终收口门槛。

全量 `pytest -q`：229 passed、3 failed、2 errors。新增 P1/P2 测试没有失败；3 个失败仍是认证测试的持久化数据库污染，2 个 error 仍是 pytest 直接运行时缺少 `token`、`monkey_records` 自定义 fixture。此前基线为 222 passed、3 failed、2 errors。

## 16. Loop Stability P1 实施记录

状态：已完成第一切片；生产阈值离线校准仍未完成。

### 16.1 代码落点

- `agent_loop.Step` 现在保留 `acceptance_criteria/facts/evidence/errors/unresolved/retry_count`，并在转换为 `PlanStep` 与从 checkpoint 恢复时保持这些字段。
- `_drive()` 将当前计划步骤传入工具动作；每次 `ToolObservation` 的结构化 facts/evidence 回写步骤。失败会记录错误和 unresolved，retryable failure 增加 `retry_count`。
- 计划 JSON 兼容旧字符串数组，也支持对象步骤和 `acceptance_criteria`；显式标准未在结果、事实或证据中出现时，步骤标记为 `blocked`，不会标记为 `done`。
- Reflection 的缺口、错误和证据写回失败/阻塞步骤；Replan prompt 带上 unresolved/errors，并过滤已完成、已失败和只增加“再次/重新”等措辞的等价路径。

### 16.2 行为验收

| 场景 | 期望 | 断言 |
|---|---|---|
| observation 有 facts/evidence | 当前步骤可继续汇总和持久化 | `PlanStep.facts/evidence` 增加对应值 |
| retryable failure | 允许有界重试并保留问题 | `retry_count` 增加，`unresolved` 非空 |
| acceptance criteria 缺失 | 不把短答案当完成 | `status=blocked` |
| Replan 重复失败路径 | 过滤换措辞的同一路径 | 只保留真正替代步骤 |
| Reflection 后续规划 | 能看到失败原因和未解决项 | Replan prompt 含错误/缺口 |

### 16.3 仍未做的工作

- acceptance criteria 目前是“结构化字段/证据中可直接匹配”的确定性检查，不是让模型自由解释“算不算满足”。
- 失败路径目前用归一化目标做保守过滤；还没有引入工具参数图或跨运行的无效路径数据库。
- `retry_count` 记录步骤内观察到的 retryable failure；跨进程的全局 retry ledger 仍属于后续 Runtime 治理。
- `ProgressTracker` 的无进展窗口仍需固定轨迹回放和真实业务样本校准，不能把当前阈值当生产结论。

### 16.4 Trace 统计切片

- `tracer.trace_events` 新增可迁移的 `classification`、`decision` 列；旧数据库启动时自动补列，旧事件仍可读取。
- 标准 `progress_evaluated` / `loop_decision` 事件保留结构化字段，不再依赖截断后的 `detail` JSON 做统计。
- `tracer.stats()` 新增 `progress_classifications`、`loop_decisions`；`trace_cli.py stats` 展示进展分类和循环决策，原有结束原因分布保持不变。
- 验收：`test_run_events.py` 13/13，覆盖标准事件顺序、旧事件兼容、Trace 持久化和 `no_progress -> replan` 聚合。

## 17. Loop Stability P2 固定轨迹回放

状态：固定样本回放完成；生产阈值校准明确未宣称完成。

- 新增 `eval_loop_stability.py` 和 `test_eval_loop_stability.py`，使用结构化 `ToolAction/ToolObservation` 回放五类轨迹：分页进展、临时错误、永久错误、伪变化、A-B-A 震荡。
- 五类轨迹均命中预期分类，输出可写入 `data/eval_reports/loop_stability_trajectory_v1.jsonl`；脚本结果显式带 `threshold_calibration=not_claimed`。
- 该评测只验证分类器和调度提示，不根据 5 条合成轨迹修改 `MAX_SAME_CALL` 或 `max_no_progress`；后续需要接入真实 trace、标注误杀/漏放，再做阈值选择。

## 13. Slice A 实施记录

状态：已完成，默认行为保持 `legacy`。

已完成：

- 新增 `tool_runtime.py`，收口 Capability 解析、ApprovalGate 决策和旧 `tools.run_tool()` Adapter。
- `CapabilityRegistry.resolve()` 在执行时也检查 Skill 可见性，避免“模型看不到但宿主仍允许执行”的分叉。
- `_drive()` 支持注入 Runtime，并为工具 Trace 增加 execution decision、capability kind 和 risk。
- strict 写工具在审批前不会调用底层 Adapter；未知能力和 Skill 不可见工具也不会执行。
- 新增 `test_tool_runtime.py`，覆盖 legacy 执行、strict ask、Skill 拒绝和 `_drive()` 兼容调用。

验证结果：

- `test_tool_runtime.py`：4/4；
- `test_capability_registry.py`：7/7；
- `test_approval_gate.py`：5/5；
- `test_loop.py --only-a`：116/116；
- `test_tools.py`：8/8；
- `test_stream.py`：57/57；
- `test_run_state.py`：8/8；
- `test_checkpoint_store.py`：2/2；
- `test_effect_recovery.py`：1/1。

尚未完成：strict 审批暂停/恢复、结构化 `ToolError`、timeout/输出上限 enforcement、统一 retry budget、`unknown` 状态查询和并行只读执行。这些属于 Slice B-E，不能因为 Slice A 已接入就默认已经具备。
