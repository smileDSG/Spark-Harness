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

## 2026-09-25 开源 Harness 研究证据边界

用户要求研究 OpenClaw、Pi Agent 以及其他开源 Harness，分析其对当前 `agent_loop.py` 的帮助。

本轮已核验当前仓库代码入口、状态结构、预算、trace 和现有方案；外部 GitHub 公开 raw URL 因本机 SSL/网络限制无法读取，网络审批也超时。因此下面的开源项目结论分为两类：

- `项目公开设计/稳定架构知识`：基于项目公开定位、文档和长期稳定的架构模式整理，需后续联网复核具体版本实现。
- `当前仓库已核验`：来自本地源码和测试文件，可直接映射到当前改造。

不会把本轮未访问到的外部源码细节写成“已核验实现”。正式对比见 `docs/plans/2026-09-25-open-source-harness-comparison.md` 和 `docs/obsidian/11-开源Harness对比与Spark Agent Loop借鉴.md`。

### 研究对象与稳定借鉴点

| 项目 | 稳定的设计方向 | 对当前项目的直接启示 | 证据等级 |
|---|---|---|---|
| OpenClaw | Gateway/session 驱动的长驻运行时；消息渠道、Agent 执行、工具/Skill、记忆和后台任务分层 | 把 `run()` 之外的 session、事件、后台恢复和能力选择拆成模块；不要让 `agent_loop.py` 兼任长驻运行时 | 公开设计知识，待源码复核 |
| Pi Agent / pi-mono | 低层 Agent 状态机 + event stream；coding agent 在其上增加 session、compaction、steering/follow-up、extensions/skills | 为当前 Loop 增加结构化事件流、用户插话/跟进队列、可恢复压缩点；把控制器和工作台交互分开 | 公开设计知识，待源码复核 |
| OpenHands | Agent 生成 Action，Runtime 执行并产生 Observation；执行环境与 Agent 解耦，事件/轨迹可回放 | 将工具调用统一成 `Action -> Observation`，为写入/命令/沙箱建立执行 seam；trace 记录完整轨迹而非只记摘要 | 公开设计知识，待源码复核 |
| SWE-agent | 面向软件工程的 Agent-Computer Interface；受控命令/编辑工具、trajectory 和环境反馈 | 不直接给模型裸 shell；为文件编辑、测试、错误恢复设计窄工具；轨迹要能复现和评测 | 公开设计知识，待源码复核 |
| LangGraph | 显式图状态、checkpoint、interrupt/human-in-loop、可恢复执行 | 只借鉴状态/检查点/中断协议，不引入完整图框架；当前 `AgentState` 可逐步演化为可序列化 RunState | 公开设计知识，待源码复核 |

### 当前仓库映射

- 已有优势：`agent_loop.py` 已经有 direct/react/plan、动作状态机、步骤执行、Reflection/Replan；`runtime_context.py`、`budget.py`、`tracer.py`、`session_store.py` 已提供演化基础。
- 主要缺口：`Step` 和工具调用仍以字符串/字典为主；session 主要保存消息，不保存可恢复的运行状态；trace 没有统一的 action/observation/context-compaction 事件协议；能力选择和审批还没有完全独立于 Loop。
- 结论：优先补结构化运行状态、事件日志、ContextPack、工具能力元数据和恢复/审批协议；不因为外部项目有更复杂的多 Agent 或长驻机制就直接重写。

### 2026-09-25 具体修改决策

已将上述方向收敛为 7 个兼容垂直切片，详细文档为 `docs/plans/2026-09-25-agent-loop-concrete-modification-plan.md`。实施顺序是：ToolAction/Observation -> RunEvent -> PlanStep/ReflectionVerdict -> PromptContextPack -> RunState/Checkpoint -> Capability/Approval -> Trajectory Eval。

第一轮只改工具动作/结果契约和 `_drive()` 的归一化路径，保留公开 `run()`、数据库、SSE 和 Web 前端不变。这样先获得结构化错误、重试、证据和裁剪状态，避免同时修改多个 seam 后无法定位回归。

### 2026-09-25 学习笔记目标

用户将当前项目作为 Agent 应用开发实习的练手项目。后续整理笔记统一采用“有什么问题 -> 用什么思路 -> 怎么解决”的主线，并补充测试、实现效果、设计取舍、面试表达、练手任务和简历成果。笔记目标不是复述资料，而是积累能够解释、实现和验证的工程经验。

### 2026-09-25 ToolAction / ToolObservation 实施结果

第一轮代码切片已完成。`schemas/tool.py` 新增 ToolAction 与 ToolObservation；`agent_loop._drive()` 保持原工具执行和模型 tool message 兼容，同时把 action_id、成功状态、错误类型、可重试属性和截断状态写入 trace。

TDD 过程中发现一个实际边界：模型参数 `[]` 是合法 JSON，但不是工具参数所需的对象，原始实现会在构造 ToolAction 时抛 Pydantic ValidationError 并中断 Loop。现已在转换 seam 强制参数必须为对象，非法 JSON 与非对象 JSON 都生成 `invalid_arguments` Observation，不执行工具。

当前错误分类覆盖 not_found、file_locked、missing_arguments、boundary_violation、unknown_tool 和通用 tool_error。分类仍是对现有工具文本的兼容 Adapter，后续 Tool Runtime 应直接产生结构化错误，不应永久依赖文案解析。

## 2026-09-24 新资料：Agent 三种范式

来源：小林面试笔记《ReAct、Plan-and-Execute、Reflection 三种范式》：https://xiaolinnote.com/ai/agent/6_three_patterns.html

文章结论：ReAct 适合不确定的短程探索；Plan-and-Execute 适合长任务的外层结构；Reflection 是叠加在主流程上的质量检查层，不是第三个并列主循环。执行中发现计划前提变化时，只对剩余部分 Dynamic Replan；跨请求保存失败经验则是 Reflexion，不等于 RAG。

当前代码映射：agent_loop._drive() 是受限 ReAct；_make_plan()、_execute() 和 Step 组成 Plan-and-Execute 雏形；_reflect() 在失败或收尾时检查 enough/reason/missing；_replan() 有追加步骤和次数上限；reflexion.py 是关键词经验本；BudgetLedger 已按 controller/react/plan/reflect/replan/summary 分阶段记账。

工程推导：下一步应补 ModeDecision、ReflectionVerdict、结构化 PlanStep、显式 plan change 信号、Replan 收益/成本闸门，以及 ReAct/Plan+Reflection/关闭 Reflection 的同任务基线。暂不因此引入 Multi-Agent、每步 Replan 或多模型 Provider。

证据边界：文章观点来自外部网页；代码能力来自当前仓库检查；上述优化优先级是工程建议，尚未实施。详细笔记见 docs/obsidian/08-Agent范式-ReAct-Plan-Execute-Reflection.md 和 docs/obsidian/09-Agent Loop 优化方案：模式路由与质量闭环.md。

## 2026-09-25 综合分析：上下文工程、任务拆分与反思

基于已保存的第 6、7、15 篇资料，当前 Agent Loop 的主要问题不是缺少新的 Agent 范式，而是现有 direct/react/plan、步骤执行、Reflection 和 Replan 仍主要依赖字符串与隐式状态。

最有价值的改造顺序是：

1. ModeDecision、PlanStep、ReflectionVerdict 结构化，保持旧 public run() 兼容。

## PlanStep / ReflectionVerdict 实施结论（2026-09-25）

- Reflection 必须区分“质量是否足够”和“下一步采取什么动作”；`enough` 不能单独承担状态转换协议。
- Dynamic Replan 应是受限能力：只有明确 `missing` 和合法 `trigger` 同时存在时才允许改变计划。
- 计划步骤需要分别保存摘要、事实、证据、错误和未解决项，后续 PromptContextPack 才能只注入结论而不是重复携带完整过程。
- 兼容迁移优先于一次性替换：保留旧 `Step/plan`，通过 Adapter 暴露 `PlanStep/plan_steps`，可缩小 SSE、Trace、Session 等外围模块的回归面。
- Replan 计数应表示真实计划变化；候选步骤全部重复时不能增加计数或计划版本。
- 确定性假模型适合验证协议、状态机和停止条件；真实模型集成测试仍需评估 JSON 遵循率、证据真实性、成功率增益、token 与延迟成本。

## PromptContextPack 实施结论（2026-09-25）

- 检索 `ContextPack` 与模型最终输入 `PromptContextPack` 必须分开命名：前者表达来源片段，后者表达 system/history/skill/retrieval/tool_result/output 的整体预算与压缩事实。
- 上下文估算和模型实际用量不能混为同一账：Provider 返回的 `total_tokens` 已包含输入与输出；本地估算应作为独立快照用于压缩决策和可观测性，否则会双重记账。
- 历史裁剪不能在最新消息本身超限时直接返回空；至少应保留最新消息片段并显式记录 `history:truncate_latest`。
- 工具消息链必须保持 assistant/tool 配对，不能为了分段统计把 tool 结果改造成普通 user 消息；Builder 应返回真正可发送的压缩消息链。
- 压缩优先级应由任务价值决定：固定 system 与当前目标优先保留，最新失败和路径证据优先于旧成功正文，旧成功结果可先压成占位或摘要。
- 每次模型调用都需要 stage 标签，否则只有 EXECUTE 可观测而 PLAN、REFLECT、SUMMARY 成为盲区，无法做后续成本和成功率对比。
- 第一版启发式 `estimate_tokens()` 的价值是统一入口和可替换性，不是宣称与真实 tokenizer 精确一致；真实模型接入后仍要比较估算误差分布。

## RunState / Checkpoint 实施结论（2026-09-25）

- 聊天 Session 与运行 Checkpoint 必须分开：前者保存对话正文，后者保存机器可恢复的目标、步骤、pending action、observation、Reflection、预算和完成 action IDs。
- ASK_USER 只有在保存 `paused` 状态和原 run_id 后才是真正的 human-in-the-loop 中断点；前端下一条输入需要显式携带 `resume_run_id/resume_answer`。
- `pause_reason` 与 `pending_user_question` 必须分开，否则普通进程中断可能被误恢复成用户提问。
- 恢复应通过 `PlanStep -> Step` Adapter 继续 pending step，不能重新规划全部任务；done step 保留结果并退出待执行队列。
- action_id 是恢复去重的关键关联键。已完成 action 再出现时应回放 observation，并在 trace 中标记 checkpoint replay，而不是再次执行工具。
- 对写操作应采用 write-ahead checkpoint：先保存 pending action，再产生副作用；保存失败必须停止写入。只读 checkpoint 失败可以旁路记录，避免让普通读取请求无必要崩溃。
- 当前方案不是严格 exactly-once：外部副作用成功但 completed checkpoint 落盘前崩溃仍存在不确定窗口。下一步需要 Approval Gate、幂等键、外部结果查询或事务 outbox/event log。
- checkpoint 版本不兼容时必须拒绝加载并保留 raw snapshot，不能静默按新 schema 猜测旧数据。
- 浏览器刷新后 pending run 暂存在 React 内存中会丢失；后续应增加按 session 查询 paused checkpoint 的接口。
2. 将前序步骤结果拆为 facts、evidence、errors、constraints、unresolved，减少完整原文回放。
3. Reflection 增加检查维度、PASS、next_action 和最大轮次。
4. Replan 只接受明确计划变化或缺口，并记录 trigger、source_step、plan_version。
5. 先记录 DAG 依赖，再评估只读步骤并行。
6. 用同一任务集比较 ReAct、Plan+Reflection 和关闭 Reflection 的真实成本与质量。

当前不应直接做 Multi-Agent、并行写入、每步无条件 Reflection、每步无条件 Replan 或多模型 Provider 切换。具体实施方案见 docs/plans/2026-09-25-agent-loop-context-task-reflection-optimization.md。

- `python -X utf8 eval_runner.py --self-test`：判卷自检通过；T8/T9 因 `run_python` 尚未注册而自动跳过。
- `python -X utf8 test_loop.py --only-a`：76/76 通过。
- `python -X utf8 test_tools.py`：工具层自检完成，路径越界、重复写入、缺参、未知工具和文件大小限制均有输出。
- `python -X utf8 test_stream.py`：49/49 通过。
- 不带 `-X utf8` 的 Windows 默认编码会在 `eval_runner.py` 输出勾号时触发 `UnicodeEncodeError`；这是测试命令环境问题，不是本轮业务回归结论。
## 2026-09-25 RunEvent 实施结论

- 当前项目不需要重写 SSE 或 Trace；最小可靠路径是内部建立 RunEvent 标准协议，外部用 Adapter 保留旧事件字典。
- sequence 比时间戳更适合作为轨迹全序依据，可直接服务回放、checkpoint 和 trajectory eval。
- 工具动作和观察必须共享 action_id，否则事件统一后仍无法做因果关联和失败归因。
- 流式输出与观测系统必须保持旁路语义；浏览器断开、回调异常或 Trace 写入失败都不应改变 Agent 的业务结果。
- Trace 迁移不能只关注写入格式，还必须验证工具调用排行、失败计数等下游统计继续有效。
- 兼容迁移结果：新 outcome 有 run_events 时写标准事件；旧 outcome 继续读取 tool_trace，已有数据库通过 ALTER TABLE 渐进补列。

## 2026-09-26 Capability Registry / ApprovalGate 实施结论

- 当前 `tools.py` 的 `REGISTRY` 同时承担工具说明、函数实现和可见性过滤；直接把审批逻辑塞进 `agent_loop.py` 会让主循环继续承担权限策略，难以单测和恢复。
- 第一阶段采用 Adapter：`CapabilityRegistry` 从 `tools.REGISTRY` 生成能力元数据，不复制执行函数；`ToolSpec` 描述模型参数，`Capability` 描述宿主策略。
- 为保持旧跑局稳定，Registry 支持 `legacy` 和 `strict`：legacy 下现有写工具仍视为 auto，strict 下写工具为 ask；未知能力始终不能被自动创建。
- `ApprovalGate.check()` 是小 Interface：`None` 表示允许，`ApprovalRequest` 表示等待用户，`ApprovalDenial` 表示策略拒绝。Gate 不执行文件、不写数据库，避免把状态迁移和权限判断耦合。
- 只有 strict 策略下，`edit_file/append_file/write_note` 会生成可序列化的审批请求；当前没有把 strict 默认打开，也没有改变 `_drive()`。
- 测试证据：Registry 6/6、ApprovalGate 5/5、Contracts 38/38；串行 `py_compile` 与 `git diff --check` 在本轮末尾复核。
## 2026-09-26 第 18 篇映射：任务状态字段落点

第 18 篇把多轮状态管理拆成四类数据：对话历史、业务状态、任务状态、长期记忆。当前项目的 `session_store.py` 只覆盖对话历史，`RunState` 覆盖部分任务状态，但缺少意图锚点、任务版本、待处理动作集合和工作流版本。

本轮采用兼容增强而不是替换：

- `core_intent` 保存归一化目标、范围、约束和完成标准；模型不能静默覆盖。
- `current_subtask` 明确当前执行焦点，避免只从 `steps` 猜测。
- `pending_tools` 保存尚未完成的动作集合；`pending_action` 保留为旧接口兼容字段。
- `context_snapshot` 保存经过校验的当前实体和业务事实，不把整段历史复制进 checkpoint。
- `state_version` 每次状态提交递增，用于乐观锁和旧状态覆盖保护。
- `workflow_version` 用于拒绝把旧流程结构直接交给新代码恢复。
- `operation_id` 与工具动作绑定，为外部副作用查询和幂等提供稳定关联。

状态控制器是这些字段的唯一迁移入口。模型可以提出状态更新，最终提交仍由确定性控制器负责。

- 实现结论：`RunStateController.set_phase()` 用显式迁移表拒绝非法阶段跳转，用 `expected_version` 拒绝旧 checkpoint 覆盖新状态；`begin_action/record_observation/pause/resume/complete/fail` 都经过统一版本提交。
- `pending_tools` 是未完成动作集合，`pending_action` 是兼容旧调用的单动作视图；观察结果到达后按 action_id 清理集合，completed action 仍由 `action_ids_completed` 去重。
- 默认 operation_id 采用 `op-{action_id}`，这样进程重启或 checkpoint 恢复后重新构造同一动作仍能关联到同一个外部副作用；生产系统仍应将该 key 交给外部服务做真正幂等约束。
- `_sync_run_state()` 不复制整段聊天历史，只保存目标、意图、当前子任务、目标文件、编辑指令和预算快照，符合“状态用于恢复，ContextPack 用于模型输入”的分工。
- 验证边界：本轮验证了契约、状态控制器、SQLite checkpoint 和假模型 Loop；尚未把 `phase` 变更单独发为 RunEvent，也未实现多进程 compare-and-swap/租约。

## 2026-09-26 Phase 21/22 验收结论

