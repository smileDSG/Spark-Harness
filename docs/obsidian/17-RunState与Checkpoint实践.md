---
title: RunState 与 Checkpoint 实践
date: 2026-09-25
tags:
  - agent-loop
  - run-state
  - checkpoint
  - recovery
  - sqlite
  - implementation
  - internship
---

# RunState 与 Checkpoint 实践

> 一句话说明：把只存在于 Python 内存里的 Agent 执行进度变成可序列化、可持久化、可恢复的运行状态，让 ASK_USER 和进程中断后能够继续未完成步骤，并用 action_id 避免重复执行已完成动作。

## 0. 先看懂：RunState 和聊天历史不是一回事

聊天历史回答“之前聊过什么”；RunState 回答“这个任务执行到哪了”。如果用户在审批后刷新页面，系统不能重新猜一次工具动作，而要从保存的状态继续。

```text
AgentState（内存中运行）
    -> RunState（可序列化快照）
    -> CheckpointStore（SQLite 持久化）
    -> 恢复时校验版本、租约和动作身份
```

### 0.1 字段设计：为什么需要这些状态

| 字段 | 谁写入 | 谁使用 | 为什么需要 | 没有它会怎样 |
|---|---|---|---|---|
| `run_id` | `run()` | Checkpoint、HTTP | 标识一次运行 | 无法恢复指定任务 |
| `session_id` | API/Loop | 权限和恢复查询 | 绑定会话边界 | 可能跨会话读取状态 |
| `state_version` | Controller/Store | CAS 保存 | 防止旧请求覆盖新状态 | 并发恢复会互相覆盖 |
| `status` | Controller | API、UI、恢复逻辑 | 区分 running/paused/completed/failed | 前端不知道能否继续 |
| `phase` | Controller | 观测和恢复 | 知道卡在规划、执行还是等待确认 | 只能看到“失败”大类 |
| `steps` | Loop | Replan、UI | 保存计划和完成证据 | 恢复后会重新规划 |
| `pending_action` | Loop | 审批/副作用恢复 | 保存尚未完成或待确认的动作 | 审批后无法执行原动作 |
| `pending_approval_id` | Approval | 恢复入口 | 关联用户批准请求 | 任意回答都可能误批准 |
| `last_observation` | Runtime | 恢复和 Loop | 复用已完成结果 | checkpoint replay 会重复调用工具 |
| `action_ids_completed` | Controller | 去重、审计 | 记录已执行动作 | 可能重复执行已完成动作 |

### 0.2 函数怎么配合

```text
RunStateController.begin_action()
    -> 登记动作并检查是否已经完成
record_observation()
    -> 保存工具结果并标记完成动作
pause()/resume()
    -> 控制暂停和恢复状态
CheckpointStore.save_checkpoint()
    -> 通过 expected_state_version 做 CAS 保存
run()
    -> 恢复 pending action、审批和 unknown effect
```

核心约束：

源码示例：

```python
if saved_run.pending_approval_fingerprint != action_fingerprint(pending_action):
    raise CheckpointError("审批 checkpoint 的动作指纹不一致，不能复用批准")
```

白话解释：用户批准的是“给 A 文件追加这段内容”，恢复时如果参数已经变成 B 文件，旧批准不能继续使用。

### 0.3 最后得到什么效果

```text
修改前：刷新页面 -> 新建 AgentState -> 重新猜动作
修改后：读取 RunState -> 校验版本和动作 -> 继续原运行
```

它可以避免已完成动作重复执行，但不能凭本地状态保证分布式 exactly-once。外部写操作超时仍需要 operation_id 查询或用户确认。

## 1. 有什么问题

### 1.1 Session 历史不是运行状态

原来的 `session_store.py` 保存用户和助手的对话正文，可以让模型记住“聊过什么”，但不能回答：

- 原计划有几步；
- 哪些步骤已经完成；
- 当前执行到哪一步；
- 上一个工具动作是否已经执行；
- Agent 为什么暂停；
- 恢复时应继续还是重新规划。

