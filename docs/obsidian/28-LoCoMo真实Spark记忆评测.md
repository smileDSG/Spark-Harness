---
title: LoCoMo 真实 Spark 记忆评测
date: 2026-09-26
tags:
  - memory
  - eval
  - context-engineering
  - interview
---

# LoCoMo 真实 Spark 记忆评测

本页记录探索性 pilot 的实际过程和结果。正式实验的数据切分、对照组、指标公式、预期门槛与执行顺序见 [LoCoMo 与多轮记忆正式实验协议](../plans/2026-09-26-locomo-memory-evaluation-protocol.md)。pilot 未预先固定评分与抽样，因此不作为正式验收分数。

2026-09-27 已补跑 C 组和类别 5。完整结果与错误漏斗见 [LoCoMo 开发集 Memory 评测报告](../reports/2026-09-27-locomo-development-evaluation.md)。

E0 全量暂定评分与 E1 候选检索结果分别见 [逐题评分补充报告](../reports/2026-09-27-locomo-development-grading.md)和[检索候选实验报告](../reports/2026-09-27-locomo-retrieval-candidate.md)。

## 目标与数据

用真实 Spark 模型比较当前最近历史与“正确证据已进入 Memory”两种条件，分开观察 Context 注入和模型回答。LoCoMo 官方仓库：<https://github.com/snap-research/locomo>；数据文件为 `data/locomo10.json`，许可为 CC BY-NC 4.0。发布集含 10 段对话、272 个 session、5882 个 turn、1986 条 QA。

本轮使用 `conv-26` 和 `conv-30`，各取前 25 道有答案且证据可定位的题。两段只用于评测链路调试；调整提示或算法后，应使用未调试的其余对话测试。

## 实验条件

| 条件 | 输入 | 可解释的结论 |
|---|---|---|
| baseline | 最后 `HISTORY_REPLAY_ROUNDS * 2` 条原始对话，带说话人和 session 时间 | 现有最近历史可回答多少长期事实 |
| oracle_evidence | 相同最近历史，另将该题标注的证据片段写入临时 Memory 并完成审核 | 正确证据已进入 Context 时 Spark 能否回答 |

oracle 的 Memory key 包含该题问题，保证词法检索命中；因此它**不是**当前 Memory 检索的 Recall 成绩。证据 content 只来自标注的对话 turn 和 session 时间戳，不包含标准答案。每题独立临时 SQLite 库，`REFLEXION_ON=False`、模型温度为 0，不使用真实用户库。

## 复现

先取得官方数据，再在项目根目录运行：

```powershell
git clone --depth 1 https://github.com/snap-research/locomo.git "$env:TEMP\locomo"
python -X utf8 eval_locomo.py --dataset "$env:TEMP\locomo\data\locomo10.json" --samples 2 --per-sample 25
python -m pytest -q test_eval_locomo.py test_agent_memory_e2e.py
```

脚本默认将逐题报告写到 `data/eval_reports/locomo_<时间>.jsonl`。每行保留问题、标准答案、原始回答、evidence ID、注入 ID、Memory token、模型 token、时长、停止原因及 Context 压缩动作。`surface_score` 只是英文词面 EM/F1，不是语义正确率；`manual_grade` 留空供复核。

## 本轮结果

- 共 50 题、100 次真实 Agent Loop + Spark 调用，执行错误 0。
- oracle 题 50/50 完整注入其标注证据，平均 Memory 估算 155.4 token。
- 平均模型 token：baseline 530.0，oracle 740.1；平均耗时分别为 0.31 秒、0.71 秒。
- baseline 49/50 回答“不知道”；oracle 10/50 回答“不知道”。这不是正确率。
- 词面 F1 因中文回答与英文标准答案不匹配而失真；尚未给 50 题做完整人工语义判分。

人工抽查两段对话各前 10 题，共 20 题。口径：回答包含全部关键事实且没有矛盾为“正确”；命中部分事实但缺关键限定或只给相对时间为“部分正确”；答非所问、日期矛盾或拒答为“错误”。baseline 为 0 正确；oracle 为 **6 正确、5 部分正确、9 错误**。这是一轮输出的抽查，不代表 50 题或全量数据的准确率。

