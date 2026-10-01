# M03 Task Ledger：CAS 冲突自动重载与账本重算

**日期：** 2026-09-29  
**状态：** 已完成一个可回归的自动恢复切片

## 目标

解决 Agent Loop 在 checkpoint CAS 冲突时直接放弃保存的问题。冲突说明当前写者使用的快照已经过期，不能重放旧对象，也不能把本轮已得到的步骤事实静默丢掉。

## 实现

`agent_loop.persist_checkpoint()` 现在在收到 `CheckpointConflictError` 后：

1. 重新加载同一 `run_id` 的最新 `RunState`；
2. 以最新快照为基线重建 `TaskLedgerController`；
3. 合并本轮新增的 facts、evidence、errors、unresolved，列表去重；
4. 终态不会被旧的 pending/running 状态回退；
5. 合并 action_ids、pending tools、observation 和 context snapshot；
6. 重新绑定 `RunStateController` 到新对象；
7. 最多重试两次，仍失败才按原有 strict/非 strict 规则处理。

## 遇到的问题与解决方式

### ISSUE-M03-009：重载后控制器仍绑定旧快照

**现象：** 第一次实现可以重载并保存，但恢复后的数据库状态仍是 `running`。原因是 `durable_state` 被替换成最新副本后，`RunStateController` 仍持有旧对象，最终 `complete()` 修改不到新副本。

**解决：** 重载成功后同步执行 `run_controller.state = durable_state`，保证后续 pause/resume/complete/fail 都作用于待提交的最新对象。

## 验收

- `test_task_ledger_checkpoint.py`：通过；
- 自动冲突重载测试：通过；
- `test_run_state.py`：9 passed；
- `test_run_events.py`：12 passed；
- Python AST：通过。

## 当前边界

- 合并策略只针对结构化任务状态，不合并完整对话、工具正文或任意自然语言日志；
- 同一字段出现互相矛盾的并发终态时保留最新快照的终态，并把本地事实并入账本；
- 仍未把 `TaskLedgerController` 提升为 PlanStep 的唯一写入口；
- 前端尚未消费 `task_ledger_changed` 展示步骤进度。

## 面试表达

“CAS 冲突不能重放旧对象。我把最新 checkpoint 作为基线，只把本轮新增的结构化事实、证据和错误重算进去，并重新绑定运行控制器后有限重试。这样既避免旧 writer 覆盖新状态，也避免本轮已经拿到的结论丢失。”
