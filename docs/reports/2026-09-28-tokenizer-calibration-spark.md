# Spark Tokenizer 估算校准报告

**日期：** 2026-09-28  
**状态：** 结构化消息扩展校准完成；不能替代正式 tokenizer 接入  
**原始结果：** `data/eval_reports/tokenizer_calibration_spark.json`  
**运行器：** `eval_tokenizer_calibration.py`

## 1. 目的

比较本地 `estimate_tokens(messages)` 与 Spark provider 返回的 `prompt_tokens`，确认当前 heuristic 的误差方向，为后续安全余量和精确 tokenizer 接入提供数据。

本实验不自动修改 ContextPolicy，也不把 provider usage 当作模型 tokenizer 的长期实现。

## 2. 样本

固定 9 类 Prompt：原有 6 类纯文本，加上真实 ContextPack 分段、assistant/tool 工具链、Plan 步骤消息。每次请求记录本地估算、`prompt_tokens`、`completion_tokens` 和 `total_tokens`。

## 3. 结果

| 样本 | 本地估算 | Spark prompt | 绝对误差 |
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

汇总：

```text
samples=9
missing_usage=0
error_p50=6
error_p95=807
error_mean=194.0
```

分类统计：纯文本 6 条 P50=4、P95=807、平均 137.5；ContextPack 1 条误差 657；工具链 1 条误差 237；Plan 1 条误差 27。

## 4. 解释

- 短样本、JSON 和代码的误差较小，说明估算入口和 provider usage 能对齐到同一类测量；
- 长中文误差很大，当前启发式把非 ASCII 字符按接近一个 token 估算，明显偏保守；
- 结构化 ContextPack 和工具链误差也明显，说明消息字段、工具协议和服务端序列化不能简单按普通文本估算；
- 保守高估会提前触发压缩，通常比低估导致真实超窗更安全，但会牺牲可用上下文；
- 9 个样本仍不足以估计生产分布，不能直接把 P95=807 或结构化样本误差作为全局安全余量。

## 5. 决策

当前保留 heuristic 默认，不自动修改 3k/4k/6k 阈值。后续应：

1. 按中文、英文、代码、JSON、工具 schema、RAG 证据分别扩大样本，并重复 ContextPack/工具链样本；
2. 采集多轮和真实工具链 Prompt，分别统计误差；
3. 评估“保守高估导致的上下文损失”和“低估导致的超窗”两类风险；
4. 能部署模型对应 tokenizer 时，才将 `TokenizerAdapter` 切到 `exact=true`。

## 6. 面试表达

“我没有直接声称 token 估算准确，而是让连接器透出 provider 的 prompt/completion/total usage，再用纯文本、真实 ContextPack、工具链和计划消息做校准。9 条样本总体 P50 误差 6，长中文 P95 达 807，ContextPack 误差 657，说明启发式对结构化消息明显保守。于是我保留统一可替换接口，不急着改线上阈值，下一步用更大真实工具链样本和模型 tokenizer 再决定安全余量。”
