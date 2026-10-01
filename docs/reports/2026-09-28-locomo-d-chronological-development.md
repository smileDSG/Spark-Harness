# LoCoMo D 组顺序记忆开发实验

日期：2026-09-28。运行前冻结的协议见 `docs/plans/2026-09-28-memory-evidence-and-d-evaluation.md`。官方数据 commit `3eb6f2c585f5e1699204e3c3bdf7adc5c28cb376`，SHA-256 `553CD5A15E25F2CECCC6ED185221EBA645080C93E5B91087560A91AA5961F365`。项目数据副本为 `data/eval_scenarios/locomo10.json`。

## 方法与边界

仅取已暴露的 `conv-26/30` 开发对话，各取前 25 道有答案且来源可定位的题和前 5 道类别 5 题。A 最近历史与 D 顺序记忆按题配对，共 120 次真实 Spark Agent 调用。D 仅从对话按 session 顺序选择第一人称原句，每 session 最多 3 句，保留说话人、时间与 `dia_id`。固定规则审核原句、归属、长度、问句和敏感词，批准后才可检索。形成与审核函数不读取 QA、gold、evidence 或 adversarial answer。每题 checkpoint 独立，Memory 仅写临时库；其他 owner 不可见。

这只是**评测专用 D-proxy**。LoCoMo 双人归档对话不能当成真实用户/助手对话，固定规则审核也不等于人工审核。生产 Memory Writer 目前处理明确用户偏好/“请记住”和核验过的文件动作，不能将本结果称为生产 D 或未见集成绩。此前其余 8 段对话也已经暴露。

## 配对结果

| 指标 | A 最近历史 | D-proxy |
| --- | ---: | ---: |
| 有答案题严格正确（单模型初评，复核所有非错标签） | 0/50 | 1/50 |
| 类别 5 正确拒答 | 10/10 | 10/10 |
| 平均模型 token | 530.0 | 1010.8 |
| 平均墙钟秒 | 0.83 | 0.87 |
| 最大 Context 估算 / 预算 | 1630/6000 | 2072/6000 |
| 运行错误、估算超预算 | 0、0 | 0、0 |

`conv-26` 有 419 条 turn，`conv-30` 有 369 条；每段各批准 57 条句级记忆。D 平均注入 396 个估算 Memory token，未触发 Memory 压缩。50 道有答案题共有 78 个标注来源 ID：27 个来源 turn 被提取选中，9 个被 Top 8 检索且全部进入最终 Context。8/50 题至少注入一条标注来源，7/50 注入全部标注来源。形成阶段漏 51 个来源 ID，检索阶段再漏 18 个，预算阶段漏 0 个。27/78 只是“turn 被选”的上界，不能证明所选原句含完整答案。

预设 Recall@8 目标 ≥50%，实际 9/78=11.5%；预设严格正确增益 ≥10 个百分点，实际只增加 2 个百分点；D 平均模型 token 增加 90.7%。7 道标注来源完整注入题均未严格答对。唯一答对的 `conv-30/Q18` 未命中该题标注的两个原始 turn，但其他注入句包含两人对舞蹈、时尚和事业的相关陈述；人工核对后保留答案正确，同时不计入标注来源 Recall。

## 评分复核和问题

原始单模型评分为 A 1/50、D 1/50，D 另有 2 条部分正确。逐题复核所有有答案题的非 `wrong` 标签后改判 3 条：`conv-26/Q5` 的 D 回答把 `last Saturday` 错写成发言日，且该题 gold 的周日说法与原文冲突；`conv-30/Q24` 的 A 回答是拒答，D 列的是商业计划与导师指导，都没有回答所问的推广活动。自动评分却称答案包含 fair、networking events，误把来源或 gold 当作回答。`conv-30/Q18` 另核对实际注入句后维持正确。

原始答题和评分文件未改写；改判理由另存 `data/eval_reports/locomo_d_grade_adjudications.json`，最终汇总为 `locomo_d_development_summary_reviewed.json`。其他自动 `wrong` 未经第二评分者逐条复评，结果只能作开发诊断，不是可靠基准分数。

工程回归还发现审核会以候选 ID 覆盖 `source_ref`，批准后丢失原始 `dia_id` 或文件动作引用。已改为保留原始来源，审核编号单列 metadata。临时 LoCoMo 副本在评分前被系统清理；重新取得官方 commit、核对 SHA-256 后将数据固定在项目评测目录。普通 HTTPS 客户端认证失败，Git clone 可用。

## 决策与复现

D-proxy 未过预设门槛，不进入生产。主要损失先在句子筛选与词法检索；当前 6000 token 窗口不是瓶颈。后续需在新的整段对话上冻结更细事实形成与检索方案，分别验收覆盖、召回、注入、答案和成本；真人审核、跨用户项目 ACL、独立评分仍是边界。

逐题原始数据：`data/eval_reports/locomo_d_development_2x30.jsonl`，预试：`locomo_d_pilot_2x3.jsonl`，版本与哈希快照：`locomo_d_development_run_config.json`。复现脚本：`eval_locomo_d.py`、`grade_locomo_d.py`；运行时校验官方数据 SHA-256，输出只新建不覆盖。模型文件哈希沿用上次已核验记录，本次未重新读取模型文件。
