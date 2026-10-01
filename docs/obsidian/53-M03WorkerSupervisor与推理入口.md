# M03 Worker Supervisor 与推理入口

## 为什么要从锁升级

旧实现用 `_gpu_gate = threading.Lock()` 限制同一时间只有一个推理请求。它能做互斥，但没有任务状态、排队容量、排队取消、结果等待和异常传播。

## 当前实现

`worker_supervisor.py` 提供：

- 有界 FIFO 队列；
- `queued/running/completed/failed/cancelled` 状态；
- `JobHandle.wait()` 结果等待；
- 排队任务取消；
- worker 异常传给等待方；
- `shutdown()` 等待和回收 worker。

当前配置是单 worker、一个等待槽，保留本地单 GPU 的串行策略。

## 接入的入口

```text
/ask          -> supervisor -> model_client.ask_model
/agent        -> supervisor -> agent_loop.run
/agent/stream -> supervisor -> agent_loop.run(emit=...) -> SSE queue
```

流式接口仍然把事件放进原来的 SSE 队列，客户端协议没有变化。

## 和持久化状态的边界

supervisor 只管理当前进程内的 job 生命周期。它不保存目标、历史、步骤或工具正文，也不替代 RunState、checkpoint CAS、lease 和 run control。进程崩溃后，内存 job 会消失，恢复仍从 checkpoint 和 lease 开始。

## 遇到的问题与解决

### 锁无法支持排队取消

**问题：** 等锁的线程无法表达“还没开始”，也不能查询状态。

**解决：** 排队 job 有独立记录；取消只改变 queued job 状态，worker 取到后跳过。运行中的任务不强杀，改走 durable cancel control。

### 流式执行线程重复实现

**问题：** `/agent/stream` 自己创建 daemon 线程，和同步入口各有一套执行槽。

**解决：** 统一提交 supervisor；SSE 只负责事件队列和生成器，业务执行由 supervisor worker 负责。

## 面试回答模板

> 我把 GPU 互斥锁升级成有界 Worker Supervisor。它只负责进程内排队和 worker 生命周期，提供 FIFO、状态、等待、排队取消和异常传播；持久化任务状态仍由 RunState、CAS、lease 和 run control 负责。同步、流式和简单问答三个入口共用一个 supervisor，避免某个入口绕过限流。运行中的取消不强杀线程，而是写控制面，在 Agent 的安全边界停止。跨进程公平调度还需要独立队列或 broker，不能把本地 FIFO 伪装成分布式调度。

## 验证

- supervisor 核心：3 passed
- 取消 HTTP：2 passed
- 恢复 HTTP：1 passed
- 流式回归：57 passed
- RunState：9 passed
- Python AST：通过

## 下一步

设计跨进程 supervisor：持久化任务队列、优先级/公平性、租约接管、重试策略、抢占协议和 worker 心跳监控。
