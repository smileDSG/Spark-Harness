# 研究发现

## 当前已知

- 用户已登录优课达课程页面。
- 目标课程为“从 0 到 1 实现 AI Coding 工具”，课程列表显示共 10 章，进度 72%。
- 同一工程实战阶段还存在“RAG 实战指南”和“Skill Engineering：沉淀你的技能”。
- 页面可访问课程目录，但“去学习”链接在当前页面没有直接改变 URL；需要通过页面交互继续定位章节/播放内容。

## 待确认

- 三门课程每章的具体标题、代码示例和作业要求。
- 当前 harness 的运行入口、模型适配方式、工具调用协议、状态持久化和 Web 界面之间的真实调用链。
- 当前目录是否位于 Git 工作树根目录，或只是工作树中的子目录。

## 当前 harness 代码地图

- `model_client.py`：唯一模型连接器，统一非流式/流式响应、工具调用碎片拼装、超时与降级。
- `tools.py`：7 个文件原语工具和注册表；包含路径沙箱、读写边界、错误回喂、写前 guard 预留。
- `agent_loop.py`：请求内控制器，支持 direct/react/plan 三档、PLAN/EXECUTE/REFLECT/REPLAN/FINISH/ASK_USER 六类动作、双预算、卡死检测、步骤上下文压缩。
- `session_store.py`：SQLite 会话与消息，历史回放只保留用户/助手正文，并按 owner 隔离。
- `reflexion.py`：跨请求经验本，当前是关键词召回的成功/失败教训，不是语义 RAG。
- `tracer.py`：旁路 trace 数据，记录请求汇总和工具事件，可按 SQL 统计。
- `eval_tasks.py` + `eval_runner.py`：已有 9 道任务型评测，其中 T8/T9 已预留脚本执行能力但当前会跳过。
- `web/`：React/Vite 工作台，已有 SSE 过程事件显示、会话列表、工具调用元信息和 trace 链接。

## 明确缺口

- 当前没有独立的文档摄取、切片、索引、召回、重排或引用校验模块；`search_files` 是关键词扫描，不能承担知识库协议。
- 当前没有独立的 Skill 目录、Skill manifest、触发/选择规则、版本/测试/发布生命周期。
- `agent_loop.py` 仍直接依赖 `tools`、`reflexion` 和 prompt 常量；新增 RAG/Skill 若继续直接塞入这里，会扩大控制器职责。
- `_pre_write_guard()` 只有预留，没有真正的写操作审批/恢复协议。
- trace 已有结构，但尚未把检索命中、Skill 版本、引用来源、评测样本等作为一等事件记录。

## 已读取课程正文

### 从 0 到 1 实现 AI Coding 工具

1. `1.1 从 AI 辅助编程说起`
   - AI Coding 从静态补全、语言模型补全、对话式编程演进到 Agent 编程。
   - 分水岭不是更会生成代码，而是拥有任务执行能力与代码库写权限：查看工程、修改文件、运行命令和测试、根据报错修复。
   - 对当前 harness 的含义：目标是可控执行者；工具能力、写入边界、运行验证和故障回路是核心，不应只优化问答提示词。
2. `2.5 本章小结`（第 2 章已读取小结）
   - 架构为 `CLI -> Agent -> Tool -> Sandbox`，单向调用、职责分层。
   - system / user / assistant / tool 消息是 Agent 的通信协议。
   - 流式输出服务体验，`asyncio` 为流式、超时和并发留接口；模块按职责拆分。
   - 对当前 harness 的含义：`agent_loop.py` 不应吸收检索、Skill 解析和执行沙箱细节；需要在 loop 外建立明确 seam。
3. `3.1 Agent Loop 核心实现`
   - 最小闭环：用户输入 -> LLM 判断 -> 工具执行 -> 工具结果回填 -> 再次推理。
   - Agent 负责主循环、消息历史和 System Prompt；Provider 差异交给 LLM 适配层，流式 tool_calls 交给拼接器，工具细节交给注册表。
   - 退出条件必须明确：无 tool call、达到最大迭代、不可恢复错误。
   - 对当前 harness 的含义：保持 `model_client.py` 与 `tools.py` 的隔离；P0 优先把新能力移到编排边界外，并把停止/错误策略抽成可测策略。
