---
title: Agent Loop 优化方案：上下文工程、任务拆分与反思闭环
tags:
  - harness/optimization
  - agent-loop
  - context-engineering
  - task-decomposition
  - reflection
---

# Agent Loop 优化方案：上下文工程、任务拆分与反思闭环

> 文档定位：Agent Loop 的早期综合设计背景，重点解释上下文、任务拆分、Reflection 和 Replan 的关系。具体实现请转到 [[12-Agent Loop具体修改方案]]、[[15-PlanStep与ReflectionVerdict实践]]、[[16-PromptContextPack与上下文压缩实践]] 和 [[38-Agent循环稳定性与Harness治理实践]]。

## 结论

当前 Agent Loop 已经具备 direct、react、plan、Reflection、Replan 和 Reflexion 的混合骨架。下一步不应推翻重写，而应先把隐式字符串状态变成结构化契约，再优化上下文隔离和质量门。

推荐顺序：

1. 结构化 ModeDecision、PlanStep 和 ReflectionVerdict。
2. 把前序步骤结果改成 facts、evidence、errors、constraints、unresolved。
3. 让 Reflection 通过明确检查维度和 PASS 机制决定 finish、retry、replan 或 ask_user。
4. 只在明确计划变化或缺口时 Replan。
5. 先记录 DAG 依赖，最后再评估只读步骤并行。
6. 用同一任务集比较 ReAct、Plan+Reflection 和关闭 Reflection 的成本质量。

## 三篇资料对当前 Loop 的帮助

### Agent 范式

第 6 篇资料说明 ReAct、Plan-and-Execute、Reflection 不是三个并列主循环：

- ReAct 负责短程探索和工具调用。
- Plan-and-Execute 负责长任务结构。
- Reflection 负责质量检查。
- Dynamic Replan 处理执行中的计划变化。
- Reflexion 保存跨请求经验。

当前代码已经接近这个组合，缺口在结构化和可度量性。

### 任务拆分

第 7 篇资料说明拆分主要解决上下文窗口和中间状态混乱，而不是简单增加步骤。每个步骤应有明确边界、输出、依赖和验收标准。并行前必须先有 DAG 和安全的只读步骤边界。

对当前 Loop 最直接的改进是：减少前序原文回放，只传递压缩后的事实、证据、错误和未解决项。

### 反思机制

第 15 篇资料说明反思不是随机重试，而是生成 -> 评估 -> 改进。评估要有明确维度，并提供 PASS 出口。改进要同时拿到原始任务、原始结果和评估意见。

对当前 Loop 最直接的改进是：把 enough、reason、missing 扩展为结构化 verdict，并用硬性轮次上限防止反思死循环。

## 第一轮要做什么

第一轮只做低风险结构化改造：

- 保留现有 public run() 返回形状。
- 保留旧 _choose_mode()，新增 ModeDecision。
- 保留 Step.result，增加 evidence、error_kind、acceptance_criteria、plan_version。
- 保留旧 Reflection JSON 解析，新增 errors、evidence、next_action、confidence。
- 将 _carried_context() 改为摘要、证据、错误三段。
- Replan 必须有明确 trigger，不能只因为“还可以更好”就触发。
- 增加 10 到 15 个确定性测试。

## 暂不做什么

- 不默认引入 Multi-Agent。
- 不默认每步 Reflection。
- 不默认每步 Replan。
- 不先做并行写文件或执行命令。
- 不在没有基线时切换多模型 Provider。
- 不把 Reflection、Reflexion、RAG、Session 混成一个记忆系统。

## 详细方案

完整实施方案见：

- [[../plans/2026-09-25-agent-loop-context-task-reflection-optimization]]

相关原始资料：

- [[../sources/2026-09-24-xiaolinnote-agent-patterns]]
- [[../sources/2026-09-24-xiaolinnote-task-split]]
- [[../sources/2026-09-25-xiaolinnote-reflection]]

相关架构笔记：

- [[08-Agent范式-ReAct-Plan-Execute-Reflection]]
- [[09-Agent Loop 优化方案：模式路由与质量闭环]]
- [[04-Spark-Harness模块架构]]
- [[06-质量评测与安全策略]]
