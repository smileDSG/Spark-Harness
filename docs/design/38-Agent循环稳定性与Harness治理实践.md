---
title: Agent 循环稳定性与 Harness 治理实践
date: 2026-09-28
tags:
  - agent-loop
  - harness
  - reliability
  - trace
  - checkpoint
source: https://xiaolinnote.com/ai/agent/20_loop_stability.html
related_sources:
  - https://xiaolinnote.com/ai/tools/1_function_calling.html
  - https://xiaolinnote.com/ai/tools/17_tool_routing.html
  - https://xiaolinnote.com/ai/tools/18_tool_reliability.html
---

# Agent 循环稳定性与 Harness 治理实践

## 0. 先看懂这篇笔记再读后面的复盘

这篇笔记的主题只有一句话：**Agent 不能因为“还在调用工具”就被误认为“还在做事”。**

例如用户让 Agent 找代码并修复测试，Agent 可能这样循环：

```text
search_files("login")          -> 没找到
search_files("authentication") -> 还是没找到
search_files("sign in")        -> 还是没找到
```

虽然每次参数都变了，但没有新文件、没有新证据、没有完成新步骤，任务并没有更接近完成。这叫无进展循环。

反过来，下面这种重复是合理的：

```text
search_files(page=1) -> 找到第 1 页证据
search_files(page=2) -> 找到第 2 页新证据
```

工具名一样不等于死循环。判断标准是：**这次动作有没有带来新的可验证进展。**

### 0.1 五个对象先记住

```text
ToolAction       我准备做什么？
ToolObservation  工具执行后发生了什么？
ProgressSignal   这次有没有让任务往前走？
PlanStep         计划中的哪一步，完成还缺什么？
Reflection       当前信息够不够，下一步是什么？
```

完整的数据流是：

```text
模型 tool_call
    -> ToolAction
    -> Tool Runtime 校验/授权/执行
    -> ToolObservation
    -> 回写 PlanStep
    -> ProgressTracker.evaluate()
    -> ProgressSignal
    -> loop_decision
    -> _drive() 继续 / 重试 / 换路 / Replan / 暂停
```

### 0.2 三层职责不要混

| 模块 | 它只负责什么 | 它不负责什么 |
|---|---|---|
| Tool Runtime | 这次工具能不能执行、怎么执行、结果是什么 | 不决定整个任务是否完成 |
| ProgressSignal | 这次结果有没有产生任务进展 | 不执行工具、不修改计划 |
| Agent Loop | 根据判断继续、换路、重规划或暂停 | 不把所有工具错误都写成自己的分支 |
| RunState/Checkpoint | 保存状态，崩溃后恢复 | 不代表业务一定有进展 |

## 0.3 字段设计：字段为什么存在

### `ToolAction`：准备执行的动作

源码在 `schemas/tool.py`：

```python
class ToolAction(ContractModel):
    id: str
    operation_id: str = ""
    name: str
    args: dict[str, Any] = Field(default_factory=dict)
    step_id: int | None = None
    risk: Literal["low", "medium", "high"] = "low"
```

| 字段 | 白话解释 | 设计原因 |
|---|---|---|
| `id` | 这一次调用的编号 | 把 tool call、结果、Trace 串起来 |
| `operation_id` | 同一个逻辑副作用的编号 | 重试和恢复时不能重复做副作用 |
| `name` | 调哪个工具 | Runtime 查工具能力 |
| `args` | 工具参数 | 实际执行输入 |
| `step_id` | 属于计划哪一步 | 结果可以回写正确步骤 |
| `risk` | 低、中、高风险 | 决定自动执行还是需要审批 |

最容易混淆的是 `id` 和 `operation_id`：

```text
action_id    = 这一次尝试的身份
operation_id = 这一次逻辑操作的身份
```

写文件超时后，可以用新的 `action_id` 去查询，但不能随便换一个 `operation_id` 再写一次，否则可能重复产生副作用。

### `ToolObservation`：执行后的结构化结果

| 字段 | 白话解释 | 用在哪 |
|---|---|---|
| `ok` | 是否明确成功 | 判断进展或失败 |
| `content` | 给模型看的正文 | 下一轮推理，可能很长 |
| `summary` | 短摘要 | UI、Trace 和 digest |
| `error_kind` | 错误类别 | 决定重试、换路或暂停 |
| `error` | 结构化错误信封 | 保存 code、retryable、outcome |
| `retryable` | 能不能在预算内重试 | 连接 Runtime 和循环策略 |
| `facts` | 这次确认的事实 | 回写计划步骤 |
| `evidence` | 事实的来源 | 证明步骤能否完成 |
| `files_changed` | 哪些文件变了 | 展示和审计 |
| `file_effect` | 文件操作实际效果 | 判断副作用状态 |
| `effect_status` | `succeeded/failed/unknown` | unknown 时禁止盲目重做 |

这几个字段不能合成一个字符串，因为使用者不同：

```text
content  -> 模型继续推理
summary  -> 用户界面和 Trace 快速展示
facts    -> PlanStep 记住结论
evidence -> 说明结论从哪里来
```

### `ProgressSignal`：为什么继续或停止

源码在 `schemas/progress.py`：

```python
class ProgressSignal(ContractModel):
    action_fingerprint: str
    observation_digest: str
    state_delta: dict[str, Any] = Field(default_factory=dict)
    classification: ProgressClassification
    streak: int = Field(default=1, ge=1)
    reason: str = ""
    decision: LoopDecision = "continue"
```

| 字段 | 白话解释 |
|---|---|
| `action_fingerprint` | 忽略临时 ID 后，动作是否相同 |
| `observation_digest` | 结构化观察是否相同 |
| `state_delta` | 步骤、证据、未解决项等有什么变化 |
| `classification` | 发生了什么：进展、重试、无进展、震荡、恢复重放 |
| `streak` | 同一种情况连续出现几次 |
| `reason` | 给人看的判断理由 |
| `decision` | 控制器下一步做什么 |

`classification` 和 `decision` 不是一个概念：

```text
classification = 解释刚才发生了什么
decision       = 指示下一步怎么走
```

比如工具返回限流：

```text
classification = retryable_failure
decision       = retry
```

如果重试预算用完，仍然是同一个分类，但决策可以变成 `alternative` 或 `pause`。

### `PlanStep`：把计划变成可验收状态

源码在 `schemas/plan.py`。重要字段如下：

| 字段 | 白话解释 |
|---|---|
| `goal` | 这一步要完成什么 |
| `status` | `pending/running/done/failed/blocked` |
| `acceptance_criteria` | 什么证据出现才算完成 |
| `facts` | 已确认的事实 |
| `evidence` | 事实来源、路径、行号 |
| `errors` | 失败原因 |
| `unresolved` | 还没解决的缺口 |
| `retry_count` | 这一步经历过几次可重试失败 |
| `plan_version` | 属于哪一版计划 |