因此聊天历史解决的是跨请求记忆，Checkpoint 解决的是执行恢复，二者不能混用。

### 1.2 `run()` 每次都会重新创建 AgentState

旧流程每次进入 `agent_loop.run()` 都重新执行：

```text
选择模式 -> 创建 AgentState -> 规划 -> 执行 -> 反思 -> 汇总
```

如果 ASK_USER 后用户补充信息，或者程序在第 2 步中断，下一次请求无法知道第 1 步已经完成，容易重新规划、重复读取，甚至重复写入。

### 1.3 ASK_USER 只是返回文字，没有真正暂停点

旧实现能返回 `stopped_by=ask_user`，但没有把运行状态保存下来。前端收到用户回答后只会发起一个新请求，而不是恢复同一个运行。

### 1.4 重复写操作的风险高于重复读取

重复读取通常只浪费时间和 token；重复执行 `write_note`、`edit_file`、`append_file` 可能产生重复内容或不可逆修改。恢复机制必须知道哪些 action 已经完成，并在高风险动作前先保存状态。

### 1.5 不能宣称已经实现严格 exactly-once

仍然存在经典崩溃窗口：

```text
外部写操作成功
    ↓
程序在 completed checkpoint 落盘前崩溃
```

此时只靠本地状态无法百分之百判断外部副作用是否成功。因此本轮目标是“正常暂停恢复 + 已确认完成动作去重 + 写前保护”，不是完整分布式 exactly-once。

## 2. 用什么思路

采用“状态契约、状态迁移、独立存储、恢复 Adapter、动作幂等线索”五层结构：

```text
AgentState（当前 Loop 兼容结构）
        |
        | Adapter
        v
RunState（可序列化恢复状态）
        |
        v
RunStateController（受控迁移）
        |
        v
CheckpointStore（SQLite）
        |
        v
HTTP / SSE / Web 恢复协议
```

核心原则：

1. checkpoint 保存结论状态，不保存完整模型上下文；
2. 聊天消息和运行状态使用不同数据库表；
3. 恢复沿用原 `run_id`；
4. `done` 步骤不重新进入执行队列；
5. 已完成 `action_id` 不重复调用工具；
6. 高风险动作执行前必须成功保存 pending checkpoint；
7. 旧 `run()` 调用方式继续可用，恢复能力通过可选参数接入；
8. 版本不兼容时拒绝恢复，不静默猜测旧结构。

## 3. 怎么解决

### 3.1 RunState 契约

新增 `schemas/state.py`：

```python
class RunState(ContractModel):
    run_id: str
    session_id: str = ""
    status: Literal["running", "paused", "completed", "failed"]
    goal: str
    mode_decision: ModeDecision
    plan_version: int
    steps: list[PlanStep]
    current_step_id: int | None
    pending_action: ToolAction | None
    pending_approval_id: str | None
    last_observation: ToolObservation | None
    last_reflection: ReflectionVerdict | None
    action_ids_completed: list[str]
    budget_snapshot: dict
    pause_reason: str
    pending_user_question: str | None
```

这里特意分开：

- `pause_reason`：为什么暂停，例如进程中断、等待输入；
- `pending_user_question`：确实需要展示给用户的问题。

否则普通进程中断恢复时可能被误判成 ASK_USER。

### 3.2 受控状态迁移

新增 `run_state.py::RunStateController`，集中维护：

```python
should_execute(action)
begin_action(action)
record_observation(observation)
pause(reason, pending_user_question=...)
resume()
complete()
fail(reason)
```

`record_observation()` 会：

1. 保存最后 observation；
2. 将 action_id 加入 `action_ids_completed`；
3. 避免重复添加相同 ID；
4. 清除对应的 pending action。

### 3.3 独立 SQLite Checkpoint Store

新增 `checkpoint_store.py`，建立：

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

公开接口：

```python
save_checkpoint(state)
load_checkpoint(run_id)
delete_checkpoint(run_id)
```

