"""共享检索打分原语（RAG 与 memory 复用）。

纯数学、无 I/O、不依赖任何 store —— 调用方负责提供 term 集合、词频、文档频率、
长度。把 BM25/IDF/置信度集中到这里，是为了避免 memory 再抄一份检索公式
（书 3.1 说用户记忆与知识库共用底层检索技术）。

公式（与 rag/retriever 历史实现逐字对齐）：
    idf(t) = log(1 + (N - df + 0.5) / (df + 0.5))
    bm25(t,d) = idf(t) · f(t,d)·(k1+1) / (f(t,d) + k1·(1 - b + b·|d|/avgdl))
    score(d)  = Σ_t bm25(t,d)
"""

from __future__ import annotations

import math

# k1 控制词频饱和，b 控制长度归一强度（取经验默认档）。
BM25_K1 = 1.5
BM25_B = 0.75


def idf(df: int, n: int) -> float:
    """单个 term 的逆文档频率；未出现在语料里(df=0)取最大 IDF。"""
    return math.log(1 + (n - df + 0.5) / (df + 0.5))


def idf_table(terms, df_map: dict[str, int], n: int) -> tuple[dict[str, float], float]:
    """返回 {term: idf} 与该 query 的 IDF 总额（总额用于算与语料规模无关的置信度）。"""
    table = {t: idf(df_map.get(t, 0), n) for t in terms}
    total = sum(table.values())
    return table, (total or 1.0)


def bm25_score(terms, freqs: dict[str, int], idf: dict[str, float], *,
               dl: int, avgdl: float, k1: float = BM25_K1, b: float = BM25_B) -> float:
    """对一篇文档就 query 命中 term 集合求 BM25 分。freqs 缺省按 1 计。"""
    score = 0.0
    denom_len = max(avgdl, 1.0)
    for t in terms:
        f = freqs.get(t, 1)
        score += idf[t] * (f * (k1 + 1)) / (
            f + k1 * (1 - b + b * max(dl, 1) / denom_len)
        )
    return score


def confidence(terms, idf: dict[str, float], idf_total: float) -> float:
    """这块吃掉了 query 多少比例的 IDF 质量（0~1，与语料规模无关）。"""
    return sum(idf.get(t, 0.0) for t in terms) / (idf_total or 1.0)
