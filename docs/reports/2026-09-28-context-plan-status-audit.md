# 上下文与 Memory 方案实施状态审计

审计日期：2026-09-28

> 文档定位：Context/Memory 主题的当前状态权威来源。这里的“已完成”必须同时有代码、测试或实机证据；目标方案和学习笔记中的设计项不会自动计入完成度。

对照文档：

- `docs/plans/2026-09-25-context-window-memory-optimization-plan.md`
- `docs/plans/2026-09-25-agent-loop-concrete-modification-plan.md`
- `docs/obsidian/16-PromptContextPack与上下文压缩实践.md`

## 结论

当前完成的是 **M02 PromptContextPack 第一版**，不是整份上下文、Task、Memory、RAG 方案。

之前把“第一版上下文压缩切片完成”表述成“整体方案完成”，口径不准确。本审计将“代码存在”“测试通过”和“完整方案交付”分开统计。

## 状态总表

| 方案模块 | 状态 | 实际情况 |
|---|---|---|
| P0 超长历史边界 | 已完成 | 超长最新消息不再让 history 为空；有回归测试 |
| M02 ContextPack 与分段预算 | 部分完成 | `PromptContextPack`、统一估算、工具链压缩、Memory 分段和 Trace 已有 |
| M02 单一预算事实源 | 部分完成 | `RuntimeContext` 已绑定 Agent Loop 的同一个 `BudgetLedger`；直接子上下文使用局部账本并可显式 merge，跨 Agent Orchestrator 自动收口和所有入口迁移仍待完成 |
| M02 精确 tokenizer | 未完成 | 当前是保守启发式 `estimate_tokens()` |
| M03 Task Ledger | 部分完成 | 已有 `TaskLedger` 契约/控制器、确定性状态迁移、RunState 显式嵌套、Checkpoint/CAS 原子提交、独立快照/事件投影、Agent Loop 默认接入和冲突自动重载重算；前端展示和 controller 唯一写入口仍缺 |
| M03 稳定历史摘要 | 部分完成 | 已有带版本/来源/覆盖消息数的确定性摘要、summary section、跨请求持久化、消息游标增量合并和 SQLite CAS；模型摘要质量、回滚和更复杂的摘要策略仍待完成 |
| M04-M06 ToolObservation | 部分完成 | summary/facts/evidence/files_changed 已有；完整外部引用句柄和命令证据还不完整 |
| M07 Memory 数据模型与召回 | 部分完成 | user/project/session Memory、审核、跨会话召回已验证 |
| M07 通用 Memory Writer | 部分完成 | 显式偏好和文件动作已做；通用任务/工具事实提取仍未完成 |
| M07 Reflexion | 已有基础实现 | 关键词经验本存在，但不是完整质量记忆治理 |
| M08/M09 RAG | 未开始 | 没有完整增量索引、chunk、检索、引用校验链路 |
| 真实模型压缩质量评测 | 未完成 | 目前主要是确定性假模型和结构测试，缺少稳定 A/B 质量门槛 |
| 企业级 Policy/Validator/安全余量 | 部分完成 | 已有 `context_policy.py`、3k/4k/6k 档位、软/紧急/硬上限、最终消息校验和 Trace 记录；精确 tokenizer、故障注入和质量门槛仍未完成 |

## 已完成证据

- `test_prompt_context.py`：26/26。
- `test_runtime_context.py`：49/49。
- 超长历史、工具结果优先级、assistant/tool 配对、Memory 独立预算均有测试。
- 实机新会话 Trace 已证明 `history.message_count=0` 时仍有 `memory` section。
- Trace 已保存脱敏的上下文摘要，不保存完整 Prompt 或 Memory 正文。
- `test_m02_context_closure.py` 已验证 8 路摘要 CAS 并发只有一个旧版本写入成功，父子账本合并保留 scope 归因。
- `docs/reports/2026-09-28-context-policy-real-spark-evaluation.md` 已记录 3k/4k/6k/legacy 的真实 Spark 开发集结果；这是压缩回归证据，不是泛化质量门槛。
- `docs/reports/2026-09-28-tokenizer-calibration-spark.md` 已记录 6 个样本的 provider usage 校准；P50 误差 4、P95 误差 807，当前仍保留 heuristic。

## 未完成的关键工作

### 1. 稳定历史摘要

当前 `_recent_history()` 仍保留最近若干轮；`RollingSummaryBuilder`、独立 `summary` section 和 `session_summaries` 持久化已支持按消息游标增量合并，`save_summary(expected_version=...)` 通过 SQLite CAS 防止旧请求覆盖新摘要，摘要失败时保留旧摘要。还没有：

