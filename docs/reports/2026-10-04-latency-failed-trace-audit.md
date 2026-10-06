# 延迟 benchmark 失败 Trace 审计与 answer_quality 标注

审计日期：2026-10-04

> 文档定位：处理 2026-09-29 实机延迟 benchmark（baseline/candidate 各 120 条）中 90 条
> `task_success=0` 记录的根因归因，并补齐方案要求的 answer_quality 标注，产出正式
> labelled 对比报告。与 [`2026-09-29-agent-latency-experiment-design.md`](./2026-09-29-agent-latency-experiment-design.md)、
> 方案文档第 11 节配套阅读。

数据源：

- `data/eval_reports/latency-baseline.json` / `latency-candidate.json`（2026-09-29 实机）
- Trace 事件：`data/assistant.db` 的 `traces` / `trace_events`
- 判据：`data/eval_scenarios/latency_tasks_v1.json`；成功规则复算自 `latency_benchmark._quality`

## 结论（先行）

90 条失败（baseline 46 + candidate 44）分解为三类根因，**其中 59 条是测量假象，不是模型能力问题**：

| 根因 | 条数 | 说明 |
|---|---|---|
| answer 管道假影 | 43 | 流式输出已含全部必需事实，但 `run()` 返回的 answer 被 budget 兜底前缀或 `_summarize` 空结果兜底文案覆盖 |
| 判据字面假阴性 | 16 | 答案语义正确，但判据 `answer_contains` 要求的字面词未出现（如要求 "最大"、答案写 "最长"；要求 "recompute"、答案写 "停止并重新计算"） |
| 真实内容缺口 | 31 | multi-file 任务中工具观察被上下文压缩隐去（13 条"内容被省略了"）或答案为空（16 条），模型读不到早前文件内容 |

标注后的正式对比（120 对，标注覆盖率 240/240）：

- answer_quality 均值：baseline 0.704 → **candidate 0.733**；task_success：0.617 → 0.633
- 性能护栏：**通过**（E2E P95 11.21s → 9.62s，TTFT P95 0.297s → 0.269s）
- 成本护栏：**不通过**（token 425,944 → 446,826，+4.9%）
- 质量护栏：仅 2/120 对回退，且两对都是上述测量假影（见下文）

原"candidate 未通过严格质量/成本护栏，不进入默认配置"的结论，其质量部分主要被测量
假象支配；是否采纳 `MAX_REPLANS=1` 应在修复管道与判据后重跑 benchmark 再判。

## 归因口径

- 工具调用以 `action_requested` 事件（`tool` 列）为准；`tool_call` 事件名在本版本 Trace 中不存在。
- 流式答案 = 该 trace 全部 `output_delta` 正文拼接；交付答案 = `traces.answer_preview`（即 runner 看到的 `outcome.answer`）。
- 五项检查按 `latency_benchmark._quality` 复算：answer_ok / tools_ok / count_ok / retry_ok。
- 兜底文案识别：`errors.MSG_TOKEN_BUDGET`（"已达上限"）与 `agent_loop._summarize` 空结果文案（"没能回答"）。

## answer 管道假影的机制

1. budget_guard 停止时（`agent_loop.py` FINISH 分支），最终 answer = `MSG_TOKEN_BUDGET` 前缀
   + `_summarize()` 结果（`agent_loop.py:3072-3077`）。
2. `_summarize()` 只从计划步骤的 `s.result` 汇总（`agent_loop.py:2382-2395`）；当 FINISH 时刻
   没有任何步骤同时满足 `status=done 且 result 非空`（replan 换步、步骤结果未落账、或步骤
   仍在 running），返回固定兜底文案。
3. 两条路径都**丢弃了已经流式发出的内容**：用户在 SSE 上看到过正确答案，但落库/返回给
   benchmark 的 answer 是"我没能回答这个问题"。9 条 `stopped_by=done` 的 retry 任务同样命中
   `_summarize` 空结果兜底，说明这不是 budget 独有问题。

影响面：retry 类 26/29 条失败、multi_tool_plan 12/30 条失败由此造成；retry 类别在 baseline
的 0/15 通过率主要由管道假影构成，不能作为模型能力结论。

## 判据字面假阴性

12 条 reflection 失败（两臂各 6，0/15 通过率同源）：答案内容全部正确且完整（指出并行耗时
应取最慢者并给出修正表述；指出重试应与原动作分开归因），仅因判据要求字面词
（"最大"、"operation_id"）未逐字出现而判负。另有 checkpoint_resume 3 条（"recompute" vs
"停止并重新计算"）与 retry 1 条（"recovered" 被意译）。对中文任务要求英文关键词原文
是判据设计问题，不是答案质量问题；本审计将这 16 条 answer_quality 标 1.0 并在
review_note 注明。

