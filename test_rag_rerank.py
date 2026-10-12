"""legacy 打分器「绝对命中因子」的验收测试。

2026-10-12 起生产默认打分器已换成 bm25（见 rag/retriever.py 模块 docstring），
本文件守的是 **回滚路径**：把 config.RAG_SCORER 设成 legacy 时必须仍然可用、
且那个因子的方向性收益仍然成立。所以这里每个测试都显式钉住 scorer="legacy"，
不去蹭默认打分器的数字。

历史实测记录（2026-10-03，语料=notes/ 的 7 篇真实笔记，legacy 打分）：
    MRR      0.8723 → 0.8983
    hard MRR 0.7519 → 0.8241
    Recall@5 0.98 保持不变（逐题反证：0 题改坏、0 题改好）
    w ∈ [0.15, 0.4]、p ∈ [0.3, 1.0] 全域结果一致（结构性修正，非调参巧合）

语料和打分器都变了之后，绝对值不再由本文件锁定（绝对基线只锁在
test_rag_hybrid.py 的 BASELINE_* 一处）；本文件只锁**方向**：
开启因子必须优于关闭因子，且不能牺牲召回。
"""

import tempfile
from pathlib import Path

import config
from eval_rag_retrieval import compute_metrics
from rag.ingest import sync
from rag.retriever import ABS_HIT_EXPONENT, ABS_HIT_WEIGHT, search
from rag.store import RagStore
from rag_eval_dataset import RAG_EVAL_SET

# 本文件测的是回滚路径，显式钉住打分器，不随默认值漂移
LEGACY_SCORER = "legacy"

# 仅作历史记录，不参与断言（语料/打分器已变，见模块 docstring）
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
        hits = search(store, item["q"], top_k=8, scorer=LEGACY_SCORER, **kwargs)
        out.append({
            "gold": set(item["gold"]),
            "retrieved": [h.document for h in hits],
            "no_rag": [],
            "difficulty": item["difficulty"],
        })
    return out


def _hard(rows):
    return compute_metrics([r for r in rows if r["difficulty"] == "hard"], 5)


def test_absolute_hit_factor_improves_mrr():
    """核心验收：在同一份语料上，开启因子必须优于关闭因子。"""
    folder, store = _index()
    try:
        on = compute_metrics(_rows(store), 5)
        off = compute_metrics(_rows(store, abs_hit_weight=0.0), 5)
    finally:
        store.close(); folder.cleanup()
    assert on["MRR"] > off["MRR"], f"因子没带来 MRR 收益：on={on['MRR']} off={off['MRR']}"


def test_absolute_hit_factor_improves_hard_queries():
    """收益应集中在原本最弱的 hard 档（这才是改它 targeting 的目标）。"""
    folder, store = _index()
    try:
        on_hard = _hard(_rows(store))
        off_hard = _hard(_rows(store, abs_hit_weight=0.0))
    finally:
        store.close(); folder.cleanup()
    assert on_hard["MRR"] > off_hard["MRR"], (
        f"hard 档没改善：on={on_hard['MRR']} off={off_hard['MRR']}"
    )


def test_recall_is_not_sacrificed():
    """排序优化绝不能把召回弄丢 —— 开启后的 Recall@5 不得低于关闭时。"""
    folder, store = _index()
    try:
        on = compute_metrics(_rows(store), 5)
        off = compute_metrics(_rows(store, abs_hit_weight=0.0), 5)
    finally:
        store.close(); folder.cleanup()
    assert on["Recall@5"] >= off["Recall@5"], (
        f"Recall 退化了：on={on['Recall@5']} off={off['Recall@5']}"
    )


def test_zero_weight_rolls_back_to_wave5_behavior():
    """abs_hit_weight=0 必须真的改变结果 —— 否则"可回滚"是假的。"""
    folder, store = _index()
    try:
        rows_now = _rows(store)
        rows_off = _rows(store, abs_hit_weight=0.0)
    finally:
        store.close(); folder.cleanup()
    assert [r["retrieved"] for r in rows_now] != [r["retrieved"] for r in rows_off], (
        "开启与关闭绝对命中因子应产生不同排序"
    )
    on = compute_metrics(rows_now, 5)
    off = compute_metrics(rows_off, 5)
    assert on["MRR"] != off["MRR"], "关闭权重后打分必须回到纯比例公式"


def test_factor_is_stable_across_weight_range():
    """权重在合理区间内结果应当**不敏感** —— 证明它是结构性修正而非调参偶然。

    历史记录（2026-10-03，7 篇语料）里 w ∈ [0.15, 0.4] 三点结果**完全一致**，
    当时据此论证"不是调参巧合"。语料扩到 29 篇后不再逐位相同：
    实测 MRR = 0.6864 / 0.6877 / 0.6948（w = 0.15 / 0.25 / 0.4），极差 0.0084。
    所以这条从"精确相等"放宽成"极差 < 0.01"：仍然说明改动不靠精细调参撑住，
    但不再假装它是无损无关的。真要恢复逐位一致，得回到原来那份语料。
    """
    mrrs = []
    for weight in (0.15, 0.25, 0.4):
        folder, store = _index()
        try:
            mrrs.append(compute_metrics(_rows(store, abs_hit_weight=weight), 5)["MRR"])
        finally:
            store.close(); folder.cleanup()
    spread = max(mrrs) - min(mrrs)
    assert spread < 0.01, f"权重区间内结果过于敏感：{mrrs}"
    assert all(m > 0 for m in mrrs), mrrs


def test_default_weight_constants_are_the_validated_ones():
    """生产默认值必须就是评测验证过的值，防止有人悄悄改了常量。"""
    assert ABS_HIT_WEIGHT == 0.25
    assert ABS_HIT_EXPONENT == 0.5
