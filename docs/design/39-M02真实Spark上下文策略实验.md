---
title: M02 真实 Spark 上下文策略实验
date: 2026-09-28
tags:
  - context-engineering
  - token-budget
  - evaluation
  - interview
---

# M02 真实 Spark 上下文策略实验

## 先记结论

这次实验验证了压缩策略的工程行为，没有验证完整 Context/Memory 系统的泛化质量。4 个条件各 4 道简单事实题，全部命中；tokenizer 仍是 heuristic。

## 实验怎么做

- 固定 52 条历史消息，混入重复工程记录；
- 固定 4 个事实问题：项目代号、压缩原则、笔记目录、负责人；
- 比较 `legacy`、`3k`、`4k`、`6k`；
- 记录答案命中、Context token、模型 token、压缩动作和校验结果；
- 本地 Spark 服务窗口报告为 8192。

## 结果

| 条件 | 命中 | 平均 Context | 平均模型 token | 动作 |
|---|---:|---:|---:|---|
| 3k | 4/4 | 2744.0 | 1905.0 | 截断最新长历史 |
| 4k | 4/4 | 3680.0 | 2318.5 | 截断最新长历史 |
| 6k | 4/4 | 4532.2 | 2680.5 | 删除更早历史 |
| legacy | 4/4 | 4532.2 | 2680.5 | 删除更早历史 |

## 我从问题里学到什么

### 问题 1：小样本全对能不能说明策略已经可靠？

不能。样本少、事实线索重复，而且没有工具失败和复杂计划。正确说法是“通过开发集压缩回归”，不能说“上下文策略已完成”。

### 问题 2：为什么要记录压缩动作？

只看答案无法知道模型到底看到了什么。`history:truncate_latest` 和 `history:drop_oldest` 能解释策略选择，也能在错误复盘时定位上下文变化。

### 问题 3：为什么不能把 heuristic 当成真实 token？

启发式估算只适合做保守裁剪和统一接口。真实模型 tokenizer 可能对中文、代码、JSON 有不同切分，必须用 Provider usage 校准误差。

## 面试怎么讲

“我用本地 Spark 做了 3k/4k/6k 压力对照。固定开发集里四档都保住了事实答案，低预算触发最新历史截断，高预算删除旧历史，ContextValidator 全部通过。我同时记录了压缩动作和 tokenizer 后端，并明确这只是开发集回归，后续还要做独立留出集、复杂工具链和真实 tokenizer 校准。”

## 证据

- 实验原始结果：`data/eval_reports/context_policy_real_spark.jsonl`
- 正式报告：`docs/reports/2026-09-28-context-policy-real-spark-evaluation.md`
- 运行器：`eval_context_policy.py`
- 方案状态：`docs/reports/2026-09-28-context-plan-status-audit.md`
