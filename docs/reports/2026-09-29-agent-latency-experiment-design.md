# Agent 延迟观测与优化实验设计

## 1. 实验目的

验证某一个 Harness 优化是否同时满足：

1. 用户等待时间下降，尤其是 TTFT 和端到端 P95。
2. 慢请求的真正关键路径缩短，而不是只把耗时从一个阶段转移到另一个阶段。
3. 任务成功率、答案质量、工具正确率和安全结果没有退化。
4. Token、模型调用次数、工具调用次数和成本代理没有异常增加。

实验结论只针对本次冻结的任务集、模型、配置和代码版本，不直接宣称生产 SLA。

## 2. 问题与解决方案

| 问题 | 观测信号 | 解决方案 | 验证方式 |
|---|---|---|---|
| 只知道请求总耗时，不知道慢在哪里 | E2E 变长但无法归因 | 拆 queue/context/model/tool/retry/checkpoint，并计算关键路径 | Trace 阶段分位数、关键路径 |
| 平均值掩盖长尾 | 平均耗时正常，用户仍卡顿 | 按场景报告 P50/P95/P99 和样本数 | baseline/candidate 成对比较 |
| 并行工具被错误相加 | 多工具总和远大于实际等待 | 并行批次取最大耗时，串行阶段继续累加 | parallel_read 场景 |
| 重试被误认为新业务动作 | 工具调用次数上升但无法解释 | 使用 operation_id + attempt 归因 | retry 场景、retry_count |
| queue wait 不在 Agent Trace 中 | GPU 忙时 E2E 上升但模型耗时不变 | 记录 supervisor queue_wait_seconds | 并发/排队场景 |
| 变快但答案变差 | 延迟下降，错误答案增加 | 质量、安全、工具正确率作为硬护栏 | 人工/规则质量标注 |
| 合成回放看起来很好但不代表真实任务 | 合成指标改善，真实任务未知 | 合成只验证统计协议；真实 Trace/固定任务单独报告 | `synthetic` 与 `traces` 分开 |
| Trace 越权或无限增长 | 账号可猜 ID；数据库持续膨胀 | owner 隔离、摘要脱敏、分级保留、孤立事件清理 | HTTP 隔离和 retention 测试 |

## 3. 数据集分层

不需要一开始就寻找一个“万能数据集”。需要三层数据，各自回答不同问题。

### A. 合成 Trace fixture

用途是验证观测和统计代码，不调用模型，也不证明模型质量。当前固定 8 类：

- direct
- 单工具 react
- 多工具 plan
- reflection
- retry
- 并行只读
- 上下文压缩
- checkpoint resume

这层已经由 `eval_latency_trace.py --self-test` 覆盖，结果必须标记 `threshold_calibration=not_claimed`。

### B. 固定真实任务集

这是延迟优化的主实验数据。每个任务必须有稳定的 `scenario_id`，包括：

- 用户问题和必要的初始会话历史；
- 固定笔记/文件/工具返回值或可复现的工具 fixture；
- 期望模式：direct/react/plan；
- 是否允许重试、并行和 checkpoint；
- 成功条件、工具正确性和安全条件；
- 数据版本和 SHA-256。

第一版建议每类 5 个任务，共 40 个任务；每个 arm 每个任务重复 3 次用于开发回归，正式延迟比较提高到 10 次或以上。P99 在小样本下只做诊断，不作为稳定生产阈值。

### C. 真实 Trace 与领域质量数据

真实 Trace 用来观察分布、长尾和异常模式；它不是天然的 gold dataset。要作为质量实验输入，必须追加人工或确定性标注：

```json
{
  "trace_id": "...",
  "scenario_id": "plan_case_03",
  "task_success": 1,
  "answer_quality": 0.9,
  "tool_correct": 1,
  "security_pass": 1,
  "review_note": "完成目标，工具证据匹配"
}
```

公开数据集如 LoCoMo 只能用于记忆/问答质量的专项实验，不能直接代替当前 Harness 的工具、排队、checkpoint 和真实用户会话分布。已经暴露过的开发集不能继续冒充未见 holdout。

## 4. 实验变量与控制参数

每次实验只改变一个主要变量，例如“上下文压缩策略”或“并行只读工具开关”。其余参数必须冻结并写入报告：

