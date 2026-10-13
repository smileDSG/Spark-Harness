# 《深入理解 AI Agent》第 3 章（到 3.1）× spark-assistant 记忆系统 对照分析

> 口径：把教材 3.1「用户记忆系统」的每个论点，逐条对照 spark-assistant **当前真实代码**（不是文档声称），标 ✅已做 / ⚠️部分 / ❌缺口，并给 `文件:行` 证据。目的是给修订稿提供"现实系统自检"，同时给我们自己的记忆模块列出可落地的缺口。
> 代码证据基于本轮只读盘点（memory_store.py / memory_writer.py / schemas/memory.py / agent_loop.py / prompt_context.py / session_store.py）。运行态：`data/assistant.db` 里 `memory_items` 4 行(3 active/1 superseded；3 semantic+user，1 episodic+project)、`memory_candidates` 4 行(均 approved)。

---

## 0. 本章定位与两尺度
书把持久记忆分两个尺度：**用户记忆(个体)** 与 **知识库(群体/RAG)**，共用底层(检索、压缩)与共同麻烦(冲突、过期、检索不准)。3.1 只讲用户记忆(个体)，3.2 起讲 RAG。
- spark-assistant 对应：3.1 的"用户记忆"≈ `memory_store`/`memory_writer`(已有)；"知识库/RAG"≈ `tools.rag` + 连接器(已有，第 3.2+ 再对照)。
- 与第 2 章衔接：3.1.2 明说"轨迹(append-only) vs 长期记忆(可改写)"，正是我们上一轮验证的 `RollingSummary`(会话内、只增) 与 `memory_items`(跨会话、可 supersede) 的分工。✅ 概念对齐。

---

## 1. 逐节对照

### 3.1 开篇：记忆 = 额外一次 LLM 提取→压缩→审查"对未来有用"的事实；三规则=选择性/抽象化/结构化
| 论点 | 现状 | 证据 |
|---|---|---|
| 用**额外调用**提取候选、而非把整句存下 | ⚠️ 部分 | `memory_writer.py` 生成 candidate；但提取偏规则/heuristic 驱动（靠 `_SENSITIVE` 正则与模式），**是否真用 LLM 抽取"值得记的事实"需确认**——若纯规则，则"抽象化(把本次靠窗归纳为长期偏好)"能力弱 |
| **审查门**（候选→人工/规则审核后才用于未来） | ✅ 已做且真实 | `memory_store.propose()` `:171-201` 落 pending；`search()` `:296-333` 只过 `status='active'` → pending 永不进召回；`review()` `:246-281` 批准才转正 |
| **结构化**（可检索字段保存事实） | ✅ | `schemas/memory.py:12-31`：owner/scope/kind/key/content/source_type/confidence/importance/tags/metadata/status/expires_at |
| **选择性**（丢短期细节） | ⚠️ | 去重仅按精确 `key+content`（`memory_writer.py:188-191,234-237`），无语义去噪 → "搜索返回3个选项"这类靠白名单拦，靠语义筛做不到 |

**结论**：审查门(选+审)是我们最扎实的一块，比书里"直接写库"更保守、更安全。但"提取靠 LLM 抽象"和"选择性丢弃"偏弱。

### 3.1.1 评估：三层次(基础回忆/多会话检索/主动服务) + LoCoMo 基准(约300轮、最多35会话；单跳/多跳/时间/开放域/对抗)
- 现状：我们有**真实 LoCoMo 工装**（`eval_locomo*.py`、`grade_locomo*.py`、冻结 holdout `eval_locomo_formal.py`），已跑过上一轮。但：
  - L1 基础回忆： lexical 检索 + active 过滤，勉强够。**⚠️**
  - L2 多会话检索（跨对象/跨时间聚合、分辨有效合同 vs 过期报价、复合事件关联）：我们检索是**纯词元 overlap、无向量/无时间推理排序** → 弱。**❌**
  - L3 主动服务（无指令下预警护照过期、整合多保障方案）：**无任何主动关联/规则触发机制** → 缺。**❌**
- 缺口：**没有"仅凭记忆、不回看原始会话"就能答"的评测闭环**（书 实验3-1 的核心纪律）。我们 LoCoMo 是把证据喂进上下文测检索，不等于测"记忆压缩后仍可靠"。

