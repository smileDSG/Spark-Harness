"""RAG 内部数据模型 + 中文 tokenizer。

对应方案 P1 的 `rag/models.py`：定义 Document / Chunk / SearchHit / Citation 等
内部数据结构，并提供 `tokenize()` —— 检索与摄取共用的中文分词（n-gram + 词面），
保证"写进去的 term"和"查出来的 term"用同一套规则，否则召回率会假低。

这里只放**纯数据结构与文本处理**，不 import 其它 rag 子模块，避免循环依赖。
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field

# 词面：连续 ASCII 字母/数字算一个"词"；中文按字符 2~3 元切。
_WORD_RE = re.compile(r"[a-z0-9]+")
# 只保留"含中文或数字"的 n-gram，过滤掉纯英文单字符噪声。
_CJK_OR_DIGIT = re.compile(r"[\u4e00-\u9fff0-9]")


@dataclass
class Tokenization:
    """一次分词的产物：词面/ n-gram 的去重集合 + 各自的真实出现次数。

    集合用于命中判断与覆盖率；计数落库成真实 TF，
    这样打分才做得出"词频饱和 + 长度归一"那套 BM25。
    """

    words: set[str] = field(default_factory=set)
    ngrams: set[str] = field(default_factory=set)
    word_counts: Counter = field(default_factory=Counter)
    ngram_counts: Counter = field(default_factory=Counter)

    @property
    def terms(self) -> set[str]:
        """落库用的统一 term 集合（带前缀，便于检索时区分类型）。"""
        return {f"w:{w}" for w in self.words} | {f"g:{g}" for g in self.ngrams}

    def term_frequency(self) -> dict[str, int]:
        """落库用的 term -> 真实出现次数（此前恒为 1，BM25 需要真值）。"""
        freq: dict[str, int] = {f"w:{w}": c for w, c in self.word_counts.items()}
        freq.update({f"g:{g}": c for g, c in self.ngram_counts.items()})
        return freq


def _normalize(text: str) -> str:
    """小写 + 去所有空白。中文按字处理，空白对召回没意义。"""
    return re.sub(r"\s+", "", text.lower())


def tokenize(text: str) -> Tokenization:
    """对一段文本做确定性中文分词。

    - 词面：连续 [a-z0-9] 且长度 >= 2 的片段；
    - n-gram：长度 2~3、且至少含一个中文或数字的字符窗口。
    两者都进 term 集合，检索时再用前缀拆分算不同覆盖率；
    同时各自累计出现次数，供落库成真实 TF。
    """
    t = _normalize(text)
    result = Tokenization()

    # 词面（英文/数字词）
    for w in _WORD_RE.findall(t):
        if len(w) >= 2:
            result.words.add(w)
            result.word_counts[w] += 1

    # n-gram（中文为主）
    n = len(t)
    for i in range(n):
        for k in (2, 3):
            if i + k > n:
                continue
            gram = t[i : i + k]
            if _CJK_OR_DIGIT.search(gram):
                result.ngrams.add(gram)
                result.ngram_counts[gram] += 1

    return result


@dataclass
class Document:
    """一份被索引的源文档（一个文件）。"""

    path: str                     # 相对索引根的路径，如 notes/计划.md
    content_hash: str
    mtime_ns: int
    size_bytes: int
    status: str = "active"       # active / deleted
    updated_at: str = ""
    id: int = 0                  # 数据库主键（SELECT * 会带回，构造时通常省略）


@dataclass
class Chunk:
    """文档切出来的一块，带标题路径与起止行，便于引用回指。"""

    id: int = 0
    document_id: int = 0
    ordinal: int = 0
    heading: str = ""
    start_line: int = 1
    end_line: int = 1
    content: str = ""
    # P4 向量路：bge 归一化向量（list[float]，512 维）。None = 本库未启用向量路。
    # 用标准库类型（list[float]）而不是 numpy 数组，保持引擎零三方依赖的旧约束。
    embedding: list[float] | None = None


@dataclass
class SearchHit:
    """一条召回结果。"""

    document: str                # 来源文档路径
    text: str = ""              # 命中片段正文
    start_line: int = 1
    end_line: int = 1
    score: float = 0.0
    section: str = ""           # 所在标题
    # 查询信息覆盖率 ∈[0,1]：最好这块吃掉了 query 多少 IDF 质量。
    # 拒答门用它而不是 score —— BM25 的 score 随语料规模漂移（小库 IDF 塌向 0），
    # 绝对阈值会让"两块小笔记"这类库直接全部判成"库里没有"。
    confidence: float = 0.0


@dataclass
class Citation:
    """一条引用：[C#] -> 文件 + 行号区间。"""

    number: int
    document: str
    start_line: int
    end_line: int
    score: float = 0.0
