# M03 Task Ledger：RunEvent/SSE 投影切片

**日期：** 2026-09-28  
**状态：** 标准事件映射和 Agent Loop 默认写入口已完成；前端详细进度页、自动冲突重算仍未完成

## 1. 目标

Task Ledger 已经有独立快照和事件投影，但它们还不能直接进入现有 RunEvent/SSE 通道。本切片只解决边界转换和旧流兼容：

- 新增标准事件类型 task_ledger_changed；
- 把紧凑 TaskLedgerEvent 转成 RunEvent；
- 保留旧 SSE 事件出口，转换成 task_ledger 帧；
- 前端能把该帧显示为当前任务状态。

## 2. 实现

EventSink.accept_task_ledger_event() 接受 TaskLedgerEvent 或可验证字典，输出包含 task_id、ledger_event_id、ledger_event_type、state_version、ledger_version、status、next_action、current_step_id、步骤状态和证据/错误计数的标准事件。

旧回调收到 type=task_ledger 的兼容帧。前端 StreamEvent 增加 task_ledger 类型，Workspace 的状态条显示账本状态。

## 3. 为什么不在这里替换 Agent Loop 主状态源

当前 Agent Loop 仍以 AgentState/RunState 为兼容执行状态。若让多个分支同时写 controller 和 RunState，容易形成双写和事件重复。因此默认写入集中在 checkpoint 保存点；TaskLedgerController 尚未成为唯一 PlanStep 写入口。

## 4. 验证

- RunEvent/旧 SSE 投影测试：12 passed；
- Task Ledger、Checkpoint、真实 Trace 相关回归合计：32 passed；
- TypeScript 类型检查：通过；
- Vite 非破坏性构建到 web/dist-phase69：通过；
- 默认 web/dist 构建曾因清理已有 assets 目录遇到 Windows EPERM，未修改原构建目录。

## 5. 当前边界

标准事件映射已经从 Agent Loop 的默认 checkpoint 提交中调用；恢复同一 run 时使用账本 `event_id` cursor，只投影新增事件。前端步骤列表、自动冲突后的重新加载/重算和 controller 唯一写入口仍待后续。
