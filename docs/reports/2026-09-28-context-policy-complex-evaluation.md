# M02 复杂 ContextPolicy 评测报告

**日期：** 2026-09-28  
**状态：** 复杂上下文控制评测完成；真实 Spark 只作为小样本诊断，不据此调生产阈值  
**运行器：** `eval_context_policy_complex.py`  
**合成原始结果：** `data/eval_reports/context_policy_complex_synthetic.jsonl`  
**Spark 原始结果：** `data/eval_reports/context_policy_complex_spark.jsonl`

## 1. 目的

上一轮 4 个事实题只能证明“长历史能找到事实”，不能覆盖上下文工程容易出问题的路径。本轮固定五类可控场景：长代码和 JSON、工具失败后重试、Plan 多步和 Replan、Checkpoint 恢复与暂停、跨轮稳定摘要召回。

实验只比较上下文构造和证据保留，不把合成字符串命中当成人工语义评分。

## 2. 对照组和指标

| 策略 | 含义 |
| --- | --- |
| `legacy` | 旧实现基线：完整历史和工具正文，不做统一预算 |
| `char_trim` | 旧字符裁剪：历史 1600 字符、工具正文 2000 字符 |
| `prompt_pack` | 当前 PromptContextPack，6000 token 兼容档 |
| `3k` / `4k` / `6k` | ContextPolicy 安全档位，含输出预留和安全余量 |

指标是 `task_accuracy`（合成证据 oracle）、`evidence_retention`、`control_evidence_retention`、`overflow_rate` 和平均估算 token。它们衡量输入侧行为，不等于模型推理质量。

## 3. 合成结果

5 个场景 × 6 个策略，共 30 条记录：

| 策略 | 证据任务准确率 | 证据保留率 | 控制证据保留 | 超限率 | 平均 token |
| --- | ---: | ---: | ---: | ---: | ---: |
| `legacy` | 100% | 100% | 40% | 100% | 69,486.2 |
| `char_trim` | 40% | 40% | 40% | 0% | 777.4 |
| `prompt_pack` | 100% | 100% | 100% | 0% | 6,000.0 |
| `3k` | 100% | 100% | 100% | 0% | 2,744.0 |
| `4k` | 100% | 100% | 100% | 0% | 3,680.0 |
| `6k` | 100% | 100% | 100% | 0% | 5,520.0 |

完整旧上下文保留了信息，但不能直接发送；单纯字符裁剪虽然不超限，却丢掉了大部分关键证据。当前分段策略把失败结果、状态字段、摘要和当前目标放进固定优先级，五个档位都在硬上限内并保留了全部合成证据。

## 4. 真实 Spark 小样本

只跑两个最适合检验上下文召回的场景，每个场景使用 `legacy`、`3k`、`4k`、`6k`，共 8 次请求。这里的 `legacy` 是当前兼容档 PromptContextBuilder，不是上表的无限旧基线；字符裁剪基线只在离线合成实验中运行。

| 档位 | 长代码/JSON | 跨轮摘要 | ContextValidator |
| --- | ---: | ---: | ---: |
| `legacy` | 1/1 | 0/1 | 2/2 通过 |
| `3k` | 1/1 | 0/1 | 2/2 通过 |
| `4k` | 1/1 | 0/1 | 2/2 通过 |
| `6k` | 1/1 | 0/1 | 2/2 通过 |

长代码/JSON 的 4 次回答都包含 `timeout_seconds=45` 和 `fallback=true`。跨轮摘要的 4 次回答都答出 `SQLite-CAS`，但都省略了要求的 `summary_version=3`，因此按严格标准计为 0/4。这个结果说明“证据进入上下文”不等于“模型会完整输出所有字段”。

所有 Spark 请求正常结束，未出现模型错误或 ContextValidator 无效；当前 tokenizer 仍是 `heuristic/exact=false`。

## 5. 评测中发现并修复的问题

### ISSUE-064：历史裁剪的最终序列可能越过硬上限

- **现象：** 合成评测中各 ContextPolicy 档位比硬上限多出几十 token，`ContextValidator` 判定无效；
- **根因：** 历史选择按每条消息 token 相加，忽略完整消息序列 JSON 序列化的字段和分隔符开销；
- **解决：** `prompt_context.py` 每次把候选历史和已选历史组成完整序列后重新估算；最新单条超限时按完整消息二分截断；
- **验证：** 合成 30 条记录的 `prompt_pack/3k/4k/6k` 超限率为 0%；`test_prompt_context.py` 26/26，新复杂评测通过。

### ISSUE-065：持久化摘要 dict 在未触发新摘要时导致请求崩溃

- **现象：** 真实 Spark 复核传入已有摘要 dict 时，`agent_loop` 报 `AttributeError: 'dict' object has no attribute 'to_dict'`；
- **根因：** 摘要构造器返回 `None` 后，代码回填了旧 dict，却无条件按对象调用 `.to_dict()`；
- **解决：** Prompt Builder 注入前统一兼容摘要对象和持久化 dict；
- **验证：** 修复后 8 次 Spark 请求全部完成，`ContextValidator` 8/8 通过；滚动摘要回归 18/18。

## 6. 结论边界和下一步

合成 `task_accuracy` 只是证据保留 oracle，不代表模型推理正确率；Spark 只有两个场景，不能比较 3k/4k/6k 的复杂任务泛化。没有因为小样本结果修改默认窗口、安全余量或 tokenizer。下一步扩大 provider usage 校准样本，覆盖真实 ContextPack、工具链和计划步骤，再进入 M03 Task Ledger。
