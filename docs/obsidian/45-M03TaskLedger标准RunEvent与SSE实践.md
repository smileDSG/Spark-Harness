---
title: M03 Task Ledger 标准 RunEvent 与 SSE 实践
date: 2026-09-28
tags:
  - task-ledger
  - run-event
  - sse
  - frontend
---

# M03 Task Ledger 标准 RunEvent 与 SSE 实践

## 这次解决什么

Task Ledger 事件表适合查询和审计，RunEvent/SSE 适合把运行中的状态变化推给前端。两者不能直接共用存储格式，所以增加一个明确的映射层：

    TaskLedgerEvent
      -> EventSink.accept_task_ledger_event()
      -> RunEvent(task_ledger_changed)
      -> 旧 SSE 帧(task_ledger)

## 事件里保留什么

只发送紧凑状态：

- task_id；
- ledger_event_id、ledger_event_type；
- RunState 和账本版本；
- 当前状态、下一动作、当前步骤；
- 步骤状态、证据数、错误数。

不发送完整目标、工具正文、对话原文或完整 facts。前端需要原文时仍通过既有 Trace/Session 查询。

## 默认接入后的边界

标准映射完成后，Agent Loop 已经在默认 `persist_checkpoint()` 路径中接入账本投影。仍然不能让多个分支分别写账本，否则会出现：

- 同一个账本变化发两次事件；
- AgentState 和 TaskLedger 状态不同步；
- 恢复后 cursor 失去唯一边界。

当前做法是把写入集中在 checkpoint 保存点，并在运行启动时以已有最大 `task_ledger_events.event_id` 建立 cursor；后续 checkpoint 只投影新增事件。

## 测试

- 标准 task_ledger_changed 事件字段；
- 旧回调收到 type=task_ledger；
- 原有 RunEvent 序列和旧事件兼容；
- 暂停/恢复同一 run 后不重复发送历史账本事件；
- 前端 TypeScript 检查和非破坏性 Vite 构建。

## 面试表达

“账本事件表是查询投影，RunEvent/SSE 是运行时传输，两者通过 EventSink 做显式映射。默认写入集中在 checkpoint 保存点，恢复时用账本 event_id cursor 只投影增量，同时保留 legacy SSE 兼容。”

## 证据

- 实现：run_events.py、schemas/event.py、web/src/types.ts、web/src/components/Workspace.tsx
- 测试：test_run_events.py
- 报告：docs/reports/2026-09-28-task-ledger-runevent-sse.md