- 接入模型摘要器后的质量评测、版本回滚和摘要事实冲突处理；
- 面向长任务的摘要质量门槛和跨进程恢复演练。

### 2. 预算统一

`agent_loop.py` 创建运行期 `BudgetLedger`。`RuntimeContext` 已增加同一 Ledger 的私有绑定和同步快照，`run()` 返回 `runtime_context`；直接子上下文通过局部账本和显式 merge 汇总，避免深拷贝父账本事件历史。仍需把所有入口迁移到统一注入，并在 Orchestrator 中定义跨 Agent 的自动收口和租约边界。

### 3. 真实模型质量

结构测试能证明“没有超预算”和“关键段没有被裁掉”，不能证明复杂任务质量。本轮已完成 3k/4k/6k/legacy 的 16 次 Spark 开发集回归，全部 4/4 命中，并完成 6 样本 provider usage 校准；仍需要更大独立留出集、无压缩/旧字符裁剪基线、工具失败和多步 Plan/ReAct A/B。

### 4. RAG 和通用事实记忆

当前 Memory 不能替代 RAG。RAG 的索引、chunk、版本、引用和无命中拒答仍是后续模块；工具/任务事实自动写回也不能用当前显式偏好切片冒充完成。

## 后续实施顺序

下面只列当前仍有工作的项。已经完成的第一版能力保留在后面的追加切片记录中，不再重复列为“未开始”：

1. **M02 收口**：摘要按消息游标增量合并，增加并发 CAS；把 `RuntimeContext` 的统一账本边界扩展到子上下文；接入真实 tokenizer 并统计估算误差 P50/P95。
2. **M03 Task Ledger**：继续把当前 `RunState`、`Checkpoint`、`PlanStep` 收敛成任务账本；契约、CAS 提交、恢复一致性、独立事件投影、Agent Loop 默认接入和冲突重算已完成，前端展示和唯一写入口仍待完成。
3. **M04-M06 工具证据**：补完整的外部引用句柄、命令结果证据和稳定 `StepResult`，避免工具原文重新挤占上下文。
4. **M07 Memory Writer**：在现有显式偏好和文件动作切片上，增加经过来源校验的任务/工具事实提取；继续保持审核、owner 隔离和撤销。
5. **M08/M09 RAG**：独立实现索引、切片、召回、重排、版本和引用校验；RAG 与长期 Memory 分开记账和评测。
6. **真实质量与故障评测**：固定 Spark 3k/4k/6k A/B、摘要质量、压缩后任务成功率、上下文超限和恢复故障注入门槛。

## 2026-09-28 追加切片：ContextPolicy 与 ContextValidator

本轮新增：

- `context_policy.py`：统一定义原始窗口、输出预留、安全余量、有效硬上限、软/紧急压力级别，以及 3k/4k/6k 压测档位。
- `PromptContextBuilder(policy=...)`：按策略的有效输入额度裁剪，旧的 `total_budget/output_reserve` 调用保持兼容。
- `ContextValidator`：校验必需段、总量一致性、有效硬上限、assistant/tool 配对和必要证据，并返回结构化结果。
- `agent_loop.py`：每次 ContextPack Trace 增加 `validation` 和 `policy` 摘要；不保存完整 Prompt 正文。
- `.env`：增加 `CONTEXT_POLICY_PROFILE` 与 `CONTEXT_SAFETY_MARGIN`，默认 `legacy`，避免未经评测改变线上行为。

验证结果：`test_context_policy.py` 25/25、`test_prompt_context.py` 26/26、`test_runtime_context.py` 49/49。

边界：这不是精确 tokenizer，也不是完整滚动摘要质量系统；当前真实 Spark 只有小型开发集，复杂质量 A/B、故障注入和跨 Agent 预算自动收口仍待完成。

## 2026-09-28 M02 收口补充

- 摘要消息游标和 CAS 已通过单元测试及 8 路并发压力测试。
- 父子预算局部记账和一次性汇总已通过测试；这不等于多 Agent Orchestrator 的全局预算治理完成。
- 真实 Spark 压力实验已落盘，但 tokenizer 仍为 heuristic，实验结果只作为开发回归证据。

## 2026-09-28 M03 Task Ledger 第二切片

- `RunState` 新增可选 `task_ledger`；旧 checkpoint 没有该字段时仍能从旧 steps/core_intent 适配。
- `TaskLedgerController.commit_to_checkpoint()` 将账本、步骤/status 同步和外层 `state_version` CAS 作为一次提交。
- 并发测试证明两个旧版本 writer 只有一个成功，旧账本不能覆盖胜者；恢复后优先读取显式账本。
- 验证：Task Ledger/Checkpoint 12 passed；与 Contracts、RunState、Progress、RunEvent 回归合计 56 passed。
- 当时仍未完成：独立 `task_ledger_events` 表、标准事件投影、自动冲突合并、Agent Loop 默认 controller 接入和前端任务进度展示；事件表已在后续第三切片补齐。详见 `docs/reports/2026-09-28-task-ledger-checkpoint-cas.md`。

