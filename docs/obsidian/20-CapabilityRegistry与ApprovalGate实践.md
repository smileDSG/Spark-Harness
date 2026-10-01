---
tags:
  - harness/capability
  - harness/approval
  - practice/agent-loop
created: 2026-09-26
---

# Capability Registry 与 ApprovalGate 实践

## 0. 先看懂：工具说明不等于执行权限

模型看到的工具说明只能回答“这个工具怎么调用”，不能回答“宿主现在是否允许调用”。因此要把模型协议和宿主策略拆开：

```text
ToolSpec       模型看得懂什么参数
Capability     宿主允许工具以什么风险运行
ApprovalGate   这次动作 allow / ask / deny
Tool Runtime   真正执行前的最后边界
```

### 0.1 字段设计：为什么要设置这些字段

| 字段 | 谁写入 | 谁使用 | 为什么需要 | 没有它会怎样 |
|---|---|---|---|---|
| `spec` | Registry | Model Client | 描述工具名和参数 | 模型不会正确调用工具 |
| `kind` | Registry | Runtime/Gate | 区分 read/write/execute/external | 所有工具可能被当成普通读取 |
| `risk` | Registry | ApprovalGate | 表示副作用风险 | 无法按风险分级处理 |
| `approval` | Registry/Policy | Gate | auto/ask/deny | 每个调用方会各自判断权限 |
| `timeout_seconds` | Registry | Runtime | 限制执行等待时间 | 工具可能长期占用循环 |
| `max_output_tokens` | Registry | Runtime/Context | 限制返回结果大小 | 长结果挤爆上下文 |
| `idempotent` | Registry | 恢复逻辑 | 判断能否安全重放 | unknown 结果可能重复副作用 |
| `action_id` | Agent Loop | Approval/Trace | 绑定这次具体调用 | 批准对象可能和执行对象不一致 |

### 0.2 函数怎么配合

```text
CapabilityRegistry.resolve()
    -> 找到工具能力和 Skill 可见性
ApprovalGate.check()
    -> 返回允许、审批请求或拒绝
ToolRuntime.execute()
    -> 通过后才做 Schema 校验和实际执行
```

`ApprovalGate` 不应该直接调用工具函数。它只做决策；状态保存和恢复交给 RunState/Checkpoint，真正执行交给 Runtime。

源码的最小边界是：

```python
decision = approval_gate.check(action, capability, context)
if isinstance(decision, ApprovalRequest):
    return pause_for_user(decision)
if isinstance(decision, ApprovalDenial):
    return denied_without_adapter_call(decision)
return runtime.execute(action)
```

白话解释：审批拒绝表示“工具根本没有执行”；工具执行失败表示“工具已经执行过但失败”。两者必须区分，否则恢复和审计都会判断错误。

### 0.3 最后得到什么效果

```text
修改前：agent_loop.py 自己猜哪些工具是写操作
修改后：CapabilityRegistry 统一描述能力，ApprovalGate 统一做决策
```

strict 策略下读工具自动允许、写工具需要确认、未知能力拒绝；legacy 策略保持旧行为，便于渐进迁移。

## 这次改造要解决什么问题

当前项目已经有 `tools.REGISTRY` 和统一的 `tools.run_tool()`，但工具说明、工具函数、风险判断和未来审批仍挤在同一个旧模块里。`agent_loop.py` 还需要自己判断哪些工具是写操作，`tools.py` 只预留了 `_pre_write_guard()`，没有统一的能力策略。

如果继续把策略直接加进主循环，会出现几个问题：

- 读文件、写文件、执行命令的风险规则散落在调用方；
- Skill 的工具可见性和宿主权限容易出现两套规则；
- 未知工具可能因为缺少元数据而被误当成低风险工具；
- “需要用户确认”和“工具执行失败”无法区分；
- 后续接入 Checkpoint 时，审批状态、执行状态和工具实现会互相耦合。

## 用什么思路

采用两个独立 Module，并保留旧执行路径：

```text
旧 tools.REGISTRY
       |
       v
CapabilityRegistry ----> Capability(kind/risk/approval/limits)
       |
       v
ApprovalGate.check(action, capability)
       |
       +--> None：允许
       +--> ApprovalRequest：暂停并询问用户
       +--> ApprovalDenial：拒绝，不进入工具函数
```

`ToolSpec` 和 `Capability` 分工不同：

- `ToolSpec`：模型需要知道什么参数、什么时候调用；
- `Capability`：宿主允许它以什么风险、超时和审批方式运行。

本轮使用兼容策略：

- `legacy`：沿用现在的行为，写工具不会突然暂停；
- `strict`：读工具自动放行，写工具需要确认，未知能力拒绝。

这样可以先验证权限决策本身，等状态恢复协议准备好后，再接到真实执行路径。