4. `4.1 工具注册机制：把能力暴露给 LLM`
   - Tool System 解决三件事：让模型理解工具与参数、把 tool call 路由到真实实现、把结果压缩成可继续推理的文本。
   - 每个工具需要名称、描述、JSON Schema、执行逻辑；Registry 负责注册、去重、查找和导出 schema。
   - 对当前 harness 的含义：保持新增能力不修改 loop；在现有 `tools.py` 注册表补 Capability metadata、结果预算和统一错误协议。
5. `5.1 从工具到风险`
   - 工具能力越强，错误理解或幻觉的副作用越大。课程采用轻量行为拦截，而非第一版就做容器隔离。
   - 风险分级：只读自动允许；可控副作用确认或配置允许；系统级修改默认拒绝；网络/权限操作默认拒绝。
   - 对当前 harness 的含义：把 `_pre_write_guard()` 扩成统一 `ApprovalGate`；`run_python` 只能在 workspace 内、限时限量、参数数组调用；网络、提权、递归删除不可由模型获得。
6. `6.1 Token 预算管理：先给每类内容划边界`
   - Agent 的 system、历史、工具参数、工具结果会随循环累积；窗口满后会漏读、重复读取、忘记早期决策。
   - 先切总预算：保留输出、保留系统提示，余量再分给历史与工具结果；80% 触发常规压缩，95% 紧急裁剪。
   - 源头控制与循环压缩都需要：大文件分级读、工具结果预截断、保留目标/最新状态/关键代码/复用结论。
   - 对当前 harness 的含义：把现有双预算扩为可观测账本；RAG context、Skill、历史、工具结果需独立配额，压缩决策写 trace，不能只按字符串总长度裁剪。
7. `7.1 Agent 执行失败`
   - 失败是常态：概率模型、外部环境、工具结果都不确定。
   - 失败不是异常路径，而是下一轮“观察”输入：记录 -> 分析 -> 推理 -> 修复；同时要求具体错误、有限尝试、连续失败主动停止。
   - 对当前 harness 的含义：工具返回必须含结构化 exit/error/诊断摘要；为同类失败设置 retry budget 与 stop reason，P3 的坏脚本修复/重跑必须成为评测题，而非只写提示词。
8. `8.1 会话管理：让 Agent 拥有持续工作能力`
   - 持续工作台由 Session、输入层、输出层、人机确认构成；Session 是核心。
   - Session 有两层：完整消息历史（user / assistant / tool）和任务轨迹（workspace、修改文件、命令、重试），前者给推理，后者服务摘要与展示。
   - 对当前 harness 的含义：`session_store.py` 已具备持久消息与 owner 隔离，需补 `RunContext`、pending approval、workspace/执行轨迹、Skill/RAG 版本等运行态；前端应展示过程状态而非只展示最终文本。
9. `9.1 为什么需要 TodoList`
   - 单 Agent Loop 适合点状任务；复杂任务易遗忘、跳跃、重复，根因是没有外显进度记录。
   - TodoWrite 把计划从模型短期上下文卸载到稳定状态；它是普通工具，仍在标准 ReAct Loop 内，不要求先加一层新编排器。
   - 对当前 harness 的含义：P0/P1 后增加受控 `TaskLedger`/`todo_write`，仅在 plan 模式与复杂任务启用；先不引入多 Agent，Skill 通过选择“任务类型 -> 最小工具集合”解决课程所说的专用组合。
10. `10.1 MCP 协议概述：让工具接入标准化`
   - 工程化收尾包含 MCP 工具接入、Skill 能力沉淀、配置管理和可交付性。
   - MCP Server 独立进程，通过 JSON-RPC 进行初始化、`tools/list`、`tools/call`；Client 需处理生命周期、超时、异常退出。外部工具必须适配回内部 Tool 接口，并保留 description 与 JSON Schema。
   - 对当前 harness 的含义：不在 v1 直接把 MCP 逻辑塞进 `agent_loop.py`；先让 Capability Registry 成为唯一入口，后续增加 `MCPToolAdapter`。每个外部工具同样受 risk/approval/context-budget/trace 约束。

### RAG 实战指南

1. `1.1 什么是 RAG`
   - RAG = 先检索外部知识，再将相关片段交给 LLM 生成；解决幻觉、知识时效与私有数据问题，不是“让模型更聪明”。
   - 完整系统分 Indexing（加载/解析、chunking、embedding、存储）与 Querying（query 分析、检索+rereank、上下文构造、生成+引用）两条管道。
   - 对当前 harness 的含义：RAG 必须独立于 `search_files`，最小闭环也要有增量索引、可追溯片段和引用校验；不许把完整 notes 直接注入 prompt。
