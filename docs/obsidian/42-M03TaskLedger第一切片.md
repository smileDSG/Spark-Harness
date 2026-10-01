---
title: M03 Task Ledger 第一切片
date: 2026-09-28
tags:
  - task-ledger
  - agent-state
  - interview
---

# M03 Task Ledger 第一切片

## Task Ledger 解决什么问题

对话历史回答“用户说过什么”，Task Ledger 回答“当前任务做到哪一步、证据是什么、下一步做什么”。任务执行不能依赖把完整历史一直塞回模型。

## 当前实现

`TaskLedger` 保存目标、成功标准、约束、步骤、证据、错误和下一动作。`TaskLedgerController` 负责按 `depends_on` 检查步骤依赖，把步骤结论压缩成 facts/evidence/errors/unresolved，并处理暂停、恢复和快照。

只有成功标准直接出现在步骤结果或证据中才完成任务；无法核验时保持 running/check，而不是让模型自由宣布完成。失败或阻塞步骤恢复后进入 `replan`。

## 为什么先做适配器

当前 `RunState` 已经负责 checkpoint 和恢复。直接再造一套持久化状态会产生两个真相源，所以第一切片先把 Task Ledger 做成独立契约和控制器，使用适配器验证边界；Checkpoint/CAS 接入已在 [[43-M03TaskLedger与CheckpointCAS实践]] 完成。

## 本轮问题记录

- 完成标准汇总第一次把每步字段列表直接传给字符串 `join`，出现类型错误；修复为扁平化 summary/facts/evidence 后通过。
- 阻塞任务暂停恢复后不能直接执行，应该先重规划；恢复逻辑改为检测 failed/blocked 并返回 `replan`。

## 面试表达

“我把 Session History、Task Ledger 和长期 Memory 分开。Task Ledger 只保存当前任务的目标、步骤、验收标准和证据，不保存完整工具输出。恢复时先读账本判断当前步骤和下一动作，再决定是否需要把历史或工具正文重新召回。”

## 证据

- 契约：`schemas/task.py`
- 控制器：`task_ledger.py`
- 测试：`test_task_ledger.py`
- 报告：`docs/reports/2026-09-28-task-ledger-first-slice.md`

## 第一切片边界

Agent Loop 仍以 `AgentState/RunState` 兼容结构运行；独立账本表、事件投影和前端任务进度展示属于后续切片。
