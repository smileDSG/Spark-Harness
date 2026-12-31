---
title: phase 事件与恢复观测实践
date: 2026-09-26
tags:
  - run-event
  - state-machine
  - observability
  - recovery
  - interview
---

# phase 事件与恢复观测实践

## 1. 问题

RunState 已经有 `phase`，但状态迁移没有进入统一事件轨迹。工具和模型调用能在 Trace 中看到，任务从执行变成等待用户、检查、完成或失败的原因却不清楚。

## 2. 方案

新增标准事件：

```json
{
  "type": "phase_changed",
  "payload": {
    "from_phase": "PLANNING",
    "to_phase": "EXECUTING",
    "state_version": 3
  }
}
```

事件由 `RunStateController.set_phase()` 在状态提交并递增版本后发出，接入现有 `EventSink`，自动进入 `run_events`、Trace 和 SSE 旁路。

旧消费者收到兼容事件：

```json
{"type": "phase", "from_phase": "PLANNING", "phase": "EXECUTING"}
```

## 3. 关键取舍

- 状态控制器负责改变 phase，模型不能直接写状态。
- 事件是观测旁路，消费者失败不能回滚状态。
- `state_version` 放进 payload，便于把事件和 checkpoint CAS 对齐。
- 保留旧 SSE 投影，避免一次事件协议升级影响前端。

## 4. 遇到的问题

首版回调使用 `on_phase_change(**payload)`，但通用消费者 `list.append` 只接受一个位置参数。

**解决：** 统一回调接口为 `on_phase_change(payload: dict)`。控制器只负责构造结构化 payload，EventSink 决定如何发送。

## 5. 测试证据

```text
RunEvent / RunState / Checkpoint / Pending-run: 32/32
Stream: 56/56
Loop A: 116/116
```

## 6. 面试表达

> 我把状态迁移也纳入统一事件轨迹。RunStateController 在 phase 真正提交后发出 phase_changed，带上 from、to 和 state_version。这样可以把“执行到哪一步、为什么暂停、是否恢复”与工具事件、checkpoint CAS 放到同一条序列里。事件消费者只是旁路，SSE 断开或 Trace 写失败都不能影响状态机本身；为了兼容旧前端，再把标准事件投影成旧的 phase 事件。

## 7. 后续练手

- [ ] 在前端显示 phase 时间线。
- [ ] 按 phase 统计暂停率、恢复率和失败率。
- [ ] 让 RunEvent 支持从 checkpoint 版本回放。
- [ ] 增加外部副作用结果查询，处理崩溃窗口。

## 相关笔记

- [[21-Checkpoint CAS与恢复租约实践]]
- [[22-浏览器刷新后的Checkpoint恢复实践]]
- [[14-RunEvent实践]]