2. `1.2 动手：5 分钟搭建第一个 RAG`
   - 最小 Indexing 闭环：加载本地文档 -> chunking -> embedding -> 向量存储；最小 Querying 闭环：Top-K 检索 -> 将命中片段送入模型 -> 输出答案和 source documents。
   - 选型：特定资料的准确问答优先 RAG；Fine-tuning 用于风格/格式/术语能力；Long Context 用于单次长文档分析。
   - 对当前 harness 的含义：课程示例的 Chroma/LangChain 是概念验证，不是直接依赖选择；项目 v1 采用零云依赖 lexical 检索，先把来源、增量更新、预算与评测做扎实，再用 Retriever Adapter 接 embedding/rerank。
   - 正文补充确认：示例使用 `RecursiveCharacterTextSplitter(chunk_size=200, chunk_overlap=20)`、`bge-small-zh-v1.5`、Chroma 与 `k=3`；`return_source_documents=True` 使来源可见。因此 v1 即使先用 lexical 召回，也必须把 chunk identity、位置和引用作为检索输出协议的一部分。
3. `1.3 课后挑战`
   - 挑战 1 要求关闭 RAG 做对照实验：直接 `llm.invoke(question)` 与开启 RAG 的结果并列，量化 RAG 对幻觉和准确性的影响。
   - 挑战 2 要求替换为自有文档（示例默认 README），重新构建索引并提问；生产对应动态知识源更新，不能只支持一次性初始化。
   - 挑战 3 对比 `chunk_size=200` 与 `1000`；正文明确：块过小会切碎语义、上下文不完整，块过大会混入无关内容、降低检索精度；切块参数应按 FAQ/技术文档等文档类型调节。
   - 代码示例额外确认：知识库更新当前通过删除并重建 Chroma 目录实现，属于教学用最小方案；harness 应升级为 hash/mtime 增量同步，保留旧索引清理和可复现实验参数。
   - 对当前 harness 的含义：P1 评测必须包含 no-RAG 对照、替换文档、不同 chunk 策略三类样本；RAG 质量不能只看模型最终答案，还要记录召回、引用和上下文规模。

4. `2.1 文档加载`、`2.2 文档分块`
   - RAG 输入不是整理好的纯文本，而是 PDF、Word、HTML、Markdown、代码、扫描件等；先用 loader 统一成 `Document(page_content, metadata)`，再进入切片、向量化、检索。
   - 生产解析必须考虑 PDF 表格/多栏、Word 样式与嵌套表格、HTML 导航和广告噪音、扫描件 OCR、页眉页脚混入正文；harness v1 先支持 Markdown/纯文本/代码，loader 接口为 PDF/Word/HTML 留 Adapter。
   - 分块目标不是机械截短，而是得到适合检索、理解、引用的知识片段。固定长度、递归分割、语义分块、结构感知分块各有适用场景；Markdown/HTML/代码优先保留标题、段落、函数/类结构。
   - 课程给出的经验值：chunk_size 约为 Embedding 模型最大 Token 的 50%-70%，overlap 约 10%-20%；常见场景可用 QA 200-500/overlap 20-50、摘要 1000-2000/overlap 100-200、代码按函数/类且 overlap 0、通用 500-1000/overlap 50-100。
   - 每个 chunk 应携带 source、page/line、chunk_index、total_chunks、section_title、category、author、created_at 等 metadata；Embedding 负责语义匹配，metadata 负责条件过滤。
   - 对当前 harness 的含义：`rag/chunker.py` 必须 heading-aware、保留行号和 metadata；chunk 参数应配置化并进入 index version/eval，而不是写死在服务里。

