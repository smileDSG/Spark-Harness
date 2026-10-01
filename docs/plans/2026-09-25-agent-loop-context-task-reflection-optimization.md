---
title: Agent Loop 优化方案：上下文工程、任务拆分与反思闭环
date: 2026-09-25
status: proposed
scope: agent_loop
---

# Agent Loop 优化方案：上下文工程、任务拆分与反思闭环

## 1. 方案结论

当前 Agent Loop 不需要推翻重写。它已经具备一套可运行的混合骨架：direct / react / plan 路由，plan-and-execute 外层，每个计划步骤内部使用受限 ReAct，失败或收尾时 Reflection，明确缺口时受限 Replan，跨请求保存 Reflexion 经验。

真正的优化重点不是再堆一个 Agent 框架，而是把现有逻辑从字符串和隐式状态提升为结构化状态、可控上下文、可验证质量门。

优先顺序：

1. 先结构化，不改变主流程。
2. 修复上下文边界和步骤隔离。
3. 把 Reflection 变成质量门。
4. 用实验决定是否开启更多反思、并行或模型分层。

## 2. 资料带来的工程启示

### 2.1 三种范式的分工

第 6 篇资料的关键结论不是三选一：

- ReAct 解决短程行动和实时调整。
- Plan-and-Execute 解决长任务的全局结构和跑偏问题。
- Reflection 解决结果质量，不是独立的第三种主循环。

对应当前代码：

| 资料概念 | 当前实现 | 判断 |
|---|---|---|
| ReAct | agent_loop._drive() | 已有最大轮次、工具回填、重复调用检测和预算检查 |
| Plan-and-Execute | run()、_make_plan()、_execute()、Step | 已有外层计划和逐步执行，但步骤字段较弱 |
| Reflection | _reflect() | 已有失败/收尾触发，但 verdict 只有三个字段 |
| Dynamic Replan | _replan() | 已有追加步骤和上限，但缺少显式变化信号 |
| Reflexion | reflexion.py | 已有经验本，但召回是关键词匹配 |

工程结论：保留这套分工，重点补 Interface 和验收，不引入 Multi-Agent 作为默认方案。

### 2.2 任务拆分的核心原因

第 7 篇资料把任务拆分的收益解释为上下文和状态管理问题，而不是“步骤越多越准确”：

- 大任务让中间状态、搜索结果、半成品和分析意见混在一起。
- 模型更难持续追踪当前子目标。
- 步骤拆开后可以独立检查、独立重试、独立记录证据。
- 步骤之间有依赖时，应形成 DAG；无依赖步骤才有并行价值。
- 拆分太细会增加调用和衔接成本，拆分太粗则重新产生上下文过载。

对当前 Loop 最有帮助的不是立刻做并行，而是先让每个步骤拥有清晰目标、前置条件、明确输出、验收标准、证据摘要、错误类型和重试次数。在这些字段稳定以前做并行，会把错误的计划同时放大。

### 2.3 反思不是重新生成

第 15 篇资料强调 Reflection 的本质是生成 -> 评估 -> 改进。

评估必须有明确维度，并且要有 PASS 出口。改进时必须同时提供原始任务、原始输出和评估意见。

对当前 _reflect() 的直接启示：enough/reason/missing 可以继续兼容，但内部应增加 errors、evidence、next_action 和 confidence，并把“是否需要 Replan”从自由文本 missing 中抽离出来。

## 3. 当前代码的主要缺口

### 3.1 路由维度不完整

现在 _choose_mode() 主要依赖工具关键词、_plan_score() 复杂度分数和 config.LOOP_MODE 强制模式。它没有独立表达任务复杂度、流程确定性、质量要求、证据需求和延迟容忍度。

### 3.2 Step 结果仍是大段文本

当前 Step 的 result、reflection 是字符串，控制器无法稳定区分工具失败、没有找到、证据不足、计划前提失效、需要用户选择或只是结果较短。

### 3.3 上下文隔离还不够结构化

_carried_context() 已经避免把全部历史原文带入下一步，但仍把事实、推断、错误、文件证据和未解决问题压在一段文本里，无法精确控制。

### 3.4 Reflection 只能做粗粒度判断

当前 _reflect() 主要输出 enough、reason、missing，不能稳定支持只重试当前步骤、只补证据、询问用户或识别计划前提变化。

### 3.5 Replan 缺少收益/成本闸门

当前只要最终反思说“不够”就可能进入 Replan。虽然有次数上限，但还缺少明确新事实、预算检查、重复步骤检查和新增步骤对缺口的覆盖检查。

### 3.6 预算还没有完全绑定到上下文段

