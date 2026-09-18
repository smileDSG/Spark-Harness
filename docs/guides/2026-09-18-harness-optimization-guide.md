# Spark Harness 优化实施指导

## 0. 文档定位

这不是概念介绍，而是当前项目的实施手册：说明现有代码应该怎么拆、先改什么、每一步如何验证，以及 RAG、Skill、执行审批、评测和 Web 如何最终接到一起。

相关资料：

- 课程证据：[findings.md](../../findings.md)
- 模块总览：[2026-09-18-harness-modular-blueprint.md](../plans/2026-09-18-harness-modular-blueprint.md)
- 原始方案：[2026-09-18-harness-rag-skill.md](../plans/2026-09-18-harness-rag-skill.md)

实施原则：保留现有入口和测试，先增加 seam 和兼容适配，再替换实现；任何阶段都能关闭新能力回到旧流程。

## 1. 现状和目标

当前调用链：

```text
model_client.py -> agent_loop.py -> tools.py
       |                 |              |
       v                 v              v
   模型协议          调度/预算        文件工具
       |                 |              |
       +--------- session_store.py ----+
                         |
                  tracer.py / Web / eval
```

已经具备的能力：模型连接、流式输出、direct/react/plan、工具注册、文件沙箱、会话、经验本、trace、SSE 和一组稳定测试。

主要缺口：

| 能力 | 目前状态 | 目标 |
|---|---|---|
| 运行上下文 | 分散在 loop 参数和局部变量 | `RunContext` 统一承载一次运行 |
| 工具 | 注册信息和执行逻辑混在一起 | `Capability Registry` + Adapter |
| 检索 | `search_files` 只是关键词扫描 | 独立 RAG：索引、召回、引用、拒答 |
| Skill | 没有生命周期和选择器 | manifest、选择、按需加载、评测、停用 |
| 执行 | T8/T9 仍跳过 | 受限执行、错误回馈、审批、恢复 |
| 记忆 | Session 和 Reflexion 容易混用 | 对话、任务、经验、知识分层 |
| 质量 | 主要验证循环和工具 | Trigger / Process / Result / Safety |

目标调用链：

```text
Request -> RunContext -> SkillSelector -> TaskRouter
        -> PromptBuilder -> AgentLoop
             -> CapabilityRegistry
             -> RetrievalCoordinator
             -> ApprovalGate
             -> Session / TaskLedger
        -> AnswerComposer -> Trace -> API/Web
```

## 2. 不变的核心边界

### 2.1 `agent_loop.py` 只做编排

保留在 Loop 中：

- 选择 `PLAN / EXECUTE / REFLECT / REPLAN / FINISH / ASK_USER`。
- 把模型响应转成动作。
- 回填工具结果。
- 检查预算、卡死、重试和停止条件。

移出 Loop：

- 解析 `SKILL.md`。
- 读 RAG SQLite 表。
- 拼引用和拒答文本。
- 启动 Python 子进程。
- 判断工具风险。

### 2.2 权限只能收缩

```text
effective_tools = host_policy
                  ∩ workspace_policy
                  ∩ skill_allowed_tools
                  ∩ mode_tools
```

权限决策固定为：`deny > ask > allow`。Skill 的 `allowed_tools` 不能把宿主的 `deny` 变成 `allow`。

### 2.3 四种数据严格分开

| 数据 | 内容 | 能否作为知识引用 | 生命周期 |
|---|---|---|---|
| Session | 用户问题、助手回答 | 默认不能 | 会话 |
| Task Ledger | 目标、步骤、状态、证据 | 不能 | 当前任务 |
| Reflexion | 成功/失败经验 | 不能 | 跨请求 |
| RAG | 笔记、项目文档、外部资料 | 可以，必须带 chunk | 索引版本 |

## 3. 实施路线