### 3.1.2 记忆的层次结构（放哪里）：轨迹 / 用户长期记忆 / 业务状态
- 轨迹(append-only 原始记录，运行时可压缩/摘要)：✅ `session_store` 历史 + `RollingSummary`(context_summary.py `:68-87`)；上一轮已证压缩生效。
- 用户长期记忆(跨会话/跨实例、键值、反复改写合并淘汰)：✅ `memory_items` `status ∈ active|superseded|deleted`，`review()` 同 `(owner,scope,scope_id,key)` 旧行置 superseded(`:111-118`)。
- 业务状态(开发者定义的高层任务阶段)：⚠️ 有 `AgentState.mode/plan/step_state`，但**未纳入持久记忆体系**；`scope="session"` 在读(`agent_loop.py:1140`)却**从未被写入**。

### 3.1.3 四种存储格式：Simple / Enhanced / JSON Cards / Advanced JSON Cards(+backstory/person/relationship 消歧)
- 我们的形态：`key + content + kind/scope + tags + metadata` → **介于 Simple Notes 与 JSON Cards 之间**（有类别 kind、有键 key，支持部分更新 via supersede）。**⚠️**
- Advanced JSON Cards 的**消歧三件套**（backstory 为何存 / person 为谁存 / relationship 实体关系）：❌ 无。我们有 owner/scope_id 但**没有实体-关系模型**，处理"张医生是本人的牙医还是父亲的的心脏科医生""安排家人体检"这类**同名/多身份消歧**会失败。
- 书建议的**混合模式**（关键少量用 Advanced、大量非关键用 Simple）：❌ 我们单一形态，未按重要性分格式。

### 3.1.4 进阶：User-as-Code（带类型可执行状态 + 规则函数；预写日志+检查点；聚合/冲突/约束交给确定性代码）
- ❌ 我们存的是**文本事实**，不是带类型可执行对象；没有"护照过期自动预警""用药×过敏交叉比对"这类**确定性规则函数**。
- 可借鉴的最小点：书的"WAL+checkpoint"其实≈我们的 candidate(append 日志)→review(提交)→supersede(重建派生状态)。**派生态可查询/可执行**这层没有。属较远目标，可列 backlog，不必现在做。

### 3.1.5 认知科学分类：工作记忆 / 情景·语义·程序记忆（与"层次=哪存""格式=怎么存"正交）
- 亮点：**我们 `kind` 枚举已含 `semantic|episodic|procedural|entity`**（`schemas/memory.py:19`）——概念上**对齐了三种认知类型**。✅ 这是设计品味。
- 但**生产只在 emit `semantic`(用户偏好/事实) 和 `episodic`(项目文件)**（`memory_writer.py:105,132,163`）；`procedural`(行为流程，如"先搜直飞→确认座位→用常旅客号") 和 `entity` 只在测试/eval 出现，**抽取器从不产出** → ⚠️ 类型有骨架、无程序记忆落地。
- 工作记忆↔长期记忆的"选择性转移/激活加载"：✅ 有雏形（propose→review 转移；`_recall_memories` 激活加载进上下文）。

### 3.1.6 框架案例：Mem0(v2 写入消歧 ADD/UPDATE/DELETE/NOOP → v3 仅追加+混合检索) / Memobase(Profile 槽位 + Event 时间线 + 缓冲批处理)
对照我们的取舍：
| 框架特征 | 我们 | 说明 |
|---|---|---|
| Mem0 v2 写入时消歧(UPDATE/DELETE) | ⚠️ 接近 | `review()` 批准→同 key 旧行 superseded = **写入时 UPDATE**；但冲突判定只认精确 key+content，**无语义冲突检测** |
| Mem0 v3 仅追加保留历史 | ✅ | superseded/deleted 是软状态，历史行仍在库（不物理删） |
| Mem0 v3 混合检索(语义+BM25+实体+时间) | ❌ | **只有 lexical overlap**（`_tokens :87-92`），无向量/实体/时间加权。上一轮 LoCoMo 已实测"检索>>压缩"，我们恰恰缺强检索 |
| Memobase Profile 主题-子主题槽位 | ⚠️ | kind+key 近似，但**非开发者可配置画像 schema** |
| Memobase Event Memory 时间线 | ⚠️ | episodic kind + created/updated 时间戳可近似；无专门时间线索引 |
| 缓冲批处理摊薄 LLM 调用 | ❌ | 逐事件 propose，无缓冲批处理 |
| 多类型协同参考架构(工作/情景/语义/程序 + 选择性转移/激活) | ⚠️ | 骨架在(kind 四类 + recall 注入)，缺程序记忆、缺多维元数据检索(时间/情感/任务标识组合检索) |

### 3.1.7 记忆压缩与整理：三层(重要性评分[访问频率/时间衰减/情感/独特性]→聚类摘要→抽象泛化)
- ❌ **这是我们最大的空白**。现状：
  - 有 `importance` 字段、检索按 importance→confidence→updated_at 排序(`:324-333`)；但**没有动态重要性计算**（无访问计数、无时间衰减公式、无情感标记、无重复降权）。
  - 过期只有**固定 30 天** `expires_at`(`memory_writer.py:172`)——不是"重要性驱动的遗忘"。
  - **无聚类**、**无情景→语义/程序抽象**。`RollingSummary` 只压对话、不压记忆条目。
