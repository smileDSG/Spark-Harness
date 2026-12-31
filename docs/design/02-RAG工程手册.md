---
title: RAG 工程手册
tags:
  - rag
  - retrieval
  - harness/knowledge
aliases:
  - 检索增强生成
---

# RAG 工程手册

## RAG 解决什么

RAG 在生成前检索外部资料，缓解知识时效、私有资料访问和无依据回答问题。它不是“让模型更聪明”。准确性取决于文档摄取、切片、索引、召回、上下文组装、引用和拒答全链路。

```text
离线：文档 -> Loader -> Normalize -> Chunk -> Index -> Publish
在线：Query -> Rewrite/Route -> Retrieve -> Rerank -> Context
     -> Generate -> Citation Check / Refusal
```

## 文档加载和 metadata

所有 Loader 输出统一 `Document(content, metadata)`。metadata 建议包括 source、文件 hash、页码/行号、章节标题、类别、作者、创建时间和索引版本。

格式挑战：PDF 多栏/表格、Word 样式与嵌套表格、HTML 导航噪音、扫描件 OCR、代码结构。当前 Harness v1 先支持 Markdown、纯文本、代码；其他格式通过 Loader Adapter 增加。

## 切片

切片目标是让片段可独立检索、理解和引用，不是机械截长文本。

| 文档类型 | 建议切法 | 备注 |
|---|---|---|
| Markdown | 标题感知、段落边界 | 保留完整 heading 路径 |
| 代码 | 函数/类/模块结构 | 尽量不截断定义 |
| FAQ | 问答对整体 | 答案不与问题分离 |
| 普通长文 | 段落/句子递归切分 | 维护行号、适量 overlap |

课程经验值：chunk 长度可从 embedding 最大 token 的 50%-70% 起试，overlap 约 10%-20%；具体区间依任务和文档类型而定。教学示例参数不直接等于生产参数，必须在本项目数据上比较。切片参数进入索引版本。

## Embedding 与向量库

Embedding 把 Query 和文档映射到语义空间；常见距离包括 Cosine、Dot Product、L2。中文任务要看中文/多语言能力、长度、部署、成本、延迟；换模型必须重建或隔离索引。

向量库负责存储 vector、原文、metadata，并按 query 返回候选。Harness 应先定义 `EmbeddingProvider` 和 `VectorStore` seam；第一版用 lexical baseline，不为使用某个框架而引入大型依赖。

## 检索策略

| 方法 | 长处 | 风险/成本 |
|---|---|---|
| 关键词/BM25 | 专有名词、版本号、精确值 | 同义表达召回弱 |
| 向量 | 语义相近表达 | 可能漏精确词和编号 |
| 混合检索 | 互补召回 | 需要融合与调参 |
| Reranker | 精排相关性 | 增加模型延迟和成本 |

先粗召回再精排。RRF 可融合不同分值尺度，Rerank 候选数先大后小。Top-K 是质量与 Token 的旋钮：精确问答可试 3-5，开放问题可试 5-10，最后由 golden set 决定。

## Query 处理

- History-aware rewrite：把多轮指代变为独立问题。
- Multi-Query：从多个角度改写并去重。
- HyDE：生成假设答案用于语义检索。
- Step-back：先检索抽象背景。
- Sub-question：拆分多跳问题并合并结果。
- Router：按事实/概念/流程/比较类型选择策略。

这些方法增加调用和不确定性。Harness 首版只考虑轻量历史改写及可选 Multi-Query，限制额外调用次数并记录 trace。

## Context、引用和拒答

少量结果用 Stuff；大量独立片段再考虑 Map-Reduce；Refine 精度较高但串行慢。把最相关片段放首尾可缓解 Lost-in-the-Middle。

每个结果必须有稳定 chunk identity 和 source/page/line/section。生成要求：只依据检索材料、用 `[C#]` 引用、无依据明确拒答。最终输出经过 Citation Validator：引用必须存在于本次 ContextPack。

Context 层负责去重、排序、预算、引用编号和拒答信号；不得让模型自行创造引用。

## 增量索引和一致性

每个文档维护内容 hash、更新时间、大小、状态和版本。新增、修改、删除分别同步；hash 不变就跳过。构建新索引时先写 staging version、检查文档/chunk 数，再原子切换 active version，查询不会读混合版本。

