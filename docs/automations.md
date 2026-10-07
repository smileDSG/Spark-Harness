# 自动化流程（Scheduled Automations）使用文档

> spark-assistant · Phase 103 · 对照 Codex / Claude Code / WorkBuddy / ZCode 的
> "定时任务"底线能力（调研见 `sources/2026-10-06-harness-features-survey.md`）
> 状态：已实现并烟测通过（2026-10-06）

## 1. 这是什么

**定时任务 = 一条提示词 + 一个调度。** 到点后用你的账号、你的工作根、同一套预算门
执行一次 agent_loop——不为自动化开任何特权。调度线程随 API 启动（每 20s 轮询），
单 worker 串行执行，与全局 GPU 单门一致。

## 2. 调度语法（刻意只支持两种）

| 写法 | 含义 | 示例 |
|---|---|---|
| `every:<分钟>` | 固定间隔 | `every:60`（每小时）、`every:10080`（每周） |
| `daily:HH:MM` | 每天本地时间 | `daily:09:00` |

不支持的写法（如 cron 5 域）会明确报错，不猜自然语言。

## 3. 界面与接口

- 入口：侧栏「⏰ 自动化」（桌面）/ `#/automations`（移动端）。
- 操作：创建、启停、立即跑一次、运行历史、删除。
- API：`GET/POST /automations`、`PATCH/DELETE /automations/{id}`、
  `POST /automations/{id}/run`（手动触发，走队列通道）、`GET /automations/{id}/runs`。
- 执行结果落在会话（`自动化：<名称>`）与 trace（owner=你的账号）里，可正常复盘。

## 4. 语义细节

- **手动触发不改调度节奏**：`run_now` 不动 `next_run_at`，到点照旧。
- **重启补跑**：API 重启后按 `next_run_at` 补跑一次，不无限追账。
- **失败隔离**：单条自动化失败只记录到运行历史（status=error + 原因），不拖垮调度线程。
- **owner 隔离**：自动化属于创建者，别人看不到也改不了。
- 停用再启用时，下次触发从当下重算，不追停用期间的账。

## 5. 诚实边界

- 调度只有两种语法；不支持 cron 全表达式与自然语言频率。
- 调度线程随 API 进程存活；没有分布式/多实例选主（单机定位）。
- 执行走的模型与手动请求相同，重任务同样受 30 秒排队窗口约束
  （排队实验见 `reports/2026-10-04-queue-concurrency-experiment.md`）。