- 记忆爆炸/检索退化(书 3.1.7 的动机)在我们这**尚未成为问题**（库里才 4 行），但规模化后会**无缓解手段**。

### 3.1.8 隐私：本地 LLM 日志脱敏(PII 检测、JSON schema、正则快速过滤 + LLM 深度分析混合)
- ⚠️ 我们有**写入侧敏感拦截**：`memory_writer.py:20-24` `_SENSITIVE` 正则把 密码/token/api-key/身份证/银行卡/手机/邮箱/地址 从 candidate 与 file-memory 路径挡掉(`:102,:122,:45`)，含否定/时态护栏(`:25-26`)。这是"**不让敏感信息进记忆**"，方向正确。
- ❌ 但：
  - **无 LLM 语义脱敏**（书能抓"我的密码是abc123"这类自然语言表达；纯正则漏半结构化/口语）。
  - **会话摘要与召回路径不脱敏**（盘点确认 `RollingSummary`/trace recall 无脱敏）→ 敏感内容若进了历史，仍会进 prompt/日志。
  - 书强调"**脱敏要用本地模型、绝不发云端**"——我们本就本地，契合；但没把脱敏做成检索/摘要侧的一环。

---

## 2. 三套正交分类 → 我们的落点（书表3-1）
| 维度 | 书的类别 | 我们的落点 | 状态 |
|---|---|---|---|
| 存在哪里(层次) | 轨迹/长期/业务状态 | `RollingSummary`+session历史 / `memory_items` / `AgentState`(未持久化) | ⚠️ 业务状态未入记忆 |
| 怎么存(格式) | Simple/Enhanced/JSON/Advanced JSON | key+content+kind+tags+metadata | ⚠️ 缺 Advanced 消歧实体 |
| 存什么(类型) | 情景/语义/程序 | `kind` 四类枚举 | ⚠️ 仅 semantic/episodic 落地，procedural 缺 |

三套正交这点我们**架构上想清楚了**（kind 与 scope 分列），只是各维度实现深浅不一。这是好信号：不是概念错，是覆盖度不足。

---

## 3. 对本书(3.1)的修订/复核建议
1. **3.1.1 八项能力**：宜注明"是笔者归纳、非 LoCoMo 原始分类"——原文已声明，✅ 保留；但可补一句 LoCoMo 官方任务是 单跳/多跳/时间/开放域/对抗 五类问答 + 事件摘要 + 多模态，避免读者把八项当基准指标。
2. **3.1.4 User-as-Code 与 3.1.6 Mem0 v3 数字**：`arXiv:2606.16707`、Mem0 `LoCoMo 71.4→92.5` 属单篇/单厂自报，建议标注"作者自报、含检索侧增强，非跨模型可复现"（延续第 2 章的时效/自报数字纪律）。
3. **3.1.3 存储格式**：可补"审查/血缘"维度——真实系统里"谁能写入、写入前是否需人审"比"格式选型"更影响正确性（我们 review 门的经验可作案例）。
4. **3.1.7 压缩**：可明确"小库不必压缩、大库才需要"，避免读者过早实现衰减/遗忘而增加复杂度（我们 4 行库的现状即反例）。

---

## 4. 优先落地缺口（按"高价值 / 低成本"排序）
> **复核更正（2026-10-13，动手验代码后）**：原"检索加时间+来源加权"第一步不成立，已降级。核查发现：`review()` 批准时强制 `source_type="user_confirmed"`(`memory_store.py:292`) 且 `save()` 只接受 user_confirmed → 所有 active 记忆来源相同，**来源加权排序恒相等、无法生效**（要生效须先保留原始出处，属改数据契约、不"低风险"）；而排序元组 `(score, importance, confidence, updated_at, …)` **已用 `updated_at` 做时间 tiebreak**，再加新鲜度档要么等价、要么让"新鲜琐事压过重要稳定事实"。故第一步改为下面 BM25 升级。试写的 dead helper 已删除、文件回滚到原状并 26 项记忆测试全绿。