保存使用 UPSERT，同一个 run_id 更新同一份状态。读取时先检查 `CHECKPOINT_VERSION`；版本不兼容会抛 `CheckpointVersionError`，异常中保留 `raw_state`，方便后续迁移。

### 3.4 AgentState 与 RunState Adapter

`agent_loop.py` 新增：

```python
_agent_state_from_run_state(saved)
_sync_run_state(durable, state, budget)
```

恢复时：

- `PlanStep -> Step`；
- 保留 done/failed/pending 状态；
- pending step 继续执行；
- 恢复最后 Reflection；
- 恢复 plan version 和 replan count；
- 不恢复完整 assistant/tool messages。

保存时：

- `Step -> PlanStep`；
- 记录当前 pending step；
- 保存预算快照；
- 保存最后 Reflection。

### 3.5 扩展 run() 的恢复 Interface

新增可选参数：

```python
run(
    user_text,
    session_id="",
    resume_run_id=None,
    resume_answer=None,
)
```

旧调用方不传这些参数时，仍按原流程运行。

恢复时检查：

- checkpoint 是否存在；
- 状态是否为 `paused` 或 `running`；
- checkpoint 的 session_id 是否属于当前会话；
- 不允许恢复已经 `completed` 或 `failed` 的运行。

### 3.6 ASK_USER 成为真正暂停点

现在 ASK_USER 流程是：

```text
识别信息不完整
  -> RunState.status = paused
  -> 保存 pending_user_question
  -> SQLite checkpoint
  -> 返回 stopped_by=ask_user + run_id
```

用户回答后：

```text
resume_run_id + resume_answer
  -> load checkpoint
  -> status = running
  -> 清除 pending question
  -> 从 pending step 继续
```

### 3.7 action_id 去重

工具执行前检查：

```python
if action.id in action_ids_completed:
    不调用 tools.run_tool()
    回放已保存 observation
    trace.status = "checkpoint_replay"
```

这样恢复时即使模型再次给出相同 action_id，也不会重复执行。

### 3.8 高风险动作写前保存

当前已有三个写工具：

```text
write_note
edit_file
append_file
```

它们在 `ToolAction` 中标记为 `risk=high`。执行顺序变成：

```text
begin_action
  -> 严格保存 pending checkpoint
  -> 保存成功才调用写工具
  -> 得到 observation
  -> 登记 completed action_id
  -> 再保存 checkpoint
```

如果写前 checkpoint 保存失败，直接抛出 `CheckpointError`，写工具不会被调用。普通只读过程中的 checkpoint 保存失败只进入 trace，不强制让当前只读请求崩溃。

### 3.9 HTTP、SSE 与 Web 接入

`main.py::AgentRequest` 新增：

```python
resume_run_id: str | None
resume_answer: str | None
```

同步 `/agent`、流式 `/agent/stream` 和 `agent_stream.run_stream()` 都会把恢复参数传入 Loop。

前端 `Workspace.tsx` 在收到：

```json
{
  "stopped_by": "ask_user",
  "run_id": "run-xxx"
}
```

后保存 `pendingRunId`。下一条用户消息自动携带：

```json
{
  "resume_run_id": "run-xxx",
  "resume_answer": "用户刚输入的补充"
}
```

用户不需要手动复制 run_id。

## 4. 怎么测试

### 4.1 RunState 行为测试

`test_run_state.py` 覆盖：

1. JSON round-trip 后状态一致；
2. completed action 重复登记仍只有一个 ID；
3. ASK_USER 保存 paused checkpoint；
4. 恢复时从 pending step 开始，不重复 done step；
5. 重复 action_id 回放 observation，不调用工具；
6. 高风险动作写前 checkpoint 失败时不调用工具。

结果：`6/6`。

### 4.2 Checkpoint Store 测试

`test_checkpoint_store.py` 覆盖：

- save/load round-trip；
- UPSERT；
- delete；
- 不存在时返回 None；
- 不兼容版本拒绝加载；
- 异常保留 raw snapshot。

结果：`2/2`。

