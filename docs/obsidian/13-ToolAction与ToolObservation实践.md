---
title: ToolAction 与 ToolObservation 实践
date: 2026-09-25
tags:
  - agent-loop
  - tool-use
  - implementation
  - internship
---

# ToolAction 与 ToolObservation 实践

> 一句话说明：把模型提出的工具调用和工具实际执行结果变成结构化数据，避免 Agent 依靠错误字符串猜测状态。

## 1. 有什么问题

### 现象

原来的 `_drive()` 直接解析 provider 返回的 `tool_calls`，调用 `tools.run_tool()`，再把工具返回的字符串放回消息和 trace。

```text
模型 tool_call -> args 字典 -> tools.run_tool() -> 一段文本
```

控制器只能从文本判断：

- 工具是否成功；
- 为什么失败；
- 是否值得重试；
- 结果是否因为太长被截断；
- 这个结果对应哪一次模型动作。

例如下面两种错误以前都只是字符串：

```text
[工具执行失败] 文件不存在：计划.md
[工具执行失败] 写不进去：计划.md 被系统锁住了
```

但它们的处理方式不同：文件不存在通常不应原样重试，文件锁可能稍后重试成功。

### 更危险的边界

模型参数可能是：

- 非法 JSON：`{bad json`；
- 合法 JSON，但不是对象：`[]`。

第二种情况在初版实现中触发了 Pydantic `ValidationError`，会让整个 Agent Loop 中断。

### 不解决的后果

- Reflection 和 Replan 只能分析自然语言错误；
- 无法可靠实现自动重试；
- Trace 不能区分错误类型；
- 上下文裁剪后可能丢失“结果已截断”这一事实；
- 以后做 checkpoint 时无法判断某次工具动作是否真正完成。

## 2. 用什么思路

### 核心思路

采用 OpenHands、SWE-agent 等 Harness 常见的动作—观察分离：

```text
ToolAction：Agent 想执行什么
ToolObservation：执行环境实际发生了什么
```

### 为什么不直接改 tools.py

当前 `tools.run_tool()` 已有稳定的错误保护，并且被其他测试和调用方使用。第一轮先增加兼容 Adapter：

```text
现有工具字符串
  -> ToolObservation
```

这样不改工具层公开行为，也不改模型消息格式，改动容易测试和回滚。后续 Capability Registry 和 Tool Runtime 建成后，再让工具直接返回结构化 Observation。

### 架构位置

```text
模型决策
  -> ToolAction
  -> tools.run_tool()
  -> ToolObservation
  -> 模型消息 + trace
```

## 3. 怎么解决

### 新增契约

`schemas/tool.py` 新增：

```python
class ToolAction(ContractModel):
    id: str
    name: str
    args: dict[str, Any]
    step_id: int | None
    risk: Literal["low", "medium", "high"]


class ToolObservation(ContractModel):
    action_id: str
    tool: str
    ok: bool
    content: str
    summary: str
    error_kind: str | None
    retryable: bool
    facts: list[str]
    evidence: list[str]
    files_changed: list[str]
    duration_seconds: float
    truncated: bool
```

### 新增转换函数

`agent_loop.py` 新增三个小函数：

- `_tool_action_from_call()`：把 provider tool call 转成 ToolAction；
- `_classify_tool_error()`：把现有稳定错误文案映射为错误类型；
- `_observation_from_result()`：把工具文本转成 ToolObservation。

### 当前错误分类

| 工具输出特征 | error_kind | retryable |
|---|---|---:|
| 参数无法解析或不是 JSON 对象 | `invalid_arguments` | false |
| 文件或目录不存在 | `not_found` | false |
| 文件被系统锁住 | `file_locked` | true |
| 缺少必要参数 | `missing_arguments` | false |
| 路径越界 | `boundary_violation` | false |
| 工具不存在 | `unknown_tool` | false |
| 其他工具失败 | `tool_error` | false |

### `_drive()` 接入

工具执行流程现在是：

