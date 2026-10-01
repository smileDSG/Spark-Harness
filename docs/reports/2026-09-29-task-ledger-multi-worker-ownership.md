# Task Ledger 多 Worker 所有权与取消控制面

日期：2026-09-29

## 结论

Phase 73 解决了单 worker 内 Task Ledger 的唯一写入口；本阶段继续解决“多个 worker 可能同时处理同一个 run”时谁有权执行、谁有权写 checkpoint、用户如何取消的问题。

本阶段复用已有 `run_leases`，没有再创建第二套 task lease 真相源。新增 `run_controls` 作为取消控制面，并把 owner fence 放进真实存储写事务。

## 当前调用链

```text
POST /agent 或 /agent/stream
  -> agent_loop.run()
  -> acquire_lease(run_id, worker_trace_id)
  -> LeaseGuard.start() 后台续租
  -> 每个动作/模型返回/工具前/ checkpoint 边界检查
  -> save_checkpoint(..., lease_owner=worker_trace_id)
  -> SQLite 事务内重新校验 owner + expires_at
  -> 正常完成、取消失败，或 lease_lost 停止
```

取消路径：

```text
POST /runs/{run_id}/cancel
  -> 校验 checkpoint.session_id 属于当前用户
  -> run_controls.cancel_requested = 1
  -> worker 在安全边界发现取消
  -> 不再调用下一次模型/工具
  -> failed + pause_reason=cancelled
```

## 关键实现

### 1. 写入 fence

`checkpoint_store.save_checkpoint()`、`save_task_ledger()`、高风险 operation started/observation 都支持 `lease_owner`。带 owner 时，函数先在 `BEGIN IMMEDIATE` 事务内读取 `run_leases`，要求：

- lease 存在；
- owner_id 与调用方一致；
- expires_at 尚未过期。

不满足时抛出 `LeaseLostError`。这样“旧 worker 已经 pulse 过，但在保存前被新 worker 接管”的窗口也不能写入。

旧调用方不传 `lease_owner` 仍可工作，这是迁移兼容；Agent Loop 的生产路径已经传入 worker owner。

### 2. Heartbeat

现有 `LeaseGuard` 提供：

- `pulse()`：动作边界同步续租；
- `start()`：启动 daemon heartbeat；
- `stop()`：run 正常收口时停止 heartbeat；
- `lost/error`：被接管或续租失败后标记失效。

heartbeat 不负责强杀模型或工具线程。它只保证长调用期间 lease 不会因为没有动作边界而自然过期，并让 worker 在调用返回后的下一安全边界停止。

### 3. Cancel control

新增 `run_controls`：

| 字段 | 含义 |
|---|---|
| `run_id` | 运行主键 |
| `cancel_requested` | 是否请求取消 |
| `cancel_reason` | 用户停止、系统停止等原因 |
| `requested_by` | 发起取消的账号 |
| `requested_at` | 请求时间 |

取消写入是幂等的，重复点击只更新最后一次原因和时间。取消状态不删除 lease，也不伪造工具结果。

### 4. API

- `GET /runs/{run_id}`：返回 `task_id/status/phase/state_version/pending_input_kind/cancel/lease` 紧凑摘要。
- `POST /runs/{run_id}/cancel`：只能取消当前账号 session 下的 run。

两者都先加载 checkpoint，再调用 `session_store.session_exists(..., owner=...)`。接口不返回 goal、facts、完整工具输出或上下文。

## 为什么这样设计

### Lease 和用户 owner 分开

用户 owner 决定“能不能访问这个 run”；lease owner 决定“哪个 worker 能继续执行和写入”。前者是账号身份，后者是一次 worker 实例身份，不能合并。

### 取消和租约分开

用户取消是业务意图；lease 过期是 worker 失联。若删除 lease 代表取消，会无法区分“用户主动停止”和“旧进程崩溃后被接管”，恢复、审计和 UI 都会失真。

### 不新增 `cancelled` 状态

当前 `RunState.status` 只允许 `running/paused/completed/failed`。本阶段使用 `failed` + `pause_reason=cancelled`，保持旧 checkpoint、状态机、前端和事件兼容；API 用 `stopped_by=cancelled` 表示本次输出原因。

## 测试

新增/更新回归覆盖：

- 未过期租约竞争和过期接管；
- heartbeat 被新 worker 接管后标记 lost；
- 旧 worker 不能用 checkpoint 覆盖新 owner 状态；
- run control 幂等与 `RunCancelledError`；
- 已取消恢复运行不调用模型，并持久化 failed/cancelled；
- 状态查询和取消 API 的 session owner 隔离；
- Task Ledger、RunEvent、循环稳定性和 CAS 兼容回归。

本阶段定向回归：`56 passed`。一个 `test_agent_memory_e2e.py` fixture 因 Windows 临时目录 ACL 拒绝未进入断言，属于环境限制。

## 未完成边界

当前 `/agent/stream` 的后台线程已经使用同一 lease/control，但还没有持久化任务队列、supervisor、优先级、公平调度或进程启动扫描。下一模块应实现：

1. 持久化后台任务表和任务状态查询；
2. supervisor 扫描 pending/running 任务并按 lease 接管；
3. 用户/优先级/等待时间的公平调度；
4. `lease_expired`、`reclaimed`、`cancelled` 标准 RunEvent；
5. connector/tool 的 cooperative cancellation。
