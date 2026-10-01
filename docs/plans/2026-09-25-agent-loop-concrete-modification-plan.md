---
title: Agent Loop 具体修改方案
date: 2026-09-25
status: ready-for-implementation
scope: agent_loop
strategy: compatible-vertical-slices
---

# Agent Loop 具体修改方案

## 1. 改造目标

保留当前 `direct / react / plan`、Reflection、Replan 和公开 `run()` 返回格式，不重写主循环。通过 7 个可以独立测试、独立停止的代码切片，把当前实现逐步升级为：

```text
RunRequest
  -> ModeDecision
  -> RunState
  -> PromptContextPack
  -> model decision
  -> ToolAction
  -> ToolRuntime
  -> ToolObservation
  -> RunEvent
  -> ReflectionVerdict
  -> checkpoint / finish
```

核心原则：

1. 先增加结构化信息，再删除旧字符串判断。
2. 每一步保留兼容 Adapter，旧测试必须继续通过。
3. `agent_loop.py` 只负责编排，不继续吸收执行、持久化和上下文压缩细节。
4. 每个切片完成后停止，运行确定性测试，等待下一步指示。

## 2. 当前问题与目标 Module

| 当前问题 | 当前位置 | 目标 Module | 深化后的 Interface |
|---|---|---|---|
| 工具结果是字符串，错误依赖关键词判断 | `agent_loop._drive()`、`tools.run_tool()` | Tool Execution | `execute(action) -> ToolObservation` |
| 状态是运行期 dataclass，不能可靠恢复 | `AgentState` | Run State | `snapshot()` / `restore()` / `apply(event)` |
| trace 和 SSE 各自拼字典 | `tracer.py`、`agent_stream.py` | Run Events | `emit(RunEvent)` |
| 历史和工具结果按字符临时裁剪 | `_history_block()`、`_trim()` | Prompt Context | `build(request) -> PromptContextPack` |
| 工具风险、审批、超时分散 | `tools.py`、预留 guard | Capability Registry | `resolve(name, policy) -> Capability` |
| Reflection 只有 enough/reason/missing | `_reflect()` | Quality Gate | `evaluate(state) -> ReflectionVerdict` |
| Session 只能恢复聊天，不能恢复任务 | `session_store.py` | Checkpoint Store | `save_run()` / `load_run()` |

## 3. 切片 1：ToolAction / ToolObservation

### 3.1 目标

让模型提出的工具调用和实际执行结果成为稳定契约。这个切片不改变工具实际行为，不改变 `run()` 返回字段，也不增加数据库。

### 3.2 修改文件

- `schemas/tool.py`
- `schemas/__init__.py`
- `contracts.py`
- `agent_loop.py`
- `test_contracts.py`
- `test_loop.py`

### 3.3 新增契约

在 `schemas/tool.py` 增加：

```python
class ToolAction(ContractModel):
    id: str
    name: str
    args: dict[str, Any] = Field(default_factory=dict)
    step_id: int | None = None
    risk: Literal["low", "medium", "high"] = "low"


class ToolObservation(ContractModel):
    action_id: str
    tool: str
    ok: bool
    content: str = ""
    summary: str = ""
    error_kind: str | None = None
    retryable: bool = False
    facts: list[str] = Field(default_factory=list)
    evidence: list[str] = Field(default_factory=list)
    files_changed: list[str] = Field(default_factory=list)
    duration_seconds: float = 0.0
    truncated: bool = False
```

保留现有 `ToolCall` 和 `ToolResult`，它们仍是外部兼容契约。第一版不删除。

### 3.4 新增纯函数

在 `agent_loop.py` 先增加两个纯函数，暂不创建新文件：

```python
def _tool_action_from_call(call, step_id=None) -> ToolAction:
    ...

def _observation_from_result(action, result, *, seconds=0.0) -> ToolObservation:
    ...
```

规则：

