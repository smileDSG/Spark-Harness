# M03 Worker Heartbeat 生命周期

## 目标

解决长模型调用或长工具调用超过租约 TTL 时，旧 worker 租约过期而新 worker 提前接管的问题。

## 实现

`checkpoint_store.LeaseGuard` 现在有两种续租方式：

- `pulse()`：动作开始和 checkpoint 前同步续租，并立即发现 owner 丢失。
- `start()/stop()`：在受控 worker 生命周期内启动后台 heartbeat，默认每 TTL 的三分之一续租，最多每 5 秒一次。

`agent_loop.run()` 由外层 wrapper 管理生命周期：真正逻辑在 `_run_impl()`，wrapper 在 `finally` 中停止本线程注册的全部 guard。这样模型异常、工具异常和正常返回都会走清理。

## 为什么不能只加 daemon 线程

如果 heartbeat 在线程里启动，却没有统一的 finally，worker 异常退出后线程可能继续续租，阻塞新的接管 worker。因此线程必须由 supervisor 或 run wrapper 持有生命周期；daemon 只是进程退出时的最后兜底，不是资源释放策略。

## 失效处理

heartbeat 发现续租失败后记录 `LeaseLostError`。主线程下一次 `pulse()` 或 `persist_checkpoint()` 会读取这个错误，设置：

```text
checkpoint_conflict.kind = lease_lost
stopped_by = checkpoint_conflict
```

旧 worker 不再写入 checkpoint，用户需要从最新运行状态继续。

## 面试回答模板

> 长调用期间我不能只靠 checkpoint 前续租，所以增加了 worker heartbeat。但 heartbeat 不能脱离生命周期运行，否则异常 worker 可能一直续租。我的做法是把原 run 拆成 `_run_impl` 和外层 wrapper：创建租约后注册 guard，后台按 TTL 三分之一续租，wrapper 的 finally 统一 stop；同步 pulse 负责在动作和 checkpoint 边界尽快把失效转换成安全停止。后续 supervisor 再接管队列、取消、抢占和公平调度。

## 验证

- LeaseGuard 脉冲和 heartbeat 生命周期测试通过。
- RunState：9 passed。
- RunEvent：12 passed。
- 多进程恢复：2 passed。
- 挂起恢复：2 passed。
- Agent Loop：2 passed。
- Python AST：通过。

## 当前边界

这是单进程 worker 的 heartbeat，不是完整任务调度器。还需要 supervisor 统一管理排队、owner、取消、抢占、重试和公平性。
