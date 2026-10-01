---
title: PlanStep 与 ReflectionVerdict 实践
date: 2026-09-25
tags:
  - agent-loop
  - planning
  - reflection
  - replan
  - implementation
  - internship
---

# PlanStep 与 ReflectionVerdict 实践

> 一句话说明：把“计划执行到了哪里”和“反思后应该做什么”从松散文本变成可校验的数据，并限制 Agent 只有在存在明确缺口和合法触发原因时才能重规划。

## 0. 先看懂：这篇笔记到底解决什么

旧系统只能说“这一步做过了”和“好像还不够”，但不能可靠回答：完成的证据是什么、失败原因是什么、下一步应该重试还是换计划。

这篇改造把计划和反思拆成两个结构化对象：

```text
PlanStep          记录这一步要完成什么、已有证据和还缺什么
ReflectionVerdict 判断当前结果够不够，以及允许采取什么动作
```

数据流：

```text
ToolObservation
    -> facts / evidence / errors / unresolved
    -> PlanStep
    -> ReflectionVerdict
    -> finish / retry / replan / ask_user
```

### 0.1 字段设计：为什么必须设置这些字段

| 字段 | 谁写入 | 谁使用 | 为什么需要 | 没有它会怎样 |
|---|---|---|---|---|
| `goal` | Planner | Loop、Reflection | 说明步骤目标 | 只能知道“有一步”，不知道做什么 |
| `status` | Loop | 调度器、Checkpoint | 判断 pending/done/blocked | 已完成步骤可能被重复执行 |
| `depends_on` | Planner | 调度器 | 表达前置条件 | 步骤可能乱序执行 |
| `acceptance_criteria` | Planner | 完成检查 | 明确什么才算完成 | 模型说完成就被误信 |
| `facts` | ToolObservation 回写 | Reflection、Replan | 保存已确认事实 | 下一轮只能重新阅读长正文 |
| `evidence` | ToolObservation 回写 | 完成检查、审计 | 证明事实从哪里来 | 无法解释为什么判定完成 |
| `errors` | Loop | Reflection、Trace | 保留失败原因 | Replan 会重复失败路径 |
| `unresolved` | Loop/Reflection | Replan | 记录还缺什么 | 只有一句“还不够”，无法行动 |
| `retry_count` | Loop | 预算和审计 | 区分步骤失败次数 | 不知道步骤是否反复失败 |
| `plan_version` | Replan | 恢复、审计 | 区分不同版本的计划 | 新旧步骤可能混在一起 |

### 0.2 函数怎么配合

```text
_record_step_observation()
    -> 把工具事实和失败写回当前步骤
_missing_acceptance_criteria()
    -> 检查显式验收标准是否有证据支持
_reflection_verdict_from_data()
    -> 把模型 JSON 转成稳定的 ReflectionVerdict
_can_replan()
    -> 只有有 missing 且有合法 trigger 才允许 Replan
_replan()
    -> 带着失败上下文生成新步骤，并过滤换措辞的重复目标
```

源码示例：

```python
def _missing_acceptance_criteria(step):
    if not step.acceptance_criteria:
        return []
    corpus = " ".join([
        step.result,
        *step.facts,
        *step.evidence,
    ]).casefold()
    return [
        criterion for criterion in step.acceptance_criteria
        if str(criterion).casefold() not in corpus
    ]
```

白话解释：如果步骤要求出现 `资料.md:12`，但结果、事实和证据里都没有这个字符串，就不能标记为 done，只能继续补证据或标记 blocked。

### 0.3 最后得到什么效果

```text
修改前：执行过 = 可能完成
修改后：执行过 + 满足验收标准 + 有 evidence = 才能完成
```

失败步骤不会被删除，而是变成下一次 Replan 的约束；“再次读取”和“重新读取”不会被误判成新方案。

## 1. 有什么问题

原来的 Agent Loop 已经有 Plan、Execute、Reflect、Replan 状态，但计划步骤和反思结果主要依赖旧 `Step` 对象、自然语言结果和几个松散字段：

```text
Step.goal / status / result / reflection
last_reflection = {enough, reason, missing}
```

这在流程较短时可以工作，但扩展后会出现三个问题。

### 1.1 计划步骤缺少可判断的完成证据

