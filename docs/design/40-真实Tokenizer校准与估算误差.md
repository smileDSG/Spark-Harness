---
title: 真实 Tokenizer 校准与估算误差
date: 2026-09-28
tags:
  - context-engineering
  - tokenizer
  - evaluation
  - interview
---

# 真实 Tokenizer 校准与估算误差

## 结论

Spark provider 已返回 `prompt_tokens`，但当前 `TokenizerAdapter` 仍是 heuristic。9 个样本总体误差 P50=6、P95=807；真实 ContextPack 误差 657、工具链误差 237，不能直接把启发式当精确 tokenizer。

## 这次怎么测

- 样本：短中文、英文、JSON、Python 代码、长中文、长代码、ContextPack、assistant/tool 工具链、Plan 步骤；
- 每条 Prompt 都带同一 system 指令和“只回答 OK”的用户消息；
- 对比本地 `estimate_tokens(messages)` 与 provider `prompt_tokens`；
- 同时记录 completion 和 total，确认 usage 没有缺失。

## 结果表

| 样本 | 估算 | Spark prompt | 误差 |
|---|---:|---:|---:|
| short_zh | 38 | 34 | 4 |
| english | 40 | 34 | 6 |
| json | 45 | 43 | 2 |
| code | 46 | 44 | 2 |
| long_zh | 2122 | 1315 | 807 |
| long_code | 1840 | 1836 | 4 |
| context_pack | 1694 | 1037 | 657 |
| tool_chain | 634 | 397 | 237 |
| plan_steps | 136 | 109 | 27 |

## 分类结果

- 纯文本 6 条：P50=4、P95=807、平均 137.5；
- ContextPack：误差 657；
- 工具链：误差 237；
- Plan 步骤：误差 27。

结构化消息误差偏大，说明 provider 对消息字段和工具协议的序列化不能直接套普通文本启发式。

## 面试问题

### 为什么不马上把安全余量改成 807？

因为只有 6 条样本，而且长中文是特定构造；把单个异常值当成全局余量会过度压缩正常上下文。应该先按内容类型和真实工具链扩大样本，再分别看高估成本和低估超窗风险。

### 高估和低估哪个更危险？

低估可能让最终请求超过模型窗口，导致请求失败或末尾内容被截断；高估会提前删除可用历史。工程上先保守高估，但要用真实 usage 校准，避免长期浪费上下文容量。

## 证据

- 原始结果：`data/eval_reports/tokenizer_calibration_spark.json`
- 报告：`docs/reports/2026-09-28-tokenizer-calibration-spark.md`
- 运行器：`eval_tokenizer_calibration.py`
- 连接器测试：`test_model_client_usage.py`
