---
title: M03 Task Ledger CAS 冲突自动重算实践
date: 2026-09-29
tags:
  - task-ledger
  - checkpoint
  - cas
  - recovery
  - interview
---

# M03 Task Ledger CAS 冲突自动重算实践

## 先记住一句话

CAS 冲突后不能把旧快照再写一次。要重新读取最新状态，以它为基线，把本轮新增的结构化事实重算进去，再有限重试。

## 具体链路

```text
persist_checkpoint()
  -> save_checkpoint(expected=旧版本)
  -> CheckpointConflictError
  -> load_checkpoint(最新版本)
  -> TaskLedgerController.recompute_after_conflict()
  -> 重新绑定 RunStateController
  -> save_checkpoint(expected=最新版本)
```

## 这次遇到的问题

第一次重载实现只替换了 `durable_state`。`RunStateController` 还指向旧对象，所以最后调用 `complete()` 时，新快照没有变成 `completed`，数据库仍保存为 `running`。

修复方式是替换快照后同步更新 `run_controller.state`。这类问题说明恢复逻辑不仅要更新数据，还要检查所有持有旧对象引用的控制器。

## 合并规则

- 最新快照是基线；
- facts、evidence、errors、unresolved 合并去重；
- retry_count、tool_calls 取较大值；
- pending/running 不能回退最新的 done/failed/blocked；
- 事件和完整工具输出仍留在各自存储，不复制进账本。

## 验证

恢复一个 paused checkpoint，第一次保存人为制造 CAS 冲突。系统成功重载并重试，最终状态为 `completed`，trace 中有 `reloaded` 记录。

## 还没做

前端步骤列表和 controller 唯一写入口仍是后续切片。