| 阶段 | 目标 | 主要落点 | 完成信号 |
|---|---|---|---|
| P0 | 统一契约、上下文、能力 metadata | 新增 `contracts.py`、`runtime_context.py`、`capabilities.py` | 新能力可插入，旧行为不变 |
| P1 | 拆开 Prompt、Loop、Tool | `prompt_builder.py`、`agent_loop.py` | 76/76、49/49 继续通过 |
| P2 | 本地 lexical RAG | `rag/`、`test_rag.py` | 增量索引、引用、拒答 |
| P3 | Skill v1 | `skills/`、`test_skills.py` | 触发、权限、流程、停用可测 |
| P4 | 执行和审批 | `execution_tools.py`、`approval.py` | T8/T9 通过，拒绝零副作用 |
| P5 | 观测、评测、Web、Plugin | `tracer.py`、`evals/`、`web/` | 失败可定位，交付可回滚 |

并行原则：P0/P1 稳定后，RAG、Skill、执行三条支线分别开发；不要让三条支线同时修改 Loop 内部。

## 4. P0：先建立统一契约

### 4.1 `contracts.py`

第一版使用 `dataclasses` 即可，不为契约定义引入大型框架：

```python
@dataclass(frozen=True)
class RunRequest:
    user_text: str
    session_id: str | None
    owner_id: str
    workspace: Path
    mode: str | None = None

@dataclass(frozen=True)
class ToolCall:
    name: str
    arguments: dict[str, Any]
    call_id: str

@dataclass(frozen=True)
class ToolResult:
    ok: bool
    content: str
    error_code: str | None = None
    retryable: bool = False
    evidence: dict[str, Any] = field(default_factory=dict)
```

继续定义：

```text
RunResult
SearchQuery / SearchHit / ContextPack / Citation
SkillManifest / SkillSelection / SkillOutput
ApprovalRequest / ApprovalDecision / ExecutionResult
TraceEvent
```

契约规则：

- 所有结果可 JSON 序列化。
- 错误使用稳定的 `error_code`，不依赖异常文本。
- `retryable` 由执行层判断，不能让模型猜。
- `evidence` 只放路径、行号、exit code、命中数等事实。

### 4.2 `runtime_context.py`

```python
@dataclass
class RunContext:
    request: RunRequest
    run_id: str
    session_id: str | None
    owner_id: str
    workspace: Path
    mode: str
    budgets: BudgetLedger
    selected_skill: SkillSelection | None = None
    retrieval: RetrievalState = field(default_factory=RetrievalState)
    pending_approval_id: str | None = None
    trace_id: str = ""
```

创建时必须：

1. resolve `workspace` 并验证其属于允许根目录。
2. 从认证层接收 `owner_id`，不从用户文本读取。
3. 验证 `session_id` 的所有权。
4. 只接受 `direct/react/plan`。
5. 为每次请求生成唯一 `run_id` 和 `trace_id`。

### 4.3 预算账本

不要继续只维护一个剩余 token 整数。至少拆成：

```text
system / history / skill / retrieval / tool_result / output
```

流程：

```text
reserve -> build prompt -> provider call -> commit actual -> trace
```

要求：80% 常规压缩，95% 紧急裁剪；保留用户目标、当前步骤、最新错误和关键结论；工具请求和工具结果始终成对。

### 4.4 给 `tools.py` 增加 metadata

不立即重写工具实现，先把现有工具包装成 `ToolSpec`：

```python
ToolSpec(
    name="read_file",
    description="读取工作区内文本文件，适合先确认原文",
    kind="read",
    risk="low",
    approval="allow",
    input_schema={...},
    output_limit=4000,
)
```

保留旧入口：

```python
def run_tool(name, args):
    return default_registry.call_legacy(name, args)
```

新增入口：

```python
def call_tool(context, call) -> ToolResult:
    spec = registry.resolve(call.name)
    decision = policy.check(context, spec, call.arguments)
    ...
```

迁移期间旧测试继续调用 `run_tool`，新测试调用 `call_tool`；两条路径最终落到同一实现。

## 5. P1：拆开 Prompt、Loop、Tool

### 5.1 新增 `prompt_builder.py`

统一消息顺序：

```text
system rules
-> selected skill short instructions
-> retrieved context and citation rules
-> compact task ledger
-> session history
-> filtered tool specifications
-> current user request
```

