# M03 Task Ledger：多 Worker 所有权与取消

> 日期：2026-09-29
> 关联报告：`docs/reports/2026-09-29-task-ledger-multi-worker-ownership.md`

## 先用大白话理解

前一阶段已经解决“一个 worker 写任务账本时不要同时改两份状态”。但如果两个 worker 同时拿到同一个 run：

- A 正在调用模型；
- B 因为 A 崩溃或 lease 过期接管；
- A 恢复后又把旧状态写回去。

这不是普通的 CAS 冲突，而是“谁现在有资格继续做事”的问题。本阶段给运行增加两道门：

1. lease：当前哪个 worker 有权执行和写入；
2. cancel control：用户是否要求停止。

## 三个身份不要混

| 身份 | 例子 | 负责什么 |
|---|---|---|
| session owner | `alice` | 用户能否访问这个 session/run |
| run/task | `run-123` / `task-run-123` | 哪个持久化任务 |
| lease owner | `trace-abc` | 哪个 worker 当前能执行和写入 |

用户账号不是 worker 身份。一个用户可以先后启动多个 worker，但同一个 run 同一时刻只能有一个有效 lease owner。

## 关键流程

```text
启动/恢复
  -> acquire_lease(run_id, worker_id)
  -> LeaseGuard.start() 后台 heartbeat
  -> 动作前 pulse + 检查 cancel
  -> 模型返回后再次检查
  -> 工具前 checkpoint + owner fence
  -> 保存时 BEGIN IMMEDIATE 再检查 lease owner
```

如果 A 在保存前丢失 lease：

```text
A save_checkpoint(..., lease_owner=A)
  -> 事务内发现 run_leases.owner_id != A
  -> LeaseLostError
  -> A 停止，不覆盖 B 的状态
```

## 为什么 heartbeat 和 fence 必须同时存在

heartbeat 解决的是“长模型调用期间 lease 自然过期”。

fence 解决的是“heartbeat 刚成功，随后被 B 接管，A 仍然迟到写入”。

只做 heartbeat 没有写入 fence，仍然会有旧 worker 覆盖新 worker 的窗口。

## 取消怎么工作

`run_controls` 只表达取消意图：

```text
cancel_requested = 1
cancel_reason = "用户点击停止"
requested_by = "alice"
```

worker 在这些位置检查：

- 新的高层动作之前；
- 模型返回、准备执行工具之前；
- checkpoint 之前。

取消之后不再发起新的模型或工具调用。已经进入连接器的调用不能被 Python 粗暴强杀，因此返回后仍需要安全收口；尤其是写工具，不能因为超时或取消就假设外部副作用没有发生。

## 取消为什么落成 failed/cancelled

旧 `RunState.status` 没有 `cancelled` Literal。直接新增会影响旧 checkpoint、状态机和前端。当前采用：

```text
status = "failed"
pause_reason = "cancelled"
stopped_by = "cancelled"
```

这是兼容性表达：状态机知道它不是成功，也知道本轮为什么停止。

## API 安全边界

```text
GET  /runs/{run_id}
POST /runs/{run_id}/cancel
```

服务端先读取 checkpoint 的 `session_id`，再校验 session 属于当前用户。不存在或不属于当前用户统一返回 404，避免通过响应差异探测别人的 run。

返回内容只有 task/status/phase/version/control/lease 摘要，不返回：

- goal；
- facts/evidence；
- 工具参数和工具正文；
- 完整 context/history。

## 本阶段测试重点

- 两 worker 竞争：第二个拿不到未过期 lease；
- 过期 lease：新 worker 可以接管；
- takeover 后 heartbeat 变为 lost；
- 旧 worker checkpoint fence 拒写；
- cancel control 重复写是幂等的；
- 已取消恢复运行不调用模型；
- 跨账号状态查询/取消被拒绝；
- 旧 Task Ledger/CAS/Event/Loop Stability 回归继续通过。

实测：定向回归 `56 passed`。Windows 临时目录 ACL 导致一个 memory e2e fixture setup 失败，不能把它误报成产品断言失败。

## 还没解决的问题

### 当前不会自动恢复后台任务

lease 过期后，新的请求可以接管；但系统还没有 supervisor 自动扫描数据库、重新排队和恢复 running 任务。

### 当前没有公平调度

GPU gate 仍是全局单锁。下一个模块要考虑用户、优先级、等待时间和最大并发，但不应绕开 lease。

### 当前没有强制工具取消

取消只保证“下一安全边界停止”。未来工具/连接器需要 cooperative cancellation，写工具还要继续走 unknown effect recovery。

## 面试式问题

**问：为什么不在 API 取消时直接删除 lease？**

答：删除 lease 会把用户取消和 worker 崩溃混为一谈，也可能让另一个 worker 在旧 worker 收尾时抢占。控制表表达业务意图，worker 安全收口后再释放 lease。

**问：CAS 已经存在，为什么还要 lease？**

答：CAS 只能发现版本冲突，不能阻止失权 worker 继续调用模型、工具或副作用。lease 是执行资格，CAS 是版本一致性，两者解决不同问题。

**问：取消后能保证写操作没发生吗？**

答：不能保证已经进入 Adapter 的调用被撤销。因此高风险动作先登记 operation started，超时/断连按 unknown 处理，恢复时查询或让用户确认，不能盲重做。

## 下一步

实现持久化后台任务表和 worker supervisor：任务排队、租约接管、重试分类、公平调度和 `lease_expired/reclaimed/cancelled` 事件。继续复用 `run_leases`，不要创建第二套所有权真相源。
