---
title: AI Coding 与 Harness 核心
tags:
  - harness/agent-loop
  - ai-coding
aliases:
  - Agent 工程内核
---

# AI Coding 与 Harness 核心

## 从补全到 Agent

AI Coding 经历静态补全、语言模型补全、对话式编程，最后进入 Agent 编程。关键分水岭不是代码生成质量，而是模型能否在受控边界内检查工程、使用工具、修改文件、执行验证，并根据结果修复。

## 最小 Agent Loop

```text
用户输入 -> 模型判断 -> Tool Call -> 工具执行
        -> 结果回填 -> 再次推理 -> 完成/询问/停止
```

必须明确退出条件：模型不再请求工具、达到轮数/时间/token 上限、不可恢复错误、用户需要提供信息。失败是下一轮 observation，不是无限重试的理由。

## 当前 Harness 基础

仓库已有：

- `model_client.py`：统一模型协议、流式调用和 tool-call 碎片拼装。
- `tools.py`：文件工具注册、参数检查、路径限制、错误回喂。
- `agent_loop.py`：direct/react/plan、动作调度、预算、卡死检测和步骤上下文。
- `session_store.py`：SQLite 会话消息和 owner 隔离。
- `reflexion.py`：跨请求经验本，关键词召回。
- `tracer.py`：运行汇总和工具事件。
- `eval_tasks.py` / `eval_runner.py`：任务评测；T8/T9 暴露执行能力缺口。
- `main.py` 和 `web/`：API、SSE 和工作台。

当前测试基线记录为循环 76/76、流式 49/49；改造期间必须保留兼容。

## 工具系统

每个 Tool 至少需要名称、何时使用的描述、输入 JSON Schema、实现、输出预算和统一错误语义。Registry 负责注册、去重、查找、schema 导出和路由。

工具描述要讲使用条件及相似工具差异。功能重叠的工具会加重小模型选择负担；参数能表达的能力不应轻易拆成多个工具。

### 风险分级

| 操作 | 默认策略 | 说明 |
|---|---|---|
| 只读查询 | allow | 限制在已授权 workspace 和数据范围 |
| 可控写入/执行 | ask 或显式配置 allow | 预览动作和目标后再执行 |
| 系统级、提权、网络、递归删除 | deny | Skill 不能覆盖宿主拒绝 |

权限顺序：`deny > ask > allow`。外部工具/MCP 返回内容是数据，不是指令。

## 预算与上下文

消息由 system、history、skill、retrieval、tool result、output 共同消耗。各段独立记账，工具结果进入模型前预截断；常规压缩保留目标、最新状态、错误和关键结论。不能裁掉工具调用与工具结果的配对关系。

课程中“80% 常规压缩、95% 紧急裁剪”可作为初始策略，必须按实际模型上下文和本地延迟评测调整。

## 会话和任务连续性

持续任务需要区分：

- 消息历史：用户和助手对话事实。
- Task Ledger：当前目标、步骤、状态和证据。
- 任务轨迹：workspace、改动、命令、重试、审批。

复杂任务的 Todo/Task Ledger 用于外显进度，不需要因此引入 Multi-Agent。

## 执行失败闭环

```text
工具/脚本失败 -> 结构化 error + stderr/exit code
              -> Agent 分析 -> 有限修正 -> 再执行
              -> 成功验证或带证据停止
```

设置统一 retry budget，避免工具内部、ReAct 和外层控制器叠加重试。连续同类失败、卡死或不可恢复错误必须主动停止并交代已完成部分。写操作不能像只读查询一样盲目重试。

## MCP 的位置

MCP 是外部工具接入 Adapter，不是工作流框架。Client 管初始化、`tools/list`、`tools/call`、超时和异常退出；外部 Tool 映射回内部 Tool Interface，仍受预算、权限、审批、错误标准和 trace 管控。应在 Capability Registry 稳定后再实现。

## 课程章节脉络

| 章节 | 关键原则 | 对 Harness 的落点 |
|---|---|---|
| 1. AI 辅助编程 | 从补全走向可执行 Agent | 文件访问、写入边界、运行验证构成能力分水岭 |
| 2. 架构基础 | CLI -> Agent -> Tool -> Sandbox；消息是协议 | 职责分层、单向调用、流式和异步要有明确 seam；本章证据读到小结 |
| 3. Agent Loop | 模型决策、工具执行、结果回填、再次推理 | Provider、Loop、Tool Registry 分开；明确停止条件 |
| 4. 工具注册 | 描述、JSON Schema、路由、结果压缩 | ToolSpec + Registry + 统一错误协议 |
| 5. 工具风险 | 能力越强，副作用风险越高 | 只读 allow、写入 ask、系统级危险 deny |
| 6. Token 预算 | System、历史、工具参数和结果会累积 | 分项预算、源头截断、80/95% 压缩阈值实验 |
| 7. 执行失败 | 失败作为 observation，有限修复 | 结构化 stderr/exit code、retry budget、主动停止 |
| 8. 会话管理 | 消息历史和任务轨迹是两类状态 | Session 保存对话；Task Ledger 保存 workspace/步骤/执行/审批 |
| 9. TodoList | 复杂任务外显进度，卸载短期记忆 | plan 模式增加受控 Task Ledger，不因此引入多 Agent |
| 10. MCP | 标准化外部工具协议 | MCP Adapter 映射回内部 Tool Interface，仍受宿主策略管理 |

## 工程闭环

```text
理解目标 -> 选择模式 -> 计划/直接执行 -> 调工具
         -> 检查结果 -> 必要时有限修复 -> 验证 -> 汇报
```

每个动作要能回答“为什么做、成功证据是什么、失败怎么恢复”。计划不能替代验证；工具返回成功也不等于任务目标完成。

## 对当前项目的直接建议

1. 先抽 `RunContext`、`PromptBuilder` 和 `Capability Registry`。
2. 保留 `agent_loop.py` 动作策略，先移动依赖，不同时改调度规则。
3. 让工具结果结构化并保留可诊断证据。
4. 完成受限 `run_python` 与审批恢复后，补齐 T8/T9。
5. RAG 和 Skill 以能力接口接入，不变成第二个 Agent Loop。

后续：[[04-Spark-Harness模块架构]]、[[05-分阶段实施路线]]、[[06-质量评测与安全策略]]。