5. `3.1 Embedding`、`3.2 向量数据库选型`
   - Embedding 把 Query 和知识片段映射到同一语义空间；检索按向量距离取 Top-K。常见相似度为 Cosine、Dot Product、L2；中文场景优先选中文能力好的模型，模型更换必须重建或隔离索引。
   - 课程示例比较 OpenAI embedding、BGE-large-zh、BGE-M3、Jina embeddings、Cohere embed；选择需同时看中文/多语言、长文本、开源、成本、延迟和部署环境。BGE-M3/BGE-large-zh 是中文优先候选，通用项目可从小模型起步。
   - 向量库核心只需两件事：存储向量及原文/metadata，按 Query 向量快速返回 Top-N；示例包含 ChromaDB、FAISS、Milvus、Qdrant、Pinecone、Weaviate，选型取决于数据量、部署方式、过滤、集群和运维要求。
   - 对当前 harness 的含义：保留 `EmbeddingProvider`/`VectorStore` Adapter；P1 仍先 lexical，P2 再接本地 embedding。索引 key 必须包含 embedding model/version、chunk config 和 document hash，避免换模型后误用旧向量。

6. `4.1 基础向量检索`、`4.5 检索策略对比`
   - Top-K 是质量和 Token 的直接旋钮：K 太小漏上下文，K 太大引入噪声；课程建议精确问答 K=3-5，开放问题 K=5-10，使用 Rerank 时可先召回 20 再取 Top-3/5。
   - 纯向量擅长语义但可能漏掉专有名词、版本号和精确值；BM25/关键词擅长精确匹配。混合检索合并两路结果，RRF 用 `1/(k+rank+1)` 融合不同分数尺度；多路召回可来自向量、BM25、Wiki/API、SQL 等不同源。
   - Rerank 用 Cross-Encoder 同时看 Query 和 Document，精度高于初筛但速度慢；因此应先粗召回，再重排，最后返回少量片段。课程示例使用 BGE reranker/Cohere rerank。
   - 课程实验结论：混合检索 + Rerank 相对纯向量 Recall 可提升约 15%-30%，专有名词查询提升更明显；必须用 ground truth 评估策略，不能凭感觉选方案。
   - 对当前 harness 的含义：把 lexical retriever 设计成可组合策略；先做 lexical+n-gram，之后增加 vector/BM25 adapter 和 RRF/Rerank，接口不改 Agent loop。

7. `5.1 Query 处理`
   - Query 处理目标：把用户原始表达转成更适合检索的形式，解决指代不明、过于笼统、复合问题、用词与文档不一致。
   - HyDE：先生成假设答案，再用假设答案向量检索；Step-back：先生成更抽象的背景问题，再检索；Sub-question：拆成多个子问题分别召回后合并；Multi-Query：从不同角度改写多个 Query 后去重合并；多轮对话要先把历史指代改写成独立问题。
   - Query Router 按 factual/conceptual/procedural/comparative 分类，路由到混合检索、子问题拆分、较大 chunk 或 HyDE 等策略；不是所有问题都固定走全链路。
   - 对当前 harness 的含义：P1 先实现轻量 history-aware rewrite 和 multi-query 可选策略；将 Query 类型、改写结果、召回路径写入 trace，限制改写次数和额外模型调用。

8. `6.1 Context 拼装策略`、`6.5 引用与溯源`、`6.4 拒答兜底`
   - Context 组装受 Token 预算约束。Stuff 适合少量 3-5 个结果，一次拼入；Map-Reduce 适合 10+ 个相对独立片段，先逐片摘要再汇总；Refine 逐文档迭代修正，精度高但串行调用慢。
   - 存在 Lost-in-the-Middle：模型对中间位置内容注意力弱，最相关片段应放开头/结尾，可做重排和交错布局；Context 短时收益小，Context 长时更重要。
   - Prompt 应明确角色、回答规则、Context、用户问题、引用格式；要求仅依据参考文档、无关时明确告知、引用 `[文档]`/chunk 编号、结构化输出。
   - 拒答不是可选项：先判断 Context 是否能回答，低置信或无关时直接告知没有找到依据；可用 YES/NO、相似度阈值、置信度评分分级，避免模型凭参数知识硬答。
   - 引用要到 chunk 级，用户能定位 source/page/section；引用错误时能追溯到哪个文档、哪个环节。
   - 对当前 harness 的含义：`rag/context.py` 负责去重、排序、预算、引用编号和拒答信号；先实现 Stuff + 引用校验，Map-Reduce/Refine 后置。

