# M03 持久化 Worker 队列：恢复、接管与取消

> 日期：2026-09-29
> 关联报告：`docs/reports/2026-09-29-worker-queue-recovery.md`

## 一句话理解

内存队列解决“当前进程怎么排队”，持久化队列解决“进程死了以后任务还能不能找到”。但找到任务不等于可以直接重做：必须先用租约确认谁有执行权，再用 owner 条件阻止旧 worker 迟到写回。

当前调度基础已经包含整数优先级、60 秒一档的等待老化，以及同一有效优先级内按 owner 最近领取时间轮转。它是可解释的基础公平，不等于已经解决配额、权重和所有 starvation 场景。

## 当前链路

```text
submit
  -> worker_jobs(status=queued)
  -> worker BEGIN IMMEDIATE claim
  -> status=running + worker_id + lease_expires_at
  -> heartbeat renew
  -> handler
  -> owner 条件 complete/fail
```

如果进程崩溃：

```text
旧任务 lease 过期
  -> 新 worker claim
  -> 记录 lease_expired/reclaimed
  -> 旧 worker 的 complete/fail 条件不成立
```

## 最容易漏掉的 bug

### 取消中的 running 任务不能被永久排除

错误写法是：claim 查询统一加 `cancel_requested = 0`。这样一个任务如果先被取消、后被 worker 崩溃，它会永远停在 `running`，因为新 worker 永远不会接管它。

正确条件是：

- 新的 queued 任务只有未取消才可 claim；
- 已经 running 的任务只要 lease 过期就可以被接管；
- 新 worker 看到 `cancel_requested=1` 后，不调用 handler，直接安全收口为 cancelled。

这三个条件不能合并成一个简单的“取消就不能 claim”。

## 为什么事件要和状态放同一事务

如果先更新状态、再单独写事件，进程可能在中间崩溃，监控会看到 `reclaimed` 但查不到对应状态，或者状态已经 completed 但没有完成事件。`worker_job_events` 只是紧凑审计元数据，不复制任务正文，后续可以再投影为统一 RunEvent。

## 面试问题

**问：CAS 已经能防止旧结果覆盖，为什么还要任务 lease？**

答：CAS 只能在写入时发现版本变化，不能阻止旧 worker 在失权后继续调用模型或工具。任务 lease 负责执行资格，写入 CAS/owner fence 负责版本和迟到写安全。

**问：接管后是否可能重复执行？**

答：可能。租约过期只说明旧 worker 不再被信任，不证明外部调用没有发生。因此 handler 必须按 operation_id 幂等；未知副作用不能盲重做，必须查询或暂停确认。

**问：取消后能保证工具没有执行吗？**

答：不能保证已经进入 connector 的调用被撤回。当前保证的是下一安全边界不再发起新的调用；真正的工具级取消要由 connector 提供 cooperative cancellation。

**问：为什么现在还不宣称完整公平调度？**

答：当前已经把 priority、aging 和 owner 轮转做成持久化 claim 的一部分，但还没有用户配额、权重、跨队列调度和长时 starvation 压力证据。不能因为几条单元测试通过就把它称为完整公平调度。

**问：什么错误可以自动重试？**

答：只有 handler 明确抛出 `RetryableWorkerError` 才能重新排队，并且受 `max_attempts` 限制。普通异常默认终止；外部副作用 unknown 不能靠改异常类型就自动重试，必须走 operation ledger 查询或用户确认。

## 本切片验收

- `test_persistent_worker_supervisor.py`：`11 passed`。
- `test_worker_supervisor.py`：`3 passed`。
- 双进程 `spawn` claim 竞争：一任务只被一个 worker 领取。
- 重启接管：过期任务被新 supervisor 执行，attempt 增加且结果只写一次。
- 取消接管：handler 不被调用，事件顺序包含 `lease_expired`、`reclaimed`、`cancelled`。

## 仍待完成

1. 同步 `/agent` 尚未改成 durable job；已增加独立的 `POST /agent/jobs` 异步入口，并完成 `/jobs/{job_id}` 查询、事件 cursor 和 owner 隔离取消。
2. `lease_expired/reclaimed/cancelled` 已投影为统一 RunEvent/SSE，并通过 `/jobs/{job_id}/stream` 支持 cursor 重连。
3. retryable / unknown effect / permanent error 的 connector 级重试分类。
4. priority、aging、per-user fairness 的长时压力和配额测试。
5. connector/tool cooperative cancellation。

