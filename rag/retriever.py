"""RAG 确定性 lexical 召回。对应方案 P1 的 `rag/retriever.py`。

不引入 FTS5（中文分词不稳定），改用确定性 n-gram + 词面召回。
两种打分器，由 `config.RAG_SCORER` 选（也可在调用处传 scorer 覆盖）：

**bm25（默认）** —— 真实 TF + IDF + 长度归一：
    idf(t) = log(1 + (N - df + 0.5) / (df + 0.5))
    score  = Σ idf(t) · f(t,d)·(k1+1) / (f(t,d) + k1·(1-b+b·|d|/avgdl))  + 结构加成
    为什么换：旧公式把每个 term 等权看，"模型/工具/检索"这类高频词和稀有词同权，
    语料里一旦多出同主题文档就会垄断前排。实测（2026-10-12，往 notes/ 放进
    22 篇 RAG 面试笔记后）：dev Hit@5 0.84→0.96、MRR 0.690→0.845，
    holdout Recall@5 0.444→0.556、MRR 0.245→0.471。
    保留的两项结构信号：标题命中、查询整句原样出现。BM25 分数量级远大于这两项，
    它们实际主要起 tie-break 作用，但去掉后 hard 档排序会抖，所以留着。

**legacy** —— Wave 5/6 的固定权重公式，一键回滚用：
    0.50·词面覆盖率 + 0.25·n-gram覆盖率 + 0.15·标题命中 + 0.10·完整短语命中
    + ABS_HIT_WEIGHT·(命中 term 数 / query term 总数)^ABS_HIT_EXPONENT
    绝对命中因子（Wave 6）修的是"纯比例让短 chunk 占便宜"：同样命中"验证"两个字，
    14 字的块占比远高于 60 字的块，于是偶然命中多个高频 n-gram 的大块会压过真正
    切题的短块。当时 dev 集实测 MRR 0.7519→0.8241（hard 档）。
    BM25 的长度归一已经在做同一件事，所以 bm25 模式下不再叠加该因子。

召回 top 8 后再按"同一文件最多 3 块"收敛，避免单文件垄断上下文。
"""

from __future__ import annotations

import math
import re

import config

from .models import SearchHit, tokenize

_WS = re.compile(r"\s+")

# legacy 打分中绝对命中因子的权重与指数（0 = 回到 Wave 5 纯比例打分）
# 2026-10-13 冻结：排除设计文档后干净语料重扫，dev 收益 +0.0285 但留出集不迁移
# （hold ΔMRR -0.0028，且随 w 增大不升反降）。0.25 仅保留为回滚路径兼容默认，
# 不再调参；证据链见 progress Phase 113 与 test_rag_holdout/test_rag_rerank。
ABS_HIT_WEIGHT = 0.25
ABS_HIT_EXPONENT = 0.5

# BM25 参数：k1 控制词频饱和，b 控制长度归一强度（取经验默认档）。
# 对照：locomo_ranker.py 的 BM25 用 k1=2.2，那是给整句英文对话轮排的，语料形态不同。
BM25_K1 = 1.5
BM25_B = 0.75

# 结构信号加成（bm25 模式）
HEADING_BONUS = 0.15
EXACT_BONUS = 0.10


def _norm(text: str) -> str:
    return _WS.sub("", text.lower())


def _heading_hit(query_tok, heading: str) -> bool:
    h = tokenize(heading or "")
    return bool((query_tok.words & h.words) or (query_tok.ngrams & h.ngrams))


def search(
    store, query: str, *, top_k: int = 8, same_file_max: int = 3,
    scorer: str | None = None, abs_hit_weight: float = ABS_HIT_WEIGHT,
) -> list[SearchHit]:
    """召回 top_k 条命中，按分数降序、同文件限流。

    scorer=None 时取 `config.RAG_SCORER`（"bm25" / "legacy"）。
    """
    mode = (scorer or getattr(config, "RAG_SCORER", "bm25") or "bm25").strip().lower()
    q = tokenize(query)
    if not q.terms:
        return []

    matched = store.match_chunks(q.terms)  # chunk_id -> [term]
    if not matched:
        return []

    if mode == "legacy":
        scored = _score_legacy(store, q, matched, qnorm=_norm(query),
                               abs_hit_weight=abs_hit_weight)
    elif mode == "bm25":
        scored = _score_bm25(store, q, matched, qnorm=_norm(query))
    else:
        raise ValueError(f"未知的检索打分器：{scorer!r}（可选 bm25 / legacy）")

    return _converge(scored, top_k=top_k, same_file_max=same_file_max)


