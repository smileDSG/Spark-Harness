# -*- coding: utf-8 -*-
"""引用对齐审计：把"来源被提到"和"结论真的被素材支撑"分开算。

为什么需要它（P0.5 的核心）：
    `agent_loop._emit_citations` 原来的判据是"检索到的文档路径或标题出现在回答里"，
    于是它统计出来的 citation_count 实际含义是**来源被提及**，不是**模型真的引用**。
    模型抄一句"笔记目录.md 里写了"就算被记成一次引用，哪怕内容对不上。
    而 `rag/context.py` 交给模型的素材本来带编号（`[C1] path:10-24 （标题）`），
    模型若要引用是会留下 `[C#]` 标记的 —— 这才是可判定的信号。

判"事"不判"话"：本模块只做确定性的字面核对，不调模型、不自评。
    1. 从回答里解析显式 `[C#]` 标记；
    2. 取标记所在的句子，与那条引用对应的 chunk 正文算 term 覆盖率；
    3. 覆盖率达标记 grounded，不达标记 unsupported（这才是要盯的幻觉信号）。

已知局限（写清楚，不假装完善）：
    引用编号是**每次检索各自从 1 开始**的。一次回答如果引用了两次检索的结果，
    `[C1]` 无法区分属于哪一次 —— 这类标记归为 ambiguous，两边都不计入，
    只在汇总里报出来。要消歧得让 context.py 跨轮连续编号，那是另一件事。
"""

from __future__ import annotations

import re

from rag.models import tokenize

# 回答里的显式引用标记：[C1] / [C12] / （[C1]）
CITE_RE = re.compile(r"\[C(\d+)\]")
# 句子边界（与 rag/chunker.py 同一套中文标点，避免两处口径不一致）
_SENT_SPLIT = re.compile(r"[。！？!?；;\n]")

# 判定"这句话真的落在素材上"的最低 term 覆盖率。
# 0.20 由首批真实引用样本校准（2026-10-12，8 题端到端）：正确引用的 overlap
# 落在 0.243~0.594，其中一条对 读书笔记.md:3 的忠实转述 overlap=0.243，
# 被旧的 0.25 误判成 unsupported（差 0.007）——转述本来就不会复用原词，
# 阈值必须容得下"意思对、用词不同"。样本还少，攒够后应复核（见设计文档 P0.5 待办）。
GROUNDED_OVERLAP = 0.20


def parse_citations(answer: str) -> dict[int, list[str]]:
    """回答里出现的 `[C#]` → 该标记所在句子的片段列表（标记本身已剥掉）。

    一个编号可能被引用多次（同一素材支撑了两句），所以值是列表而不是单个。
    剥掉标记是为了让句子可以直接拿去算覆盖率：`[C1]` 分词后会留下 "c1" 这种
    素材里必然没有的 term，白白拉低分母。
    """
    found: dict[int, list[str]] = {}
    text = str(answer or "")
    for m in CITE_RE.finditer(text):
        num = int(m.group(1))
        found.setdefault(num, []).append(_sentence_at(text, m.start()))
    return {num: [_strip_marker(s) for s in sents] for num, sents in found.items()}


def _sentence_at(text: str, pos: int) -> str:
    """取 pos 所在的句子（前后各找最近的句子边界）。"""
    start = 0
    for m in _SENT_SPLIT.finditer(text[:pos]):
        start = m.end()
    end = len(text)
    for m in _SENT_SPLIT.finditer(text[pos:]):
        end = pos + m.start()
        break
    return text[start:end].strip()


def overlap(sentence: str, chunk_text: str) -> float:
    """句子被 chunk 覆盖了多少比例的 term（0~1）。句子为空时返回 0。

    分母用句子自己的 term 数，不用并集 —— 我们要回答的是"这句话有没有素材"，
    而不是"素材和这句话有多少共同词"（后者会被长 chunk 白送高分）。
    """
    s_terms = tokenize(sentence).terms
    if not s_terms:
        return 0.0
    c_terms = tokenize(chunk_text).terms
    return len(s_terms & c_terms) / len(s_terms)


def audit(answer: str, retrievals: list[tuple]) -> dict:
    """按检索轮次核对引用与支撑情况。

    retrievals: `RetrievalService.retrieval_log` 的条目列表，
                每项 (query, hits, citations)；citations 是 rag.models.Citation 列表，
                其 number 就是回答里 [C#] 的编号。
    """
    parsed = parse_citations(answer)
    # 编号 → 该编号出现在哪些轮次（多轮时无法消歧）；顺带备好引用条目与块正文
    owners: dict[int, list[int]] = {}
    by_number: dict[int, object] = {}
    texts: dict[tuple[str, int], str] = {}
    sections: dict[tuple[str, int], str] = {}
    mentioned: list[str] = []
    for idx, (query, hits, citations) in enumerate(retrievals):
        for h in hits:
            texts.setdefault((h.document, h.start_line), h.text)
            sections.setdefault((h.document, h.start_line), h.section)
            if h.document and (h.document in answer
                               or (h.section and h.section in answer)):
                mentioned.append(h.document)      # 旧口径：来源被提及
        for c in citations or []:
            owners.setdefault(c.number, []).append(idx)
            by_number.setdefault(c.number, c)

    cited = sorted(parsed)
    grounded, unsupported, ambiguous = [], [], []
    for num in cited:
        citation = by_number.get(num)
        if citation is None or len(owners.get(num, [])) > 1:
            ambiguous.append(num)     # 编号不属于本次任何检索，或多轮同号无法消歧
            continue
        key = (citation.document, citation.start_line)
        chunk = texts.get(key, "")
        best = max((overlap(s, chunk) for s in parsed[num]), default=0.0)
        row = {
            "number": num,
            "path": citation.document,
            "line": citation.start_line,
            "end_line": citation.end_line,
            "heading": sections.get(key, ""),
            "score": round(float(citation.score), 4),
            "overlap": round(best, 3),
        }
        (grounded if best >= GROUNDED_OVERLAP else unsupported).append(row)

    total_cited = len(cited) - len(ambiguous)
    return {
        "cited_count": len(cited),
        "grounded_count": len(grounded),
        "unsupported_count": len(unsupported),
        "ambiguous_count": len(ambiguous),
        "mentioned_only_count": len(set(mentioned)),
        "citation_grounded_rate": (round(len(grounded) / total_cited, 4)
                                   if total_cited else 0.0),
        "grounded": grounded,
        "unsupported": unsupported,
        "ambiguous": ambiguous,
        "retrieval_rounds": len(retrievals),
    }


def _strip_marker(sentence: str) -> str:
    return CITE_RE.sub("", sentence).strip()