## Durable job HTTP 入口

异步入口不改变已有同步协议：

```text
POST /agent/jobs
  -> worker_jobs(status=queued)
  -> PersistentWorkerSupervisor + WorkerHandlerRegistry
  -> _run_agent_request()
  -> session / checkpoint / trace

GET /jobs/{job_id}
GET /jobs/{job_id}/events?after_event_id=N
POST /jobs/{job_id}/cancel
```

API 层只返回任务状态、结果摘要和紧凑生命周期事件；不返回 payload。所有查询和取消都先按 `owner_id` 校验，不存在或非本人任务统一返回 404。

## Phase 80 追加：handler registry 与冷启动安全

- `WorkerHandlerRegistry` 按 `kind + payload_version` 路由 handler；数据库只保存稳定的类型和版本，不序列化 Python callable。
- `PersistentWorkerSupervisor` 兼容旧 callable 和 registry 两种构造方式；持久化 job 会保留 `payload_version`，重启后缺少 handler 会明确失败。
- 冷启动时多个 worker 可能同时执行 schema migration。新增幂等列迁移 helper，只忽略明确的 duplicate-column 竞态，避免 supervisor 线程退出后 job 等待超时。
- 本轮回归：`test_persistent_worker_supervisor.py` 11 passed，`test_checkpoint_store.py` 2 passed，`test_worker_supervisor.py` 3 passed，AST 和 `git diff --check` 通过。

## Phase 80 追加：durable job HTTP 回归收口

### 这次遇到的有价值问题

1. **测试桩不应该假设 `job_id` 一定由调用方传入。**
   生产 `PersistentWorkerSupervisor.submit()` 允许省略 `job_id`，缺省时由 supervisor 生成，并通过 `PersistentJobHandle.job_id` 返回。HTTP 测试的 fake supervisor 原来从 `kwargs["job_id"]` 读取不存在的字段，导致提交接口触发 `KeyError`。

2. **owner 隔离测试必须覆盖路由真正声明的依赖。**
   durable job 路由使用 `require_memory_user`，只覆盖旧的 `require_user` 不会改变请求身份，跨账号断言会失效。创建和切换 owner 都改为覆盖 `require_memory_user`。

3. **版本默认值要和生产契约一致。**
   测试替身对 `payload_version` 使用默认值 `1`，避免 fake 依赖生产调用方没有承诺提供的内部 kwargs。

### 回归结果

- `test_agent_jobs_http.py`：1 passed
- `test_worker_job_http.py`：1 passed
- `test_persistent_worker_supervisor.py`：11 passed
- `test_recovery_http_e2e.py`：1 passed
- Python 编译检查、`git diff --check`：通过

### 当前边界与下一模块

Phase 80 的 durable Agent job HTTP 边界已经完成，但同步 `/agent` 和 `/agent/stream` 仍保持原有协议，没有被偷换成 job id。Phase 82 已完成 `worker_job_events` 到标准 `RunEvent/SSE` 的投影；下一模块是配额/权重公平、长时 starvation 和 connector cooperative cancellation 测试。

## Phase 82：Durable job 事件投影与 SSE

### 先看懂

worker 队列记录的是调度生命周期，Agent Loop 使用的是标准 `RunEvent`。现在两者通过一个纯投影函数连接：不改原始审计记录，不复制任务正文，只把生命周期事件翻译成现有标准事件 envelope。

### 字段设计

| 字段 | 谁写 | 谁读 | 为什么需要 |
|---|---|---|---|
| `worker_job_events.event_id` | SQLite 自增事件表 | REST cursor、SSE、RunEvent 投影 | 跨进程稳定去重；避免使用内存 sequence |
| `RunEvent.sequence` | `project_worker_job_event()` | 标准事件消费者 | 与 durable cursor 对齐，重连后可继续 |
| `payload.job_event_type` | 投影函数 | 调度审计/UI | 保留 `reclaimed`、`retry_scheduled` 等队列语义 |
| `payload.source_event_id` | 投影函数 | 调试、去重 | 明确标准事件来自哪条 durable 记录 |

### 关键调用链

```text
worker_job_events
  -> list_worker_job_events(after_event_id)
  -> project_worker_job_events()
  -> RunEvent.to_dict()
  -> /jobs/{job_id}/events.run_events 或 /jobs/{job_id}/stream SSE
```

