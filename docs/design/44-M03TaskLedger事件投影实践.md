---
title: M03 Task Ledger 事件投影实践
date: 2026-09-28
tags:
  - task-ledger
  - event-log
  - checkpoint
  - interview
---

# M03 Task Ledger 事件投影实践

## 为什么需要事件投影

最新账本只能回答“现在是什么状态”，不能回答“怎么走到这里”。恢复、前端进度和面试复盘都需要知道暂停、重规划、步骤完成等变化，但不应该每次都解析完整 checkpoint JSON。

## 两张表的分工

| 表 | 用途 |
|---|---|
| `task_ledgers` | 当前账本快照，恢复和查询当前状态 |
| `task_ledger_events` | 状态变化轨迹，增量读取和审计 |

真正的业务写入口仍是 `commit_to_checkpoint()`。它把 RunState、账本快照和事件放进同一个 SQLite 事务。独立 `save_task_ledger()` 只用于迁移、初始化和测试，不能让两个入口长期并行写生产状态。

## 事件保存什么

事件只保留：

```json
{
  "status": "paused",
  "next_action": "ask_user",
  "current_step_id": 2,
  "steps": [{"id": 1, "status": "done"}, {"id": 2, "status": "blocked"}],
  "evidence_count": 3,
  "error_count": 1
}
```

不保存完整目标、工具正文、对话消息或完整 facts。需要原文时回到 Session/Trace/工具结果存储按引用查询。

## 事件一致性

```text
CAS 检查 RunState version
  -> 更新 run_checkpoints
  -> 更新 task_ledgers
  -> 插入 task_ledger_events
  -> 一起提交
```

任何一步失败都回滚。并发旧 writer 失败时，不会留下孤立事件。

## 遇到的问题和解决方式

### 没有变化轨迹

**问题：** 只有最新账本，无法增量同步 UI，也无法审计暂停和重规划发生的顺序。

**解决：** 新增 `TaskLedgerEvent` 和 `load_task_ledger_events(after_event_id=...)`。

### 事件与 checkpoint 分开写

**问题：** 事件可能记录了一个最终没有提交的账本状态。

**解决：** 事件插入放入同一个 SQLite 事务；CAS 冲突时一起回滚。

## 测试

- 初始化生成 `created`；
- paused 更新生成 `paused`；
- event ID 增量读取只返回后续事件；
- 并发提交最终只有一个胜者事件；
- 删除账本同步删除事件。

本轮相关测试 23 passed。

## 当前边界

这还不是完整的标准 RunEvent 投影。下一步要把 controller 提交默认接入 Agent Loop，并决定是否把账本事件映射到现有 `RunEvent`/SSE；前端进度展示和自动冲突重算也未完成。

## 面试回答

“快照负责恢复，事件负责增量查询。事件只存紧凑状态摘要，和 checkpoint/CAS 同事务提交。这样既能做审计和 UI 同步，又不会把完整工具输出再次复制到上下文或长期日志里。”
