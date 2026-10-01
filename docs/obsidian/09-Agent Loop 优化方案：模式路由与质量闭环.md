---
title: Agent Loop 优化方案：模式路由与质量闭环
tags:
  - harness/optimization
  - agent/orchestration
  - testing/evaluation
aliases:
  - Agent Loop 优化方案
---

# Agent Loop 优化方案：模式路由与质量闭环

## 目标

在不推翻当前 M01/M03 结构的前提下，把现有 Agent Loop 从“字符串评分 + 自由文本反思 + 受限重规划”提升为可解释、可测试、可度量的混合编排器：

请求 -> 模式决策 -> direct / ReAct / Plan -> 步骤执行与证据记录 -> 条件反思 -> 收口或受限 Dynamic Replan -> 结构化结果、trace、评测样本。

本方案只优化当前 Agent Loop 的编排和质量闭环，不提前引入 Multi-Agent、复杂向量 RAG、多个模型 Provider 或全量 Session 重构。

## 当前基线

当前 agent_loop.py 已具备：

- direct、react、plan 三档模式。
- _drive() 内部的 ReAct 工具循环。
- _make_plan() 生成有限步骤。
- _execute() 对计划步骤逐步执行，并携带压缩后的前置结果。
- _reflect() 在失败或收尾时检查是否足够。
- _replan() 在缺口明确时追加步骤，并有次数上限。
- BudgetLedger 按阶段记录 token 和时间。
- 重复工具调用、最大轮次、预算和动作数保护。

当前主要问题：

1. _choose_mode() 主要依赖 _plan_score() 和工具关键词，复杂度、确定性、质量要求没有独立表示。
2. Step 只有字符串结果，缺少证据、错误类型、前提和变更文件。
3. Reflection 只有 enough、reason、missing，不能稳定表达 errors、evidence 和 next_action。
4. Replan 依赖自由文本 missing，没有明确的计划变化信号和收益/成本闸门。
5. 已按阶段统计预算，但 Prompt 组装层还没有把 system、history、skill、retrieval、tool_result、output 独立记账。
6. 现有测试大量验证状态机和确定性假模型，但还没有建立不同范式组合的质量/成本基线。

## 目标契约

### L1：ModeDecision

新增一个内部或 contracts 层可序列化的模式决策结构：

| 字段 | 含义 |
|---|---|
| mode | direct / react / plan |
| complexity | 0-5 或 low/medium/high，表示任务拆分和工具状态复杂度 |
| determinism | fixed / exploratory，表示步骤是否可预先确定 |
| quality_requirement | normal / high，表示是否需要验证、引用或反思 |
| reasons | 可读的判定原因列表 |
| confidence | 规则判定的置信等级，不等于模型概率 |
| forced | 是否由配置或调用方强制指定 |

兼容策略：先保留 _choose_mode(text) -> str，新增 _choose_mode_decision(text) -> ModeDecision；旧函数只返回 decision.mode，避免一次性改坏旧测试和调用方。

### L2：PlanStep

在不立即替换旧 Step 的情况下，逐步增加可选字段：

- depends_on：前置步骤 id。
- preconditions：执行前必须成立的事实。
- evidence：路径、行号、测试名、工具结果摘要等证据引用。
- changed_files：实际修改的文件。
- error_kind：not_found、invalid_args、permission、tool_failure、model_failure 等。
- retry_count：本步骤已重试次数。
- plan_version：它属于哪一版计划。

第一阶段可以只在 to_dict、trace 和测试中增加字段，执行逻辑继续读取 goal/status/result，保持迁移局部。

### L3：ReflectionVerdict

建议内部统一为：

- enough：true / false / unknown。
- reason：为什么够或不够。
- missing：还缺什么。
- errors：已发现的错误列表。
- evidence：支撑当前判断的证据列表。
- next_action：finish / replan / retry / ask_user。
- confidence：low / medium / high。

兼容旧模型输出：解析时继续接受 enough、reason、missing；缺少的新字段使用空列表或 unknown，不能因为旧输出导致主循环崩溃。

## 分阶段实施

### Phase 1：结构化现状，不改变主流程

目标：让当前逻辑可观察、可回放。

修改位置：

- contracts.py / schemas/：增加 ModeDecision、ReflectionVerdict、PlanStep 的契约，或先在 agent_loop 内部定义兼容 dataclass。
- agent_loop.py：让 mode、reflection、replan、step 输出都通过统一 serializer 进入 result 和 trace。
- tracer.py：记录 mode decision、reflection verdict、replan reason 和 plan version。

验收：旧的 test_loop.py --only-a、test_runtime_context.py、test_stream.py 全部保持通过；新增 JSON 可序列化和字段兼容测试。

### Phase 2：升级模式路由

把现有启发式拆成三个可测试维度：

1. Complexity
   - 多文件、对比、汇总、分阶段、需要修改并验证，提升复杂度。
   - 单点读取、简单问答、固定目标，降低复杂度。
2. Determinism
   - 已知固定步骤的任务可以 plan。
   - 需要先探索再决定路径的任务先 react。
3. Quality requirement
   - 代码修改、正式文档、用户明确要求测试/引用时启用 reflection。
   - 简单闲聊不需要额外质量层。

建议的初始决策矩阵：

