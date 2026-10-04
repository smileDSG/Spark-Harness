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


def _heading_level(line: str) -> tuple[int, str] | None:
    m = _HEADING_RE.match(line)
    if not m:
        return None
    return len(m.group(1)), m.group(2).strip()


def chunk_text(content: str, *, max_chars: int = 700, min_chars: int = 200) -> list[Chunk]:
    """把一份文档正文切成有序的 Chunk 列表。

    策略：先按行扫描，维护"当前标题路径"。当累计正文超过 max_chars 或遇到新标题时，
    把已积累的内容作为一个块切出；如果单段正文本身就超长，再按句边界二次切分。
    """
    lines = content.splitlines()
    chunks: list[Chunk] = []
    ordinal = 0

    cur_heading = ""
    buf_lines: list[str] = []
    buf_start = 1

    def _flush() -> None:
        nonlocal ordinal, buf_lines, buf_start
        if not buf_lines:
            return
        text = "\n".join(buf_lines).strip()
        if not text:
            buf_lines = []
            return
        ordinal += 1
        chunks.append(
            Chunk(
                ordinal=ordinal,
                heading=cur_heading,
                start_line=buf_start,
                end_line=buf_start + len(buf_lines) - 1,
                content=text,
            )
        )
        buf_lines = []

    for idx, line in enumerate(lines, start=1):
        h = _heading_level(line)
        if h is not None:
            # 标题本身并入上一块（作为上下文头），再起新标题
            _flush()
            cur_heading = h[1]
            buf_start = idx
            buf_lines = [line]
            continue

        buf_lines.append(line)
        joined = "\n".join(buf_lines)
        # 达到上限，或遇到空行且已有一定内容 -> 切出
        if len(joined) >= max_chars or (
            len(joined) >= min_chars and line.strip() == "" and idx < len(lines)
        ):
            _flush()
            buf_start = idx + 1

    _flush()

    # 二次切分：超长块按句边界再切，保证单块不超过 ~max_chars*1.4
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