- 非法 JSON 参数生成 `ok=False`、`error_kind="invalid_arguments"` 的 Observation。
- `tools.run_tool()` 抛出或返回工具错误时，统一成 `tool_error`。
- 路径越界、缺参等确定性错误默认 `retryable=False`。
- 文件锁、临时连接失败等可恢复错误才标记 `retryable=True`。
- 超长结果在 Observation 中设置 `truncated=True`，同时保留 `summary`。
- 传回模型的 tool message 继续使用 `observation.content`，保持消息格式不变。

### 3.5 `_drive()` 修改方式

将当前：

```python
args = json.loads(raw_args)
result = tools.run_tool(name, args)
messages.append({"role": "tool", "content": result})
```

改为：

```python
action = _tool_action_from_call(call, step_id=...)
observation = _execute_tool_action(action)
messages.append({
    "role": "tool",
    "tool_call_id": action.id,
    "content": observation.content,
})
```

`_execute_tool_action()` 第一版仍内部调用 `tools.run_tool()`，只是集中处理异常、裁剪和归一化。后续切片再把它迁移到 Tool Runtime。

### 3.6 Trace 兼容

旧 trace 字段保持：

```python
{"action": "tool", "tool": ..., "args": ..., "result_preview": ...}
```

新增但不要求旧调用方使用：

```python
{
    "action_id": observation.action_id,
    "ok": observation.ok,
    "error_kind": observation.error_kind,
    "retryable": observation.retryable,
    "truncated": observation.truncated,
}
```

### 3.7 测试

`test_contracts.py` 新增：

- ToolAction 缺 `id/name` 被拒绝。
- risk 非法值被拒绝。
- ToolObservation 可 JSON 序列化。
- facts/evidence/files_changed 使用独立默认列表。

`test_loop.py` 新增：

- 合法工具调用生成成功 Observation。
- 非法参数 JSON 不崩溃，生成 `invalid_arguments`。
- 工具错误生成失败 Observation。
- 长结果设置 truncated，模型仍收到裁剪后正文。
- 旧 `tool_trace` 字段保持不变。

### 3.8 完成标准

- `test_contracts.py` 全绿。
- `test_loop.py --only-a` 全绿。
- `test_stream.py` 全绿。
- `run()` 返回结构没有删除字段。
- 真实模型未启动时明确只报告确定性测试。

## 4. 切片 2：统一 RunEvent

### 4.1 目标

让 trace、SSE 和测试使用同一种事件协议，避免每个位置自行拼字典。

### 4.2 修改文件

- 新增 `schemas/event.py`
- `schemas/__init__.py`、`contracts.py`
- 新增 `run_events.py`
- `agent_loop.py`
- `agent_stream.py`
- `tracer.py`
- `test_stream.py`
- 新增 `test_run_events.py`

### 4.3 契约

```python
class RunEvent(ContractModel):
    type: Literal[
        "run_started", "mode_decided",
        "plan_created", "plan_changed",
        "action_requested", "observation_received",
        "reflection_verdict", "approval_requested",
        "checkpoint_saved", "run_finished", "run_failed",
    ]
    sequence: int = Field(ge=1)
    trace_id: str
    run_id: str
    step_id: int | None = None
    action_id: str | None = None
    payload: dict[str, Any] = Field(default_factory=dict)
    tokens: int = 0
    duration_seconds: float = 0.0
```

`run_events.py` 提供一个深 Module：

```python
class EventSink:
    def emit(self, event_type, **payload) -> RunEvent: ...
    def events(self) -> list[RunEvent]: ...
```

它负责 sequence、trace/run id、旧 SSE 映射和旁路错误隔离。调用者不用知道事件序号和序列化细节。

### 4.4 兼容策略

- `run(emit=...)` 参数继续保留。
- EventSink 把标准事件映射成现有前端认识的 `status / action / tool_start / tool_result / reflect / replan / delta`。
- `tracer.record_trace()` 第一阶段同时接受旧 trace item 和 RunEvent。
- 前端 API 类型暂不强制一次性迁移。

### 4.5 测试

- sequence 从 1 单调递增。
- tool action 和 observation 有相同 action_id。
- trace 与 SSE 的事件顺序一致。
- emit 回调异常不破坏主循环，记录旁路警告。
- 旧前端事件名称继续出现。