BudgetLedger 已按阶段记录 token，但 system、history、skill、retrieval、tool_result 和 output 还没有成为 Prompt Assembly 的独立预算段。后续 M02 应接管这部分，Agent Loop 只消费结构化 ContextPack。

## 4. 目标架构

RunRequest -> ModeDecision -> direct / react / plan。

plan -> PlanStep[] -> step context pack -> step ReAct -> step evidence -> step verdict -> final ContextPack -> task Reflection -> finish / retry / replan / ask_user。

目标不是引入更多循环，而是让每个边界都可序列化、可测试、可回放。

## 5. 分阶段实施方案

### Phase 0：冻结现状基线

先不改业务逻辑，记录 test_runtime_context.py、test_loop.py --only-a、test_stream.py、test_contracts.py、test_tools.py、py_compile 和 git diff --check。

新增一份基线 JSON，记录每个场景的 mode、stopped_by、rounds、tokens、seconds、tool calls、reflection count、replan count。

完成标准：旧测试全绿，真实模型与假模型测试分开标记。

### Phase 1：结构化决策与结果

新增或兼容以下契约：

ModeDecision：mode、complexity、determinism、quality_requirement、needs_tools、reasons、forced。

PlanStep：id、goal、status、depends_on、preconditions、acceptance_criteria、summary、evidence、error_kind、retry_count、plan_version。

ReflectionVerdict：enough、reason、missing、errors、evidence、next_action、confidence。

兼容策略：保留 _choose_mode(text) -> str；新增 _choose_mode_decision(text)，旧函数只返回 mode；保留 Step.result；旧 Reflection JSON 仍可解析，缺失字段使用默认值。

验收：旧调用方和旧测试不改即可通过；新增对象能 JSON 序列化；trace、SSE 和返回结果不出现不可序列化对象。

### Phase 2：升级模式路由

把 _plan_score() 从最终决策改成 feature extractor。

Complexity 高的信号：多文件、对比、汇总、先后顺序、修改后测试、多个交付物。低复杂度信号：单点读取、简单问答、固定文件、单一结果。

Determinism 分为 fixed 和 exploratory。流程明确、步骤稳定的任务可以 plan；必须先看环境或工具结果再决定路径的任务优先 react。

Quality requirement 在用户要求测试、验证、引用、完整、正式、准确、不能出错，或涉及代码/文件修改时升高。

初始矩阵：无工具低复杂度走 direct；需要工具且探索性强走 react；多目标、可拆分且需要过程状态走 plan；plan 且质量要求高时开启 final reflection；前一步错误会污染后续时才开启 targeted step reflection。

### Phase 3：上下文工程与步骤隔离

每个步骤只接收四类内容：总目标、当前步骤目标、前序步骤的结构化摘要、当前步骤自己的工具结果。

将 _carried_context() 逐步改成 StepContextSummary：facts、evidence、errors、constraints、unresolved。

为 M02 预留 ContextPack 分段：system、history、skill、retrieval、tool_result、step_state、output。每段独立统计、独立截断，记录 truncated 和 original_size。

低风险先行修复：超长工具结果保留错误摘要、路径、状态和首尾关键片段；大消息不能导致历史全部消失；工具结果截断写入 trace；计划汇总只读取摘要、证据和错误。

### Phase 4：把 Reflection 变成质量门

Reflection prompt 固定包含原始任务、当前结果、明确检查维度、输出契约和 PASS/STOP 机制。

检查维度：completeness、correctness、consistency、evidence、usability。

决策规则：enough=true 且无高风险错误则 FINISH；只是当前步骤失败则 RETRY；缺少新信息则 REPLAN；需要用户决定则 ASK_USER；unknown 最多调用一次 meta，不能循环。

最大反思轮次先从 1 次收尾反思开始，只有评测证明有收益才考虑 2 次；不要默认每步反思。

### Phase 5：受限 Dynamic Replan

只有出现 precondition_failed、new_fact_changes_plan、missing_evidence、user_constraint_changed 或 blocked_needs_alternative 时才允许 Replan。

每次 Replan 记录 trigger、source_step、old_plan_version、new_plan_version、added_steps、dropped_steps 和 reason。

Replan 前检查：预算允许继续；新步骤不是已完成步骤的重复；新步骤能覆盖明确缺口或改变的前提。只是“还可以更好”而没有具体缺口时直接收口。

### Phase 6：先记录 DAG，再考虑并行

先让 PlanStep 表达 depends_on，检查依赖存在、无环，并在 trace 中记录关键路径和等待原因。

第一版并行只允许只读步骤，禁止并行写文件、执行命令和审批动作。只有没有共同写入目标、无依赖、工具可安全隔离且预算预留成功时才允许并行。收益必须用实际耗时测量，不能直接采用文章中的 40% 到 60%。