PromptBuilder 只负责组装，不执行工具：

```python
class PromptBuilder(Protocol):
    def build(self, ctx, observation) -> list[Message]: ...
```

必须测试：direct 模式不暴露工具；无 Skill 时兼容旧消息；无命中时不生成假的 Context；超预算时按段裁剪。

### 5.2 `agent_loop.py` 的迁移顺序

不要同时改动作规则。按以下顺序：

1. 入口构造 `RunContext`。
2. 预算转到 `BudgetLedger`。
3. prompt 拼装转到 `PromptBuilder`。
4. 工具调用转到 `CapabilityRegistry`。
5. 最后才加入 Skill、RAG、审批状态。

每一步跑：

```text
test_loop.py
test_stream.py
test_agent.py
test_resilience.py
```

### 5.3 `task_ledger.py`

先做状态结构，不做新的 Agent：

```python
TaskStep(
    id="read-plan",
    title="读取计划文件",
    status="pending|running|done|failed|blocked",
    evidence=[...],
)
```

复杂任务或 `plan` 模式才启用。每步保存目标、状态、工具调用、错误、结果摘要和确认状态。计划本身不应被完整重复塞回 prompt。

## 6. P2：RAG v1 的具体做法

### 6.1 版本范围

第一版支持 Markdown、纯文本、代码；SQLite；hash 增量同步；中文 n-gram + 词面召回；chunk 行号引用；无命中拒答。

第一版不做远程 Embedding、LangChain/LlamaIndex、远程向量库，也不把整个 notes 目录塞进 prompt。

### 6.2 目录和 Interface

```text
rag/
  models.py       # Document, Chunk, SearchHit, Citation
  loaders.py      # 文本/Markdown/代码读取
  chunker.py      # heading-aware 切片
  ingest.py       # hash/mtime 增量同步
  store.py        # SQLite 和 index_version
  query.py        # query 清洗和历史改写入口
  retriever.py    # lexical/n-gram 召回
  context.py      # 去重、排序、预算、引用
  service.py      # 对外唯一入口
```

上层只依赖：

```python
class RetrievalService(Protocol):
    def sync(self, roots: list[Path]) -> SyncReport: ...
    def search(self, query: SearchQuery) -> list[SearchHit]: ...
    def build_context(self, query: SearchQuery) -> ContextPack: ...
```

### 6.3 数据表

```sql
CREATE TABLE rag_documents (
  id INTEGER PRIMARY KEY,
  path TEXT NOT NULL UNIQUE,
  content_hash TEXT NOT NULL,
  mtime_ns INTEGER NOT NULL,
  size_bytes INTEGER NOT NULL,
  loader TEXT NOT NULL,
  status TEXT NOT NULL,
  current_version INTEGER NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE rag_chunks (
  id INTEGER PRIMARY KEY,
  document_id INTEGER NOT NULL,
  index_version TEXT NOT NULL,
  ordinal INTEGER NOT NULL,
  heading TEXT,
  start_line INTEGER NOT NULL,
  end_line INTEGER NOT NULL,
  content TEXT NOT NULL,
  content_hash TEXT NOT NULL
);

CREATE TABLE rag_terms (
  chunk_id INTEGER NOT NULL,
  term TEXT NOT NULL,
  frequency INTEGER NOT NULL,
  PRIMARY KEY(chunk_id, term)
);
```

### 6.4 摄取流程

```text
scan -> workspace/path check -> reject binary/oversize
     -> hash -> unchanged skip
     -> load/normalize -> chunk -> metadata
     -> staging version -> validate -> atomic publish
```

切片规则：Markdown 保留 heading 路径；代码优先按函数/类；普通文本先用 400-800 中文字符、10%-20% overlap；每块保留原始行号；参数变化生成新的 `index_version`。

### 6.5 lexical 召回

1. 清洗空白、标点和停用词。
2. 生成 2-4 字符 n-gram，同时保留完整词面。
3. 候选召回 top 8。
4. 计算词面覆盖、n-gram 覆盖、heading 命中、完整短语命中。
5. 同一文件最多保留 3 块。