## 2026-09-28 M03 Task Ledger 事件投影第三切片

- 新增 `TaskLedgerEvent` 契约、`task_ledger_events` 表和 `load_task_ledger_events(after_event_id=...)` 增量读取。
- 事件 payload 只保存状态、下一动作、步骤状态和证据/错误计数，不复制完整目标、工具正文或对话。
- 账本快照、事件和 checkpoint CAS 共用同一 SQLite 事务；冲突时事件一起回滚。
- 相关测试 23 passed；标准 `RunEvent`/SSE 投影、Agent Loop 默认写入口、自动冲突重算和前端展示仍未完成。详见 `docs/reports/2026-09-28-task-ledger-event-projection.md`。

## 2026-09-28 M03 Task Ledger Agent Loop 第五切片

- `persist_checkpoint()` 默认从当前兼容 `AgentState/Step` 生成 `RunState.task_ledger`，保存成功后按 event cursor 投影新增账本事件。
- 新增标准 `task_ledger_changed` RunEvent，并保留 `type=task_ledger` 的 legacy SSE 投影；恢复时不重复发送历史事件。
- 带 `session_id` 的 Agent Loop 行为测试通过；匿名 legacy 请求仍按原设计不落 checkpoint。
- 相关回归 39 passed，扩展回归 58 passed；自动冲突重算、前端消费和 controller 唯一写入口仍待完成。详见 `docs/reports/2026-09-28-task-ledger-agent-loop-events.md`。

## 2026-09-29 M03 Task Ledger CAS 冲突自动重算

- `persist_checkpoint()` 遇到 `CheckpointConflictError` 会重新加载最新快照，以最新账本为基线合并本轮结构化事实并有限重试。
- 重载后同步更新 `RunStateController.state`，避免完成状态写回旧对象。
- 自动重载回归通过；前端步骤展示和 controller 唯一写入口仍未完成。详见 `docs/reports/2026-09-29-task-ledger-cas-auto-recompute.md`。

## 2026-10-04 追加审计（状态总表修正）

2026-09-28 审计之后、本审计日期之前的改动以工作区代码和评测产物为准，状态总表作如下修正：

| 方案模块 | 修正后状态 | 依据 |
|---|---|---|
| M08/M09 RAG | **部分完成 → 已接入 Agent Loop**（修正"未开始"的过期结论） | `rag/`（chunker/store/fusion/retriever/service 等）+ `tools.rag` 注册 `rag_search`，`agent_loop` 发 `rag_retrieved` 事件并按运行重置检索日志；评测 `data/rag_eval_baseline.json`（开发集 Recall@5 0.98）、`data/rag_eval_holdout.json`（holdout Recall@5 0.611）、`data/rag_eval_rerank.json`（重排后 MRR 0.872→0.898）；测试 6 个文件（test_rag* + test_eval_rag_retrieval）合计 97 项通过（含 subagents/release） |
| 多 Agent 编排 | 新增 M11 Subagent 运行器骨架 | `subagents/`（线程级隔离、并行调度、冲突检测、evidence 验收；非进程沙箱，执行函数由调用方注入） |
| 发布治理 | 新增 M15 治理链骨架 | `release/`（候选→隔离评测→安全门→人工审批→发布/回滚状态机，`publish()` 三证缺一即拒） |
| 事件/SSE | Wave 5 结构化事件 | `run_events.py` 增加 `skill_invoked` / `rag_retrieved` / 引用事件的 legacy SSE 投影；`run_event_buffer.py` 与流恢复切片 |

同期（2026-10-01~10-02）落在 Context/Memory 方案之外、但共享能力登记表的扩展层：

- 技能市场（`skill_store.py` + `docs/skills-market.md`）、连接器（`connector_manager.py` /
  `connector_source.py` / `connectors/shell` + `docs/connectors.md`）、专家层 Phase 1/1.5
  （`expert_store.py` + `docs/experts.md`：人设 + 技能收窄 + 模型档位 + token 预算 + 连接器收窄）。
- 移动端工作根隔离（`workroot_store.py`、`user_work_roots` 表 + `test_workroot_isolation.py`）。
- 边界：专家/连接器存储层无独立单测，依据 2026-10-02 的 API 烟测与运行日志。

其他主题的当前状态仍以各自方案文档为准；延迟 benchmark 的失败审计与 answer_quality
标注见 `docs/reports/2026-10-04-latency-failed-trace-audit.md`。

