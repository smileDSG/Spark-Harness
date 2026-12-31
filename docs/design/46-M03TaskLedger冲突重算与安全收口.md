---
title: M03 Task Ledger 冲突重算与安全收口
date: 2026-09-29
tags:
  - task-ledger
  - checkpoint
  - cas
  - recovery
---

# M03 Task Ledger 冲突重算与安全收口

## 一句话

CAS 冲突不是“再写一次旧对象”，而是“以最新 checkpoint 为基线，重算安全的结构化变化；重算不了就停止旧 worker”。

## 为什么要拆事实层和运行层

账本回答“任务现在知道什么”，RunState phase 回答“当前 worker 正在做什么”。并发冲突时，胜者可能已经保存了 paused 状态，而当前 worker 已经恢复并执行到 EXECUTING。

如果只把最新状态对象挂回 controller，最后收口会尝试：

BTBTBT
WAITING_USER -> DONE
BTBTBT

这不是合法迁移。正确做法是：

1. 账本以最新快照为事实基线；
2. 只合并本地新 facts/evidence/errors/unresolved 和单调终态；
3. 恢复当前 worker 的活动 phase；
4. 用最新 state_version 重新 CAS；
5. 连续冲突时停止并返回 checkpoint_conflict。

## 当前实现

TaskLedgerController.recompute_after_conflict(latest_state, local_state)：

- 已完成步骤不会被旧 pending/running 回退；
- 结构化列表去重追加；
- retry_count 和 tool_calls 取最大值；
- 账本重新计算 status、next_action、evidence 和 errors。

agent_loop.persist_checkpoint()：

- 冲突后加载最新 checkpoint；
- 最多重算重试两次；
- 最新胜者已完成/失败、快照消失或再次冲突时安全停止；
- run_finished、返回值和 trace 都记录冲突摘要。

## 测试怎么证明

### 冲突后成功

第一次保存人为抛出 CAS conflict。下一次保存使用最新版本，运行继续结束，数据库最终为 completed。

### 冲突无法解决

每次保存都抛出 CAS conflict。第三次尝试后：

- stopped_by == checkpoint_conflict；
- 不调用总结模型；
- 数据库版本和状态仍是冲突前胜者；
- run_finished 带冲突摘要。

## 设计问题

**为什么不任意合并字段？**  
因为两个 worker 可能对同一个事实得出冲突结论。只合并可去重、可单调判断的结构化字段，复杂语义留给下一次恢复或人工确认。

**为什么不无限重试？**  
冲突可能来自活跃 worker 或租约失效。无限重试会把并发问题变成新的循环。

**为什么前端需要这个停止原因？**  
checkpoint_conflict 不是普通工具失败。前端应提示“状态已更新，请继续最新任务”，而不是显示“工具执行失败”。

## 当前边界

本轮完成的是当前请求内的有界重算和安全收口，不是后台自动调度。前端任务步骤列表、controller 唯一写入口和更强的任务所有权策略仍待后续。