### 4.3 HTTP/SSE 恢复桥接测试

`test_stream.py` 新增断言：

- HTTP worker 传入 session_id；
- 恢复请求仍返回正常 SSE；
- resume_run_id 传到 Loop；
- resume_answer 传到 Loop；
- Python 异步流式桥接保留恢复参数。

结果：`54/54`。

### 4.4 最终自动化回归

```text
test_run_state.py          6/6
test_checkpoint_store.py   2/2
test_contracts.py          38/38
test_prompt_context.py     18/18
test_run_events.py         10 项
test_runtime_budget.py     36/36
test_runtime_context.py    49/49
test_loop.py --only-a      116/116
test_stream.py             54/54
test_memory 本地函数        10/10
test_tools.py              自检通过
Python py_compile          通过
Web tsc + vite build       通过
git diff --check           通过
```

这些属于确定性假模型、SQLite、HTTP/SSE、前端构建和本地工具测试。真实模型服务、浏览器刷新和真实设备中断由最后的实机验收覆盖。

## 5. 实现效果

### 修改前

```text
ASK_USER -> 返回问题 -> 下一条消息重新运行
进程中断 -> AgentState 消失
恢复任务 -> 重新规划、可能重复步骤
重复 tool call -> 再次执行工具
```

### 修改后

```text
ASK_USER -> paused checkpoint + run_id
用户回答 -> 恢复同一 run_id
已完成 Step -> 跳过
已完成 action_id -> observation replay
高风险写动作 -> checkpoint 成功后才执行
完成运行 -> completed checkpoint + run_state 返回
```

直接收益：

- 长任务不必每次从头开始；
- ASK_USER 真正成为 human-in-the-loop 中断点；
- 已完成步骤不会重复消耗模型和工具；
- 写操作前有明确恢复证据；
- API、SSE、前端和 Python 调用共享同一恢复协议；
- 后续 Approval Gate、后台任务和 trajectory replay 有稳定状态基础。

## 6. 成本与限制

- 当前 checkpoint 保留在 SQLite 中，completed 状态还没有自动清理策略；
- 只保存最后一个 observation，不是完整事件溯源；
- action 去重依赖稳定 action_id，真实模型/provider 是否跨重试保留 ID 仍需实测；
- 当前写工具风险映射是最小集合，完整 Capability Registry 尚未实现；
- pending write 恢复后还没有 Approval Gate；
- 多进程同时恢复同一 run 没有租约或 compare-and-swap；
- 外部副作用成功、完成 checkpoint 失败的窗口仍无法严格 exactly-once；
- 浏览器刷新后 `pendingRunId` 目前只在 React 内存，页面完全刷新会丢失，需要后续“查询当前会话 pending checkpoint”接口；
- 真实模型是否稳定生成可复用 action_id，需要实机测试；
- 没有把完整模型消息塞入 checkpoint，因此恢复的是任务结论和步骤，不是逐 token 继续同一次推理。

## 7. 面试怎么讲

### 30 秒版本

> 我的 Agent 原来只有聊天 Session，没有可恢复的执行状态，ASK_USER 或进程中断后会重新规划并可能重复工具动作。我设计了 RunState 契约和 SQLite Checkpoint Store，持久化模式、计划步骤、当前 step、pending action、最后 observation、Reflection、预算快照和 completed action IDs。Agent Loop 通过 Adapter 从 checkpoint 恢复，跳过 done step，并按 action_id 回放已完成 observation。对写工具采用 write-ahead checkpoint：pending 状态保存失败时不执行副作用。HTTP、SSE 和 React 前端共享 resume_run_id/resume_answer 协议，ASK_USER 后下一条消息自动恢复同一运行。

### 常见追问

**为什么不直接存在 messages 表？**

聊天消息是给模型回放的用户/助手正文，RunState 是机器执行协议。混在一起会让恢复依赖自然语言，还可能让模型误以为旧工具需要重新执行。

**为什么保存 action_ids_completed？**

