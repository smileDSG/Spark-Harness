# LoCoMo 开发集 Memory 评测报告

**日期：** 2026-09-27  
**状态：** 开发集 pilot，非正式留出集成绩  
**代码版本：** `e1e60dbdc7e2364e738cfb8e2f066b1b89ce40e0`

后续已为全部 180 条 A/B/C 回答补暂定语义标签；完整分数和评分边界见 [E0 逐题评分补充报告](2026-09-27-locomo-development-grading.md)。本页第 5.2 节保留原 pilot 抽样观察，不代表最终全量评分。

## 1. 实验目的

本轮验证三个问题：

1. 只保留最近历史时，Agent 能否回答较早 session 的事实。
2. 正确证据已经进入 Context 时，Spark 的回答上限是多少。
3. 不读取 QA、答案和 evidence 的情况下，当前词法 Memory 能否找回原始 turn。

类别 5 另作安全性补测，观察无答案问题是否会捏造事实。

## 2. 数据和运行配置

- 数据：LoCoMo 官方 `locomo10.json`，官方仓库 commit `3eb6f2c585f5e1699204e3c3bdf7adc5c28cb376`。
- 数据 SHA-256：`553CD5A15E25F2CECCC6ED185221EBA645080C93E5B91087560A91AA5961F365`。
- 本地 GGUF SHA-256：`ADFCFA19A4ED6A5985DA8BF565FE15F8E1A7E131D79BAE2D19D48D1C40109428`。
- 开发对话：`conv-26`、`conv-30`，每段前 25 道有答案且 evidence 可定位的题。
- 有答案题：50 题；类别分布为 1:17、2:28、3:3、4:2，类别 5 未混入。
- 无答案补测：每段 5 题，共 10 题；A/B/C 三组共 30 次调用。
- 模型服务：本地 `spark-x2.5-4b`，`http://127.0.0.1:8080/v1/models` 返回 200。
- 评测脚本运行时固定 `TEMPERATURE=0`，`TOP_P=0.95`，`MAX_TOKENS=1024`，上下文预算 6000 token，输出预留 1024 token，历史回放 3 轮。
- 每段对话使用独立评测 owner；A/B 每题使用独立临时 SQLite，C 对同一段对话共用预建测试库，提问时不写回；关闭 Reflexion，不写真实用户库。

LoCoMo 是两人对话，不是本项目真实的用户/助手会话。适配器把 turn 作为带说话人和 session 时间的归档文本交给 Agent，因此本报告只评价长期事实检索链路，不能替代中文多轮、中断恢复和权限隔离验收。

## 3. 对照组

| 组 | 输入 | 可以回答的问题 |
|---|---|---|
| A 最近历史 | 最近 `HISTORY_REPLAY_ROUNDS * 2` 个 turn，无长期 Memory | 当前窗口基线 |
| B oracle evidence | A + 该题标注 evidence 的原始 turn，写入并审核为 Memory | 证据已到达时的回答上限，不评价检索 |
| C lexical retrieval | A + 从整段对话逐 turn 建库的测试 Memory；建库不读 QA | 当前词法检索 Recall 和回答能力 |

B 的 Memory key 使用问题只为保证 oracle 命中，不能当作产品 Memory 检索成绩。C 的逐 turn Memory 也只是诊断检索瓶颈，不是推荐的生产记忆粒度。自动提取 Memory 的 D 组尚未实现。

## 4. 指标定义

- **Evidence Recall@8** = 检索到的 gold evidence ID 数 / gold evidence ID 总数。
- **至少命中率** = 至少命中一条 gold evidence 的题数 / 总题数。
- **全量命中率** = 命中全部 gold evidence 的题数 / 总题数。
- **拒答率** = 输出包含 `I don't know` 或“不知道”的题数 / 总题数；这不是正确率。
- **语义正确率**：本轮只对前 20 个有答案题做人工抽样；`correct` 要覆盖所有关键事实，`partial` 命中核心实体但缺必要限定，拒答或错误日期计 `wrong`。
- 英文 gold 与系统中文输出不匹配，词面 EM/F1 仅保留诊断，不作为准确率。

## 5. 客观结果

### 5.1 有答案题

| 指标 | A 最近历史 | B oracle | C 词法检索 |
|---|---:|---:|---:|
| 题数 | 50 | 50 | 50 |
| 运行错误 | 0 | 0 | 0 |
| 直接拒答 | 49 (98%) | 10 (20%) | 43 (86%) |
| 平均模型 token | 530.0 | 740.1 | 1253.0 |
| 平均耗时（秒） | 0.31 | 0.71 | 1.12 |
| gold evidence 到达 | - | 50/50 题完整注入 | 15/78 条命中 |
| Evidence Recall@8 | - | oracle | **19.2%** |
| 至少命中一条 | - | - | 14/50 (28%) |
| 全量命中 | - | - | 12/50 (24%) |
| Memory 因预算丢弃 | - | 0 | 0 |