最重要的规则是：**有验收标准时，模型说“完成了”不算完成；证据找不到就只能是 `blocked`。**

### `ReflectionVerdict`：反思也不能只返回一段散文

它至少记录：

```text
enough       当前信息够不够
missing      还缺哪些具体信息
errors       已经发现的问题
evidence     已经拥有的证据
next_action  finish/retry/replan/ask_user/unknown
trigger      为什么允许重新规划
```

`trigger` 用来防止模型动不动就 Replan。只有明确缺口和受支持的触发原因同时存在，才允许改计划。

## 0.4 函数设计：每个函数解决一个小问题

### `canonicalize_args()` 和 `action_fingerprint()`

这两个函数回答：“两次动作到底是不是同一个动作？”

```python
def canonicalize_args(value):
    if isinstance(value, dict):
        return {
            str(key): canonicalize_args(value[key])
            for key in sorted(value, key=str)
        }
    if isinstance(value, (list, tuple)):
        return [canonicalize_args(item) for item in value]
    if isinstance(value, str):
        return _compact_text(value)
    return value


def action_fingerprint(action, *, step_id=None, plan_version=None):
    payload = {
        "tool": action.name,
        "args": canonicalize_args(action.args),
        "risk": action.risk,
        "step_id": step_id,
        "plan_version": plan_version,
    }
    return _digest(payload)
```

`{"query": "login", "page": 1}` 和 `{"page": 1, "query": "  login  "}` 不应该因为顺序和空格不同就被当成两个动作。

但指纹只是线索，不是死循环结论。动作一样，分页结果仍然可能变。

### `observation_digest()`

它只摘要 `ok`、错误类别、短摘要、facts、evidence、文件效果和副作用状态，不把完整工具正文塞进循环历史：

```python
payload = {
    "ok": bool(get("ok", False)),
    "error_kind": get("error_kind"),
    "retryable": bool(get("retryable", False)),
    "summary": _compact_text(get("summary", ""))[:240],
    "facts": sorted(_compact_text(item)[:160] for item in get("facts", [])),
    "evidence": sorted(_compact_text(item)[:160] for item in get("evidence", [])),
    "effect_status": get("effect_status"),
}
return _digest(payload)
```

这样既能判断结果是否重复，又不会让大段代码、日志或敏感原文进入长期 Trace。

### `progress_state_snapshot()` 和 `diff_progress()`

它们回答：“任务状态有没有真正变化？”重点比较：

```text
完成了哪些步骤
新增了哪些 evidence
unresolved 是否变化
当前步骤是否变化
真实副作用状态是否变化
```

不能把下面这些变化直接当成任务进展：

```text
action_ids_completed 增加     -> 只是系统记账
state_version 增加            -> 只是 checkpoint 版本变化
effect_status None->succeeded -> 第一次初始化字段
```

否则即使工具每次返回完全相同的结果，A-B-A 也会被错误地判定为持续推进。

### `ProgressTracker.evaluate()`

它把动作指纹、观察 digest 和状态差分合起来，按下面顺序判断：

```text
checkpoint replay                  -> checkpoint_replay
明确可重试的错误                  -> retryable_failure
明确失败但不可重试                -> no_progress
本轮第一次结构化观察              -> progress
结果或语义状态出现新变化          -> repeat_with_progress
A-B-A 且没有新状态                 -> oscillation
其他没有新证据的情况              -> no_progress
```

核心源码可以这样读：

```python
delta = diff_progress(before_state, after_state)
previous = self.history[-1] if self.history else None
same_action = bool(
    previous and previous["action_fingerprint"] == fingerprint
)
same_observation = bool(
    previous and previous["observation_digest"] == digest
)

if replayed:
    classification = "checkpoint_replay"
elif getattr(observation, "retryable", False):
    classification = "retryable_failure"
elif not getattr(observation, "ok", False):
    classification = "no_progress"
elif not previous:
    classification = "progress"
elif (not same_observation or delta.get("changed")) \\
        and (same_action or delta.get("changed")):
    classification = "repeat_with_progress"
```

### `loop_decision()`

它只产生调度建议，不执行工具：

```python
if classification in ("progress", "repeat_with_progress", "checkpoint_replay"):
    return "continue"
if classification == "retryable_failure":
    if retry_budget_remaining > 0:
        return "retry"
    return "alternative" if has_alternative else "pause"
if classification == "oscillation":
    return "replan" if has_alternative else "pause"
if streak >= max_no_progress:
    return "replan" if has_alternative else "pause"
return "alternative" if has_alternative else "pause"
```

把它做成纯函数的好处是：给定同样的分类、streak 和预算，就能稳定得到同样的决策，测试不需要真的调用模型。

### `_record_step_observation()`

它把工具结果的结构化部分写回当前计划步骤：

```python
def _record_step_observation(step, observation):
    if step is None or observation is None:
        return
    _append_unique(step.facts, observation.facts)
    _append_unique(step.evidence, observation.evidence)
    if observation.ok:
        return
    error_text = ""
    if observation.error is not None:
        error_text = observation.error.safe_message
    error_text = error_text or observation.summary or observation.content
    if error_text:
        _append_unique(step.errors, [_brief(error_text, 200)])
    if observation.retryable:
        step.retry_count += 1
    unresolved = observation.error_kind or "工具执行失败"
    _append_unique(step.unresolved, [unresolved + "：" + error_text])
```

白话说：失败不能只留在本轮聊天里。写进 `PlanStep` 后，Reflection 和 Replan 才知道这条路已经试过，不能换个“再次”就继续重复。

### `_record_progress_signal()` 和 `_drive()`

`_record_progress_signal()` 负责调用 Tracker，并把同一个结果写到 Trace 和事件：

```python
signal = tracker.evaluate(
    action,
    observation,
    before_state=before_state,
    after_state=after_state,
    replayed=replayed,
    retry_budget_remaining=retry_budget_remaining,
)
trace.append({
    "action": "progress_evaluated",
    "action_id": action.id,
    "operation_id": action.operation_id,
    **signal.to_dict(),
})
```

`_drive()` 才是实际的“想 -> 做 -> 看”循环。它的顺序是：

```text
模型 tool_call
  -> ToolAction
  -> Tool Runtime
  -> ToolObservation
  -> _record_step_observation()
  -> _record_progress_signal()
  -> 根据 signal.decision 继续/换路/停止
```

当决策是 `alternative`，它会给模型补一句明确约束：换参数、换工具或换路径，不要原样重复。决策是 `replan` 或 `pause` 时，它停止当前驱动，把控制权交给上层。

