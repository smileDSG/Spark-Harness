"""Wave 6「绝对命中因子」重排序的验收测试（已接入生产 rag/retriever.py）。

这个改动与 RRF 那次不同：**有真实且可复现的收益**，所以这里既锁住收益，
也锁住"没有牺牲召回"和"可以一键回滚"。

背景与根因见 rag/retriever.py 模块 docstring。核心结论：
    MRR      0.8723 → 0.8983
    hard MRR 0.7519 → 0.8241
    Recall@5 0.98 保持不变（逐题反证：0 题改坏、0 题改好）
    w ∈ [0.15, 0.4]、p ∈ [0.3, 1.0] 全域结果一致（结构性修正，非调参巧合）
"""

import tempfile
from pathlib import Path

import config
from eval_rag_retrieval import compute_metrics
from rag.ingest import sync
from rag.retriever import ABS_HIT_EXPONENT, ABS_HIT_WEIGHT, search
from rag.store import RagStore
from rag_eval_dataset import RAG_EVAL_SET

# Wave 5 纯比例打分的基线（作为对照）
WAVE5_MRR = 0.8723
WAVE5_HARD_MRR = 0.7519
WAVE5_RECALL = 0.98


def _index(root=None):
    root = Path(root or config.RAG_ROOT)
    folder = tempfile.TemporaryDirectory(prefix="rerank-")
    store = RagStore(Path(folder.name) / "e.db")
    sync(root, store)
    return folder, store


def _rows(store, **kwargs):
    out = []
    for item in RAG_EVAL_SET:
        hits = search(store, item["q"], top_k=8, **kwargs)
        out.append({
            "gold": set(item["gold"]),
            "retrieved": [h.document for h in hits],
            "no_rag": [],
            "difficulty": item["difficulty"],
        })
    return out


def test_absolute_hit_factor_improves_mrr():
    """核心验收：整体 MRR 必须优于 Wave 5 纯比例基线。"""
    folder, store = _index()
    try:
        new = compute_metrics(_rows(store), 5)
    finally:
        store.close(); folder.cleanup()
    assert new["MRR"] > WAVE5_MRR, f"MRR 未提升：{new['MRR']} vs {WAVE5_MRR}"


def test_absolute_hit_factor_improves_hard_queries():
    """收益应集中在原本最弱的 hard 档（这才是改它 targeting 的目标）。"""
    folder, store = _index()
    try:
        rows = [r for r in _rows(store) if r["difficulty"] == "hard"]
        hard = compute_metrics(rows, 5)
    finally:
        store.close(); folder.cleanup()
    assert hard["MRR"] > WAVE5_HARD_MRR, f"hard MRR 未提升：{hard['MRR']}"


def test_recall_is_not_sacrificed():
    """排序优化绝不能把召回弄丢 —— Recall@5 必须保持。"""
    folder, store = _index()
    try:
        new = compute_metrics(_rows(store), 5)
    finally:
        store.close(); folder.cleanup()
    assert new["Recall@5"] >= WAVE5_RECALL, f"Recall 退化了：{new['Recall@5']}"


def test_zero_weight_rolls_back_to_wave5_behavior():
    """abs_hit_weight=0 必须精确回到 Wave 5 的纯比例打分（可回滚性保证）。"""
    folder, store = _index()
    try:
        rows_now = _rows(store)
        rows_off = _rows(store, abs_hit_weight=0.0)
    finally:
        store.close(); folder.cleanup()
    assert [r["retrieved"] for r in rows_now] != [r["retrieved"] for r in rows_off], (
        "开启与关闭绝对命中因子应产生不同排序"
    )
    off = compute_metrics(rows_off, 5)
    assert abs(off["MRR"] - WAVE5_MRR) < 1e-3, f"关闭后未回到基线：{off['MRR']}"


def test_factor_is_stable_across_weight_range():
    """权重在合理区间内结果应稳定 —— 证明是结构性修正而非调参偶然。"""
    mrrs = []
    for weight in (0.15, 0.25, 0.4):
        folder, store = _index()
        try:
            mrrs.append(compute_metrics(_rows(store, abs_hit_weight=weight), 5)["MRR"])
        finally:
            store.close(); folder.cleanup()
    assert max(mrrs) - min(mrrs) < 1e-6, f"权重区间内结果不稳定：{mrrs}"


def test_default_weight_constants_are_the_validated_ones():
    """生产默认值必须就是评测验证过的值，防止有人悄悄改了常量。"""
    assert ABS_HIT_WEIGHT == 0.25
    assert ABS_HIT_EXPONENT == 0.5
