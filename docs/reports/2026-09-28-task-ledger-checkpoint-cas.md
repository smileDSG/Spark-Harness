# M03 Task Ledger：Checkpoint/CAS 第二切片

**日期：** 2026-09-28  
**状态：** 第二切片完成；独立账本表已补齐，事件投影和前端展示仍未完成

## 1. 本轮目标

把第一切片的 Task Ledger 接入已有 RunState/SQLite Checkpoint 主链路，确保：

1. 账本随 RunState 一起持久化和恢复；
2. 账本更新和外层 `state_version` 使用同一次 CAS；
3. 并发旧版本写入只能有一个成功，旧写入不能覆盖新账本；
4. 恢复后从持久化账本继续，而不是重新从自然语言或旧步骤猜测。

## 2. 实现

### 2.1 RunState 嵌套账本

`schemas/state.py` 新增可选字段：

```python
task_ledger: TaskLedger | None = None
```

它是向后兼容的：旧 checkpoint 没有该字段时仍能加载，`TaskLedgerController.from_run_state()` 会按旧的 steps/core_intent 适配；新 checkpoint 优先使用已保存的账本。

### 2.2 原子提交

`TaskLedgerController.commit_to_checkpoint(state, expected_state_version=...)` 做四件事：

1. 校验调用方手里的 RunState 版本仍是 expected version；
2. 深拷贝 RunState，把账本结论回写到 steps、status、current step 和 `task_ledger`；
3. 把外层 `state_version` 增加 1；
4. 调用已有 `checkpoint_store.save_checkpoint(..., expected_state_version=...)`。

因此账本不会先保存、RunState 后保存，也不会出现两个成功但互相覆盖的写入。

账本自己的 `TaskLedger.state_version` 仍表示账本内部迁移次数，外层 `RunState.state_version` 表示 checkpoint CAS 版本，两个字段职责不同。

### 2.3 恢复一致性

恢复时如果 checkpoint 中有 `task_ledger`，控制器直接从它恢复；如果没有，才兼容地从 RunState 的目标、意图和 steps 生成账本。账本 `run_id` 与 RunState 不一致会拒绝恢复或提交，避免跨运行污染。

## 3. 独立账本投影

checkpoint_store 新增 task_ledgers 表和 save_task_ledger/load_task_ledger。RunState checkpoint 保存时，如果包含显式账本，会在同一个 SQLite 事务中更新独立表；独立写入也支持账本自己的 state_version CAS。它是查询投影和恢复兜底，不是第二个可以绕过 RunState CAS 的写入口。

## 3.1 本轮新增验证

- 独立 task_ledgers 表 round-trip；
- 账本级旧 state_version 冲突；
- 显式账本随 RunState checkpoint 同事务保存。

## 3. 测试设计

`test_task_ledger_checkpoint.py` 覆盖：

- 持久化后重新加载，账本状态、事实和步骤结论不丢失；
- 一次账本提交同时推进 RunState CAS 版本；
- 两个线程基于同一旧版本提交时，恰好一个成功、一个收到 `CheckpointConflictError`；
- 最终 checkpoint 保留胜者账本，没有被旧 writer 覆盖。

## 4. 验证结果

- `test_task_ledger.py`、`test_checkpoint_store.py`、`test_task_ledger_checkpoint.py`：12 passed；
- 与契约、RunState、Progress、RunEvent 回归合计：56 passed；
- Python AST 检查：通过；
- `git diff --check`：通过。

## 5. 问题记录

### ISSUE-M03-002：账本只写入 budget_snapshot，恢复存在漂移风险

**现象：** 第一切片虽然能把账本快照塞入 `budget_snapshot["task_ledger"]`，但这只是兼容性字典，不是 RunState 的显式契约字段；不同调用方可能只更新 steps 或只更新字典。

**原因：** 第一切片刻意不替换 Agent Loop 主状态源，尚未定义账本和 checkpoint 的原子边界。

**解决：** 增加可选 `RunState.task_ledger`，控制器回写时同步设置；新增 `commit_to_checkpoint()`，统一走外层 state-version CAS。旧字典保留作兼容快照，但恢复优先使用显式账本。

**验证：** round-trip 和并发 CAS 测试通过。

### ISSUE-M03-003：两个 worker 可能用旧账本覆盖新结论

**现象：** 两个恢复请求都从同一个 checkpoint 读取后，各自写入不同事实。

**解决：** 提交必须携带 expected `RunState.state_version`；SQLite 条件更新保证只有一个 writer 成功，失败 writer 必须重新加载最新账本后再决定是否合并。

**验证：** 双线程测试结果为 `1 committed + 1 conflict`。

## 6. 当前边界

- 当前 RunState 仍保留嵌套账本作为恢复快照；独立 `task_ledgers`/`task_ledger_events` 查询投影已在第三切片补齐，但不能绕过主提交入口随意双写；
- 还没有把账本变更投影为标准 RunEvent；
- Agent Loop 主路径仍以兼容的 AgentState/RunState 为主，调用方需要显式调用 controller commit；
- 前端还没有任务步骤进度展示；
- 冲突后自动 merge 不是本轮行为，必须先重新加载并根据新证据重算账本。

## 7. 面试表达

“我没有把 Task Ledger 另存成第二个独立真相源，而是先把它作为 RunState 的显式嵌套契约，并让账本提交复用 checkpoint 的 `state_version` CAS。这样恢复时拿到的是同一份任务结论，两个 worker 同时更新时只有一个能提交，另一个必须基于最新账本重算，避免旧步骤覆盖新证据。”