```text
tool_call
  -> 构造 ToolAction
  -> 参数异常时生成失败 Observation，不执行工具
  -> 正常时调用原 tools.run_tool()
  -> 生成 ToolObservation
  -> observation.content 回填模型
  -> 结构化字段写入 trace
```

Trace 在保留旧字段的同时新增：

```text
action_id
ok
error_kind
retryable
truncated
```

因此现有前端、Session 和 trace 读取逻辑不会因为删除字段而损坏。

## 4. 怎么测试

### 契约测试

- ToolAction 能保存调用 ID、工具名、参数和 step ID；
- 非法 risk 被 Pydantic 拒绝；
- ToolObservation 可 JSON 序列化；
- list 字段使用独立默认值。

### Loop 行为测试

- 正常工具调用仍能完成原流程；
- trace 能看到 action_id 和成功状态；
- 非法 JSON 不执行工具；
- 合法但非对象的 JSON 不让 Loop 崩溃；
- 文件不存在分类为 `not_found`；
- 文件锁分类为 `file_locked` 且允许重试；
- 长结果仍按旧规则裁剪，并设置 `truncated=true`。

### 回归结果

```text
test_contracts.py          30/30
test_runtime_context.py    40/40
test_loop.py --only-a      90/90
test_stream.py             49/49
test_tools.py              完成
py_compile                 通过
git diff --check           通过
```

真实模型服务 `127.0.0.1:8080` 未启动，因此真实端到端测试跳过，不能把本轮结果描述为真实模型验证通过。

## 5. 实现后的效果

### 修改前

```text
工具返回字符串
  -> Agent 从文字猜成功/失败和重试方式
```

### 修改后

```text
工具返回字符串
  -> 兼容 Adapter
  -> ToolObservation
  -> Agent 获得明确状态、错误类型、重试属性和截断状态
```

### 当前限制

- 错误分类仍依赖现有工具层稳定文案；
- facts、evidence、files_changed 字段已建立，但当前 Adapter 还没有自动填充；
- Tool Runtime 和 Capability Registry 尚未实现；
- Reflection 还没有正式消费 error_kind/retryable。

这些限制是刻意保留的，避免第一轮同时重构工具层、Loop 和 Reflection。

## 6. 面试怎么讲

### 30 秒版本

> 项目原来的 Agent Loop 直接消费工具返回字符串，无法稳定判断错误类型、是否可重试以及结果是否被截断。我引入了 ToolAction 和 ToolObservation 契约，在不改变现有 run 接口、SSE 和工具实现的情况下增加兼容转换层，并用假模型覆盖非法 JSON、非对象参数、文件锁和长结果等边界。最终所有原有测试保持通过，Loop 也不会再因参数类型错误中断。

### 面试深挖

**为什么不直接重写 tools.py？**

先在消费 seam 增加 Adapter，可以保留已有工具和调用方，降低回归范围；等第二个执行 Adapter 出现后，再把 Tool Runtime 抽成真实 seam。

**为什么 ToolObservation 还保留 content？**

模型 provider 的 tool message 仍需要文本正文。结构化字段服务控制器、trace 和测试，content 保持对模型协议兼容。

**为什么文件锁可重试，文件不存在不可重试？**

重试必须依据错误是否具有暂时性。原参数不变时，文件不存在通常不会自动恢复；文件锁可能随占用释放而恢复。

## 7. 我的练手任务

- [x] 设计 ToolAction / ToolObservation 契约。
- [x] 使用 RED -> GREEN 实现正常工具路径。
- [x] 修复非对象 JSON 导致的 Loop 中断。
- [x] 覆盖错误分类和长结果裁剪。
- [ ] 启动真实模型服务，验证模型产生错误参数时的实际恢复能力。
- [ ] 下一切片把 trace 和 SSE 统一为 RunEvent。

## 8. 可写进简历的成果

> 为本地 Agent Harness 设计并实现结构化 ToolAction/ToolObservation 协议，在保持既有 API 与流式链路兼容的前提下，统一工具参数校验、错误分类、重试属性和结果截断状态；使用确定性假模型与状态机测试覆盖非法 JSON、非对象参数和临时文件锁等边界，相关回归测试 209 项全部通过。