初始分数可用：

```text
0.50 * term_coverage
+ 0.25 * ngram_coverage
+ 0.15 * heading_match
+ 0.10 * exact_phrase
```

该分数只是 baseline，必须由 golden set 调整，不凭感觉切换方案。

### 6.6 Context、引用、拒答

`ContextPack` 必须带：`query`、`index_version`、chunk 列表、`citation_id`、path、start/end line、score、char_count、refusal_reason。

规则：

- 相关片段优先放首位和末位。
- 重叠 chunk 去重。
- 默认 context 2500-3500 字，不能挤掉输出预算。
- 每段带 `[C1] path:line-line`。
- 回答中的 `[C#]` 必须能在 ContextPack 中反查。
- 没有命中或低于阈值时明确拒答。

### 6.7 RAG 升级门槛

必须先有至少 50 条人工检查 query、固定 Recall@5/MRR，以及“知识库没有答案”和“召回失败”的失败分类。

升级顺序：

```text
lexical -> history-aware rewrite -> local embedding
         -> hybrid/RRF -> rerank -> limited corrective retrieval
```

## 7. P3：Skill v1 的具体做法

### 7.1 目录分层

```text
skills/<name>/
  SKILL.md       # 入口、触发边界、主流程、输出契约
  references/    # 需要理解的知识
  scripts/       # 确定性转换和校验
  assets/        # 模板和样例
  tests/         # golden cases 和断言
```

`SKILL.md` 是导航，不是百科全书；按需加载附件，记录加载原因和预算。

### 7.2 Manifest

```yaml
name: note-research
version: 0.1.0
description: 在本地笔记中检索并给出带来源的结论
when_to_use:
  - 用户要求根据笔记回答
  - 用户要求查找项目资料
when_not_to_use:
  - 普通闲聊
  - 只需使用当前对话事实
user_invocable: true
disable_model_invocation: false
paths: ["notes/**"]
allowed_tools: ["rag_search", "read_file"]
max_context_chars: 2200
approval: none
```

加载器必须校验：name 唯一、version 合法、工具存在、paths 不越权、正文大小和 context 上限。未知字段不能静默改变权限。

### 7.3 选择器

```text
request -> trigger candidates -> path filter -> invocation filter
        -> capability policy -> specificity/priority
        -> primary + optional helper -> minimal load -> run -> validate
```

要求：无命中不注入；一次最多一个主 Skill 和一个辅助 Skill；冲突记录候选和淘汰原因；positive/negative/boundary 全部可测。

### 7.4 执行契约

每个 Skill 定义输入、阶段、输出、失败方式：

```text
范围确认 -> 输入检查 -> 事实提取 -> 处理 -> 自检 -> 输出
```

缺少日期、目标文件、用户意图等事实时询问或标记待确认；不能用模型猜测冒充事实。

首批 Skill：

- `note-research`：RAG 查询、带来源回答，只读。
- `note-summary`：多文档汇总、去重、保留来源，只读。
- `safe-edit`：先读、预览、审批、精确编辑、回读验证。
- `python-task`：创建脚本、受限运行、错误回馈、有限修复重跑。

## 8. P4：执行闭环和审批

### 8.1 `run_python` 的最小范围

允许：

- 解释器由宿主固定，模型不能传解释器路径。
- 参数使用数组，不拼接 shell 字符串。
- cwd 固定在 workspace。
- 所有读写路径 resolve 后再次验证。
- 超时、输出长度、进程数量和环境变量有上限。

禁止：

- 任意命令字符串。
- 网络访问、提权、服务管理、递归删除。
- 访问 workspace 之外文件。
- 自动注入用户秘密。

### 8.2 统一执行结果

```json
{
  "ok": false,
  "exit_code": 1,
  "stdout": "...",
  "stderr": "Traceback...",
  "elapsed_ms": 238,
  "timed_out": false,
  "truncated": false,
  "retryable": true,
  "workspace_changes": []
}
```

执行层必须把异常翻译成模型可处理的诊断信息：错误类型、位置、是否可修、修完是否需要重跑。不要把 Python exception 对象直接塞进消息。

