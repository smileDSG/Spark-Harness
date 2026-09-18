# Spark Harness：RAG + Skill 优化与制作方案

> 状态：方案版。当前只改文档与研究记录，不改业务代码。
> 依据：现有 harness 源码、测试基线、课程中心可见信息、已打开的课程章节标签页。
> 限制：课程章节页绑定当前返回浏览器自动化错误，未把未读取的章节细节伪装成结论。

## 1. 目标

把当前“本地笔记 Agent”升级成可持续扩展的本地 Agent Harness：

1. 保留现有小模型友好的循环控制、工具安全、预算、会话、trace、SSE。
2. 增加真正独立的 RAG 链路：摄取、切片、索引、召回、上下文组装、引用校验。
3. 增加 Skill 链路：技能定义、选择、注入、版本、测试、观测、停用。
4. 增加执行闭环：脚本创建/运行/报错回喂/修复/重跑，完成现有 T8/T9。
5. 让每个能力都能通过离线评测证明，而不是只看模型最终回答。

## 2. 现状判断

### 已有强项

- `model_client.py` 已把模型协议和流式碎片细节收口。
- `tools.py` 已有文件原语、路径沙箱、参数错误回喂、重复写保护。
- `agent_loop.py` 已有 direct/react/plan 三档、六类动作、双预算、卡死检测、步骤隔离。
- `session_store.py` 已做会话持久化和 owner 隔离。
- `reflexion.py` 已有跨请求经验本，但它是关键词召回，不是知识库 RAG。
- `tracer.py` 已有旁路事件记录。
- `eval_tasks.py` 已有 T8/T9，明确指出 `run_python` 是当前能力缺口。
- 基线：循环 76/76、流式 49/49、判卷自检通过。

### 主要问题

1. `agent_loop.py` 同时承担调度、提示词、上下文拼装、经验注入，新增 RAG/Skill 会继续变厚。
2. `search_files` 是一次性关键词扫描，没有文档版本、chunk、来源、召回分数、引用校验。
3. 没有 Skill 文件格式、选择器、生命周期、版本锁定、评测样本。
4. 工具注册表没有能力元数据，无法按任务只暴露读工具、写工具、执行工具。
5. trace 没有记录检索命中、Skill 版本、引用来源、上下文压缩结果。
6. `_pre_write_guard()` 只有预留，没有“请求审批 -> 挂起 -> 恢复”的真实协议。
7. T8/T9 跳过，说明 Agent 还不能完成“生成并运行”的闭环。

## 3. 总体架构

```text
用户请求
  -> RequestContext
  -> SkillResolver                 选技能，注入短规则
  -> TaskRouter                    direct / react / plan / clarify
  -> AgentLoop                     现有状态机，保持决策权
       -> ToolRegistry             文件、检索、执行、写入
       -> RetrievalCoordinator     query -> retrieve -> pack context
       -> ApprovalGate              写入/执行前审批
  -> AnswerComposer                结论 + 引用 + 未完成项
  -> SessionStore / Reflexion / Trace
```

原则：

- `agent_loop.py` 只编排，不直接知道 FTS、chunk、Skill 文件格式。
- RAG 是工具/上下文能力，不是第二个 Agent Loop。
- Skill 是受控提示与流程约束，不是任意 Python 插件。
- 所有新能力都走统一 trace、预算、错误、评测。
- 先做本地确定性 lexical RAG；向量检索留为 Adapter，不先引入重依赖。

## 4. 阶段路线

### P0：先稳内核，1-2 天

目标：给后续 RAG/Skill 留 seam，行为不变。

新增/调整：

- `runtime_context.py`：定义 `RunContext`，集中 request/session/user/budget/trace/skill/retrieval 状态。
- `capabilities.py`：工具能力元数据：`read`、`write`、`retrieve`、`execute`、`approval_required`、`cost`。
- `prompt_builder.py`：把 system、Skill、RAG context、历史、工具说明组合成可测对象。
- `agent_loop.py`：改为消费 `RunContext` 和 prompt builder；不再新增散落全局 prompt。
- `tools.py`：保留现有注册表执行入口，增加 metadata，不改已有工具名字和返回语义。
- `tracer.py`：先支持 event schema 扩展，未知字段不影响旧查询。

验收：

- 现有 76 + 49 测试全绿。
- 不启用 RAG/Skill 时，旧请求结果结构不变。
- direct 模式仍不携带工具清单。
- 所有 trace event 可 JSON 序列化。

