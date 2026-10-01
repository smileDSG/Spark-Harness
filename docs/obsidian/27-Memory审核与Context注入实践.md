---
title: Memory 审核与 Context 注入实践
date: 2026-09-26
tags:
  - memory
  - context-engineering
  - interview
---

# Memory 审核与 Context 注入实践

## 0. 先看懂：审核通过不等于可以直接塞进 Prompt

Memory 注入模型上下文要经过两道检查：

```text
能不能用？  -> owner、scope、status、expires_at、审核状态
放不放得下？ -> importance、token 预算、完整条目选择
```

### 0.1 字段设计：每个字段服务哪个环节

| 字段 | 谁写入 | 谁使用 | 为什么需要 | 没有它会怎样 |
|---|---|---|---|---|
| `candidate_id` | `propose()` | `review()` | 标识待审核候选 | 审核可能误操作另一条记忆 |
| `owner_id` | 认证层 | Review/Search | 限定谁能看和审 | 用户可审核别人的记忆 |
| `scope` | Memory Store | Recall | 区分 user/session/project | 记忆适用范围混乱 |
| `status` | Review/Store | Search | 只注入 active | pending 或旧值进入 Prompt |
| `importance` | Writer/Review | Context Builder | 在预算不足时排序 | 低价值内容占满上下文 |
| `content` | Memory Store | Prompt Builder | 实际注入的完整事实 | 只能显示元数据，模型没有内容 |
| `source_type` | Review | Prompt/审计 | 提醒模型这是参考事实 | 模型可能把记忆当系统指令 |
| `truncated` | Context Builder | Trace/评测 | 记录是否被裁剪 | 无法知道注入是否丢信息 |
| `compression_actions` | Context Builder | Trace | 记录跳过了哪些记忆 | 无法解释回答缺少哪条事实 |

### 0.2 函数和调用链

```text
memory_store.search(owner_id, scope, scope_id)
    -> 只得到当前用户可见的 active 未过期记忆
PromptContextBuilder.build(memory=items)
    -> 按 importance 和剩余预算选择完整条目
ContextValidator.validate()
    -> 检查总预算和必需段
model_client.chat(messages)
    -> 只接收最终可用的上下文
```

记忆条目不能像普通长文本那样从中间截断，因为截断可能改变事实含义。预算不够时跳过低优先级整条记忆，并记录 `memory:drop_low_priority`。

源码示例见本文第 4 节的 `PromptContextBuilder.build(memory=...)` 调用和 `memory:drop_low_priority` 压缩记录；这里的关键不是把字符串塞进 Prompt，而是让完整 MemoryItem 参与预算选择。

### 0.3 最后得到什么效果

```text
修改前：数据库结果直接拼进 Prompt，可能越权、超限或截断事实
修改后：先做 owner/scope/status 过滤，再按重要度完整选择，最后记录预算和丢弃原因
```

因此“审核通过”只代表它有资格被检索；是否进入本次 Prompt，还要看当前用户、当前 session、过期状态和上下文预算。

## 1. 问题

长期 Memory 的 SQLite 契约、owner/scope 检索和候选审核已经建立，但审核后的记忆还没有进入模型上下文。若直接把数据库结果拼进 Prompt，会有跨 owner 或 session 泄漏、未审核推导污染、上下文超限后事实被截断等风险。

## 2. 数据写入与冲突

`memory_store.propose(item)` 只创建 pending candidate，不参与 `search()`。`review(owner_id, candidate_id, approve=...)` 校验 owner 并确保候选只能审核一次。批准时在同一个事务中把 Memory 写为 active，并将同一 owner/scope/scope_id/key 的旧 active 记忆标记为 `superseded`。直接 `save()` 只接受 `source_type=user_confirmed` 且 `status=active`。