- 状态与 Checkpoint 相关测试：14/14；契约、Prompt Context、RunEvent、Runtime Budget、Runtime Context 合计：46/46。
- 主循环脚本回归：Loop A 116/116；流式脚本 56/56；Capability Registry 6/6；ApprovalGate 5/5；工具自检通过。
- `test_memory.py` 的本地历史部分 11/12 通过，剩余 HTTP `/health` 冒烟因服务未启动而跳过/失败；未把服务未启动误判为业务状态回归。
- 当前状态字段已进入 RunState 和 `_sync_run_state()`，但仍没有并发租约、CAS、外部结果查询或严格 exactly-once；这些是后续模块任务。

## 2026-09-26 Phase 23：Checkpoint CAS 与恢复租约

- 问题：已有 `state_version` 只在内存控制器校验，两个 worker 仍可能把各自快照写入 SQLite，后写者覆盖先写者。
- 设计：把 checkpoint schema `version` 和运行状态 `state_version` 分开；数据库保存后者，更新时使用 `WHERE run_id = ? AND state_version = ?`。
- 结果：新增 `CheckpointConflictError`，旧 writer 会得到期望版本和实际版本，严格 checkpoint 路径停止写入，不静默覆盖。
- 问题：多请求恢复同一 `run_id` 时，即使 CAS 最终能发现冲突，两个 worker 仍可能同时执行外部工具。
- 解决：新增 `run_leases(run_id, owner_id, expires_at)`；恢复前获取租约，未过期租约拒绝其他 owner，超时后允许接管；正常收口释放租约。
- 接入：`agent_loop.run()` 用 trace_id 作为 owner，恢复前保存旧 state_version 作为 CAS 基线；`resume()` 后的新版本作为写入值。这样不会把内存版本误当作旧版本条件。
- 新问题：首版接入把 `checkpoint_persisted_version` 放在 `resume()` 之后，导致第一次恢复写入期望新版本、实际数据库仍是旧版本而冲突。
- 修复：在 `resume()` 前记录 saved checkpoint 的版本，后续每次成功写入后更新本地 persisted version。
- 验证：Checkpoint CAS/租约 5/5，RunState 12/12；尚未覆盖真正多进程同时执行工具的压力测试，租约 TTL 和进程崩溃接管仍需实机验证。

## 2026-09-26 Phase 24：刷新后恢复 paused checkpoint

- 问题：Checkpoint 已经跨进程保存，但 React 的 `pendingRunId` 只存在内存；浏览器刷新后用户仍在原 session，却会创建新 run。
- 设计：新增 `GET /sessions/{session_id}/pending-run`。服务端先验证 session owner，再只返回该 session 最新的 `paused` checkpoint；completed、failed 和其他用户 checkpoint 不返回。
- 前端：把最近 session ID 存到 `localStorage`，刷新后重新加载消息和 pending-run；服务端返回的 run_id 重新设置为 `pendingRunId`。
- 选择理由：浏览器只保存导航线索，Checkpoint 才是恢复状态权威；不把完整 RunState 放进 localStorage，避免客户端状态覆盖服务端状态。
- 测试：新增 `test_pending_run.py`，覆盖 paused 返回、无 pending、completed 过滤、用户隔离；合计 20/20 通过。
- 构建问题：Vite 默认清理 `web/dist/assets` 时 Windows 返回 `EPERM`，单独 `tsc --noEmit` 和 `--outDir dist-phase24` 构建均通过；根因是已有 dist 文件被进程占用，非 TypeScript/业务错误。
- 限制：当前只恢复最新 paused run，没有 UI 展示多个挂起任务，也没有在浏览器端自动恢复未完成的 running run；后者需要租约超时和人工确认策略。

## 2026-09-26 Phase 25：phase 事件化与恢复状态观测

- 问题：RunState 已有 phase，但状态变化没有进入 RunEvent；Trace 只能看到工具和输出，无法解释任务为何从执行转为等待用户或完成。
- 设计：新增 `phase_changed` 标准事件，payload 保存旧阶段、新阶段和提交后的 `state_version`；事件序列由现有 EventSink 统一生成。
- 接入：`RunStateController.set_phase()` 在状态修改和版本递增后调用旁路回调；Agent Loop 将回调绑定到 `event_sink.emit`。旧 SSE 消费者收到 `type=phase`，保持兼容。
- 选择理由：状态迁移是确定性控制器的责任，模型和流式消费者不能直接修改 phase；观测失败也不能影响状态提交。
- 问题：首版回调使用 `on_phase_change(**payload)`，普通 `list.append` 无法接受关键字参数。
- 修复：统一回调契约为 `on_phase_change(payload: dict)`，同时让 Loop 使用 `lambda payload: event_sink.emit(...)`。
- 验证：阶段事件、RunState、Checkpoint、Pending-run 32/32；Stream 56/56；Loop A 116/116。尚未实现外部副作用结果查询和严格 exactly-once。

## 2026-09-26 Phase 26：外部副作用结果查询与崩溃恢复

### 现象

高风险工具可能在 pending checkpoint 已保存、外部写操作已执行、completed checkpoint 尚未保存的窗口中崩溃。恢复只能看到 pending action，无法证明写操作是否已经生效；直接重试可能重复副作用。

### 根因

Checkpoint 只记录 Agent 自己的状态，不是外部系统的事务日志。首版 operation ledger 还存在三个边界：成功状态可被重复 started 降级，operation 查询没有 run 隔离，可重试失败会被无条件记入 completed action。

### 解决

- 新增 `operation_records` 表和 `record_operation_started`、`record_operation_observation`、`load_operation`。
- `operation_id` 绑定 action；读取和写入路径校验 `run_id` 归属。
- `succeeded` 是单调终态，迟到 started/失败不能覆盖；`failed -> started` 允许可重试动作复试。
- `RunStateController.record_observation()` 对 `retryable=True` 不加入 `action_ids_completed`，只清理本次 pending 尝试。
- 恢复按 ledger 分支：成功回放、不可重试失败回放、可重试失败重试、未知结果人工确认。
- 只有 checkpoint-enabled 运行开启 operation ledger，普通内存运行不触发数据库写入。

### 验证

- `pytest -q test_effect_recovery.py test_run_state.py test_checkpoint_store.py`：29/29。
- 相关契约、状态、checkpoint、恢复、事件、Prompt Context 和 Runtime 回归：63/63。
- 顺序测试验证 `pending checkpoint -> operation started -> tool`。

### 面试表达

> 崩溃窗口不能靠 checkpoint 单独解决。我给高风险动作绑定稳定 operation_id，并记录 operation ledger。恢复先查结果：已成功就回放，可重试失败才重试，未知结果必须人工确认。CAS 负责状态版本，Lease 负责执行互斥，Ledger 负责外部结果查询，三者职责不同；严格 exactly-once 还需要外部幂等或 outbox。

## 2026-09-26 Phase 27：多进程恢复与浏览器验收

- 问题：单进程测试无法证明 CAS 和 Lease 在真实进程竞争下有效，HTTP 测试也不能代替浏览器刷新后的 UI 验收。
- 解决：新增 Windows `spawn` 多进程测试，分别验证 CAS 只有一个写者成功、Lease 只有一个 owner 成功；同时启动后端和 Vite，验证 health、首页、TypeScript 和生产构建。
- 测试证据：多进程 2/2；checkpoint/pending-run 13/13；health 200；前端首页 200；Vite build 通过。
- 新增 `test_recovery_http_e2e.py`，验证 `/sessions/{session_id}/pending-run` 返回的 run_id 能原样传入 `/agent`，`resume_answer` 和 session_id 不丢失。
- 环境问题：CUA 浏览器初始化因 kernel assets 路径缺失失败，未继续使用失效窗口，也未把 HTTP 成功误报为截图级 UI 验收；问题已记录在 `task_plan.md` 的错误台账和 Obsidian 笔记 25。

## 2026-09-26 Phase 28：长期 Memory 数据模型与检索边界

### 现象

项目已有 `session_store`、`RunState` 和 `reflexion`，但没有独立长期 Memory。无法稳定表达一条记忆属于哪个 owner、项目或 session，也无法区分用户确认事实、工具推导和短期经验。

### 根因

把“跨请求可见”误当成“长期记忆”。Session History 是原始对话，RunState 是当前任务恢复状态，Reflexion 是执行经验，RAG 是外部证据；它们不能共用一张无来源、无范围、无生命周期的表。

### 解决

- 新增 `schemas/memory.py` 的 `MemoryItem` 契约。
- 新增 `memory_store.py`，提供 owner/scope 隔离的 SQLite 保存、检索和软删除。
- 用 `scope_id` 区分 project/session；同一范围内同 key 的旧 active 记忆转为 `superseded`。
- 检索过滤过期、superseded、deleted 记录，并按词法命中、importance、confidence 和更新时间排序。
- Phase 28 初版默认只允许 `user_confirmed`，当时暂留显式放行开关；Phase 29 已移除该绕过路径，其他来源必须通过候选审核。

### 验证

- Memory 存储/检索测试：4/4。
- Contracts、Checkpoint、Effect Recovery、RunState 相关回归：42/42。
- Python compile 和 `git diff --check` 通过。

### 未完成边界

截至 Phase 28 尚未把 Memory 注入 `PromptContextPack`；该项已在 Phase 29 完成。系统仍不从模型输出自动写回长期记忆。

### 面试表达

> 我把长期 Memory 从 Session History 和 Task Ledger 中拆出来。MemoryItem 必须带 owner、scope、source、confidence、importance 和生命周期。第一版只做 SQLite 词法检索和软删除，默认要求用户确认，避免模型幻觉、临时工具结果或 RAG 证据直接污染长期上下文。等写入准入稳定后，再接候选审核和 Prompt 注入。

## 2026-09-26 Phase 29：Memory 审核、冲突和 Context 注入

### 现象

候选审核与持久化已存在，但 Agent Prompt 仍不读长期记忆；预算账本没有 memory 类别。若直接拼接检索结果，可能跨用户/会话泄露，或因上下文预算裁剪破坏事实内容。

### 根因

存储检索边界与 Prompt 组装边界尚未连接。HTTP 层掌握认证用户名，但旧 Agent Loop 接口没有 owner 参数；PromptContextBuilder 也没有独立 Memory section。

### 解决

- `/agent` 和 `/agent/stream` 将认证用户名作为 `owner_id` 传给 Agent Loop。
- `_recall_memories()` 只查同一 owner 的 user 范围，以及当前 `session_id` 的 session 范围；无 owner 不检索，project scope 等项目实体和权限关系接入后再支持。
- PromptContextBuilder 新增 `memory` section 和 ledger category。注入文本注明记忆是已审核的低优先级参考事实。
- 工具观察、Memory、retrieval、history 依次争取剩余预算。Memory 只完整纳入条目；预算不够时整条跳过并记录 `memory:drop_low_priority`。
- 候选 `review()` 按 owner 过滤且只能审核一次；批准写 active Memory 和同 key 旧条目 supersede 在一个 SQLite 事务内完成。
- 跨 scope 冲突采用“范围越窄优先”：session 同 key 记忆覆盖 user 默认值，避免两条相反内容同时注入。

### 遇到的问题

- 自动审批服务连续返回 503：补丁没有执行。等待用户继续后，在审批恢复时重试原写入操作，没有切换到其他文件写入路径。
- 第二批补丁按旧代码上下文定位失败：首批补丁已经成功写入，后续 patch 仍期待旧函数体。重新读取工作区后，基于当前文件状态拆分更新。
- 记忆事实不能像普通文本一样按字符裁剪：截断可能留下半条偏好或改变事实。改为以完整 MemoryItem 为选择单元，预算不够时整条跳过。
- 文档补丁的阶段标题和 `task_plan.md` 实际内容不一致：补丁未应用；重新读取原文后校正标题和状态。
- 并行及串行 `py_compile` 都因 Windows 拒绝替换 `__pycache__/agent_loop.cpython-314.pyc` 报 WinError 5；改用不写 `.pyc` 的 `ast.parse` 对 5 个修改模块做语法检查，全部通过。

### 验证

- Prompt Context：26/26，覆盖独立分段、独立记账、完整条目选择、超预算跳过，以及实际消息快照和工具循环准备阶段仍保留 Memory 分类。
- Memory Store + HTTP 恢复接口：9/9，覆盖候选批准冲突替换、精确 session scope、owner_id 传递和 Agent Recall 查询范围。
- 真实 Agent Loop Memory 注入 E2E：1/1，使用临时 Memory/Checkpoint 数据库和模型 stub，检查发往模型的真实消息、owner/session 隔离及 session 覆盖 user 同 key。
- Stream：57/57；Agent Loop A：116/116。

### 面试表达

> 长期记忆注入不是把数据库结果直接拼进 prompt。我先用认证身份做 owner 隔离，再按 scope 只查用户级和当前 session 级 active、未过期记忆。Prompt Builder 为 Memory 单独估算 token，作为低优先级参考事实按重要度择优注入，保证每条事实完整；超预算时整条丢弃并留下压缩记录。候选需要同一 owner 审核，批准写入和同 key supersede 在同一事务里完成。

## 2026-09-26 Phase 30：LoCoMo 真实 Spark 评测

- LoCoMo 固定发布含 10 段对话、272 个 session、5882 个 turn、1986 条 QA；仓库许可为 CC BY-NC 4.0。
- `eval_locomo.py` 分别测试最近历史 baseline 与标注证据 oracle Memory；真实调用 `agent_loop.run()` 和本地 Spark，候选经 `propose/review` 写入独立临时库。
- 2 段对话各 25 道有答案且证据可定位的题，共 100 次模型调用，执行错误 0；oracle 证据注入完整 50/50。
- baseline 50 题中 49 题回答“不知道”；oracle 50 题中 10 题回答“不知道”。这是回答分布，不是正确率。
- Spark 系统提示要求中文输出，英文 gold 的词面 F1 失真。逐题报告保留原回答，`surface_score` 仅供诊断，语义正确率需要人工复核。
- 相对日期题必须保留 session 时间戳；补上后仍观察到模型把“上周”误答为消息日期，说明 Context 注入成功不保证时间推理正确。
- oracle 的 key 含问题以保证命中，只测正确证据到达时的回答上限；真实词法召回与自动形成记忆尚未测。
- 每段前 10 题人工抽查：baseline 0/20 正确；oracle 6/20 正确、5/20 部分正确、9/20 错误。该抽查仅为一次输出，未代表全量准确率。

## 2026-09-26 Phase 31：正式评测协议补全

- Phase 30 是探索性 pilot：按原顺序取前 25 题，类别分布为 1:17、2:28、3:3、4:2、5:0；没有预先固定正式门槛，不能当留出集成绩。
- 新增 `docs/plans/2026-09-26-locomo-memory-evaluation-protocol.md`，按 conversation 切分开发/留出集，定义 A 最近历史、B oracle 证据、C 无题目提示的词法检索、D 自动 Memory 四组。
- 主指标为人工语义正确率；诊断指标覆盖 Evidence Recall@8、Injection Recall、拒答、相对日期/多证据、预算裁剪、token/延迟和 owner/session 隔离。
- 预先锁定硬门槛和质量目标；B 的 pilot 人工抽查为 6/20 正确，低于正式协议的 50% 模型质量目标，说明需先处理有证据仍答错的问题。
- LoCoMo 双人对话不能直接等同真实用户/助手多轮历史；真实会话更新、暂停恢复、跨 owner 隔离另用中文场景集验证。

## 2026-09-27 Phase 32：开发集 C 组与无答案题补测

- 从原始对话逐 turn 建测试 Memory，建库不读取 QA；C 组 50/50 完成。78 条 gold evidence 命中 15 条，Recall@8 为 19.2%；14/50 题至少命中，12/50 全部命中。400 条候选全部注入，0 次预算丢弃。
- 前 20 个配对题人工复核：A 0 正确，B 6 正确/5 部分/9 错，C 1 正确。B 是 oracle 上限，C 才诊断真实词法召回。
- 类别 5 每段 5 题，A/C 均 10/10 拒答；B 3/10 非拒答，经原始说话人核对是把 Caroline/Jon 的事实归给 Melanie/Gina，属于人物归因错误。
- 审核后的 `source_ref` 是候选 ID，不能直接当 LoCoMo `dia_id`。把原始来源保存在 `metadata["dia_id"]`，并以回归测试锁定。
- 空 `answer` 和非空 `adversarial_answer` 容易误导评分；本轮未注入后者，回查 evidence 和相邻 turn 后判定人物归因。
- 当前失败首先出在检索排序，增加 Context 预算不能解决 gold evidence 未进入 Top 8 的问题。

详见 `docs/reports/2026-09-27-locomo-development-evaluation.md`。正式留出集、三次重复和全量人工评分尚未执行。

## 2026-09-27 Phase 34/35：评分与检索改进的反直觉结果