### P1：做本地 RAG v1，3-5 天

目标：让“查知识”从关键词工具升级为可引用的检索上下文。

#### 模块

- `rag/models.py`：`Document`、`Chunk`、`SearchHit`、`Citation`。
- `rag/store.py`：SQLite 表和事务。
- `rag/ingest.py`：扫描 notes，按 hash/mtime 增量更新。
- `rag/chunker.py`：Markdown 标题感知切片，保留文件、标题、起止行。
- `rag/retriever.py`：确定性 lexical retriever；先支持中文字符 n-gram + 词面命中，避免默认 FTS5 对中文分词不稳定。
- `rag/context.py`：去重、排序、长度预算、引用编号。
- `rag/service.py`：`sync()`、`search(query)`、`build_context(query)`。
- `rag_tool`：模型可调用的显式检索工具；普通问候不暴露。

#### 数据表

```sql
documents(
  id INTEGER PRIMARY KEY,
  path TEXT UNIQUE NOT NULL,
  content_hash TEXT NOT NULL,
  mtime_ns INTEGER NOT NULL,
  size_bytes INTEGER NOT NULL,
  status TEXT NOT NULL,
  updated_at TEXT NOT NULL
)

chunks(
  id INTEGER PRIMARY KEY,
  document_id INTEGER NOT NULL,
  ordinal INTEGER NOT NULL,
  heading TEXT,
  start_line INTEGER NOT NULL,
  end_line INTEGER NOT NULL,
  content TEXT NOT NULL,
  FOREIGN KEY(document_id) REFERENCES documents(id)
)

chunk_terms(
  chunk_id INTEGER NOT NULL,
  term TEXT NOT NULL,
  frequency INTEGER NOT NULL,
  PRIMARY KEY(chunk_id, term)
)
```

#### 检索规则

- chunk 默认 400-800 中文字符，保留 Markdown 标题；过长段落按句切。
- query 先做清洗和字符 n-gram；召回 top 8，再按路径/标题/词面覆盖率排序。
- 同一文件最多占 top 5 的 3 个 chunk，避免上下文被单文件垄断。
- context 默认 2500-3500 字，和现有 8K 窗口预算相容。
- 每段必须带 `[C1] path:line-line`；模型回答不允许生成无来源的事实。
- 检索无命中 -> fallback `search_files`；仍无命中 -> 明确告诉用户没有找到。
- 文件 hash 不变不重切；删除/重命名在 sync 中标记并清理旧 chunk。

#### 接入方式

短期：`rag_tool` 作为只读工具，沿用现有 ReAct。

中期：对明显知识问句，`RetrievalCoordinator` 预取一次 context，再让 Agent 决定是否补查。预取失败不阻断主循环。

不做：第一版不引入远程 embedding、不依赖云端向量库、不把整个 notes 目录塞进 prompt。

验收：

- 增量同步只重建变化文件。
- 命中结果可定位到正确文件和行号。
- 同义/中文短问句命中率高于现有关键词扫描基线。
- 回答引用的每个 `C#` 都能反查到 chunk。
- 越权路径、二进制、超大文件仍被原有工具规则拦截。
- 新增 `test_rag.py`：切片、hash 增量、中文检索、去重、预算、引用校验、删除清理。

### P2：做 Skill v1，3-5 天

目标：把重复有效的任务方法沉淀成可选择、可测试、可观测的技能。

#### Skill 文件格式

```text
skills/
  note-research/
    SKILL.md
    eval.json
  note-summary/
    SKILL.md
    eval.json
  safe-edit/
    SKILL.md
    eval.json
```

`SKILL.md` 使用受控 front matter：

```yaml
name: note-research
version: 0.1.0
description: 在本地笔记中检索并给出可追溯结论
triggers: [查资料, 找笔记, 根据笔记回答]
allowed_tools: [rag_search, read_file]
approval: none
max_context_chars: 2600
```

正文只放：目标、步骤约束、输出格式、失败处理、反例。禁止 Skill 自己声明任意 Python 执行权限。

#### 模块

- `skills/loader.py`：解析、校验、缓存 Skill manifest。
- `skills/catalog.py`：列出 active/deprecated Skill，按版本排序。
- `skills/selector.py`：规则优先匹配 triggers；冲突时按 specificity、优先级、版本决策。
- `skills/context.py`：只注入选中 Skill 的必要片段，限制字符数。
- `skills/evaluator.py`：运行 Skill 自带 golden cases。
- `skills/registry.json`：显式启用/停用，不从任意用户输入路径加载。

