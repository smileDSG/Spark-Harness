---
title: M02 复杂 ContextPolicy 评测
date: 2026-09-28
tags:
  - context-engineering
  - evaluation
  - interview
---

# M02 复杂 ContextPolicy 评测

## 这次测什么

固定五类场景：长代码/JSON、工具失败重试、Plan/Replan、Checkpoint 暂停恢复、跨轮摘要。每个场景比较旧完整上下文、字符裁剪、PromptContextPack、3k/4k/6k 六种策略。

合成集共 30 条，真实 Spark 另外跑 8 条。合成集只判断关键证据是否保留，不能当人工语义评分。

## 结果

| 策略 | 超限率 | 证据保留 | 说明 |
| --- | ---: | ---: | --- |
| 旧完整上下文 | 100% | 100% | 信息在，但不可发给模型 |
| 字符裁剪 | 0% | 40% | 控住长度，但丢失败和状态证据 |
| PromptContextPack | 0% | 100% | 固定段、摘要和工具结果按优先级裁剪 |
| 3k/4k/6k | 0% | 100% | 都通过 ContextValidator |

真实 Spark 的长代码/JSON 4/4 命中。跨轮摘要 4 次都找到了 SQLite-CAS，但没有完整输出版本号，严格命中 0/4。这是模型输出完整性问题，不是上下文缺失。

## 面试回答

**问：为什么不只做字符裁剪？**  
字符长度和 token 不是同一个量，而且从最旧内容删除无法区分失败证据、路径、状态和普通成功正文。ContextPack 把 system、goal、summary、tool result、history 分段记账，按重要性裁剪，并用最终消息序列重新估算。

**问：这次是否证明 3k 一定优于 6k？**  
没有。它只证明在固定开发场景中 3k 也能保留关键证据并通过硬上限。真实模型质量样本太小，不能据此修改默认档位。

**问：上下文里有证据，为什么答案还可能不完整？**  
上下文保留是输入侧指标，模型是否读取并完整输出是生成侧指标。两者要分开测，不能用 ContextValidator 通过替代答案质量评估。

## 本轮问题记录

- 历史逐条 token 相加会忽略消息序列开销，导致最终超限；改为候选完整序列估算；
- 已有摘要 dict 在未生成新摘要时被当成对象调用，修为对象/dict 双兼容；
- 验证：复杂合成评测通过，PromptContext 26/26，摘要 18/18，Spark 8/8 正常完成。

## 证据

- 运行器：`eval_context_policy_complex.py`
- 场景：`data/eval_scenarios/context_policy_complex_v1.json`
- 合成结果：`data/eval_reports/context_policy_complex_synthetic.jsonl`
- Spark 结果：`data/eval_reports/context_policy_complex_spark.jsonl`
- 完整报告：`docs/reports/2026-09-28-context-policy-complex-evaluation.md`
