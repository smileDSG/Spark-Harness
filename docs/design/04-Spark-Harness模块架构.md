---
title: Spark Harness 模块架构
tags:
  - harness/architecture
  - module-design
---

# Spark Harness 模块架构

Agent 编排采用混合范式：Plan-and-Execute 管理长任务，计划步骤内部使用 ReAct，Reflection 作为质量层，Dynamic Replan 只处理明确的计划变化，Reflexion 负责跨请求经验。详见 [[08-Agent范式-ReAct-Plan-Execute-Reflection]] 和 [[09-Agent Loop 优化方案：模式路由与质量闭环]]。

## 目标依赖方向

```text
Contracts / Config / Errors
          |
Runtime Context + Budget + Model + Capability Policy
          |
Agent Orchestrator
          |
File Tools | Execution | RAG | Skill | Session/Task/Reflexion
          |
Trace + Evaluation + API/Web + Plugin
```

上层依赖下层 Interface，不导入下层私有实现。模块是拥有明确 Interface 和 Implementation 的单元；Adapter 在 seam 上实现具体存储、模型或外部工具。

## 模块清单

| ID | 模块 | 核心职责 | 当前/目标落点 |
|---|---|---|---|
| M00 | Contracts/Config/Errors | 稳定类型、错误、配置 | `contracts.py`、`config.py`、`errors.py` |
| M01 | Runtime Context/Budget | 一次运行状态和分项预算 | `runtime_context.py`、`budget.py` |
| M02 | Model/Prompt | Provider、流式、消息组装 | `model_client.py`、`prompt_builder.py` |
| M03 | Agent Orchestrator | 动作决策、停止和回填 | `agent_loop.py` |
| M04 | Capability/Policy | 工具描述、动态暴露、风险策略 | `capabilities.py`、`policy.py` |
| M05 | Workspace File Tools | 受限读、搜、写、编辑 | 当前 `tools.py`，逐步拆 Adapter |
| M06 | Execution/Approval | 受限运行、审批挂起/恢复 | `execution_tools.py`、`approval.py` |
| M07 | Session/Task/Reflexion | 对话、任务状态、经验本 | `session_store.py`、`task_ledger.py`、`reflexion.py` |
| M08 | RAG Indexing | 加载、切片、增量索引、发布 | `rag/loaders.py` 等 |
| M09 | RAG Query | Query、召回、Context、引用 | `rag/retriever.py` 等 |
| M10 | Skill | 清单、选择、按需加载、执行 | `skills/` |
| M11 | Subagent | 隔离并行、结构化合并 | `subagents/`，后置 |
| M12 | Trace/Feedback | 事件、耗时、反馈数据 | `tracer.py`、`trace_cli.py` |
| M13 | Evaluation | 四层离线质量证据 | `eval_tasks.py`、`eval_runner.py`、`evals/` |
| M14 | API/Web | 会话、SSE、引用、审批展示 | `main.py`、`web/` |
| M15 | Plugin/Release | 打包、版本、发布、回滚 | Plugin 目录，最后实施 |

## 核心 Interface

### RunContext

```text
RunContext = request + owner + session + workspace + mode
           + budget ledger + selected skill + retrieval state
           + pending approval + trace/run ids
```

任何工具执行都从 Context 读取 owner、workspace、policy 和预算；不能从模型参数接受这些安全事实。

### Capability Registry

ToolSpec 至少描述 `name/description/input_schema/output_schema/kind/risk/approval/cost/timeout/output_limit`。工具实现可本地、进程或 MCP，但上层调用协议一致。

### Retrieval Service

```text
sync(roots) -> SyncReport
search(SearchQuery) -> list[SearchHit]
build_context(SearchQuery) -> ContextPack
```

SearchHit 包含 chunk id、source、行号、score、index version。上层不直接知道 SQLite、n-gram 或向量库。

### Skill Resolver/Runner

```text
resolve(request, workspace, policy) -> SkillSelection
load(selection, budget) -> SkillContext
run(selection, input) -> SkillResult
```

Selection 记录命中规则、版本、过滤原因和允许工具集合；SkillContext 只装当前任务需要的指令和引用附件。

### Approval Gate

```text
request(action, preview) -> pending request id
decide(request id, owner, allow/deny) -> decision
resume(request id) -> execution result
```

拒绝后工具不得被调用；审批和动作绑定 owner、run、目标 hash 与幂等 key。

## 目录迁移策略

第一阶段维持扁平根目录，先加 `contracts.py`、`runtime_context.py`、`capabilities.py`、`prompt_builder.py`，再建立 `rag/`、`skills/`。

不立即移动所有现有模块。只有当 CLI、API、Web、测试均依赖 Interface，且迁移导入路径有覆盖后，再考虑包化。重构的验收依据是改动局部、测试容易，不是目录看起来更整齐。

## 依赖和可并行开发

```text
M00 -> M01/M04/M12
M01/M02/M04 -> M03
M04 -> M05 -> M06
M01/M05 -> M08 -> M09 -> note-research Skill
M01/M04 -> M10 -> M11 -> M15
M12 -> M13 -> 发布门槛
M03/M07/M09/M10/M12 -> M14
```

P0/P1 契约稳定后，M08、M10 基础选择器、M06 可各自推进；`note-research` 必须等 M09，`python-task` 必须等 M06。M11/M15 后置。

完整模块验收和 Wave 见 [[05-分阶段实施路线]]；质量策略见 [[06-质量评测与安全策略]]。
