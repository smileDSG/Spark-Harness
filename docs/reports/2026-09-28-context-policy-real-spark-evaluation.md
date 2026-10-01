# ContextPolicy 真实 Spark 压力实验报告

**日期：** 2026-09-28  
**状态：** 已完成开发集实验；不作为泛化质量证明  
**实验文件：** `data/eval_reports/context_policy_real_spark.jsonl`  
**运行器：** `eval_context_policy.py`

## 1. 实验目的

验证 M02 第一切片在本地 Spark 模型上的三个工程性质：

1. 压缩后上下文是否仍能保留预设事实；
2. 3k、4k、6k 三档策略是否按预期触发不同压缩动作；
3. ContextValidator、summary section 和 tokenizer 观测是否随请求落入结果。

本实验不评估长期 Memory、RAG、工具链恢复或复杂 Plan/ReAct 质量。

## 2. 实验设计

### 2.1 固定条件

- 模型：本地 `spark-x2.5-4b`；服务上下文窗口报告为 8192。
- 历史：包含 52 条已落盘消息，混入重复工程记录，模拟移动窗口压力。
- 问题：4 个预先固定的项目事实，包括项目代号、压缩原则、笔记目录和负责人。
- 变量：`legacy`、`3k`、`4k`、`6k` 四个上下文策略。
- 每个条件：4 次请求，共 16 次请求。
- 记录：答案、`hit`、Context 总 token、模型实际 token、压缩动作、校验结果和 tokenizer 后端。

### 2.2 通过标准

- 每个条件的 4 个事实问题均命中，作为开发集最低通过线；
- `context_validation` 必须为真；
- 3k/4k 应优先出现 `history:truncate_latest`；6k 应优先出现 `history:drop_oldest`；
- 不能把 heuristic tokenizer 标成精确 tokenizer。

## 3. 结果

| 条件 | 样本数 | 命中 | 平均 Context token | 平均模型 token | 主要压缩动作 |
|---|---:|---:|---:|---:|---|
| 3k | 4 | 4/4 | 2744.0 | 1905.0 | `history:truncate_latest` |
| 4k | 4 | 4/4 | 3680.0 | 2318.5 | `history:truncate_latest` |
| 6k | 4 | 4/4 | 4532.2 | 2680.5 | `history:drop_oldest` |
| legacy | 4 | 4/4 | 4532.2 | 2680.5 | `history:drop_oldest` |

16 次请求的 `context_validation` 均为真。所有请求的 tokenizer 记录为：

```text
backend=heuristic
exact=false
model=spark-x2.5-4b
```

## 4. 结论

### 已验证

- 当前 3k、4k、6k 策略没有破坏这组简单事实召回任务；
- 较小窗口会截断最新长历史，较大窗口会删除更早历史，动作与策略设计一致；
- 最终 ContextPack 通过统一校验，且结果中能看到压缩动作和 tokenizer 边界；
- 旧 `legacy` 与 6k 在这组输入上行为一致，说明默认配置没有无依据改变原有行为。

### 未验证

- 样本只有 4 个事实问题，不能说明复杂任务成功率；
- 历史包含可重复的事实线索，不能代表真实用户分布；
- 没有工具失败、长代码、Plan/ReAct 多步、恢复重放和错误修复场景；
- tokenizer 仍是 heuristic，尚无真实 tokenizer 误差 P50/P95；
- 只有单次 Spark 运行，没有独立测试集或人工/双评审。

## 4.1 Provider usage 补充验证

连接器现在同时返回 `prompt_tokens`、`completion_tokens` 和 `total_tokens`。真实 Spark smoke 返回过 `22/47/69`，说明服务端 usage 可用于后续校准；当前实验文件仍只保存总模型 token，因此尚未据此计算误差 P50/P95。

## 5. 面试表达

“我先用本地 Spark 做小型开发集压力实验，固定 4 个事实问题，比较 legacy、3k、4k、6k 四档策略。16 次请求全部保留了事实答案，3k/4k 触发最新历史截断，6k 触发旧历史删除，校验器全部通过。但我把它限定为压缩行为和回归验证，不把 4 个简单问题当成泛化质量，也明确记录 tokenizer 仍是 heuristic。下一步要用复杂工具链和独立样本做 A/B。”

## 6. 后续实验

1. 在不调参的前提下扩大 3k/4k/6k 样本，加入长代码、失败工具结果和多步计划。
2. 接入 Spark 对应 tokenizer，比较估算 token 与 Provider usage 的 P50/P95 误差。
3. 固定一组未参与策略调整的留出集，报告答案正确率、上下文超限率、压缩动作分布和平均模型 token。
4. 增加进程并发摘要 CAS、父子预算聚合和 checkpoint replay 故障注入。
