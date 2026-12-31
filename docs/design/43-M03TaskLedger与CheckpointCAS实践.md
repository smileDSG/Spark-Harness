---
title: M03 Task Ledger 与 Checkpoint CAS 实践
date: 2026-09-28
tags:
  - task-ledger
  - checkpoint
  - cas
  - interview
---

# M03 Task Ledger 与 Checkpoint CAS 实践

## 一句话

Task Ledger 记录“当前任务已经确认了什么”，Checkpoint 记录“进程中断后从哪里恢复”；第二切片让它们在同一个 RunState 和同一个 CAS 版本里提交。

## 这次修了什么

第一切片把账本作为控制器和适配器，但主要回写到 `budget_snapshot["task_ledger"]`。这能做兼容验证，却不是显式契约，恢复时可能出现 steps、字典和账本互相不一致。

现在 `RunState` 有可选的 `task_ledger` 字段。新 checkpoint 直接保存它；旧 checkpoint 没有该字段时仍按旧 steps/core_intent 兼容生成。

## 两个版本不要混淆

| 字段 | 作用 |
|---|---|
| `TaskLedger.state_version` | 账本内部发生了多少次状态迁移 |
| `RunState.state_version` | checkpoint 的并发 CAS 版本 |

账本每次 `start_step/record_step/pause/resume` 会推进自己的版本。提交 checkpoint 时，外层版本必须等于调用方读取时的 expected version，成功后外层版本加一。

## 提交流程

```text
读取 RunState(version=4)
  -> 从 task_ledger 恢复 Controller
  -> 写入步骤事实和证据
  -> commit_to_checkpoint(expected=4)
       -> 回写 task_ledger + steps + status
       -> 保存 RunState(version=5)
       -> SQLite WHERE state_version=4
```

如果另一个 worker 已经把版本推进到 5，当前提交会收到 `CheckpointConflictError`。不能直接重试旧对象，否则会把旧账本覆盖回去；正确做法是重新加载 version=5，再根据新账本和新证据重算。

## 遇到的问题和解决方式

### 账本放在兼容字典里不够可靠

**问题：** `budget_snapshot` 不是账本契约，调用方可以只改 steps，不改字典。

**解决：** 增加 `RunState.task_ledger`，旧字典保留兼容，但恢复优先读显式字段。

### 并发提交会覆盖

**问题：** 两个请求拿到相同旧版本，各自完成不同事实后直接保存。

**解决：** 用同一个 `RunState.state_version` 做条件更新；一个成功，一个冲突，冲突方重新读取后再决策。

### 为什么不马上建独立账本表

当前 RunState/Checkpoint 已经是恢复主链路。立即新增独立表会产生双写和双 CAS。先证明嵌套账本的原子恢复，再把事件流和查询投影拆到独立表，边界更清楚。

## 测试

- round-trip：重启后账本状态、事实、步骤状态保持一致；
- CAS：一次提交同时保存账本和 RunState 新版本；
- 并发：两个旧版本 writer 只有一个成功，最终快照保留胜者；
- 兼容：无 `task_ledger` 的旧 checkpoint 仍可从旧字段适配。

本轮定向测试 12 passed，和契约、RunState、Progress、RunEvent 回归合计 56 passed。

## 独立账本投影

在第二切片收口时，checkpoint_store 增加了 task_ledgers 表。它和 RunState checkpoint 在保存显式账本时处于同一个 SQLite 事务，支持 save_task_ledger/load_task_ledger 以及账本内部版本的 CAS。它是查询投影和恢复兜底，不允许绕过 RunState 的外层 CAS 成为第二个写入真相源。

## 当前边界

标准 RunEvent 投影、自动冲突合并和前端步骤进度仍未完成；独立快照/事件表已在 [[44-M03TaskLedger事件投影实践]] 补齐。当前提交仍是显式调用 controller 的垂直切片，不代表 M03 完成。

## 面试回答

“我把 Task Ledger 放进 RunState 的 checkpoint，而不是让它和 RunState 各自持久化。账本更新走同一个 state-version CAS，恢复拿到的是一致的任务结论。并发冲突时不做盲目覆盖，而是重新加载最新账本后重算。这解决的是恢复一致性和旧 writer 覆盖问题。”