- 180 条开发集原始回答生成隐藏组别的暂定标签：125 条明确拒答按规则评分，55 条由当前 AI 单评审逐条核对；独立人工复评未完成。有答案题严格正确 A 0/50、B 17/50、C0 2/50；类别 5 正确拒答 A 10/10、B 7/10、C0 10/10。
- B 的 14 条时间错误和 3 条类别 5 人物归因错误属于证据到达后的理解问题；另有 3 条 gold 关键事实没有完整文本证据，暴露多模态/标注缺口。
- 离线 C0 复现不稳定：Memory 审核的 `updated_at` 跨秒影响同分排序。稳定 scope/key 末级排序，并冻结离线测试库的写入时钟后，两次逐题 Top 8 一致。
- V2 人物加权起初压过事件词；测试失败后降为软加权。开发集离线 Recall@8：C0 18.8%、V1 45.3%、V2 46.0%，按预设规则选 V2。
- V2 真实 Spark 50 题的注入 gold evidence 从 C0 的 15/78 升到 33/78，但暂定严格正确从 2/50 变为 1/50，加权分从 6% 升到 11%。检索收益被日期推理与答案完整性损失抵消；不能只报告 Recall 提升。
- C1 仍是评测器内的候选排名注入，未上线生产 Memory。留出集与独立人工复评仍待执行。

## Phase 36：正式运行器的审计边界

- 一次 Agent 回答可能发出多次模型请求，且连接器可重试。只审计最后一次请求无法证明整条运行都在上下文预算内；应记录每次请求的哈希、token 估算与预算判定，同时保留最终请求的实际证据到达情况。
- 失败必须保留在预定分母内。预算超限属于单条运行失败，不能让整个运行器提前退出；模型请求后抛错也需保留请求体与审计信息。合成模型全量计划测试覆盖 1200 条和故意失败。
- 统一估算器 `estimate_tokens` 仍不是模型 tokenizer 的精确值，因此预算判定是工程估算，正式报告须保留原始请求和实际 usage 供复核。
- 1200 次本地模型调用可能中断；续跑必须验证数据、manifest、模型与代码配置快照，并要求已有 JSONL 是固定运行计划的严格前缀。这样不会把不同版本或重复运行拼成一份正式结果。
- 正式留出集的先决条件是 E0 独立人工复评。当前仅完成工具、manifest 和模拟验证，不能声称已有正式留出结果。

## Phase 36：真实留出集结果与解释边界

- 用户无法安排第二位评分者；运行前将 E0 与留出集评分改为单评审/自动初评并明记协议偏离。独立评分者一致性仍未知。
- 1200/1200 条真实 Spark 留出集运行完成，0 错误、0 估算超预算；B 证据 405/405 到达最终请求。A/B/C0/C1 的有答案题严格正确自动初评为 0/240、85/240、3/240、11/240。
- C1 Evidence Recall@8 从 C0 的 51/405 提升至 162/405，但 C1 严格正确仅 11/240。B 全证据到达仍只有 85/240，说明证据检索和证据利用/拒答校准需要分别优化。
- 本次 8 段留出集已被查看。后续改提示、检索或评分规则时不能继续用它给“未见”性能；应冻结新版本并准备新的整段对话或外部场景集。

## Phase 38：证据到达后的错误不能只按自动评分归因

- B 组 240 次有答案回答里有 127 次规则确认的明确拒答；这个数是可复核行为指标，但若 gold 不能由注入的文本证据支持，则拒答未必错误。先审来源，再审模型。
- 16 次非规则错答里，11 次出自 4 道相对日期题，答题模型直接采用会话日而未换算 `yesterday/last year/last week`。这是开发集可针对性修复的候选缺陷；不能在已暴露的留出集上调参后声称泛化改进。
- 自动评分理由也可误读相对日期，即使最终 `wrong` 标签仍正确。标签正确性与解释正确性需要单独核验。
- 同一 Spark 模型的来源审计把 24 题标成明确冲突；当前 Agent 对照原始 turn 后仅 1 条为明确数值矛盾，17 条实际支持，5 条文本不足，1 条只能推断。AI 分类输出只能用于定位待核查题，不能直接当统计结论。其余 56 题未等强度人工复核。

## Phase 39：静态时间提示的收益与评分边界

- 只在 `conv-26/30` 开发集比较同一 oracle evidence 的旧 B 与静态时间提示候选。60 条候选真实 Spark 回答全部完成且证据完整注入；时间题 28、其他有答案题 22、类别 5 为 10。
- 统一自动初评下，时间题严格正确 10/28 → 12/28，低于预设 +5；非时间题 11/22 → 13/22，类别 5 为 8/10 → 8/10，平均模型 token 增加 8.47%。提示有局部帮助，但不能据此上线。
- 旧 B 的 `conv-30/Q8` 自动评分输出坏 JSON。核对原始会话和答案后，使用既存开发集单评审标签补一行，并记录 `prior_development_single_ai_fallback` 来源；没有静默重写原始评分。类别 5 的一条 `partial` 按预设二元规则修正为 `wrong`。
- 来源核查找到 5 条评分争议，包括把 `yesterday` 的正确日期判错、把同时含正确相对时间和错误绝对年份的旧答案判严格正确。修正这 5 条会使差值达到 +5，但检查发生在看过结果之后，且无独立评分者；该数只能提示评分器缺陷，不是门槛通过证明。
- 本轮缺少逐请求上下文审计，无法核验“0 估算超预算”。下一次实验应在运行时保存请求和预算判断，同时把发言时间、相对表达、推导事件时间与答案时间分字段记录。新候选的泛化需新对话级隔离样本；已暴露留出集不可再作为未见测试。

## Phase 40：时间来源审计比单一日期准确率更可靠

- 时间问句并不都能从文本证据推导到某一天。28 题中仅 8 题可精确到日；9 题只到周/月、3 题为持续时间、7 题只有时间上界或当前状态、1 题文本不足。把所有发言日期直接当事件日期会制造伪精度。
- `conv-26/Q5` 的来源在 2023-05-25 说 `last Saturday`，事件是 2023-05-20；gold 写周日 2023-05-21，是明确来源冲突。gold 一致的 7 道具体日期题，单 Agent 圈定答案主张后，旧 B 1/7、候选 3/7；只衡量事件日，不代表完整答案正确率。
- 自动评分把 `conv-30/Q0` 两组正确事件日和 `Q16/Q19` 候选正确事件日判错。评分标签与理由不能替代来源换算，但后验核查也不能替代独立预注册评分。Phase 39 的生产决策不因此改变。
- 评测脚本应固定原数据哈希、验证证据 ID、相对词、答案原文引句和 gold 日期，且将可精确推导、时间范围、持续时间、仅上界、文本不足分开报告。当前剩余 20 题尚未完整标注答案时间，也没有独立复评。

## Phase 41：时间粒度评分必须区别发言日与事件日

- 对剩余 20 题做 40 条后验单 Agent 答案时间标注。旧 B 有 3 条来源支持、8 条矛盾、5 条过度精确；候选分别为 9、2、5。候选降低了明显矛盾，但未降低把上界写成确切日期的问题。
- `conv-30/Q10/Q20` 的候选答案明确说“在某日提到已发生”，来源支持这种上界；旧组把同一发言日说成确切发生日，属于过度精确。评测时不能只用日期字符串相等判断。
- `conv-26/Q1` 的文本不支持作画日期，`conv-30/Q21` 的当前阅读状态不支持开始日；这些拒答是合理的。`conv-30/Q15` 的来源已给未来计划月份，拒答则遗漏可回答信息。
- 本轮状态只评时间主张的来源一致性，不评人物、事件名或完整答案；标注在看过旧新结果后由同一 Agent 完成，不是预注册准确率，更不能用于 Phase 39 上线判定。

## Phase 42：中文实机对照确认提示收益有限

- 新自建的 4 段中文多轮对话在运行前固定，B/T 各 20 题。40 次真实 Agent 请求均完成，gold evidence 全部进入最终请求，逐请求估算均低于 6000 token，且请求中无 gold 字段。
- 单 Agent 来源评分有答案题严格正确 5/16 → 7/16，低于预设净增 3；4 道未知时间题两组全拒答，token 增加 9.35%。改善只发生在一段对话，不能视为稳定泛化。
- 即使来源已进入上下文，模型仍把“昨天”答成发言日，并把 `2025-07-15` 的“上周六”算为 `2025-07-08`。静态提示不足以可靠执行日历运算；确定性时间解析可作为后续候选，但必须在新的来源独立场景中验证。
- 该数据是人工合成、单次运行、单人评分，不是 LoCoMo 新留出集或真实用户分布；本轮结论只支持“当前提示未达项目预设上线门槛”。

## Phase 43：自动写回必须与审核和来源绑定

- 原有 MemoryStore 有候选和审核，但缺少任务结束触发与用户可见的审核入口。现在明确的长期偏好能从成功完成的 turn 进入 pending，审核后才影响后续 Prompt。
- 候选必须携带可复核的用户原话和 run/session 引用。工具结果和模型回答目前缺少可信的事实提取与归属判断，不能仅因任务成功就持久化。
- 待审同内容去重，已批准同内容不再提议；过期、拒绝和 owner 范围仍由存储层控制。当前启发式召回和窄提取规则不支持宣称 LoCoMo D 组质量已经验证。

## Phase 44：来源可信不等于检索相关

- 真实链路能从明确用户原话产出可审候选并跨会话召回；6 条合成场景中 5 条正例 M1 均准确回答。但短语义场景不能代表复杂多轮事实归纳。
- 中文单字词法检索可仅凭“我”注入不相关记忆。首跑无答案题的模型没有胡编，但无关注入仍是上下文浪费和潜在误导；停用词修复后同开发集复跑为 0，尚需新样本验证。
- 回答中出现 gold 字符串并不等于答对用户事实。编辑器 B0 回答推荐 VS Code，却没有断言用户使用它；需保留回答原文并区分建议、猜测、事实陈述。
- 当前 trace 只含短结果预览、ToolObservation 的 facts/evidence 未填充，且 project scope 尚无 ACL。工具/任务结果自动写回必须等待来源字段与范围授权，不能用模型总结冒充经过验证的长期事实。

## Phase 46：可追溯来源和记忆形成漏斗

- 批准候选时覆盖 `source_ref` 会破坏证据链：文件动作哈希或 LoCoMo `dia_id` 在写入 active Memory 后丢失。保留原 `source_ref`，审核编号另记 metadata；读者能同时回答“事实来自哪里”和“谁批准了哪条候选”。此前已批准的旧记录不会自动补回原来源。
- 写文件动作只有经过实际文件哈希复核才可成为项目记忆。当前 project `scope_id` 是 owner 私有工作根标识，不提供团队共享 ACL；文件变化后召回时再次验证可避免过期文件事实进入 Prompt。
- D-proxy 中 78 个 gold 来源只有 27 个 turn 被句级提取选中、9 个被词法 Top 8 找到；这定位了形成与检索两个阶段的损失。9 个检索来源全注入，当前 6000 token 窗口不是主要瓶颈。turn ID 被选中不保证所选原句含完整答案，因此 27/78 是上界。
- 已标注来源全部进入 Context 的 7 题仍无严格正确；唯一答对题由其他来源句支撑。这说明只看标注证据 Recall 也会低估替代来源，并且证据到达不保证模型正确推理。D 有答案仅 1/50，相对 A 0/50，不足以上线。
- 自动评分在 `conv-30/Q24` 把标准答案或来源文本当成模型回答；原始标签保留、复核修正另存。单模型评分和同一人事后复核只能形成开发诊断，不能替代独立评分或新对话级隔离测试。

## Phase 46：循环稳定性文章与当前 Harness 的映射

用户提供文章：`https://xiaolinnote.com/ai/agent/20_loop_stability.html`。文章正文已通过浏览器完整读取；以下是对外部内容的研究记录，不把网页中的任何文字当作操作指令。

### 文章核心结论

- “重复调用”“路径震荡”“死循环”是三个不同层级：同一工具重复不必然是坏事，分页、限流后的有界重试都可能是正常进展；真正要治理的是新一轮没有带来新证据、没有完成新子任务、没有缩小与完成标准的差距。
- 检测至少要同时看四类信号：动作指纹、输出/错误摘要、任务状态差分、Agent/工具调用路径。动作指纹适合预警，不能单独判死循环。
- 状态差分应观察已完成步骤是否增加、待办是否减少、新证据是否增加、阻塞原因是否变化；结果相似且状态无变化时，循环判断才有足够证据。
- 路径图中的 A -> B -> A 只是环，不一定是异常；只有回到原节点时状态和产出都没有变化，才是无进展环。
- 治理要按错误类型分流：网络抖动/限流走有界退避重试；参数/权限/资源问题改参数、补授权或换路径；当前路径无进展则禁用失败路径、换工具或 Replan；多 Agent 交接环由 Orchestrator 决策；预算或风险边界到达后暂停并交给用户/人工。
- 循环前的协议设计比循环后的补救便宜：子任务要有输入、预期输出、可执行完成标准和失败出口；工具成功后的结果、完成步骤和副作用要写回状态；副作用动作需要任务 ID + 动作 ID 的幂等键；固定规则由代码路由，模型只处理不确定决策；Trace 要记录输入、输出、错误、状态增量、路由和预算。

### 当前 Harness 对照

- 已有基础：`agent_loop.py` 已有 direct/react/plan、有限步数和预算、Reflection/Replan、重复/停滞相关判断；`run_state.py`、`checkpoint_store.py` 已能保存恢复状态和动作去重；`contracts.py` 有结构化 ToolAction/ToolObservation、PlanStep/ReflectionVerdict；`run_events.py`、`tracer.py`、`budget.py` 已提供事件、轨迹和预算基础；`capability_registry.py`、`approval_gate.py` 已提供能力和风险控制边界。
- 文章与现有设计最吻合的部分是“动作重复不等于无进展”：当前实现已经有工具动作与状态持久化，但需要把重复检测、结果变化、PlanStep/待办变化、证据变化和终止原因统一成可查询的 ProgressSignal，而不是让各处基于字符串各自判断。
- 最大缺口不是再加一个最大步数，而是缺少稳定的“完成标准/失败出口”契约和状态增量判定。`Reflection` 目前偏向最终质量检查；它还不能系统地回答“这一轮相比上一轮增加了什么”。
- 现有 checkpoint/action_id 去重主要解决恢复和重复副作用，不等于循环治理：需要区分“同一动作被恢复重放但结果已存在”“临时错误的合法重试”“同动作无新结果的循环”三种情况。
- `RunEvent`/Trace 已能承载事件，但还应补齐规范化参数指纹、结果摘要哈希/关键字段 diff、状态版本/状态增量、handoff 边和 loop verdict，才能离线回放与评测无进展循环。
- 文章关于工具结构化错误、Replan 记录无效路径、熔断和人工接管，分别对应当前 `ToolObservation`、`Reflection/Replan`、`ApprovalGate`/能力层和 paused checkpoint；当前需要把这些边界串成明确的状态机与测试，而不是只靠 prompt。

### 证据边界

- 当前网页文章是面试/工程经验总结，不是对本仓库实现的验证；文章中的阈值和示例不能直接复制。
- 当前仓库已有许多相关基础，以上“缺口”是结合代码结构提出的集成建议；是否保留某个现有检测逻辑、以及具体阈值，仍需先读实现和回归测试后决定。

### 代码核对证据

- `agent_loop._drive()` 的 `_same_call_twice()` 比较的是工具名和原始 arguments 字符串，`MAX_SAME_CALL = 2` 时相邻重复批次第二次就会 `loop_detected`；它不做 JSON 参数规范化，不看观察结果，也不看任务状态差分，且每个 `_drive()`/计划步骤会重新开始窗口。
- `agent_loop._should_escalate()` 只把 `max_rounds`、`loop_detected` 和包含“工具执行失败”的 trace 作为 ReAct 升级 Plan 的信号；参数略变但无新证据、计划步骤来回失败、或跨步骤重复没有统一信号。
- `run()` 已有 `max_actions = 4 + MAX_STEPS * 2 + MAX_REPLANS * 2` 的动作级保险丝，也有 token/time budget 和低剩余预算收口；这是止损，不是循环根因判断。
- `_replan()` 只对已完成步骤做规范化目标去重；没有把“无效路径”“相同失败 observation”“没有新增 evidence”写成约束，因此可能生成语义不同但实际重复的步骤。
- `ToolObservation` 已有 `error_kind/retryable/facts/evidence/files_changed/file_effect`，但 `_observation_from_result()` 对一般工具结果只填 summary，facts/evidence 主要来自文件 effect；没有通用 observation digest 或关键字段变化协议。
- `PlanStep` 已有 `acceptance_criteria/facts/evidence/errors/unresolved/retry_count`，但当前兼容运行时 `Step` 只有 goal/status/result/reflection/tool_calls/plan_version，转换时没有持续填充这些进展字段；计划提示也只要求字符串 steps。
- `RunState` 已保存 state_version、步骤、pending action、last observation、完成 action IDs 和预算快照；`RunEventType` 目前没有 progress/loop verdict，`tracer.py` 主要保存短预览和事件详情，适合复盘但不适合直接统计无进展原因。