### 事件映射

| durable 事件 | 标准事件 | 关键 payload |
|---|---|---|
| `queued` | `run_started` | `phase=queued` |
| `lease_expired` / `reclaimed` | `phase_changed` | recovering/running |
| `retry_scheduled` | `phase_changed` | running/queued |
| `completed` / `cancelled` | `run_finished` | `stopped_by=done/cancelled` |
| `failed` | `run_failed` | 保留错误摘要 |

### SSE 重连规则

`GET /jobs/{job_id}/stream?after_event_id=N` 只发送 `event_id > N` 的记录。SSE 的 `id`、标准事件 `sequence` 和响应 cursor 使用同一个数据库 `event_id`。终态状态下，只有本轮没有新事件时才结束；持续 60 秒没有新事件也结束，客户端应携带最后 cursor 重连。

### 本轮效果

- `/jobs/{job_id}/events` 继续提供原始事件，新增 `run_events`，旧客户端不需要迁移。
- `/jobs/{job_id}/stream` 提供标准 `event: run_event` SSE。
- owner 校验仍先于事件读取，跨账号统一 404，不暴露任务是否存在。
- 标准事件测试 15 passed；durable HTTP、持久化 supervisor、恢复 HTTP 和 SSE cursor 回归通过。

### 当前限制

这是 SQLite 轮询流，不是跨主机 broker 广播；空闲连接有 60 秒上限。基础 connector token 已完成，但用户配额/权重公平、长时 starvation 和具体 connector 的查询/撤销协议仍是后续模块。

## Phase 83：公平压力与 connector 协作取消

### 先看懂

当前公平策略解决的是“别让等待很久的任务永远排不到”，不是完整的用户配额系统。当前实现按 priority 排序，等待每 60 秒增加一档，再按 owner 最近领取时间轮转。取消则分三层：控制面发请求、Runtime 通知 connector、结果按副作用分类。

### 字段与函数

| 字段/函数 | 作用 |
|---|---|
| `created_at` | aging 的等待时间起点；测试把它固定到过去来验证长期压力 |
| `worker_job_owner_state` | 持久化 owner 最近领取时间和次数，进程重启不丢轮转状态 |
| `CancellationToken` | connector 可主动检查的取消信号 |
| `cancel_check` | Runtime 对 run control/lease 的安全边界检查 |
| `ToolError.outcome` | 区分未发生、失败、成功和外部副作用未知 |

### 工具取消调用链

```text
POST /runs/{run_id}/cancel
  -> run_controls.cancel_requested
  -> Agent Loop run_guard
  -> ToolRuntime.cancel_check
  -> CancellationToken.cancel()
  -> connector.raise_if_cancelled()
  -> ToolExecution(status=cancelled)
  -> Agent Loop stopped_by=cancelled
```

### 为什么旧 executor 仍能运行

项目已有测试和工具替身大量使用 `executor(name, args)`。Runtime 根据可调用对象签名：支持 `cancel_token` 的 connector 注入 token；旧二参数 executor 仍按原调用方式执行。这是兼容层，不代表旧 connector 具备中途撤销能力。

### Unknown effect 边界

如果写 connector 不检查 token，Runtime 最多停止等待，不能撤销已经进入的线程。此时结果必须是 `cancelled + outcome=unknown`，不能返回成功，也不能自动抛成 retryable。下一次恢复要依赖 operation ledger 查询或用户确认。

### 本轮验收

- aging 压力：180 秒老化的低优先级任务越过 40 个高优先级任务；持久化回归 12 passed。
- connector token 和兼容旧 executor：ToolRuntime 回归 16 passed。
- Agent Loop 串行/并行取消、HTTP 取消、副作用恢复、循环稳定性、RunEvent 兼容回归通过。

### 下一模块

用户配额/权重公平、真实持续流量下的 starvation 上界，以及具体外部 connector 的查询/撤销协议。没有明确 connector 协议时，unknown-effect 仍必须暂停确认，不能盲目重做。

## Phase 84：owner/session 配额与权重

### 先看懂

Phase 83 已经证明 aging 能让老任务最终被领取，但“公平”还需要回答两个问题：不同用户是否有不同份额，以及一个用户能不能一次占满全部 worker。Phase 84 把这两个问题落成持久化策略，不改变默认无策略时的旧行为。