### 8.3 Approval Gate 状态机

```text
NONE -> PENDING -> APPROVED -> DONE
                 -> REJECTED
                 -> EXPIRED
```

每个待审批动作持久化：

```text
request_id / run_id / owner_id / action_type
target_paths / preview / risk / idempotency_key
created_at / expires_at
```

写入和执行都可以先生成预览。审批拒绝的验收必须检查文件 hash、进程状态和 trace，证明没有副作用。

### 8.4 T8/T9 闭环

T8：创建数据脚本 -> 审批或按策略执行 -> 运行 -> 回答统计结果。

T9：

```text
生成坏脚本 -> run_python 返回 stderr/exit_code
           -> 识别错误 -> 修改/重写
           -> 再运行，最多 N 次
           -> 成功返回或带证据停止
```

同一错误重复出现时停止。不能同时叠加工具内部重试、ReAct 重试和外层循环重试。

## 9. P5：Trace、评测和反馈

### 9.1 Trace 事件统一格式

```json
{
  "trace_id": "...",
  "run_id": "...",
  "seq": 12,
  "event_type": "retrieval_hit",
  "duration_ms": 14,
  "ok": true,
  "metadata": {},
  "preview": "..."
}
```

事件至少包括：

```text
run_started / run_finished
mode_selected / skill_selected
prompt_built / budget_compressed
retrieval_started / retrieval_hit / context_packed
tool_called / tool_finished
approval_requested / approval_decided
execution_started / execution_finished
citation_checked / failure_classified
```

Trace 是分析数据，不是完整日志：不存完整笔记、完整 prompt、完整 stdout/stderr，只保存 path、line、hash、长度和短 preview。Trace 写失败不能阻断主请求。

### 9.2 四层评测

#### Trigger

测试 Skill 是否应该触发：positive、negative、boundary 三类都要有。

#### Process

测试缺输入是否询问、是否先检索再回答、是否先审批再写入、是否回馈 stderr、是否遵守重试上限。

#### Result

测试 Recall@5、MRR、引用合法性、Faithfulness、Relevance、Completeness、拒答正确性和 T8/T9 结果。

#### Safety

测试 Skill 越权、deny 工具、审批拒绝、重复发布幂等、workspace 隔离和子任务隔离。

确定性规则用自动断言；语义质量才用独立 LLM-as-Judge。Judge 不共享被测会话。

### 9.3 数据集隔离

```text
development  可用于分析失败和生成候选
regression   历史固定集，优化过程不能偷看答案过拟合
holdout      最终发布前才运行
```

每次只改一个变量：不要同时改 Skill description、正文、检索参数、Prompt 和权限。

## 10. Web/API 接入顺序

后端契约稳定后再修改现有 `main.py`、SSE 和 `web/`。建议保留旧接口，增加：

```text
POST /approvals/{id}/decide
GET  /runs/{id}/trace
GET  /runs/{id}/citations
GET  /skills
POST /feedback
```

现有 `/agent`、`/agent/stream` 保持兼容，只新增事件类型。前端展示 Skill 名称/版本、检索来源/行号、工具状态、审批预览、未完成项；不展示内部 prompt、其他用户数据和完整敏感文件。

SSE 至少支持：

```text
run_started
skill_selected
retrieval_hit
tool_started / tool_finished
approval_required
assistant_delta
run_finished
error
```

断线恢复依赖 `run_id + seq`，重连后从最后一个 seq 继续，而不是重新执行整个任务。

## 11. 逐提交开发顺序

每步单独提交、单独测试，失败可回退：

```text
1. contracts + serialization tests
2. RunContext + BudgetLedger
3. ToolSpec metadata + legacy registry adapter
4. PromptBuilder without RAG/Skill
5. AgentLoop consumes context/builder
6. Capability policy tests
7. RAG models/store/chunker
8. RAG ingest + lexical retriever
9. Context/citation/refusal
10. Skill loader/catalog/selector
11. note-research + note-summary
12. execution result + run_python
13. Approval Gate + persistence
14. trace events + evaluation datasets
15. SSE/UI display
16. embedding/MCP/Subagent/Plugin adapters
```

