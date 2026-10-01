---
title: Harness 优化知识库
tags:
  - obsidian/index
  - harness
created: 2026-09-23
---

# Harness 优化知识库

这组笔记把 AI Coding、RAG、Skill 课程资料与 Spark Harness 当前实现合并成可检索、可执行的工程知识库。

## 笔记编写规范

后续 Agent 应用开发笔记统一采用以下主线：

1. **有什么问题**：现象、原因、不解决的后果。
2. **用什么思路**：核心设计、选择理由、架构位置和取舍。
3. **怎么解决**：数据结构、Interface、实现步骤、项目文件和异常处理。

为了让读者真正看懂字段和代码，每个核心模块还必须补充一层“设计解释”：

```text
问题
  -> 设计了哪些字段
  -> 每个字段为什么存在、谁写、谁读
  -> 字段和函数如何流动
  -> 关键源码怎么解决问题
  -> 修改后有什么效果
  -> 还有哪些限制
```

字段说明至少使用以下表格：

| 字段 | 类型 | 谁写入 | 谁使用 | 为什么需要 | 没有它会怎样 |
|---|---|---|---|---|---|
| `field_name` | `str` | 生产模块 | 消费模块 | 解决具体问题 | 暴露具体故障 |

函数说明至少回答：输入、输出、调用者、解决的问题；源码片段后必须补一段大白话解释，不能只贴代码不解释。

为了服务实习准备，每篇笔记还应尽量补充：

- 怎么测试以及验收标准；
- 修改前后是什么效果；
- 方案的成本和限制；
- 面试时怎么讲；
- 可以亲自完成的练手任务；
- 可以写进简历的成果表达。

新笔记参考 [[99-Agent应用开发学习笔记模板]]。重点不是抄概念，而是形成“发现工程问题、做出设计选择、实现并验证”的完整项目经验。

## 从这里开始

先看 [[00-总览与学习地图]]。它负责解释文档分层、当前完成度和阅读顺序。

### 当前权威来源

| 目的 | 文件 | 说明 |
|---|---|---|
| 目标方案 | [[../plans/2026-09-25-context-window-memory-optimization-plan]] | 设计目标、边界、接口和阶段计划 |
| 当前状态 | [[../reports/2026-09-28-context-plan-status-audit]] | 以代码、测试和实机证据核对完成度 |
| 上下文实现 | [[16-PromptContextPack与上下文压缩实践]] | ContextPack、预算、压缩、摘要和 Trace |
| Memory 实现 | [[26-长期Memory数据模型与检索实践]]、[[27-Memory审核与Context注入实践]] | 存储、召回、审核、隔离和注入 |
| 问题复盘 | [[18-问题台账与故障复盘]] | 每次问题的现象、根因、修复和验证 |
| 阶段日志 | [[../../progress]] | 按日期记录实现和实验，不替代状态审计 |

### 基础知识和整体架构

- [[01-AI-Coding与Harness核心]]：Agent Loop、工具、预算、会话、执行失败和 MCP。
- [[02-RAG工程手册]]：文档摄取、切片、索引、检索、引用、评测和运维。
- [[03-Skill工程手册]]：触发、契约、渐进加载、模式选择、权限、Subagent、自进化。
- [[04-Spark-Harness模块架构]]：当前代码映射到模块和稳定接口。
- [[05-分阶段实施路线]]：改造顺序、依赖、并行开发和阶段门槛。
- [[06-质量评测与安全策略]]：四层评测、Trace、权限和发布门槛。
- [[07-术语与设计决策]]：术语、关键取舍和未决项。

### Agent Loop 和状态实现

- [[08-Agent范式-ReAct-Plan-Execute-Reflection]]、[[09-Agent Loop 优化方案：模式路由与质量闭环]]：编排范式和质量闭环。
- [[10-Agent Loop 优化方案：上下文工程、任务拆分与反思闭环]]：早期综合方案，保留作设计背景。
- [[11-开源Harness对比与Spark Agent Loop借鉴]]、[[12-Agent Loop具体修改方案]]：外部借鉴和文件级切片。
- [[13-ToolAction与ToolObservation实践]]、[[14-RunEvent实践]]、[[15-PlanStep与ReflectionVerdict实践]]：结构化动作、事件、计划和反思。
- [[17-RunState与Checkpoint实践]]、[[18-多轮对话状态与中断恢复]]、[[19-多轮任务状态字段与版本控制实践]]：任务状态、暂停恢复和版本控制。
- [[20-CapabilityRegistry与ApprovalGate实践]]、[[21-Checkpoint CAS与恢复租约实践]]、[[22-浏览器刷新后的Checkpoint恢复实践]]、[[23-phase事件与恢复观测实践]]、[[24-外部副作用结果查询与崩溃恢复实践]]、[[25-多进程恢复与浏览器验收实践]]：权限、并发和副作用恢复。

### Memory、评测和复盘