#### 选择策略

1. 硬规则识别任务类型。
2. 候选 Skill 过滤 allowed_tools 与 approval 要求。
3. 多个候选时取一个主 Skill，最多一个辅助 Skill。
4. 没有命中不注入 Skill。
5. 模型不得自行发明 Skill 名；选择结果由 resolver 生成并写 trace。

#### 首批 Skill

- `note-research`：检索、引用、回答；接 P1 RAG。
- `note-summary`：多文档汇总、去重、保留来源。
- `safe-edit`：先读后改、old_text 唯一性、写前审批。
- `python-task`：接 P3 `run_python`，规定写 workspace、执行、回喂 stderr、修复、重跑。

验收：

- manifest 缺字段、重复 name、非法 tool、过大正文全部被拒绝。
- Skill 选择结果可解释：命中规则、版本、过滤原因写 trace。
- 同一请求不会注入全部 Skill。
- 禁用 Skill 后请求仍可走旧流程。
- 新增 `test_skills.py`：解析、选择冲突、工具权限、版本、停用、上下文预算。

### P3：执行闭环 + 审批，3-5 天

目标：完成现有 T8/T9，并补齐副作用控制。

- `execution_tools.py`：`write_workspace_file`、`run_python`，只允许 workspace 内文件。
- 子进程必须：超时、输出长度、内存/进程数量、工作目录、环境变量白名单。
- 不允许 shell 字符串拼接；使用参数数组调用解释器。
- stdout/stderr/exit_code/elapsed 统一结构化返回。
- `ApprovalGate`：写入/执行 -> 发 `ask` 事件 -> 保存 pending action -> 用户确认 -> resume。
- `session_store.py` 增加 pending action 表，重启后仍能恢复审批状态。
- `main.py` 增加 confirm/resume 接口；写操作默认可配置为 ask/auto。

验收：

- T8：脚本真实创建、运行，答案含统计结果。
- T9：错误回喂 -> 修复 -> 重跑 -> 答案含 `42`。
- 拒绝审批后绝不执行。
- 路径越界、超时、超输出、非零退出均可读且可恢复。
- 增加 `test_execution.py`、`test_approval.py`。

### P4：观测、评测、前端，2-4 天

目标：能回答“为什么选了这个 Skill、检索了什么、为何没答对”。

#### Trace 扩展

新增事件：

- `skill_selected`: name/version/rules/filtered
- `retrieval_started`: query/index_version
- `retrieval_hit`: chunk_id/path/lines/score
- `context_packed`: chars/chunks/dropped
- `citation_checked`: valid/invalid/missing
- `approval_requested`: action/risk
- `execution`: command/exit_code/seconds/output_preview

敏感内容只存 preview、hash、路径和行号；不存完整用户笔记。

#### 评测扩展

- R1：同义中文问句能召回目标 chunk。
- R2：答案引用正确，不能引用不存在的来源。
- R3：无命中时不编造。
- S1：正确 Skill 命中，未注入无关 Skill。
- S2：Skill 工具权限越界被拒。
- E1：脚本成功执行。
- E2：坏脚本自修复。
- A1：拒绝审批后无副作用。
- 稳定性：每题 3 次，统计成功率、平均模型调用、平均上下文字数、错误率。

#### 前端

- 会话气泡显示引用折叠区：文件名、行号、命中分数。
- 过程条显示 Skill、检索命中数、审批状态；不展示内部 prompt。
- 审批按钮只对明确副作用动作出现。
- trace 页面支持按 Skill、检索、工具、失败原因过滤。

## 5. 依赖顺序

```text
P0 seam
  -> P1 RAG v1
       -> note-research / note-summary
  -> P3 execution + approval
       -> safe-edit / python-task
P1 + P2 + P3
  -> P4 trace / eval / UI
```

不能反过来：先做 Skill 会缺检索与执行能力；先做向量库会缺评测和回退；先做 UI 会把不稳定协议固化。

## 6. 架构深度化机会

### 机会 A：`agent_loop.py` -> `RunContext + PromptBuilder`

- 问题：控制器直接持有 prompt、经验、工具、预算细节，修改任一能力都触碰状态机。
- 做法：`RunContext` 管状态，`PromptBuilder` 管消息账本，loop 只选动作。
- 收益：接口更小，调用链更局部；可单测“给定 context 生成 prompt”，无需跑完整模型。

### 机会 B：`search_files` -> Retrieval seam

