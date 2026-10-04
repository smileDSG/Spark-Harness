# Agent 延迟观测与 Trace 治理实施方案

## 1. 目标

为当前 Spark Agent Harness 建立一套能回答“慢在哪里、为什么慢、优化是否有效”的延迟观测能力，重点覆盖：

- TTFT 与端到端完成时间；
- queue、context、model、tool、orchestration、retry 的阶段耗时；
- P50/P95/P99 和可解释的任务切片；
- 并行执行下的关键路径；
- 慢 Trace 与正常 Trace 回放对照；
- Trace 隐私、owner 隔离、保留和失败旁路；
- 延迟优化对质量、正确性、安全和成本的护栏。

## 2. 非目标

- 本阶段不重写 `agent_loop.py` 的动作空间和计划状态机。
- 不因为文章建议就直接引入 LangChain/LlamaIndex。
- 不在没有回放基线前默认增加全局并行或减少反思。
- 不把完整 Prompt、用户原文、文件正文、凭证写入 Trace。
- 不在本地单进程场景强行部署完整 OpenTelemetry；先保留导出适配空间。
- 不把“有 Trace 事件”误认为“已经能做延迟归因”。

## 3. 当前基线

### 已有能力

| 能力 | 当前落点 | 对本方案的价值 |
|---|---|---|
| 事件关联 | `EventSink`、`trace_id/run_id/sequence` | 可作为 Span 事件入口 |
| 工具耗时 | `ToolExecution.duration_seconds`、`ToolObservation` | 已能统计工具阶段的一部分耗时 |
| 执行治理 | retry budget、unknown、operation ID、loop decision | 可把重试成本和停止原因写入性能分析 |
| 预算 | `BudgetLedger` 时间/Token 预算 | 可与 deadline、剩余预算关联 |
| 上下文治理 | `PromptContextPack`、ContextPolicy、校验摘要 | 可记录 context build 和压缩压力 |
| 流式 | `on_delta`、SSE、`StreamCollector` | 能提供 TTFT 采样点，但尚未打点 |
| 回放/评测 | 固定轨迹和真实 Trace 复核 | 可扩展为性能回归集 |

### 当前缺口

1. 模型连接器只有请求总耗时，没有 TTFT、连接等待、服务等待、生成耗时和每次调用的阶段标签。
2. GPU gate 在 Trace/Agent Loop 前获取，实际 queue wait 没有进入观测。
3. Planner、Executor、Reflection、Replan、Summary 没有统一 model-call 事件。
4. `tracer.stats()` 只有平均值和总量，没有 P50/P95/P99、切片和关键路径。
5. `RunEvent` 没有 `span_id`、`parent_span_id`、单调时钟起止时间和 attempt。
6. Trace API 没有按 owner 过滤，存在跨账号读取问题。
7. 清理函数存在，但没有明确的自动保留、采样和慢请求强制保留策略。

## 4. 目标数据模型

### 4.1 Span

建议新增内部 Span 契约，兼容现有 RunEvent，不直接替换旧字段：

```text
trace_id              一次请求的全链路 ID
span_id               当前阶段 ID
parent_span_id       父阶段 ID，可为空
name                  request / queue / model / tool / context 等
kind                  server / model / tool / storage / orchestration
start_monotonic_ns    单调时钟起点
end_monotonic_ns      单调时钟终点
status                started / ok / error / timeout / unknown
attempt               同一逻辑操作的第几次尝试
run_id
session_id
step_id
action_id
operation_id
stage                 plan / execute / reflect / replan / summary
model
tool
tokens                prompt/completion/total
ttft_seconds
attributes            低基数、脱敏、可查询属性
summary               有界摘要，不保存原文
```

### 4.2 事件类型

在现有事件类型上增加最小性能事件：

```text
request_started
queue_started / queue_finished
context_started / context_finished
model_started / model_finished
tool_started / tool_finished
retry_started / retry_finished
checkpoint_started / checkpoint_finished
run_finished / run_failed
```

现有 `action_requested`、`observation_received`、`progress_evaluated` 等事件继续保留，作为行为证据；新的 Span 事件负责时间和父子关系。