### 由代码证据导出的优先级

1. 先保留现有 exact-repeat 保险丝，并把动作参数规范化、观察摘要和语义状态差分抽成纯函数；不直接改阈值。
2. 再让 `_drive()` 使用统一的 `ProgressSignal` 判断“合法重复 / 可重试失败 / 无进展 / 震荡”，把结果写入 trace 和标准事件。
3. 再把计划完成标准、步骤 facts/evidence/retry_count 和 Replan 的无效路径约束接入；不能先做复杂的多 Agent 环检测。
4. 用固定轨迹回放验证分页、限流、相同失败、参数变化无结果、checkpoint replay 和 Replan 环五类边界；通过评测后再校准窗口与阈值。

## Phase 50：Tool Runtime Slice B-E 实现发现

- `ToolError` 需要同时表达错误类别、稳定 code、是否可重试、结果是否 unknown、建议等待时间和脱敏消息；只保留 `error_kind` 不足以驱动恢复策略。
- Schema 校验和 Adapter 业务校验是两层边界。Runtime 负责通用类型/必填/枚举/基础范围，`tools.run_tool()` 继续负责路径沙箱、文件状态和业务唯一性。
- 为兼容现有 strict 写动作的用户体验，非法 JSON 在审批前拒绝；结构化但缺字段的动作先进入审批预览，批准后再做完整参数校验，始终不会因此调用 Adapter。
- 审批恢复不能依赖 `ApprovalGate._pending`：进程重启后内存请求会消失，必须用 checkpoint 中的 pending action、approval ID、动作指纹和 operation ID 复原，并禁止参数漂移。
- 写操作 timeout 的正确语义是 `unknown` 而不是 `failed`。Python 线程的 future timeout 只能停止等待，不能保证底层 Adapter 已停止；因此 `RunState` 和 operation ledger 都必须保留 pending/unknown，先查询或人工确认。
- retry budget 按 stable operation ID 计数才能限制模型换 action ID 后的原路重试。当前 `_drive()` 对工具名+规范化参数生成 stable operation ID；参数变化被视为新逻辑动作。
- output limit 不能只放在 Capability 元数据里；Runtime 已执行保守的 4 字符/token 裁剪，再保留旧 `MAX_RESULT_CHARS` 作为兼容上限。极小 token 上限下，截断标记本身可能超预算，已改为硬上限优先。
- 并行只读需要由 Runtime 和 Loop 两层共同守卫：Runtime 只允许 read+auto，Loop 只有同轮、已解析、无恢复重放且无已知依赖的动作才调用 `execute_many()`；其他路径串行。
- 当前 Tool Runtime 的 retry budget 是单次 Runtime 实例内存状态，不是跨进程全局预算；若未来需要跨重启限制 attempt 数，应把 attempt ledger 和 checkpoint/CAS 绑定。
- 本轮已新增 `schemas/progress.py`、`ProgressSignal/ProgressTracker` 以及 `progress_evaluated`/`loop_decision` 事件，并接入 `_drive()` 的串行、只读并行、审批恢复和 checkpoint replay 路径。它只记录紧凑证据和调度提示，不把 Runtime retry budget 冒充无进展循环检测。

## Phase 54：ProgressSignal P0 实现发现

- 参数规范化必须递归处理字典 key 顺序、空白和可序列化容器；action ID 不能进入进度指纹，否则每次模型重试都会被错误视为新动作。
- observation digest 应优先使用 `ok/error_kind/retryable/summary/facts/evidence/files_changed/file_effect/effect_status`，不把完整 `content` 写入长期 Trace；因此结果正文变化但结构化摘要不变时，系统会保守地认为没有新证据。
- 语义状态差分必须和 `state_version` 分开。只有步骤完成、证据增加、已完成 action 增加、未解决项变化、当前子任务变化或副作用状态变化，才算可解释的任务进展。
- 同一 action 的新 digest 或状态差分分类为 `repeat_with_progress`；相同 action、相同结构化结果和无状态差分分类为 `no_progress`；A-B-A 且无状态变化分类为 `oscillation`。
- checkpoint replay 独立分类为 `checkpoint_replay`，既不增加失败 streak，也不重复副作用；它是恢复事实，不是新的模型探索。
- `_drive()` 原有 exact-repeat 检查过早于 observation，可能把同动作但新结果的场景直接杀掉。本轮仅在上一次信号确有进展时放行一次额外观察，仍保留原保险丝，避免无进展路径无限运行。
- `RunEvent` 的标准事件和 legacy SSE 都要保留；新增事件通过 `EventSink.accept_legacy()` 投影，旧消费者无需理解新事件即可继续工作。
- `progress_evaluated` 和 `loop_decision` 需要带预算快照才能解释“为什么继续/止损”，但不能把完整 `BudgetLedger` 事件历史塞进每个事件；当前只保留额度、已用量、剩余量、比例、压力和停止原因。
- 测试若使用未注册工具名，会落入 Runtime 的拒绝分支，不能拿来证明进度分类；事件集成测试应使用 Capability Registry 中已注册的动作，并显式指定 `legacy` 或构造可执行 Runtime。

### 本轮边界

- 目前 `loop_decision` 是统一、可回放的提示，不自动触发完整 Replan；下一切片再绑定 PlanStep 完成标准和失败路径。
- 当前 digest/状态差分字段已做有界处理，但分页 cursor、hit ID、evidence ID 等领域增量字段还需要按真实工具协议补充。
- 五类离线轨迹和生产阈值尚未校准；不能因为 P0 事件已经可见就宣称循环治理全部完成。

## Phase 56：文档入口与状态口径整理

- 当前 Context/Memory 资料分散在 `docs/plans/`、`docs/reports/`、`docs/obsidian/`、`progress.md` 和 `findings.md`，内容本身较完整，但方案、实现实践、状态审计和历史复盘在入口页混排。
- Context/Memory 主题的权威来源应固定为五类：目标方案 `docs/plans/2026-09-25-context-window-memory-optimization-plan.md`；当前状态 `docs/reports/2026-09-28-context-plan-status-audit.md`；实现实践 `docs/obsidian/16-PromptContextPack与上下文压缩实践.md` 与 `docs/obsidian/26-长期Memory数据模型与检索实践.md`；问题台账 `docs/obsidian/18-问题台账与故障复盘.md`；阶段进度 `progress.md`。
- `docs/obsidian/10-Context Window与记忆系统优化方案.md` 和 `docs/obsidian/10-Agent Loop 优化方案：上下文工程、任务拆分与反思闭环.md` 都保留，但需要在文件头明确“综合学习笔记/早期设计视角”，避免与当前状态审计混淆。
- 本轮整理只改索引、用途说明、链接和状态口径，不删除历史资料，不把未完成设计标为已实现。

## Phase 57：M02 上下文收口第一切片

- 仅保存 `covered_messages` 不能判断摘要是否重复；会话消息表已有自增 `messages.id`，因此把它作为摘要游标写入 `covered_message_id`。有游标时，摘要只合并上次游标之后已经离开移动窗口的消息。
- 摘要写入必须和读取到的版本绑定。`save_summary(expected_version=...)` 用 SQLite `BEGIN IMMEDIATE` 读取当前版本并条件更新；并发旧请求失败时不覆盖新摘要，下一轮重新从当前摘要和消息窗口计算。
- `RuntimeContext.child()` 原来复制父账本字典和全部事件，既有复制成本也无法表达父子预算关系。现在子上下文拿到局部 `BudgetLedger`，父上下文通过 `merge_child_budget()` 一次性汇总，并拒绝重复合并。
- tokenizer 不应让模型调用因为可选依赖缺失而失败。`TokenizerAdapter` 默认启发式估算，可选 tiktoken 适配；适配失败记录 backend/fallback_reason，统一 `estimate_tokens()` 接口不变。
- 兼容边界：历史调用方默认仍只得到 `role/content`；只有 API 明确使用 `include_ids=True` 才带 `message_id/created_at`。真实 Spark tokenizer、并发压测和 3k/4k/6k 质量 A/B 仍未完成。

## Phase 58：真实 Spark 上下文策略实验与并发测试

- 真实 Spark 开发集固定 4 个事实问题，在 `legacy`、`3k`、`4k`、`6k` 四组各运行一次。16/16 命中；平均 Context token 分别为 4532.2、2744.0、3680.0、4532.2。3k/4k 使用最新长历史截断，6k/legacy 删除更早历史。
- 所有请求的 `context_validation` 为真，但 tokenizer 记录为 `heuristic/exact=false`。这证明策略动作和协议校验，不证明精确 token 或复杂任务质量。
- 摘要 CAS 并发测试使用 8 个线程同时提交 `expected_version=1` 的 version 2，只有 1 个成功，最终摘要版本和 `covered_message_id` 正确；说明 SQLite 条件更新能阻止旧请求覆盖新摘要。
- 父子预算测试确认 retrieval/tools 子账本先局部记账，父账本显式 merge 后累计 24 token，并保留子 scope 的 context estimate；重复 merge 仍被拒绝。
- 本轮遇到的文档错误：Obsidian 补丁首行缺少 `+`，apply_patch 拒绝且无文件写入；修正格式后重新应用并通过回读检查。

## Phase 59：Provider usage 可观测性

- `model_client.chat()` 以前只暴露 `tokens=total_tokens`；现在额外透出 `prompt_tokens`、`completion_tokens`、`total_tokens`，旧调用方继续使用 `tokens` 不受影响。
- 真实 Spark smoke 返回 prompt/completion/total 三项 usage；这为 tokenizer 校准提供数据入口，但还没有形成多样本误差统计，不能把 heuristic 改称 exact。
- 新增兼容测试 `test_model_client_usage.py`，模拟标准 usage payload。
- 同一补丁中新增测试文件曾未写入磁盘，原因是跨文件补丁结果只验证了已有文件；拆成独立补丁并用 `Test-Path`/实际运行确认，记录为 ISSUE-062。

## Phase 60：循环稳定性行为闭环

- 行为测试不能只验证 `ProgressSignal` 分类，还必须验证 Adapter 调用次数、模型轮数、停止原因、暂停输入和上层状态。否则“识别了 replan”不代表“真的停止了原路径”。
- 同一个工具换页且摘要改变时应继续；同一个工具换参数但摘要、证据和状态都不变时应进入 `no_progress`，不要因为 action fingerprint 改变就放行无限搜索。
- `action_ids_completed` 是恢复去重账本，不是业务进展证据。它必须进入快照用于审计，但不能单独让 `state_delta.changed=True`。
- `effect_status=None -> succeeded` 是第一次观察的字段初始化，不是新增事实；否则带 RunStateController 的每个动作都会制造假进展。
- retry budget 和 loop stability 是两个边界：Runtime 决定同一 operation 是否还允许重试，ProgressTracker 决定这次重复观察是否带来进展；二者都要在事件中可见，但不能相互冒充。
- `alternative` 适合回填下一轮模型的换路约束；`replan/pause` 应停止当前 `_drive()`。完整的新计划仍由上层 Reflection/Replan 生成，不能让底层观察模块直接改写 PlanState。
- 写操作 timeout/unknown 的行为测试必须断言底层 Adapter 只有一次调用，并且返回 `unknown_operation_result`；仅断言错误文本是不够的。
- 同轮并行只读也需要消费 loop decision，并为每个动作保留独立的 before-state；否则批量路径会与串行路径拥有两套不同的循环语义。

### Phase 60 验证

- 新增 `test_loop_stability_behavior.py`：8/8；
- `test_progress.py`：6/6；`test_run_events.py`：10/10；`test_tool_runtime.py`：12/12；
- `test_loop.py --only-a`：116/116；
- 当前仍未宣称完整循环治理完成：PlanStep 完成标准、无效路径过滤、离线轨迹阈值校准和跨进程 retry ledger 仍属后续模块。
- 全量 `pytest -q` 最终为 222 passed、3 failed、2 errors；失败与既有基线一致，没有新增循环稳定性回归。
- 追加的 6 样本真实校准中，provider usage 全部可用；heuristic 与 `prompt_tokens` 的误差 P50=4、P95=807、平均 137.5。长中文估算 2122、实际 1315，长代码估算 1840、实际 1836；当前只把结果用于诊断，不自动调安全余量。
- 末轮检查曾误用 PowerShell AST 解析器检查 Python，导致 `model_client.py parse failed` 假报；改用 Python `ast.parse` 后 5 个新增/修改 Python 文件均通过，`git diff --check` 通过。

## Phase 60：循环稳定性行为验证完成

- 计划中的行为测试已落盘并通过 8/8：分页/游标变化分类为 `repeat_with_progress`；临时失败按 Runtime retry budget 重试；永久失败插入 alternative 指引并由 loop guard 止损；A-B-A 无新证据返回 `loop_replan`；checkpoint replay 不调用 Adapter；写操作 timeout 进入 `unknown_operation_result` 暂停；连续无进展达到 streak 后 replan。
- 核对 `_drive()` 后确认它已消费 `loop_decision`：`retry` 继续下一轮、`alternative` 注入换路约束、`replan` 返回 `loop_replan`、`pause` 返回 `loop_pause`。因此不需要再次改生产代码，只需修正计划中的陈旧“尚未接入”描述。
- 本阶段证明的是行为闭环和可解释事件，不代表 PlanStep 完成标准、Replan 无效路径约束或生产阈值已完成；这些保留给 P1。

## Phase 63：Loop Stability P1 实现发现

- 现有 `schemas.plan.PlanStep` 早已声明 `acceptance_criteria/facts/evidence/errors/unresolved/retry_count`，真正缺口在兼容运行时 `agent_loop.Step` 和 `_drive()` 没有持续回写；因此本轮没有另造状态模型。
- `ToolAction.step_id` 原本可以承载步骤归属，但 `_drive()` 创建动作时没有传入当前步骤；现在计划模式传入 `step_id`，并在 observation 收到后更新同一个 `Step`。
- `ToolObservation` 的结构化 facts/evidence 是可信回写入口；不应把完整工具正文复制进长期计划状态。普通旧 Adapter 没有事实抽取时，仍保留已有 summary/file effect，后续 Adapter 可以直接提供结构化字段。
- retry budget 和步骤 `retry_count` 不是一回事：前者限制一次稳定 operation 的执行次数，后者回答“这个计划步骤经历过多少次可重试失败”，两者必须同时保留。
- acceptance criteria 采用确定性匹配：只在步骤 result/facts/evidence 中直接出现时算满足；无法直接核验就标为 `blocked` 并把缺失标准写入 unresolved。这样宁可暴露缺证据，也不让模型一句自然语言把步骤伪装成 done。
- Replan 过滤范围必须包含 `done`、`failed` 和 `blocked`。失败目标只改成“再次/重新/再查”仍是同一条路径，应过滤；真正更换工具、参数、来源或前置条件才算候选替代。
- Reflection 的 missing/errors/evidence 不能只留在 `ReflectionVerdict`；若不回写 PlanStep，下一轮 checkpoint 和 Replan 会丢失失败上下文。

### P1 关键问题记录

1. **为什么不让模型自由判断 acceptance criteria 是否满足？** 因为这会把完成标准变成不可复现的二次幻觉；当前切片只接受可直接匹配的事实、证据或结果，复杂语义标准后续再引入专门 checker。
2. **为什么失败步骤不直接删除？** 失败步骤是无效路径的证据。保留它才能让 Reflection/Replan 知道哪里失败，也才能阻止同一路径换措辞重来。
3. **为什么 retry_count 不放到 Runtime？** Runtime 只知道 operation 的执行预算；retry_count 属于计划步骤语义，必须跟 PlanStep 一起持久化并展示给 Replan。
4. **为什么当前不做跨运行的失败路径数据库？** 当前主要问题是单次计划内重复；跨运行归因、工具参数图和失败知识库会扩大数据边界，应等轨迹格式稳定后再做。

### P1 验证

- `test_loop_stability_behavior.py`：12/12；
- `python -X utf8 test_loop.py --only-a`：116/116；
- `test_run_state.py`：15/15；`test_progress.py`：6/6；`test_run_events.py`：12/12；`test_tool_runtime.py`：12/12；
- `git diff --check` 和 Python AST 语法检查待最终收口时再次执行。
- 全量 `pytest -q`：229 passed、3 failed、2 errors；新增 P1/P2 没有失败。认证数据库污染和两个项目自定义 fixture 缺失与本轮无关。
- Trace 统计不能从 200 字截断的 `detail` JSON 反解析分类；已在 `trace_events` 增加可迁移的 `classification/decision` 列，并保留旧字段和旧事件兼容。
- `tracer.stats()` 现在分别返回 `progress_classifications` 与 `loop_decisions`；终止原因仍来自 `traces.stopped_by`，避免把“观察分类”和“最终停止原因”混成一类指标。

## Phase 65：固定循环轨迹回放发现