- 问题：关键词搜索同时承担发现文件、检索正文、给模型上下文三个职责。
- 做法：`RetrievalCoordinator` 统一 `search -> hits -> context`；`search_files` 作为 fallback adapter。
- 收益：先接 lexical，再接 embedding，不改 Agent 调度器；引用校验集中。

### 机会 C：工具注册表 -> Capability Registry

- 问题：工具说明固定全量发送，当前已占 prompt 约三分之一；无法表达副作用和权限。
- 做法：每个工具补 metadata，按 mode/Skill/approval 动态暴露。
- 收益：更少 token、更少误调用；写入和执行可统一审批。

### 机会 D：Reflexion 与 RAG 分层

- 问题：经验本、知识文档、会话历史都叫“记忆”，容易混用。
- 做法：Session = 对话事实；Reflexion = Agent 经验；RAG = 用户资料；三者分别存储、分别召回、分别进 trace。
- 收益：可独立清空、评测、限额；避免把错误教训当事实引用。

## 7. 不做事项

- 第一版不引入 LangChain/LlamaIndex，保留当前可读、可控的手写 harness。
- 第一版不做多 Agent、MCP、远程向量库。
- 第一版不做全自动 Skill 生成和自动执行外部代码。
- 不在没有 golden eval 前切换 embedding retriever。
- 不把完整工具结果、完整笔记、完整 prompt 写进 trace。

## 8. 完成定义

达到以下条件才算第一版完成：

1. 旧测试全绿，旧 API 行为兼容。
2. RAG 能增量索引、中文召回、带行号引用、无命中不编造。
3. Skill 能 manifest 校验、规则选择、权限过滤、版本追踪、单测。
4. `run_python` 完成 T8/T9；审批拒绝无副作用。
5. trace 能定位一次请求的 Skill、检索、工具、审批、最终引用。
6. 评测报告同时给出任务成功率、引用准确率、Skill 命中率、模型调用数、上下文长度、失败率。

## 9. 当前下一步

优先做 P0，不直接写 RAG：

1. 固化 `RunContext` 和 prompt builder 的接口。
2. 增加 capability metadata，保持旧 `get_tool_specs()` 兼容。
3. 增加 trace event schema 兼容层。
4. P0 完成后再实现 `rag/`，并先用 5 个现有 notes 文件建立黄金样本。

## 10. 课程原则到工程落点

### RAG：截图已核验的逐章映射

| 课程范围 | 可迁移原则 | 当前落点 | 验收证据 |
|---|---|---|---|
| 2.1–2.2 文档加载与分块 | 统一 `Document(content, metadata)`；按 Markdown 标题/代码结构切片；保留行号、section、source | `rag/models.py`、`rag/ingest.py`、`rag/chunker.py` | 同一文件 hash 不变不重切；chunk 可回指 path/line/heading |
| 3.1–3.2 Embedding 与向量库 | Provider/Store 解耦；模型、chunk 配置、文档 hash 进入索引身份 | `rag/embedding.py`、`rag/store.py` 的接口预留 | 更换 provider 不改 Agent loop；旧索引不会误复用 |
| 4.1–4.5 检索策略 | K 是质量/Token 旋钮；精确词与语义召回互补；先粗召回再 Rerank；RRF 融合异构分数 | `rag/retriever.py`、`rag/rerank.py`、`rag/fusion.py` | lexical baseline 与混合策略按 Recall@5/MRR 对比 |
| 5.1–5.4 Query 处理 | history-aware rewrite、Multi-Query、HyDE、Step-back、Sub-question、Router 按需启用 | `rag/query.py`；首版只做历史改写和受限 Multi-Query | trace 记录原 query、改写 query、路径和额外调用次数 |
| 6.1–6.5 Context/引用/拒答 | 按预算 Stuff；相关片段置于首尾；chunk 级引用；无依据时拒答 | `rag/context.py`、`AnswerComposer` | 每个引用可反查；低置信问题不编造；上下文超预算可解释裁剪 |
| 7.1–7.6 系统评估 | 检索与生成分开评估；Recall/MRR、Faithfulness、Relevance、Completeness；失败归因 | `eval_tasks.py`、`eval_runner.py`、`eval_rag.py` | 固定 golden set；CI 阈值；报告区分检索/数据/生成失败 |
| 8.1–8.4 进阶 RAG | 受限 Agentic/Self-Corrective；最大重检索次数；Graph/层级索引后置 | `rag_tool` 接现有 react/plan loop | 最多一次纠错检索；超限停止并记录 stop reason |
| 9.1–9.3 数据管道与一致性 | hash 增量、删除同步、snapshot/Blue-Green、缓存绑定版本和模型 | `rag/ingest.py`、`rag/publish.py`、`tracer.py` | 更新期间服务只读单一 index_version；删除后旧 chunk 不命中 |
| 10.1–10.3 可观测性 | 全链路 span、P50/P99、空检索率、拒答率、Token、满意度、反馈闭环 | `tracer.py`、Web trace 页面、反馈表 | 可定位 query rewrite/检索/context/生成的耗时和失败点 |