## 5. 切片 3：结构化 PlanStep 与 ReflectionVerdict

### 5.1 目标

把当前 `Step.result/reflection` 字符串升级成可判断、可压缩、可重规划的状态。

### 5.2 修改文件

- 新增 `schemas/plan.py`
- `contracts.py`、`schemas/__init__.py`
- `agent_loop.py`
- `test_contracts.py`
- `test_loop.py`

### 5.3 契约

```python
class PlanStep(ContractModel):
    id: int
    goal: str
    status: Literal["pending", "running", "done", "failed", "blocked"] = "pending"
    depends_on: list[int] = Field(default_factory=list)
    acceptance_criteria: list[str] = Field(default_factory=list)
    summary: str = ""
    facts: list[str] = Field(default_factory=list)
    evidence: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    unresolved: list[str] = Field(default_factory=list)
    retry_count: int = 0
    plan_version: int = 1
```

```python
class ReflectionVerdict(ContractModel):
    enough: bool | None
    reason: str = ""
    missing: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    evidence: list[str] = Field(default_factory=list)
    next_action: Literal["finish", "retry", "replan", "ask_user", "unknown"] = "unknown"
    confidence: Literal["low", "medium", "high"] = "medium"
```

### 5.4 迁移方法

- 暂时保留当前 `Step` dataclass，增加 `to_plan_step()` / `from_plan_step()` Adapter。
- `_reflect()` 同时解析旧 JSON 和新 JSON。旧 `missing` 字符串转换为单元素列表。
- `decide_action()` 优先读 `next_action`；缺失时继续使用旧 enough 逻辑。
- `_carried_context()` 改为只读取 `summary/facts/evidence/errors/unresolved`，不带完整 `result`。

### 5.5 Replan 闸门

只有下列 trigger 才允许 Replan：

- `missing_evidence`
- `precondition_failed`
- `new_fact_changes_plan`
- `blocked_needs_alternative`
- `user_constraint_changed`

新增步骤必须覆盖至少一个明确 missing 项，并且不能与已完成 goal 规范化后重复。

### 5.6 测试

- 旧 Reflection JSON 可解析。
- 新 Reflection JSON 可解析。
- `next_action=finish` 不进入 Replan。
- missing 为空且没有 trigger 时禁止 Replan。
- 新步骤重复已完成步骤时被过滤。
- carried context 不包含完整长结果。

## 6. 切片 4：PromptContextPack 与压缩

### 6.1 目标

把 system、history、skill、retrieval、tool result、step state 和 output reserve 分开预算。

### 6.2 修改文件

- 新增 `schemas/context.py`
- 新增 `prompt_context.py`
- `agent_loop.py`
- `budget.py`
- `runtime_context.py`
- 新增 `test_prompt_context.py`
- `test_runtime_context.py`

### 6.3 不复用 Retrieval ContextPack

`schemas/retrieval.py::ContextPack` 只表示检索片段。为了避免 Interface 语义混乱，新增 `PromptContextPack`：

```python
class ContextSection(ContractModel):
    name: str
    messages: list[dict[str, Any]] = Field(default_factory=list)
    estimated_tokens: int = 0
    original_tokens: int = 0
    truncated: bool = False

class PromptContextPack(ContractModel):
    sections: list[ContextSection]
    output_reserve: int
    total_estimated_tokens: int
    compression_actions: list[str] = Field(default_factory=list)
```

### 6.4 Module Interface

```python
class PromptContextBuilder:
    def build(
        self,
        *,
        system, goal, history, skill, retrieval, observations, step_state, ledger
    ) -> PromptContextPack:
        ...

    def to_messages(self, pack: PromptContextPack) -> list[dict]:
        ...
```

Builder 内部负责估算、分配、裁剪和压缩报告；`agent_loop.py` 不再知道各段具体限额。

### 6.5 第一版估算

第一版使用统一保守估算器：

```python
estimate_tokens(text)
```

要求全项目只通过这一个入口估算。未来接 tokenizer 时不改调用方。禁止一部分按字符、一部分按 token。