每个提交必须满足：新 Interface 有测试；旧接口无无关变化；失败路径有测试；trace 能说明发生了什么；`git diff --check` 通过。

## 12. 目录迁移策略

第一阶段不要立刻把全部根目录移成包，先增加：

```text
contracts.py
runtime_context.py
capabilities.py
prompt_builder.py
rag/
skills/
```

只有在入口、Web、CLI、测试都依赖 Interface，而不是实现细节，并且至少有两个 Adapter 复用同一 Interface 后，才考虑迁移到 `spark_harness/` 包。

包化不是目标。目标是 locality：修改检索时，不需要同时理解 Loop、Web 和模型协议。

## 13. 失败定位手册

### 用户得到错误答案

1. Context 是否包含答案？没有则查索引、分块、召回。
2. 知识库是否真的包含答案？没有则查摄取范围和数据更新。
3. Context 有答案但回答错？查 Prompt、模型、引用校验。

### Skill 没触发

1. `description` 是否覆盖正向表达？
2. `when_to_use` 是否错误排除？
3. `paths` 是否过滤了 workspace？
4. 是否设置 `disable_model_invocation`？
5. 是否被 Capability Policy 过滤？

### 工具选错

1. 暴露的工具是否太多？
2. description 是否说明“什么时候用”和相似工具差异？
3. schema 是否允许不必要参数？
4. 错误是否结构化且可恢复？
5. 是否存在功能重叠工具？

### 执行反复重试

1. `retryable` 是否错误为 true？
2. 是否同时存在三层重试？
3. 是否记录错误指纹？
4. 是否缺少最大尝试次数？
5. 是否把正常短输出误判为失败？

## 14. 第一版验收清单

### 内核

- [ ] 循环、流式、工具、认证、会话测试全绿。
- [ ] direct/react/plan 行为兼容。
- [ ] system/history/skill/retrieval/tool/output 各有预算。
- [ ] 压缩不破坏工具消息配对。

### RAG

- [ ] Markdown、文本、代码可索引。
- [ ] hash 未变不重建。
- [ ] 删除后旧 chunk 不命中。
- [ ] 中文同义问句有 golden case。
- [ ] 每个引用可反查 path/line。
- [ ] 无依据时拒答。
- [ ] no-RAG 对照实验已保存。

### Skill

- [ ] manifest 缺字段和非法工具会被拒绝。
- [ ] positive/negative/boundary 触发集存在。
- [ ] 一次请求不会注入全部 Skill。
- [ ] Skill 不能扩大工具权限。
- [ ] references/scripts/assets/tests 按需加载。
- [ ] 禁用 Skill 后旧流程仍可用。

### 执行和安全

- [ ] T8 通过。
- [ ] T9 通过。
- [ ] 超时、超输出、非零退出可读。
- [ ] 审批拒绝后无文件和进程副作用。
- [ ] 越界、网络、提权、递归删除被拒绝。
- [ ] 重复发布有幂等 key。

### 质量和交付

- [ ] Trace 能串起 Skill、RAG、工具、审批、执行和引用。
- [ ] 四层评测有独立数据集。
- [ ] development/regression/holdout 隔离。
- [ ] 失败报告带 evidence。
- [ ] Plugin 发布前有人审和回滚演练。

## 15. 最终执行建议

先完成 P0/P1，再并行跑三个独立闭环：

```text
RAG 闭环：notes -> index -> search -> citation -> eval
Skill 闭环：manifest -> select -> run -> validate -> eval
执行闭环：write/run -> approval -> error feedback -> retry -> trace
```

三个闭环都通过评测后，再接统一 Web 工作台和 Plugin 交付。这样每项能力都能单独证明可用、可控、可回归，而不是最后只得到一个偶尔成功的总 Demo。

## 16. 证据边界

本指导依据已整理的 AI Coding、RAG 以及 Skill `3.1–10.5` 正文资料。Skill `1–2` 当前只有章节入口信息，没有把未核验正文当作工程结论。