def _idf_context(store, q) -> tuple[dict[str, float], float]:
    """算出 query 每个 term 的 IDF，以及"整个 query 的信息量"总额。

    未出现在库里的 term 按 df=0 取最大 IDF —— 这正是拒答门要的信号：
    查询的关键术语库里压根没有，覆盖率自然上不去。
    总额用全部 query term 做分母，得到的置信度与语料规模无关（尺度无关），
    所以同一个阈值对 2 块的库和 279 块的库都成立。
    """
    n = store.chunk_count() or 1
    df = store.term_doc_freq(q.terms)
    idf: dict[str, float] = {}
    total = 0.0
    for t in q.terms:
        d = df.get(t, 0)
        v = math.log(1 + (n - d + 0.5) / (d + 0.5))
        idf[t] = v
        total += v
    return idf, (total or 1.0)


def search(
    store, query: str, *, top_k: int = 8, same_file_max: int = 3,
    scorer: str | None = None, abs_hit_weight: float = ABS_HIT_WEIGHT,
) -> list[SearchHit]:
    """召回 top_k 条命中，按分数降序、同文件限流。

    scorer=None 时取 `config.RAG_SCORER`（"bm25" / "legacy"）。
    """
    mode = (scorer or getattr(config, "RAG_SCORER", "bm25") or "bm25").strip().lower()
    if mode not in ("bm25", "legacy"):
        raise ValueError(f"未知的检索打分器：{scorer!r}（可选 bm25 / legacy）")

    q = tokenize(query)
    if not q.terms:
        return []

    matched = store.match_chunks(q.terms)  # chunk_id -> [term]
    if not matched:
        return []

    idf, idf_total = _idf_context(store, q)
    qnorm = _norm(query)
    if mode == "legacy":
        scored = _score_legacy(store, q, matched, qnorm=qnorm,
                               abs_hit_weight=abs_hit_weight,
                               idf=idf, idf_total=idf_total)
    else:
        scored = _score_bm25(store, q, matched, qnorm=qnorm,
                             idf=idf, idf_total=idf_total)

    return _converge(scored, top_k=top_k, same_file_max=same_file_max)


def _confidence(terms: set[str], idf: dict[str, float], idf_total: float) -> float:
    """这块吃掉了 query 多少比例的 IDF 质量（0~1，与语料规模无关）。"""
    return sum(idf.get(t, 0.0) for t in terms) / idf_total


def _score_legacy(store, q, matched: dict[int, list[str]], *, qnorm: str,
                  abs_hit_weight: float, idf: dict[str, float],
                  idf_total: float) -> list[tuple[float, SearchHit]]:
    """Wave 5/6 的固定权重覆盖率公式（回滚路径，行为与改造前一致）。"""
    out = []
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

        heading_match = 1.0 if _heading_hit(q, chunk.heading) else 0.0
        exact = 1.0 if qnorm and qnorm in _norm(chunk.content) else 0.0
        abs_hit = (hit_count / len(q.terms)) ** ABS_HIT_EXPONENT

        score = (
            0.50 * term_cov
            + 0.25 * ng_cov
            + 0.15 * heading_match
            + 0.10 * exact
            + abs_hit_weight * abs_hit
        )
        conf = _confidence(matched_terms & q.terms, idf, idf_total)
        out.append((score, _make_hit(chunk, doc_path, score, conf)))
    return out


def _score_bm25(store, q, matched: dict[int, list[str]], *, qnorm: str,
                idf: dict[str, float], idf_total: float) -> list[tuple[float, SearchHit]]:
    """BM25-lite：真实 TF × IDF × 长度归一（写读共用同一套 tokenize 分词）。"""
    cids = list(matched)
    term_sets = {cid: set(terms) & q.terms for cid, terms in matched.items()}
    freqs = store.chunk_term_freq(cids)
    lengths, avgdl = store.token_length_stats()

    out = []
    for cid in cids:
        terms = term_sets[cid]
        if not terms:
            continue
        res = store.get_chunk_doc(cid)
        if not res:
            continue
        chunk, doc_path = res

        cf = freqs.get(cid, {})
        dl = max(1, lengths.get(cid, 1))
        score = 0.0
        for t in terms:
            f = cf.get(t, 1)
            score += idf[t] * (f * (BM25_K1 + 1)) / (
                f + BM25_K1 * (1 - BM25_B + BM25_B * dl / avgdl)
            )

        if _heading_hit(q, chunk.heading):
            score += HEADING_BONUS
        if qnorm and qnorm in _norm(chunk.content):
            score += EXACT_BONUS
        out.append((score, _make_hit(chunk, doc_path, score,
                                     _confidence(terms, idf, idf_total))))
    return out


def _make_hit(chunk, doc_path: str, score: float, confidence: float) -> SearchHit:
    """打分阶段就把正文与行号装好 —— 下游引用 [C#] path:line-line 全靠这三个字段。"""
    return SearchHit(
        document=doc_path,
        text=chunk.content,
        start_line=chunk.start_line,
        end_line=chunk.end_line,
        score=score,
        section=chunk.heading,
        confidence=confidence,
    )


def _converge(scored: list[tuple[float, SearchHit]], *, top_k: int,
              same_file_max: int) -> list[SearchHit]:
    """按分数降序取 top_k，同一文件最多 same_file_max 块。"""
    scored = sorted(scored, key=lambda x: -x[0])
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
