# Spark Assistant 文档入口

这份目录同时包含目标方案、实现记录、评测报告和 Obsidian 学习笔记。先按文档类型判断用途，再阅读正文。

## 先看什么

1. `obsidian/00-总览与学习地图.md`：知识库入口和阅读顺序。
2. `reports/2026-09-28-context-plan-status-audit.md`：Context/Memory 当前完成度。
3. `plans/2026-09-25-context-window-memory-optimization-plan.md`：目标方案和后续路线。
4. `obsidian/16-PromptContextPack与上下文压缩实践.md`、`obsidian/26-长期Memory数据模型与检索实践.md`：已实现切片。
5. `obsidian/18-问题台账与故障复盘.md`：问题、根因、解决方式和验证记录。
6. `reports/2026-09-28-context-policy-real-spark-evaluation.md`：M02 第一切片的真实 Spark 压力实验。
7. `reports/2026-09-28-tokenizer-calibration-spark.md`：provider usage 与 heuristic 估算误差校准。
8. `reports/2026-09-28-context-policy-complex-evaluation.md`：M02 五类复杂 ContextPolicy 合成评测和 8 条 Spark 复核。
9. `reports/2026-09-28-task-ledger-first-slice.md`：M03 Task Ledger 契约、状态迁移和 RunState 适配。
10. `reports/2026-09-28-task-ledger-checkpoint-cas.md`：M03 Task Ledger 与 Checkpoint/CAS 第二切片。
11. `reports/2026-09-28-task-ledger-event-projection.md`：M03 Task Ledger 事件投影第三切片。
12. `reports/2026-09-28-task-ledger-agent-loop-events.md`：M03 Agent Loop 默认接入与标准事件第四切片。
13. `reports/2026-09-29-task-ledger-cas-auto-recompute.md`：M03 CAS 冲突自动重载与账本重算。
14. `sources/2026-09-29-xiaolinnote-agent-latency-trace.md`：外部 Agent 延迟 Trace 文章整理与当前 harness 映射。
15. `plans/2026-09-29-agent-latency-observability-plan.md`：Agent 延迟观测、Trace/Span 和回放验收方案。
16. `reports/2026-09-29-worker-queue-recovery.md`：持久化 Worker 队列的 claim/reclaim、取消安全和恢复验收。
17. `obsidian/54-M03持久化Worker队列恢复与取消.md`：本切片的实现理解、问题台账和面试问答。
18. `reports/2026-10-04-latency-failed-trace-audit.md`：延迟 benchmark 90 条失败 Trace 的根因审计（answer 管道假影 / 判据假阴性 / 真实内容缺口）与 answer_quality 标注后的正式对比。
19. `experts.md`、`connectors.md`、`skills-market.md`：扩展层（专家 / 连接器 / 技能市场）三个面的实现与使用文档。
20. `../data/rag_eval_baseline.json`、`../data/rag_eval_holdout.json`、`../data/rag_eval_rerank.json`：RAG 接入 Agent Loop 后的开发集 / holdout / 重排评测产物。
21. `sources/2026-10-06-harness-features-survey.md`：六家 harness（Trae/Qoder/Codex/Claude Code/WorkBuddy/ZCode）辅助能力对照与选型。
22. `automations.md`：自动化流程（定时任务）的使用与语义文档；`connectors.md` 附 MCP stdio 客户端连接器。

## 目录说明

| 目录 | 用途 | 判断规则 |
|---|---|---|
| `plans/` | 设计目标、模块拆分、实验协议 | 设计项不等于已实现 |
| `reports/` | 当前状态、实验结果、审计结论 | 以证据和限制为准 |
| `obsidian/` | 面试学习、实现实践、问题复盘 | 具体笔记顶部会注明定位 |
| `sources/` | 外部文章和研究资料 | 只作为研究输入 |
| `guides/` | 操作和开发指导 | 服从当前方案与状态报告 |

## Context/Memory 五份权威材料

- **目标方案**：`plans/2026-09-25-context-window-memory-optimization-plan.md`
- **当前状态**：`reports/2026-09-28-context-plan-status-audit.md`
- **上下文实现**：`obsidian/16-PromptContextPack与上下文压缩实践.md`
- **Memory 实现**：`obsidian/26-长期Memory数据模型与检索实践.md`、`obsidian/27-Memory审核与Context注入实践.md`
- **问题与进度**：`obsidian/18-问题台账与故障复盘.md`、`../progress.md`

## 状态口径

- **已完成**：有代码和定向测试或实机证据。
- **部分完成**：有可运行切片，但接口、边界或质量评测仍缺失。
- **未开始**：只有设计或实验计划，没有可用实现。
- **历史复盘**：记录曾经的问题和结论，不自动表示当前代码仍有同样故障。

不要用 `progress.md` 的阶段标题单独判断整个方案是否完成；跨模块完成度以状态审计为准。