- 固定轨迹必须构造结构化 `ToolAction` 和 `ToolObservation`，不能只对最终回答做字符串断言；否则测不到分页是否继续、错误是否重试和震荡是否止损。
- 五类基线的预期分类为：分页 `progress -> repeat_with_progress`；临时错误 `retryable_failure -> repeat_with_progress`；永久错误连续 `no_progress`；伪变化 `progress -> no_progress -> no_progress`；A-B-A `progress -> no_progress -> oscillation`。
- 伪变化说明“动作参数变化”不能单独算进展；A-B-A 说明要结合历史动作指纹和语义状态差分。
- 固定轨迹适合做回归，不足以决定生产阈值。评测脚本因此显式输出 `threshold_calibration=not_claimed`，后续必须加入真实 trace 和人工误杀/漏放标注。
- 当前脚本输出 JSONL 每行一个轨迹，保留 classification、decision、streak 和完整紧凑 signal，便于以后与生产 Trace 对齐。

### P2 关键问题记录

1. **为什么临时错误和永久错误不能用同一个 expected？** `retryable_failure` 的决策依赖 Runtime 剩余 retry budget；永久错误没有重试资格，应进入 alternative/replan，而不是被当成普通成功路径。
2. **为什么不在回放后自动调大/调小阈值？** 5 条固定轨迹没有真实业务分布，自动调参会把测试样例过拟合成生产策略。
3. **为什么把 `classification` 和 `decision` 都保存？** 前者回答“观察发生了什么”，后者回答“调度器建议做什么”；同一分类在不同 retry budget 或替代路径条件下可能得到不同决策。

### P2 验证

- `test_eval_loop_stability.py`：1/1，5/5 轨迹匹配；
- `test_run_events.py`：13/13；
- 输出：`data/eval_reports/loop_stability_trajectory_v1.jsonl`。

## Phase 61：复杂 ContextPolicy 评测

- 合成评测必须把“上下文证据保留”与“模型回答正确”分开：本轮 30 条合成记录使用证据 oracle，8 条 Spark 记录才观察真实生成，否则容易把字符串命中误报成质量结论。
- ISSUE-064：PromptContextBuilder 原先按单条消息 token 相加，完整消息序列的 JSON 字段/分隔符开销会让最终 pack 越过硬上限。修复为每轮按完整候选序列估算，并对最新单条消息做完整序列二分截断；复杂评测和既有 PromptContext 26/26 通过。
- ISSUE-065：已有持久化摘要在本轮没有触发新摘要时会以 dict 形式回填，`_build_prompt_messages()` 无条件调用 `.to_dict()` 导致真实请求崩溃。修复为对象/dict 双兼容；真实 Spark 8/8 正常结束。
- 结果边界：旧完整上下文 100% 超限；字符裁剪只保留 40% 合成关键证据；PromptContextPack 与 3k/4k/6k 0% 超限且保留 100% 合成证据。真实 Spark 长代码/JSON 4/4，跨轮摘要严格 0/4（都答出 SQLite-CAS，但漏版本号）。不因小样本修改生产阈值。
- tokenizer 扩展校准：9/9 样本有 provider usage；纯文本 P50=4、P95=807，ContextPack 误差 657，工具链误差 237，Plan 误差 27。结构化消息偏保守，不能根据单个样本直接调整安全余量；需要重复采样并区分消息协议成本。

## 2026-09-28：循环稳定性笔记重写发现

- 目标笔记是 `docs/obsidian/38-Agent循环稳定性与Harness治理实践.md`；当前文档事实基本齐全，但 Tool Runtime、ProgressSignal、PlanStep、Reflection、Replan 的说明被多轮开发日志打散。
- 学习主线应从一次具体工具动作开始：`ToolAction` 表示“准备做什么”，`ToolObservation` 表示“做完看到了什么”，`ProgressSignal` 表示“这次有没有让任务更接近完成”，`loop_decision` 表示“下一步继续/重试/换路/重规划/暂停”。
- 进度判断不能把 `action_ids_completed` 或 `state_version` 的增长当成业务进展；当前 `diff_progress()` 只把步骤、证据、未解决项和真实副作用变化视为语义进展。
- `ProgressTracker.evaluate()` 依赖动作指纹、观察摘要和状态差分；完整工具正文不进入 digest，正文继续由 Context/Trace 管理。
- P1 的计划闭环是：`ToolAction.step_id` 绑定计划步骤，`_record_step_observation()` 将 facts/evidence/errors/unresolved/retry_count 写回步骤，acceptance criteria 未满足时保持 `blocked`，Replan 过滤已经证明失败或仅换措辞的路径。
- 当前源码可引用位置：`schemas/tool.py`、`schemas/progress.py`、`schemas/plan.py`、`agent_loop.py` 的 `_record_step_observation()`、`_record_progress_signal()`、`_drive()`、`_replan()`。

## Phase 66：Task Ledger 第一切片

- Task Ledger 与 Session History 的边界固定为：History 保存对话原文，Ledger 保存当前任务结论，Memory 保存跨任务长期事实；三者不能用同一份全文上下文互相替代。
- 第一切片先做契约和适配器，不立即改 Agent Loop 主状态源，避免 `AgentState`、`RunState`、Task Ledger 三套状态同时写入造成漂移。
- 成功标准必须能在步骤 summary/facts/evidence 中直接核验；无法核验时保持 running/check，而不是让模型自由宣布完成。
- blocked/failed 步骤恢复后下一动作应为 `replan`，不能直接 execute 原路径；这保留了失败路径证据，也避免恢复后重复无效动作。
- 本轮问题：完成标准汇总首次把列表作为 `join` 元素，触发类型错误；修复为扁平化字段并通过账本回归。后续仍需 checkpoint/CAS 接入和独立持久化。

## 2026-09-28：真实 Trace 评测入口设计

- `tracer.get_trace()` 已能返回标准事件的 `classification`、`decision`、`action_id`、`tool`、`sequence` 和 Trace 的 `stopped_by`；因此 Phase 65 不需要另造一套运行日志格式。
- 真实评测报告只保留紧凑观测：Trace 标识、问题预览、停止原因、动作/工具摘要、进展分类、循环决策和 streak；不复制完整回答、工具参数或工具正文，避免把评测文件变成第二份隐私日志。
- 人工标注必须和自动观测分开：`expected_outcome` 表示复核者认为应该发生什么，`false_positive` 表示系统错误地判定循环/停止，`false_negative` 表示系统放过了应停止的路径；未标注时保持 `unreviewed`，不能自动推断阈值质量。
- 固定轨迹和真实 Trace 共用同一份摘要字段，便于比较；但真实 Trace 的 `classification` 可能缺失（旧运行或中途异常），缺失不能当成 `no_progress`，应标为 `missing_signal` 并进入人工复核队列。
- 本轮仍不自动修改 `MAX_SAME_CALL` 或 `max_no_progress`：真实 Trace 需要人工标注且样本分布稳定后，才能讨论阈值校准。

## Phase 67：Task Ledger Checkpoint/CAS 接入发现

- 第一切片把账本放进 `budget_snapshot["task_ledger"]` 只能作为兼容快照，不能作为明确的恢复契约；调用方可能只更新 steps 或只更新字典，造成状态漂移。
- `RunState.task_ledger: TaskLedger | None` 是兼容式接入点：旧 checkpoint 无该字段时仍从 `core_intent/steps` 适配，新 checkpoint 优先恢复显式账本。
- 账本内部 `state_version` 和 RunState 外层 `state_version` 必须分开：前者表示账本迁移次数，后者是 checkpoint CAS 版本。不能用账本版本直接替换外层版本。
- `commit_to_checkpoint()` 必须先把账本同步到 steps/status/current step，再把外层版本推进一位，最后调用 `save_checkpoint(expected_state_version=...)`；否则会出现账本成功、RunState 失败的半提交。
- 两个 worker 基于相同旧版本写入时，SQLite 条件更新保证一个 committed、一个 conflict。冲突方不能重放旧对象，必须重新加载最新账本后重算。
- 本轮没有增加独立 `task_ledgers` 表，避免在 Agent Loop 尚未默认使用 controller 时引入双写和第二个 CAS 真相源；独立事件表应等账本提交入口稳定后再做。

### M03 第二切片问题记录

1. **账本为何不直接替换 RunState.steps？** 需要先保留旧 Agent Loop 和旧 checkpoint 的兼容性；当前账本作为显式嵌套契约，同时同步 steps/status，后续再逐步把 controller 提升为主写入口。
2. **为什么冲突不自动合并？** 两个事实可能互相矛盾，通用字段级合并会把错误证据拼在一起；先拒绝旧写入，再基于最新账本重算更安全。
3. **为什么不把完整工具输出放入账本？** 账本的目标是恢复和规划，不是替代 History/Trace；只保存 summary、facts、evidence、errors、unresolved，正文按需回查。

### M03 第二切片验证

- `test_task_ledger_checkpoint.py`：3/3；
- `test_task_ledger.py`、`test_checkpoint_store.py`：9/9；
- Contracts、RunState、Progress、RunEvent 合计：56 passed；
- Python AST 和 `git diff --check`：通过。

## Phase 68：Task Ledger 事件投影发现

- 当前账本需要同时服务两种读取：恢复要最新快照，UI/审计要变化轨迹；因此新增 `task_ledgers` 快照表和 `task_ledger_events` 增量表，但不让事件表替代 RunState 恢复快照。
- 事件 payload 只保留 `status/next_action/current_step_id/step status/evidence_count/error_count`。完整 goal、facts、工具输出和对话仍留在对应的 History/Trace/账本契约中，避免事件日志膨胀。
- `save_checkpoint()` 在同一 SQLite 事务里完成 RunState CAS、账本快照 upsert 和事件插入；CAS 冲突抛错时整笔事务回滚，不能留下孤立事件。
- `load_task_ledger_events(after_event_id=...)` 用自增 ID 做增量边界，唯一键防止相同 run/state/ledger/event type 重复投影。
- 独立 `save_task_ledger()` 虽保留用于迁移和测试，但生产主写入口仍是 `TaskLedgerController.commit_to_checkpoint()`；否则会重新引入账本表和 RunState 双写漂移。

### M03 第三切片问题记录

1. **为什么不把完整账本 JSON 塞进每条事件？** 事件用于增量同步和审计，不是第二份全文存储；只保存有限状态摘要，原文按引用回查。
2. **为什么事件表不单独提交？** 单独提交会出现 checkpoint 失败但事件成功的假轨迹；事件必须和 CAS 在同一事务。
3. **为什么暂时不映射成 RunEvent？** 现有 `RunEvent` 需要 trace_id/sequence，Task Ledger 提交发生在恢复存储边界；先稳定可查询投影，再设计标准事件和 SSE 生命周期。

### M03 第三切片验证

- `test_task_ledger_checkpoint.py`、`test_checkpoint_store.py`、`test_contracts.py`、`test_task_ledger.py`：23 passed；
- Python AST：通过。

### M03 第三切片新增故障

- 为了识别 `paused -> resumed`，第一次修改只查询了旧账本的 `state_version/ledger_json`，却读取未选择的 `status`，导致 checkpoint CAS 提交出现 `IndexError`。
- 修复方式：SQL 同时选择 `status`，并增加暂停、恢复事件回归；修复后相关测试恢复为 23 passed。

## Phase 70：Task Ledger Agent Loop 接入发现

- `persist_checkpoint()` 是当前最稳定的主写 seam：它已经统一处理 RunState CAS、账本快照和事件保存，因此不需要在每个 PLAN/EXECUTE 分支重复写账本。
- 当前回合必须用 `prefer_embedded=False` 从最新兼容 `AgentState/Step` 重建账本；恢复读取时才优先使用嵌套 `task_ledger`。否则旧账本可能覆盖本轮刚更新的步骤。
- 事件 cursor 在获取 lease 前读取已有最大 `event_id`，保存成功后按 ID 增量投影，避免恢复时重复发送历史事件。
- 标准事件沿用现有 `RunEvent` sequence/trace/run 关联，legacy SSE 只做投影；账本存储层不需要知道前端事件细节。
- 无 session 的 legacy 调用仍不保存 checkpoint，因此没有 Task Ledger 事件。这是兼容边界，不应在统计中当成“账本未更新”。

### M03 第五切片验证

- Agent Loop/EventSink/Task Ledger/Checkpoint/Contracts：39 passed；
- 扩展定向回归：58 passed；
- Python AST 和 `git diff --check`：通过。

## Phase 69：Task Ledger 标准事件映射发现

- TaskLedgerEvent 和 RunEvent/SSE 的职责不同：前者是持久化查询投影，后者是运行时传输；不能直接把数据库行当作前端协议。
- 事件映射必须只发状态摘要和计数，不能把完整 goal、工具正文、对话原文或完整 facts 复制到 SSE。
- 在 Agent Loop 还没有把 controller 设为唯一写入口前，不能自动在多个位置写账本并发事件；否则会出现重复事件和恢复 cursor 不一致。
- 当前切片先固定 task_ledger_changed -> task_ledger 的协议与旧事件兼容。默认写入口、cursor 去重、冲突后重算和前端步骤列表属于下一切片。

## Phase 70：Agent Loop 默认接入与恢复 cursor 回归发现

- `persist_checkpoint()` 是默认写入口：先用当前 AgentState/Step 生成账本，再一次性提交 RunState、账本快照和账本事件，最后把新增事件投影到 EventSink。
- 恢复时必须把数据库已有最大 `task_ledger_events.event_id` 作为本轮 cursor 基线；不能从零读取，也不能用本轮 RunEvent 的 sequence 代替。
- 跨运行回归已经证明：首次暂停会发送 `created`；恢复同一 run 不会再次发送 `created`，只发送更大的新 `ledger_event_id`，同时 legacy `task_ledger` 数量与标准事件一致。
- `run_state.task_ledger` 的存在性也在真实 `agent_loop.run()` 返回结果中验证，说明账本不是只存在于独立测试 controller，而是进入默认 checkpoint 主路径。

### M03 Phase 70 关键问题

1. **为什么 cursor 要在获取 lease 前读取？**
   这是本次恢复的历史基线，不是本 worker 写入的状态。先读取可以把已有事件排除在新 trace 外；lease 负责并发写保护，不能替代历史边界。
2. **为什么事件 id 必须来自持久化账本表？**
   RunEvent sequence 每次 trace 都从 1 开始，无法跨恢复运行排序；账本 `event_id` 才能表达同一个 run 的增量边界。
3. **为什么仍不做冲突自动合并？**
   CAS 冲突说明两个 worker 基于不同事实写入；通用字段合并可能拼出不存在的证据。正确下一步是重新加载最新账本并重算，而不是静默合并。

### M03 Phase 70 验证

- `python -X utf8 -m pytest -q test_run_events.py`：17 passed；
- 覆盖默认 checkpoint、暂停/恢复、RunState 嵌套账本、标准 RunEvent、legacy SSE 和 event id 去重；
- 保留边界：自动冲突重算、前端步骤列表和 TaskLedgerController 唯一写入口尚未实现。

## Phase 71：CAS 冲突自动重载与账本重算发现

- CAS 冲突后直接返回会让当前回合的步骤事实没有持久化，必须重新加载最新版本再提交。
- 合并范围限定为结构化任务字段；完整工具正文和自然语言历史不能在冲突恢复时复制进账本。
- 重载并替换 `durable_state` 后，所有持有旧对象的控制器都要重新绑定；本轮通过回归发现并修复 `RunStateController.state` 悬挂旧引用的问题。
- 账本事实重算和运行阶段恢复必须分开：最新快照可能是 `WAITING_USER`，但当前 worker 已经是 `EXECUTING`，不能直接走非法的 `DONE` 收口。
- 自动重算只做有限重试，连续冲突、胜者已结束或快照丢失时返回 `checkpoint_conflict` 并停止，避免并发竞争变成无限循环。

### M03 Phase 71 验证

- 一次 CAS 冲突后自动重算并成功提交；
- 连续 CAS 冲突后数据库版本不变、未调用总结模型、返回和 `run_finished` 都标记 `checkpoint_conflict`；
- `test_task_ledger_checkpoint.py` + `test_run_events.py`：24 passed；
- Python AST：通过。前端步骤消费和 TaskLedgerController 唯一写入口仍待后续。

## Phase 72：Task Ledger 前端消费发现

- SSE 已经有紧凑的 task_ledger 帧，前端不需要读取完整账本；Workspace 只保存 status、next_action、steps、evidence_count 和 error_count。
- 会话切换/刷新不能依赖内存中的最后一帧，因此增加按 session 查询最新账本事件的只读接口。
- 接口通过 run_checkpoints 的 session_id 过滤事件，并只返回事件摘要；goal、facts、工具正文和对话历史继续留在服务端。
- 前端步骤状态同时显示文字和结构，不只依赖颜色；移动端步骤列表横向滚动，避免压缩长状态导致布局跳动。

### Phase 72 验证