一个步骤只有“目标、状态、结果文本”，无法稳定回答：

- 完成标准是什么；
- 依赖哪些前置步骤；
- 得到了哪些事实和证据；
- 出现了哪些错误；
- 还有什么未解决；
- 这是第几个计划版本。

模型只能反复阅读长结果文本并自行推断，容易把“执行过”误判成“已经完成”。

### 1.2 反思只说“不够”，但没有可执行决策

旧反思可能返回：

```json
{"enough": false, "missing": "还缺少测试"}
```

它没有明确说明应该重试当前步骤、修改计划、询问用户，还是直接结束。调度器不得不再次猜测自然语言。

### 1.3 Replan 容易无边界增长

如果把每次 `enough=false` 都解释成重规划，Agent 可能：

- 重复添加已经完成的步骤；
- 同一批计划加入重复目标；
- 没有真实新增步骤却消耗一次 replan 配额；
- 因笼统的“不够好”不断扩张任务；
- 在缺少用户信息时擅自补计划。

这类问题本质上不是模型能力不足，而是控制协议过于模糊。

## 2. 用什么思路

采用“结构化内部协议 + 旧接口兼容 + 受限状态转换”的做法：

```text
旧 Step                 Reflection 原始 JSON
   | Adapter                    | 兼容解析
   v                            v
PlanStep                 ReflectionVerdict
   |                            |
   +------ 调度规则与质量门 -----+
                  |
          finish / retry / replan / ask_user
```

核心原则：

1. 计划步骤保存“结论”，不携带无限增长的完整过程；
2. 反思必须给出显式 `next_action`，调度器不只看一段自然语言；
3. Replan 是受限操作，必须同时存在明确缺口和允许的 trigger；
4. 保留旧 `Step` 和旧 `plan` 返回字段，降低迁移风险；
5. 新旧反思 JSON 双协议兼容，避免真实模型偶尔输出旧格式时链路中断；
6. 用确定性假模型验证状态机，不把“测试通过”误写成真实模型质量已验证。

## 3. 怎么解决

### 3.1 新增 PlanStep 契约

`schemas/plan.py` 新增 `PlanStep`：

```python
class PlanStep(ContractModel):
    id: int
    goal: str
    status: Literal["pending", "running", "done", "failed", "blocked"]
    depends_on: list[int]
    acceptance_criteria: list[str]
    summary: str
    facts: list[str]
    evidence: list[str]
    errors: list[str]
    unresolved: list[str]
    reflection: str
    tool_calls: int
    retry_count: int
    plan_version: int
```

字段按用途分为三类：

| 类型 | 字段 | 作用 |
|---|---|---|
| 调度 | `status`、`depends_on`、`plan_version` | 判断能否执行以及计划是否变化 |
| 验收 | `acceptance_criteria`、`evidence`、`unresolved` | 判断是否真正完成 |
| 压缩 | `summary`、`facts`、`errors` | 给后续步骤提供小而稳定的上下文 |

### 3.2 用 Adapter 渐进迁移旧 Step

现阶段没有直接删除旧 `Step`，而是增加：

```python
Step.to_plan_step()
Step.from_plan_step()
```

这样有两个好处：

- Agent Loop 内原有状态机和测试可以继续运行；
- 对外可以同时返回旧 `plan` 与新 `plan_steps`，调用方按自己的节奏迁移。

这是典型的兼容迁移：先稳定协议，再逐步替换运行时实现。

### 3.3 新增 ReflectionVerdict 契约

`ReflectionVerdict` 将反思拆成：

```python
enough: bool | None
reason: str
missing: list[str]
errors: list[str]
evidence: list[str]
next_action: Literal["finish", "retry", "replan", "ask_user", "unknown"]
confidence: Literal["low", "medium", "high"]
trigger: ReplanTrigger | None
```

其中：

- `enough` 表示质量判断；
- `missing/errors/evidence` 表示判断依据；
- `next_action` 是给调度器的明确建议；
- `confidence` 记录判断可信度；
- `trigger` 说明为什么允许改变计划。

允许的 trigger 只有：

```text
missing_evidence
precondition_failed
new_fact_changes_plan
blocked_needs_alternative
user_constraint_changed
```

这能防止模型用任意理由无限扩张计划。

### 3.4 保持旧反思格式兼容

