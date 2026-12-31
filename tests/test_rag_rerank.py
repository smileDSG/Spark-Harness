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


def test_factor_gains_positive_across_valid_range():
    """锁定干净语料上的实测曲线形态：因子在合理区间内**有收益但不"稳"**。

    原名 test_factor_is_stable_across_weight_range，断言"w ∈ [0.15,0.4] 结果不敏感"
    —— 那是**被污染语料**上的假象（因子当时在补偿设计文档劫持排名的症状）。
    2026-10-13 排除 00_RAG设计文档 后重扫 dev（legacy，临时索引）：
        w:      0.0    0.15   0.25   0.4    0.5    0.6    0.8
        MRR:    0.6890 0.7039 0.7175 0.7247 0.7280 0.7280 0.7135
        R@5:    0.76   0.82   0.86   0.88   0.86   0.86   0.84
    三点极差 0.0208 > 旧阈值 0.01 —— "结构性修正"叙事不成立，这是可调参数。
    但留出集一次性确认（见 test_rag_holdout）显示收益不迁移，所以**不跟进调参**，
    本测试改为锁定"区间内每点都优于 w=0 且 MRR 落在实测带内"这一已验证事实。

    2026-10-13 P2（句子主切+overlap15%）重录：曲线整体下移 ~0.004
    （w=0.15/0.25/0.4 → 0.6992/0.7142/0.7213，w=0 base 0.6870），
    方向与冻结决定不变；实测带随切片改动一次一录，收紧到 [0.69,0.73]。
    """
    folder, store = _index()
    try:
        base = compute_metrics(_rows(store, abs_hit_weight=0.0), 5)["MRR"]
        curve = {w: compute_metrics(_rows(store, abs_hit_weight=w), 5)["MRR"]
                 for w in (0.15, 0.25, 0.4)}
    finally:
        store.close(); folder.cleanup()
    assert all(m > base for m in curve.values()), (base, curve)
    # dev 实测带 [0.69,0.73]（P2 切片基线）；漂出即语料/切片/公式变了，
    # 须重走"dev 扫描 + 一次性留出"流程
    assert all(0.69 <= m <= 0.73 for m in curve.values()), curve


def test_default_weight_constants_are_the_validated_ones():
    """生产默认值必须就是评测验证过的值，防止有人悄悄改了常量。"""
    assert ABS_HIT_WEIGHT == 0.25
    assert ABS_HIT_EXPONENT == 0.5