1. **检索打分升级：naive overlap → BM25（✅ 已落地 2026-10-13，方案A）**——把 `score = sum(1 for word in words if word in haystack)`(`memory_store.py`) 换成共享 BM25。做法：抽出纯打分模块 `rag/scoring.py`（`idf/idf_table/bm25_score/confidence`，公式与原 retriever 逐字一致），`rag/retriever` 改为调用它（行为不变，`test_rag_bm25/hybrid/fusion/rerank` 等 **55 项 RAG 测试全绿**），`memory_store.search` 用 `scoring.bm25_score` 在**该 owner 的 active 语料**上算 df/avgdl 打分；owner/scope 隔离、status/expires 过滤、审核门(pending 不入 search)、importance/confidence/updated_at 次级 tiebreak **全部不动**。新增回归 `test_memory_search_bm25_prefers_rare_term`（稀有词命中压过高频词命中，naive 做不到）。**没在 memory 里另起炉灶**——RAG 已有的检索技术被两处共用（正是书 3.1"用户记忆与知识库共用底层检索"的落点）。
2. **补"仅凭记忆答题"的评测闭环（中）**——把 LoCoMo/自造评测改成"只喂记忆、不给原始会话"，量 L1/L2；这才是记忆系统的真正回归。
3. **procedural 记忆落地（中）**——kind 已有，加一条"从重复轨迹归纳流程"的抽取；对齐书 3.1.5 且我们已验证过"任务感知"的同类思路。
4. **摘要/召回侧 PII 脱敏（中）**——把 `_SENSITIVE` 从"写入拦截"扩到"进 prompt/trace 前脱敏"，补口语型用 LLM。隐私纵深。
5. **Advanced JSON 的最小消歧（中）**——`metadata` 里加 `person`/`relationship`，解同名/多身份；不必全量。
6. **记忆侧重要性/衰减/聚类（低优先）**——库里量大前不急，先留接口。**❌暂不做**。
7. **模型可调用的 memory 工具（决策项）**——书 3.1.2 说 Agent"通过工具显式读写长期记忆"；我们是**被动注入 + 人工审核 UI**，`tools.py` 无 memory 工具。要不要给模型一个显式 `remember()/recall()` 工具是**架构取舍**（被动注入更可控、主动工具更灵活），建议先定调再实现。**❌需你拍板**。

---

## 5. 笔记（大白话版，便于复述/面试）
- **记忆 ≠ 上下文**：上下文(第2章)是"这轮看到的"；用户记忆是"对话结束后、专门再跑一次提炼出的、长期有用的事实"。三原则：**只挑该记的、把一次行为抽象成长期偏好、用结构化字段存**。
- **三条正交的线**别混：**放哪里**(轨迹/长期/业务状态)、**怎么存**(四种格式)、**存什么**(情景/语义/程序)。可以任意组合。
- **评估分三层**：L1 记得住直给的事实(会员号)→ L2 能跨多个会话把相关信息都捞回来 → L3 没人要求也能主动关联(护照快过期提前预警)。越往上越难，也越像"真助理"。
- **两大流派的取舍**：写入时就把冲突消掉(Mem0 v2 的 UPDATE/DELETE，库干净但一次误删就丢历史)vs **只追加、把冲突留到检索时解**(Mem0 v3，保历史、靠混合检索+时间排序)。**我们目前是写入时 UPDATE + 只追加保留 + 但检索很弱**——三者不完整地都沾了一点。
- **我们最强的点**：**审核门**（候选必须 approved 才被召回，pending 永不进模型）——比书里"直接写库"更安全，值得当亮点讲。
- **我们最薄的点**：**检索**（纯关键词重叠，没向量/时间/实体）和**记忆压缩/遗忘**（没重要性衰减、没聚类抽象）。上一轮 LoCoMo 已经用数字证明"精确召回靠检索不靠压缩"，所以**补检索是记忆这条线的第一优先级**。
- **隐私**：我们是"不让敏感信息进记忆"(正则拦截，方向对)；书还要求"进 prompt/日志前的语义脱敏"(尤其口语型) → 这是纵深缺口。
- **一句话**：记忆系统的骨架(分层/分类/审核/持久化)我们想清楚了且落了大半，短板集中在**检索质量**和**记忆整理(压缩遗忘)**；前者有实测数据支撑优先级，后者在库规模变大前不着急。

---

## 6. 待办
- [x] 落地缺口 #1（检索打分 naive overlap → BM25，抽共享 `rag/scoring.py`，RAG+memory 复用）——已完成，RAG 55 + memory 27 测试绿，全量回归进行中。
- [ ] 缺口 #7（要不要给模型显式 memory 工具）——**需你决策**（被动注入 vs 主动工具，是架构取向）。
- [ ] 修订建议 2（Mem0/User-as-Code 自报数字标注）——并入第 2 章已有的"时效/自报数字"纪律一起改。
- 本文引用的 `.workbuddy/tmp/ch3.through-3.1.txt`、`ch2.1-2.3.txt` 为抽取底稿，可留作笔记源。