解析器兼容两种输出：

```json
{"enough": false, "missing": "缺少测试"}
```

和：

```json
{
  "enough": false,
  "missing": ["缺少测试"],
  "next_action": "replan",
  "trigger": "missing_evidence",
  "confidence": "high"
}
```

旧格式的 `enough=false + missing` 会被保守地推导为：

```text
next_action = replan
trigger = missing_evidence
```

无效值不会直接进入调度器，而会归一化为安全默认值。

### 3.5 明确调度优先级

反思后的判断顺序变为：

```text
1. 显式 next_action
2. 兼容旧 enough
3. 信息不明确时交给原 Meta LLM 兜底
```

显式 `next_action=finish` 优先于矛盾的 `enough=false`。原因是 `next_action` 是更接近状态转换的字段，而 `enough` 只是质量判断。

### 3.6 给 Replan 加质量门

只有同时满足下面两个条件才允许 Replan：

```python
bool(verdict.missing and verdict.trigger)
```

重规划生成新步骤时还会：

1. 过滤已经完成的同目标步骤；
2. 过滤同一批新增步骤中的重复项；
3. 只有真的新增步骤才增加 `replan_count`；
4. 新步骤的 `plan_version` 在旧版本上递增；
5. 如果全部候选步骤都是重复项，返回失败而不是伪装成成功。

### 3.7 压缩步骤间上下文

`_carried_context()` 支持双协议：

- 旧 `Step` 继续读取压缩后的 `result`；
- 新 `PlanStep` 只注入 `summary/facts/evidence/errors/unresolved`。

这为下一个 `PromptContextPack` 切片建立了数据基础：后续步骤不需要再次读取前面步骤的完整自然语言过程。

### 3.8 保持公开返回兼容

`run()` 继续返回：

```text
plan
reflections
```

并新增：

```text
plan_steps
```

`reflections` 和 `plan_steps` 都转换为普通字典，已验证整个 outcome 可 JSON 序列化，不会把 Pydantic 对象泄漏给 API、SSE 或持久化层。

## 4. 怎么测试

### 4.1 契约测试

验证：

- PlanStep 保存目标、验收标准和计划版本；
- 非法状态、负数计数等数据被拒绝；
- ReflectionVerdict 接受合法下一动作；
- 非法 `next_action` 被契约层拦截；
- 契约可以转成 JSON 安全字典。

### 4.2 Adapter 测试

验证：

- 旧 `Step` 可以转换为 `PlanStep`；
- `PlanStep` 可以恢复旧 `Step`；
- 转换前后的旧公开 `to_dict()` 行为一致；
- 新结构字段不会破坏旧调用方。

### 4.3 Reflection 解析测试

验证：

- 旧字符串 `missing` 被转成列表；
- 新列表字段被清洗；
- 非法 action、confidence、trigger 使用安全值；
- `_reflect()` 返回并保存真正的 `ReflectionVerdict`；
- 公开结果只含普通字典。

### 4.4 状态机与 Replan 测试

重点覆盖：

- `next_action=finish` 明确结束；
- 没有缺口或 trigger 时不允许重规划；
- 合法缺口和 trigger 才进入 Replan；
- 已完成重复步骤不会重新加入；
- 同批重复步骤不会重复加入；
- 只有新增步骤时才消耗一次 Replan 配额；
- 新增步骤的 `plan_version` 正确递增；
- 重规划后最终仍能收敛到 FINISH。

### 4.5 回归测试层次

最终门槛包括：

```text
test_contracts.py
test_run_events.py
test_runtime_context.py
test_loop.py
test_stream.py
test_tools.py
py_compile
git diff --check
```

这些测试中的状态机和模型输出主要由确定性假模型驱动。它们验证的是协议、分支、兼容性和停止条件，不代表真实模型一定会稳定生成高质量的 `ReflectionVerdict`。

真实模型集成测试应单独验证：

- 模型是否遵守新 JSON 格式；
- `missing/evidence/trigger` 是否与事实一致；
- Replan 是否真的提高任务成功率；
- Reflection 增加的 token 和延迟是否值得。

## 5. 实现后的效果

### 修改前

```text
执行过步骤 -> 保存一段 result
反思说不够 -> 调度器猜是否 Replan
Replan -> 可能重复加步骤
```

### 修改后

