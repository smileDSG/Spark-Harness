"""RAG 上下文组装与引用。对应方案 P1 的 `rag/context.py`。

职责：去重、按分数排序、长度预算裁剪、给每块编 `[C#] path:line-line` 引用。
无命中 / 低于阈值由上层（service）判拒答，这里只负责"有命中时怎么拼"。
"""

from __future__ import annotations

from .models import Citation, SearchHit, tokenize

# P5 内容级折叠：跨文档的块两两算 containment（交集/较小集），≥0.8 判近重复。
# 0.8 是实测挡出来的：计划.md↔计划备份.md（整篇复制）块对全在 1.0 附近，
# 而系列笔记之间零星引用的最高块对只有 ~0.5x——0.8 分得开这两堆。
NEAR_DUP_CONTAINMENT = 0.8


def _doc_named(document: str, query: str | None) -> bool:
    """点名豁免：query 里出现文件名词面（如"计划备份"）= 文档定位意图，不折叠。"""
    if not query:
        return False
    stem = document.rsplit("/", 1)[-1]
    for dot in (".md", ".txt", ".py", ".csv", ".json", ".log"):
        if stem.endswith(dot):
            stem = stem[: -len(dot)]
            break
    return bool(stem) and stem in query


def _near_dup(text_a: str, text_b: str) -> bool:
    ta, tb = tokenize(text_a).terms, tokenize(text_b).terms
    if not ta or not tb:
        return False
    inter = len(set(ta) & set(tb))
    return inter / min(len(set(ta)), len(set(tb))) >= NEAR_DUP_CONTAINMENT


def build_context(
    hits: list[SearchHit],
    *,
    max_chars: int = 3000,
    min_score: float = 0.0,
    query: str | None = None,
) -> tuple[str, list[Citation], list[SearchHit]]:
    """返回 (拼装文本, 引用列表, 实际入选的 hit)。

    文本格式：
      [C1] notes/计划.md:10-24 （标题）
      片段正文……

    `query` 只为 P5 点名豁免服务（query 里出现文件名词面时不折叠该文件），
    不传则纯按内容折叠。
    """
    unique: list[SearchHit] = []
    seen: set[tuple[str, int]] = set()
    for h in sorted(hits, key=lambda x: -x.score):
        if h.score < min_score:
            continue
        # 键用 end_line：P2 overlap 让相邻块的 start_line 回退进上一块的行段，
        # start_line 不再是块的稳定身份；end_line 在文档内唯一，跨轮命中同一块
        # 时也不会漏去重（设计文档 §P2-1 的同步改动项）。
        key = (h.document, h.end_line)
        if key in seen:
            continue
        seen.add(key)
        unique.append(h)

    picked: list[SearchHit] = []
    used = 0
    for h in unique:
        # P5 内容级折叠：与已入选块跨文档近重复（整篇复制的备份文件）时跳过，
        # 省下的预算给真正不同的文件；但 query 点名了这份文件就不跳——
        # "计划备份里哪些组件已完成"这类题，被点名方哪怕分低也必须出现在素材里。
        if any(
            p.document != h.document
            and not _doc_named(h.document, query)
            and _near_dup(p.text, h.text)
            for p in picked
        ):
            continue
        add = len(h.text) + 40
        if picked and used + add > max_chars:
            break
        picked.append(h)
        used += add

    citations: list[Citation] = []
    parts: list[str] = []
    for i, h in enumerate(picked, start=1):
        citations.append(
            Citation(
                number=i,
                document=h.document,
                start_line=h.start_line,
                end_line=h.end_line,
                score=h.score,
            )
        )
        head = f"[C{i}] {h.document}:{h.start_line}-{h.end_line}"
        if h.section:
            head += f" （{h.section}）"
        parts.append(f"{head}\n{h.text}")

    packed = "\n\n".join(parts)
    return packed, citations, picked