### 4.3 时间口径

```text
e2e_seconds
  = queue_wait_seconds
  + context_build_seconds
  + critical_path_seconds
  + finalize_seconds
```

所有阶段耗时用 `time.perf_counter_ns()` 或等价单调时钟计算；墙上时间只用于展示和查询日期。并行 Span 不做简单求和，关键路径应根据父子关系和重叠区间计算。

## 5. 实施切片

### Slice A：模型与队列基础打点，P0

**目标：** 先能回答“用户为什么一直等”和“实际等在哪”。

**改动：**

- `model_client.py`
  - 在流式首个非空正文/工具增量到达时记录 TTFT。
  - 返回 `ttft_seconds`、`connect/request/stream` 的基础时间字段。
  - 将 `prompt_tokens`、`completion_tokens`、`total_tokens` 绑定到本次 model span。
  - 标记 stream fallback、断流、timeout retry。
- `main.py`
  - 在获取 GPU gate 前建立请求级时间点或 queue span。
  - 记录 `queue_wait_seconds`、是否 429、请求入口和优先级。
  - 不改变当前单 GPU 串行策略，只增加观测。
- `schemas/event.py`、`run_events.py`
  - 增加 span/attempt/起止时间字段，保持旧事件 JSON 兼容。
- `tracer.py`
  - 增加兼容列或 JSON 字段，旧数据库启动可迁移。

**验收：**

- 流式模型首个增量出现后能得到非负 TTFT；零正文但有工具调用也有明确口径。
- 429 请求能区分“排队超时”和“模型调用失败”。
- 一次包含 plan、tool、reflect 的运行能按 stage 找到每次模型调用。
- 旧 `RunEvent`、SSE、Trace 查询和既有测试不破坏。

### Slice B：完整模型/工具/上下文 Span，P0

**目标：** 还原一次运行的可解释瀑布。

**改动：**

- 在 `agent_loop.py` 的 `_make_plan()`、`_drive()`、`_reflect()`、`_replan()`、`_summarize()` 周围建立 model span。
- 在 `tool_runtime.py` 把逻辑 operation 与每次 attempt 分开记录；保留现有 `unknown` 语义。
- 在 `PromptContextBuilder` 调用前后记录 context build、估算 Token、压缩动作和校验结果。
- 在 checkpoint、memory recall、session save 等可能拖慢请求的边界增加 storage span。
- 为 retry 记录 `logical_operation_id + attempt`，避免把重试误认为新的业务动作。

**验收：**

- 每条 Trace 至少能区分 queue、context、model、tool、checkpoint、finalize。
- 同一 operation 的多次尝试可聚合，参数变化仍视为新逻辑动作。
- timeout/unknown 不会被错误写成成功，也不会因为观测写入失败影响主流程。
- Trace 中不出现完整 Prompt、文件正文、工具凭证或未脱敏用户隐私。

### Slice C：统计切片与关键路径，P1

**目标：** 从看单条 Trace 升级到发现系统性长尾。

**改动：**

- `tracer.stats()` 增加精确或可解释的 P50/P95/P99。
- 支持按低基数维度过滤：`mode`、`skill`、`model`、`stage`、`tool`、`stopped_by`、发布版本。
- 输出 queue/model/tool/orchestration 的阶段分位数。
- 增加 `critical_path_seconds`、最大等待阶段和关键路径 Span ID。
- `trace_cli.py` 增加 `stats --group-by`、慢请求筛选和正常/异常对照入口。
- Trace 表增加必要的索引，避免查询全表扫描。

**验收：**

- 同一任务切片能同时看到 P50、P95、P99，不只看平均值。
- 并行只读工具的关键路径不会把所有工具耗时简单相加。
- 统计结果能定位“模型变慢”和“编排变长”的区别。
- 小样本切片显示样本数和“不足以判断”的提示，不输出伪精确结论。

### Slice D：安全、保留和访问控制，P1

**目标：** 让 Trace 可用于诊断，同时不扩大数据暴露面。

**改动：**