| 条件 | 默认模式 |
|---|---|
| 无工具、低复杂度、普通质量 | direct |
| 需要工具、低到中复杂度、探索性强 | react |
| 多目标、步骤可拆、需要过程状态 | plan |
| plan 且错误代价高 | plan + reflection |

这不是删除原来的关键词规则，而是把关键词作为 features，再由统一策略计算结果。配置强制模式仍优先于自动判定。

### Phase 3：加入显式计划变化信号

在工具结果和步骤状态中记录：

- precondition_failed：计划假设不成立。
- new_fact：发现会影响后续步骤的新事实。
- user_constraint_changed：用户补充或修改要求。
- missing_evidence：结果存在，但无法证明交付完成。
- blocked：继续执行需要用户决定。

只有这些信号之一成立，且反思给出 next_action=replan，才允许调用 _replan()。新步骤必须绑定 trigger、plan_version 和 source_step。

### Phase 4：把 Reflection 变成质量门

Reflection 只在以下情况触发：

- 步骤失败且未反思。
- 步骤完成但结果为空、过短或没有工具证据。
- 所有步骤完成且任务质量要求为 high。

质量门不直接让模型无限改写。它按 verdict 决定：

- enough=true：收口。
- enough=false 且 next_action=replan：进入有限 Replan。
- enough=false 且 next_action=retry：只重试当前步骤，受 retry budget 限制。
- next_action=ask_user：挂起并返回结构化问题。
- unknown：走保守策略，优先收口或交给一次 meta 决策，不能循环。

### Phase 5：建立范式基线

扩展 eval_tasks.py / eval_runner.py，为相同任务集提供三种运行配置：

- baseline-react
- baseline-plan-reflect
- baseline-plan-no-reflect

必须同时保存：

- 最终答案和 stopped_by。
- mode、actions、plan、reflection、replans。
- tool_trace 中的失败、重复和实际工具次数。
- token、秒数和各 stage 用量。
- 任务是否完成、证据是否齐全、是否需要人工介入。

只有当 plan-reflect 在目标任务集上提高质量且成本可接受，才默认启用更强的质量门。

## 预算和上下文优化的衔接

本方案不在当前阶段重写上下文系统，但为 M02 Prompt Assembly 预留边界：

system | history | skill | retrieval | tool_result | output

每一段都应能独立估算、裁剪和记账。Agent Loop 只消费 ContextPack，不自己拼接所有 prompt。这样 Reflection 可以读取“证据摘要”，而不是重新携带所有工具原文。

当前可先做的低风险修复：

- 超长单条工具结果仍保留首尾和错误摘要，不让历史全部为空。
- 记录工具结果的截断原因和原始长度。
- 把 _carried_context() 的文本结果逐步迁移为 summary、evidence、errors 三类字段。

## 文件落点

| 文件 | 作用 | 优先级 |
|---|---|---|
| agent_loop.py | 保持主循环，接入结构化决策、反思和 replan | P0 |
| contracts.py、schemas/ | 稳定边界类型和 JSON 兼容 | P0 |
| task_ledger.py | 未来承接计划、步骤、依赖、证据和状态 | P1 |
| prompt_builder.py | M02 统一上下文拼装和分段预算 | P1 |
| tracer.py | 记录决策依据、质量门和成本 | P1 |
| eval_runner.py、eval_tasks.py | 范式组合和回归基线 | P1 |
| reflexion.py | 只保存筛选后的跨请求教训 | P2 |

## 明确暂不做

- 不因为文章提到多种范式就引入 Multi-Agent。
- 不让每个步骤都无条件 Replan。
- 不在没有基线时直接切换强模型规划、弱模型执行。
- 不把 Reflection、Reflexion、RAG 合并成一个“记忆系统”。
- 不把自由文本结论直接当作权限或执行依据。

## 验收矩阵

| 场景 | 预期 | 关键证据 |
|---|---|---|
| 简单问候 | direct，一次模型调用，不带工具 | mode decision、tool_trace 为空 |
| 单文件读取 | react，工具结果决定回答 | 工具调用成功，结果含来源 |
| 多文件对比 | plan，每步独立执行，最后汇总 | plan、step status、carry summary |
| 工具参数错误 | ReAct 有限修复，不能无限重试 | error_kind、retry_count、stopped_by |
| 已完成但证据不足 | Reflection 触发并补证据或收口 | verdict.evidence、next_action |
| 原文件不存在 | 记录 precondition_failed，必要时 Replan | trigger、plan_version、新步骤 |
| 反思输出非法 JSON | 不崩溃、不死循环、保守收口 | unknown verdict、meta 或 finish |
| 预算耗尽 | 立即收口并保留已有结果 | budget_guard、stage usage |
| Reflexion 召回 | 只注入相关短教训 | lesson、goal、trace |

## 完成标准

完成本方案不等于代码行数增加。真正的完成条件是：

1. 路由选择有可解释理由。
2. 计划和反思结果可 JSON 序列化、可在 trace 中回放。
3. Replan 只由明确变化或缺口触发，并有成本上限。
4. 新旧测试都通过，真实模型和假模型的结论分开记录。
5. 评测能回答“质量提升是否值得额外 token 和延迟”。

## 相关笔记

- [[08-Agent范式-ReAct-Plan-Execute-Reflection]]
- [[04-Spark-Harness模块架构]]
- [[05-分阶段实施路线]]
- [[06-质量评测与安全策略]]
- [[07-术语与设计决策]]