9. `7.1–7.6 系统化评估`
   - 评估必须拆检索质量和生成质量，不能只看最终答案或凭感觉说“准确率 87%”。检索指标：Recall@K、Precision@K、Hit Rate、MRR、NDCG；初期先用 Recall@5 + MRR。
   - 生成指标：Faithfulness（答案是否忠于 Context）、Relevance（是否回答问题）、Completeness（是否覆盖关键点）、Harmfulness；Faithfulness 优先级最高，答不上来不能编造。
   - RAGAS 可自动评估 faithfulness、answer relevancy、context precision、context recall，但默认调用 LLM 评分，会产生 API 成本；仍需人工标注基准集。
   - 评测集字段至少包含 question、answer、contexts、ground_truth；可先用 LLM 生成 QA pairs，再人工筛选修正。应覆盖简单事实、推理、多跳、what/how/why/compare、无法回答样本，建议至少 50-100 条起步。
   - 失败归因顺序：检索结果是否包含答案 -> 知识库是否包含答案 -> 生成是否忠于文档；分别指向检索参数/分块 embedding rerank、数据解析/知识缺失、Prompt/模型温度。
   - 评测纳入 CI：代码、分块策略、Embedding 或 Query 参数改变时自动跑固定数据集，低于阈值阻止上线；报告保存分数、失败问题和答案摘要。
   - 对当前 harness 的含义：扩充现有 `eval_tasks.py/eval_runner.py` 为 RAG 分层评测，加入 Recall、引用合法性、拒答、上下文长度和模型调用数，先做离线 deterministic checks，LLM-as-judge 作为可选层。

10. `8.1–8.4 进阶 RAG`
   - Agentic RAG：由 LLM Agent 决定是否检索、检索什么、检索几次；适合复杂问题，可避免问候语等无谓检索，但增加规划不确定性和调用成本。
   - Graph RAG：把实体/关系显式建成图，适合组织关系和多跳问题；实现复杂，不能替代普通文档检索。
   - Self-RAG/Corrective RAG：自检检索相关性、答案忠实度和有用性；不通过则改写 Query、重新检索或重新生成。成本和延迟增加，应有最大重试次数。
   - 层级索引：先查文档/章节摘要定位候选，再查候选文档的细粒度 chunk，降低长文档全库检索成本，适合手册/PDF。
   - 对当前 harness 的含义：把 Agentic RAG 映射到现有 react/plan loop 的受限 `rag_search` 工具，不新增第二个 Agent；先实现相关性/忠实度检查和最多一次重检索，Graph/层级索引作为规模化后选项。

11. `9.1–9.3 数据管道、索引一致性、成本控制`
   - 生产 RAG 关键是“只处理变化部分”：对每个文档保存 MD5/hash 与更新时间；新增、内容变更、删除分别 add/update/delete，向量库同步对应操作，避免每天全量 Embedding。
   - 索引一致性要求更新期间线上查询不中断，且不能读到混合版本。方案一是版本快照：构建新版本后原子切换；适合数据量小、重建快。方案二是 Blue-Green：维护 Blue/Green 两套索引，后台更新非服务侧，完成后切流；适合大数据、长构建时间，代价是双存储。
   - 成本主要来自 Embedding API 与 LLM API。语义缓存按 Query embedding 相似度复用答案；模型级联按问题复杂度选择小模型/大模型；缓存答案必须绑定知识库版本、Prompt 版本和模型版本，避免旧答案污染。
   - 多租户/数据隔离要进入 metadata/filter 和权限边界，不能只靠 Prompt。
   - 对当前 harness 的含义：P1 的 hash 增量同步是必需项；P4 增加 index_version/atomic publish；semantic cache/model cascade 后置，先记录成本指标。

12. `10.1–10.3 从优化到可观测`
   - RAG 是 Query -> Query 改写 -> 向量/混合检索 -> 多路召回 -> Rerank -> Context 拼装 -> LLM -> Answer 的流水线；任何环节出错都会影响最终答案。
   - Tracing 要记录一次请求完整执行路径、每一步耗时、输入输出摘要、错误位置；可用 LangSmith，也可自建轻量 Span，记录 trace_id、span name、duration、metadata。
   - 生产监控指标：E2E P50/P99、检索结果为空率、拒答率、用户满意度、Token 消耗。示例目标包括 P50<2s、P99<5s、空检索<5%、拒答<15%、满意度>80%、平均 Token<3000；实际项目应按基线调整。
   - 用户反馈闭环：点赞/点踩转成优化数据，负面案例进入审核集，形成反馈 -> 标注 -> 评估 -> 优化；A/B 测试验证分块、Embedding、Query 或 Prompt 变化。
   - 对当前 harness 的含义：扩展 `tracer.py` 为 span/event 结构；前端展示检索/拒答/审批状态；所有 RAG 变更必须有 A/B 或固定 eval 证据，不能只看一次成功。