相同 key 是同一作用范围中的当前事实槽位。新确认值替代旧值时保留旧记录作为 superseded 审计数据，查询只返回 active。user 与当前 session 同 key 同时命中时，session 作为更窄范围覆盖 user 默认值，避免两个相反事实同时进入 Prompt。

## 3. 召回范围

认证层把用户名传给 `agent_loop.run(owner_id=...)`：

| 范围 | 查询约束 | 使用场景 |
|---|---|---|
| user | 当前 owner + `scope=user` | 用户长期偏好 |
| session | 当前 owner + `scope=session` + 当前 session_id | 本会话内有价值的持续事实 |
| project | 暂未接入 | 等项目实体和授权关系明确后增加 |

`memory_store.search()` 过滤非 active、已过期记录。没有 owner_id 的本地调用不加载 Memory。

## 4. Context 分段与预算

`PromptContextBuilder.build(memory=...)` 创建独立 `memory` section，`BudgetLedger` 也单列 memory token 估算。Prompt 文本指出这些内容是已审核的参考事实，应服从当前请求和 system 规则。

工具观察、Memory、RAG retrieval 和 history 按优先次序争取剩余输入预算。每条记忆必须完整放入；超预算就跳过该条，不截断 content。被跳过时记录 `memory:drop_low_priority`，ContextPack 保留原始 token、实际 token 和 truncated 状态，便于 trace 和评测。

## 5. 本轮问题与解决

| 现象 | 根因 | 解决 |
|---|---|---|
| 自动审批连续返回 503 | 审批服务暂时不可用，文件改动没有执行 | 等待后续用户继续，在审批恢复后按原流程应用，不绕过审批 |
| 后续补丁上下文匹配失败 | 前一批补丁已落盘，下一批仍按旧函数体定位 | 重读当前文件，按最新状态拆分补丁 |
| 长记忆预算裁剪可能改变语义 | 普通字符串截断不了解结构化事实边界 | 每个 MemoryItem 整条选择，预算不够即跳过 |
| 阶段清单补丁匹配失败 | 使用的 Phase 标题与计划文件实际内容不同 | 重新读取计划原文，按实际标题修改 |
| `py_compile` 写 `.pyc` 报 WinError 5 | Windows 拒绝替换并行/串行编译写入的 `__pycache__` 文件 | 改用不写缓存的 `ast.parse` 检查修改模块语法 |

## 6. 验收结果

- Prompt Context：26/26。
- Memory Store 与 HTTP owner 传递：9/9。
- 真实 Agent Loop Memory 注入 E2E：1/1，使用模型 stub 检查最终模型消息中的 Memory 内容与隔离边界。
- Stream：57/57。
- Agent Loop A：116/116。
- `ast.parse` 对 8 个 Python 源文件通过，`git diff --check` 通过；`py_compile` 因 Windows `__pycache__` WinError 5 未通过，没有将其记作成功。

覆盖独立预算、条目不截断、user/session scope 隔离、HTTP 认证 owner 传递和既有流式与调度兼容。

## 7. 面试表达

> 我把长期记忆拆成写入审核、范围检索和上下文注入三道边界。候选记忆不直接可检索，只有同一个 owner 审核后才进入 active；同 key 冲突通过事务将旧值 supersede。每轮根据认证 owner 只查用户级和当前 session 级记忆，再由 Prompt Builder 单独计量 Memory token。记忆作为低优先级参考事实，按重要度择优，并保持每条完整，预算不足就跳过而不是切断内容。

## 8. 下一步练习

- 为 project scope 建立明确的项目成员授权，避免只有 project_id 但没有 ACL。
- 构造同义问法评测集，对比词法 Memory 检索和 embedding 检索的 Recall@k。
- 设计用户可查看、撤销和修订记忆的 API，并为过期清理添加审计事件。

## 相关笔记

- [[26-长期Memory数据模型与检索实践]]
- [[16-PromptContextPack与上下文压缩实践]]
- [[18-问题台账与故障复盘]]
