"""第二路召回：短语/子串精确匹配（Wave 6 混合检索用）。

与 v1 lexical 召回的分工（这是互补而非重复）：
  - v1 `rag/retriever.py`：靠 **n-gram 集合覆盖率**打分，能召回同义改写，
    但对"查询里的连续短语恰好出现在正文"这件事反而会稀释（长查询覆盖率被摊薄）。
  - 本模块 `phrase.py`：只看**连续子串命中长度**，对"原句/关键短语复述"类查询
    排序更准。评测集里 easy 档与"值得记的一句是什么"这类题正是这种形态。

两路分数量纲完全不同（覆盖率 vs 命中长度），所以**不能直接加权求和** ——
这正是需要 RRF（只看名次、不看分数）的原因，见 `rag/fusion.py`。

纯标准库、不依赖模型：Wave 6 要求"每次加入一个能力 Adapter"，保持可复现。
"""

from __future__ import annotations

import re

from .models import SearchHit, tokenize

_WS = re.compile(r"\s+")


def _norm(text: str) -> str:
    return _WS.sub("", text.lower())


def _longest_common_substring_len(a: str, b: str, *, cap: int) -> int:
    """求 a、b 的最长公共连续子串长度（带 cap 上限，够用即可，不追求最优解）。"""
    if not a or not b or cap <= 0:
        return 0
    # 以较短串的一侧做 DP，空间 O(短串)
    if len(b) > len(a):
        a, b = b, a
    prev = [0] * (len(b) + 1)
    best = 0
    for i in range(1, len(a) + 1):
        cur = [0] * (len(b) + 1)
        ai = a[i - 1]
        for j in range(1, len(b) + 1):
            if ai == b[j - 1]:
                cur[j] = prev[j - 1] + 1
                if cur[j] > best:
                    best = cur[j]
                    if best >= cap:
                        return best
        prev = cur
    return best


def search_phrase(
    store, query: str, *, top_k: int = 8, same_file_max: int = 3, max_scan: int = 400,
) -> list[SearchHit]:
    """按"查询与正文的最长公共连续子串长度"召回。

    与 v1 一样用 store.match_chunks 先做**粗筛**（避免全库扫描），
    再对粗筛出来的候选算精确子串分 —— 保持 O(候选数) 而非 O(全库)。
    """
    q = tokenize(query)
    if not q.terms:
        return []
    matched = store.match_chunks(q.terms)
    if not matched:
        return []

    qnorm = _norm(query)
    # 查询里挑长度最长的几个词面当锚点（更可能整块出现在正文）
    anchors = sorted(q.words, key=len, reverse=True)[:3]
    anchor_terms = {f"w:{w}" for w in anchors if len(w) >= 2}
    if not anchor_terms:
        anchor_terms = q.terms
    # 粗筛：命中任一锚点词的 chunk 才进精算
    coarse = store.match_chunks(set(anchor_terms) & set(q.terms))
    if not coarse:
        coarse = matched
    # 粗筛集合里再并上全量命中（锚点可能不在 query 的 term 集合里）
    for cid in matched:
        coarse.setdefault(cid, matched[cid])

    scored: list[tuple[float, SearchHit]] = []
    for cid in list(coarse.keys())[:max_scan]:
        res = store.get_chunk_doc(cid)
        if not res:
            continue
        chunk, doc_path = res
        cnorm = _norm(chunk.content)
        hnorm = _norm(chunk.heading or "")
        best = _longest_common_substring_len(qnorm, cnorm, cap=len(qnorm))
        if best <= 0:
            continue
        # 标题里也有连续命中时给一点加成（标题是强信号）
        title_bonus = 1 if _longest_common_substring_len(qnorm, hnorm, cap=len(qnorm)) > 0 else 0
        score = (best / max(1, len(qnorm))) + 0.1 * title_bonus
        scored.append((
            score,
            SearchHit(
                document=doc_path,
                text=chunk.content,
                start_line=chunk.start_line,
                end_line=chunk.end_line,
                score=score,
                section=chunk.heading,
            ),
        ))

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
