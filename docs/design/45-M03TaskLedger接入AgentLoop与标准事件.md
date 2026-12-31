---
title: M03 Task Ledger 接入 Agent Loop 与标准事件（Phase 70）
date: 2026-09-28
tags:
  - task-ledger
  - agent-loop
  - run-event
  - interview
---

# M03 Task Ledger 接入 Agent Loop 与标准事件（Phase 70）

## 这一步解决什么问题

前两步已经有账本快照、CAS 和事件表，但如果 Agent Loop 不主动调用，生产运行仍然只保存旧 `RunState`。结果是账本存在，但不是默认事实源，前端和 Trace 也看不到变化。

## 接入点

所有 checkpoint 保存都经过 `persist_checkpoint()`。现在这条路径变成：

```text
AgentState/Step 变化
  -> _sync_run_state()
  -> TaskLedgerController.from_run_state(prefer_embedded=False)
  -> apply_to_run_state()
  -> checkpoint/CAS + ledger snapshot + ledger event
  -> EventSink.accept_task_ledger_event()
```

这里使用 `prefer_embedded=False`，因为当前回合的兼容 `Step` 可能比恢复时保存的账本更新。恢复时仍然优先读嵌套账本；保存当前回合时则以最新运行时步骤为准。

## 为什么要 event cursor

恢复一个旧 run 时，数据库里已经有历史事件。若每次都从头读取，会让新 trace 和 SSE 重复发送旧状态。

因此每次运行启动时记录当前最大 `event_id`。checkpoint 成功后只读取这个 ID 之后的新事件，再交给 EventSink 生成新的 sequence。

## 标准事件和兼容事件

同一个账本变化现在有两种出口：

| 出口 | 事件 |
|---|---|
| 标准内部事件 | `task_ledger_changed`，有 trace/run/sequence |
| 旧 SSE 投影 | `type=task_ledger`，保留旧回调形状 |

这样可以逐步改前端，不要求一次性切换所有消费者。

## 遇到的问题和解决方式

### 事件表没有接入主循环

**问题：** 只提供存储 API 不代表真实运行会写事件。

**解决：** 把账本同步放到唯一的 checkpoint 保存点，避免在工具分支里散落写入。

### 恢复重复投影历史事件

**问题：** 新 trace 会重复发送旧的暂停、完成和重规划事件。

**解决：** 启动时保存最大 event ID，后续只投影新增事件。

## 测试

- 带 `session_id` 的默认 Agent Loop 会产生 `task_ledger_changed`；
- 事件 payload 有账本事件类型，但不包含完整 goal；
- 暂停后恢复同一个 run 时，不重复发送旧的 `created` 事件，只发送更大的 `ledger_event_id`；
- `run_state.task_ledger`、标准事件和 legacy `task_ledger` 帧在真实 `agent_loop.run()` 路径中同时成立；
- 旧测试的 sequence、legacy callback 和 Trace 统计继续通过。

`test_run_events.py`：17 passed；Agent Loop/EventSink/Task Ledger/Checkpoint/Contracts 相关回归 39 passed，扩展回归 58 passed。

## 恢复测试怎么证明 cursor 正确

测试先用含糊目标触发 `ask_user`，让 Agent Loop 保存一个 paused checkpoint。第二次调用传入文件名并恢复同一个 `run_id`：

1. 第一次输出包含 `created`；
2. 第二次输出不包含 `created`；
3. 第二次所有 `ledger_event_id` 都大于第一次的最大值；
4. 旧 SSE 的 `task_ledger` 帧数量与标准账本事件一致；
5. 数据库中的 event id 没有重复。

这里的 cursor 是 `task_ledger_events.event_id`，不是每次 trace 都从 1 开始的 RunEvent sequence。

## 当前边界

匿名 legacy 请求仍不持久化 checkpoint，因此不会产生账本事件。CAS 冲突的有界重算和安全收口已完成；前端任务进度组件、后台多 worker 调度和 controller 作为唯一步骤写入口仍未完成。详见 [[46-M03TaskLedger冲突重算与安全收口]]。

## 面试回答

“我把 Task Ledger 接在 checkpoint 的单一保存点，先从当前运行状态生成快照，再把新增事件投影到标准事件流。恢复时用 event cursor 避免重复历史事件，同时保留 legacy SSE 兼容层。”
