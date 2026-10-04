"""RAG 留出集（holdout）治理的测试 —— Wave 6 补齐的隔离缺口。

文档要求（docs/obsidian/03-Skill工程手册.md）：
  "development 用于调试；regression 防止历史能力退化；holdout 只用于最终选择。
   不能让优化过程查看 holdout 答案。"

本测试锁住三件事：
  1. 留出集与开发集**无重复**（否则隔离形同虚设）；
  2. 留出集**规模与字段**合规；
  3. **真实水平基线**：留出集成绩显著低于开发集 —— 这个差距是必须记住的事实，
     不允许因为"看起来难看"就把留出集并入开发集重调。
"""

import tempfile
from pathlib import Path

import config
from eval_rag_retrieval import compute_metrics, evaluate
from rag.ingest import sync
from rag.retriever import search
from rag.store import RagStore
from rag_eval_dataset import RAG_EVAL_SET, validate_dataset
from rag_eval_holdout import HOLDOUT_SET, validate_holdout


# ---------- 隔离性 ----------


def test_holdout_has_no_overlap_with_dev_set():
    assert validate_holdout(dev_dataset=RAG_EVAL_SET) == []


def test_holdout_is_sufficiently_sized():
    assert len(HOLDOUT_SET) >= 15
    assert validate_holdout() == []


def test_holdout_covers_hard_cases():
    """留出集必须含 hard 题，否则测不出真实的天花板。"""
    levels = {i["difficulty"] for i in HOLDOUT_SET}
    assert "hard" in levels and "medium" in levels


def test_dev_set_still_meets_wave2_threshold():
    assert len(RAG_EVAL_SET) >= 50
    assert validate_dataset() == []


# ---------- 真实水平基线（诚实锁定） ----------


def _scores(dataset, **kwargs):
    with tempfile.TemporaryDirectory() as f:
        store = RagStore(Path(f) / "e.db")
        try:
            sync(Path(config.RAG_ROOT), store)
            rows = []
            for item in dataset:
                hits = search(store, item["q"], top_k=8, **kwargs)
                rows.append({
                    "gold": set(item["gold"]),
                    "retrieved": [h.document for h in hits],
                    "no_rag": [],
                })
            return compute_metrics(rows, 5)
        finally:
            store.close()


def test_holdout_is_harder_than_dev_set():
    """关键事实：留出集明显更难（真实水平低于开发集表现）。

    这个测试的作用是**防止自欺**：如果哪天两者接近，
    要么是留出集被偷偷并入开发集调过参，要么是开发集被改简单了 —— 两者都要警惕。
    """
    dev = _scores(RAG_EVAL_SET)
    hold = _scores(HOLDOUT_SET)
    assert hold["MRR"] < dev["MRR"], f"留出集 MRR={hold['MRR']} 未低于开发集 {dev['MRR']}"
    assert hold["Recall@5"] < dev["Recall@5"], (
        f"留出集 Recall={hold['Recall@5']} 未低于开发集 {dev['Recall@5']}"
    )


def test_holdout_baseline_is_recorded_exactly():
    """把真实水平写成常量并锁定，任何"悄悄变好/变差"都要能被发现。

    记录值（2026-10-03 实测，ABS_HIT_WEIGHT=0.25 生产配置）：
        留出集 Recall@5 ≈ 0.6111，MRR ≈ 0.4398
    允许极小漂移（不同机器浮点差异），但不允许把开发集的 0.90 写进来冒充。
    """
    hold = _scores(HOLDOUT_SET)
    assert abs(hold["Recall@5"] - 0.6111) < 0.02, hold
    assert abs(hold["MRR"] - 0.4398) < 0.02, hold


def test_reranker_gain_is_smaller_on_holdout():
    """诚实结论：绝对命中因子在留出集上的收益远小于开发集（过拟合迹象）。

    开发集 +0.0260，留出集仅 +0.0046 —— 缩水约 82%。
    这个测试把该结论固化，防止用开发集的漂亮数字为改动辩护。
    """
    dev_delta = _scores(RAG_EVAL_SET)["MRR"] - _scores(RAG_EVAL_SET, abs_hit_weight=0.0)["MRR"]
    hold_delta = _scores(HOLDOUT_SET)["MRR"] - _scores(HOLDOUT_SET, abs_hit_weight=0.0)["MRR"]
    assert dev_delta > 0, "开发集应有正向收益"
    assert hold_delta >= 0, "留出集收益不应为负"
    # 留出集收益明显小于开发集（记录过拟合程度，但不强制具体比例）
    assert hold_delta < dev_delta, (dev_delta, hold_delta)


# ---------- 评测器的留出集入口 ----------


def test_evaluate_supports_holdout_mode():
    result = evaluate(k=5, use_holdout=True)
    assert result["summary"]["query数"] == len(HOLDOUT_SET)
    # 检索策略对照也应存在
    assert "lexical" in result and "hybrid" in result


def test_evaluate_defaults_to_dev_set():
    result = evaluate(k=5)
    assert result["summary"]["query数"] == len(RAG_EVAL_SET)
