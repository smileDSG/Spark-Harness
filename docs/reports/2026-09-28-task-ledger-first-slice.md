# M03 Task Ledger 第一切片

**日期：** 2026-09-28  
**状态：** 第一切片完成，暂未替换 Agent Loop 主状态源

## 做了什么

新增 `TaskLedger` 契约和 `TaskLedgerController`：

- 任务目标、成功标准、约束；
- PlanStep 依赖和当前步骤；
- 结构化证据、任务级错误和下一动作；
- 步骤开始、结果回写、暂停、恢复和快照恢复；
- 与现有 `RunState` 的导入和回写适配。

账本只保存任务结论，不保存完整对话和工具正文。完整正文继续由 Context/Trace 管理。

## 验收

- 步骤依赖未完成时拒绝执行；
- 所有步骤完成且成功标准可在 summary/facts/evidence 中直接匹配时，账本才进入 `completed`；
- `failed/blocked` 步骤让下一动作变成 `replan`；
- 暂停快照可恢复，阻塞任务恢复后仍要求 `replan`；
- RunState 可以生成账本，账本结论可以回写 RunState。

## 验证结果

- `test_task_ledger.py`：通过；
- `test_contracts.py`：40/40；
- `test_run_state.py`：8/8；
- Python AST 检查和 `git diff --check` 通过。

## 边界

这不是完整 M03：Agent Loop 仍以 `AgentState/RunState` 兼容结构运行，账本目前通过适配器接入；还没有 SQLite 独立表、事件投影、并发 CAS 和前端任务进度展示。下一切片再把账本接到 checkpoint 保存路径。
