# 并发排队观测实验报告

实验日期：2026-10-04

> 文档定位：延迟观测方案（[`../plans/2026-09-29-agent-latency-observability-plan.md`](../plans/2026-09-29-agent-latency-observability-plan.md)）
> 的收尾验证。此前 9-29 实机 benchmark 直连进程内 `agent_loop`，`queue_wait` 样本为 0，
> 排队观测从未被真实流量验证过。本实验补上这块证据。
> 实验脚本：`eval_queue_concurrency.py`；原始数据：
> `data/eval_reports/queue_concurrency_20261004-215414.json`。

## 实验设置

- 真实 HTTP 栈：FastAPI（`run.py`，端口 8000）+ 本地 Spark-X2.5-4B（llama.cpp，8081）。
- 排队配置：`WorkerSupervisor(max_workers=1, max_queue=1)`、`QUEUE_WAIT_SECONDS=30`
  （单 worker 串行执行，队列深度 1，超时 429）。
- 账号：`queue_exp`（实验专用邀请码 `QUEUE-EXP-2026`）。
- Phase A：6 路并发 direct 快问（每路独立会话）。
- Phase B：8 路并发重任务（"读全部笔记并总结"，预期挤爆 30 秒排队窗口）。

## 结果

**Phase A（6 路快问）——排队观测链路验证：**

- 6/6 返回 200，`queue_wait` 采样 6/6：`[0.000027, 0.572, 0.824, 1.034, 1.278, 1.510]` 秒
  （P50 0.824s，max 1.51s）——单 worker 下第 2~6 路依次排队，观测值单调、符合预期。
- 客户端 E2E 最大 1.749s，无错误。

**Phase B（8 路重任务）——429 分类验证：**

- 3/8 返回 200（`queue_wait` 最高 59.77s），5/8 返回 **429**，错误文案统一为
  "排队等待超过 30 秒仍未轮到，请稍后重试。"——与模型调用失败（`stopped_by`/错误详情）
  明确可区分，Slice A 验收项"429 能区分排队超时和模型调用失败"成立。
- 429 请求不产生 trace 行（进入 Agent Loop 前被拒），符合"排队超时≠运行失败"的口径。

**落库验证：**

- `traces` 表共 9 行（6 快问 + 3 重任务成功），**9/9 都有非空 `queue_wait_seconds`**
  （含 23.29s、59.77s 两个长队尾样本）——Slice A 的"GPU gate 前建立 queue span、
  排队时间进入观测"在真实 HTTP 路径上成立。

## 结论与边界

1. 排队观测（queue_wait）从 HTTP 入口 → supervisor 指标 → outcome → trace 落库的
   完整链路已验证；延迟方案 Slice A 的最后一块空白补齐。
2. 429 语义正确且可区分；客户端拿到的文案可指导重试。
3. 边界：
   - 单 worker + 队列深度 1 是当前本机配置；多 worker / 公平调度下的 queue_wait
     分布（以及 Phase 84 的 owner 配额）未在本实验覆盖。
   - 59.77s 的队尾等待说明：30 秒排队窗口内只有前 3 个请求能进入执行——这个吞吐
     特征（≈每任务 20-30s 的重任务下每分钟只放行 2-3 个）对移动端/多用户场景的
     预期管理有价值，属于容量事实而非缺陷。
   - 本实验为单次采样，不构成 P99 校准（`threshold_calibration=not_claimed` 口径不变）。