## 怎么解决

### 1. 扩展契约

`schemas/tool.py` 新增 `Capability`：

- `kind`：read / write / execute / external；
- `risk`：low / medium / high；
- `approval`：auto / ask / deny；
- `timeout_seconds`、`max_output_tokens`：后续执行限制；
- `idempotent`：恢复或重放时是否可以安全重复。

`schemas/approval.py` 新增 `ApprovalDenial`。它与 `ToolObservation(ok=False)` 不同：前者表示动作根本没有进入工具函数，后者表示工具已经执行但失败。

### 2. 建立 CapabilityRegistry

`capability_registry.py` 只读取旧 `tools.REGISTRY`，不复制工具函数。

当前映射：

| 工具 | kind | strict approval | 说明 |
|---|---|---|---|
| `list_files` / `read_file` / `glob_files` / `search_files` | read | auto | 只读 |
| `write_note` / `edit_file` / `append_file` | write | ask | 可能产生文件副作用 |

未知工具不会自动生成 Capability，而是由 Gate 拒绝。Skill 过滤继续复用 `tools.SKILLS`，因此新 Registry 与旧 `get_tool_specs(skill)` 的可见工具集合保持一致。

### 3. 建立 ApprovalGate

`ApprovalGate.check()` 不调用 `tools.run_tool()`，只生成决策：

- `None`：允许；
- `ApprovalRequest`：带 request id、风险、目标、预览和 action id；
- `ApprovalDenial`：明确说明未知能力、名称不匹配或策略 deny。

`resolve()` 当前只消费内存中的 pending request。真正的暂停、恢复和持久化仍由已有 `RunState` / `CheckpointStore` 负责，避免两个 Module 都修改运行状态。

## 怎么测试

```bat
cd /d E:\workbuddy\2026-09-14-10-19-37\spark-assistant
python -X utf8 test_capability_registry.py
python -X utf8 test_approval_gate.py
python -X utf8 test_contracts.py
python -X utf8 -m py_compile schemas/tool.py schemas/approval.py schemas/__init__.py contracts.py capability_registry.py approval_gate.py test_capability_registry.py test_approval_gate.py
git diff --check
```

验收重点：Registry 仍能生成现有 7 个工具；Skill 过滤与旧接口一致；读工具 strict 下 auto；写工具 strict 下 ask、legacy 下 auto；未知能力不能执行；ApprovalRequest 可以 JSON 序列化；旧契约测试不回归。

### 本轮结果

- `test_capability_registry.py`：6/6；
- `test_approval_gate.py`：5/5；
- `test_contracts.py`：38/38；
- 并行编译曾触发 Windows `WinError 5`，原因是多个 Python 进程同时写同一 `__pycache__` 临时文件；它不是代码语法错误，已改用串行命令复核；
- 尚未做真实模型或浏览器测试，因为本轮没有接入 `_drive()`，真实行为按设计不应变化。

## 实现后的效果

现在已经可以回答：

1. 这个工具是什么类型；
2. 它的风险等级是多少；
3. 当前策略是自动执行、询问用户还是拒绝；
4. 用户确认前是否已经进入工具函数；
5. 未知工具为什么不能执行。

但当前还没有产生真实的“写入前弹窗/暂停恢复”效果，因为 strict Gate 仍是旁路模块。下一步接入时必须先保存 pending action 和 approval id，再返回 `ASK_USER`，用户允许后沿用原 run_id 恢复，不能直接在 Gate 内部执行写入。

## 为什么不本轮直接接入 `_drive()`

这是为了保护原有跑局稳定性。现在的用户流程已经验证过读、写、ASK_USER 和 Checkpoint 恢复；如果同时改变工具执行入口、前端状态和审批恢复协议，失败时很难判断是权限策略、状态持久化还是 UI 的问题。

本轮先形成两个真实 seam，并用确定性测试证明策略正确；下一轮再做最小旁路接入，先记录 capability/approval trace，再逐步打开 strict 行为。

## 面试怎么讲

> 我没有直接把权限判断写进 Agent Loop，而是把工具参数说明和宿主执行策略拆开。Capability Registry 从旧工具注册表生成风险、审批、超时和幂等元数据；ApprovalGate 只返回 allow、ask、deny，不执行副作用。为了不破坏已有用户流程，我用 legacy/strict 双策略，先测试决策，再接到已有 Checkpoint 恢复。这样工具执行保持兼容，权限逻辑有了独立的测试 seam。

## 下一步练手任务

1. 在 strict 模式下为 `write_note` 接入 `RunState.pending_approval_id`；
2. 新增 `approval_requested` 和 `approval_resolved` 事件；
3. 浏览器端显示审批预览，确认后恢复同一 run_id；
4. 用副作用计数测试“拒绝前工具函数调用次数为 0”。