### 策略字段

| 字段 | 含义 | 约束 |
|---|---|---|
| `scope_type` | `owner` 或 `session` | owner 优先；无 owner 时 session 作为公平身份 |
| `scope_id` | 用户或会话标识 | 不能为空 |
| `weight` | 同优先级长期领取份额 | `>=1`；owner 未配置时使用 session weight |
| `max_inflight` | queued + running 总数上限 | `0` 表示不限制 |
| `max_active` | 未过期 running 数上限 | `0` 表示不限制 |

策略存储在 `worker_job_policies`，与 job 入队、claim 使用同一个 SQLite 事务。这样两个并发请求不会同时通过同一个空闲名额。

### 调度规则

```text
候选任务
  -> 过滤 owner/session max_active
  -> priority + floor(wait_seconds / 60)
  -> dispatch_count / weight
  -> 最近领取时间、等待时间、job_id
```

入队触发 `max_inflight` 时抛出 `WorkerQuotaExceeded`；`POST /agent/jobs` 将它映射为 429 和紧凑 quota 元数据。查询响应不返回 payload。

### 本轮验收

- owner weight=2、bob weight=1 的同优先级任务，30 次 claim 得到 20:10。
- 没有 owner 时，session weight=2:1 也得到 20:10。
- owner `max_active=1` 时第二个任务不能继续 claim，但其他 owner 仍可运行。
- owner/session `max_inflight` 阻止超限入队；策略数据库重开后仍保留。
- HTTP durable job 配额超限返回 429；动态高优先级 burst 下 priority gap=5 的低任务在第 6 个模拟服务窗口内被 claim；持久化 worker 回归 20 passed，HTTP job 回归通过。

### 当前边界

这是一组可解释、可恢复的调度 primitive，不是完整的多租户配额服务。仍需真实持续流量下测 P99 starvation、高优先级 burst、动态配额审计，以及为具体外部 connector 定义查询/撤销和 unknown-effect 协议。

### 复核补丁：公平身份与大队列边界

1. 无 `owner_id`、只有 `session_id` 的任务必须以 session 作为共享公平身份。若退化为 `job:{job_id}`，session weight 虽然被读取，却无法累积长期 dispatch_count，2:1 份额会失效。
2. claim 不能在 quota filter 前固定只取 1000 条。否则前面大量被 `max_active` 阻塞的任务会遮住后面的可运行 owner；现在先读完整候选，再在同一事务内过滤。
3. 本次复核后的持久化 worker 回归为 `20 passed`；相关 checkpoint、进程内 supervisor、durable job HTTP、恢复 HTTP 和 AST 检查均通过。

## Phase 84：connector query/revoke 恢复协议

### 字段与调用链

| 字段/接口 | 作用 | 失败时怎么处理 |
|---|---|---|
| `ToolAction.operation_id` | connector 查询和撤销的稳定幂等键 | 缺失时不能安全查询，保持人工确认 |
| `EffectAdapter.query()` | 查询外部系统最终状态 | 返回 unknown 或抛异常时不自动重做 |
| `EffectAdapter.revoke()` | provider 明确支持时执行撤销 | 只允许显式调用，不由 timeout 自动触发 |
| `EffectRecoveryRegistry` | 按 tool 路由 adapter | 没注册 adapter 时沿用 unknown-effect 流程 |

调用链是：

```text
unknown operation
  -> EffectRecoveryRegistry.query(action)
  -> succeeded / failed / not_found
  -> operation ledger + RunState
  -> 继续循环或安全重试
```

`unknown`、查询异常和没有 adapter 都继续显示“请确认已完成/未完成”，所以新增协议不会削弱原来的 unknown-effect 护栏。`revoke()` 只是协议能力，具体 provider 需要自己证明撤销的幂等性、目标唯一性和并发安全。

### 本轮验收

- registry 按工具名路由 query/revoke，3 个 adapter 测试通过。
- connector 查询明确成功后，Agent Loop 自动写回 operation ledger 和完成动作，不重复执行，也不再询问用户。
- adapter 异常降级为 unknown；原有副作用恢复、ToolRuntime、循环稳定性和 RunEvent 回归保持通过。

### 当前边界

仓库目前没有真实外部 provider 的查询/撤销 API，因此本轮完成的是 harness 协议和安全状态迁移，不是假装完成某个具体 provider。下一步应选定一个真实 connector，补 provider 级幂等键、查询一致性、撤销语义和网络错误分类。