```text
PlanStep 保存状态、摘要、事实、证据和未解决项
ReflectionVerdict 给出质量判断、依据、下一动作和触发原因
Replan Gate 验证缺口与 trigger
去重后真正新增步骤才更新计划版本和计数
```

直接收益：

- 计划状态可以被 UI、Trace、Checkpoint 和评测统一读取；
- 反思结论不再只是一段给模型看的文字；
- 无依据重规划会被确定性规则拒绝；
- 重复计划不会伪造进度；
- 后续上下文压缩可以只注入结构化结论；
- 未来可统计“哪种 trigger 最常出现、Replan 后成功率是否提升”。

## 6. 成本与限制

- 当前运行时仍以旧 `Step` 为主，存在 Adapter 成本；
- `acceptance_criteria` 尚未由独立验收器自动检查；
- ReflectionVerdict 仍由同一个模型生成，可能出现自我偏见；
- 合法 JSON 不等于事实正确，证据仍需工具结果或测试支撑；
- `retry` 和 `ask_user` 已进入契约，但本切片没有重写所有调度分支；
- Replan 去重目前主要按规范化目标文本判断，语义相同但文字不同的步骤仍可能重复；
- 真实模型服务未启动时，只能完成确定性回归，不能得到真实任务成功率对比。

## 7. 面试怎么讲

### 30 秒版本

> 我的 Agent Loop 原来虽然支持 Plan、Reflection 和 Replan，但计划步骤与反思主要是松散文本，调度器容易因为一句“不够”就重复扩张计划。我定义了 PlanStep 和 ReflectionVerdict 两个结构化契约，通过 Adapter 保留旧接口；Reflection 显式返回下一动作、证据、缺口和触发原因。Replan 只有在明确缺口与合法 trigger 同时存在时才执行，并过滤已完成和同批重复步骤，只有真正新增步骤才增加版本和计数。最后用确定性假模型覆盖兼容解析、状态转换、去重、停止条件和 JSON 序列化，同时明确真实模型质量需要单独集成评测。

### 常见追问

**为什么不能只保留 `enough`？**

`enough` 只回答质量是否足够，没有回答下一步怎么做。质量判断和状态转换分离后，调度器才不必猜测。

**为什么 Replan 需要 trigger？**

缺口可能只是表达不满意，trigger 则说明改变计划的工程理由。二者同时存在，才能把开放式模型建议变成受控状态转换。

**为什么保留旧 Step？**

直接替换会同时影响 Loop、SSE、Trace、Session 和测试。Adapter 允许先固定新协议，再逐步迁移运行时和外围模块，降低一次性回归风险。

**假模型测试有什么价值？**

它能稳定覆盖每条状态机分支和异常输入，适合验证控制层正确性。真实模型测试用于验证输出遵循率和任务效果，两者解决的问题不同。

## 8. 我的练手任务

- [x] 设计 PlanStep 与 ReflectionVerdict 契约。
- [x] 实现旧 Step 双向 Adapter。
- [x] 兼容旧、新反思 JSON。
- [x] 给 Replan 增加缺口与 trigger 质量门。
- [x] 过滤已完成和同批重复步骤。
- [x] 验证公开 outcome 可 JSON 序列化。
- [ ] 使用真实模型统计 Reflection JSON 格式遵循率。
- [ ] 构造同一任务的“无 Reflection / 有 Reflection”成功率对照。
- [ ] 为 acceptance criteria 增加确定性验收器。
- [ ] 在 UI 时间线展示 plan_version 和 Replan 原因。

## 9. 可写进简历的成果

> 为本地 Agent Harness 设计并实现结构化 PlanStep 与 ReflectionVerdict 协议，将计划状态、证据、错误、缺口和下一动作纳入可校验契约；通过兼容 Adapter 渐进迁移旧状态机，并以“明确缺口 + 合法触发条件”限制动态 Replan，加入步骤去重、计划版本和 JSON 序列化验证，提升长任务编排的可控性与可评测性。

## 相关笔记

- [[10-Agent Loop 优化方案：上下文工程、任务拆分与反思闭环]]
- [[12-Agent Loop具体修改方案]]
- [[13-ToolAction与ToolObservation实践]]
- [[14-RunEvent实践]]
- [[06-质量评测与安全策略]]