### `_replan()`

Replan 会把目标、步骤状态、错误、未解决项和 Reflection 的 missing 交给模型，然后过滤伪新路径：

```python
def normalized_goal(goal):
    value = str(goal or "").casefold()
    value = re.sub(
        r"(再次|重新|重复|再读|再查|继续|尝试|换一种方式)",
        "",
        value,
    )
    return re.sub(r"[\s，。！？、；：,.!?;:]+", "", value)
```

所以“再次读取 auth.py”和“重新读取 auth.py”不会被当成新计划。真正的新路径应该改变工具、参数、来源或前置条件。

## 0.5 典型场景应该怎么走

| 场景 | 分类 | 决策 |
|---|---|---|
| 分页参数和证据都变了 | `repeat_with_progress` | `continue` |
| 429 或文件锁，预算还有剩余 | `retryable_failure` | `retry` |
| 可重试预算用完 | `retryable_failure` | `alternative` 或 `pause` |
| A-B-A，没有新证据 | `oscillation` | `replan` 或 `pause` |
| checkpoint 已经保存过结果 | `checkpoint_replay` | `continue`，不再调用 Adapter |
| 写操作响应丢失 | 不把 unknown 当失败 | 等查询或用户确认 |
| acceptance criteria 找不到证据 | 不是 done | `blocked` |

## 0.6 已实现和未实现要分开

已经实现：动作规范化、观察摘要、语义状态差分、六类进度分类、`retry/alternative/replan/pause` 执行闭环、PlanStep 事实回写、验收标准阻塞、失败路径过滤和 Trace 事件。

还不能宣称完成：生产阈值的广泛轨迹校准、复杂语义 acceptance checker、跨运行失败路径知识库，以及外部系统 unknown 结果的自动确认。后续详细复盘和边界说明继续见本文后半部分。

## 0.7 推荐源码阅读顺序

1. `schemas/tool.py`：看动作和观察字段。
2. `schemas/progress.py`：看指纹、digest、状态差分和分类。
3. `schemas/plan.py`：看计划步骤和 Reflection。
4. `agent_loop.py::_record_step_observation()`：看结果如何回写计划。
5. `agent_loop.py::_record_progress_signal()`：看判断如何进入 Trace/事件。
6. `agent_loop.py::_drive()`：看完整的想、做、看循环。
7. `agent_loop.py::_replan()`：看失败路径如何约束下一版计划。
8. `test_loop_stability_behavior.py`：看测试如何证明这些行为。

## 先用人话说

文章讲的不是“Agent 调同一个工具两次就一定坏了”。例如搜索分页时工具名相同，但页码变了、证据增加了，这叫正常推进；接口限流后按规则重试，也可能是正常容错。

真正危险的是 Agent 看起来一直很忙，但任务没有更接近完成：没有新证据、没有新完成步骤、待办没有减少、阻塞原因没有变化，或者几个角色/步骤之间来回踢皮球。这叫无进展循环。

所以判断要看四层：

1. 做了什么：工具、参数、当前步骤和调用路径。
2. 得到了什么：成功/错误、结果摘要、关键字段和证据。
3. 状态变了什么：完成步骤、待办、证据、阻塞原因和副作用状态。
4. 还能花多少：步数、时间、Token、成本、重试次数和交接次数。

## 文章的完整思路

### 三个概念不能混

- 重复调用：同一工具和近似参数重复出现。
- 路径震荡：若干执行路径反复切换，例如搜索 -> 总结 -> 再搜索，或 A -> B -> A。
- 死循环：系统没有有效出口，在外部预算耗尽前无法自己停下。

重复调用只是现象，不是结论。结论必须建立在结果和状态没有推进之上。

### 运行中怎么检测

- 给工具动作做规范化指纹：参数键顺序、空白等表面差异不应制造新动作。
- 比较结果：文本看摘要/相似度，结构化工具看关键字段。
- 比较状态：步骤是否完成、待办是否减少、证据是否增加、阻塞是否变化。
- 记录调用图：发现环后，还要检查回到原节点时状态有没有变化。
- 加全局预算：预算是保险丝，不是根因诊断。

### 检测到以后怎么处理

- 网络抖动、限流、文件锁：有界重试和退避。
- 参数错误、权限问题、资源不存在：换参数、补信息/授权、换工具或询问用户；不能原样重试。
- 当前路径无进展：禁用已失败路径，尝试替代工具或 Replan。
- Replan 也不推进：回到最近 checkpoint，带上已完成结果、当前阻塞和已尝试路径。
- 到达风险/预算边界：暂停自动执行，把 checkpoint、已完成结果、卡点和选项交给用户。

## 对当前 Spark Harness 的映射

当前已经有：

- `agent_loop.py`：direct/react/plan、Reflection、Replan、预算和动作 guard。
- `schemas/tool.py`：ToolAction/ToolObservation，已有 `error_kind`、`retryable`、`facts`、`evidence` 和副作用字段。
- `run_state.py` / `checkpoint_store.py`：state version、pending action、已完成 action、operation_id 和恢复租约。
- `run_events.py` / `tracer.py`：标准事件、SSE 兼容映射、运行轨迹和预算记录。
- 现有测试：重复调用、Replan 去重、预算停止、checkpoint replay、可重试副作用和恢复路径已经有基础覆盖。

当前不足也很明确：

- `_same_call_twice()` 只比较相邻轮次的原始参数字符串，既没有参数规范化，也不看结果和状态。
- `MAX_SAME_CALL = 2` 是快速保险丝，不能识别“参数略变但结果完全没变化”的空转。
- `ToolObservation` 有结构化字段，但一般结果没有通用摘要哈希或证据增量协议。
- `PlanStep` 契约有完成标准、facts、evidence、unresolved、retry_count，兼容运行时的 `Step` 还没有持续填充这些字段。
- Replan 只过滤已完成步骤的相似目标，没有保存“已证明无效的路径”。
- Event/Trace 能记录过程，但没有统一的 progress verdict，所以很难按“临时错误、无进展、震荡、预算止损”统计。

## 最有价值的改造

不是再塞一个更大的最大步数，而是加一个可回放的 `ProgressSignal`：

```text
规范化动作
  + 观察摘要/错误类型
  + 语义状态前后快照
  = ProgressSignal
    -> 继续 / 有界重试 / 换路 / Replan / 询问 / 停止
```

它至少要能区分：

- `progress`：有新步骤、新证据或状态变化。
- `repeat_with_progress`：动作相似，但分页/游标/结果在推进。
- `retryable_failure`：错误可恢复，且没有超过 retry budget。
- `no_progress`：动作或参数变了，但结果、证据和任务状态没变。
- `oscillation`：路径回到旧节点，且中间没有产生新的可验证进展。
- `checkpoint_replay`：恢复时发现动作已经完成，不应算作新的失败。