### Phase 7：建立范式成本/质量基线

同一组任务运行 react_only、plan_react_final_reflect、plan_react_no_reflect 三种配置。

记录最终完成度、关键要求覆盖率、证据完整度、工具错误率、重复调用率、步骤数、反思次数、Replan 次数、token、耗时和人工介入。

没有基线证明前，不切换默认策略，不引入强模型规划/弱模型执行，也不引入独立 Critic Agent。

## 6. 文件改造清单

| 阶段 | 文件 | 改造内容 |
|---|---|---|
| P0 | contracts.py、schemas/ | 增加 ModeDecision、PlanStep、ReflectionVerdict 或兼容版本 |
| P0 | agent_loop.py | 接入结构化路由、步骤字段和 verdict 解析，保持旧接口 |
| P0 | test_loop.py | 增加边界、非法 JSON、重复步骤、预算和反思护栏测试 |
| P0 | test_runtime_context.py | 验证阶段预算、上下文快照和结构化状态 |
| P1 | prompt_builder.py | 统一 system/history/skill/retrieval/tool_result/output 分段预算 |
| P1 | task_ledger.py | 承接计划版本、依赖、证据、步骤状态和变更记录 |
| P1 | tracer.py | 增加 mode decision、context truncation、verdict、replan trigger |
| P1 | eval_runner.py、eval_tasks.py | 增加范式组合基线和成本/质量指标 |
| P2 | reflexion.py | 增加适用范围、来源 run、去污染和召回质量评估 |

## 7. 测试方案

### 单元测试

- 模式路由边界和强制模式优先级。
- PlanStep 默认字段、JSON 序列化、重复依赖和循环依赖。
- Reflection 旧 JSON、新 JSON、非法 JSON。
- PASS 后不再反思。
- 达到最大反思轮次后强制收口。
- missing 为空时不 Replan。
- Replan 不重复已完成步骤。
- 超长工具结果保留错误摘要。

### 状态机测试

- 失败步骤 -> 一次 step reflection -> retry 或 replan。
- 全部完成 -> 一次 final reflection -> finish。
- final reflection unknown -> 一次 meta -> finish/replan，不能循环。
- 预算不足时不再触发 reflection 或 replan。
- ask_user 后恢复执行，不重复旧问题。

### 集成测试

- 假模型模拟工具成功、失败、重复调用、非法 JSON 和计划缺口。
- 测量每种模式的动作序列和阶段预算。
- 流式事件表示 plan、tool、reflect、replan、finish。
- 返回结果和 trace 可以 JSON 序列化。

### 真实模型测试

真实模型服务必须单独标记。服务未启动时，只能报告确定性假模型和本地单元测试结果，不能宣称完成真实 Agent 集成验证。

## 8. 暂不做

- 不因为资料提到 Multi-Agent 就引入多 Agent 编排。
- 不让每个步骤无条件 Reflection 或 Replan。
- 不在没有基线时切换多模型 Provider。
- 不先做并行写入、并行执行命令或并行审批。
- 不把 Reflection、Reflexion、RAG、Session 混成一个记忆系统。
- 不修改现有 public run() 返回形状，除非先提供兼容字段。

## 9. 第一轮最小可交付版本

1. ModeDecision 结构化，但保留旧 _choose_mode()。
2. ReflectionVerdict 结构化，兼容旧三个字段。
3. Step 增加 evidence、error_kind、acceptance_criteria、plan_version。
4. _carried_context() 改为摘要、证据、错误三段。
5. Replan 增加明确 trigger，没有 trigger 不进入。
6. 新增 10 到 15 个确定性测试。
7. 运行旧测试和新增测试，记录 token、动作序列和 stopped_by。

完成这一轮后，再决定是否做 DAG、并行、独立 Critic 或更复杂的上下文工程。

## 10. 完成判定

1. 路由有可解释原因，不只返回字符串。
2. 步骤有明确输出和验收标准。
3. 前序结果以结构化摘要进入上下文，不回放全部原文。
4. Reflection 有检查维度、PASS、最大轮次和 next_action。
5. Replan 由明确变化或缺口触发，有预算和重复步骤闸门。
6. 旧测试不回归，新增测试覆盖异常和边界。
7. 评测能回答额外 token 和延迟是否换来真实质量提升。

## 相关资料

- docs/sources/2026-09-24-xiaolinnote-agent-patterns.md
- docs/sources/2026-09-24-xiaolinnote-task-split.md
- docs/sources/2026-09-25-xiaolinnote-reflection.md
- docs/obsidian/08-Agent范式-ReAct-Plan-Execute-Reflection.md
- docs/obsidian/09-Agent Loop 优化方案：模式路由与质量闭环.md