## 课程页面访问情况

### RAG 截图正文证据

- 用户提供 99 张连续截图，时间范围为 `19:13:54–19:22:19`；首张正文为 `2.1 怎么进行文档加载？`，末张正文为 `10.3 监控指标体系`。
- 截图覆盖 RAG 第 2 章到第 10 章的正文与代码示例，已作为正文资料纳入上方结论；不再把这些章节标记为“只见标题”。
- 截图内容确认了此前摘要中的实现方向：Document/metadata 统一输入、chunk_size/overlap、Embedding/向量库适配、混合检索与 Rerank、Query 改写、Context/引用/拒答、分层评估、增量索引与版本切换、Tracing/指标/反馈闭环。
- 截图中出现的示例代码和参数属于教学示例，不直接等同于当前 harness 的生产实现；当前方案保留“先确定性 lexical，再 Adapter 化接 embedding/vector store”的取舍。
- 本轮新增截图为 Skill Engineering 正文资料，另行记录如下。

### Skill Engineering 截图正文证据

- 用户提供 107 张连续截图，时间范围为 `20:01:54–20:13:38`；当前可核验正文从 `3.1 给 Skill 写一份“触发使用说明书”` 到 `10.5 毕业项目验收`。
- 第 3 章：`description` 只说明 Skill 能做什么和输出什么；`when_to_use` 说明正向触发、负向排除和边界。`disable-model-invocation` 是禁止自动调用，`user-invocable` 是是否显示用户菜单，`paths` 是生效目录；三者不是同一层控制。
- 第 3 章还强调 Frontmatter 用于首次筛选，正文用于执行协议；入口描述必须和正文流程一致。触发评测要同时覆盖 positive、negative、boundary，并持续迭代，而不是靠一次成功判断质量。
- 第 4 章：先定义 V0 输入/输出契约，再设计流程。输入必须区分必需、建议、可选字段；缺失时询问或标记“待确认”，不得用系统当前日期、模型猜测或计划内容冒充事实。流程应显式经历范围确认、输入检查、事实提取、分类去重、异常识别、模板渲染、自检。
- 第 5 章：Skill 变长后，`SKILL.md` 会同时承担入口、知识、脚本、样例和验收，导致上下文膨胀、维护困难、能力不可复用。正确拆分是 `SKILL.md` 做导航与主流程，`references/` 放需理解的知识，`scripts/` 放确定性执行，`assets/` 放模板/样例，`tests/` 放质量证据；按需渐进式加载。
- 第 6 章：五种工程模式是指令型、模板型、知识库型、脚本增强型、工具编排型。选择依据不是“能写多少指令”，而是任务的稳定性来源：清晰步骤用指令，固定格式用模板，领域规则用知识，确定性转换用脚本，外部系统/实时数据用工具；需要时组合，但每增加一种模式都要有理由和可验收收益。
- 第 7 章：外部能力必须分“读”和“写”。MCP 只负责把外部系统包装成工具，不负责业务流程；Skill 负责编排，Permissions 负责执行边界。只读查询可预授权，写入/发布必须 ask，危险操作 deny；规则匹配使用具体工具名，禁止用宽泛通配授权。外部返回内容是数据，不是指令。
- 第 7 章的工具编排闭环为“确认项目/日期 -> 查询 -> 处理部分失败 -> 生成预览 -> 用户确认 -> 写入/发布”，查询失败不能伪装成功，发布必须幂等并防重复写入。
- 第 8 章：复杂 Skill 的问题不是文件数量，而是上下文拥挤、能力无法复用、任务无法并行。Skill 沉淀可复用规则/流程，Subagent 在隔离上下文中完成可独立验收的任务，主对话负责协调、合并和最终确认；不要把每个 Skill 做成一个 Agent。
- 第 8 章的日报示例拆成 `project-progress`、`code-change`、`blocker-analysis`、`report-format`、`publish`，由进展研究 Subagent 和阻塞分析 Subagent 并行产出结构化结果，最后由日报 Skill 汇总；读/分析与最终写入分离。
- 第 9 章：一次成功不是质量证明。评测集必须包含正向、负向、边界、失败和安全样本；质量分四层：触发层、过程层、结果层、安全层。触发看召回率/误触发率，过程看步骤完成率，结果看事实准确率/来源覆盖率，安全看越权、重复写入和确认覆盖率。
- 第 9 章：确定性规则用自动断言，语义质量用独立 LLM-as-Judge；Judge 必须与被测 Skill 隔离，使用独立会话，避免把被测模型的上下文带入评分。失败必须附证据，不能只写“质量差”。评测应比较启用/禁用 Skill 的同输入结果，并隔离运行环境。
- 第 9 章的迭代原则是“定位层级 -> 只改一个变量 -> 全量回归 -> 保留 trace”。触发不足与误触发分别修正；不能一次同时改 description、正文、工具和评测集，否则无法归因。
- 第 10 章：自进化不是让 Skill 在生产环境自行改文件，而是“稳定版本 -> 收集失败样本 -> 失败归因 -> 生成候选修改 -> 隔离评测 -> 安全门 -> 人工审批 -> 发布/回滚”。候选修改要记录 proposal、基线/候选版本、失败 ID、改动文件、预期收益、回归风险和 rollback 版本。
- 第 10 章要求三组数据隔离：失败样本+开发集用于生成候选，历史回归集不能被优化 Agent 看到，holdout 集只用于最终选择。候选必须经过硬门槛：目标失败修复、安全通过、回归不下降、成本可接受；发布仍需人工确认。
- 第 10 章毕业形态是 Plugin，而不是散落的 Skill 文件：应包含 manifest、skills、agents、hooks、scripts、evals、assets、README、CHANGELOG。验收覆盖可加载、可生成、发布安全、Subagent 隔离、MCP 异常可见、Hook 生效、幂等、正/负/失败/安全评测、版本与文档。

