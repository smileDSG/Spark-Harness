# 真实模型摘要器评测报告

实验日期：2026-10-04

> 文档定位：Phase 98（`SUMMARY_MODEL_ON` 接线）的验收证据。评测脚本
> `eval_summary_model.py`；原始数据 `data/eval_reports/summary_model_eval_*.json`。
> 对照背景：2026-10-04 v2 复跑发现"汇总阶段意译会洗掉字面词"（见
> [`2026-10-04-latency-failed-trace-audit.md`](./2026-10-04-latency-failed-trace-audit.md)）。

## 接线内容

- `summary_generator.ModelSummaryGenerator`：确定性 builder 负责"要不要摘、覆盖到哪、
  版本/游标簿记"，模型只重写 `text`；模型异常或返回空时回退确定性结果，
  质量门（`summary_quality`）与回滚逻辑零改动。
- `context_summary.RollingSummaryBuilder.pending_messages()`：与 `build()` 同口径地
  返回"本轮需要覆盖的消息"，保证模型看到的和确定性路径覆盖的是同一批消息。
- `agent_loop` 按 `config.SUMMARY_MODEL_ON`（默认 **false**）注入生成器；
  模型调用的 token 通过 `on_usage` 记入预算账本（`stage="summary_model"`）。

## 评测设计

- 6 条合成多轮场景，事实内嵌在对话里；`required_facts` 逐字检查，
  `forbidden_facts` 检查噪声混入；两臂对照：确定性摘要 vs 真实模型（Spark-X2.5-4B）。
- 增量场景跑两波：第二波在游标推进后只送增量消息，检查旧事实是否幸存。
- 诚实边界：只做字面事实匹配 + 结构质量门，不做语义评分；小样本单次采样，
  `threshold_calibration=not_claimed`。

## 结果

| 指标 | deterministic | model |
|---|---|---|
| 第一波字面事实保留 | 15/16 | 13/16 |
| 质量门接受 | 4/6 | 4/6 |
| 噪声混入（禁保留词出现在摘要里） | 1 | **0** |
| 平均摘要 token | 69.3 | **29.7**（-57%） |
| 单次延迟 | 0（无模型调用） | ≤1.2s |
| 增量合并（wave2） | 旧事实+新事实全保留 | 旧事实+新事实在（字面形式漂移） |

## 关键发现

1. **模型丢的 3 处"事实"全部是字面形式变体，不是信息丢失**：
   "评审 2026-09-30"→"评审时间为2026-09-30"、"预算 4000"→"预算为4000"、
   "目录改成 docs2"→"目录已改为docs2"。与 benchmark 判据的假阴性同源：
   **字面子串匹配天然惩罚改写**。
2. **质量门行为正确且安全**：模型摘要缺声明的必保留事实时，门以
   `required_fact_missing` 拒绝 → Agent Loop 回落确定性摘要。也就是说
   开着 `SUMMARY_MODEL_ON` 也不会比现状更差——最坏情况等于回退路径。
3. **确定性路径的噪声无法过滤**（闲聊逐条进摘要，noise 命中 1 次并被门以
   `forbidden_fact_present` 拒绝过一次）；模型摘要 0 噪声且紧凑一半以上。
4. 必保留事实的**声明方式**决定判定公平性：以稳定 token 声明（`2026-09-30`、
   `计划.md`、`docs2`、`op-c93fd731`）全部幸存；以词组形式声明（含空格/动词）
   容易被改写误杀。与 benchmark 判据同一条经验：**事实声明要用形式稳定的词元**。

## 结论与后续

- `SUMMARY_MODEL_ON` 具备上线条件（默认关；开启后失败自动回退，质量门兜底），
  建议先在开发环境开启观察真实会话表现，再决定默认值。
- 质量门的 `required_facts` 声明规范应补充"用稳定词元"指引；中期可给
  `summary_quality` 加同义词组语义（与 benchmark `_answer_ok` 同款）。
- 增量合并的游标推进两臂都正确；第二轮字面形式漂移是后续 Prompt 迭代点
  （要求"数字与日期逐字保留"已在 Prompt 里，仍需强化"不改写词组"）。