| 样本 | 正确题号 | 部分正确题号 | 错误题号 |
|---|---|---|---|
| `conv-26` | 3 | 2、6、7 | 0、1、4、5、8、9 |
| `conv-30` | 0、1、2、5、7 | 3、4 | 6、8、9 |

代表性错例：`conv-26 Q0` 的证据为 `yesterday`，日期要用 session 时间推算；补入时间戳后模型仍答“不知道”。`conv-26 Q8/Q9` 把“上周”误答成消息日期。`conv-30 Q11` 把“几年前纹身”误答成提到纹身的会话日期。代表性成功例：`conv-26 Q3` 正确识别领养机构；`conv-30 Q2` 正确识别两人通过跳舞减压。

## 遇到的问题与解决

| 问题 | 根因 | 处理 |
|---|---|---|
| `PromptContextPack` 的 `actions` 字段不存在 | 评测脚本猜测字段名 | 查契约后改读 `compression_actions` |
| 日期题只回答“昨天” | 证据 turn 缺 session 时间 | 对历史和 Memory 同时补 session 时间戳；仍失败的题归为时间推理问题 |
| 英文词面 F1 全为 0 | Spark 的系统提示要求中文输出 | 不汇总 F1 为正确率，保留原答案和人工判分槽位 |
| 文档补丁未匹配原句 | 原记录用词与补丁不同 | 重读当前文件，按实际内容追加，失败补丁未产生改动 |

## 下一轮

1. 已人工抽查 20 题；下一步对已运行的 50 题全部补语义评分和错误原因。
2. 已完成无 QA 建库的词法 C 组诊断，Recall@8 为 19.2%；下一步改进检索并在留出集重新验证。
3. 按时间顺序跨 session 重放对话，测试自动记忆提取、审核和更新；当前实现尚无自动提取能力，因此这一项暂不能记为已完成。
4. 用自建中文场景集补测 owner 隔离、session 覆盖、删除、预算裁剪和中断恢复。

## 面试表达

> 我把长对话评测拆成最近历史基线、证据到达上限和真实记忆召回三层。先用 LoCoMo 的 evidence 验证 Context 注入，再看 Spark 在有证据时能否回答。实验发现“注入成功”不等于“答对”：相对日期需要保留 session 时间，模型仍可能把事件时间误当消息时间。由于系统输出中文，英文词面 F1 也不能直接当准确率。真实召回与自动记忆形成要在独立阶段测，避免 oracle 证据污染成绩。

## 2026-09-27 C 组与类别 5 补测

- C 组从对话逐 turn 建库，不读取 QA；50 题、0 运行错误，78 条 gold evidence 命中 15 条，Recall@8 为 19.2%。50 题中 14 题至少命中一条，12 题全部命中；400 条检索结果全部注入，0 次预算丢弃。结论是检索排序优先于增加 Context 预算。
- 前 20 个配对题人工复核：C 仅 `conv-30 Q7` 正确；A 0/20，B 6 正确、5 部分正确、9 错误。其余 30 题尚未完整人工评分。
- 类别 5 每段抽 5 题：A/C 各 10/10 拒答，B 有 3/10 非拒答。原始台词属于 Caroline、Caroline、Jon，问题却询问 Melanie、Melanie、Gina；模型发生人物归因错误，不能把非拒答计为正确。
- `memory_store.review()` 把 `source_ref` 改为候选审核 ID，初次 C 组追踪失去原始 `dia_id`。解决是同时把 `dia_id` 保存在 `metadata`，按现有生产审核契约检索和核对；测试覆盖该来源追踪。
- A/B 与 C 在不同日期运行，模型 token 可比较，但耗时受当时负载影响，只作本机参考。LoCoMo 双人对话适配没有真正重放用户/助手多轮会话。

面试表达：我先用 oracle 组隔离“证据到达后能否答对”，再用 QA 无泄漏的词法组定位召回瓶颈。C 组证据召回 19.2%，而 400 条检索结果均已注入，说明本轮主要问题在检索排序；oracle 中的相对日期和类别 5 人物归因错误则属于有证据仍答错。两类问题需要分别改检索和推理，不能靠加大窗口一概解决。

## 相关笔记

- [[27-Memory审核与Context注入实践]]
- [[26-长期Memory数据模型与检索实践]]
- [[18-问题台账与故障复盘]]