## 正式对比产物

- `data/eval_reports/latency-quality-annotations-20261004.json`：240/240 标注
  （1.0×166、0.5×13、0.0×61），同时回填自动检查值，`review_note` 逐条记录判定依据。
- `data/eval_reports/latency-baseline-labelled.json` / `latency-candidate-labelled.json`：
  经 `latency_benchmark.py --annotate-report` 合并，`quality_annotation_status=complete`。
- `data/eval_reports/latency-comparison-labelled.json`：performance PASS；quality FAIL
  （仅 2 对回退）；cost FAIL。
- 审查工作底稿：`data/eval_reports/latency-annotation-review.jsonl`（240 条答案/判据/自动
  检查/stop 原因）、`data/eval_reports/_failed_trace_attribution.json`（90 条归因）。

两对质量回退的复核：

| 场景 | 回退字段 | 复核结论 |
|---|---|---|
| `parallel_read_01::repeat-2` | task_success + answer_quality | candidate 撞 budget_guard，交付答案被兜底覆盖；流式内容两臂都完整。管道假影 |
| `checkpoint_resume_04::repeat-3` | task_success | baseline 原文引用 "recompute"，candidate 意译"停止并重新计算"。判据字面假阴性，answer_quality 两臂均 1.0 |

## 修复建议（按优先级）

1. **P0 · answer 管道**：FINISH/budget 停止时保留最后一次有效流式内容作为 answer（或在
   `outcome` 中区分 `delivered_answer` 与 fallback 及其原因码）；`_summarize` 空步骤结果时
   回落到流式内容而非固定文案。这是 retry/multi_tool 类别恢复判别力的前提，也消除
   "用户看过流式答案、历史里却是没答"的不一致。
2. **P0 · 判据**：`answer_contains` 支持同义词表或要点级匹配；中文任务不要求英文关键词原文。
3. **P1 · 观察压缩**：multi-file 计划/并行任务中早前工具观察被压缩隐去时，应保留可再读取的
   线索（文件名 + 关键行）或允许模型重读；否则该类别无法区分"模型不行"和"上下文不给看"。
4. **重跑**：修复 1/2 后重跑 benchmark（两 arm 各 ≥3 repeats，补齐新的 answer_quality
   标注），连同 +4.9% token 的成本回退一起评估 `MAX_REPLANS=1` 是否进默认配置。

## 类别 × 根因明细

| 类别 | baseline 通过/15 | candidate 通过/15 | 失败根因（两臂合计） |
|---|---|---|---|
| direct / single_tool_react / context_compression | 15 | 15 | — |
| checkpoint_resume | 13 | 14 | 意译 3 |
| reflection | 9 | 9 | 意译 12 |
| parallel_read | 7 | 6 | 管道 5 + 真实 11 + budget 且内容不完整 1 |
| multi_tool_plan | 0 | 0 | 管道 12 + 真实 18 |
| retry | 0 | 2 | 管道 26 + 意译 1 + 真实 2 |

stop 原因分布：baseline budget_guard 17 / loop_replan 10 / done 19；candidate
budget_guard 19 / loop_replan 6 / done 19。candidate 的 loop_replan 停止更少、retry 通过
2/15（baseline 0/15），与其 `MAX_REPLANS=1` 的设计意图一致。

## 标注方法与限制

- 标注由 AI 按判据 + 流式/交付答案证据逐条判定，`review_note` 记录依据，属**AI 预标注**，
  尚未经人工抽检；0.5 档仅 13 条，阈值敏感场景建议人工复核后再用于对外口径。
- `retry_ok` 的 error_count 按 `observation_received` 预览词表近似复算，与 runner 内部
  tool_trace 口径可能有偏差（本轮 90 条未发现矛盾案例）。
- queue_wait 样本为 0（直接调用无并发排队），本审计不构成对排队观测的验证；并发队列
  实验仍待单独设计。
- 标注判定的对象是**最终交付的 answer**（与 `task_success` 同口径）；流式内容正确但交付
  被覆盖的场景按 0.0 标注并注明根因，不因流式正确而放宽。

## 2026-10-04 v2 复跑：修复后重测与 `MAX_REPLANS=1` 终判

按本报告修复建议执行 P0 修复后，同 fixture 两臂各重跑 120 条（repeats=3，
`owner=latency-v2-*`，fixture hash `11b9822…`）：

**修复内容（Phase 96）：**

