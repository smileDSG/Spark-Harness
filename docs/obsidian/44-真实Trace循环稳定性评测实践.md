---
title: 真实 Trace 循环稳定性评测实践
date: 2026-09-28
tags:
  - loop-stability
  - trace
  - evaluation
  - harness
---

# 真实 Trace 循环稳定性评测实践

## 先记住结论

固定轨迹只能证明分类器对五类已知场景的行为。要知道真实系统是否误杀了合法重试、放过了无进展循环，必须读取真实 Trace，并由人标注“本来应该怎么做”。

## 当前入口

    tracer.get_trace()
      -> eval_loop_stability.evaluate_trace()
      -> actions / signal_events / classifications / decisions / streaks
      -> 人工标注 false_positive / false_negative

报告入口是：

    python eval_loop_stability.py --real --limit 50 --write-real

报告只保存摘要，不保存完整回答、工具参数或工具正文。trace_events.streak 是结构化字段，不能依赖截断的 detail JSON。

## 为什么旧 Trace 要单独标记

如果一条旧 Trace 有工具调用，但没有 progress_evaluated 或 loop_decision，只能说明观测字段缺失，不能推断它是 no_progress。因此报告用：

- observed：已有循环稳定性事件；
- missing_signal：有动作但没有分类/决策事件；
- no_action：没有动作事件。

这避免把“没有记录”误报成“系统判断为无进展”。

## 标注字段

| 字段 | 用途 |
|---|---|
| expected_outcome | 人工判断应继续、重试、换路、重规划、暂停或完成 |
| false_positive | 系统错误地停止或判循环 |
| false_negative | 系统没有停止本应停止的路径 |
| review_status | unreviewed / queued / reviewed |
| review_note | 复核理由 |

没有人工标注就不能讨论误杀率、漏放率，更不能自动调生产阈值。

## 本次真实库发现

最近 5 条 Trace 中 signal_observed=0、needs_review=5。这些运行大多早于标准循环事件接入，所以只能作为“观测覆盖缺口”的证据。

## 面试表达

“我把固定回放和真实 Trace 分开。固定回放验证已知轨迹的确定性分类；真实 Trace 只抽取动作、分类、决策、streak 和停止原因，再由人工标注误杀/漏放。没有分类事件的旧 Trace 标成缺信号，不能冒充 no-progress。这样评测报告不会把日志缺失误判成系统能力，也不会拿小样本自动改生产阈值。”

## 证据

- 实现：eval_loop_stability.py、tracer.py
- 测试：test_eval_loop_stability.py、test_run_events.py
- 报告：docs/reports/2026-09-28-loop-stability-real-trace-review.md