- `tracer.py` 的查询方法增加 owner/session 约束；Trace 表补 owner 或通过受保护 session 关联查询。
- `/traces`、`/traces/stats`、`/traces/{id}` 全部使用当前账号范围。
- 将问题预览、事件 detail 和属性分成不同敏感级别，默认只返回有界脱敏摘要。
- 明确保留周期，自动调用清理逻辑；错误、P99 慢请求和业务重要请求可采用保留例外。
- 当前低流量本地模式先不做随机采样，但保留 `sampled`、`retention_class` 字段。

**验收：**

- 其他账号无法通过列表或猜测 Trace ID 读取当前账号的 Trace。
- 清理后不会留下孤立的 trace_events。
- 错误/慢请求保留策略有测试，普通 Trace 能按周期删除。

### Slice E：性能回放与质量护栏，P1/P2

**目标：** 让每次性能改动有证据，不用“感觉快了”验收。

**改动：**

- 新增一组固定延迟场景：direct、单工具 react、多工具 plan、反思、重试、并行只读、上下文压缩、checkpoint 恢复。
- 扩展 `eval_runner.py` 或新增延迟评测脚本，保存每次的 Trace 摘要和配置快照。
- 对比改动前后 TTFT、E2E、P50/P95/P99、模型调用数、工具调用数、重试数和 Token。
- 同步记录任务成功率、答案质量、工具正确率、安全结果和成本。
- 将已确认的慢 Trace 特征加入回归集，而不是只保留在报告里。

**验收：**

- 每个性能优化都有可复现的 baseline 和 candidate。
- 平均值下降但 P99 或质量退化时，实验明确判定为未通过。
- 固定合成轨迹与真实 Trace 分开统计，不能用合成样本宣称生产阈值已校准。

### Slice F：可选的 OpenTelemetry 导出，P2

仅在远程工具、RAG、MCP、多 Agent 或跨进程调用进入主路径后实施。内部 Span 契约先稳定，再增加 exporter；导出层不能改变本地 SQLite 的旁路和隐私策略。

## 6. 文件级变更清单

### 首批必改

- `schemas/event.py`：Span 事件契约和兼容字段。
- `run_events.py`：统一起止时间、父子关系和 attempt。
- `model_client.py`：TTFT、模型阶段计时和 stream fallback 观测。
- `main.py`：queue wait、429 分类和 Trace owner 范围。
- `agent_loop.py`：plan/execute/reflect/replan/summary 的模型 span。
- `tool_runtime.py`：逻辑操作与 attempt 的时间/重试关联。
- `tracer.py`：迁移、持久化、分位数和 owner 过滤。
- `trace_cli.py`：慢 Trace、切片统计和关键路径展示。

### 测试与评测

- `test_run_events.py`：事件顺序、父子 Span、兼容序列化。
- `test_model_client_usage.py`：TTFT、usage、断流和 fallback。
- `test_runtime_budget.py`：deadline/预算与模型调用计时关系。
- `test_tool_runtime.py`：attempt、并行耗时、timeout/unknown。
- 新增 `test_latency_trace.py`：分位数、切片、关键路径、采样/保留和 owner 隔离。
- 新增 `eval_latency_trace.py`：固定场景回放和 baseline/candidate 对照。

## 7. 依赖与顺序

```text
Slice A 基础计时
        ↓
Slice B 完整 Span
        ↓
Slice C 分位数/关键路径 ──┐
        ↓                 │
Slice D 隐私/保留         │
        └────→ Slice E 回放与质量护栏
                         ↓
                 Slice F OpenTelemetry（可选）
```

先做 A/B 是因为没有统一阶段耗时，C 的统计没有数据基础；D 可以与 C 并行，但必须在 Trace 扩大使用前完成 owner 隔离；E 依赖 A-C 的稳定字段。

## 8. 风险与处理

