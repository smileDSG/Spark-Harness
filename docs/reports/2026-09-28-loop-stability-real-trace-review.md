# Loop Stability：真实 Trace 复核报告

**日期：** 2026-09-28  
**状态：** 真实 Trace 摘要入口完成；人工复核和生产阈值校准未完成

## 1. 目的

把生产运行中的循环稳定性证据抽出来，检查系统遇到重复、无进展或需要重规划时，是否真的记录了相应分类和决策。该报告只做观测和人工复核准备，不自动修改 MAX_SAME_CALL 或 max_no_progress。

## 2. 输入与输出

- 输入：tracer.get_trace() 返回的真实运行记录；
- 入口：eval_loop_stability.py --real；
- 输出：data/eval_reports/loop_stability_real_trace_review_v1.jsonl；
- 保留：Trace ID、问题预览、停止原因、动作/工具摘要、分类、决策、streak；
- 不保留：完整回答、工具参数、工具正文和上下文正文。

Trace 事件中的 streak 已从截断的 detail JSON 中独立出来，写入 trace_events.streak；旧数据库启动时会自动补列。

## 3. 本次真实库结果

本次读取最近 5 条 Trace：

| 指标 | 结果 |
|---|---:|
| 样本数 | 5 |
| 有循环稳定性分类事件 | 0 |
| 缺少分类事件、需要人工复核 | 5 |
| 已人工复核 | 0 |
| 阈值校准 | not_claimed |

这表示当前库中的这些运行大多发生在 progress_evaluated/loop_decision 事件接入前，不能解释为“运行没有循环问题”。它只证明历史样本的观测覆盖不足。

## 4. 人工标注口径

每条 JSONL 样本保留以下标注槽位：

- expected_outcome：人工认为应该继续、重试、换路、重规划、暂停或完成；
- false_positive：系统错误地判定循环或过早停止；
- false_negative：系统放过了本应停止的路径；
- review_status：unreviewed、queued 或 reviewed；
- review_note：简短原因。

旧 Trace 没有分类时标为 signal_status=missing_signal，不能自动补成 no_progress。

## 5. 验证

- 固定轨迹：5/5 命中预期分类；
- 真实 Trace 摘要测试：覆盖有信号、缺信号、streak 和标注字段；
- Trace/评测与持久化相关定向回归：45 passed；
- AST 检查和 git diff --check：通过。

## 6. 下一步

先收集当前事件格式产生的新 Trace，再按业务场景人工标注误杀/漏放；只有样本覆盖和标注质量足够后，才讨论阈值选择。固定样本和未标注的历史 Trace 都不能作为生产阈值依据。
