---
title: 长期 Memory 数据模型与检索实践
date: 2026-09-26
tags:
  - memory
  - context-engineering
  - storage
  - interview
---

# 长期 Memory 数据模型与检索实践

> 文档定位：长期 Memory 的实现实践笔记。当前只覆盖已实现的存储、审核、召回和隔离切片；通用 Memory Writer、完整 RAG 和整体方案状态以 [[../reports/2026-09-28-context-plan-status-audit]] 为准。

## 0. 先看懂：什么东西才应该成为长期 Memory

对话历史、当前任务状态、工具输出和长期记忆不是同一种数据：

```text
Session History  保存原话
RunState         保存当前任务怎么恢复
Tool Evidence    保存本次任务的证据
Long-Term Memory 保存跨会话仍然有价值的结构化事实
```

如果把所有聊天内容都当长期记忆，模型的一次误解或一次临时事实就会污染未来所有任务。

### 0.1 字段设计：为什么需要这些字段

| 字段 | 谁写入 | 谁使用 | 为什么需要 | 没有它会怎样 |
|---|---|---|---|---|
| `owner_id` | 认证/API | Store、Search | 区分用户 | 用户之间串记忆 |
| `scope` | Memory Writer | Search | 区分 user/project/session | 不知道记忆适用范围 |
| `scope_id` | API/Writer | Search | 指向具体项目或会话 | 项目记忆可能跨范围使用 |
| `kind` | Writer | 检索/展示 | semantic/episodic/procedural/entity 分类 | 无法按用途筛选 |
| `key` | Writer | 冲突处理 | 标识同一事实槽位 | 新旧事实不能覆盖 |
| `content` | Writer/用户 | Context | 实际记忆内容 | 没有可注入的事实 |
| `source_type` | 审核流程 | Trust policy | 说明来自用户确认还是模型推导 | 幻觉可能直接入库 |
| `source_ref` | Writer | 审计 | 追溯来源 | 无法解释记忆从哪里来 |
| `confidence` | Writer/审核 | 排序 | 表达可信度 | 检索无法区分可靠程度 |
| `importance` | Writer/审核 | 排序和预算 | 决定是否值得占用上下文 | 低价值记忆挤掉关键内容 |
| `status` | Store/Review | Search | active/superseded/deleted | 旧事实和新事实同时生效 |
| `expires_at` | Writer | Search | 支持过期 | 临时事实永久污染上下文 |

### 0.2 函数怎么配合

```text
propose()
    -> 创建 pending candidate，不进入检索
review()
    -> 校验 owner、审核一次性和冲突，批准后写 active
save()
    -> 直接保存 user_confirmed 的可信记忆
search()
    -> 按 owner/scope/status/过期时间过滤，再排序召回
delete()
    -> 软删除，保留审计事实
```

关键原则：`owner_id` 和 `scope` 是检索边界，不是普通标签；任何排序优化都不能绕过它们。

源码示例见本文第 3 节的 `MemoryItem` 契约；它把 `owner_id`、`scope`、`source_type`、`confidence`、`importance` 和生命周期字段放在同一个可校验对象里。

### 0.3 最后得到什么效果

```text
修改前：模型推导或工具输出可能直接污染长期记忆
修改后：候选先 pending，经过同一 owner 审核后才进入 active 检索
```

同一作用域的同一个 `key` 更新时，旧值变成 `superseded`，新值成为 active；旧记录仍保留，方便审计和排查。

## 1. 问题

当前项目有三种容易混淆的数据：`session_store` 保存对话正文，`RunState` 保存当前任务状态，`reflexion` 保存短经验。它们都叫“记忆”，但生命周期、可信度和使用方式不同。项目原先没有独立的长期 Memory 契约，无法回答：一条记忆属于谁、属于哪个项目、来自哪里、什么时候过期、如何覆盖和撤销。

## 2. 边界设计

| 数据 | 生命周期 | 是否直接注入长期上下文 |
|---|---|---|
| Session History | 当前会话 | 只回放最近对话 |
| RunState / Task Ledger | 当前任务 | 用于恢复和当前步骤 |
| Reflexion | 跨任务经验 | 只作为短经验候选 |
| RAG Evidence | 外部资料 | 作为可引用证据，不自动记忆化 |
| Long-Term Memory | 跨会话 | 检索命中后按预算注入 |

长期记忆只保存跨任务仍有价值的内容，例如用户确认的偏好、项目事实、实体属性和可复用流程。

## 3. 字段

`MemoryItem` 位于 `schemas/memory.py`：