答案缓存至少绑定 index version、Prompt 版本和模型版本。多租户过滤必须落在 metadata/store 权限，而不能只靠 Prompt。

## 评估与失败归因

检索指标：Recall@K、Precision@K、Hit Rate、MRR、NDCG；初期用 Recall@5 + MRR。生成指标：Faithfulness、Relevance、Completeness、Harmfulness。另测引用准确、拒答准确、上下文长度、调用数和延迟。

失败归因按顺序：

1. 检索结果是否含答案？否则调 chunk/retriever/rerank。
2. 知识库是否含答案？否则查 loader、范围和更新。
3. Context 有答案但生成错误？查 Prompt、模型和校验。

评测集包含简单事实、推理、多跳、what/how/why/compare 和不可回答问题；对 no-RAG、不同 chunk 配置做对照。自动评测和人工标注结合。

## 当前 Harness 的 RAG v1

```text
rag/models.py       Document / Chunk / SearchHit / Citation
rag/loaders.py      Markdown / text / code
rag/chunker.py      heading-aware + line metadata
rag/ingest.py       hash/mtime incremental sync
rag/store.py        SQLite index versions
rag/retriever.py    Chinese n-gram + exact terms
rag/context.py      dedupe / ordering / budget / citations
rag/service.py      sync / search / build_context
```

先召回 top 8、同文件限制 chunk 数、上下文默认约 2500-3500 字；这些是起始配置，必须测量并保留可调项。无命中走明确拒答，可将现有 `search_files` 作为人工/Agent 的 fallback，而不是冒充 RAG。

升级顺序：`lexical -> rewrite -> local embedding -> hybrid/RRF -> rerank -> limited corrective retrieval`。Graph RAG 和层级索引只有出现明确规模/多跳需求时才进入。

## 课程章节脉络

| 章节范围 | 学到的工程点 | 落地结论 |
|---|---|---|
| 1.1-1.3 RAG 入门与挑战 | Indexing + Querying；对比开启/关闭 RAG；替换资料和 chunk 参数实验 | RAG 不是 fine-tuning；知识更新必须可重复，需记录 no-RAG 对照 |
| 2.1-2.2 Loader/Chunk | 多格式统一 Document；结构感知切片；metadata 可过滤和溯源 | v1 先 Markdown/text/code，行号和 heading 是硬要求 |
| 3.1-3.2 Embedding/Vector Store | 向量表达语义；模型和存储可替换；模型更换会影响索引 | 抽 Provider/Store seam，模型版本进入 index identity |
| 4.1-4.5 检索 | Top-K、向量/关键词、混合召回、RRF、Rerank | 先建 lexical baseline，离线对比后再增加 Adapter |
| 5.1-5.4 Query 处理 | 改写、多查询、HyDE、Step-back、子问题、Router | 按问题类型启用，控制额外模型调用 |
| 6.1-6.5 Context/引用/拒答 | Stuff/Map-Reduce/Refine、Lost-in-the-Middle、chunk 引用、拒答 | v1 用预算化 Stuff + 引用校验 + 无依据拒答 |
| 7.1-7.6 评估 | 检索和生成分层评测，失败归因，固定数据集 | Recall@5/MRR + Faithfulness/引用/拒答；失败区分数据/召回/生成 |
| 8.1-8.4 进阶 RAG | Agentic、Graph、Self/Corrective、层级索引 | 利用既有 Agent Loop，最多一次重检索；其他方案按问题规模后置 |
| 9.1-9.3 数据管道 | hash 增量、删除同步、索引快照、成本和隔离 | staging version + 原子发布；缓存绑定索引/Prompt/模型版本 |
| 10.1-10.3 可观测 | 全链路 tracing、延迟/空检索/拒答/Token、反馈闭环 | 结构化 spans、反馈审核集、A/B 或固定 eval 证明优化 |

课程实验中出现的数字（如 chunk 长度、提升比例和延迟目标）是参考值，不是本仓库承诺；必须用本地 corpus 和模型重新测量。

后续：[[06-质量评测与安全策略]]、[[04-Spark-Harness模块架构]]。