### 6.6 压缩顺序

1. 永不删除：system、安全策略、goal、当前 step。
2. 保留：最近失败 Observation、路径/行号证据、未解决项。
3. 压缩：旧历史为稳定摘要 + 最近对话。
4. 去重：重复成功 Observation。
5. 裁剪：较早成功结果正文，只保留 summary/facts。
6. 仍超限：返回明确 `truncated` 和 compression event，不静默丢弃。

### 6.7 测试

- 最近单条消息超过预算时不会导致整个 history 为空。
- 中文、英文、JSON 和代码都使用同一估算入口。
- 压缩后仍包含 goal/current step。
- 最后错误、路径和证据不会先于旧成功结果被删除。
- BudgetLedger 各 category 之和与 pack 一致。

## 7. 切片 5：RunState 与 Checkpoint

### 7.1 目标

支持进程中断、ASK_USER/审批暂停和恢复，不重复不可逆操作。

### 7.2 修改文件

- 新增 `schemas/state.py`
- 新增 `run_state.py`
- 新增 `checkpoint_store.py`
- `runtime_context.py`
- `session_store.py`
- `agent_loop.py`
- 新增 `test_run_state.py`
- 新增 `test_checkpoint_store.py`

### 7.3 RunState

```python
class RunState(ContractModel):
    run_id: str
    session_id: str = ""
    status: Literal["running", "paused", "completed", "failed"]
    goal: str
    mode_decision: ModeDecision
    plan_version: int = 0
    steps: list[PlanStep] = Field(default_factory=list)
    current_step_id: int | None = None
    pending_action: ToolAction | None = None
    pending_approval_id: str | None = None
    last_observation: ToolObservation | None = None
    last_reflection: ReflectionVerdict | None = None
    action_ids_completed: list[str] = Field(default_factory=list)
    budget_snapshot: dict[str, Any] = Field(default_factory=dict)
```

`run_state.py` 负责状态迁移，不让 `agent_loop.py` 随意改字典：

```python
state.start_step(id)
state.record_observation(obs)
state.pause(reason)
state.complete()
```

### 7.4 数据库

新增 `run_checkpoints` 表，不污染 `messages`：

```sql
CREATE TABLE run_checkpoints (
    run_id TEXT PRIMARY KEY,
    session_id TEXT,
    version INTEGER NOT NULL,
    status TEXT NOT NULL,
    state_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
```

接口：

```python
save_checkpoint(state)
load_checkpoint(run_id)
delete_checkpoint(run_id)
```

### 7.5 恢复安全

- `action_ids_completed` 中的 Action 不重新执行。
- pending write/execute Action 恢复后必须重新检查审批状态。
- schema version 不兼容时拒绝恢复，保留原始快照。
- checkpoint 写失败不应让正在执行的只读请求崩溃；但在不可逆写操作前保存失败必须停止。

### 7.6 测试

- JSON round-trip 后状态一致。
- 从第二个 step 恢复，不执行第一个 step。
- 已完成写 Action 不重复。
- pending approval 恢复后进入 ASK_USER。
- checkpoint 版本不兼容有明确错误。

## 8. 切片 6：Capability Registry 与 ApprovalGate

### 8.1 目标

把工具说明、执行 Adapter、风险和审批从 `agent_loop.py` 移出。

### 8.2 修改文件

- 扩展 `schemas/tool.py`
- 新增 `capability_registry.py`
- 新增 `tool_runtime.py`
- 新增 `approval_gate.py`
- `tools.py`
- `schemas/approval.py`
- `agent_loop.py`
- 新增 `test_capability_registry.py`
- 新增 `test_approval_gate.py`

### 8.3 Capability

```python
class Capability(ContractModel):
    spec: ToolSpec
    kind: Literal["read", "write", "execute", "external"]
    risk: Literal["low", "medium", "high"]
    approval: Literal["auto", "ask", "deny"]
    timeout_seconds: int = 30
    max_output_tokens: int = 1000
    idempotent: bool = True
```

Registry Interface：

```python
registry.list_for(skill, policy)
registry.resolve(name, policy)
```