```python
MemoryItem(
    id="",
    owner_id="alice",
    scope="user",          # user / project / session
    scope_id="",
    kind="semantic",       # semantic / episodic / procedural / entity
    key="preferred_language",
    content="用户偏好中文回答",
    source_type="user_confirmed",
    source_ref="",
    confidence=1.0,
    importance=0.8,
    tags=["preference"],
    metadata={},
    status="active",
    expires_at=None,
)
```

关键约束：

- `owner_id` 必填，防止用户之间串记忆；
- `project/session` 必须提供 `scope_id`；
- 记忆来源可追溯；
- confidence、importance 都限制在 0 到 1；
- active、superseded、deleted 区分当前有效性；
- 有过期时间的记忆不参与检索。

## 4. 存储与检索

`memory_store.py` 使用 SQLite `memory_items` 表，提供：

- `save(item)`：同一 owner、scope、scope_id、key 的旧 active 记忆标记为 `superseded`；
- `search(owner_id, query, scope, scope_id, limit)`：按 owner 和 scope 隔离，词法命中后按命中数、importance、confidence 和更新时间排序；
- `delete(owner_id, memory_id)`：软删除，保留审计事实；
- `init_db()`：创建索引，避免把检索状态塞进 Session History。

第一版采用词法检索，原因是可解释、无外部向量依赖、适合验证权限和生命周期。后续可以替换排序器或增加向量索引，但不能改变 `MemoryItem` 和 owner/scope 边界。

## 5. 写入准入

模型推导、工具输出和 Reflection 不能默认直接成为长期记忆。`memory_store.save()` 只允许 `user_confirmed`；其他来源先通过 `propose()` 暂存，再由同一 owner 调用 `review()` 审核。候选未经批准不会进入检索。

这避免了两个风险：

1. 模型幻觉被永久化；
2. 一次任务里的临时工具事实污染所有未来任务。

## 6. 遇到的问题

### 问题：把 Session History 当长期 Memory

**根因：** 两者都跨请求可见，但 Session History 是原始对话证据，Memory 是经过筛选、带来源和生命周期的结构化事实。

**解决：** 单独建立 `MemoryItem`、`memory_items` 表和检索接口；不改现有 Session History 回放路径。

### 问题：范围字段不足导致项目记忆串用

**解决：** 增加 `scope` 和 `scope_id`。用户级记忆使用 owner 隔离，项目级和会话级记忆必须绑定具体范围。

### 问题：不可信内容直接写入长期记忆

**解决：** 初版仅允许 `user_confirmed` 直接写入；Phase 29 已改为 `propose()` 暂存其他来源，再由同一 owner `review()`，批准后才进入 active 检索。

## 7. 测试证据

```text
Memory 存储/检索：4/4
Contracts 回归：通过
```

覆盖：owner 隔离、scope_id 校验、同 key 覆盖、过期过滤、软删除、置信度与来源字段。

## 8. 面试表达

> 我没有把所有历史都叫 Memory。Session History 保存原话，RunState 保存当前任务恢复状态，Reflexion 保存执行经验，RAG 保存外部证据，Long-Term Memory 只保存跨任务仍有价值的结构化事实。MemoryItem 必须有 owner、scope、source、confidence、importance 和生命周期。第一版先做 SQLite 词法检索验证边界，写入默认要求用户确认，避免模型幻觉或临时工具输出永久污染后续上下文。

## 9. 候选审核与上下文注入

`memory_candidates` 保存待审核内容。审批以 owner 校验，并且每个候选只能审核一次；批准、写入 active 记忆和同 key 旧值转 `superseded` 在一个 SQLite 事务内完成。候选 id 不能被另一个 owner 复用来覆盖原记忆。

Agent Loop 从认证层接收 `owner_id`，只召回 user 范围和当前 `session_id` 范围的 active、未过期记忆。未提供 owner 的直接调用不做 Memory 查询；项目范围记忆等项目实体接入后再扩展。

user 与当前 session 同 key 同时命中时，session 是更窄的范围，优先于 user 默认值注入；同一 scope 内的更新仍由 superseded 状态处理。

Prompt Builder 将记忆放入独立 `memory` section，并写明“仅作参考事实，以当前请求和系统规则为准”。每条记忆作为完整单元按 importance、confidence 和更新时间排序；预算不足时整条跳过并记录 `memory:drop_low_priority`，不截断事实。`BudgetLedger` 单独记录 `memory` token 估算。

## 10. 下一步

- [ ] 增加项目范围记忆与项目实体权限；
- [ ] 增加语义检索评估，衡量词法检索漏召回；
- [ ] 增加记忆冲突的用户确认与过期清理；
- [ ] 再评估向量检索和 embedding，不提前引入复杂依赖。

## 相关笔记

- [[10-Context Window与记忆系统优化方案]]
- [[19-多轮任务状态字段与版本控制实践]]
- [[24-外部副作用结果查询与崩溃恢复实践]]
