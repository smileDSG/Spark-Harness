# 持久化 Worker 队列恢复与取消安全报告

日期：2026-09-29

## 结论

本切片补齐了持久化任务队列的恢复安全边界。任务描述仍存放在 SQLite 的 `worker_jobs`，worker 通过事务内 claim 竞争执行权；运行中任务的租约过期后可以被新进程接管，取消中的任务也不会因为旧 worker 崩溃而永久卡在 `running`。

本切片没有接入 Redis，也没有把持久化队列冒充成 `/agent` 的默认入口。现有 `/ask`、`/agent`、`/agent/stream` 仍使用单进程 `WorkerSupervisor`；`PersistentWorkerSupervisor` 是下一阶段接入 durable ingestion 的基础组件。

在恢复契约稳定后，本切片又补了两个调度基础：任务可以带整数 `priority`；同一有效优先级内按 owner 最近领取时间轮转，等待每满 60 秒增加一档老化优先级。重试只接受 handler 显式抛出的 `RetryableWorkerError`，并受 `max_attempts` 限制。

## 状态与事件

`worker_jobs` 保存执行状态：

| 状态 | 含义 |
|---|---|
| `queued` | 已持久化，尚未领取 |
| `running` | 当前 worker 持有任务租约 |
| `completed` | 当前 owner 成功收口 |
| `failed` | 当前 owner 失败收口 |
| `cancelled` | 取消请求已安全收口 |

`worker_job_events` 保存紧凑生命周期记录：

- `queued`
- `lease_expired`
- `reclaimed`
- `cancelled`
- `completed`
- `failed`
- `retry_scheduled`

调度元数据：

- `priority`：整数优先级，越大越先调度；
- aging：等待满 60 秒增加一档有效优先级，避免低优先级永久饥饿；
- owner round-robin：同一有效优先级内优先选择最近没有领取任务的 owner；
- `worker_job_owner_state`：持久化保存最近领取时间和 dispatch count，进程重启后不会丢掉轮转事实。

事件与状态更新在同一个 SQLite 写事务里提交。事件只包含 job/run/worker/attempt 等元数据，不复制目标、上下文或工具正文。

## Claim / reclaim 流程

```text
worker 启动或轮询
  -> BEGIN IMMEDIATE
  -> 选择 queued，或 lease 已过期的 running
  -> 写入新 worker_id、attempt、lease_expires_at
  -> 若是接管：记录 lease_expired + reclaimed
  -> COMMIT
  -> handler 前再次检查 cancel_requested
```

SQLite 的 `BEGIN IMMEDIATE` 保证两个进程竞争同一任务时只有一个能完成 claim。旧 worker 即使随后恢复，也不能用旧 worker_id 完成或失败收口，因为 complete/fail 都带 owner 条件。

## 取消安全

取消分两种：

1. `queued` 任务直接变成 `cancelled`，不会被 claim。
2. `running` 任务只写取消请求；当前 handler 返回后，完成/失败收口会尊重取消请求。若旧 worker 已崩溃，租约过期后新 worker 可以接管，但在调用 handler 前直接把任务收口为 `cancelled`。

这仍然是 cooperative cancellation。它不能撤回已经进入连接器的模型或工具调用；Agent Loop 的外部副作用继续依赖 operation ledger 的 `unknown` 恢复协议。

## 已验证

- 持久化队列回归：FIFO、claim、过期接管、排队取消、handler 执行、优先级/owner 轮转、显式重试、最大 attempt 和 handler registry，共 `11 passed`。
- 新增取消中的 running 任务接管：handler 未被调用，最终状态为 `cancelled`。
- 新增 supervisor 重启后接管过期任务：attempt 从 1 增至 2，任务只完成一次。
- 新增 Windows `spawn` 双进程 claim 竞争：一方成功，另一方拿不到同一任务。
- 新增优先级和 owner 轮转测试：高优先级先执行，同优先级不会连续吃掉另一个 owner 的任务。
- 新增显式可重试错误测试：第一次失败重新排队，第二次完成；普通异常仍直接失败。
- 既有单进程 supervisor：`3 passed`。
- `checkpoint_store.py`、`worker_supervisor.py` 和测试文件 AST 检查通过；`git diff --check` 通过。

## 不要误读的边界