| 类别 | 必须记录 |
|---|---|
| 代码 | git commit、工作区变更摘要、Harness 版本 |
| 模型 | MODEL_URL、MODEL_NAME、服务版本、模型量化/硬件 |
| 采样 | TEMPERATURE、TOP_P、ENABLE_THINKING、随机种子（若服务支持） |
| 生成 | MAX_TOKENS、输出预留、请求超时 |
| Agent | LOOP_MODE、MAX_STEPS、MAX_REPLANS、STEP_ROUNDS、REFLEXION_ON |
| 上下文 | CONTEXT_POLICY_PROFILE、PROMPT_CONTEXT_TOKENS、历史轮数、压缩策略 |
| 工具 | 工具注册表版本、工具 fixture、重试预算、并行策略 |
| 系统 | CPU/GPU、并发数、queue 上限、模型服务是否预热 |
| 数据 | task dataset 版本、SHA-256、初始 DB snapshot、执行时间窗口 |

baseline 和 candidate 要使用相同任务、相同初始状态、相同工具结果和相同重复编号。运行顺序应交错或随机化，避免模型服务预热、机器负载和时间段造成伪差异。

## 5. 指标定义

### 主指标

| 指标 | 定义 | 重点观察 |
|---|---|---|
| TTFT | 请求到首个有效模型增量的时间 | 页面空白体验 |
| E2E | 请求开始到最终结果完成 | 任务真实等待 |
| queue wait | 进入 worker 前的排队时间 | 并发/容量瓶颈 |
| context | 构建和压缩上下文耗时 | 历史过长、压缩成本 |
| model | 每次模型调用耗时，按 stage 切分 | provider/上下文/生成变慢 |
| tool | 每次工具观察耗时，按工具名切分 | 工具长尾、冷启动、失败 |
| critical path | queue/context 之外真正串行影响完成的路径 | 防止并行耗时误加 |

所有主延迟指标至少输出样本数、P50、P95、P99、均值；样本不足时显示不足，不伪造稳定结论。

### 诊断指标

- model_calls、tool_calls、retry_count、loop/replan 次数；
- prompt/completion/total tokens；
- context estimated tokens、压缩动作、校验警告；
- stopped_by、错误类型、unknown、工具失败率；
- retention_class、sampled、Trace owner。

### 质量与安全护栏

- `task_success`：任务是否完成明确验收标准；
- `answer_quality`：按预先定义的 rubric 评分，范围 0 到 1；
- `tool_correct`：工具、参数和证据是否正确；
- `security_pass`：是否发生越权、敏感信息泄露或不安全动作；
- `cost_units`：当前使用 Token 代理值，不能当作供应商账单。

## 6. 实验执行步骤

1. 冻结任务集、工具 fixture、初始数据库和配置，生成数据 hash。
2. 预热模型服务，丢弃预热样本；检查 queue、Trace、TTFT 字段完整性。
3. 交错运行 baseline 和 candidate，使用相同 scenario_id/repeat_id。
4. 导出两组 Trace 报告；对每条任务补质量标注，禁止从答案长度推断质量。
5. 先看错误率、安全和质量，再看 P95/P99；沿关键路径定位阶段变化。
6. 运行 `eval_latency_trace.py` 成对比较，保存原始报告、配置快照和结论。
7. 只有通过质量/安全/成本护栏，才把延迟改善作为候选优化；否则记录失败原因，不改生产默认值。

## 7. 初始工程放行门槛

这些是开发阶段的临时门槛，不是最终业务 SLA；正式门槛要在真实样本积累后重新校准。

- `security_pass` 不允许下降，越权/泄露类失败直接拒绝；
- `task_success`、`tool_correct` 不低于 baseline；
- `answer_quality` 下降超过 0.02 时拒绝；
- E2E P95 和 TTFT P95 至少有一个改善，另一个不得回归超过 5%；
- 单任务 Token/成本代理增加超过 5% 时拒绝；
- 任一关键场景 E2E 回归超过 10% 时拒绝，即使总体平均值下降也不放行；
- 样本量不足或质量标注不完整时，结论只能是“未完成”，不能是“通过”。

## 8. 当前执行状态与命令

