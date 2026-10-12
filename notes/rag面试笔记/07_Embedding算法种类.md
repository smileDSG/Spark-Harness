# 07. Embedding 有哪几种算法你了解过吗

> 来源：https://xiaolinnote.com/ai/rag/7_embedding_algos.html

## 一句话答案
Embedding 算法经历了三代演进：静态词向量（Word2Vec/GloVe/FastText）处理不了多义词；上下文向量（ELMo/BERT）能处理多义词但检索时需两两拼接、百万级库要跑百万次；句子级对比学习（SBERT/SimCSE/BGE/E5）用 bi-encoder 独立编码、提前算好向量，是 RAG 标配。

## 核心要点
- 演进逻辑：每一代解决一类问题的同时暴露新短板——第一代管不了多义词，第二代多义词管了但检索慢到不可用，第三代才把语义检索做到"既能用又好用"。
- 第一代：静态词向量
  - Word2Vec（2013，Google）：CBOW（周围词预测中心词）与 Skip-gram（中心词预测周围词）。Skip-gram 更常用：一个词产生多个训练样本、样本利用率高、对低频/生僻词更友好；CBOW 大数据集收敛更快，整体效果接近。经典性质：「国王 - 男人 + 女人 ≈ 女王」。
  - GloVe（斯坦福）：对语料库词共现矩阵做分解，充分利用全局统计信息，效果与 Word2Vec 差不多、常可互换。
  - FastText（Facebook）：解决未登录词（新词、专有名词、网络流行语）——把词拆成字符级 n-gram 子词（「苹果」拆成「苹」「果」「苹果」），词向量 = 子片段向量平均，见过子片段就能估算新词向量。
  - 共同局限：静态，「我吃了苹果」与「苹果手机」里的「苹果」向量完全相同；它只是记住"哪些词经常一起出现"，不是语义理解。
- 第二代：上下文相关向量
  - ELMo（2018，Allen NLP）：双向 LSTM 左右各扫一遍，隐藏状态拼接为词的上下文向量，第一个实用的上下文 Embedding。
  - BERT（2018，Google）：Transformer 替代 LSTM，Masked Language Model 预训练，[CLS] 表示整句，双向表达能力全面超越 ELMo。
  - 检索致命缺陷：比较两句相似度必须把两句拼在一起喂给 BERT——查询 × 每个候选 chunk 两两拼接，百万文档跑百万次；BERT 单次前向约几十毫秒，累计就是好几个小时，用户等不起。
- 第三代：句子级对比学习 Embedding
  - SBERT（Sentence-BERT，2019）：bi-encoder，两句各自独立过 BERT 得句级向量，只用余弦比较。文档向量可提前全部算好入库，查询只需算一次向量 + 余弦，毫秒级返回；2013→2019 的关键就是牺牲 Cross-Encoder 的 token 级交叉交互换数量级速度。示例代码用 `all-MiniLM-L6-v2`（sentence_transformers + sklearn cosine_similarity）。
  - SimCSE（2021，普林斯顿）：对比学习——同一句话两次 dropout 得两个向量作正样本对拉近，batch 内其他句向量作负样本推远；无需人工标注。解决的隐藏问题：BERT 原生句向量「各向异性」（向量挤在窄小锥形区域、空间利用扭曲），对比学习把向量「撑开」使语义空间均匀。
  - BGE（BAAI，北京智源）：大规模中英文数据对比学习训练，中文 RAG 流行开源模型，同时提供 bi-encoder 与 reranker 两种形态。E5（微软）：英文常用对比学习 Embedding。
- 三代对比表（原文）：

| 世代 | 代表模型 | 核心特点 | 主要局限 | RAG 适用性 |
| --- | --- | --- | --- | --- |
| 第一代 | Word2Vec、GloVe、FastText | 词级静态向量 | 无法处理多义词，词级非句子级 | 不适用 |
| 第二代 | ELMo、BERT | 上下文动态向量 | 检索需两两拼接，速度极慢 | 不适用于实时检索 |
| 第三代 | SBERT、SimCSE、BGE、E5 | 句子级 bi-encoder + 对比学习 | 精度低于 cross-encoder | 标配，速度精度平衡最优 |

