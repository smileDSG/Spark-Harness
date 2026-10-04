"""混合检索 / RRF 的实验记录与结论锁定（Wave 6）。

这个文件的价值不在"测通过"，而在**把一个失败的实验钉死**：
Wave 6 文档说"按评测需要依次考虑本地 Embedding、混合检索/RRF、Reranker…",
于是很容易凭"RRF 是公认好方法"就把它接进生产。本文件用真实数据证明：
在当前评测集上，混合检索**没有实质收益**，因此不接生产。

实验数据（50 条人工校验 query，Recall@5 / MRR）
--------------------------------------------------
    v1 lexical   Recall@5=0.98   MRR=0.8983     ← 生产基线（Wave 6 绝对命中因子修正后）
    短语路        Recall@5=0.98   MRR=0.8490     ← 弱路
    RRF 混合      Recall@5=0.98   MRR=0.8783     ← 仍略低于基线

分难度 MRR 对比（差距全部来自 hard 档）
    easy    lexical 0.9062  vs  hybrid 0.9062   （完全打平）
    medium  lexical 0.9514  vs  hybrid 0.9514   （完全打平）
    hard    lexical 0.8241  vs  hybrid ~0.82    （混合未带来改善）

降权扫描（phrase 路权重 w）
    最好情况仅与基线持平或略低 —— 噪声级别，不构成上线理由。

根因（已逐题验证）
------------------
Recall@5 上 hybrid 与 lexical **完全打平（0 题丢失 / 0 题救回）**，
说明 RRF 根本没改变召回集合，只在同一集合内重排。短语路是弱路：
跨文档概括类（hard）查询里，正确答案往往**没有最长连续子串**，
而噪声文档会因为偶然包含查询里的常见词（"模型""工具"）被短语路排到前面。

实例（3 道 hard 题，lexical 首位对、短语路首位错）：
    "端侧小模型项目的整体目标与评审关注点"  短语路首位 → 笔记目录.md（错）
    "如何提高模型选对工具的概率"            短语路首位 → 计划备份.md（错）
    "模型调用失败时应该让程序退出吗"          短语路首位 → 计划.md（错）

结论与后续
----------
1. **不接生产**：rag/retriever.py 保持唯一生产检索器，hybrid 不改默认路径。
2. 保留 rag/fusion.py 与 rag/phrase.py 作为**已验证的实验资产**（有测试覆盖），
   未来出现"需要接入语义路"的场景（如本地 Embedding 上线）时，
   RRF 正是融合向量路与词面路的正确工具，届时再启用。
3. 下一步真正该攻的是 hard 档排序（MRR 0.75），方向是 **Reranker** 或
   **本地 Embedding**（能捕捉"语义相关但无共同词"），而不是再加弱词面路。
"""

from __future__ import annotations

import tempfile
from pathlib import Path

import config
from eval_rag_retrieval import compute_metrics
from rag.fusion import hybrid_search
from rag.ingest import sync
from rag.phrase import search_phrase
from rag.retriever import search as rag_search
from rag.store import RagStore
from rag_eval_dataset import RAG_EVAL_SET

# 本实验锁定的结论（改动检索实现时应作为回归门槛）
# 注意：lexical 基线已在 Wave 6「绝对命中因子」修正后从 0.8723 提升到 0.8983，
# 详见 rag/retriever.py 模块 docstring 与 test_rag_rerank.py。
BASELINE_LEXICAL_MRR = 0.8983
BASELINE_RECALL_AT_5 = 0.98


def _score(store, retrievers, weights=None) -> dict:
    rows = []
    for item in RAG_EVAL_SET:
        hits = hybrid_search(
            store, item["q"], retrievers=retrievers,
            weights=weights, top_k=8,
        )
        rows.append({
            "gold": set(item["gold"]),
            "retrieved": [h.document for h in hits],
            "no_rag": [],
        })
    return compute_metrics(rows, 5)


def measure_all(root: Path | None = None) -> dict:
    """跑三路对照，返回各自指标。"""
    root = Path(root or config.RAG_ROOT)
    with tempfile.TemporaryDirectory(prefix="hybrid-exp-") as folder:
        store = RagStore(Path(folder) / "e.db")
        try:
            sync(root, store)
            lex_rows, phr_rows, hyb_rows = [], [], []
            for item in RAG_EVAL_SET:
                q, gold = item["q"], set(item["gold"])
                lex_rows.append({
                    "gold": gold,
                    "retrieved": [h.document for h in rag_search(store, q, top_k=8)],
                    "no_rag": [],
                })
                phr_rows.append({
                    "gold": gold,
                    "retrieved": [h.document for h in phrase_result(store, q)],
                    "no_rag": [],
                })
                hyb_rows.append({
                    "gold": gold,
                    "retrieved": [
                        h.document for h in hybrid_search(
                            store, q, retrievers=[rag_search, search_phrase], top_k=8,
                        )
                    ],
                    "no_rag": [],
                })
            return {
                "lexical": compute_metrics(lex_rows, 5),
                "phrase": compute_metrics(phr_rows, 5),
                "hybrid": compute_metrics(hyb_rows, 5),
            }
        finally:
            store.close()


def phrase_result(store, query: str) -> list:
    return search_phrase(store, query, top_k=8)


def test_hybrid_does_not_regress_recall():
    """融合不得把已有召回弄丢（Recall 是硬门槛）。"""
    m = measure_all()
    assert m["hybrid"]["Recall@5"] >= m["lexical"]["Recall@5"] - 1e-9, m


def test_hybrid_mrr_is_not_better_than_baseline():
    """负面结论守卫：融合**不应**优于生产基线。

    这条测试锁定的是"我们已经验证过它没用"这个事实，而不是给融合设一个
    允许小退化的宽限 —— 因为一旦融合真的变好，MRR 会超过基线，
    届时应当重新评估是否接入生产（那时这条测试会失败并提醒我们）。
    实测：hybrid 比 lexical 低 0.0200（lexical 修正后差距扩大）。
    """
    m = measure_all()
    assert m["hybrid"]["MRR"] <= m["lexical"]["MRR"] + 1e-9, (
        f"融合反超了基线（{m['hybrid']['MRR']} > {m['lexical']['MRR']}），"
        "应重新评估是否接入生产"
    )


def test_lexical_remains_the_production_baseline():
    """生产基线不能漂移：lexical 仍是 Recall/MRR 的锚点。"""
    m = measure_all()
    assert abs(m["lexical"]["Recall@5"] - BASELINE_RECALL_AT_5) < 1e-6, m["lexical"]
    assert abs(m["lexical"]["MRR"] - BASELINE_LEXICAL_MRR) < 1e-3, m["lexical"]
