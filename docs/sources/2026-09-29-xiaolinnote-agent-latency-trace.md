# Agent 延迟 Trace 文章整理与 Harness 映射

## 资料信息

- 来源：[线上 Agent 延迟明显升高时，如何通过 Trace 定位和优化](https://xiaolinnote.com/ai/agent/21_agent_latency_trace.html)
- 抓取日期：2026-09-29
- 资料类型：外部面试/工程方法文章
- 定位：研究输入，不代表当前项目已实现其中全部能力

## 一句话结论

Agent 的“慢”不是一个指标。要把首 Token、任务完成、排队、模型、工具、编排和重试拆开记录，再用 P50/P95/P99、慢 Trace 与正常 Trace 对照、关键路径和质量护栏决定优化方向。

## 文章主线

### 1. 先定义“慢”

文章区分两种体验：

- 页面长时间空白，主要看 TTFT，即请求发出到第一个 Token 到达的时间。
- 很快开始输出，但工具、规划或反思跑了很多轮，主要看端到端完成时间。

流式输出可以改善用户的等待感，但不能自动缩短真正的任务完成时间。

平均值不能代表尾部体验。应按同类请求观察 P50、P95、P99，并切分任务类型、模型/供应商、工具、地区、租户、输入输出长度和发布版本。

### 2. Trace 应该表达一条执行链

一次 Agent 任务至少应能还原为：

```text
root request
  -> gateway/auth
  -> queue wait
  -> context build
  -> retrieval
  -> model call
  -> tool call
  -> reflection/replan
  -> checkpoint/state
  -> final answer
```

每个阶段应有开始/结束时间、状态、错误、规模和必要的业务属性。跨服务或子 Agent 调用要传播 Trace 上下文；业务任务 ID、会话 ID 和调用 ID 可以辅助反查，但不能替代 Trace ID/Span ID 的父子关系。

观测内容要控制隐私：优先记录长度、哈希、分类标签、脱敏摘要、Token 和耗时，不把完整 Prompt、用户原文、数据库结果、凭证和个人信息原样写入 Trace。

### 3. 定位顺序

推荐顺序是：

1. 用整体指标确认异常时间、分位数和影响切片。
2. 从异常切片抽取多条慢 Trace，再找同类型正常 Trace 对照。
3. 用瀑布图沿关键路径判断真正推迟任务结束的阶段。
4. 再下钻日志、错误码、连接池、数据库、线程池和资源指标。

不能只点开一条 Trace，也不能看到最长 Span 就直接认定根因。并行 Span 会重叠，父 Span 也可能包含子 Span 的时间。

### 4. 六类瓶颈与解决方向

| 瓶颈 | Trace 上的信号 | 典型解决方向 |
|---|---|---|
| 排队 | 请求进入模型/工具前等待变长 | 并发上限、背压、准入、优先级、容量治理、请求截止时间 |
| 模型 | TTFT、生成速率或输出长度变化 | 难度路由、上下文裁剪/缓存、输出约束、流式传输 |
| 检索 | retrieval 大 Span 变长但原因不明 | 拆 Query 改写、Embedding、召回、Rerank、文档读取 |
| 工具 | 某工具长尾、错误、冷启动或返回过大 | 连接复用、批量、缓存、字段裁剪、熔断、安全并行 |
| 编排 | 单个 Span 不慢，但步数/反思/串行链变长 | DAG、明确完成标准、减少无效重规划、停止条件 |
| 重试 | 失败调用叠加退避后放大总时延 | 按错误类型重试、有界退避、抖动、幂等键、unknown 恢复 |

### 5. 优化后的验证

上线前使用历史慢 Trace 和典型任务做回放；上线时用灰度或受控实验继续观察 TTFT、E2E、P50/P95/P99。质量护栏至少包括任务成功率、答案质量、工具正确率、安全违规率和单任务成本。

## 对当前 Spark Harness 的映射

### 已有基础

- `EventSink` 已统一 `trace_id`、`run_id`、`sequence`、`step_id`、`action_id`。
- `ToolRuntime` 已有工具耗时、错误分类、重试预算、timeout/unknown、operation ID 和低风险只读并行。
- `BudgetLedger` 已有时间/Token 预算；`ProgressSignal` 已有无进展、重试、换路、重规划和暂停分类。
- `PromptContextPack` 已记录上下文估算、压缩、压力和校验摘要，不保存完整 Prompt/Memory 正文。
- 已有循环稳定性固定轨迹、真实 Trace 摘要复核和多类 Agent 行为测试，可以复用为延迟回放基础。

### 需要补齐

| 文章要求 | 当前状态 | 主要落点 |
|---|---|---|
| TTFT | 未记录 | `model_client.py` 流式回调与模型事件 |
| queue wait | 只在超时返回 429，未记录实际等待 | `main.py` GPU gate 与请求 Trace 起点 |
| 模型阶段耗时 | 只有少数旧 trace 字段，缺统一模型事件 | `agent_loop.py` 的 plan/execute/reflect/replan/summary |
| P50/P95/P99 | `tracer.stats()` 只有平均值 | `tracer.py` 查询与统计接口 |
| 父子 Span/关键路径 | 有事件顺序和 action 关联，无父子 Span 与起止时钟 | `schemas/event.py`、`run_events.py` |
| 隐私与访问控制 | 有预览裁剪，但 Trace API 未按 owner 过滤 | `main.py`、`tracer.py` |
| 保留与采样 | 有清理函数，主流程没有明确保留/采样策略 | `tracer.py`、服务启动/维护入口 |

## 设计判断

当前不必立刻引入完整 OpenTelemetry。项目是本地单进程、单 GPU、SQLite 为主；先做紧凑的内部 Span 契约和可查询统计，未来加入远程工具、RAG、MCP 或多 Agent 时再增加导出适配器。

建议先实现以下时间分解：

```text
E2E = queue_wait + context_build
    + critical_path(model/tool/checkpoint)
    + finalize
```

其中 `queue_wait`、`context_build`、模型调用 Span、关键路径和分位数是当前主要缺口。

## 相关源码

- [model_client.py](../../model_client.py)：模型总耗时与流式增量入口
- [agent_loop.py](../../agent_loop.py)：模型阶段、工具执行和总运行结果
- [run_events.py](../../run_events.py)：RunEvent 统一事件信封
- [schemas/event.py](../../schemas/event.py)：RunEvent 契约
- [tracer.py](../../tracer.py)：Trace 持久化与统计
- [main.py](../../main.py)：GPU 闸门、Agent API 和 Trace API

## 当前项目遇到的问题与解决方案

- 只看总耗时无法定位瓶颈：增加 queue/context/model/tool/retry 事件和关键路径统计。
- 平均值掩盖长尾：统一输出 P50/P95/P99，并按任务场景、stage、工具和 owner 切片。
- 并行工具耗时被简单相加：并行批次取最大耗时，串行阶段才累加。
- 重试成本无法归因：用 `operation_id + attempt` 区分同一业务动作的多次尝试。
- Trace 可能跨账号泄露：写入 owner，查询和统计都按当前账号过滤，旧数据回退 session owner。
- Trace 无限增长或留下孤立事件：按 `retention_class` 分级保留，启动自动清理，并按 Trace 主记录删除事件。
- 优化可能只变快但质量下降：固定 baseline/candidate、质量标注和安全/成本护栏共同验收。

## 测试与实验笔记

测试分三层：合成 Trace fixture 验证统计协议；`latency_benchmark.py` 使用版本化固定任务集验证 Agent 行为和延迟；真实 Trace 加人工质量标注验证长尾和回归。当前固定任务集是 `latency_tasks_v1`，共 8 类、40 个任务，runner 记录 fixture hash、重复编号、配置快照和 Trace ID。合成数据不用于生产阈值，真实 Trace 没有质量标注时也不能用于宣布优化通过。

推荐执行顺序：开发阶段 baseline/candidate 各重复 3 次，先检查 Trace 字段完整性和自动任务检查；正式比较提高到每题至少 10 次，补齐 `answer_quality` 后再运行 paired comparison。命令和放行门槛见[实验设计报告](../reports/2026-09-29-agent-latency-experiment-design.md)。

完整的实验参数、数据集分层、指标定义、重复次数和放行门槛见：[Agent 延迟观测与优化实验设计](../reports/2026-09-29-agent-latency-experiment-design.md)。