Tool Runtime Interface：

```python
runtime.execute(action, capability, context) -> ToolObservation
```

ApprovalGate Interface：

```python
gate.check(action, capability, context) -> ApprovalRequest | None
gate.resolve(decision)
```

### 8.4 默认政策

- read：low + auto。
- workspace 内可回滚写入：medium + ask。
- 命令执行：medium/high + ask，必须 timeout 和输出上限。
- 网络、权限、递归删除、workspace 外写入：deny。
- 恢复/重放必须使用 idempotency key。

### 8.5 测试

- read 自动执行。
- write 返回 ApprovalRequest，未允许前不执行。
- deny 工具即使模型请求也不执行。
- 相同 idempotency key 不重复写。
- skill 只能看到被授权的最小工具集合。

## 9. 切片 7：轨迹回放与评测

### 9.1 目标

证明改造真正提升可靠性，而不是只增加 Module 数量。

### 9.2 修改文件

- 新增 `trajectory.py`
- `tracer.py`
- `eval_runner.py`
- `eval_tasks.py`
- 新增 `test_trajectory.py`

### 9.3 评测组合

同一任务分别运行：

1. `react_only`
2. `plan_react_no_reflection`
3. `plan_react_final_reflection`

记录：

- 是否完成关键要求。
- evidence 覆盖率。
- 工具错误率与重复调用率。
- Action 数、Reflection 数、Replan 数。
- token、耗时、人工介入。
- checkpoint 恢复是否重复副作用。

### 9.4 进入下一阶段的门槛

- Reflection 只有在固定任务集质量提升且成本可接受时才默认开启。
- DAG/并行只有在只读多步骤任务端到端耗时有稳定收益时进入。
- Multi-Agent 只有单 Agent 出现明确的上下文隔离瓶颈，且结构化步骤/ContextPack 仍不足时考虑。

## 10. 完整实施顺序

| 顺序 | 切片 | 预计主要改动 | 风险 | 完成后立即可见的效果 |
|---:|---|---|---|---|
| 1 | ToolAction/Observation | 契约 + `_drive()` 归一化 | 低 | 工具错误、重试和裁剪变得可测试 |
| 2 | RunEvent | trace/SSE 统一 | 低到中 | UI、trace、测试看到同一执行轨迹 |
| 3 | PlanStep/Verdict | 结构化计划与反思 | 中 | Replan 不再靠模糊文本触发 |
| 4 | PromptContextPack | 上下文构造迁出 Loop | 中 | 超长历史和工具结果可控、可观测 |
| 5 | RunState/Checkpoint | 状态持久化 | 中到高 | ASK_USER/中断后可安全恢复 |
| 6 | Capability/Approval | 执行权限 seam | 中 | 写入、命令、外部工具有一致安全策略 |
| 7 | Trajectory Eval | 回放与 A/B | 低 | 能用数据决定 Reflection、DAG、多 Agent |

## 11. 每个切片的固定测试命令

在 Windows CMD 中先进入目录：

```bat
cd /d E:\workbuddy\2026-09-14-10-19-37\spark-assistant
```

运行：

```bat
python -X utf8 test_contracts.py
python -X utf8 test_runtime_context.py
python -X utf8 test_loop.py --only-a
python -X utf8 test_stream.py
python -X utf8 test_tools.py
python -X utf8 -m py_compile agent_loop.py runtime_context.py budget.py tracer.py
git diff --check
```

真实模型测试单独运行：

```bat
python -X utf8 test_loop.py
```

模型服务未启动时，B 组跳过是环境状态，不算真实集成通过。

## 12. 第一轮实际开发范围

第一轮只实现切片 1，不同时做事件流和 checkpoint。预计改动：

- 新增 2 个契约。
- 新增 3 个工具归一化纯函数。
- 替换 `_drive()` 内一处工具执行路径。
- 增加约 10 个确定性断言。
- 不新增数据库表。
- 不改变 API、SSE 和 Web 前端。

完成后停下汇报：改了什么、哪些测试通过、有哪些边界尚未覆盖，再由用户决定是否开始切片 2。

