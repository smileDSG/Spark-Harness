# LoCoMo 开发集时间题来源审计

**日期：** 2026-09-28  
**性质：** Phase 39 之后的后验诊断；单 Agent 来源核查，不是独立人工评分或新留出集结果。

## 范围与方法

固定 LoCoMo 官方 `locomo10.json` SHA-256 为 `553CD5A15E25F2CECCC6ED185221EBA645080C93E5B91087560A91AA5961F365`。从 Phase 39 的旧 B 与静态提示候选中，按预先确定的问句正则取 28 道时间题。每题记录来源 turn ID、发言时间、目标相对词、来源可支持的事件时间及粒度、gold 支持状态、两组原答案和自动初评。

对 `yesterday` 和本数据中的 `last Saturday`，脚本以来源 session 日期计算事件日，并验证标注事件日、gold 日期、两组答案的原文引句。其余相对周、月份、持续时间及 `just/currently` 等表达只保留来源支持的粒度或上界；不自动猜测具体日期，也不把这部分计入日期子集分数。28 条结构化逐题结果与标注分别保存在 `locomo_temporal_source_audit.jsonl` 和 `locomo_temporal_source_annotations.json`。

## 来源检查

| 来源支持类型 | 题数 | 含义 |
|---|---:|---|
| 可推导到具体日 | 8 | 7 道 `yesterday`，1 道 `last Saturday` |
| 周或月份 | 9 | 如 `last week`、`next month`；不虚构某一天 |
| 持续时间 | 3 | 如 4 年、10 年、几年前 |
| 仅有上界或当前状态 | 7 | 如 `just launched`、`currently reading` |
| 文本不足 | 1 | 图片题的文本/图片说明不支持作画日期 |

按本次单 Agent 标注，19 道 gold 与来源支持粒度相符，3 道 gold 过于精确，5 道的时间主张无法从给定文本推出，1 道与来源冲突。这是逐题来源诊断，不是对整个 LoCoMo 数据集的质量估计。冲突例为 `conv-26/Q5`：5 月 25 日来源说 `last Saturday`，事件日是 5 月 20 日；gold 却写“5 月 25 日前的周日”（5 月 21 日）。该题不进入 gold 一致的日期子集。

## 可精确日期子集

排除上述 gold 冲突后，有 7 道来源和 gold 均支持具体日期。人工在原答案中圈定“事件日期”引句，再由脚本与来源计算结果比较：旧 B 为 **1/7**，静态提示候选为 **3/7**。两组每题配对，增益来自 `conv-30/Q16` 与 `Q19`；`conv-30/Q0` 两组都正确说事件发生在 1 月 19 日。其他 4 题两组都未给出正确事件日。

这个指标只评事件日期，不评完整回答。`conv-30/Q0` 旧答案虽然说对事件日期，却把发言钟点写错；日期子集计正确，不等于整题严格正确。原自动评分把 `Q0` 两组、`Q16/Q19` 候选都判错，说明同模型评分器会误把发言日当事件日。Phase 39 的 28 题自动初评仍是原报告的 10/28 → 12/28；本轮 1/7 → 3/7 不能与其混成一个准确率。

## 问题、处理与限制

1. 首次运行时 `Yesterday` 的句首大写触发未支持表达错误；改为计算时大小写归一，保留来源原文，并加回归测试。首次运行未产生输出。
2. 标注容易因数据版本漂移失效；脚本校验固定数据 SHA-256、28 题唯一键、来源 ID、来源相对词及答案引句。gold 一致的精确日期题还核对 gold 原文日期。
3. 时间问句不一定有精确时间答案。`just`、`currently` 只说明截至发言时已发生或正在发生；图片和文本不足不能靠 prompt 补全。其余 20 题尚无完整答案时间标注与独立复评。
4. 两组答案和来源均已看过，标注者与实验分析者相同；子集结果只能定位日期推理和评分器缺陷，不作为 Phase 39 接受门槛的重新裁决。已暴露的 8 段留出集继续只用于诊断。

## 复现与文件

```powershell
python -X utf8 audit_locomo_temporal.py --dataset "$env:TEMP\locomo-inspect\data\locomo10.json" --annotations data/eval_reports/locomo_temporal_source_annotations.json --candidate data/eval_reports/locomo_temporal_prompt_development_raw.jsonl --grades data/eval_reports/locomo_temporal_prompt_development_grades_final.jsonl --output data/eval_reports/locomo_temporal_source_audit.jsonl --summary data/eval_reports/locomo_temporal_source_audit_summary.json
```

输出文件必须尚不存在，以免覆盖原审计。标注文件 SHA-256：`8258BF46CB513473CB771977F106EFDD2AFEF054721E70C07FCD1F071DE111A9`；逐题输出：`4E75A7BA571C24DFBD6965CA887F3E7EDCDF0A2AE745C92339A0C0C7B943F6B1`；汇总：`10133BBD8DB5DBED9E03810CB9F68AD90FA3F5591899F290BFDAB2FCB03CE1D6`。

下一步应先定义周/月/持续时间答案的非矛盾评分规则，并在开发集补完 20 题的答案时间标注。之后需新的对话级隔离样本验证任何提示或解析器的泛化。