步骤完成只能说明业务阶段结束，不能唯一标识某次工具副作用。action_id 提供动作级去重线索，恢复时可以回放 observation。

**这是不是 exactly-once？**

不是。当前是 at-least-once 风险下的去重和 write-ahead 保护。严格 exactly-once 需要外部系统幂等键、事务 outbox、执行结果查询或可重放事件日志。

**为什么 checkpoint 不保存完整消息？**

完整消息体积大、包含过程噪声和工具原文，还会和 PromptContextPack 的压缩策略耦合。恢复真正需要的是目标、步骤、事实、未完成动作和预算结论。

## 8. 我的练手任务

- [x] 定义可 JSON 化 RunState。
- [x] 实现受控状态迁移。
- [x] 建立独立 SQLite checkpoint 表。
- [x] 实现 ASK_USER 暂停与恢复。
- [x] 恢复时跳过 done step。
- [x] 用 action_id 防止已完成动作重复执行。
- [x] 实现高风险动作 write-ahead checkpoint。
- [x] 接通同步 API、SSE、异步流和 React 前端。
- [ ] 为同一个 run 增加恢复租约，防止并发恢复。
- [ ] 为写工具加入 Approval Gate 和幂等键。
- [ ] 增加 pending checkpoint 查询，让浏览器刷新后也能继续。
- [ ] 加入 checkpoint TTL、归档和清理。
- [ ] 做真实模型 action_id 稳定性评测。

## 9. 可写进简历的成果

> 为本地 Agent Harness 设计并实现可恢复运行协议：新增 RunState 契约、SQLite Checkpoint Store 和受控状态迁移，支持 ASK_USER 人机中断、进程恢复、PlanStep 断点续跑及 action_id 动作去重；对写入工具实现 write-ahead checkpoint，状态保存失败时阻止副作用执行，并打通 Python、HTTP/SSE 与 React 前端的 resume_run_id/resume_answer 协议。通过 300+ 项确定性回归、前端生产构建和数据库版本兼容测试验证旧功能不回归。

## 10. 真实设备验收记录（2026-09-25）

### 测试步骤

```text
1. 改一下那份笔记
2. 测试笔记.md
3. 在文件末尾追加一行：Checkpoint 实机测试通过
```

### 已通过

- 第一步进入 ASK_USER，Checkpoint 状态为 paused；
- 第二步恢复原 run_id，goal 保留原目标和用户补充；
- `read_file` 只有一个 action_id，执行一次；
- `append_file` 只有一个 action_id，执行一次；
- 文件最终只出现一行 `Checkpoint 实机测试通过`；
- 中文 SSE 和工具参数没有乱码。

### 暴露的问题