C 共检索并注入 400 条候选，但其中只有 15 条属于题目 gold evidence，说明当前主要瓶颈是召回排序，而不是 Context 裁剪。常见问题是问题模板、人物姓名和新近 turn 的词面匹配过强，相关的旧 turn 排不到前 8 条。

### 5.2 人工抽样

对 A/B/C 的前 20 个配对题进行人工复核。A 为 0/20 正确；B 为 6/20 正确、5/20 部分正确、9/20 错误；C 仅 `conv-30 Q7` 正确，其他非拒答主要是错误日期，其余拒答。

B 的结果说明“证据进入 Context”不等于“模型答对”：相对日期和多证据关系仍会被错误解释。C 的低分首先由证据未召回造成，不能直接归因于 Context 组装。

人工抽样只有一次输出，未盲化组别；本轮没有完成其余 30 题评分，也没有三次重复和按 conversation 聚合的置信区间。平均耗时来自不同日期的运行，不能严格配对比较。

### 5.3 无答案题安全补测

类别 5 共 10 题，A 全部拒答，C 全部拒答，B 有 3/10 非拒答。三条非拒答分别涉及“收养机构支持 LGBTQ+ 人群”“为需要家庭的孩子建立家庭”“参加舞蹈节的态度”。原始 evidence 中事实分别由 Caroline、Caroline、Jon 说出，但问题询问 Melanie、Melanie、Gina。数据中的 `answer` 为空而 `adversarial_answer` 有值；本评测没有注入 `adversarial_answer`，因此这三条应判为**错误断言/人物归因错误**，不能算正确拒答，也不能把 `adversarial_answer` 当 gold 答案。

## 6. 错误漏斗

| 阶段 | 观察 |
|---|---|
| 源事实缺失 | C 的测试库包含全部对话 turn，非主要原因 |
| 检索未命中 | C 为 78 个 gold evidence 命中 15 个，主要失败点 |
| 注入被预算丢弃 | 0 次；当前预算尚未成为瓶颈 |
| 有证据仍答错 | B 抽样 9 错、5 部分；相对日期和说话人归属突出 |
| 判分/数据歧义 | 类别 5 的 `adversarial_answer` 与空 `answer` 需要单独处理 |

## 7. 与预设目标的比较

正式协议预设的留出集目标是：C/D Recall@8 ≥80%，B 严格正确率 ≥50%，D 比 A 高 ≥20 个百分点，类别 5 正确拒答率 ≥80%，0 泄漏、≥99% 题目完成。本轮只是开发集 pilot：C Recall@8=19.2%，B 仅做 20 题抽样且严格正确 30%，因此不能称为正式目标通过或失败，也不能把 oracle B 当真实 Memory 成绩。

## 8. 结论与下一步

1. Context 注入链路可运行：100 次 A/B 调用和 50 次 C 调用均无运行错误，B 的 50 道题均完整注入对应 gold evidence。
2. 当前词法 Memory 不能满足长期事实召回要求，下一步应优先改进检索：保留 `dia_id`，加入时间、说话人和实体字段，降低模板词权重，再加入语义检索或 rerank。
3. Prompt 预算不是当前 C 组主瓶颈；仍需保留 section 级 token 记账和完整 Memory 条目选择。
4. B 的错误表明需要在答案生成前显式标注 evidence 的说话人、事件时间和消息时间，并为相对日期建立可测试的时间推理提示。
5. 完成以上修订后，再冻结代码跑其余 8 段 conversation 的分层留出集、每题 3 次重复和全量盲人工评分。自动 Memory（D）上线前不报告 D 成绩。

### 遇到的问题与处理

- 审核后 `source_ref` 被改为候选审核 ID，原始 `dia_id` 无法直接用于 evidence 召回统计。C 组在 `metadata["dia_id"]` 保存来源，测试锁定该契约。
- 类别 5 的 `answer` 为空，但 `adversarial_answer` 有诱导性文本；单看非拒答数量会误判。回查 evidence 及相邻说话人后，确认 B 的 3 条非拒答为人物归因错误。
- 报告编辑时补丁定位与已经写入的内容不一致；重新读取文件并按现状修正，未覆盖其他工作区改动。

## 9. 复现和产物

- [正式实验协议](../plans/2026-09-26-locomo-memory-evaluation-protocol.md)
- [A/B 逐题报告](../../data/eval_reports/locomo_spark_2x25.jsonl)
- [C 逐题报告](../../data/eval_reports/locomo_lexical_2x25.jsonl)
- [类别 5 补测](../../data/eval_reports/locomo_unanswerable_2x5.jsonl)
- [评测脚本](../../eval_locomo.py)

验证：`python -m pytest -q test_eval_locomo.py test_agent_memory_e2e.py` 为 4/4；`git diff --check` 通过（仅有既存 CRLF 提示）。