| 风险 | 处理 |
|---|---|
| 观测本身拖慢本地 Agent | 事件写入继续旁路；内存收集后批量落库，避免每个增量都写 SQLite |
| Provider 没有可靠 TTFT/usage | 明确标记 missing，不用估算值冒充真实值；保留本地计时 |
| P95/P99 小样本失真 | 返回样本数和置信提示，按任务切片积累样本后再用于决策 |
| 并行 Span 关键路径计算错误 | 使用单调起止时间和父子关系；增加重叠区间测试 |
| timeout 后底层线程仍可能运行 | 保留现有 `unknown` 语义，不能把停止等待写成取消成功 |
| 缩短上下文导致质量下降 | 延迟指标必须与成功率、答案质量和安全护栏一起验收 |
| Trace 数据越权或泄露 | owner 过滤、敏感级别、预览上限、保留周期和访问测试一起交付 |

## 9. 完成定义

本方案的第一阶段完成，不等于“接入了某个观测平台”。必须同时满足：

1. 一次 Agent 任务能区分 queue、context、model、tool、retry 和 finalize 的耗时。
2. 流式请求能记录 TTFT，非流式请求能明确标记 TTFT 不可用。
3. Trace 可按账号隔离，默认不保存完整 Prompt、文件正文和凭证。
4. 统计支持 P50/P95/P99、样本数和任务切片。
5. 并行任务能给出关键路径，不把所有 Span 简单相加。
6. 至少有一组固定回放场景，并同时检查延迟、质量、安全和成本。
7. 旧 API、SSE、checkpoint 恢复、工具 unknown 和现有定向回归保持兼容。

## 10. 当前决策

- 决策：先做内部 Span/Trace 契约，不先引入外部 Agent 框架或遥测平台。
- 决策：优先补 TTFT、queue wait、model call span 和分位数统计。
- 决策：保留 SQLite 作为本地诊断存储，增加索引和保留策略。
- 决策：性能优化必须通过固定回放和质量护栏，不以平均耗时单指标放行。
- 未决：P95/P99 的最终业务门槛，要等真实请求样本和任务切片积累后再定，当前不硬编码秒数。

## 11. 当前实现状态（2026-09-29）

- Slice A-C：已落地 TTFT、queue/context/model/tool 延迟、重试关联、P50/P95/P99、阶段切片和并行关键路径。
- Slice D：已落地 owner 隔离、旧 session owner 回退、Trace 迁移字段、默认有界摘要、`sampled`/`retention_class`、启动自动清理和孤立事件清理。
- Slice E：已新增 `eval_latency_trace.py`，固定覆盖 direct、react、plan、reflection、retry、parallel、context compression、checkpoint resume 八类场景；baseline/candidate 同时检查延迟、质量、安全和成本。
- Slice E：已新增 `latency_benchmark.py` 和 `data/eval_scenarios/latency_tasks_v1.json`，固定任务集展开为 8 类、40 个任务，支持 `--arm`、重复次数、任务选择、JSON/JSONL 输出、fixture hash、配置快照、Trace ID 和自动任务检查。
- `eval_latency_trace.py --real --arm baseline|candidate` 已能从 SQLite Trace 按 `owner`、`days` 或指定 Trace ID 导出真实报告；质量标注使用 JSON/JSONL 的 `trace_id`、`scenario_id`、`task_success`、`answer_quality`、`tool_correct`、`security_pass` 字段。
- 可用 `--write-annotations-template` 生成待人工填写的标注模板；模板中的空值不会被视为通过，baseline/candidate 必须共享同一 `scenario_id` 才允许配对。
- runner 的 `task_success`、`tool_correct`、`security_pass` 只来自 fixture 规则和 Trace 证据，`answer_quality` 有意保持待标注；真实报告缺少质量标注时，quality guard 强制失败。Token 费用目前只作为 `cost_is_token_proxy` 的成本代理，不能当作供应商账单。
- 合成回放结果统一标记 `threshold_calibration=not_claimed`，不能直接替代真实 Trace 的生产阈值校准。
- 后续仍需：对 baseline/candidate 各运行至少 10 次并补齐答案质量标注，再用于上线前对照；Slice F OpenTelemetry 导出暂不启动。

### 首轮实机结果