### Skill：截图已核验的逐章映射

| 课程范围 | 可迁移原则 | 当前落点 | 验收证据 |
|---|---|---|---|
| 3.1–3.4 触发说明与迭代 | `description` 讲能力，`when_to_use` 讲正向/负向/边界；Frontmatter 做选择，正文做执行；持续用样本修正 | `skills/manifest.py`、`skills/selector.py`、`skills/eval_trigger.py` | positive/negative/boundary 三类样本；记录命中字段和误触发原因 |
| 4.1–4.3 输入/输出与流程 | 先定 V0 契约；必需字段不猜；流程显式分阶段，失败可定位 | `skills/contracts.py`、`skills/runner.py` | 缺字段询问/待确认；阶段失败带 evidence；输出 schema 可校验 |
| 5.1–5.4 复杂目录与渐进加载 | `SKILL.md` 做导航；references/scripts/assets/tests 分责；按需加载 | `skills/<name>/SKILL.md`、`references/`、`scripts/`、`assets/`、`tests/` | 首轮只加载入口；按需要加载附件；上下文预算和加载原因可追踪 |
| 6.1–6.3 模式选择 | 指令、模板、知识、脚本、工具编排按稳定性来源选；从最小模式开始，逐步加码 | `skills/selector.py` 的 mode metadata | 每个 mode 有选择理由和对应 golden case；无证据不增加模式 |
| 7.1–7.4 外部能力与权限 | MCP 提供工具，Skill 编排，Permissions 控制执行；读写分离；发布前预览/确认/幂等 | `capabilities.py`、`mcp_adapter.py`、`ApprovalGate` | 读可预授权；写必须 ask；危险 deny；异常、部分结果、重复发布可见 |
| 8.1–8.3 Skill + Subagent | Skill 沉淀方法，Subagent 隔离完成可验收任务，主流程合并和确认；按独立能力拆分 | `subagents/`、`skills/compose.py`、`TaskLedger` | 子任务有输入/输出契约；可并行；不回灌无关原始上下文 |
| 9.1–9.6 质量评估 | 触发/过程/结果/安全四层；自动断言 + 独立 Judge；隔离会话；一次只改一个变量 | `skills/evaluator.py`、`eval_tasks.py`、`eval_runner.py` | 正/负/边界/失败/安全集；启用/禁用对照；失败证据；回归报告 |
| 10.1–10.5 自进化与 Plugin 交付 | 失败驱动候选、三组数据隔离、硬门槛、人工发布/回滚；Plugin 可加载、可测、可版本化 | `skills/evolution.py`、`plugin.json`、`evals/`、`CHANGELOG.md` | proposal/rollback 可追溯；安全和回归硬门槛；发布需确认；Plugin 验收表通过 |

截图目前明确覆盖 Skill `3.1–10.5`。Skill `1–2` 正文未在本批截图中出现；涉及第 1–2 章的结论只作为已有目录/上下文假设，不作为正文证据。

#### 对当前 harness 的关键调整

1. 不把 Skill 做成“全量 prompt 文本”：增加 Frontmatter 轻量选择、正文按需加载、references/scripts/assets/tests 分层。
2. `Capability Registry` 与 Skill manifest 分开：Skill 的 `allowed_tools` 只能缩小工具集合，不能越过宿主风险策略；权限决策固定为 `deny > ask > allow`。
3. 评测从“最终回答像不像”升级为四层报告：trigger、process、result、safety；为每层保留结构化 assertion 和 evidence。
4. 将现有 `reflexion.py` 失败经验升级为 `failure package`，但候选 Skill 必须在隔离会话、历史回归集和 holdout 集上评测，不能让优化 Agent 看见 holdout。
5. Plugin 化放在 P5：manifest、skills、subagents、hooks、scripts、evals、assets、README、CHANGELOG 统一打包；P3/P4 先把内部协议做稳定。
