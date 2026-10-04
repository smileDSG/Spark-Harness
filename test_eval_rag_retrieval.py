"""RAG 检索评测器（eval_rag_retrieval.py）的确定性测试。

三条线：
  1. 评测集本身自检（≥50 条、字段完整、difficulty 合法）；
  2. 指标计算正确性（Recall@K / MRR / no-RAG 对照 / 多 gold）；
  3. 端到端：在真实 notes 上跑一轮，断言 RAG 明显优于 no-RAG 基线。
     这一条锁住 Wave 2 验收门槛"Recall@5/MRR 和 no-RAG 对照"不退化。
"""

from pathlib import Path

import config
from eval_rag_retrieval import compute_metrics, evaluate, keyword_scan, self_test
from rag_eval_dataset import RAG_EVAL_SET, validate_dataset


def test_dataset_meets_wave2_threshold():
    """Wave 2 门槛：至少 50 条人工校验 query。"""
    assert len(RAG_EVAL_SET) >= 50
    assert validate_dataset() == []


def test_dataset_covers_three_difficulties():
    levels = {item["difficulty"] for item in RAG_EVAL_SET}
    assert levels == {"easy", "medium", "hard"}


def test_every_query_has_gold_and_gold_points_to_real_note():
    """gold 不能是空，也不能指向不存在的文件（否则指标会虚高）。"""
    root = Path(config.RAG_ROOT)
    for item in RAG_EVAL_SET:
        assert item["gold"], f"gold 为空：{item['q']}"
        for name in item["gold"]:
            assert (root / name).is_file(), f"gold 指向不存在的文件：{name}"


def test_metric_self_test_passes():
    """内建指标自检必须全过（覆盖首位命中/超K/no-RAG/多gold）。"""
    assert self_test() == 0


def test_recall_and_mrr_math():
    per_query = [
        {"gold": {"a.md"}, "retrieved": ["a.md", "b.md"], "no_rag": []},
        {"gold": {"c.md"}, "retrieved": ["x.md", "y.md", "c.md"], "no_rag": []},
        {"gold": {"d.md"}, "retrieved": ["z.md"], "no_rag": []},
    ]
    m = compute_metrics(per_query, 5)
    # 第1条首位命中、第2条第3位命中(1/3)、第3条未命中
    assert m["Recall@5"] == round(2 / 3, 4)
    assert m["MRR"] == round((1.0 + 1 / 3 + 0.0) / 3, 4)
    assert m["no-RAG对照 Recall@5"] == 0.0


def test_keyword_scan_is_strict_literal_containment():
    """no-RAG 基线必须是严格整句包含，不能带滑窗近似（否则会偷走 RAG 的功劳）。"""
    root = Path(config.RAG_ROOT)
    # 一个真实存在的整句，必然命中
    hit = keyword_scan(root, "端侧模型的核心价值是隐私和离线可用", top_k=5)
    assert "今日结论.md" in hit
    # 一个改写问句，整句不会出现在任何笔记里 → 不该有任何命中
    miss = keyword_scan(root, "怎么把业务接口封装成 Agent 能调用的工具", top_k=5)
    assert miss == []


def test_end_to_end_rag_beats_no_rag_baseline():
    """端到端：真实 notes 上，RAG Recall@5 要显著高于 no-RAG 字面基线。"""
    result = evaluate(k=5)
    summary = result["summary"]
    assert summary["query数"] == len(RAG_EVAL_SET)
    # RAG 本身要够好（这锁住检索不退化）
    assert summary["Recall@5"] >= 0.9, summary
    assert summary["MRR"] >= 0.7, summary
    # no-RAG 基线在改写问句上应当几乎无能为力
    assert summary["no-RAG对照 Recall@5"] <= 0.1, summary
    # 增益必须为正且显著
    assert summary["RAG增益(绝对)"] >= 0.8, summary