- 已在本机 Spark-X2.5-4B llama.cpp 服务上完成 baseline/candidate 各 120 条运行记录。
- candidate 仅覆盖 `MAX_REPLANS=1`；E2E P95 从 11.210s 降至 9.620s，TTFT P95 从 0.297s 降至 0.269s。
- Token 从 425,944 增至 446,826，`budget_guard` 从 18 增至 21；严格质量/成本护栏未通过，candidate 不进入默认配置。
- 直接调用没有制造并发排队，`queue_wait` 样本为 0；并发队列实验仍需单独设计。
- 多工具/重试任务出现模型循环和预算收口，下一步优先审计失败 Trace，而不是继续放宽预算。

### 2026-10-04 失败 Trace 审计与 answer_quality 标注（已完成）

- answer_quality 标注补齐：`data/eval_reports/latency-quality-annotations-20261004.json`
  覆盖 240/240（AI 预标注 + 逐条 review_note，待人工抽检）；经
  `latency_benchmark.py --annotate-report` 合并产出 `latency-baseline-labelled.json` /
  `latency-candidate-labelled.json`（状态 `complete`）与正式对比
  `latency-comparison-labelled.json`。
- 失败 Trace 审计结论（详见
  [`docs/reports/2026-10-04-latency-failed-trace-audit.md`](../reports/2026-10-04-latency-failed-trace-audit.md)）：
  90 条失败中 43 条是 answer 管道假影（budget 兜底前缀 / `_summarize` 空结果兜底覆盖了
  已流出的正确答案，`agent_loop.py:2395`、`:3072-3077`），16 条是判据字面假阴性
  （中文答案 vs 英文关键词原文），31 条是真实内容缺口（观察压缩隐去/空答案）。
- 标注后对比：answer_quality 均值 0.704 → 0.733，task_success 0.617 → 0.633，
  性能护栏通过，成本护栏不通过（+4.9% token），质量护栏仅 2/120 对回退且均为测量假影。
- 修订后的收尾条件：修复 answer 管道与判据匹配后重跑 benchmark（两 arm 各 ≥3 repeats +
  重新标注），连同成本回退一起评估 `MAX_REPLANS=1`；并发队列实验仍待单独设计；
  Slice F OpenTelemetry 继续冻结。

### 2026-10-04 P0 修复与 v2 复跑（终判）

- P0 修复落地：`_summarize` 纳入 `blocked` 步骤结果并按 fallback_text → last_result →
  固定文案回落；`_answer_ok` 支持同义词组；fixture 四处关键词改同义词；顺带修复
  `_run_task` 的 workroot 回归。修复后 baseline 失败 46→11 条，audit 预言的 59 条
  假影全部消失，loop_replan 停止 10→0。
- v2 复跑（同 fixture 两臂各 120 条，标注 243 条）：性能护栏通过（E2E P95 7.72→7.63s），
  成本护栏不通过（+1.65% token），质量护栏 7/120 对随机回退。
- **终判：`MAX_REPLANS=1` 不进入默认配置**——干净测量下质量略差（0.942 vs 0.958）、
  成本更高，性能优势仅 P95 -0.09s。v1 的"质量优势"确认为测量假影。
- 注意：v1/v2 绝对 token 不可比（修复后汇总模型调用真实发生）；并发队列实验仍待设计；
  残余项（观察压缩、列表 0.0 KB 显示、汇总意译判据扩充）见审计报告 v2 节。

### 2026-10-04 并发排队实验：queue_wait 观测链路验证完成

- 新增 `eval_queue_concurrency.py`：真实 HTTP 并发打点（6 路快问 + 8 路重任务）。
- 结果：queue_wait 全采样落库（9/9 条 trace 非空，最高 59.77s）；429 排队超时
  与模型失败明确可区分（5/8 重任务被 30 秒排队窗口拒绝，文案统一）。
  报告见 [`docs/reports/2026-10-04-queue-concurrency-experiment.md`](../reports/2026-10-04-queue-concurrency-experiment.md)。
- 至此 Slice A 的全部验收项在真实路径上成立（TTFT/queue/context/model/tool、429 分类、
  queue_wait 落库）；剩余：多 worker/公平调度下的排队分布、P99 校准待真实流量积累，
  Slice F OpenTelemetry 继续冻结。