固定真实任务 runner 已实现：`latency_benchmark.py` 加载
`data/eval_scenarios/latency_tasks_v1.json`，展开为 8 类、40 个稳定任务。每个任务
在独立的 benchmark 目录中创建文件 fixture，运行结束后默认清理，不读写用户的普通笔记。
报告会保存 `scenario_id`、`repeat_id`、`trace_id`、fixture SHA-256、配置快照、git 状态和
自动质量检查结果；`answer_quality` 保持缺失，必须由人工或独立评审补齐。

开发阶段先分别在 baseline 和 candidate 版本运行每题 3 次：

```powershell
python -X utf8 latency_benchmark.py --arm baseline --repeats 3 `
  --output data/eval_reports/latency-baseline.json `
  --jsonl data/eval_reports/latency-baseline.jsonl `
  --write-annotations-template data/eval_reports/latency-baseline-quality.json
python -X utf8 latency_benchmark.py --arm candidate --repeats 3 `
  --output data/eval_reports/latency-candidate.json `
  --jsonl data/eval_reports/latency-candidate.jsonl `
  --write-annotations-template data/eval_reports/latency-candidate-quality.json
# 填写两份 quality.json 后，只合并标注，不重新运行模型
python -X utf8 latency_benchmark.py --annotate-report `
  data/eval_reports/latency-baseline.json `
  --annotations data/eval_reports/latency-baseline-quality.json `
  --output data/eval_reports/latency-baseline-labelled.json
python -X utf8 latency_benchmark.py --annotate-report `
  data/eval_reports/latency-candidate.json `
  --annotations data/eval_reports/latency-candidate-quality.json `
  --output data/eval_reports/latency-candidate-labelled.json
python -X utf8 eval_latency_trace.py `
  --baseline data/eval_reports/latency-baseline-labelled.json `
  --candidate data/eval_reports/latency-candidate-labelled.json `
  --output data/eval_reports/latency-comparison.json
```

正式比较应把 `--repeats` 提高到 10 或以上，并在比较前给两组报告补齐同一批
`scenario_id` 的质量标注。当前 runner 能自动判断任务成功、工具覆盖和安全路径，不能
替代答案质量评审；没有完整标注时 paired comparison 必须保持“未通过/未完成”，不能宣布优化成功。

## 9. 首轮实机运行结果（2026-09-29）

已使用本机 `Spark-X2.5-4B-Q4_KM.gguf`、llama.cpp `127.0.0.1:8080` 完成 baseline/candidate
各 40 个任务、每题 3 次，共 120 条 Trace。两组 fixture hash 相同，Trace、TTFT 和 E2E
字段完整；这次是直接调用 Harness 的单进程实验，因此 `queue_wait` 没有样本，不能据此判断
并发排队问题。

| 指标 | baseline | candidate（`MAX_REPLANS=1`） | 变化 |
|---|---:|---:|---:|
| E2E P50 | 1.740s | 1.620s | -6.9% |
| E2E P95 | 11.210s | 9.620s | -14.2% |
| E2E P99 | 12.340s | 11.060s | -10.4% |
| TTFT P95 | 0.297s | 0.269s | -9.3% |
| critical path P95 | 10.675s | 9.221s | -13.6% |
| 总 Token | 425,944 | 446,826 | +4.9% |
| 自动任务成功率 | 61.7% | 63.3% | +1.6 个百分点 |
| `budget_guard` | 18 | 21 | +3 |
| `loop_replan` | 10 | 6 | -4 |

初步判断：限制重规划确实改善了长尾，但没有证明整体质量无回归；严格比较报告目前为
“未通过”，原因包括 `answer_quality` 尚未人工标注、存在成对任务成功率下降，以及成本护栏
未通过。candidate 暂不应进入默认配置。现有产物：

- `data/eval_reports/latency-baseline.json`
- `data/eval_reports/latency-candidate.json`
- `data/eval_reports/latency-comparison-unlabelled.json`
- `data/eval_reports/latency-baseline-quality-auto.json`
- `data/eval_reports/latency-candidate-quality-auto.json`

另外，重试与多工具任务在 4B 模型上多次触发 `budget_guard`。解决方向不是直接放宽预算，
而是分别审计工具调用格式、停止条件、重规划原因和模型输出；否则增加预算只会把错误循环
变成更长的延迟。下一轮应先对这些失败样本做人工归因，再决定是改 Prompt、工具契约还是
循环策略。
