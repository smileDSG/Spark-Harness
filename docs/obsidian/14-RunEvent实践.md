---
title: RunEvent 实践
date: 2026-09-25
tags:
  - agent-loop
  - event-stream
  - observability
  - implementation
  - internship
---

# RunEvent 实践

> 一句话说明：让 Agent 内部执行轨迹、前端流式输出和 Trace 持久化共享同一种标准事件，避免三套事件字典逐渐漂移。

## 1. 有什么问题

原来的 Agent Loop 在多个地方直接拼事件字典：

```text
agent_loop emit -> status/action/tool_start/tool_result/delta
tracer          -> tool_call/final/loop/budget
测试            -> 各自检查字符串事件名
```

同一次工具调用在流式链路里是 `tool_start/tool_result`，在 Trace 里又被翻译成 `tool_call`。这些结构没有统一的序号、运行 ID 和动作 ID。

### 具体风险

- SSE 和数据库看到的轨迹可能顺序不一致；
- 工具动作与工具结果无法稳定关联；
- 新增事件时需要同时修改 Loop、Trace、前端和测试；
- emit 消费者抛异常时可能反向影响主流程；
- 以后做 checkpoint、回放和 trajectory eval 时没有统一输入。

## 2. 用什么思路

采用“内部标准协议 + 外部兼容 Adapter”：

```text
Agent Loop
  -> RunEvent（内部事实）
  -> EventSink
       -> run_events（返回结果 / Trace / 测试）
       -> 旧 SSE 字典（现有前端继续使用）
```

核心原则：

1. 内部只维护一条有序事件流；
2. `sequence` 由 EventSink 自动分配；
3. `trace_id/run_id/action_id` 放在统一信封中；
4. 旧 `status/action/tool_start/tool_result/reflect/replan/delta/ask` 不删除；
5. 观测和流式输出是旁路，失败不能中断 Agent。

## 3. 怎么解决

### RunEvent 契约

`schemas/event.py` 定义：

```python
class RunEvent(ContractModel):
    type: RunEventType
    sequence: int
    trace_id: str
    run_id: str
    step_id: int | None
    action_id: str | None
    payload: dict[str, Any]
    tokens: int
    duration_seconds: float
```

当前事件覆盖运行开始、模式决策、计划、动作、观察、反思、重规划、正文增量、用户询问和运行结束。

### EventSink

`run_events.py` 负责：

- 从 1 开始生成严格递增的 sequence；
- 保存本次运行的标准事件；
- 把旧 emit 字典转换成 RunEvent；
- 把 RunEvent 映射回旧 SSE 字典；
- 捕获 emit 回调异常，只打印旁路警告。

### Agent Loop 接入

`agent_loop.run()` 启动时创建一个 EventSink：

```text
run_started
mode_decided
action_requested
...
run_finished
```

工具调用额外贯穿 `action_id`：

```text
action_requested(action_id=call-1)
observation_received(action_id=call-1)
```

工具观察还携带：

```text
ok / error_kind / retryable / truncated
```

`run()` 原有字段未删除，只新增 `run_events`。

### Trace 兼容迁移

`tracer.py` 自动给旧 SQLite 表补充：

- `sequence`；
- `action_id`。

有 `run_events` 时持久化标准事件；旧 outcome 没有该字段时仍读取 `tool_trace`。统计查询同时兼容旧 `tool_call` 和新 `action_requested/observation_received`。

## 4. 怎么测试

### 专项行为

- sequence 从 1 严格递增；
- RunEvent 可 JSON 序列化，非法 sequence 被拒绝；
- 旧 SSE 仍收到原事件名称；
- action 与 observation 共享 action_id；
- 回调抛异常时 Agent 仍完成并返回 run_finished；
- Trace 可按 sequence 写入和读回标准事件；
- Trace 工具调用排行和失败计数在迁移后保持有效。

### 回归层次

本轮使用确定性假模型和本地状态机测试，不依赖真实模型输出：

```text
test_run_events.py        10 项
test_contracts.py         32/32
test_runtime_context.py   40/40
test_loop.py --only-a     90/90
test_stream.py            49/49
test_tools.py             完成
```

真实模型服务没有参与这些断言，因此只能说明事件协议和本地链路正确，不能说明真实模型的工具选择质量已经验证。

## 5. 实现后的效果

### 修改前

```text
SSE 字典、Trace 字典、测试事件各自定义
```

### 修改后

```text
一条 RunEvent 轨迹
  -> 旧 SSE 兼容视图
  -> SQLite Trace
  -> 确定性测试
```

这为后续能力提供了稳定输入：

- checkpoint 和恢复；
- trajectory eval；
- 失败步骤回放；
- UI 时间线；
- 多 Agent 或子任务事件聚合。

### 成本与限制

- 当前旧 SSE 仍是外部接口，存在一层映射成本；
- RunEvent 已记录工具观察状态，但计划步骤和反思结果仍是旧数据结构；
- `run_events` 会增加一次运行返回体大小，后续持久化/长任务需考虑分页或裁剪；
- 当前没有 checkpoint，也不能从任意 sequence 恢复执行。

## 6. 面试怎么讲

### 30 秒版本

> 项目原来由 Agent Loop、SSE 和 Trace 分别拼事件字典，事件名和字段容易漂移。我设计了统一 RunEvent 信封和 EventSink，让事件自动获得 sequence、run_id、trace_id 与 action_id，同时通过 Adapter 保留旧前端事件。Trace 数据库支持新旧协议双读，emit 消费者异常也不会影响主流程。最后用确定性假模型覆盖事件顺序、工具关联、旁路隔离和统计兼容，并保持全部既有回归通过。

### 常见追问

**为什么不直接让前端改成 RunEvent？**

一次性切换会扩大回归范围。先统一内部事实，再保留外部兼容视图，可以独立验证核心协议，之后再渐进迁移前端。

**sequence 有什么价值？**

它提供稳定的全序关系，可用于回放、断点恢复、乱序检测和 trajectory eval；仅依赖时间戳无法可靠区分同一毫秒内的事件。

**为什么 emit 异常不能抛出？**

流式消费者和观测系统属于旁路。浏览器断开或日志写入失败不应让已经在执行的 Agent 任务失败。

## 7. 我的练手任务

- [x] 设计 RunEvent 契约。
- [x] 实现 EventSink sequence 与双向兼容映射。
- [x] 将 Agent Loop 接入统一事件。
- [x] 贯穿工具 action_id。
- [x] 让 Trace 新旧协议双读。
- [x] 保持旧 SSE 回归通过。
- [ ] 下一切片实现结构化 PlanStep 和 ReflectionVerdict。
- [ ] 以后基于 RunEvent 实现 checkpoint 与 trajectory eval。

## 8. 可写进简历的成果

> 为本地 Agent Harness 设计并实现统一 RunEvent 事件协议与 EventSink，打通 Agent Loop、SSE、SQLite Trace 和确定性测试；通过 sequence、trace/run/action ID 支持有序回放和动作观察关联，并采用兼容 Adapter 保持旧流式接口及历史 Trace 数据可用。

## 相关笔记

- [[12-Agent Loop具体修改方案]]
- [[13-ToolAction与ToolObservation实践]]
- [[06-质量评测与安全策略]]
