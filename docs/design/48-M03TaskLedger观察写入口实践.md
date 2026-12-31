---
title: M03 Task Ledger 观察写入口实践
date: 2026-09-29
tags:
  - task-ledger
  - agent-loop
  - runtime-adapter
  - interview
---

# M03 Task Ledger 观察写入口实践

## 问题

工具观察原先直接修改兼容运行时的 `Step`。账本只能在 checkpoint 时从 `Step` 反向生成，运行中可能出现两套状态不一致。

## 解决

`TaskLedgerRuntimeAdapter` 持有 `TaskLedgerController`：

```text
ToolObservation
  -> TaskLedgerController.record_observation()
  -> facts / evidence / errors / unresolved / retry_count
  -> 同步旧 Step 投影视图
```

串行工具、并行只读工具和审批恢复路径都使用同一个适配器入口。旧 `Step` 仍用于现有 prompt、Trace 和返回结构，但不再是这条观察数据的主写入口。

## 遇到的问题

第一次补丁重复创建了一个新的运行时适配器，和工作区已有的 `TaskLedgerRuntimeAdapter` 形成两套实现。回归暴露后删除重复类，统一复用已有适配器。

## 验证

- Task Ledger 测试通过；
- `test_run_state.py`：9 passed；
- `test_run_events.py`：12 passed；
- Python AST 和 `git diff --check` 通过。

## 当前边界

步骤最终状态、反思和重规划仍需要迁移到同一 controller；后台多 worker 调度仍未实现。
