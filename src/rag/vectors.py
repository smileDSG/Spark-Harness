"""P4 向量召回路。对应设计文档 §P4：词法之外的语义第二路。

与 retriever.py 的分工：retriever 是词法本体（BM25/legacy，纯 stdlib 零模型）；
本模块吃 embedder 的产物做余弦——语义依赖全部收在 embedder+vectors 这两个文件里，
向量不可用（缺依赖/缺模型/关开关）时 service 层感知不到这里存在的任何错误。

规模口径：330 块 × 512 维纯 Python 点积约 15ms/查询，不需要向量索引库。
"""

from __future__ import annotations

from .models import SearchHit
from .store import RagStore

_CACHE_KEY = "_vec_cache_rows"


def search(store: RagStore, query_vec: list[float], *, top_k: int = 8) -> list[SearchHit]:
    """对已归一化的 query 向量做全库余弦，返回块级 top_k（与词法路同粒度，便于 RRF）。

    confidence 放 cosine 是**有意的口径错位**：词法路的 confidence 是 IDF 覆盖率，
    向量路没有可比概念；service 的门对两路分别用各自阈值（RAG_GATE / RAG_VECTOR_GATE），
    不跨路混比。展示与排序只看 cosine。
    """
    rows = store.active_chunk_vectors()
    scored = []
    for cid, path, s, e, heading, vec, content in rows:
        # 双方都已 L2 归一 → 点积即余弦
        dot = 0.0
        for a, b in zip(query_vec, vec):
            dot += a * b
        scored.append((dot, path, s, e, heading, content))
    scored.sort(key=lambda x: -x[0])
    return [
        SearchHit(document=path.replace("\\", "/"), text=content, start_line=s, end_line=e,
                  score=dot, section=heading, confidence=dot)
        for dot, path, s, e, heading, content in scored[:top_k]
    ]


def strong_hit(hits: list[SearchHit], gate_cos: float, margin: float) -> bool:
    """"明显语义命中"判据：top1 cosine 过线 **且** 与 top2 拉开 margin。

    窄域语料里负例的 top1 cosine 也能到 0.4~0.6（实测 22 条负例 max 0.598），
    单阈值不可信；但负例的 top1-top2 margin 全部 ≤0.043，真命中的可答正例
    margin p90 有 0.142 —— 两个条件同时成立才放行，负例漏过 0/22。
    """
    if len(hits) < 2:
        return hits[0].score >= gate_cos if hits else False
    return hits[0].score >= gate_cos and (hits[0].score - hits[1].score) >= margin