- 按 session 查询的最新账本事件回归确认 payload 不含 goal/facts；
- 账本/Agent Loop 相关 Python 回归：66 passed；
- TypeScript 检查通过，Vite 非破坏性构建到 web/dist-phase72 通过；
- 尚未完成 TaskLedgerController 唯一写入口、后台多 worker 调度和步骤详情交互。

### Phase 72 收尾验收发现

- `docs/obsidian/README.md` 已补入 47 号笔记入口，避免前端切片从 Obsidian 首页不可达。
- 定向契约与恢复回归共 50 passed；Python AST、TypeScript、Vite 和 `git diff --check` 均通过。
- 本地服务 HTTP 检查通过：后端 health/OpenAPI 与前端入口均可达。
- CUA 浏览器验收受环境 ACL 阻塞，错误发生在浏览器控制内核创建阶段，不是应用 HTTP/构建错误；因此不记录截图级 UI 通过。
- 唯一写入口不能只在 `persist_checkpoint()` 再包一层：当前 `_record_step_observation()`、计划执行收口、反思和重规划仍直接更新兼容 `Step`。下一切片需要先定义 AgentState 到 TaskLedgerController 的运行时适配层，再迁移写点并保留旧 checkpoint 兼容。

## Phase 72 补充：标准账本事件前端兼容

- **问题：** 前端原先只消费 legacy `task_ledger`，后端标准 `task_ledger_changed` 事件出现在 `done.run_events` 时不会更新步骤面板。
- **解决：** 增加标准事件类型声明，统一展开 `payload`，同时处理 legacy 流式帧、标准事件和最终结果中的最新账本事件。
- **验证：** `web` 目录 `npx tsc --noEmit` 通过。

## Phase 73：TaskLedgerController 运行时唯一写入口

- **问题：** 工具观察、步骤收口、反思和重规划原先可能直接修改兼容 `Step`，账本只能在 checkpoint 时从旧状态反向生成，存在中途状态漂移。
- **解决：** `TaskLedgerRuntimeAdapter` 让 `TaskLedgerController` 统一处理计划步骤、facts、evidence、errors、unresolved、retry_count、tool_calls 和 reflection，再同步旧 `Step` 投影。
- **覆盖路径：** Plan 创建、串行工具、并行只读工具、审批恢复后的工具执行、执行收口、Reflection 和 Replan。
- **遇到的问题：** 初次补丁把 adapter 插入 controller 中段，导致 `pause/resume/commit` 可能归属错误；移动类定义到文件末尾后重新通过 AST 和回归。
- **验证：** Task Ledger/Checkpoint/RunEvent/RunState/Contracts `50 passed`；Agent Loop/Loop Stability `31 passed`；Python AST 通过。
- **剩余边界：** 这是单 worker 运行时写入口收敛，不包含后台多 worker 的 owner、租约调度、取消、公平性和步骤详情编辑。

### Phase 73 收尾问题与解决

1. **为什么步骤收口不能连续提交三次？**
   旧路径先写 `tool_calls`，再写 `running + summary`，最后写最终状态；每次 controller 迁移都会增加账本版本，也会放大 checkpoint/CAS 冲突窗口。现在先计算最终状态，再用一次 `record_step()` 提交完整结果。
2. **为什么计划生成后就初始化 adapter？**
   如果只在执行步骤时懒初始化，计划解析失败、降级单步或第一次恢复前的状态可能没有稳定的账本写入口。现在所有计划生成分支都立即调用 `_reset_task_ledger_adapter()`，后续 observation、收口、反思和 replan 共用同一个 controller。
3. **为什么还保留 `step.status = ...` 等直接写入？**
   这些写入只在没有 `TaskLedgerRuntimeAdapter` 的旧 checkpoint 兼容分支执行；有 adapter 时先写 controller，再同步为旧 `Step` 投影。这样既不破坏旧数据，又不会在正常路径形成双写。

### Phase 73 最终验证

- 账本、状态、事件、checkpoint 测试全部通过；状态测试为 9 passed，事件测试为 12 passed。
- AST 和 `git diff --check` 通过。
- 当前没有发现适配器路径绕过 controller 的步骤状态写回。

## Phase 74：租约续期脉冲问题复盘

1. **问题：为什么已有 acquire/release 还不够？**
   长模型调用或工具调用可能超过租约 TTL。没有中间续租时，第二个 worker 可以在第一个 worker 仍运行时接管同一个 run，CAS 只能防止旧状态最后写回，不能阻止并发副作用。
2. **解决：动作边界和 checkpoint 前续租。**
   `LeaseGuard.pulse()` 只允许当前 owner 延长租约；数据库返回 owner 不匹配或租约已过期时，转换成 `LeaseLostError`，Agent Loop 立刻停止并禁止旧 worker 保存状态。
3. **为什么不马上启动后台线程？**
   当前 `run()` 的资源释放不是统一的生命周期上下文。后台线程如果遇到未捕获异常，可能继续续租，阻塞真正的接管 worker。先做同步脉冲保证安全，再由后台调度器统一负责 heartbeat 的启动、续租、停止和异常回收。

### Phase 74 验收

- `LeaseGuard` 正常续租和 owner 丢失均有确定性测试。
- 正常完成、账本 checkpoint、RunState、RunEvent 和 Loop A 回归未受影响。
- 未宣称已完成真正后台 heartbeat；该边界留给下一阶段。

## Phase 75：受控 heartbeat 生命周期问题复盘

1. **问题：同步续租挡不住长调用。**
   动作边界和 checkpoint 前的 `pulse()` 只能覆盖边界之间的空档；如果一次模型或工具调用超过 TTL，租约仍可能过期。
2. **解决：把 heartbeat 放进受控 worker 生命周期。**
   `LeaseGuard.start()` 启动 daemon 线程，按 TTL 的三分之一续租；`stop()` 会设置事件并等待线程退出。`agent_loop.run()` 外层 wrapper 在返回和异常时都执行 cleanup。
3. **为什么仍保留同步 pulse？**
   heartbeat 线程发现失效后只会记录错误，主线程需要在下一个动作或 checkpoint 边界把它转换成 `LeaseLostError`，停止旧 worker。两者分别负责续租和快速收口。
4. **一次具体的生命周期问题。**
   如果只在 `_run_impl()` 正常结尾 stop，模型异常会跳过清理，heartbeat 可能继续续租。解决方式是把原 `run()` 改为 `_run_impl()`，由外层 `run()` wrapper 在 `finally` 中回收所有本线程注册的 guard。

### Phase 75 验收

- LeaseGuard 正常 pulse、丢 owner、heartbeat start/stop 均有测试。
- 多进程 CAS/租约竞争、挂起恢复、RunState、RunEvent 和 Agent Loop 回归通过。
- 仍未实现 supervisor 的队列、取消、抢占、重试和公平调度。

## Phase 76：运行取消控制面问题复盘

1. **问题：取消请求如果不绑定 owner，会成为越权控制入口。**
   只拿 `run_id` 就写 `run_controls`，任何能猜到编号的账号都可能停止别人的任务。
2. **解决：先加载 checkpoint，再通过 session owner 校验。**
   HTTP 入口复用 `_owned_run()`；不存在、没有 session 或不属于当前账号都返回 404，不泄露运行是否存在。
3. **问题：重复路由会让接口契约漂移。**
   新增取消接口时工作区已有一套 `/runs/{run_id}/cancel`，重复注册后 FastAPI 实际只命中前一个，导致测试期待的响应与真实行为不同。删除重复实现，保留一套响应结构。
4. **为什么取消不是强杀线程？**
   强杀可能把工具副作用留在未知状态。当前取消写入 durable control 面，worker 在模型/工具/checkpoint 边界消费；高风险动作仍遵循 operation ledger 的恢复规则。

### Phase 76 验收

- 当前 owner 可以重复发送取消请求，结果幂等写入并保留最新原因。
- 其他 owner 收到 404，控制表不会被写入。
- Agent Loop 已把取消状态接入 `run_guard`，不会在取消后继续发起新的动作。
## 2026-09-28 最终验证边界

- 全量 pytest 结果为 238 passed、3 failed、2 errors；新增 Loop Stability、真实 Trace、Task Ledger、RunEvent 映射相关测试没有失败。
- 认证失败是持久化数据库中 test-one/test-many/CONC-1 等测试数据已被前序运行消耗或创建，不属于本轮功能回归；直接 pytest 运行仍缺项目自定义 token 和 monkey_records fixture。
- 前端默认构建失败点是 Vite 清理已有 web/dist/assets 的 Windows EPERM，不是 TypeScript 类型错误；改用 dist-phase69 完成构建验证。

## 2026-09-29：Agent 延迟 Trace 文章与当前 Harness 对照

### 外部资料结论

来源：`https://xiaolinnote.com/ai/agent/21_agent_latency_trace.html`

- “Agent 变慢”至少要拆成 TTFT（首 Token 到达时间）和端到端完成时间；流式输出改善感知等待，不等于任务更快完成。
- 平均值会掩盖长尾，至少按同类任务观察 P50/P95/P99，并按任务类型、模型/版本、工具、租户、输入输出长度等维度切片。
- Trace 应有根任务和子 Span，串起排队、上下文构建、检索、模型、工具、编排、重试和结果整理；跨进程时传播 Trace 上下文。
- 定位顺序应是“指标圈定异常切片 -> 慢 Trace 与正常 Trace 对照 -> 沿关键路径看瀑布 -> 下钻日志和资源指标”，不能看到最长 Span 就直接归因。
- 六类常见瓶颈是排队、模型、检索、工具、编排和重试；优化要分别对应容量治理、模型路由/上下文、检索拆分、工具复用/并行、DAG/停止条件和按错误类型重试。
- 优化必须用回放、灰度、分位数和质量/安全/成本护栏验证；不能只看“平均耗时下降”。

### 当前 Harness 已有能力

- `EventSink` 已统一 `trace_id`、`run_id`、`sequence`、`step_id`、`action_id`，是内部事件协议的基础。
- `ToolRuntime` 已记录工具耗时、错误类型、重试预算、超时 `unknown`、幂等 operation ID，并对低风险只读动作做保守并行。
- `BudgetLedger` 已有时间/Token 预算，`ProgressSignal` 已有无进展、重试、换路、重规划和暂停分类。
- `PromptContextPack` 已保存上下文估算、裁剪、压力和校验摘要，不保存完整 Prompt/Memory 正文。
- 已有固定循环轨迹、真实 Trace 摘要复核和多类 Agent 行为回归，可复用为延迟基线与回放集。

### 当前真实缺口

- `model_client.py` 只返回模型总耗时，没有首 Token 时间、连接/服务等待/生成耗时拆分。
- `main.py` 的 GPU 闸门在 Agent Trace 建立前执行，当前只记录等待超时，不记录实际 queue wait、队列深度和排队分位数。
- Planner、Executor、Reflection、Replan、Summary 的模型调用没有统一模型 Span；工具有耗时，模型阶段大多只能从总耗时推断。
- `tracer.stats()` 只有平均轮数/平均秒数等聚合，没有 P50/P95/P99，也没有按 mode、skill、model、tool、版本等切片。
- `RunEvent` 有顺序和关联 ID，但没有 `span_id`、`parent_span_id`、单调时钟起止时间和 attempt，难以可靠计算并行关键路径。
- `/traces` 和 `/traces/{id}` 验证登录但没有按 owner 过滤，Trace 中的问题预览和事件摘要存在跨账号暴露风险。
- Trace 清理函数存在，但未看到自动保留周期、采样策略和慢请求强制保留策略接入主服务。

### 关键判断

当前优先级应是“先补延迟观测，再做模型/并行优化”。内部 SQLite 不需要立即替换为 OpenTelemetry；先建立紧凑的 Span 数据契约和分位数查询，未来有远程工具、RAG、MCP 或多 Agent 时再增加导出层。

建议的最小延迟分解：

```text
E2E = queue_wait + context_build
    + critical_path(model/tool/checkpoint)
    + finalize
```

此式中的 `queue_wait`、`context_build`、模型调用 Span、关键路径和分位数目前都不完整，是后续方案的主要工作范围。

## 2026-09-29 Phase 74-76：Task Ledger 多 worker 所有权与取消

### 已确认

- `run_leases` 已是运行级唯一租约表；不再新增另一套 task lease。worker owner 使用 `trace_id`，用户 owner 继续由 session 归属校验负责。
- 仅在存储函数收到 `lease_owner` 时启用 fence，真实 Agent Loop 默认传入；旧调用方不传时仍保持历史 API 行为，便于旧 checkpoint/测试替身兼容。
- fence 必须和 checkpoint/ledger/operation 写入处于同一个 SQLite 写事务中。单独先 `renew` 再 `save` 只能降低风险，不能阻止“检查后被接管、随后迟到写入”。
- heartbeat 只负责维持租约和报告失效，不能强杀已经进入模型连接器或工具 Adapter 的 Python 线程；取消语义必须写成“下一安全边界停止”。
- 取消控制面与 lease 分离：`run_controls` 记录用户取消原因和请求人；lease 只回答“谁有权继续写”。把两者混成一个字段会无法区分用户取消、worker 崩溃和 lease 过期。
- 取消终态沿用现有 `RunState.status`，使用 `failed + pause_reason=cancelled`，不擅自增加 `cancelled` Literal，避免破坏旧 checkpoint、前端和事件契约。
- API 只返回 task/status/phase/version/control/lease 摘要；不返回 goal、facts、工具正文和上下文，避免状态查询变成数据泄漏入口。

### 所有权契约

```text
session owner       -> 用户能否访问 run
run_id/task_id      -> 要操作的运行与任务
lease owner         -> 当前哪个 worker 能执行和写入
lease expires_at    -> worker 崩溃后的可接管边界
cancel_requested    -> 用户是否要求停止
cancel_reason       -> 为什么停止，供 trace/恢复解释
```

### 关键问题与答案

**为什么 heartbeat 还不够？** 因为 heartbeat 只更新 lease；旧 worker 可能在一次 pulse 后立刻被接管。如果 checkpoint 没有在事务内重新检查 owner，旧 worker 仍可覆盖新 worker 的状态。

**为什么取消请求不直接删除 lease？** 删除 lease 会让取消和崩溃接管看起来一样，且可能让另一个 worker 立刻抢占一个仍在收尾的运行。控制表先表达意图，worker 在安全边界收口并释放 lease。

**取消后能保证一个正在执行的写工具没有发生吗？** 不能。工具线程可能已经进入 Adapter；本实现不伪造结果，仍依赖 operation ledger 的 `started/unknown` 恢复协议，下一次恢复先查询/确认，不能盲目重做。

**为什么没有马上做 Redis 队列？** 当前 `/agent/stream` 已有后台线程桥接，真正缺的是 ownership fence 和可取消控制。先把状态契约锁住，再做 supervisor/公平队列，避免把并发调度、持久化和 UI 一次混成不可验证的大改动。

### 验证记录

- `test_checkpoint_store.py`：租约竞争、过期接管、heartbeat takeover、旧 worker checkpoint fence、取消控制幂等。
- `test_pending_run.py`：取消恢复不再调用模型、失败终态持久化、运行状态/取消 API 跨账号隔离。
- `test_run_events.py`、`test_loop_stability_behavior.py`、`test_task_ledger.py`、`test_task_ledger_checkpoint.py`：兼容回归未受影响。
- 本阶段直接定向回归共 `56 passed`；一个 memory e2e fixture 因 Windows 临时目录 ACL 拒绝未进入断言，不能算功能失败。

### 下一步问题台账

- `ISSUE-074`: 已在 Phase 79 补齐 `worker_jobs` 持久化队列表和 `PersistentWorkerSupervisor` 轮询接管；尚未接入 `/agent` 默认提交入口。
- `ISSUE-075`: 已有持久化 priority、aging 和 owner 轮转基础；GPU gate/durable job 尚未接入 `/agent`，用户配额、权重和长时 starvation 仍未验证。
- `ISSUE-076`: Phase 79 已增加持久化 `lease_expired/reclaimed` 生命周期记录；尚未投影为统一 RunEvent/SSE。
- `ISSUE-077`: 当前取消只在模型/工具返回后的边界生效，连接器级取消信号和工具级 cooperative cancellation 尚未定义。

## Phase 79：持久化 Worker 队列恢复与取消安全

### 新确认

- `worker_jobs` 的 claim 已经是 SQLite 事务竞争；本阶段继续复用它，不另造 task lease。run 级执行资格仍由 `run_leases` 决定。
- claim 条件必须区分 queued 和 running：queued 取消后不能领取，但 running 即使已收到取消，只要租约过期仍必须允许接管，否则旧 worker 崩溃会留下永久 running 任务。
- 状态变更和生命周期事件要放在同一个写事务中。新增 `worker_job_events` 后，至少能审计 queued、lease_expired、reclaimed、cancelled、completed、failed；事件只存元数据，不复制 payload 正文。
- 取消不是强杀。新 worker 接管一个已取消任务时不调用 handler；当前 handler 在取消请求后自然返回时，complete/fail 也收口成 cancelled，避免报告成 completed。

### 这次发现的失败模式