## 建议的落地顺序

1. 新增进展信号契约和纯函数：动作指纹、观察摘要、状态 diff。
2. 接到 `_drive()`，保留现有 exact-repeat 作为最后保险丝。
3. 让错误分流只由一个 retry budget 控制，避免工具层、模型层、外层控制器叠加重试。
4. 将 facts/evidence/errors/unresolved/retry_count 写回 PlanStep，并把无效路径交给 Replan。
5. 增加 `progress_evaluated` / `loop_decision` 事件和 Trace 统计。
6. 用固定轨迹回放校准阈值，再决定是否改生产配置。

## 必须覆盖的回归场景

| 场景 | 预期 |
|---|---|
| 分页搜索，同工具但新页有新证据 | 继续，不得误杀 |
| 文件锁/限流的一次可重试失败 | 有界重试 |
| 相同不可重试失败 | 停止、换路或询问，不原样重试 |
| 搜索词不断变化但结果和状态不变 | 识别无进展 |
| A -> B -> A 且有新状态 | 允许继续 |
| A -> B -> A 且无新状态 | 识别震荡并止损 |
| checkpoint replay 已知结果 | 不重复副作用，也不当作循环失败 |

## 这篇文章对面试表达的帮助

可以这样回答：

> 我不会只用最大步数或相同工具调用次数判断死循环。调度层会记录规范化动作指纹、结构化 observation、任务状态差分和调用路径。相同动作但页码、证据或步骤状态在变化时属于正常推进；只有长期没有新证据、没有完成新子任务、没有缩小与完成标准的差距，才判定为无进展。临时错误走有界退避重试，参数/权限问题换参数或请求用户，路径无进展则换工具或从 checkpoint Replan，最后用步数、时间、Token 和风险预算止损，并把原因写入 Trace。

## 边界

这篇网页是面试/工程经验总结，不是当前项目的测试证据。它帮助我们补齐设计维度，但具体窗口、阈值和质量收益必须通过固定轨迹回放和现有回归验证后才能进入生产。

详细实施方案见：[[../plans/2026-09-28-loop-stability-harness-plan]]

## LLM 工具调用专题：对当前 Harness 的直接帮助

小林 Note 的工具调用专题不是用来重新设计 Agent Loop 和 Context 的，最有价值的是它把下一阶段 Tool Runtime 的边界讲清楚了。重点看三篇：

