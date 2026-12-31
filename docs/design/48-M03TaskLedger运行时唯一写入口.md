---
title: M03 Task Ledger 运行时唯一写入口
date: 2026-09-29
tags:
  - task-ledger
  - agent-loop
  - state
  - recovery
---

# M03 Task Ledger 运行时唯一写入口

## 一句话理解

`Step` 还保留，但它不再负责写任务结论；运行时先写 `TaskLedgerController`，再把结论同步回 `Step` 供旧代码读取。

## 为什么要适配层

直接删除旧 `Step` 会同时破坏 prompt、Trace、返回值和旧 checkpoint。继续让 `Step` 和 Ledger 各写各的，又会出现“步骤显示完成、账本仍 running”这类状态漂移。因此采用 controller 写入、Step 投影的渐进迁移。

## 运行路径

1. Plan 生成或 Replan 后创建 `TaskLedgerRuntimeAdapter`；
2. 工具返回时通过 `record_observation` 写 facts、evidence、errors、unresolved、retry_count；
3. 执行收口通过 `record_step` 写 summary、tool_calls、acceptance criteria 和最终状态；
4. Reflection 通过同一个入口写 reflection、缺口和证据；
5. `sync_to_runtime()` 更新旧 Step，供 prompt、Trace 和返回值继续使用；
6. checkpoint 边界仍由 `RunState.task_ledger` + CAS 持久化。

## 关键问题

**为什么不直接把 Step 删掉？** 旧链路仍需要它；适配层降低迁移风险。

**为什么不能每次都从 Step 重建 controller？** 重建会丢掉 controller 已经收集但尚未同步的结构化结论；只有计划创建、恢复或 replan 才重建。

**为什么工具正文不进入 Ledger？** Ledger 只保存可恢复的结论；正文继续由 History/Trace 保存，避免任务状态膨胀。

**这个切片解决多 worker 冲突了吗？** 没有。它只解决单 worker 内的双写；多 worker 还需要 owner、租约、取消和公平性策略。

## 验证

- Task Ledger/Checkpoint/RunEvent/RunState/Contracts：50 passed；
- Agent Loop/Loop Stability：31 passed；
- Python AST 通过。

## 实现边界

checkpoint 的 `_sync_run_state()` 仍保留兼容投影，但它是持久化边界同步，不是新的运行时写入口。下一阶段再处理后台任务所有权，不把两个问题混成一个大改动。
