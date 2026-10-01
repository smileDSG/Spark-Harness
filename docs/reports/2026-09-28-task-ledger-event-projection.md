# M03 Task Ledger：事件投影第三切片

**日期：** 2026-09-28  
**状态：** 事件投影完成；标准 RunEvent 接入、Agent Loop 默认写入口和前端展示仍待后续

## 1. 本轮目标

给 Task Ledger 增加可查询的独立投影，支持：

- 查询任务状态变化，不必解析完整 checkpoint JSON；
- 按事件 ID 增量读取，给后续 UI 和评测使用；
- 事件只保存状态摘要，不复制完整对话、工具正文或敏感事实原文；
- checkpoint/CAS 失败时，账本和事件一起回滚。

## 2. 实现

### 2.1 独立账本快照表

`checkpoint_store.py` 已有 `task_ledgers` 表，保存当前账本快照和账本版本。`save_checkpoint()` 在同一个 SQLite 事务里同步更新 `run_checkpoints` 和 `task_ledgers`。

独立表是查询投影，不改变主写入口。正常运行应使用 `TaskLedgerController.commit_to_checkpoint()`；直接 `save_task_ledger()` 只适合迁移、初始化或独立账本测试，不能和 RunState 随意双写。

### 2.2 事件表和契约

新增 `TaskLedgerEvent` 契约和 `task_ledger_events` 表。每条事件包含：

- `run_id/task_id`；
- `event_type`：created、updated、paused、resumed、replanned、completed、failed；
- 外层 `state_version` 和账本版本；
- 紧凑 payload：状态、下一动作、当前步骤、步骤状态、证据数和错误数。

不会把 goal、工具输出、完整 facts 或对话正文放进事件 payload。

### 2.3 增量读取

`load_task_ledger_events(run_id, after_event_id=...)` 按自增 `event_id` 返回事件。事件使用唯一键 `(run_id, state_version, ledger_version, event_type)`，重复保存同一版本不会产生重复投影。

## 3. 原子性

在 `save_checkpoint()` 中，账本快照和事件插入位于同一个事务。CAS 条件更新失败会抛出 `CheckpointConflictError`，事务回滚，不能留下“checkpoint 没写成功但事件已经出现”的假记录。

## 4. 验证

- 独立账本初始化会生成 `created` 事件；
- paused 更新会生成 `paused` 事件；
- `after_event_id` 能只读取后续事件；
- 并发 CAS 最终只有胜者事件，版本序列为 `[0, 1]`；
- `delete_task_ledger()` 同时删除快照和事件；
- `test_task_ledger_checkpoint.py`、`test_checkpoint_store.py`、`test_contracts.py`、`test_task_ledger.py`：23 passed；
- Python AST：通过。

## 5. 遇到的问题和解决方式

### ISSUE-M03-004：账本变化没有可查询的增量轨迹

**现象：** 只能读取最新 RunState 或完整账本，无法回答“什么时候暂停、哪一步完成、恢复后发生了什么”。

**解决：** 增加独立快照表、事件表和按 event ID 增量读取接口；payload 只保留状态摘要。

### ISSUE-M03-005：事件可能先于 checkpoint 落盘

**风险：** 如果事件和 checkpoint 分开写，CAS 冲突或进程异常会留下与真实状态不一致的事件。

**解决：** 账本 upsert、checkpoint CAS 和事件插入共用一个 SQLite 事务；失败全部回滚。

### ISSUE-M03-006：恢复事件类型时漏查旧 status

**现象：** 为区分 `paused -> resumed`，代码读取旧账本状态时访问了 `previous["status"]`，但 SQL 只选择了版本和 JSON，CAS 提交触发 `IndexError`。

**解决：** 将 `status` 加入旧账本查询，并补充 paused/resumed 回归；23 个相关测试重新通过。

## 6. 当前边界

- `task_ledger_events` 还是独立查询投影，不是现有 `RunEvent`/SSE 的标准事件；
- Phase 69 已增加 TaskLedgerEvent 到标准 RunEvent/SSE 的显式映射，但 Agent Loop 还没有默认把每次 controller 迁移都提交到该入口；
- 没有自动冲突合并，冲突仍要求重新加载最新账本后重算；
- 前端还没有消费增量事件展示步骤进度。

## 7. 面试表达

“我把 Task Ledger 的当前快照和变化轨迹分开：快照用于恢复，事件投影用于查询和审计。两者在同一个 checkpoint/CAS 事务里提交，CAS 冲突会连事件一起回滚。事件只保留状态和计数，不把工具正文复制进长期日志，避免存储和隐私边界失控。”
