# M03 Task Ledger：CAS 冲突重算与安全收口

**日期：** 2026-09-29  
**状态：** 已完成安全重算和 Agent Loop 回归

## 1. 问题

两个 worker 基于同一个 RunState.state_version 保存时，只有一个能通过 CAS。失败 worker 不能原样重试旧对象，否则会覆盖胜者已经提交的事实。

本轮还发现一个更隐蔽的问题：最新 checkpoint 的运行阶段可能是 WAITING_USER，但发生冲突的当前 worker 已经在 EXECUTING。如果只替换状态对象，最后收口会非法地执行：

```text
WAITING_USER -> DONE
```

## 2. 处理规则

```text
CAS conflict
  -> load latest checkpoint
  -> latest ledger as truth baseline
  -> merge only safe structured deltas
  -> restore current worker active phase
  -> retry with latest expected state_version
  -> success: continue
  -> repeated conflict / finished winner / missing snapshot: checkpoint_conflict and stop
```

可合并字段：

- facts、evidence、errors、unresolved：去重追加；
- retry_count、tool_calls：取较大值；
- 步骤状态：只允许 pending/running 向 done/failed/blocked 单调推进；
- 最新账本的已完成状态不会被旧 worker 回退。

不做的事情：

- 不把完整旧 RunState 覆盖回最新版本；
- 不做任意字段的静默合并；
- 不在连续冲突时无限重试；
- 不让旧 worker 在保存失败后继续调用模型和总结。

## 3. 实现位置

- task_ledger.py：TaskLedgerController.recompute_after_conflict；
- agent_loop.py：persist_checkpoint 的 CAS 重试、phase 恢复和冲突终止；
- 标准事件：run_finished 的 stopped_by=checkpoint_conflict 及冲突摘要；
- test_task_ledger_checkpoint.py：纯账本事实重算；
- test_run_events.py：真实 Agent Loop 一次冲突成功和连续冲突停止。

## 4. 测试证明

- 一次冲突：加载最新 paused checkpoint，重算后用新版本提交，运行最终 done，数据库为 completed；
- 连续冲突：三次尝试后返回 checkpoint_conflict，未调用总结模型，数据库仍保持冲突前胜者版本；
- 回归：两个文件共 24 passed。

## 5. 仍然有限制

这里的“重算”是当前请求内、有界、结构化的重算，不是后台无限恢复。未来如果要让多个 worker 长时间协作，应先定义任务所有权/租约和冲突合并策略，再考虑后台调度。