- [Function Calling](https://xiaolinnote.com/ai/tools/1_function_calling.html)：模型只负责决定，宿主负责校验和执行。
- [Tool Routing](https://xiaolinnote.com/ai/tools/17_tool_routing.html)：Skill 可以缩小候选集，但不能代替权限检查。
- [工具调用容错](https://xiaolinnote.com/ai/tools/18_tool_reliability.html)：先判断错误类别和副作用状态，再决定重试、换路、暂停还是结束。

### Function Calling 的工程含义

```text
模型 tool_calls
  -> ToolAction
  -> 宿主校验/授权/执行
  -> ToolObservation
  -> 通过 tool_call_id 回填模型
```

当前 Harness 已有 `ToolAction`、`ToolObservation`、`tool_call_id` 回填、结果截断、Checkpoint replay 和 `operation_id`。但 `_drive()` 目前仍直接调用 `tools.run_tool()`，没有经过统一的 Runtime；多个工具调用也还是串行执行。

### Tool Routing 的边界

当前正确的优先级不是马上做 Embedding 工具路由，而是先做确定性过滤：

1. Skill、产品、租户、用户角色、环境和当前任务状态。
2. `CapabilityRegistry` 给出工具的 kind、risk、approval、timeout、输出上限和幂等属性。
3. `ApprovalGate` 返回 allow、ask 或 deny。
4. 只有允许的 `ToolAction` 才进入 Runtime。

Skill 是流程和知识模块，不是安全边界；工具相似度只能用于召回候选，不能直接等于可执行。

### 工具容错的五阶段

下一阶段应把工具执行拆成：

```text
决策 -> 校验 -> 执行 -> 确认 -> 恢复
```

- JSON、工具名、必填参数错误：结构化反馈，不执行。
- 业务参数、资源状态或权限错误：修参数、换工具、询问或拒绝，不原样重试。
- 429、连接失败、部分 5xx：只有安全重放、剩余预算足够时才有界重试。
- 写操作超时或响应丢失：标记 `unknown`，先按稳定 `operation_id` 查询状态。
- 无法确认副作用结果：暂停并保留现场，不能盲目重做。

当前已有 `error_kind`、`retryable`、Checkpoint 和操作记录，但还缺统一的 `ToolError` 错误信封，至少要能表达：

```text
category / code / retryable / outcome / retry_after_ms / safe_message
```

模型只应看到脱敏后的 `safe_message` 和必要字段，原始异常留在受控 Trace。

## Tool Runtime 已完成；当前 Harness 的下一模块

Tool Runtime / Execution / Approval 已完成并成为当前执行边界；现在继续做 `Loop Stability P1：PlanStep / Reflection / Replan`。目标不是再加一个最大步数，而是让每一步能回答“是否完成、依据是什么、还缺什么”，并让失败路径成为下一次规划的约束。

Tool Runtime 的执行链仍然是：

```text
provider tool_calls
  -> ToolAction
  -> CapabilityRegistry.resolve
  -> Schema/业务/权限校验
  -> ApprovalGate
  -> ToolRuntime.execute
  -> ToolObservation / ToolError
  -> RunState / Checkpoint / Trace
```

Tool Runtime 已完成的顺序记录：

1. 新增 `tool_runtime.py`，包装现有 `tools.run_tool()`，保持 legacy 行为。
2. 把 `CapabilityRegistry` 和 `ApprovalGate` 接入真实执行路径。
3. 落实 Schema 校验、timeout、输出上限、取消传播和统一 retry budget。
4. 为副作用动作落实 `operation_id`、`unknown` 状态查询和恢复。
5. 已完成并行只读工具；更复杂的 Tool Routing 仍后置。

当前 P1 的落点：

1. 计划输出支持对象步骤和可选 `acceptance_criteria`，兼容旧字符串数组。
2. `ToolObservation.facts/evidence` 回写当前 `PlanStep`，失败写入 `errors/unresolved`，retryable failure 增加 `retry_count`。
3. 未满足显式验收标准的步骤标为 `blocked`，不能标为 `done`。
4. Reflection 将缺口、错误、证据写回步骤；Replan 过滤已完成、已失败和只换措辞的等价路径。

### 不应照搬的内容

- MCP 不必作为当前 Runtime 的前置模块，应作为远程工具适配器接入同一套 `ToolAction/ToolObservation`。
- “MCP 建立在 Function Calling 之上”是便于理解的简化，实际实现中两者应通过 Adapter 解耦。
- LLM 网关的密钥、配额、成本和多模型故障转移属于后续平台治理，不是当前 Harness 的下一步。

这部分结论已经补入实施方案：[[../plans/2026-09-28-loop-stability-harness-plan]]。

## Tool Runtime 实现问题清单

这部分记录实现时最容易反复争论、但会影响安全和可恢复性的关键问题。结论先固定下来，再进入代码。

### 1. Tool Runtime 到底负责什么？

结论：Tool Runtime 负责一次 `ToolAction` 的准备、校验、授权、执行和结果归一化；不负责 Agent 的整体状态迁移、计划生成或 Replan。

```text
Agent Loop：决定什么时候要做
Tool Runtime：决定这次动作能不能做、怎么做、结果是什么
RunState/Checkpoint：记录做到哪一步、暂停后从哪里恢复
```

原因：如果 Runtime 也修改 RunState，执行、审批和恢复会互相调用，发生问题时无法判断是工具失败还是状态迁移失败。

### 2. 为什么不能继续直接调用 `tools.run_tool()`？

当前 `tools.run_tool()` 兼容性很好，但它把未知工具、必填参数、写入守卫、函数异常都压成文本。它适合做旧 Adapter，不适合继续承担完整的 Runtime 职责。

Runtime 需要在调用函数前知道：工具是否存在、Skill 是否可见、能力是否被允许、是否需要审批、是否需要幂等键。调用后还要知道：是明确失败、可重试失败，还是副作用结果未知。

### 3. 参数校验放在哪里？

分两层：

- Runtime：JSON 是否合法、工具名是否存在、字段类型、必填字段、枚举和通用范围。
- 工具 Adapter：路径是否在工作区、文件是否存在、编辑目标是否唯一、业务状态是否允许操作。

模型提示词只能帮助模型填对参数，不能代替 Runtime 和 Adapter 的服务端校验。

### 4. 谁拥有重试权？

只能有一个统一 retry budget。

- Model Client 的网络超时重试，属于模型传输层。
- Tool Runtime 的 429、连接失败、部分 5xx 重试，属于工具动作层。
- Agent Loop 只消费重试结果，不再根据一段中文错误文本自行叠加重试。

否则模型层重试一次、工具层重试三次、Agent Loop 再重试三次，最终请求次数会失控。

### 5. 审批请求如何跨进程恢复？

`ApprovalGate` 可以负责生成 allow/ask/deny 决策，但不能只把 pending 请求存在内存里。ask 时必须把以下内容写入 checkpoint：

```text
pending_action
pending_approval_id
action fingerprint
operation_id
capability/tool schema version
```

恢复时要确认用户批准的仍然是同一个动作。如果工具名、参数、目标路径或风险版本发生变化，原批准不能复用。

### 6. `operation_id` 和 `action_id` 有什么区别？

- `action_id`：模型这一次提出的调用身份，用于 Trace 和消息关联。
- `operation_id`：一次逻辑副作用的身份，跨重试、重启和人工恢复保持稳定。

重试可以产生新的 `action_id` 或 attempt，但不能为同一个写操作生成新的 `operation_id`，否则幂等保护失效。

### 7. 写操作超时后怎么办？

不能把超时直接当成失败。请求可能已经到达下游并完成，只是响应没有回来。正确状态是 `unknown`：

```text
超时
  -> 保存 unknown
  -> 用 operation_id 查询状态
  -> 已成功：跳过重做
  -> 确认未执行：按策略重试
  -> 仍无法确认：暂停并人工处理
```

“exactly once”不是单靠 Harness 就能保证的，必须依赖下游幂等记录、状态查询或补偿机制。

### 8. timeout 是否真的能停止工具？

不能把 `future.result(timeout=...)` 当作取消执行。它通常只能停止等待，底层线程可能还在写文件、发请求或产生副作用。

第一阶段只对本地文件 Adapter 做有限的同步执行；远程或高风险 Adapter 必须提供合作式取消、请求级 deadline 或进程级隔离，Runtime 才能准确宣称“已取消”。

### 9. 原始工具结果是否全部写入 Trace？

不写。需要区分三种数据：

- 给模型：经过输出上限和安全过滤的 `ToolObservation.content`。
- 给用户：更短的摘要和执行状态。
- 给审计：脱敏参数、错误分类、哈希、耗时、审批人和 operation 状态。

原始结果可能包含路径、隐私或密钥，不能因为调试方便就全部进入长期 Trace。

### 10. 什么时候允许并行工具调用？

只有满足以下条件才允许自动并行：

- 只读；
- 自动批准；
- 互相没有数据依赖；
- 各自拥有独立 timeout、action_id 和 observation；
- 失败不会影响其他动作的副作用安全。

查询北京天气和上海天气可以并行；先查订单再取消订单不能并行；写入、发送、删除和外部调用默认串行。

### 11. MCP 要不要先做？

不要。先用现有本地函数把 Tool Runtime 的 Seam 验证清楚。MCP 后续作为第二个 Adapter 接入，如果接入 MCP 必须修改 Agent Loop，说明 Runtime 的抽象还不够深。

文章把 MCP 说成 Function Calling 之上的一层，是便于面试的简化。实现上应保持解耦：MCP 负责远程工具发现和通信，Function Calling 负责模型表达调用意图，Runtime 负责宿主执行治理。

### 12. 要不要马上做 Embedding Tool Routing？

不要。当前工具只有 7 个，先做确定性过滤：Skill、用户、租户、环境、风险和当前状态。Embedding 只能帮助召回候选，不能授予权限，也不能直接触发高风险动作。

### 13. strict 模式是否马上打开？

不马上全量打开。迁移顺序是：

```text
legacy 执行
  -> 记录 capability/approval shadow trace
  -> strict 只读验证
  -> strict 写入 ask + checkpoint
  -> 前端确认/恢复闭环
```

这样可以把 Runtime 接入、审批 UI 和恢复逻辑分开验证，避免一次变更同时破坏 Loop、UI 和文件副作用。

### 14. 实现完成怎么证明？

至少需要覆盖：未知工具、非法 JSON、Schema 错误、权限拒绝、审批前零调用、审批恢复、429 重试、不可重试错误、写操作超时、`unknown` 查询、相同 operation 恢复和长结果裁剪。

最重要的断言不是“返回了错误”，而是“错误发生前不该执行的工具确实没有执行”，以及“恢复后已完成的副作用没有执行第二次”。

## 最终实现判断

第一步只深化一个 Module：`Tool Runtime`。错误分类、Retry Policy 和 Approval/Resume 是它后面的策略与 Adapter，不要分别在 Agent Loop 里再造三套分支。

完整实施切片见：[[../plans/2026-09-28-loop-stability-harness-plan]]。

## Slice A 实际落地记录

第一阶段已经完成，默认仍然使用 `legacy`，所以旧的读写流程没有改变。

已落地：

- 新增 `tool_runtime.py`，把 Capability 解析、ApprovalGate 决策和旧 `tools.run_tool()` 收到同一个执行 Seam。
- `CapabilityRegistry.resolve()` 执行时也检查 Skill 可见性，不只在给模型的工具清单阶段过滤。
- `_drive()` 支持注入 Runtime，并在 Trace 中记录 execution decision、capability kind 和 risk。
- strict 写操作、未知能力和 Skill 不可见工具，在进入底层 Adapter 前就会被拦住。
- 新增 `test_tool_runtime.py`，验证执行、审批前零调用、Skill 拒绝和 Loop 兼容性。

已验证的回归：Tool Runtime 4/4、Capability 7/7、Approval 5/5、循环 A 组 116/116、工具 8/8、流式 57/57、RunState 8/8、Checkpoint 2/2、效果恢复 1/1。

在 Slice A 完成时仍没有解决：strict 审批暂停/恢复、结构化 `ToolError`、真实 timeout 和输出上限、统一 retry budget、`unknown` 副作用查询、并行只读工具。后续 Slice B-E 的实际结果见下文，不能把 Slice A 的接入误认为这些能力已经自动获得。

## Slice B-E 实际实现复盘

用户要求继续把方案落成代码后，Tool Runtime 的四个剩余切片已完成。默认策略仍是 `legacy`，strict 只在配置或调用方显式打开，避免已有读写流程突然改变。

### B：错误、Schema 和输出限制

新增 `ToolError` 错误信封，字段固定为 `category`、`code`、`retryable`、`outcome`、`retry_after_ms`、`safe_message`。`ToolObservation.error` 保存它，Trace 继续只放短摘要。Runtime 现在会在 Adapter 前检查 JSON 对象、必填字段、基础类型、枚举和范围；非法 JSON、类型错误和缺参都不会调用底层工具。

`Capability.max_output_tokens` 不再只是元数据。Runtime 按保守的 4 字符/token 估算先裁剪，原来的 `MAX_RESULT_CHARS` 作为兼容的第二层上限。strict 模式下，文件路径、内部异常和其他工具原始错误不会原样回填模型，只给 `safe_message`；legacy 保留旧文本，保证旧行为兼容。

### C：审批暂停和恢复

strict 写动作在工具 Adapter 前返回审批请求，checkpoint 保存：

```text
pending_action
pending_approval_id
action fingerprint
operation_id
```

恢复时会重新校验原动作指纹。批准后直接执行 checkpoint 里的原 `ToolAction`，模型不再重新猜工具名和参数；拒绝会生成 `outcome=not_started` 的结构化观察，底层 Adapter 调用次数为 0。审批 pending 不依赖 `ApprovalGate` 的内存字典，跨进程事实由 RunState/Checkpoint 持有。

### D：重试、幂等和未知结果

Runtime 以稳定 operation ID 为键维护 transient retry budget，默认最多 2 次。文件锁、429 等可恢复错误在额度内允许重试，额度用尽后变成 `retry_budget_exhausted`，模型不能无限原路尝试。

写/外部动作超时或响应丢失会进入 `unknown`，operation ledger 记录 `unknown`，RunState 保留 pending action。恢复时先读 operation 记录或请求用户确认“已完成/未完成”；不能把 timeout 当成失败后盲目再写。

这里有一个必须记住的工程边界：线程超时只能停止等待，不能杀死已经进入 Adapter 的线程。因此系统只对读动作把超时当作可恢复失败；有副作用动作固定按 unknown 处理。

### E：只读并行

同一轮的工具调用只有在同时满足 `read`、自动批准、当前没有已知依赖时才会进入 `ToolRuntime.execute_many()` 和 `_drive()` 的并行路径。写入、外部调用、需审批或无法证明独立的动作保持串行。每个动作仍有独立的 action ID、operation ID、超时和 observation，模型要等这一批观察结果都回填后才进入下一轮。

### 验收结果

- `test_tool_runtime.py`：12/12，覆盖校验、脱敏错误、输出裁剪、retry budget、timeout unknown、Runtime 并行、主循环并行、审批批准恢复和拒绝零调用。
- 关键回归：`pytest` 定向 43/43；循环 A 组 116/116；流式 57/57；Capability 7/7；Approval 5/5；工具场景 8/8。
- 默认行为仍是 legacy；strict 的纯 Python 调用也会强制启用 checkpoint，避免“能暂停但不能恢复”。

### 实现过程中固定的关键问答

1. **Runtime 的 Schema 校验会不会替代 Adapter？** 不会。Runtime 只做通用契约，Adapter 仍负责路径沙箱、文件存在性、唯一替换和业务约束。
2. **为什么 strict 写动作可能先审批、后报缺参？** 非法 JSON 仍会在审批前终止；对结构化但缺字段的写动作，先让用户看到将执行的风险动作，批准后做完整校验，始终不会调用 Adapter。
3. **审批批准后为什么不让模型重新生成一次？** 因为重新生成会改变参数、目标路径或 operation ID，批准对象就不再是用户看到的那件事。恢复必须直接执行原动作。
4. **为什么写超时不自动重试？** 响应丢失无法证明工具没有生效；同一文件再写一次可能产生重复副作用。先查询/确认，才能决定是否安全继续。
5. **MCP 和 Embedding Routing 是否被遗漏？** 没有。MCP 应作为后续远程 Adapter；Embedding 只能做候选召回，不能绕过 Capability 和 Approval。当前 7 个本地工具不值得先引入这两层复杂度。
6. **为什么并行只读不做全自动？** 因为“可并行”本身是安全策略，不是性能默认值。只有低风险、自动批准、无依赖动作才并行，其余回退串行。

### 当前模块之后

Tool Runtime 已经成为稳定执行边界，P0 的循环进展信号也已接入 `_drive()` 和 Trace。现在每个工具结果都可以用动作指纹、结构化结果 digest、语义状态差分和 `loop_decision` 解释：为什么继续、为什么把重复视为有进展、为什么识别为无进展或震荡。

## ProgressSignal P0 实现复盘

### 实现内容

- `schemas/progress.py` 提供规范化参数、动作指纹、结构化 observation digest、语义状态快照和 `diff_progress()`。
- `ProgressTracker` 在一次 `_drive()` 内维护有限历史，区分 `progress`、`repeat_with_progress`、`retryable_failure`、`no_progress`、`oscillation` 和 `checkpoint_replay`。
- `loop_decision()` 只生成调度提示：正常推进继续，临时错误在预算允许时重试，无进展走替代路径或 Replan，无法安全继续时暂停。它不执行工具，也不复制 Runtime 的 retry budget。
- `_drive()` 的串行、只读并行、审批恢复和 checkpoint replay 都会发出 `progress_evaluated` 与 `loop_decision`；事件与工具开始/结果共享 `action_id`，并附带有界 budget snapshot。
- exact-repeat 仍然保留为最后保险。相同动作若上一次产生了新结果，允许额外观察一次；相同结果再次出现时才进入旧的快速止损。

### 为什么不能只比较工具调用次数

同一个搜索工具可能因为页码、cursor 或后端数据变化而继续带来证据；不同参数也可能只是换了关键词但没有增加证据。当前信号先看结构化结果和任务状态差分，再把动作指纹作为重复/震荡的上下文，因此不会把合法分页直接判成死循环。

### 和 Tool Runtime 的边界

Tool Runtime 决定一次动作能否执行、是否需要审批、是否可重试以及结果是否 unknown；ProgressSignal 判断这次结果有没有让任务更接近完成。Runtime 的 retry budget 不能代替循环无进展检测，二者通过 `retryable`、`operation_id`、`ToolObservation` 和 Trace 相邻协作。

### 实现中的关键问答

1. **为什么 `state_version` 不直接代表进展？** `state_version` 服务 CAS、并发和恢复；每次保存 checkpoint 都可能递增，不能把持久化动作误判成任务推进。进展使用步骤状态、完成动作、证据、未解决项和副作用状态的语义差分。
2. **为什么 digest 不包含完整工具结果？** 工具结果可能包含路径、隐私和大段正文。信号只保留结构化字段、短摘要、文件效果和哈希，原文仍由当前上下文预算控制。
3. **checkpoint replay 算不算失败？** 不算。已完成动作的恢复重放既不能再次产生副作用，也不应让循环计数器误以为出现了新失败；它单独分类为 `checkpoint_replay`。
4. **`loop_decision=replan` 如何进入执行路径？** P0 先建立可回放证据；现在 `_drive()` 已把 `retry / alternative / replan / pause` 接成行为。P1 再把当前步骤的 acceptance/facts/evidence/unresolved 写回，并由上层 Replan 过滤已证明失败的路径。
5. **无进展阈值是否已经是生产结论？** 不是。当前保留 `MAX_SAME_CALL` 保险并使用确定性 streak；分页、限流、相同失败、伪变化和震荡五类轨迹仍需离线回放后再校准生产阈值。

### P0 验收

- `test_progress.py`：6/6；
- `test_run_events.py`：12/12；
- `test_tool_runtime.py`：12/12；
- 循环/状态/Checkpoint/恢复定向回归：80/80；
- `git diff --check`：通过。

全量 `pytest -q`：207 passed、3 failed、2 errors。两个 error 是既有自定义 fixture 缺失（`token`、`monkey_records`），三个 failure 是认证测试数据库已有邀请码/用户数据导致的污染；P0 相关定向回归没有失败。

### 行为闭环验收

`test_loop_stability_behavior.py` 已通过 12/12，覆盖上述 P0 场景以及 PlanStep observation 回写、retry_count/unresolved、acceptance criteria 阻塞和失败路径过滤。离线轨迹阈值校准仍未完成。

## Phase 60：行为级闭环与“我需要看懂多少”

### 先给用户的答案

不需要先看懂全部实现。助手负责把代码、测试和文档做完；用户只需要掌握三条判断：

1. 重复动作不自动等于死循环；有新证据就继续。
2. 系统版本、动作 ID、checkpoint 版本变化不自动等于业务进展；要看步骤、证据和未解决项。
3. 写操作超时不能直接重做，必须先确认外部结果。

方案文档中的行为验收表比逐行读代码更适合验收；想深入时再读 `test_loop_stability_behavior.py`，每个测试名就是一个真实场景。

### 这次真正接上的行为

- `retryable_failure`：从 Runtime 读取剩余 retry budget；预算内允许同一逻辑操作重试，exact-repeat guard 不会提前杀掉合法重试。
- `alternative`：在下一轮模型输入中明确要求换参数、换工具或换路径；不让模型在错误动作上原地重复。
- `oscillation` / `no_progress`：停止当前 `_drive()`，返回 `loop_replan` 或 `loop_pause`；公共 `run()` 保留这个停止原因并将 RunState 标为 failed。
- `checkpoint_replay`：继续使用已有观察，不进入 Adapter，因此恢复不会再次产生副作用。
- `unknown` 写结果：维持 `unknown_operation_result`，要求查询或人工确认。
- 并行只读动作：每个动作使用独立的状态快照，也消费同样的 loop decision。

### 重要修复：什么才算进展

第一次接入行为测试时发现，`RunStateController` 每执行一个动作都会增加 `action_ids_completed`，第一次观察还会把 `effect_status` 初始化成 `succeeded`。如果直接把这些变化当进展，A-B-A 即使每次返回同样的证据也会被误判为持续推进。

现在的规则是：

- `action_ids_completed` 继续保存，用于恢复去重和审计，但单独增长不构成语义进展；
- `effect_status=None -> succeeded` 是字段初始化，不构成新证据；
- 新 evidence、完成步骤、未解决项变化、当前子任务变化、真实副作用状态变化，才构成可解释进展。

### 行为测试与解决方式

| 测试场景 | 系统应做什么 | 通过证据 |
|---|---|---|
| 分页/游标改变，摘要也改变 | 继续 | `repeat_with_progress` |
| 临时锁/限流 | 有界重试 | `decision=retry`，Adapter 次数受预算限制 |
| 永久错误 | 提示换路，原路重复时熔断 | `loop_guidance` / `loop_detected` |
| A-B-A 无新证据 | 停止当前路径并交给 Replan | `oscillation` / `loop_replan` |
| 恢复重放 | 不重复调用 Adapter | `checkpoint_replay`，底层调用 0 次 |
| 写操作 timeout | 暂停确认 | `unknown_operation_result` |
| 连续无进展 | 达到 streak 后重规划 | `no_progress`、`streak=2`、`decision=replan` |

### 仍有边界的部分

这次已经完成 P1 的第一切片：`PlanStep` 的完成标准、facts/evidence/retry_count/unresolved 会持续回写，Replan 会过滤已证明失败或只换措辞的等价路径。`loop_replan` 仍不是完整的新计划，完整计划继续由上层 `Reflection -> decide_action -> _replan()` 产生。

仍未完成的是离线轨迹校准、跨运行失败路径知识库，以及复杂语义 acceptance criteria 的专用 checker。当前 acceptance criteria 只接受能在 result/facts/evidence 中直接匹配的标准，故意保持确定性。

### 本轮验收

- 行为测试：12/12；
- ProgressSignal：6/6；
- RunEvent：10/10；
- Tool Runtime：12/12；
- Agent Loop A 组：116/116。

全量 `pytest -q`：222 passed、3 failed、2 errors。剩余问题是两个自定义 pytest fixture 缺失和三个认证测试的持久化数据库状态污染，不属于本轮循环稳定性改动。

## Phase 63：Loop Stability P1 实现复盘

### 这次新增了什么

- 兼容运行时 `Step` 与持久化 `PlanStep` 对齐：`acceptance_criteria`、`facts`、`evidence`、`errors`、`unresolved`、`retry_count` 不再只是契约字段，而是会在执行中更新。
- 当前计划步骤通过 `ToolAction.step_id` 绑定到工具动作；`ToolObservation` 回来后，事实和证据写回该步骤，失败原因进入 `errors/unresolved`，可重试失败增加 `retry_count`。
- 计划 JSON 仍兼容 `{"steps": ["读取资料"]}`，也支持 `{"steps": [{"goal": "读取资料", "acceptance_criteria": ["资料.md:12"]}]}`。
- 显式验收标准不满足时，步骤是 `blocked`，不会因为模型输出了一段自然语言就变成 `done`。
- Replan 会带上失败步骤的错误和未解决项，并过滤完成、失败、阻塞步骤的等价目标；“再次读取”“重新读取”不算换路。

### 为什么这样实现

1. **为什么不把完整工具结果复制到步骤？** 步骤是长期状态和 checkpoint 内容，只保存可压缩结论；正文仍由当前上下文和 Trace 管理。
2. **为什么失败步骤要保留？** 失败不是噪声，而是下一次规划的约束；删除后模型会再次尝试同一条路。
3. **为什么 acceptance criteria 先做直接匹配？** 直接匹配可复现、可回放；让模型自由解释标准是否满足，会重新引入不可审计的完成幻觉。
4. **为什么 retry_count 不等于 Runtime retry budget？** Runtime 限制一次 operation 的执行次数；步骤计数描述计划语义上的失败经历，两者服务不同边界。
5. **为什么不立刻做跨运行失败路径数据库？** 需要先稳定 trace、工具参数和错误归因，否则很容易把偶然失败固化成错误知识。

### P1 验收

- `test_loop_stability_behavior.py`：12/12；
- `test_loop.py --only-a`：116/116；
- `test_run_state.py`：15/15；`test_progress.py`：6/6；`test_run_events.py`：13/13；`test_tool_runtime.py`：12/12。
- 全量 `pytest -q`：229 passed、3 failed、2 errors；新增 P1/P2 没有失败，剩余失败/错误是既有认证数据库污染和 pytest 直接运行缺少项目自定义 fixture。

### Trace 统计为什么要单独存字段

Trace 的 `detail` 只是给人看的短预览，最多截断到 200 字，不能把它当作机器统计协议。现在 `trace_events` 单独保存 `classification` 和 `decision`，旧数据库启动时自动迁移；`tracer.stats()` 可以稳定回答：最近发生了多少 `no_progress`、多少 `oscillation`、多少 `retryable_failure`，以及系统做了多少次 `retry`、`alternative`、`replan`、`pause`。

“进展分类”和“终止原因”仍然分开：前者描述某一次观察，后者描述整个 run 最终为何结束，例如 `loop_replan` 或 `budget_guard`。这能避免一次运行既出现过 `retryable_failure`，最后又正常 `done` 时被错误归为失败。

## P2：固定轨迹回放

新增 `eval_loop_stability.py`，固定回放五类场景：

- 分页：同一工具、页码变化、证据摘要变化，应是 `progress -> repeat_with_progress`。
- 临时错误：第一次 `retryable_failure`，下一次成功，应允许重试后继续。
- 永久错误：相同不可重试错误连续出现，应进入 `no_progress`，不能无限原路执行。
- 伪变化：关键词每次变，但结果不变，应是 `progress -> no_progress -> no_progress`，不能被参数变化欺骗。
- 震荡：A-B-A 且没有状态变化，应识别 `oscillation` 并建议 `replan`。

这套回放是回归基线，不是生产调参器。当前 5/5 轨迹命中预期，结果明确写入 `threshold_calibration=not_claimed`。只有接入真实 Trace、标注误杀和漏放后，才有资格讨论 `MAX_SAME_CALL` 或无进展窗口的阈值调整。

## 真实 Trace 复核入口

现在 eval_loop_stability.py --real --limit 50 --write-real 可以读取真实 Trace，输出动作/工具、分类、决策、streak 和 stopped_by 的紧凑摘要。人工标注使用 expected_outcome、false_positive、false_negative、review_status、review_note 五个字段。

旧 Trace 如果有工具调用但没有 progress_evaluated/loop_decision，会被标成 missing_signal，不能误报为 no_progress。本次最近 5 条真实 Trace 的结果是 0 条有分类、5 条需要复核，说明的是历史观测覆盖不足，不是系统已经证明没有循环问题。详细报告见 44-真实Trace循环稳定性评测实践。

trace_events.streak 现在是独立字段；机器统计不再依赖最多 200 字的 detail 预览。真实 Trace 报告仍然不自动调整生产阈值。

## 本轮问题台账

### LOOP-001：状态记账被误判为任务进展

- 现象：带 `RunStateController` 的 A-B-A 路径没有及时触发 `oscillation`，会多执行一轮模型调用。
- 证据：`state_delta` 中只有 `action_ids_completed_added` 和首次 `effect_status_changed`，工具摘要和证据完全相同。
- 根因：进度判断把恢复/审计字段和业务语义字段混在了 `changed` 中。
- 解决：动作完成 ID 仍保留，但不单独置 `changed=True`；首次成功状态初始化也不算进展。
- 测试：`test_public_run_preserves_loop_stop_reason_instead_of_reporting_done`、`test_oscillation_stops_driver_for_replan_without_fourth_tool_call`。

### LOOP-002：合法重试被 exact-repeat 保险丝提前拦截

- 现象：第一次工具锁错误后，模型按原动作重试，旧 guard 在第二次 Adapter 调用前直接 `loop_detected`。
- 根因：guard 只看上一轮分类是否为普通 progress，没有把 `retryable_failure` 纳入合法重试窗口。
- 解决：在 Runtime retry budget 尚未耗尽时允许一次原路观察；预算耗尽后仍由结构化错误和保险丝止损。
- 测试：`test_retryable_failure_retries_within_runtime_budget_then_succeeds`。
