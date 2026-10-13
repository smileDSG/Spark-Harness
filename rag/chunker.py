"""RAG 切片：把文档切成带标题路径与起止行的块。

对应方案 P1 的 `rag/chunker.py`。规则（来自 docs/plans/2026-09-18-harness-rag-skill.md）：
- Markdown 保留标题路径（# / ## / ### ...），每块记录当前所在标题；
- 普通文本默认 400~800 中文字符，过长段落按句切；
- 每块保留原始起止行号，供引用回指 `[C#] path:line-line`。
"""

from __future__ import annotations

import re

from .models import Chunk

# 标题行，例如 "# 标题"、"## 子标题"
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*\S)\s*$")
# 句子结束符（用于按句切分超长块）
_SENTENCE_END_RE = re.compile(r"[。！？!?\n]")
# 保留分隔符的句切（P2 主切分用）：每片自带结尾标点，行内无标点则整行为一片
_SENT_SPLIT_KEEP = re.compile(r"[^。！？!?]+[。！？!?]*")

# P2 overlap：封存时保留上一块尾部若干句子作下一块前缀，缓解"边界句分家"。
# 设计文档取 max_chars 的 10~20%，这里用 15%（700 → 约 105 字符）。
# 标题边界**不携带**——换标题=换主题，硬塞上一节尾巴是噪声不是上下文。
OVERLAP_RATIO = 0.15


def _heading_level(line: str) -> tuple[int, str] | None:
    m = _HEADING_RE.match(line)
    if not m:
        return None
    return len(m.group(1)), m.group(2).strip()


def _line_sentences(line: str, lineno: int) -> list[str]:
    """把一行切成句子级片段；无结束符时整行一片（列表项/代码行也是自然边界）。"""
    parts = [p for p in _SENT_SPLIT_KEEP.findall(line) if p.strip()]
    return parts or [line]


def chunk_text(
    content: str, *, max_chars: int = 700, min_chars: int = 200,
    overlap_chars: int | None = None,
) -> list[Chunk]:
    """把一份文档正文切成有序的 Chunk 列表（P2：句子主切 + overlap）。

    旧版按"行"填充，超长段落靠二次切兜底，边界句会分家。现在以**句子**为最小
    填充单位：封存优先级的降级列表是 段落(空行) ≥ min_chars 即封 > 累计达到
    max_chars 在句尾封。单句超长仍由 _split_long_chunks 按 。！？→； 兜底。
    标题行为硬边界：标题并入新块开头（与旧版一致，行号如实）。

    overlap：封存时把尾部最多 3 个句子（累计 ≤ overlap_chars）带入下一块开头，
    下一块 start_line 如实回退到携带句的首行 —— [C#] 行号仍可点达原文。
    """
    overlap = (
        int(max_chars * OVERLAP_RATIO) if overlap_chars is None else overlap_chars
    )
    lines = content.splitlines()
    chunks: list[Chunk] = []
    ordinal = 0

    cur_heading = ""
    units: list[str] = []          # 句子级片段
    unit_lines: list[int] = []     # 与 units 一一对应的行号
    cur_len = 0

    def _flush(carry: bool = True) -> None:
        nonlocal ordinal, units, unit_lines, cur_len
        if not units:
            return
        text = "\n".join(units).strip()
        if not text:
            units, unit_lines, cur_len = [], [], 0
            return
        ordinal += 1
        chunks.append(
            Chunk(
                ordinal=ordinal,
                heading=cur_heading,
                start_line=unit_lines[0],
                end_line=unit_lines[-1],
                content=text,
            )
        )
        next_units, next_lines = [], []
        acc = 0
        if carry and overlap > 0:
            acc = 0
            for u, ln in zip(reversed(units), reversed(unit_lines)):
                if len(next_units) >= 3 or acc + len(u) + 1 > overlap:
                    break
                if u.lstrip().startswith("#"):
                    break          # 标题不携带
                next_units.insert(0, u)
                next_lines.insert(0, ln)
                acc += len(u) + 1
        units, unit_lines = next_units, next_lines
        cur_len = acc

    for idx, line in enumerate(lines, start=1):
        h = _heading_level(line)
        if h is not None:
            _flush(carry=False)    # 换标题=换主题，不携带旧节尾巴
            cur_heading = h[1]
            units, unit_lines = [line], [idx]
            cur_len = len(line) + 1
            continue

        if not line.strip():
            # 段落边界：够 min_chars 就封存（优先级最高的降级点）
            if cur_len >= min_chars:
                _flush()
            continue

        for frag in _line_sentences(line, idx):
            units.append(frag)
            unit_lines.append(idx)
            cur_len += len(frag) + 1
            if cur_len >= max_chars:
                _flush()

    _flush(carry=False)            # 文档末尾那块不必再带出

    # 兜底二次切：单句超长的块按句边界再切，保证单块不超过 ~max_chars*1.4
    return _split_long_chunks(chunks, hard_cap=int(max_chars * 1.4))


def _split_long_chunks(chunks: list[Chunk], hard_cap: int) -> list[Chunk]:
    out: list[Chunk] = []
    for c in chunks:
        if len(c.content) <= hard_cap:
            out.append(c)
            continue
        sentences = _SENTENCE_END_RE.split(c.content)
        piece_lines: list[str] = []
        piece_start = c.start_line
        out_ord = len(out) + 1
        for seg in sentences:
            seg = seg.strip()
            if not seg:
                continue
            piece_lines.append(seg)
            if len("\n".join(piece_lines)) >= hard_cap:
                out.append(
                    Chunk(
                        ordinal=out_ord,
                        heading=c.heading,
                        start_line=piece_start,
                        end_line=piece_start + len(piece_lines) - 1,
                        content="\n".join(piece_lines),
                    )
                )
                out_ord += 1
                piece_start += len(piece_lines)
                piece_lines = []
        if piece_lines:
            out.append(
                Chunk(
                    ordinal=out_ord,
                    heading=c.heading,
                    start_line=piece_start,
                    end_line=piece_start + len(piece_lines) - 1,
                    content="\n".join(piece_lines),
                )
            )
    return out
