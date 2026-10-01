---
title: Agent 范式：ReAct、Plan-and-Execute 与 Reflection
tags:
  - agent/patterns
  - harness/orchestration
  - research
aliases:
  - 三种 Agent 范式
---

# Agent 范式：ReAct、Plan-and-Execute 与 Reflection

## 来源与证据边界

- 来源：[小林面试笔记：ReAct、Plan-and-Execute、Reflection 三种范式](https://xiaolinnote.com/ai/agent/6_three_patterns.html)
- 本笔记整理网页文章中的观点，并把它们映射到本仓库的实际代码。
- “文章观点”描述资料本身；“项目事实”来自当前代码；“工程推导”是针对本项目的建议，必须通过测试和评测确认。

## 一句话结论

ReAct、Plan-and-Execute、Reflection 不是三个必须互斥的 Agent 产品。更实用的组合是：

Plan-and-Execute：控制长任务的外层节奏。

每个计划步骤内部使用 ReAct：观察、调用工具、根据结果继续行动。

Reflection：在失败或收尾时检查结果是否足够。

Dynamic Replan：只有原计划前提改变或出现明确缺口时，补剩余步骤。

Reflexion：把经过筛选的失败经验保存给未来请求。

Reflection 是质量层，不是第三个与 ReAct、Plan-and-Execute 平行的主循环。

## 三种范式

| 范式 | 基本循环 | 优点 | 主要风险 | 适合本项目的场景 |
|---|---|---|---|---|
| ReAct | 思考 -> 行动 -> 观察 -> 再思考 | 灵活，适合步骤不确定、需要探索的任务 | 长任务容易跑偏、重复调用或陷入循环 | 查文件、定位问题、工具结果决定下一步的任务 |
| Plan-and-Execute | 先生成计划 -> 逐步执行 -> 汇总 | 进度可见，长任务不容易忘记目标，可识别独立步骤 | 初始计划可能僵化，遇到新事实需要调整 | 多文件对比、资料整理、分阶段修改 |
| Reflection | 生成 -> 评估 -> 改进或收口 | 能发现遗漏、弱证据和未完成要求 | 增加模型调用、延迟和死循环风险 | 代码修改、正式文档、需要验证的复杂答案 |

### ReAct

ReAct 把规划和执行混在一个短循环中。模型先基于当前 observation 决定 action，工具返回新的 observation，然后继续判断。它的价值不是让模型多想几次，而是让工具结果真正改变下一步。

工程上必须提供三个边界：

1. 最大循环轮数，防止任务无限执行。
2. 重复调用检测，防止相同工具和参数不断重试。
3. 工具错误的结构化回馈，让模型知道是参数错误、权限问题、路径问题还是外部服务失败。

本项目的 agent_loop.py 中的 _drive() 已经包含最大轮数、预算检查、重复调用检测和工具结果回填，属于一个受限 ReAct 内核。

### Plan-and-Execute

Plan-and-Execute 先把目标拆成可执行步骤，再逐步完成。它把计划从模型的短期注意力中外显出来，使状态可以被前端、trace 和后续反思读取。

计划不能只是一组漂亮的字符串。至少应能表示：

- 步骤目标
- 当前状态
- 依赖关系
- 执行结果
- 证据或变更文件
- 失败原因
- 是否需要重试或人工确认

本项目目前的 Step 已有 id、goal、status、result、reflection、tool_calls，但还没有显式依赖、证据、失败分类和计划前提。因此它适合作为 M01/M03 的过渡结构，还不是最终的 Task Ledger。

### Reflection

Reflection 应回答“当前结果是否足够”，而不是重新生成一份答案。它应检查：

- 用户目标是否覆盖
- 每个重要结论是否有证据
- 工具是否真的执行过
- 是否存在明确错误
- 是否还缺少某个交付物
- 继续执行的收益是否值得成本

文章中的简化结果是 enough / reason / missing。对本项目而言，这可以作为兼容输入，但更好的内部结构还需要 errors、evidence、next_action 和 confidence 等字段。

反思必须有硬上限。一个实用规则是：失败步骤触发一次局部反思，全部步骤完成后触发一次收尾反思，重规划次数再设置独立上限。

## Dynamic Replan

Dynamic Replan 不是“每执行一步都重新规划”，而是执行过程中发现原计划的前提发生变化时，只调整剩余部分。

典型触发条件：

- 文件不存在，原步骤无法按原路径执行。
- 工具返回的新事实否定了后续步骤的前提。
- 用户补充了新约束。
- 反思识别出明确且可执行的缺口。
- 某个步骤失败，但失败原因说明另一条路径更合适。

必须遵守：

1. 已完成步骤不可重复添加。
2. 新步骤要说明来自哪个缺口或变化信号。
3. Replan 次数和新增步骤数都要受限。
4. 没有明确缺口时直接收口，不调用 Planner。

当前 _replan() 已经只追加新步骤，也有 config.MAX_REPLANS 上限，但触发主要依赖 Reflection 的 missing 字符串，缺少显式的 plan_changed 信号和收益/成本判断。

## Reflection 与 Reflexion 的区别

| 能力 | 时间范围 | 作用 | 允许保存什么 |
|---|---|---|---|
| Reflection | 当前请求 | 检查本次结果，决定收口或补做 | 当前计划、错误、证据、缺口 |
| Reflexion | 跨请求 | 复用经过筛选的失败经验 | 短教训、适用目标、成功/失败标记 |

Reflexion 不是 RAG，也不是用户事实库。它不应把未经验证的模型猜测当成知识，也不应覆盖当前请求中的新证据。本项目的 reflexion.py 是关键词召回的轻量经验本，当前定位是错题本，而不是语义检索系统。

## 成本与质量取舍

文章提到可以让强模型规划、弱模型执行，但这只是可验证的候选方案，不能直接当作本项目结论。模型切换会引入新的 Provider、预算和一致性问题，必须先有同一任务集上的基线。

至少应比较三种策略：

1. ReAct：不预先规划，按工具结果推进。
2. Plan + 每步 ReAct + Reflection：当前推荐基线。
3. Plan + 每步 ReAct，关闭 Reflection：用于测量反思的真实收益。

每种策略同时记录成功率、任务完成率、工具错误率、重复调用率、重规划次数、token、耗时、人工介入次数和引用/证据完整度。

## 对当前代码的映射

| 文章概念 | 当前代码 | 当前状态 |
|---|---|---|
| ReAct | agent_loop._drive() | 已有受限循环、工具回填、预算和重复调用检测 |
| Plan-and-Execute | run()、_make_plan()、_execute()、Step | 已有计划外层和逐步执行，但计划字段仍偏弱 |
| Reflection | agent_loop._reflect() | 已有失败/收尾触发，输出 enough/reason/missing |
| Dynamic Replan | decide_action()、_replan() | 已有次数上限和追加步骤，但缺少变化信号与收益闸门 |
| Reflexion | reflexion.py | 已有跨请求成功/失败教训，召回仍是关键词匹配 |
| 预算约束 | budget.py、BudgetLedger | 已按阶段记录 controller/react/plan/reflect/replan/summary |
| 任务过程可观测 | trace、tracer.py、emit | 已有动作、工具、反思、重规划事件，但字段仍需结构化 |

## 对 Agent Loop 最有价值的启示

### 1. 路由不能只看关键词分数

当前 _plan_score() 能快速覆盖已有测试，但它只回答“文本里有多少复杂度词”。更合理的路由至少拆成：

- complexity：任务有多少子目标、工具调用和上下文状态
- determinism：步骤是否固定、是否需要探索
- quality_requirement：错误代价是否高、是否需要证据和验证

最终模式可以是 direct、react、plan 或 plan_with_reflection，而不是让一个分数承担全部决策。

### 2. 计划和质量检查要成为可观察契约

如果 Reflection 只返回一段自然语言，控制器只能依赖字符串判断。应让它返回结构化 verdict，并在 trace 中保存触发原因、证据、缺口和下一步建议。

### 3. Replan 要处理“变化”，不是机械补步骤

只有明确缺口、失败类型或前提变化时才 Replan。否则每次收尾都重新问 Planner，会增加成本而不提升质量。

### 4. 评测要比较范式组合，而不是只测最终文本

一个模式看起来回答正确，可能实际调用了过多工具、重复尝试、没有验证或污染了 Reflexion。过程指标必须与最终答案一起进入评测。

## 相关笔记

- [[04-Spark-Harness模块架构]]
- [[05-分阶段实施路线]]
- [[06-质量评测与安全策略]]
- [[07-术语与设计决策]]
- [[09-Agent Loop 优化方案：模式路由与质量闭环]]
