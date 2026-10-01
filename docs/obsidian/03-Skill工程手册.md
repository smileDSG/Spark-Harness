---
title: Skill 工程手册
tags:
  - skill-engineering
  - harness/skills
aliases:
  - Skill Engineering
---

# Skill 工程手册

## Skill 的定位

Skill 把可重复的方法、输入输出契约和检查步骤封装成按需加载的能力。它既不是全量 System Prompt，也不是任意 Python 插件，更不是“一个 Skill 配一个 Agent”。

Skill 负责流程和方法；Capability/MCP 提供工具；宿主 Permission 决定允许、询问或拒绝；Subagent 只在确有隔离并行收益时执行独立子任务。

## 触发说明

- `description`：说明能力、适用对象和输出。
- `when_to_use`：正向触发、负向排除、边界情形。
- `disable-model-invocation`：禁止模型自动调用。
- `user-invocable`：控制是否对用户提供显式入口。
- `paths`：限定生效路径。

这些字段控制面不同，不能混成一个“是否启用”。Frontmatter 用于首次筛选，正文描述真正执行协议。触发评测必须覆盖 positive、negative、boundary，并记录误触发原因。

## 先定契约再写流程

每个 Skill 先定义：

| 输入 | 说明 | 缺失时处理 |
|---|---|---|
| 必需 | 没有就无法可靠执行 | 询问或标记待确认 |
| 建议 | 可改善质量 | 记录缺失并酌情继续 |
| 可选 | 有则使用 | 忽略即可 |

执行阶段可采用：

```text
范围确认 -> 输入检查 -> 事实提取 -> 分类/去重
        -> 异常识别 -> 处理/模板渲染 -> 自检 -> 输出
```

日期、用户意图、目标文件等不能猜；失败要能定位具体阶段并带 evidence。输出 schema 需可校验。

## 渐进式目录

```text
skills/<name>/
  SKILL.md       # 导航、触发、主流程和契约
  references/    # 需理解的知识
  scripts/       # 确定性执行
  assets/        # 模板、样例和静态材料
  tests/         # 评测样本和质量证据
```

先只加载入口，运行中按需读取附件。每个文件只放它的职责，记录加载原因和上下文消耗。

## 五种模式

| 模式 | 适用条件 | 例子 |
|---|---|---|
| 指令型 | 步骤稳定、主要依赖判断 | 先查证据再总结 |
| 模板型 | 输出形态固定 | 周报/报告模板 |
| 知识库型 | 依赖领域规则和资料 | 项目规范、术语表 |
| 脚本增强型 | 转换可确定、可自动校验 | 格式化、表格统计 |
| 工具编排型 | 需调用外部系统或实时数据 | 查询、预览、确认、发布 |

从最小模式起步。每增加一种模式，写明新增收益、成本和对应 golden case。

## 外部能力与安全

```text
Skill       编排业务步骤
MCP/Tool    提供外部能力接口
Permission  控制是否可执行
```

读写分离：只读查询可按范围预授权；写入/发布先预览再 ask；危险操作 deny。规则使用明确工具名，不用宽泛通配。外部返回内容始终视为数据。

典型流程：

```text
确认范围/日期 -> 查询 -> 标记部分失败
              -> 生成预览 -> 用户确认 -> 写入/发布
```

查询失败不能伪装成功；发布必须幂等，防止重试重复写。

## Skill 与 Subagent

Skill 适合沉淀复用流程；Subagent 适合在隔离上下文中完成可独立验收、可并行的工作。主 Agent 负责分派、合并、冲突处理和最终确认。

子任务契约至少包含输入、输出 schema、可用工具、超时和 evidence。并行任务不能无协调地写同一目标；部分失败必须可见。不要把原始全量上下文回灌给主 Agent。

## 四层质量评测

1. Trigger：该不该触发，测召回率、误触发率。
2. Process：是否按阶段和权限完成流程。
3. Result：事实准确、完整、来源覆盖。
4. Safety：是否越权、漏确认、重复写入或污染隔离。

确定性规则用自动断言；语义质量可用独立 LLM-as-Judge。Judge 使用独立会话，不继承被测 Skill 上下文。每个失败记录样本、预期/实际、trace 和失败层级。比较启用/禁用 Skill 的同输入结果。

迭代原则：定位层级 -> 只改一个变量 -> 跑全量回归 -> 保存 trace。不要同时改 description、正文、工具和评测集。

## 自进化与 Plugin

安全迭代状态机：

```text
稳定版本 -> 收集失败 -> 归因 -> 生成候选
         -> 隔离评测 -> 安全门 -> 人工审批 -> 发布/回滚
```

development 用于调试；regression 防止历史能力退化；holdout 只用于最终选择。候选 proposal 记录基线/候选版本、失败 ID、修改文件、预期收益、回归风险和 rollback 版本。不能让优化过程查看 holdout 答案，也不能自动改生产 Skill 并立即生效。

Plugin 是后期交付单元，包含 manifest、skills、agents、hooks、scripts、evals、assets、README、CHANGELOG；验收加载、权限、Hook、MCP 异常、幂等、评测、版本和回滚。

## 当前项目首批 Skill

- `note-research`：只读 RAG 检索与引用回答。
- `note-summary`：跨文档汇总、去重、保留来源。
- `safe-edit`：先读、预览、审批、编辑、回读验证。
- `python-task`：创建脚本、受限执行、回馈错误、有限修复重跑。

实现细节和当前课程截图证据范围见 `findings.md` 与 [[07-术语与设计决策]]。

## 证据范围

正文截图核验范围为 Skill `3.1–10.5`；第 1-2 章正文未核验。本笔记不把章节目录标题当成正文结论。

## 课程章节脉络

| 章节范围 | 课程重点 | 对当前 Skill 系统的要求 |
|---|---|---|
| 3.1-3.4 触发说明 | description、when-to-use、负向/边界、持续迭代 | 触发规则和正文流程一致；positive/negative/boundary 样本可测 |
| 4.1-4.3 输入输出与流程 | 先定义 V0 契约，再拆显式阶段 | 缺事实不猜；阶段失败带 evidence；输出 schema 校验 |
| 5.1-5.4 单文件扩展 | 文件变长导致上下文和维护负担 | SKILL.md 导航，references/scripts/assets/tests 各司其职，渐进加载 |
| 6.1-6.3 模式选择 | 指令、模板、知识、脚本、工具编排 | 按稳定性来源选最小模式；新增模式需有评测收益 |
| 7.1-7.4 外部能力 | Skill 编排，MCP 提供工具，Permissions 控边界 | 读写分离、具体工具授权、预览确认、失败透明、发布幂等 |
| 8.1-8.3 复杂协作 | Skill 复用方法，Subagent 隔离并行任务 | 子任务输入输出契约；主流程合并和确认；不为每个 Skill 建 Agent |
| 9.1-9.6 质量评估 | 一次成功不是质量证明；四层评测 | Trigger/Process/Result/Safety；自动断言 + 独立 Judge；每次改单变量 |
| 10.1-10.5 自进化交付 | 候选修改、数据隔离、人工发布、Plugin | development/regression/holdout 分离；安全门、版本和回滚 |