- 第三代之上的新趋势（非独立第四代，2025-2026）：
  1. 指令感知 Embedding（如 Qwen3-Embedding）：按检索指令动态调整向量，同文本在「找相似问题」与「找答案」两种意图下产生不同向量。
  2. Matryoshka 表示学习（MRL）：前 N 维即承载有意义语义，可截断维度平衡精度与存储。
  3. 多模态 Embedding：同一模型编码文本与图片，支持跨模态检索。

## 关键概念
- bi-encoder（双塔）：查询与文档各自独立编码为向量，检索=一次编码+余弦比较，文档向量可离线预计算。
- Cross-Encoder：查询与候选拼接后深度交叉注意力打分，精度高质量好但每对都要跑一次模型，只能用于精排。
- 对比学习：正样本对拉近、负样本推远的训练范式，SimCSE 用 dropout 构造正样本、batch 内负样本。
- 各向异性：BERT 原生句向量分布挤在狭窄锥形区域，导致相似度区分度差；SimCSE 等对比方法缓解。
- 未登录词（OOV）：训练集没见过的词，FastText 用字符 n-gram 子词处理。

## 工程取舍与坑
- bi-encoder vs Cross-Encoder 的核心取舍：分开编码看不到两句 token 的交叉关系，微妙匹配上精度不如 Cross-Encoder，换来数量级速度——RAG 这种速度优先场景完全值得，所以工程用「bi-encoder 粗召回 + Cross-Encoder 精排」两段式。
- 常见追问 1：「BERT 效果好为什么不直接拿来检索」——答两两拼接 O(N) 次前向、百万次×几十毫秒=数小时。
- 常见追问 2：「Word2Vec 不行那 FastText 呢」——静态问题仍在，只是解决了新词；对句子级语义检索仍不适用。
- 坑：以为「Embedding=Word2Vec」或「用 BERT [CLS] 直接检索」都是过时/不可用方案；面试要按"每代补上代坑"的脉络讲。

## 对 spark-assistant 的启示
1. 本项目 `rag/models.py:43 tokenize`（小写去空白 + `[a-z0-9]{2,}` 词面 + 中文/数字 2~3 元 n-gram）思路恰是"第一代/词面"路线：n-gram 类似 FastText 的子片段思想，能缓解新词问题，但本质仍是静态词面匹配，无法处理多义与同义改写——这正是 `retriever.py` 单路词法检索在 holdout 上 Recall@5 只有 0.611 的根因，可在设计文档里用"三代演进"框架论证为什么要补第三代语义向量路。
2. 新增向量路应严格采用 bi-encoder 形态（SBERT 式，如 bge 系列），文档向量在 `rag/ingest.py sync` 时预计算落库，查询时只编码一次——符合"引擎层纯标准库、查询路径不跑重模型"的约束：模型推理只出现在摄取期和一次查询编码，检索本体退化为 SQLite 读 BLOB + Python 算余弦（50 条 × 1024 维暴力扫完全可忽略，未来千级也仅需十毫秒级）。
3. 精排与召回分层：如果将来引入 rerank，应采用 BGE 家族自带的 reranker（Cross-Encoder）放在 `rag/service.py build_context` 组装前，而不是幻想用 Cross-Encoder 做全库检索——这同时给面试一个"我懂两阶段排序"的落点。
4. 提及新趋势对接项目：Qwen3-Embedding 的指令感知特性对本项目「找相似笔记 vs 找答案」两种意图有价值，但按工程优先级应放到二期；一期只做最朴素的句子级 bi-encoder 向量路，避免在 50 chunk 的小库上过度设计。
