---
title: 开源 Harness 对比与 Spark Agent Loop 借鉴
date: 2026-09-25
tags:
  - harness
  - agent-loop
  - open-source
  - architecture
---

# 开源 Harness 对比与 Spark Agent Loop 借鉴

## 核心结论

OpenClaw、Pi Agent、OpenHands、SWE-agent 和 LangGraph 共同说明：成熟 Harness 的关键不是更长的 Prompt，而是把决策、执行、状态、事件、恢复和权限拆成可以测试的模块。

当前项目已经有 direct/react/plan、Reflection、Replan、BudgetLedger、RuntimeContext、Session Store 和 Trace。最值得吸收的是：

- `Action -> Observation` 工具协议。
- 可序列化 RunState 与 checkpoint。
- 统一事件流和轨迹回放。
- ContextPack 分段预算与压缩报告。
- Capability Registry + ApprovalGate。

不建议现在引入完整多 Agent、长驻 Gateway、容器编排或图框架。

## 设计映射

| 外部方向 | 对当前代码的帮助 | 当前落点 |
|---|---|---|
| OpenClaw：长驻运行时与会话分层 | 将一次请求 Loop 与跨请求/后台运行时分开 | `agent_loop.py`、`session_store.py`、未来 `run_manager.py` |
| Pi Agent：事件流、压缩、steering/follow-up | 让 SSE/UI 按事件更新，支持暂停和用户插话 | `agent_stream.py`、`tracer.py`、未来 checkpoint |
| OpenHands：Agent/Runtime/Action/Observation 分离 | 工具执行和模型决策互不侵入，失败可分类 | `tools.py`、`schemas/tool.py`、`agent_loop.py` |
| SWE-agent：窄工具与 trajectory | 降低裸执行风险，增强回放和评测 | `tools.py`、`eval_runner.py`、`tracer.py` |
| LangGraph：状态图和 checkpoint | 为未来 DAG、暂停、恢复提供参考 | `runtime_context.py`、未来 `RunState` |

## 当前改造顺序

1. 先结构化 Action/Observation。
2. 再统一 trace/SSE 事件。
3. 再保存可恢复 RunState。
4. 再做 ContextPack 和压缩。
5. 再补工具风险、审批和幂等。
6. 最后用轨迹评测决定是否做 DAG、并行或多 Agent。

详细方案见：

- [[10-Agent Loop 优化方案：上下文工程、任务拆分与反思闭环]]
- [[04-Spark-Harness模块架构]]
- [[06-质量评测与安全策略]]
- [Open Source Harness 对比方案](../plans/2026-09-25-open-source-harness-comparison.md)

## 证据边界

本轮已核验当前仓库代码；外部 GitHub raw 访问受本机 SSL/网络限制，外部部分是公开设计方向整理，具体版本源码仍需后续联网复核。不要把这份笔记当成某个项目当前提交的 API 文档。

