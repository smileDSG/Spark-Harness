# M03 Task Ledger：运行时唯一写入口

**日期：** 2026-09-29  
**状态：** Phase 73 完成

## 1. 问题

Task Ledger 已经可以 checkpoint 和投影事件，但 Agent Loop 仍直接修改兼容 `Step`。这样 controller 和运行时对象都有可能成为写入口，最终会出现步骤状态、事实和账本版本漂移。

## 2. 方案

`TaskLedgerController` 保存结构化结论，`TaskLedgerRuntimeAdapter` 负责把它接到现有 `AgentState/Step`：

```text
Plan / Execute / Reflect / Replan
            |
            v
TaskLedgerRuntimeAdapter
            |
            v
TaskLedgerController -> structured ledger
            |
            v
Step compatibility projection
```

旧 `Step` 没有删除，因为 prompt、Trace、返回值和旧 checkpoint 仍依赖它；但运行时写操作通过 adapter 的 `record_step`/`record_observation` 完成。

## 3. 实现

- `TaskLedgerController.from_runtime_state()`：从兼容 AgentState 建立账本，不反向依赖 `agent_loop`；
- `TaskLedgerRuntimeAdapter.sync_to_runtime()`：只同步结论字段；
- 计划创建和 replan 后重建 adapter；
- observation 回写 facts/evidence/errors/unresolved/retry_count；
- 执行收口回写 summary/tool_calls/acceptance criteria 后的最终状态；
- 反思回写 reflection、missing、errors、evidence；
- checkpoint 仍使用既有 `RunState.task_ledger` 和 CAS，不改变 SSE/Trace 协议。

## 4. 验收

- `test_task_ledger.py`：运行时 adapter 和 observation 回归通过；
- Task Ledger/Checkpoint/RunEvent/RunState/Contracts：50 passed；
- Agent Loop/Loop Stability：31 passed；
- Python AST 通过。

## 5. 重要边界

本切片只收敛单 worker 内的写入口，不包含后台多 worker 任务所有权、租约调度、取消和公平性。`_sync_run_state()` 在 checkpoint 边界保留兼容投影，不能被理解为第二个运行时写入口。

## 6. 面试表达

“我没有直接删除旧的 PlanStep，而是增加运行时适配层：controller 负责写结构化任务事实，旧 Step 只做兼容读模型。这样先消除同一进程内的双写漂移，再把多 worker 所有权问题单独建模。”