### HTTP adapter 实现

已有 `http_effect_adapter.py` 把通用协议落成可接入实现：

- `HttpEffectAdapter` 按 `operation_id` 调用配置的 query/revoke 路径。
- `UrllibHttpTransport` 使用标准库发送 HTTP，调用方显式提供 headers、超时和响应大小上限。
- provider 的成功、失败、未找到、处理中、冲突、鉴权失败和网络错误会被映射成 `EffectQueryResult`；不能确认时统一保留 `unknown`。
- 该 adapter 通过 registry 显式注册，默认运行路径不会自动访问外部系统。

本轮 HTTP adapter 测试 `15 passed`，通用恢复协议测试 `3 passed`。这证明 harness 的协议和状态映射可用，但还不等于某个真实 provider 的生产适配器已经完成。

## Phase 85：运行中 connector 状态确认

### 为什么还要一层 controller

`EffectRecoveryRegistry` 处理的是恢复时查询；工具正在执行时，取消或超时也需要知道外部 operation 的最终状态。Python 的 `Future.cancel()` 不能强杀已开始的线程，所以 Runtime 只能先发协作取消，再由 provider 查询确认。

### 字段与接口

| 字段/接口 | 作用 |
|---|---|
| `CancellationToken.operation_id` | 让 connector、取消请求和状态查询关联同一个逻辑操作 |
| `ConnectorOperationController.cancel()` | 请求 provider 停止 operation；返回值仍需 query 确认 |
| `ConnectorOperationController.query()` | 查询 `not_started/running/succeeded/failed/cancelled/unknown` |
| `ToolError.outcome` | 把 provider 状态归一化为 `failed/unknown/succeeded` |
| `ToolExecution.status` | 保留本次控制动作是 `cancelled` 或 `timeout`，不与副作用 outcome 混为一层 |

### 结果规则

```text
cancel/timeout
  -> controller.cancel(operation_id)
  -> controller.query(operation_id)
  -> succeeded       : outcome=succeeded，明确提示取消未生效
  -> failed/cancelled: outcome=failed，可按策略重试
  -> running/unknown : outcome=unknown，不能自动重试
  -> 无 controller/查询异常 : outcome=unknown
```

`status=cancelled` 表示本次 Agent 等待被取消，`outcome=succeeded` 表示外部写入其实已经完成。两个维度分开，恢复层就不会重复执行已经生效的 operation。

### 兼容性问题和修复

新增 `lease_owner` 后，旧的 checkpoint 测试替身只接受 `(run_id, action)`，会让 before_execute 误判失败。现在 lease 为空时仍按旧二参数调用，只有真实 worker 持有 lease 才传关键字参数；旧 executor 的 `(name, args)` 也继续保留。

### 本轮验收

- connector 取消状态、running/unknown、已成功、controller 异常、无 controller 五类测试通过。
- connector、effect recovery、持久化 worker、RunEvent、durable job HTTP、checkpoint、恢复 HTTP 合计 `95 passed`。
- compileall 与 `git diff --check` 通过。

controller 已确认 `succeeded` 时，Observation 不能因为附带了 `ToolError(code=cancelled/timeout)` 就写成 `ok=false`。当前以 `effect_status/outcome` 作为副作用真相：控制动作可以是 cancelled/timeout，但外部 operation 已成功时，`ToolObservation.ok=True`，operation ledger 也写入 succeeded。

### 当前边界

目前完成的是 Runtime/harness 协议，仍没有真实 provider 的 query/cancel 实现。下一步必须选定具体 connector，确认 provider 的幂等键、最终一致性、撤销副作用和网络错误分类；在此之前 unknown-effect 继续暂停确认。

## Phase 86：HTTP Operation Adapter 参考实现

### 目标

`EffectAdapter` 只定义了 query/revoke 的业务结果，还需要一个协议层把 HTTP provider 的状态翻译成它。新增 `http_effect_adapter.py` 和标准库 `UrllibHttpTransport`，但把认证、连接池和具体 API 路径留给具体 provider，避免 Agent Loop 依赖某个 HTTP 客户端。

### 调用契约

```text
EffectRecoveryRegistry
  -> HttpEffectAdapter.query(action)
  -> HttpTransport.request(GET, /operations/{operation_id})
  -> HTTP/provider 状态归一化
  -> EffectQueryResult
```