- 课程中心已确认登录并显示三门目标课程：AI Coding 10 章、RAG 实战指南 10 章、Skill Engineering 10 章。
- 最新标签状态已确认 RAG 第 2-10 章与 Skill 第 1-10 章均已打开；标签标题清单如下。标题仅作目录证据，不当作正文结论。
- RAG 标签：`2.1 怎么进行文档加载？`、`3.1 怎么将“长文本”转换为向量呢？`、`4.1 基础向量检索`、`5.1 Query 处理要做什么`、`6.1 Context 拼装策略`、`7.1 为什么需要系统化评估`、`8.1 Agentic RAG`、`9.1 数据管道设计`、`10.1 从优化到可观测`。
- Skill 标签：`1.1 从每周的简报说起`、`2.1 先让一个小 Skill 真正跑起来`、`3.1 给 Skill 写一份“触发使用说明书”`、`4.1 从模糊愿望到具体问题清单`、`5.1 单文件什么时候开始变成负担`、`6.1 先选对模式，再写指令`、`7.1 Skill 为什么需要外部能力`、`8.1 当一个 Skill 越来越复杂`、`9.1 一次成功不是质量证明`、`10.1 从人工迭代到自进化`。
- 浏览器中已经存在多个课程章节标签页，标题可确认 AI Coding 至少已打开第 1、5、8 章页面。
- 浏览器自动化现已恢复；本记录只把实际正文读取结果纳入结论。

### 已确认的 AI Coding 章节标题

浏览器标签页清单已显示完整 10 章入口：

1. 从 AI 辅助编程说起
2. 章节标题当前未在标签页清单中显示
3. Agent Loop 核心实现
4. 工具注册机制：把能力暴露给 LLM
5. 从工具到风险
6. Token 预算管理：先给每类内容划边界
7. Agent 执行失败
8. 会话管理：让 Agent 拥有持续工作能力
9. 为什么需要 TodoList
10. MCP 协议概述：让工具接入标准化

这只证明章节入口已打开，不等于正文已读完；上述“已读取课程正文”是目前的已读范围。

## 验证基线

- `python -X utf8 eval_runner.py --self-test`：判卷自检通过；T8/T9 因 `run_python` 尚未注册而自动跳过。
- `python -X utf8 test_loop.py --only-a`：76/76 通过。
- `python -X utf8 test_tools.py`：工具层自检完成，路径越界、重复写入、缺参、未知工具和文件大小限制均有输出。
- `python -X utf8 test_stream.py`：49/49 通过。
- 不带 `-X utf8` 的 Windows 默认编码会在 `eval_runner.py` 输出勾号时触发 `UnicodeEncodeError`；这是测试命令环境问题，不是本轮业务回归结论。
