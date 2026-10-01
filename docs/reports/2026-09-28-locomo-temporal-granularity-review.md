# LoCoMo 开发集时间粒度答案审计

**日期：** 2026-09-28  
**性质：** Phase 39 答案已被查看后的单 Agent 来源一致性标注；不是独立人工评分，也不是新实验。

## 对象与规则

接续 [Phase 40 来源审计](2026-09-28-locomo-temporal-source-audit.md)，覆盖 28 道时间题中未进入具体日期子集的 20 道题，旧 B 与静态提示候选各 20 条答案。依据 [固定口径](../plans/2026-09-28-locomo-temporal-granularity-rubric.md) 逐条记录答案声称的时间、原文引句、来源一致性类别与理由。脚本验证题键、两组齐全、引句在原答案中及拒答分类；来源审计文件以 SHA-256 锁定。分类的语义仍由同一 Agent 判断。

六类状态分别为：来源支持的时间结论、合理拒答、只重复未锚定的相对词、超出来源粒度的精确化、与来源矛盾、有证据却拒答。结果不合并成“20 题准确率”，因为其中多题的 gold 比来源更精确，或文本只给当前状态/事件上界。

## 结果

| 来源一致性状态 | 旧 B /20 | 提示候选 /20 |
|---|---:|---:|
| `grounded` | 3 | 9 |
| `justified_abstention` | 2 | 2 |
| `relative_only` | 1 | 1 |
| `overprecise` | 5 | 5 |
| `contradicted` | 8 | 2 |
| `missed_evidence` | 1 | 1 |

6 道旧组 `contradicted` 在候选中不再矛盾：`conv-26/Q12/Q17/Q21`、`conv-30/Q6/Q11/Q12`。其中 `Q21`、`Q12` 仍有粒度过精确问题。另有 `conv-30/Q10/Q20` 从精确化为有来源支持的“在某日提及已发生”；这只说明答案正确使用发言时间作为上界，不证明事件恰好发生在那一天。

两组共同未解决的错误包括 `conv-26/Q8/Q9` 仍把“上周”当 6 月 9 日、`conv-30/Q7/Q13/Q14` 仍把发言日当确切开始日，以及 `conv-30/Q15` 对已有“下个月”计划时间的拒答。`conv-26/Q1` 的文本/图片说明不支持作画日期，`conv-30/Q21` 的 `currently reading` 不支持开始日期，因此两组拒答都可解释为合理。

## 关键边界

- `grounded` 是**时间主张相对给定来源成立**，并非整题准确率。人物、事件种类和其他措辞仍可能错误。例如 `conv-30/Q20` 的来源说 fashion internship，答案写 design internship；本审计只评时间上界。
- `conv-30/Q12` 的候选同时提到 `last week` 和“3 月 16 日左右开始”，本轮判为过精确；这类模糊措辞需独立复核。
- 先前 7 道来源/gold 一致的精确日期题为旧 B 1/7、候选 3/7。本轮 20 题的状态计数口径不同，不能相加得出 28 题新准确率，也不能重判 Phase 39 的 +5 门槛。
- 已暴露的 8 段留出集未重新运行。若将这套规则用于候选选择或正式性能主张，须先冻结规则并取得新的对话级隔离样本；独立复评仍缺席。

## 问题与处理

1. 原标注可能引用不存在的答案文字。每条标签保存逐字引句，生成器严格核对；拒答还必须与原答案完全一致。
2. 上轮来源审计若被修改，本轮标签可能错配。脚本锁定其 SHA-256；不覆盖已存在输出。
3. `just`、`is open`、`currently` 只说明上界/状态。规则将“某日提到”和“某日发生”分开；对前者按来源支持，对后者按过精确或矛盾处理。

## 文件与复现

```powershell
python -X utf8 grade_locomo_temporal_granularity.py --audit data/eval_reports/locomo_temporal_source_audit.jsonl --annotations data/eval_reports/locomo_temporal_granularity_annotations.json --output data/eval_reports/locomo_temporal_granularity_review.jsonl --summary data/eval_reports/locomo_temporal_granularity_summary.json
```

上轮审计 SHA-256：`4E75A7BA571C24DFBD6965CA887F3E7EDCDF0A2AE745C92339A0C0C7B943F6B1`。本轮标注：`5B58B1813C83E6C307EFE3B126E0945751C50E185696073552E7D05E5C87E765`；逐题输出：`084373ACA750AF3E01227BB4160F48C4470124BBF4E5E5CE0BEF9EF3DE1A3B1F`；汇总：`4BBF916B046E085F2F2A2A241570256E7394C216FD7BDD9616102DED5DC00C1C`。

下一步应设计新的整段对话隔离集，并在运行前冻结本口径及逐请求预算审计。当前候选仍不进入生产。