- [[28-LoCoMo真实Spark记忆评测]]、[[29-LoCoMo正式留出集运行器审计]]、[[30-LoCoMo留出集真实实验与自动评分边界]]：评测协议、运行器和自动评分边界。
- [[39-M02真实Spark上下文策略实验]]：3k/4k/6k 上下文策略的真实 Spark 开发集压力实验和边界。
- [[40-真实Tokenizer校准与估算误差]]：provider usage、误差统计和安全余量边界。
- [[41-M02复杂ContextPolicy评测]]：五类复杂场景、字符裁剪对照、3k/4k/6k 和真实 Spark 复核。
- [[42-M03TaskLedger第一切片]]：任务账本契约、完成标准、证据回写和 RunState 适配。
- [[43-M03TaskLedger与CheckpointCAS实践]]：账本嵌套 checkpoint、CAS 提交、并发冲突和恢复一致性。
- [[44-M03TaskLedger事件投影实践]]：独立快照/事件表、增量读取和事务一致性。
- [[45-M03TaskLedger标准RunEvent与SSE实践]]：标准事件映射、旧 SSE 兼容和前端状态条。
- [[45-M03TaskLedger接入AgentLoop与标准事件]]：Phase 70 默认 checkpoint 接入、event cursor 和 RunEvent/legacy SSE 投影。
- [[46-M03TaskLedger冲突重算与安全收口]]：CAS 冲突后的安全重算、phase 恢复和 checkpoint_conflict 收口。
- [[47-M03TaskLedger前端步骤展示]]：前端消费紧凑账本事件，展示步骤状态，并支持刷新/切换会话恢复。
- [[48-M03TaskLedger运行时唯一写入口]]：AgentState 适配 TaskLedgerController，统一 Plan/执行/反思/Replan 的结构化写入。
- [[48-M03TaskLedger观察写入口实践]]：工具观察通过 RuntimeAdapter 写入 TaskLedgerController。
- [[49-M03TaskLedger运行时适配验收]]：Phase 73 收口、问题复盘、验证证据和下一阶段并发边界。
- [[50-M03租约续期与失效安全收口]]：Phase 74 续租脉冲、丢租约安全停止和后台 heartbeat 边界。
- [[51-M03WorkerHeartbeat生命周期]]：Phase 75 受控 heartbeat、异常清理和单进程 worker 边界。
- [[52-M03运行取消控制面]]：Phase 76 owner 校验、幂等取消和安全边界收口。
- [[53-M03WorkerSupervisor与推理入口]]：Phase 78 有界 FIFO supervisor、入口接入和进程内/持久化边界。
- [[54-M03持久化Worker队列恢复与取消]]：Phase 79 SQLite 持久化 job、lease 接管、取消审计、重启恢复和取消安全边界。
- [[53-M03TaskLedger多Worker所有权与取消]]：Phase 74-76 的 owner fence、事务边界、测试证据和下一模块问题台账。
- [[31-LoCoMo证据已到达仍答错的审计实践]]、[[32-LoCoMo相对时间提示开发集实验]]、[[33-LoCoMo时间来源与评分审计实践]]、[[34-LoCoMo时间粒度答案审计实践]]、[[35-中文多轮时间场景实机评测实践]]：错误审计和时间场景实验。
- [[36-自动记忆候选写回与审核实践]]、[[37-自动记忆写回开发实验与误召回复盘]]、[[38-文件证据项目记忆与LoCoMo顺序写回实验]]：自动写回、来源证据、误召回和项目记忆。
- [[38-Agent循环稳定性与Harness治理实践]]：循环稳定性、ProgressSignal 和 Tool Runtime 实现复盘。

### 重复主题文件的定位

- [[10-Context Window与记忆系统优化方案]]：综合学习版，适合先理解概念边界；当前状态以状态审计为准。
- [[10-Agent Loop 优化方案：上下文工程、任务拆分与反思闭环]]：早期 Agent Loop 设计背景；具体实现以 12、15、16、17 和 38 为准。
- 其它带“方案”的文件是阶段性设计或外部研究，不自动表示代码已经实现。

## 课程资料状态

| 主线 | 已核验范围 | 证据说明 |
|---|---|---|
| AI Coding | 第 1-10 章主要主线；第 2 章读到小结，其余以读取到的章节主节为主 | 详见 [[01-AI-Coding与Harness核心]] |
| RAG | 截图正文 2.1-10.3；另有 1.1-1.3 已整理内容 | 详见 [[02-RAG工程手册]] |
| Skill Engineering | 截图正文 3.1-10.5 | 第 1-2 章正文未核验，不从目录标题推断 |

## 当前项目入口

- 源研究：`findings.md`
- 模块蓝图：`docs/plans/2026-09-18-harness-modular-blueprint.md`
- 详细实施指导：`docs/guides/2026-09-18-harness-optimization-guide.md`
- RAG/Skill 方案：`docs/plans/2026-09-18-harness-rag-skill.md`

## 如何使用

- 只查当前进度：从“当前权威来源”里的状态审计开始。
- 准备 Context/Memory 面试：按 [[00-总览与学习地图]] 的“想准备 Context/Memory 面试”顺序阅读。
- 继续开发：先读目标方案，再读状态审计和问题台账，最后进入对应实现实践。
- 复盘实验：优先查看 28-38 号评测和 Memory 笔记，区分自动评分、人工复核和真实模型证据。

## Obsidian 使用

将 `docs/obsidian/` 作为 vault 打开即可。首页为本文件；文件名采用编号前缀保持顺序，内部用 Obsidian 双链连接。