1. answer 管道：`_summarize` 把 `blocked`（有产出但验收未逐字满足）步骤的结果纳入汇总
   素材；info_lines 为空时回落到最后一轮 EXECUTE 产出（`fallback_text`）→
   `state.last_result` → 才是固定文案。真实账本证实旧版把正确答案换成兜底文案的机制：
   步骤普遍以 `blocked` 落账（含完整 summary），而旧汇总只认 `done`/`failed`。
2. 判据：`_answer_ok` 支持"任一同义词"列表（字符串=必须包含，列表=任一命中）；
   fixture 四处关键词（最大/operation_id/recompute/recovered）改为同义词组。
3. 顺带修复 `_run_task` 在 workroot 重构后的回归：`set_work_root` 现在要求
   `<访问根>/<子路径>` 形式，旧写法会让每次任务 `runner_error`（测试锁定）。

**v2 结果（标注文件 `latency-quality-annotations-v2.json`，正式对比
`latency-v2-comparison-labelled.json`）：**

| 指标 | baseline v2 | candidate v2（MAX_REPLANS=1） |
|---|---|---|
| task_success | 0.892 | 0.858 |
| answer_quality 均值 | 0.958 | 0.942 |
| E2E P95 | 7.72s | 7.63s |
| TTFT P95 | 0.230s | 0.215s |
| tokens（成本代理） | 573,564 | 583,018（+1.65%） |

- 性能护栏：**通过**。成本护栏：**不通过**。质量护栏：**不通过**（7/120 对回退：
  5 对是"观察压缩隐去/0.0 KB 误读"在两臂间随机命中，2 对是 baseline 恰好原文引用
  而 candidate 意译——均为随机形态，非系统性回退）。
- **终判：`MAX_REPLANS=1` 不进入默认配置。** v1 标注后看似的质量优势（0.733 vs 0.704）
  确系测量假影；干净测量下 candidate 质量略差、成本更高，性能优势仅 P95 -0.09s。
  原 v1 结论"不进默认配置"碰巧正确，但依据当时不成立；本次才有干净依据。

**修复本身的效果（baseline v1 → v2，同配置）：**

- task_success 失败 46 → 11 条（reflection 6→0、checkpoint 2→0、multi_tool 15→4、
  retry 15→3、parallel 8→4）；audit 预言的 59 条假影全部消失。
- loop_replan 停止 10 → 0：判据修好后模型不再因"自己认为失败"而反复重规划。
- **注意：v1/v2 的绝对 token 不可比**（v2 基线 562,982 vs v1 425,944，+32%）：旧版
  汇总走兜底文案路径时**不发起汇总模型调用**，修复后每次运行都真实执行汇总；
  只有同轮次内的 baseline vs candidate 对比才有效。

**v2 残余失败（11+17 条）的新形态与后续项：**

1. 工具观察被上下文压缩隐去（"内容被省略了"，部分正确诚实索回）——仍是 P1 项。
2. **新发现：列表容量显示 bug**——24 字节被格式化成 "0.0 KB"，模型据此断言"文件是
   空的"得出错误结论（baseline 1 条 + candidate 3 条）。待修：小文件容量用字节展示。
3. 汇总阶段意译再次洗掉字面词（retry 类 6+6 条，语义全对）——fixture 同义词组需
   扩充（如 恢复成功/路径健康/恢复状态正常；retry budget）。本轮不再改 fixture
   （改判据需整轮重跑保持 hash 一致），列为下轮评测前置项。
4. 基础设施假影 1 例：`multi_tool_plan_02::repeat-2` 首轮采到 `lease_lost`，缺 TTFT
   使性能护栏自动失败；已按同 fixture/owner 重采 3 行替换（重采行全部通过，坐实
   中断假影），替换记录在 `_v2-baseline-mtp02-repair.json`。

**证据文件：** `latency-v2-baseline.json` / `latency-v2-candidate.json`（+jsonl）、
`latency-v2-*-labelled.json`、`latency-v2-comparison-labelled.json`、
`latency-quality-annotations-v2.json`（243 条，含 3 条孤儿条目与 3 条重采标注）、
`latency-v2-review.jsonl` 与 `_v2_failed_review.json`（审查底稿）。

## 2026-10-04 v3 追记：观察压缩修复后多文件类目清零

审计 v2 节列出的残余失败第 1 项（观察压缩隐去内容）已修复：根因不是 token 预算，
而是 `prepare_messages` 对最后一条之外的工具结果无条件打裸标记（24 字节的 fixture
文件也照压）。修复为三道闸 + 结构化存根（Phase 99）后，multi_tool_plan 与
parallel_read 两个类目 10 场景 ×3 复跑 **30/30 全过**（v2 同口径 22/30）。
残余失败里剩下的 retry 意译（判据字面）与 0.0 KB 显示两项见 Phase 96/97 台账。