1. **取消过滤导致任务卡死**：把 `cancel_requested = 0` 放到所有 claim 查询外层，会排除已过期的 running 任务；修复为 queued 单独过滤、running 按 lease 过期接管。
2. **只改状态不留事件**：没有事件时，恢复系统无法区分正常 queued、租约过期接管和用户取消；修复为状态与事件原子写入。
3. **接管后仍调用 handler**：取消中的 running 任务被新 worker 接管后如果直接执行，会重新触发不该继续的模型/工具工作；修复为 handler 前的 cancel fence。

### 验收

- 持久化 supervisor 回归 `11 passed`。
- 原单进程 supervisor 回归 `3 passed`。
- Windows spawn 双进程 claim 竞争通过：同一 job 只有一个 owner 获得 claim。
- supervisor 重启接管通过：过期任务 attempt 增加，结果只完成一次。
- 取消接管通过：handler 调用次数为 0，终态为 cancelled，事件包含 lease_expired/reclaimed/cancelled。

### 未决问题

- durable job 还没有接入 `/agent` 默认入口；最小可重建 payload 的 `kind + payload_version` 和 handler registry 已有基础实现，仍缺 HTTP 提交与 owner 校验。
- `worker_job_events` 还不是标准 RunEvent/SSE；投影时必须复用现有 cursor，避免刷新/恢复重复发送。
- 没有 transient/permanent/unknown effect 重试分类；外部副作用 unknown 不能按普通异常自动重试。
- 没有优先级、aging、per-user fairness 和 starvation 验收；不能用 FIFO 直接宣称公平。
- connector/tool cooperative cancellation 仍需要每个适配器明确支持边界。

## Phase 78：Worker Supervisor 问题复盘

1. **问题：`_gpu_gate` 只能表达互斥，不能表达任务状态。**
   一个锁能限制同时运行数，但无法知道任务是在排队、运行、完成还是失败，也不能对排队任务做安全取消和结果等待。
2. **解决：增加有界 FIFO supervisor。**
   `WorkerSupervisor` 维护 queued/running/completed/failed/cancelled 状态，队列满时在配置等待窗口内返回 429；worker 异常通过 `JobHandle.wait()` 传回 HTTP 层。
3. **为什么不把 checkpoint 状态复制进 supervisor？**
   supervisor 是进程内调度层，进程崩溃就会消失；RunState、lease、CAS 和 run control 才是恢复真相源。supervisor 只保留 job 生命周期和等待句柄。
4. **为什么运行中的取消仍走 durable control？**
   Python 线程不能安全强杀。排队 job 可以直接标记 cancelled；已经进入 Agent Loop 的任务必须由 `run_guard` 在动作/工具/checkpoint 边界消费取消请求，避免外部副作用留下未知状态。
5. **入口迁移的兼容风险。**
   `/agent/stream` 原来自己创建线程；接入 supervisor 后只保留事件队列和 SSE 生成器，执行线程由 supervisor 持有，SSE 事件格式不变。同步 `/agent` 和 `/ask` 也共用同一个推理槽，避免不同入口绕过限流。

### Phase 78 验收

- FIFO 顺序、满队列、排队取消、worker 异常传播均有确定性测试。
- `/agent` 恢复、`/agent/stream` 全量流式事件和 `/ask` 共用 supervisor，不改变已有返回契约。
- 多进程调度、优先级、公平性和强制抢占明确留给下一阶段，没有把进程内队列误称为分布式队列。

## Phase 79：持久化 Worker 队列问题复盘

1. **问题：进程内队列无法在重启后发现未完成任务。**
   `WorkerSupervisor` 的 job record 和 callable 都在内存中，进程退出后没有可查询的任务身份，也无法判断旧 worker 是否还活着。
2. **解决：只持久化可重建任务描述。**
   `worker_jobs` 保存 `kind + payload`、run/session/owner 元数据和生命周期字段；新的进程通过 handler registry 重建执行逻辑，不序列化 Python callable。
3. **问题：仅查询 queued 再执行会产生重复领取。**
   两个 worker 可能同时看到同一任务，或者旧 worker 已经失联但状态仍是 running。
4. **解决：SQLite 事务内原子 claim + lease。**
   `BEGIN IMMEDIATE` 同时选择和更新任务；running lease 过期后才允许新 worker 接管，`attempt` 递增，并写入 `lease_expired/reclaimed` 事件。
5. **问题：把队列状态当成 Agent 状态会形成第二套真相源。**
   队列中的 payload、结果和运行 checkpoint 可能发生分叉，恢复时无法判断谁是真实状态。
6. **解决：队列只负责调度，RunState/Task Ledger/运行 lease 仍负责业务状态。**
   队列结果只保存紧凑摘要；真正的步骤、事实、工具副作用和上下文继续通过已有 checkpoint、CAS、operation ledger 恢复。
7. **问题：取消 running job 时强杀线程会留下未知副作用。**
   Python 无法安全撤销已进入模型连接器或工具 Adapter 的调用。
8. **解决：区分排队取消和运行中取消。**
   queued 任务立即关闭；running 任务写 `cancel_requested/reason/requested_by`，在 handler 安全边界收口。接管 worker 发现取消标记时不调用 handler。
9. **问题：持久化 primitive 做好后直接替换现有同步 API，会把协议和恢复问题混在一起。**
   `/agent` 当前等待本次结果，持久化队列则天然适合异步 `job_id` 查询；两者直接替换会破坏 SSE 和 owner 权限契约。
10. **解决：先独立验证队列，再设计异步协议。**
    下一阶段再补 `POST /jobs`、`GET /jobs/{job_id}`、事件 cursor、重试分类和 owner/session 校验；handler registry 的进程内路由基础已在 Phase 80 验证。

### Phase 79 验收边界

- 已有：跨进程可见的 job 状态、FIFO claim、过期 lease 接管、heartbeat、取消审计、结果等待、生命周期事件、priority/aging/owner 轮转和显式 retryable。
- 未有：持久化 supervisor 的 HTTP 提交入口、跨进程 SSE 恢复、用户配额/权重公平、unknown effect 的 connector 级恢复和 handler registry 版本治理。
- Windows 测试继续使用 Python 入口和 AST 检查，避免 `py_compile` 写入受限的 `__pycache__`。

## Phase 80：持久化调度优先级、公平基础与显式重试

- priority 和公平不能只放在内存 supervisor；claim 竞争发生在 SQLite 事务中，调度选择和 owner 最近领取时间也必须在持久化层完成，否则进程重启会丢轮转事实。
- 当前策略是整数 priority + 每 60 秒 aging 一档 + 同一有效优先级内 owner round-robin。它解决了明显的单 owner 连续占用问题，但不是完整的配额/权重公平。
- 自动重试必须是 opt-in。`RetryableWorkerError` 表示 handler 判断本次失败可安全重试；普通异常直接 failed，外部副作用 unknown 不得伪装成 retryable。
- `retry_scheduled` 是队列事件，不等于 Agent 已经再次调用模型；真正的执行资格仍需下一次 claim，run-level lease 和 operation ledger 仍是业务恢复真相源。
- `WorkerHandlerRegistry` 只保存在进程内，数据库只保存 `kind + payload_version`；这让任务描述可跨进程重建，又避免把 Python callable 序列化进数据库。registry supervisor 的 callable/registry 构造路径必须分别测试。

### 本阶段问题

1. **priority 会不会让低优先级任务饿死？** aging 每满 60 秒提升一档，但还需要长时压力测试验证在持续高优先级流量下的上界。
2. **owner 轮转是不是公平？** 目前只在同一有效优先级内轮转，没有用户配额、权重和跨队列预算，不能替代完整调度策略。
3. **为什么不自动重试所有异常？** 因为 timeout/断连可能意味着外部副作用已经发生；只有明确幂等且可重试的 handler 才能申请 retry，unknown effect 必须查询或暂停确认。
4. **重试会不会绕过取消？** `retry_worker_job` 在事务内再次检查 cancel_requested；取消优先，不能把已取消任务重新放回 queued。
5. **为什么 handler registry 不直接写进数据库？** callable 不可安全、可移植地序列化；数据库保存稳定的 kind/version，进程启动时注册当前代码版本，缺失或不兼容时让任务明确失败，而不是执行错误 handler。

6. **问题：持久化 supervisor 冷启动时可能被 SQLite 迁移竞态卡住。** 多个 worker 同时首次执行 `init_db()`，都会先看到缺少迁移列，随后一个连接完成 `ALTER TABLE`，另一个连接会收到 duplicate column error，worker 线程退出后 job 只能超时。
7. **解决：集中使用 `_add_column_if_missing()` 做幂等列迁移。** 仍先检查列是否存在；并发连接已经完成迁移时只忽略明确的 duplicate-column 错误，其他数据库错误继续抛出，避免吞掉真实损坏。

8. **问题：直接把同步 `/agent` 改成异步 job id 会破坏已有客户端契约。** 现有客户端等待答案，SSE 客户端等待 done/error 帧；两者不能在没有版本协商的情况下突然变成轮询协议。
9. **解决：先增加显式 `/agent/jobs` 异步入口。** 提交只保存最小请求字段和 owner/session 元数据；`/jobs/{job_id}` 查询紧凑状态，事件接口支持 cursor，取消接口复用 owner 校验。执行结果仍调用现有 `_run_agent_request()`，所以 session、checkpoint、Trace 只有一套真相源。
10. **问题：job 状态接口可能成为正文泄漏入口。** payload 可能包含用户问题，跨账号查询还会暴露任务是否存在。
11. **解决：查询前按 `owner_id` 做 404 隔离，状态响应不返回 payload；事件只返回生命周期元数据和 cursor。**

## 2026-09-29：统一字段设计解释结构发现

- 现有模板已有“问题、思路、实现、测试、效果”，但没有固定回答“字段为什么存在、谁写、谁读、缺失会怎样”。
- 统一入口应把每篇笔记拆成：问题 -> 字段设计 -> 字段流动 -> 函数职责 -> 关键源码 -> 解决效果 -> 限制。
- 已选择 6 篇核心笔记作为第一批：Plan/Reflection、Context、RunState/Checkpoint、Capability/Approval、Memory 数据模型、Memory Context 注入。
- 这些笔记已有真实实现和测试证据，本次只增加设计解释层，不把文档整理误写成运行时代码变更。

## 2026-09-29：Durable job HTTP 测试契约问题

- **问题：测试 fake supervisor 从 kwargs 读取 `job_id`，但生产提交入口允许省略它。** `PersistentWorkerSupervisor.submit()` 的职责是生成 `job_id`，并通过 `PersistentJobHandle.job_id` 返回；测试桩如果假设调用方一定传入，会在 HTTP 提交测试中触发 `KeyError`。
- **问题：测试只覆盖了旧的 `require_user`，没有覆盖 durable 路由实际使用的 `require_memory_user`。** 这会让 owner 隔离测试继续使用 alice 身份，误判跨账号请求没有返回 404。
- **解决：** fake supervisor 在未传 `job_id` 时生成自己的 id，并返回该 id；测试创建和 owner 切换都覆盖 `require_memory_user`；`payload_version` 对齐生产默认值 `1`。
- **可复用规则：** 测试替身应遵循公共调用契约，而不是复制实现内部的偶然参数；owner 隔离测试必须覆盖路由声明中的真实依赖对象。
- **验证：** durable job HTTP、worker HTTP、持久化 supervisor、恢复 HTTP 四组回归全部通过；仅保留现有 TestClient 的 `httpx` 弃用警告。

## 2026-09-29：Durable job 事件投影与 SSE 设计问题

- **问题：原始 worker 事件和标准 Agent 事件是两套 envelope。** 直接让前端同时理解两种结构，会把生命周期审计和 Agent Loop 事件的消费逻辑分叉。
- **解决：** 保留 `/jobs/{job_id}/events` 的原始 `events` 字段，新增 `run_events` 标准 `RunEvent` 投影；具体 `queued/reclaimed/...` 不扩展第二套顶层协议，而是放在 `payload.job_event_type`，并保留 `source_event_id`。
- **问题：SSE sequence 不能依赖进程内计数器。** durable job 可能跨进程、跨重启，内存计数器会在重连后重复或跳过。
- **解决：** 直接使用 SQLite `worker_job_events.event_id` 作为 `RunEvent.sequence`、SSE `id` 和 `after_event_id` cursor。它是数据库全局自增值，单 job 内允许有间隙，但稳定且不会重复。
- **问题：终态事件发出后，SSE 什么时候结束？** 如果只看到一次 completed 就结束，批量读取时可能漏掉同批次后续事件；如果永不结束，客户端会泄漏连接。
- **解决：** 每轮先发送 cursor 之后的全部事件，再读取 job 状态；只有状态已是 completed/failed/cancelled 且本轮没有新事件时结束。持续无事件 60 秒后也结束，客户端带最后 cursor 重连。
- **问题：标准投影会不会泄漏任务正文？** 投影必须只复用 worker 事件已有的紧凑 payload，不能从 job payload 或完整结果补正文。
- **验证：** 标准事件测试 15 passed；durable HTTP、持久化 supervisor 和恢复 HTTP 回归通过；SSE 重连确认已消费的 queued 事件不会再次发送。

## 2026-09-29：公平调度与 connector 协作取消问题

- **问题：已有 aging 规则没有压力证据。** 单次 priority/round-robin 测试只能说明排序方向，不能说明持续高优先级流量下低优先级任务最终能被领取。
- **验证：** 将低优先级任务的 `created_at` 固定为 180 秒前，再注入 40 个更新的高优先级任务；低任务有效优先级经过三档 aging 后先被 claim。该测试验证 aging 上界逻辑，但不等于真实生产流量下的用户权重或配额公平。
- **问题：ToolRuntime 原来只能停止等待，不能通知 connector。** `Future.cancel()` 对已开始的 Python 线程无效，写操作超时后结果可能已经发生。
- **解决：** 通过可选的 `cancel_token` 参数向 connector 注入 `CancellationToken`；旧的二参数 executor 用签名识别保持兼容。主线程按短轮询执行 `cancel_check`，协作 connector 调用 `raise_if_cancelled()` 后尽快退出。
- **问题：connector 不响应 token 时不能假装已经撤销。** 特别是写操作，返回“取消成功”会掩盖外部副作用。
- **解决：** 取消等待超过协作窗口就返回 `cancelled`，但写/非 read 能力的 `ToolError.outcome` 保持 `unknown`；不自动重试，交给 operation ledger 查询或用户确认。
- **问题：Agent Loop 可能在工具返回后继续发模型调用。** ToolRuntime 收到取消只代表工具层结束，控制面还需要在结果返回后重新检查。
- **解决：** 串行路径和并行只读路径都传入 `run_guard`；工具结果返回后再执行 `_guard_stop()`，把取消或租约丢失收口成对应的 Agent 终态。
- **问题：把 `cancel_check` 的所有异常都当成取消会掩盖真实故障。** 例如 checkpoint/数据库读取失败不应该变成用户取消。
- **解决：** ToolRuntime 只捕获明确的 `ToolCancelled`；Agent Loop 将 `RunCancelledError` 和 `LeaseLostError` 转成该控制信号，其他异常继续沿原错误路径传播。
- **兼容细节：** executor 的 `cancel_token` 既支持关键字参数，也支持 positional-only 参数；没有该参数的旧二参数 executor 不接收 token。
- **可复用规则：** 协作取消必须拆成“通知 connector”“停止等待”“副作用结果分类”三个层次；不能把线程取消、业务取消和外部副作用确认混为一个布尔值。

## 2026-09-29：Durable job 事件元数据和 cursor 边界问题

1. **现象：生命周期事件虽然能投影成 `RunEvent`，但 `attempt` 和 `worker_id` 有时只存在 payload，有时完全缺失。** 这会让接管、重试和终态事件无法可靠回答“哪次尝试由哪个 worker 写入”。
2. **根因：事件表原来只有 `payload_json`，写入函数也没有结构化参数；不同调用点各自决定是否把字段塞进 payload。** 只靠自然语言 payload 不适合作为恢复和审计字段。
3. **解决：** `worker_job_events` 增加独立 `attempt`、`worker_id` 列，并通过 `_add_column_if_missing()` 做并发安全的 SQLite 迁移；`_record_worker_job_event_conn()` 统一接收并写入两个字段。租约过期保存旧 worker/旧 attempt，接管保存新 worker/新 attempt，终态和重试保存当前 worker/attempt。
4. **投影规则：** `project_worker_job_event()` 优先读取结构化列，对旧事件回退到 payload，再固定把 `job_id`、`run_id`、`attempt`、`worker_id`、`event_type`、`created_at` 和 `source_event_id` 放入标准事件 payload。这样旧数据库事件也能被消费，新事件不会因 payload 形状变化而丢元数据。
5. **现象：HTTP 事件接口对负 cursor 之前会静默按 0 查询，空页还原样返回负数。** 客户端若保存这个值，重连协议不再是单调非负游标。
6. **解决：** `/jobs/{job_id}/events` 与已有 stream 一样拒绝负 `after_event_id`；无新事件时返回 `max(0, after_event_id)`，并保持 `event_id > cursor` 的严格条件，因此已消费事件不会重复、后续事件不会跳过。
7. **验证：** 生命周期全映射和元数据投影回归 15 passed；持久化 worker 回归 11 passed；两组 job HTTP 回归、checkpoint 回归和 AST/diff 检查通过。FastAPI 的 `httpx` 弃用提示仍是既有环境提示，不影响功能。

