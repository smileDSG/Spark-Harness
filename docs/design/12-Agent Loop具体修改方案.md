---
title: Agent Loop 具体修改方案
date: 2026-09-25
tags:
  - agent-loop
  - implementation
  - harness
---

# Agent Loop 具体修改方案

完整实施文档：[[11-开源Harness对比与Spark Agent Loop借鉴]] 对应的代码落地方案位于：

- [Agent Loop 具体修改方案](../plans/2026-09-25-agent-loop-concrete-modification-plan.md)

## 7 个独立切片

1. ToolAction / ToolObservation：先统一工具动作和结果。
2. RunEvent：统一 trace、SSE 和测试事件。
3. PlanStep / ReflectionVerdict：结构化计划和质量门。
4. PromptContextPack：分段预算、裁剪和压缩报告。
5. RunState / Checkpoint：暂停、恢复和副作用去重。
6. Capability Registry / ApprovalGate：统一能力、风险和审批。
7. Trajectory Eval：回放轨迹并做模式 A/B。

## 第一轮

只做 ToolAction / ToolObservation：

- 扩展 `schemas/tool.py`。
- 在 `_drive()` 前增加工具调用和结果归一化纯函数。
- 保留 `tools.run_tool()`、`run()` 返回和前端事件不变。
- 覆盖合法调用、非法 JSON、工具错误、长结果和旧 trace 兼容。

第一轮完成后停止，不连带修改数据库、checkpoint 或前端。

## 相关笔记

- [[10-Agent Loop 优化方案：上下文工程、任务拆分与反思闭环]]
- [[11-开源Harness对比与Spark Agent Loop借鉴]]
- [[04-Spark-Harness模块架构]]
- [[06-质量评测与安全策略]]