- 还没有把 durable job 作为 `/agent` 的默认提交入口。
- 已有基础 priority、60 秒 aging 和 owner 轮转；还没有配额、权重、跨队列公平或 starvation 长时压力实验，不能称为完整公平调度。
- 已有显式可重试异常和最大 attempt；unknown effect 不应包装成普通 retryable error。
- `worker_job_events` 目前是持久化审计记录，还没有统一投影为前端可消费的标准 `RunEvent`。
- 没有强杀 Python 线程，也没有假设写工具取消后外部副作用一定未发生。
- SQLite 适合当前单机多进程验证；跨主机、高吞吐队列需要后续评估 broker，而不是在本切片直接引入。

## 下一切片

可重建 payload 的 `WorkerHandlerRegistry` 和 `payload_version` 路由已经在 supervisor 层验证，HTTP `/agent/jobs` durable job 协议和标准 RunEvent/SSE 投影也已完成，并保持同步 `/agent` 协议不变。下一步是跨用户配额/权重公平、长时 starvation 压力和 connector 级 cooperative cancellation。

待决问题：

1. Agent job 的 payload 最小字段是什么，如何避免保存完整用户历史和工具正文？
2. handler 重启后如何区分“可重试的 transient error”和“外部副作用未知”？
3. durable job event 如何投影为 `lease_expired/reclaimed/cancelled` 标准 RunEvent，并保持 SSE cursor 不重复？
4. 取消请求在 handler 已进入 connector 后，哪些 connector 能提供真正的 cooperative cancellation？
5. 公平调度按 user、session 还是 owner_id 分桶；高优先级任务如何避免普通任务永久饥饿？

## Phase 80 HTTP 回归收口

durable Agent job HTTP 边界已完成回归。四组测试全部通过：提交/查询/事件 cursor/取消和 owner 隔离、worker job HTTP、持久化 supervisor、恢复 HTTP 端到端。

本轮修复了两个测试契约问题：测试替身不能假设调用方一定传 `job_id`，因为生产 supervisor 会在缺省时生成它；另外 durable 路由实际依赖 `require_memory_user`，owner 隔离测试必须切换这个依赖，而不是旧的 `require_user`。这些问题已经记录在 `findings.md`，避免后续新增 HTTP 测试重复踩坑。

当前下一模块收敛为：配额/权重公平和长时 starvation 压力测试，以及 connector/tool cooperative cancellation 的 unknown-effect 验收。

## Phase 82：RunEvent/SSE 投影完成

`worker_job_events` 现在可以通过 `project_worker_job_event(s)` 投影为标准 `RunEvent`。原始 durable 类型保留在 `payload.job_event_type`，数据库 `event_id` 保留为 `source_event_id`，这样既能复用现有事件消费者，又不丢失 lease/reclaim/cancel 审计语义。

`GET /jobs/{job_id}/events` 增加 `run_events` 字段；新 `GET /jobs/{job_id}/stream` 输出标准 SSE，使用同一个 `event_id` 作为 SSE `id`、RunEvent `sequence` 和 `after_event_id` cursor。终态事件批量发送完毕后才收流，owner 校验与其他 job API 相同。

本切片已验证标准事件映射、SSE 输出、跨 owner 404 和断线重连不重复。当前仍是单机 SQLite 轮询流：空闲 60 秒后连接结束，尚未做 broker 级广播、用户配额/权重公平或 connector cooperative cancellation。

## Phase 83：公平压力与 connector 协作取消

### 公平证据

当前调度仍是 `priority + 60 秒 aging + owner round-robin`，不是权重队列。新增确定性压力测试把低优先级任务放在 180 秒前，再持续加入 40 个高优先级任务；低任务先被 claim，证明 aging 能跨过当前优先级差距。这个证据不替代真实生产流量下的配额、权重和 starvation 上界实验。

### 协作取消

`ToolRuntime` 现在给新 connector 传入 `CancellationToken`，旧的二参数 executor 不受影响。connector 可以在内部轮询 token 并主动退出；如果它不响应，Runtime 只停止等待，不会强杀线程。只读取消可以安全报告 failed，写或其他有外部副作用的取消必须报告 `unknown`，不自动重试。

Agent Loop 的串行与并行只读工具路径都传入 `run_guard`，工具返回后再次检查取消/租约，避免模型继续发起下一步动作。当前下一模块是用户配额/权重策略和具体 connector 的查询/撤销协议。