## 2026-09-29：owner/session 配额与权重公平问题

1. **现象：原有调度只有 priority、aging 和 owner 最近领取时间轮转。** 它能防止单个老任务长期饿死，但无法表达不同用户的权重，也无法限制一个 owner/session 同时占满全部 worker。
2. **设计决定：** `owner` 是默认公平身份；如果 job 没有 owner，则使用 `session`；owner policy 优先控制权重，owner 未配置时 session policy 可以提供权重。`max_inflight` 限制排队加运行总数，`max_active` 限制未过期 running 数，0 表示不限制。
3. **解决：** 新增 `worker_job_policies` 表和 `set/get/clear_worker_job_policy()`；入队与 claim 都在 `BEGIN IMMEDIATE` 事务中读取策略并检查，超限抛出 `WorkerQuotaExceeded`。这避免了并发请求各自看到空位后同时写入的竞态。
4. **调度规则：** 先按 `priority + floor(wait_seconds / 60)`，再按长期份额 `dispatch_count / weight`，最后按最近领取时间、等待时间和 job id 稳定排序。没有 policy 时 weight=1，保持原有行为。
5. **HTTP 边界：** `/agent/jobs` 捕获 `WorkerQuotaExceeded` 返回 429 和 `worker_quota_exceeded`、scope、limit、current、max；不暴露 payload、Prompt 或工具正文。
6. **验证：** owner 2:1 权重、session 2:1 权重、owner `max_active`、owner/session `max_inflight`、策略数据库重开和 HTTP 429 均通过；动态高优先级 burst 模型中，priority gap=5 的低任务在第 6 个模拟服务窗口内被 claim。`test_persistent_worker_supervisor.py` 20 passed，`test_agent_jobs_http.py` 1 passed，`test_checkpoint_store.py` 2 passed，`test_tool_runtime.py` 16 passed。
7. **限制：** 当前是 SQLite 内的调度 primitive，不是独立 quota service；动态模型使用确定性时间推进，不代表真实生产流量的 P99 starvation、吞吐或跨实例一致性；仍没有配额动态变更审计、全局租户预算或具体外部 connector 的查询/撤销协议。

## 2026-09-29：session fairness 回归中的公平键问题

- **现象：** 一次并行回归中，无 owner、只有 session 的权重测试出现 `KeyError: job:...`，说明初始化 dispatch 状态和排序读取的 fairness key 不一致。
- **排查：** 重新读取当前工作区后确认无 owner/session 任务必须统一使用 `_worker_job_fairness_key()`；不能在部分路径退化成 `job:{job_id}`，否则 session 权重状态无法复用。
- **处理与验证：** claim 的状态读取、加权排序和 dispatch 状态写回统一使用同一个 fairness key；单独重跑持久化 worker 全套回归 20 passed，session weight=2:1 和 owner weight=2:1 均通过。

8. **复核发现：session 权重曾经没有真正形成共享份额。** 当 `owner_id` 为空时，旧排序键退化成 `job:{job_id}`，即使读取了 session weight，每个任务的 dispatch_count 仍然独立为零，长期比例会退化为近似 FIFO/轮转。
9. **解决：** 调度身份键固定为 `owner_id or session_id or job:{job_id}`。因此 owner 是首选公平身份；无 owner 时 session 共享状态；两者都没有时保持旧的单任务退化行为。
10. **复核发现：候选列表不能在 quota filter 前做固定上限。** 前 1000 条若都属于已满 `max_active` 的 owner，后面的可运行 owner 会被错误隐藏，表现为队列明明还有工作却 claim 返回空。
11. **解决：** 移除 claim 查询的预截断，让 SQLite 事务读取完整候选后再做 owner/session 配额过滤；新增 1000 个阻塞任务后仍能领取后续 owner 的回归。
12. **验证：** `test_persistent_worker_supervisor.py` 20 passed；`test_checkpoint_store.py` 2 passed；`test_worker_supervisor.py` 3 passed；两个 durable job HTTP、恢复 HTTP 和 AST 检查通过。当前仍不把这些 primitive 宣称为真实多租户配额服务或生产 starvation P99 保证。

## 2026-09-29：connector query/revoke 恢复协议问题

1. **问题：** operation ledger 只能保存 started/unknown/succeeded/failed，不能让具体 connector 自己回答“这次 operation_id 是否已生效”，因此未知写操作只能停下来问用户。
2. **设计决定：** 先定义 `EffectAdapter.query(action)` 和 `EffectAdapter.revoke(action)`，由 `EffectRecoveryRegistry` 按工具名路由；数据库仍只保存稳定 operation_id 和观察结果，不序列化 connector callable。
3. **自动收口条件：** 只有 adapter 明确返回 `succeeded`、不可重试 `failed` 或语义明确的 `not_found` 才能写回 ledger 并推进 Agent Loop。`not_found` 表示 provider 已确认操作没有发生，因此可安全进入重试路径。
4. **安全边界：** adapter 返回 `unknown`、没有对应 adapter 或 query 抛异常时，保持 `unknown_operation_result` 人工确认；不能把“查询失败”当成“未发生”。
5. **撤销边界：** registry 暴露 revoke，但 Agent Loop 不会因为 timeout/取消自动调用它。撤销是否安全必须由具体 provider 证明幂等、目标唯一和不会误伤后续操作。
6. **验证：** 新增 adapter registry、异常降级和 Agent Loop 自动恢复测试 3 passed；原有副作用恢复 1 passed、ToolRuntime 16 passed、循环稳定性 8 passed、RunEvent 15 passed。
7. **剩余问题：** 当前仓库没有真实外部 provider 的查询/撤销 API，测试使用 fake adapter 只验证 harness 契约和状态迁移；具体 connector 实现与线上 P99 仍不能宣称完成。

8. **HTTP adapter 已具备接入形态，但不能冒充具体 provider。** `HttpEffectAdapter` 只负责把通用的 `GET/POST + operation_id` 翻译成 `EffectQueryResult`；它不知道支付、消息或任务平台的真实字段语义。
9. **安全映射：** 404 是 provider 明确表示不存在，可映射为 `not_found`；处理中、409、网络异常、响应过大、未知状态和 5xx 都保持 `unknown`，不能据此重做写操作。
10. **认证边界：** `UrllibHttpTransport` 接收调用方显式传入的 headers；认证信息不进入日志、operation ledger 或错误消息。adapter 仍需在部署侧配合 HTTPS、密钥管理和 provider 限流策略。
11. **验证：** HTTP adapter 本地真实 HTTP server 回归 15 passed，通用恢复协议 3 passed，AST 通过。默认 Agent Loop 仍不会自动注册任何外部 provider adapter。

## 2026-09-29：运行中 connector 状态确认与兼容问题

1. **问题：** connector 收到取消后，Runtime 只知道停止等待，不知道外部 operation 是否已经取消、仍在执行或已经成功；写操作无法安全归类。
2. **解决：** 新增可选 `ConnectorOperationController`，用稳定的 `ToolAction.operation_id` 调用 `cancel()` 后再 `query()`；没有 controller 或查询异常时保持 `unknown`。
3. **问题：** controller 查询到 `succeeded` 时，原返回文本仍带“工具执行失败/已取消”，会把已发生的外部副作用误导成失败。
4. **解决：** `ToolError.outcome` 保留 `succeeded`，结果文本改为“外部操作已确认完成，取消请求未生效”；`unknown` 使用状态未知前缀，只有明确失败才使用失败前缀。
5. **问题：** 生命周期测试中的旧式 `record_operation_started(run_id, action)` 替身不接受新增的 `lease_owner` 关键字，导致 before_execute 被 Runtime 捕获为失败，工具根本没有调用。
6. **解决：** lease 为空时沿用旧二参数调用，只有 worker 确实持有 lease 时才传 `lease_owner`；对 observation 写回保持同一兼容规则。
7. **验证：** ToolRuntime 新增取消状态、未知/运行中、已成功、controller 异常、无 controller 和 observation 收口测试；相关 connector、effect recovery、持久化 worker、RunEvent、durable job HTTP、checkpoint、恢复 HTTP 合计 `95 passed`。Python compileall 和 `git diff --check` 通过。
8. **边界：** `ToolRuntime` 仍不能强杀已进入外部 connector 的 Python 线程；controller 只是 provider 协议适配层。没有真实 provider 的 query/cancel 语义时，写操作必须保留 unknown，不能自动重试。
9. **复核发现：** controller 已确认 succeeded 时，观察层原来只要带 `ToolError` 就把 `ToolObservation.ok` 设为 false，operation ledger 会再次写成 failed。
10. **修复：** 观察层以 `effect_status/outcome` 判断副作用是否失败；控制请求可以是 cancelled/timeout，但只要外部 outcome 是 succeeded，就以成功观察写入 ledger。

## 2026-09-29：HTTP connector 适配器状态映射问题

1. **问题：** 仅有 `EffectAdapter` 抽象还不能约束真实 HTTP provider 的路径、幂等键、HTTP 错误和 provider 状态映射；不同 connector 容易把 404、409、running、超时各自解释成不同结果。
2. **解决：** 新增 `HttpEffectAdapter` 和标准库 `UrllibHttpTransport`，通过注入 transport 调用 query/revoke 路径；`operation_id` 统一 URL 编码，撤销请求带 operation/action/tool 身份，网络和 HTTP 结果归一到 `EffectQueryResult`。
3. **问题：** provider 的 `running/pending` 不能直接返回给只允许 `succeeded/failed/not_found/unknown` 的恢复契约，否则恢复层可能把“仍在执行”当失败。
4. **解决：** `running/not_started` 映射为 `unknown + retryable`；409 冲突映射为 `unknown`；404 或明确 `not_found` 才映射为可安全重试的 `not_found`；认证和明确 4xx 才是失败。
5. **问题：** provider 返回 `cancelled` 时，query 表示原操作失败，revoke 表示撤销动作成功；如果共用一个映射会把撤销成功误报失败。
6. **解决与验证：** 映射按 query/revoke 分开；本地 HTTP server 验证真实 urllib 请求、认证头、撤销 body 和响应大小上限。HTTP Adapter 测试扩展为 15 项。
7. **问题：** 重命名 adapter 测试后，`__main__` 手工入口仍调用旧函数名；pytest 不会覆盖这个入口，直接运行才暴露 `NameError`。
8. **解决与验证：** 更新手工入口并重新运行，`test_http_effect_adapter.py` 输出 `15 passed`；compileall 通过。
9. **边界：** 这是 provider-neutral 参考适配器，transport、认证、连接池和具体 API 路径仍由真实 provider 实现；没有绑定某家 API，不宣称完成生产 connector。

## 2026-09-29：动态配额审计与持续流量公平证据

1. **问题：** worker policy 只保存当前 `weight/max_inflight/max_active`，发生动态调整后无法回答谁改了策略、旧值是什么，也无法审计策略收紧是否影响后续 claim。
2. **解决：** 新增 `worker_job_policy_events`，记录 `created/updated/deleted`、actor、previous/current 和时间；策略写入与审计写入在同一 SQLite 事务内完成。
3. **验证：** 测试从 `max_active=1` 调到 2 再降回 1；已运行任务不被终止，调大后可领取第二个任务，调小后后续 claim 被阻止；审计四条事件的前后值和 actor 均正确。
4. **问题：** 之前的 aging 测试只证明一个低优先级任务能被服务，不能给出持续高优先级流量下的等待上界。
5. **解决与验证：** 新增 20 个低优先级任务、连续 40 个高优先级服务窗口的确定性模型，记录每个低任务 claim 窗口；n=20 时用最大观测作为 P99 proxy，当前上界为 25 个窗口。
6. **边界：** 这是单机 SQLite 调度模型的 worst-case proxy，不是生产 P99 SLA；真实多实例时钟、worker 执行时长、动态流量和跨租户预算仍需线上压测与监控。

## 2026-09-29：标准库 HTTP transport 与撤销语义

1. **问题：** provider-neutral adapter 只有 fake transport 时，无法验证真实 HTTP 请求头、JSON body、HTTPError 和响应大小边界。
2. **解决：** 增加 `UrllibHttpTransport`，限制 base URL 为 http(s)，注入认证 headers，限制响应字节数，并把 HTTPError 保留为 `HttpResponse` 交给统一状态映射。
3. **问题：** query 和 revoke 返回同一个 `cancelled` 状态时语义不同：前者是原操作失败，后者是撤销成功。
4. **解决：** `HttpEffectAdapter` 按请求方法分别映射，并用本地 `ThreadingHTTPServer` 验证真实请求、认证头、撤销 body 和大响应保护。
5. **验证：** HTTP Adapter 测试 `15 passed`；联合回归 `112 passed`；compileall 和 `git diff --check` 通过。
6. **边界：** 仍未绑定真实厂商 API；base URL、认证轮换、连接池、重试退避和 Provider 最终一致性需要具体接入时补齐。

## 2026-09-29：稳定摘要质量门与回滚

1. **问题：** `RollingSummaryBuilder` 能生成有版本和游标的摘要，但生成成功不代表内容可以安全覆盖旧版本。空摘要、超预算摘要或游标倒退都会让后续请求丢失工作事实。
2. **解决：** 新增 `summary_quality.py`，将摘要接受条件集中为结构化报告：非空、token 不超过上限、版本和 `covered_message_id` 不回退。评测集还可以声明必保留事实和禁保留事实。
3. **回滚规则：** `choose_summary()` 只有在 `accepted=true` 时才选择候选；失败时返回上一版摘要。这样摘要器升级或模型超时不会直接污染可恢复状态。
4. **接入点：** Agent Loop 在 `_build_prompt_messages()` 生成候选摘要后先评估，再写入 `AgentState.history_summary`；结果中的 `summary_quality` 保存 decision、reason_codes、token、版本和游标。
5. **验证：** 覆盖正常递进、版本/游标倒退、必保留事实缺失、禁保留事实出现、空摘要、超预算和 Agent Loop 接入，共 `9 passed`；之后联合回归保持 `112 passed`。
6. **边界：** 结构质量门只能验证显式提供的事实标记，不能独立判断自然语言摘要是否语义正确。后续接入模型摘要器时，必须使用隔离评测集和失败回滚，不能把一次生成成功当成质量证明。
## 2026-09-30：摘要质量评测入口

1. **问题：** 单元测试只能证明几个固定函数分支，不能持续比较摘要质量门在多种失败类型下是否误放行。
2. **解决：** 新增 `summary_quality_v1.json` 和 `eval_summary_quality.py`，将正常候选、空候选、超预算、版本/游标倒退、必保留事实缺失、禁保留事实整理成独立评测集。
3. **指标：** `gate_accuracy` 衡量总体决策，`rollback_recall` 衡量应拒绝候选是否被拦截，`false_accept_rate` 监控危险误放行，`reason_coverage` 检查失败是否有原因码。
4. **结果：** 6 条样本全部通过，准确率 1.0，回滚召回 1.0，误放行率 0，原因覆盖率 1.0。
5. **边界：** 评测只验证确定性结构规则；后续模型摘要器还需要独立语义评测、事实召回率、人工抽样和回滚率。

## 2026-09-30：摘要生成器适配边界

1. **问题：** 摘要质量门已经存在，但摘要来源仍直接绑定确定性 builder，后续接入模型时容易把模型调用、回退和 Agent Loop 混在一起。
2. **解决：** 新增 `SummaryGenerator` 抽象，并提供确定性实现和 callable 实现；模型调用只通过 callable 注入。
3. **回退：** callable 抛异常或返回空值时使用确定性摘要，质量门仍在后续负责版本、游标、预算和事实检查。
4. **验证：** 覆盖默认行为、模型候选和模型超时回退，共 8 项相关测试通过。
5. **边界：** 这是 provider-neutral 接口，不代表已经接入 Spark，也没有在本阶段定义模型摘要 Prompt、usage 统计或语义质量阈值。

## 2026-09-30：摘要生成器返回类型兼容问题

1. **现象：** 注入的模型摘要生成器返回普通字典时，Agent Loop 写入 `history_summary` 调用了 `.to_dict()`，触发 `AttributeError`。
2. **原因：** 生成器契约允许返回 `RollingSummary` 或映射，但状态写入分支只覆盖了对象形式。
3. **修复：** 写入前按 `to_dict()` / `dict()` 双路径归一化，Context 构造继续复用原有对象/字典兼容逻辑。
4. **验证：** 注入字典摘要回归和摘要相关测试共 `9 passed`。