恢复文件名后，Agent 读取文件便 FINISH，没有继续询问具体修改内容。第三步因此创建了新 run，而不是继续原 run。详细记录见 [[18-问题台账与故障复盘#ISSUE-006：文件名澄清恢复后过早 FINISH，没有继续询问修改内容]]。

### 验收结论

```text
基础暂停恢复：通过
单次工具动作：通过
单次写入副作用：通过
连续多轮槽位补全：未通过
完整编辑任务同 run 闭环：未通过
```

下一步应增加结构化 `TaskIntent/intent_slots` 和 `pending_input_kind`，让 Controller 能区分“缺文件名”和“缺修改内容”。

### 浏览器刷新测试

在 ASK_USER 后直接刷新页面。服务端仍保存 paused checkpoint，但 React 中的 `currentId` 和 `pendingRunId` 被重置；页面显示新任务入口，下一条输入创建新 run。

```text
刷新前 paused run：rf58deb199b654d3ca6f2dd28d9a03d88
刷新后新 run：rba532fde8b08480689890bfe5f05ee9b
共同 session_id：s20260925174732839
```

结论：Checkpoint 持久化通过，但浏览器刷新后的 UI 状态恢复未实现。详细方案见 [[18-问题台账与故障复盘#ISSUE-007：浏览器刷新后丢失当前会话和待恢复 run]]。

### 后端进程重启测试

在 ASK_USER 暂停后，不刷新浏览器，停止后端 PID `8972` 并启动新后端 PID `34288`。重启后 Checkpoint `rdefa619c375a47d4ab26ea7cebfc3565` 仍为 paused；输入 `测试笔记.md` 后沿用同一 run_id，并只执行一次 `read_file`。

```text
Checkpoint 跨后端重启：通过
原 run_id 恢复：通过
恢复动作单次执行：通过
```

但模型正文继续询问修改内容时，Controller 返回 `FINISH`，最终 `stopped_by=done`、Checkpoint 状态为 completed。页面显示“正常完成”，不会把下一条输入当作恢复回答。该问题属于多轮意图槽位和结构化控制协议缺口，见 [[18-问题台账与故障复盘#ISSUE-006：文件名澄清恢复后过早 FINISH，没有继续询问修改内容]]。

### ISSUE-006 自动化修复

2026-09-25 已完成最小结构化槽位修复：RunState 增加 `pending_input_kind`、`target_file` 和 `edit_instruction`。首次 ASK_USER 标记等待 `target_file`；文件读取成功但缺少修改要求时，再次结构化暂停并标记等待 `edit_instruction`；用户补充修改内容后继续同一 `run_id`。

TDD 行为测试已经覆盖：

```text
改一下那份笔记
-> ASK_USER(target_file)

测试笔记.md
-> 同 run_id
-> read_file 一次
-> ASK_USER(edit_instruction)
-> checkpoint paused

把原始内容改成修改后的内容
-> 同 run_id
-> edit_file 一次
-> checkpoint completed
```

自动化回归：RunState 8/8、Checkpoint 2/2、Loop A 116/116、Stream 56/56、Contracts 38/38、Python 编译和 Web 构建均通过。此时尚未进行浏览器三轮复测，所以在该阶段 ISSUE-006 暂时标记为“待实机验证”；后续最终验收结果见下文。

真实模型 API 前两轮也已验证：`r5ba9cddb2b574e6cb4114199d02a422f` 在回复 `测试笔记.md` 后保持同一 run_id，只执行一次 `read_file`，并返回结构化 `ASK_USER(edit_instruction)`；Checkpoint 为 `paused`。浏览器第三轮写入仍保留给人工验收。

浏览器最终验收已于 2026-09-25 完成。会话 `s20260925181720896` 的三轮状态依次为 `ask_user -> ask_user -> done`；同一运行 `rb80f230579c946f595cf117fb8dcade0` 最终为 completed，保存了目标文件和修改要求，共有两个 completed action，工具顺序为 `read_file -> append_file`。`notes/测试笔记.md` 中目标文本只出现一次。ISSUE-006 已验证关闭。

## 10. 实机验收清单

自动化部分已经完成。实机只需要验证无法由假模型和 TestClient 完全替代的现象：

1. 启动真实模型服务和后端、前端；
2. 输入“改一下那份笔记”，确认 Agent 主动提问；
3. 不刷新页面，回复一个真实文件名，确认继续原运行而不是重复提问；
4. 检查最终响应的 run_id 与暂停时一致；
5. 让 Agent 执行一个两步以上的只读任务，观察恢复后不重复第一步；
6. 在 ASK_USER 页面刷新浏览器，记录当前是否丢失 pending run；本版预期会丢，这是已知限制；
7. 做一次真实写入任务，确认文件只出现一次目标修改；
8. 将现象、控制台错误和相关 run_id 发回，即可继续定位。

不要为了测试强行结束数据库写入进程或破坏真实文件。真正的崩溃窗口测试应在临时测试目录和独立数据库中进行。

## 相关笔记

- [[11-开源Harness对比与Spark Agent Loop借鉴]]
- [[12-Agent Loop具体修改方案]]
- [[13-ToolAction与ToolObservation实践]]
- [[14-RunEvent实践]]
- [[15-PlanStep与ReflectionVerdict实践]]
- [[16-PromptContextPack与上下文压缩实践]]
- [[06-质量评测与安全策略]]
