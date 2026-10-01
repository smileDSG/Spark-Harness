# M03 Task Ledger：Agent Loop 默认接入与标准事件第五切片

**日期：** 2026-09-28  
**状态：** 已完成默认 checkpoint 路径接入、跨运行 event cursor 回归和 CAS 冲突重算安全收口；前端消费仍待后续

## 1. 本轮目标

把 Task Ledger 从“显式调用 controller 才会更新”接到 Agent Loop 的默认 checkpoint 路径：

1. 每次保存 checkpoint 前，从当前兼容 `AgentState/Step` 生成显式 `TaskLedger`；
2. 保存成功后，只把新增账本事件投影到本轮 `RunEvent`/legacy SSE；
3. 保持匿名 legacy 请求不落 checkpoint、不额外产生账本事件；
4. 恢复已有运行时，不重复投影旧事件。

## 2. 实现

### 2.1 默认账本同步

`agent_loop.persist_checkpoint()` 在保存前调用：

```text
_sync_run_state(AgentState -> RunState)
  -> TaskLedgerController.from_run_state(prefer_embedded=False)
  -> apply_to_run_state(RunState.task_ledger)
  -> save_checkpoint(CAS)
```

`prefer_embedded=False` 很关键：当前回合的步骤可能已经被旧兼容运行时更新，不能直接拿恢复时的旧嵌套账本覆盖新 steps。

### 2.2 事件投影

运行开始时记录已有账本事件的最大 `event_id`。每次 checkpoint 成功后调用 `load_task_ledger_events(after_event_id=...)`，只把新事件传给 `EventSink.accept_task_ledger_event()`。

标准事件类型为 `task_ledger_changed`，旧 SSE 继续收到 `type=task_ledger` 的兼容事件。事件序列、trace_id、run_id 和 step_id 由现有 EventSink 统一生成。

### 2.3 恢复边界

恢复同一个 run 时，旧事件先作为 cursor 基线，不会在新的 trace 中重复发送；本次恢复产生的新账本变化才进入新的 RunEvent 序列。

## 3. 验证

新增行为测试：带 `session_id` 的默认 Agent Loop 运行会产生 `task_ledger_changed`，事件 payload 有账本事件类型但不包含完整 goal；暂停后恢复同一个 run 时只投影增量事件。

跨运行回归具体验证：

- 第一次运行暂停并保存 `run_state.task_ledger`；
- 第一次事件为 `created`，同时有标准 `task_ledger_changed` 和 legacy `task_ledger`；
- 恢复时以旧账本最大 `event_id` 为 cursor，不再次发送 `created`；
- 恢复产生的新标准事件 `ledger_event_id` 全部大于旧 cursor，legacy 帧数量与标准事件一致；
- 数据库中 event id 保持唯一。

- `test_run_events.py`：17 passed；
- Agent Loop、EventSink、Task Ledger、Checkpoint、Contracts 相关回归：39 passed；
- 扩展回归：`58 passed`；
- Python AST：通过；
- `git diff --check`：通过。

## 4. 问题记录

### ISSUE-M03-007：账本事件有存储接口但没有主路径调用

**现象：** 第三切片可以写入和读取 `task_ledger_events`，但正常 Agent Loop 仍只保存 RunState，UI/Trace 看不到账本变化。

**解决：** 在 `persist_checkpoint()` 中统一生成账本、保存 checkpoint，并用 event cursor 增量投影到 EventSink；不修改工具执行和模型调用流程。

### ISSUE-M03-008：恢复时重复发送历史事件

**风险：** 每次恢复都从 event ID 0 读取，会把旧账本变化重复塞进新 trace 和 SSE。

**解决：** 获取租约前读取当前最大 event ID 作为 cursor；本次只发送保存后新增的事件。

## 5. 当前边界

- 目前标准事件是运行内事件和 legacy SSE 投影，尚未做前端专门的任务进度组件；
- CAS 冲突会以最新 checkpoint 为基线重算安全字段；连续冲突、胜者已结束或快照不存在时返回 `checkpoint_conflict` 并停止旧 worker，不做任意字段级 merge；
- 无 checkpoint 的匿名 legacy 请求不会产生 Task Ledger 持久化事件，这是兼容行为；
- Task Ledger 仍由兼容 `Step` 转换而来，后续可将 controller 提升为计划步骤的唯一写入口。

## 6. 面试表达

“我把账本接入 checkpoint 的默认保存点，而不是在每个工具分支里重复写。保存前把兼容运行时步骤转换成 Task Ledger，保存成功后用 event_id 游标只投影新增变化到 RunEvent。这样恢复不会重复历史事件，旧 SSE 也能继续工作，工具执行链路不需要知道账本存储细节。”