撤销使用 POST，并携带 `operation_id`、`action_id` 和 `tool`。operation_id 会做 URL 编码，防止 provider 标识中的 `/`、空格等字符改变路径。

### 状态映射

| provider/HTTP 结果 | EffectQueryResult | 原因 |
|---|---|---|
| 2xx + succeeded/completed | succeeded | 已有确定证据 |
| 2xx + running/pending/not_started | unknown | 仍可能产生外部副作用 |
| 404 或明确 not_found | not_found | provider 确认 operation 未生效，可安全重试 |
| 409 | unknown | 冲突不等于没有发生 |
| 408/429/5xx/网络异常 | unknown + retryable | 暂时无法确认 |
| 401/403/明确 4xx | failed | 请求或权限明确失败 |
| 成功响应无法解析 | unknown | 不能把格式错误当成未发生 |

query 的 `cancelled` 映射为原操作 `failed`；revoke 的 `cancelled` 映射为撤销动作 `succeeded`。这两个结果不能共用同一个状态解释。

### 本轮验收

- HTTP Adapter 15 项测试覆盖路径编码、标准库真实 HTTP 请求、认证头、撤销 body、响应大小、404、409、running、not_started、畸形响应和网络异常。
- HTTP Adapter、effect recovery、ToolRuntime 联合回归通过。

### 当前边界

这是 provider-neutral 参考实现，不是某家真实厂商 connector。下一步需要选定目标 Provider，补认证、具体 API 路径、幂等键、最终一致性和撤销语义；在此之前 unknown-effect 继续暂停确认。

## Phase 87：动态配额审计与公平等待上界

### 策略审计字段

| 字段 | 作用 |
|---|---|
| `event_type` | 区分 `created/updated/deleted` |
| `actor_id` | 记录谁改了策略 |
| `previous` | 变更前的 weight 和配额快照 |
| `current` | 变更后的快照；删除时为空 |
| `created_at` | 审计排序和问题复盘时间 |

策略表和审计表在同一个事务里写入。这样不会出现“策略已经生效但审计没写入”的半成功状态。动态收紧只影响新的 claim，已经领取的 running 任务继续由原 worker 完成。

### 持续流量实验

实验模型固定 20 个 priority=0 的低任务，连续 40 个服务窗口各注入一个 priority=5 的高任务。每个窗口推进低任务 aging，记录低任务实际被 claim 的窗口。20 个样本用最大等待作为 P99 proxy，当前最大等待为 25 个窗口。

这个数字只能说明当前 SQLite 排序 primitive 在确定性模型下的上界，不能当成线上 SLA。生产还要加入真实执行时长、worker 崩溃接管、跨实例时钟、多个 owner 权重和动态 burst，采集 P50/P95/P99 与吞吐。

### 本轮验收

- 动态配额创建、调大、收紧、删除审计通过；持久化 worker 回归 `23 passed`。
- 低优先级持续流量 P99 proxy 通过，最大等待窗口 25。
- 当前仍未宣称真实生产 P99 starvation 或跨租户预算完成。

## Phase 88：标准库 HTTP transport 与撤销语义

### 实际请求链路

```text
HttpEffectAdapter
  -> UrllibHttpTransport
  -> http(s) provider
  -> HttpResponse(status, body, headers)
  -> EffectQueryResult
```

`UrllibHttpTransport` 只接受显式 http(s) base URL，支持注入认证 headers 和 JSON body；响应读取有字节上限，HTTPError 不直接丢失，而是转换为带状态码的 `HttpResponse`，继续交给统一映射。这样认证、连接池和重试策略仍能由具体 Provider 替换 transport。

### cancelled 语义

- query 返回 `cancelled`：原 operation 没有成功，映射为 `failed`。
- revoke 返回 `cancelled`：撤销动作已完成，映射为 `succeeded`。

两者不能只按 provider 状态字符串做全局映射，否则会把撤销成功写成失败。

### 验收

- 本地 `ThreadingHTTPServer` 验证 query、revoke、认证头、JSON body 和大响应保护。
- HTTP Adapter 手工测试 `15 passed`，联合回归 `112 passed`。

### 当前边界

还没有绑定具体厂商。真实接入时需要增加认证轮换、连接池、重试退避、Provider operation 查询一致性和撤销幂等性测试。
