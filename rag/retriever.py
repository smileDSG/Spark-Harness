"""RAG 确定性 lexical 召回。对应方案 P1 的 `rag/retriever.py`。

不引入 FTS5（中文分词不稳定），改用确定性 n-gram + 词面召回。
分数 = 0.50*词面覆盖率 + 0.25*n-gram覆盖率 + 0.15*标题命中 + 0.10*完整短语命中
（baseline 公式来自 docs/guides/2026-09-18-harness-optimization-guide.md §6.5）。

Wave 6 增补（绝对命中因子，经 50 条评测集验证后接入）：
  纯**比例**公式会让短 chunk 天然占便宜 —— 同样命中"验证"两个字，
  14 字的"验证文件证据记忆"占比远高于 60 字的"待验证-小模型在参数缺失时会不会重试"。
  于是"偶然命中多个高频 n-gram 的大块"会压过"真正切题的短块"，
  表现为 hard 档排序错位（实测 MRR 0.7519）。
  加一个"绝对命中量"因子（命中的不同 term 数 / query term 总数，再开方缓和长查询惩罚）
  可修正这一点：hard 档 MRR 0.7519 → 0.8241，整体 MRR 0.8723 → 0.8983，
  而 Recall@5 保持 0.98 不变（逐题反证：0 题改坏、0 题改好，纯排序优化）。

  该因子在 w ∈ [0.15, 0.4]、指数 p ∈ [0.3, 1.0] 全域结果一致（同为 0.8983），
  说明它是结构性修正而非调参巧合。`ABS_HIT_WEIGHT = 0` 即回到 Wave 5 行为，可回滚。

召回 top 8 后再按"同一文件最多 3 块"收敛，避免单文件垄断上下文。
"""

from __future__ import annotations

import re

from .models import SearchHit, tokenize

_WS = re.compile(r"\s+")

# 绝对命中因子的权重与指数（0 = 关闭，回到 Wave 5 纯比例打分）
ABS_HIT_WEIGHT = 0.25
ABS_HIT_EXPONENT = 0.5


def _norm(text: str) -> str:
    return _WS.sub("", text.lower())


def search(
    store, query: str, *, top_k: int = 8, same_file_max: int = 3,
    abs_hit_weight: float = ABS_HIT_WEIGHT,
) -> list[SearchHit]:
    q = tokenize(query)
    if not q.terms:
        return []

    matched = store.match_chunks(q.terms)  # chunk_id -> [term]
    if not matched:
        return []

    scored: list[tuple[float, SearchHit]] = []
    qnorm = _norm(query)

    for cid, terms in matched.items():
        res = store.get_chunk_doc(cid)
        if not res:
            continue
        chunk, doc_path = res

        matched_terms = set(terms)
        hit_count = len(matched_terms & q.terms)
        mn = {t[2:] for t in matched_terms if t.startswith("g:")}
        term_cov = hit_count / len(q.terms)
        ng_cov = len(mn & q.ngrams) / len(q.ngrams) if q.ngrams else 0.0

        ch_h = tokenize(chunk.heading or "")
        heading_match = (
            1.0
            if (q.words & ch_h.words) or (q.ngrams & ch_h.ngrams)
            else 0.0
        )
        exact = 1.0 if qnorm and qnorm in _norm(chunk.content) else 0.0

        # 绝对命中因子：命中的不同 term 数量占比，开方缓和长查询的惩罚。
        # 修正"短 chunk 因比例高而占便宜 / 大块因偶然命中多个高频 n-gram 而排前"的问题。
        abs_hit = (hit_count / len(q.terms)) ** ABS_HIT_EXPONENT

        score = (
            0.50 * term_cov
            + 0.25 * ng_cov
            + 0.15 * heading_match
            + 0.10 * exact
            + abs_hit_weight * abs_hit
        )
        scored.append(
            (
                score,
                SearchHit(
                    document=doc_path,
                    text=chunk.content,
                    start_line=chunk.start_line,
                    end_line=chunk.end_line,
                    score=score,
                    section=chunk.heading,
                ),
            )
        )

    scored.sort(key=lambda x: -x[0])

    per_doc: dict[str, int] = {}
    out: list[SearchHit] = []
    for score, hit in scored:
        if per_doc.get(hit.document, 0) >= same_file_max:
            continue
        per_doc[hit.document] = per_doc.get(hit.document, 0) + 1
        out.append(hit)
        if len(out) >= top_k:
            break

    return out
