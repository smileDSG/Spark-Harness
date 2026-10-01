---
title: Checkpoint CAS 与恢复租约实践
date: 2026-09-26
tags:
  - checkpoint
  - concurrency
  - cas
  - lease
  - interview
---

# Checkpoint CAS 与恢复租约实践

## 1. 问题

仅在 Python 内存里比较 `state_version` 不够。两个 worker 可能同时读取同一个 checkpoint：

```text
worker A 读取 version=10
worker B 读取 version=10
worker A 写入 version=11
worker B 写入自己的 version=11，覆盖 A
```

更严重的是，如果两个 worker 同时恢复同一个任务，它们可能同时执行写文件、发消息等外部副作用。CAS 只能阻止后写状态，不能阻止副作用已经发生。

## 2. 设计

### CAS

Checkpoint 表新增独立的 `state_version` 列，更新条件是：

```sql
UPDATE run_checkpoints
SET state_version = ?, state_json = ?
WHERE run_id = ? AND state_version = ?
```

更新行数为 0 时抛出 `CheckpointConflictError`。这里的 `version` 仍然表示 checkpoint schema 版本，不能和运行状态版本混用。

### 恢复租约

新增：

```sql
run_leases(
  run_id PRIMARY KEY,
  owner_id,
  expires_at,
  updated_at
)
```

恢复前获取租约；未过期时其他 worker 得到 `LeaseConflictError`；worker 崩溃后租约过期，新 worker 才能接管。

### 两者的边界

| 机制 | 解决的问题 |
| --- | --- |
| CAS | 防止旧状态覆盖新状态 |
| Lease | 防止多个 worker 同时执行同一运行 |
| `operation_id` | 让外部服务识别重复副作用 |

严格 exactly-once 仍需要外部系统幂等、结果查询或 outbox，不能只靠 SQLite checkpoint 宣称实现。

## 3. 实现位置

- `checkpoint_store.py`
  - `save_checkpoint(expected_state_version=...)`
  - `CheckpointConflictError`
  - `acquire_lease()`
  - `renew_lease()`
  - `release_lease()`
- `agent_loop.py`
  - 恢复前获取租约；正常结束释放租约；checkpoint 使用 CAS。
- `test_checkpoint_store.py`
  - 旧版本覆盖测试；
  - 单 owner 租约测试；
  - 过期租约接管测试。

## 4. 遇到的问题

### 恢复首次写入 CAS 冲突

`resume()` 会先把内存 `state_version` 加一。如果把这个新版本误当成 CAS 的期望版本，数据库仍然是旧版本，第一次保存就会失败。

**解决：** 在 `resume()` 前保存数据库中的版本作为 `checkpoint_persisted_version`，写入成功后再更新这个本地基线。

### 过期租约测试不稳定

测试用 `sleep()` 等待租约过期会产生时序抖动，而且 API 正确约束 TTL 至少为 1 秒。

**解决：** 测试直接写入 `expires_at=0` 的过期记录，再验证新 owner 可以接管。

## 5. 测试证据

```text
Checkpoint CAS / Lease: 5/5
RunState recovery: 12/12
Loop A: 116/116
Stream: 56/56
```

## 6. 面试表达

> 我把并发恢复拆成两层保护。第一层是 checkpoint CAS，更新必须携带读取时的 state_version，SQLite 用条件更新拒绝旧 worker 覆盖新状态。第二层是 run lease，同一个 run_id 同时只允许一个 worker 执行，租约过期后才允许接管。CAS 解决状态一致性，租约解决执行互斥，operation_id 再交给外部系统做副作用幂等。三者职责不同，不能用其中一个替代另外两个。

## 7. 后续练手

- [ ] 增加真正多进程 CAS 竞争测试。
- [ ] 为租约续期增加后台 heartbeat。
- [ ] worker 崩溃后验证工具副作用查询和恢复策略。
- [ ] 增加按 session 查询 paused checkpoint 的 HTTP 接口。

## 相关笔记

- [[19-多轮任务状态字段与版本控制实践]]
- [[17-RunState与Checkpoint实践]]
- [[18-问题台账与故障复盘]]
