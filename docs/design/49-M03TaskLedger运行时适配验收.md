# M03 Task Ledger 运行时适配验收

## 结论

Phase 73 已完成：单 worker 运行时的步骤写入统一经过 `TaskLedgerRuntimeAdapter` 和 `TaskLedgerController`。旧 `AgentState/Step` 仍保留，但只承担兼容读取、Prompt、Trace 和返回结构的投影视图。

## 为什么要做这一层

如果工具观察、步骤收口、反思和重规划各自直接修改旧 `Step`，账本只能在 checkpoint 时反向生成，中途会出现状态漂移。适配器把结构化状态先写到账本，再同步旧视图，保证运行时只有一个事实来源。

## 覆盖的写入路径

- 计划生成：成功计划、解析失败和降级单步都初始化 adapter。
- 工具观察：串行、并行只读、审批恢复后的工具结果都调用 `record_observation()`。
- 步骤收口：一次性写入最终状态、摘要、未解决项和工具调用数。
- 反思：写入 reflection、missing、errors、evidence。
- 重规划：重建计划后重新初始化 adapter，避免旧步骤混入新计划。

## 关键问题复盘

### 问题一：账本版本无意义增长

**现象：** 一个步骤结束连续提交三次，工具调用数、running 中间态和最终状态分别产生账本迁移。

**原因：** 收口代码把中间投影当成持久化事实。

**解决：** 先在本轮计算 `final_status` 和 `step_result`，最后只调用一次 `ledger_adapter.record_step()`。中间状态仍可通过运行事件观察，不写入账本快照。

### 问题二：首次计划没有稳定写入口

**现象：** adapter 只在执行步骤时懒初始化，计划失败或降级路径可能继续依赖旧 `Step`。

**解决：** `_make_plan()` 的所有分支都调用 `_reset_task_ledger_adapter()`，保证从计划产生开始就绑定 controller。

### 问题三：旧 checkpoint 兼容与唯一写入口冲突

**解决：** 有 adapter 时禁止直接写旧 `Step`；没有 adapter 时保留最小兼容分支。adapter 的 `sync_to_runtime()` 只做投影，不产生第二次账本写入。

## 面试回答模板

> 我没有直接删除旧状态结构，而是加了一个运行时适配层。TaskLedgerController 保存结构化步骤和证据，AgentState/Step 继续作为兼容投影。计划、工具 observation、步骤收口、反思和 replan 都先写 controller，再同步旧视图。这样可以渐进迁移，也避免新旧两套状态在同一轮内漂移。收口时我还把多次中间提交合并成一次最终提交，降低账本版本增长和 CAS 冲突概率。多 worker 的 owner、租约和取消机制则单独放到下一阶段。

## 验证

- `test_task_ledger.py`：通过
- `test_run_state.py`：9 passed
- `test_run_events.py`：12 passed
- `test_task_ledger_checkpoint.py`：通过
- Python AST：通过
- `git diff --check`：通过

## 下一阶段

后台多 worker 调度需要单独设计任务 owner、lease、抢占、取消、重试和公平性，不能把本阶段的单 worker adapter 直接当成并发调度方案。
