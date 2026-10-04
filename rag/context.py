"""RAG 上下文组装与引用。对应方案 P1 的 `rag/context.py`。

职责：去重、按分数排序、长度预算裁剪、给每块编 `[C#] path:line-line` 引用。
无命中 / 低于阈值由上层（service）判拒答，这里只负责"有命中时怎么拼"。
"""

from __future__ import annotations

from .models import Citation, SearchHit


def build_context(
    hits: list[SearchHit],
    *,
    max_chars: int = 3000,
    min_score: float = 0.0,
) -> tuple[str, list[Citation], list[SearchHit]]:
    """返回 (拼装文本, 引用列表, 实际入选的 hit)。

    文本格式：
      [C1] notes/计划.md:10-24 （标题）
      片段正文……
    """
    unique: list[SearchHit] = []
    seen: set[tuple[str, int]] = set()
    for h in sorted(hits, key=lambda x: -x.score):
        if h.score < min_score:
            continue
        key = (h.document, h.start_line)
        if key in seen:
            continue
        seen.add(key)
        unique.append(h)

    picked: list[SearchHit] = []
    used = 0
    for h in unique:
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
