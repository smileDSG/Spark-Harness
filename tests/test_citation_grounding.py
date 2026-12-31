# -*- coding: utf-8 -*-
"""引用对齐审计（P0.5）的单元测试。

不依赖模型、不依赖索引：直接喂 SearchHit / Citation 构造检索结果，
这样"模型举了出处但话不落在这份素材上"这种关键失败模式可以被确定性地测出来。
"""

from citation_grounding import (
    GROUNDED_OVERLAP, audit, overlap, parse_citations,
)
from rag.models import Citation, SearchHit

CHUNK = "端侧部署要盯的是显存水位线，超过阈值就得把上下文裁短。"
DOC = "notes/计划.md"


def _round(query="显存水位线", number=1, document=DOC, start_line=10, end_line=14):
    hit = SearchHit(document=document, text=CHUNK, start_line=start_line,
                    end_line=end_line, score=31.5, section="端侧模型比赛计划")
    cit = Citation(number=number, document=document, start_line=start_line,
                   end_line=end_line, score=31.5)
    return (query, [hit], [cit])


# ---------- 标记解析 ----------


def test_parse_citations_collects_markers_and_sentences():
    answer = "显存水位线超过阈值就要裁短上下文[C1]。另一件事跟笔记无关[C2]。"
    parsed = parse_citations(answer)
    assert sorted(parsed) == [1, 2]
    assert "水位线" in parsed[1][0]
    assert "[C1]" not in parsed[1][0]


def test_parse_citations_handles_no_marker():
    assert parse_citations("笔记里说要看显存水位线。") == {}


# ---------- 覆盖率 ----------


def test_overlap_is_high_for_paraphrase_of_the_chunk():
    assert overlap("端侧部署要盯显存水位线", CHUNK) >= GROUNDED_OVERLAP


def test_overlap_is_low_for_unrelated_sentence():
    assert overlap("周末带孩子去公园爬山比较合适", CHUNK) < GROUNDED_OVERLAP


def test_overlap_of_empty_sentence_is_zero():
    assert overlap("", CHUNK) == 0.0


# ---------- 审计：三种必须分得清的情况 ----------


def test_grounded_citation_counts():
    result = audit("端侧部署要盯显存水位线，超阈值就裁短上下文[C1]。", [_round()])
    assert result["cited_count"] == 1
    assert result["grounded_count"] == 1
    assert result["citation_grounded_rate"] == 1.0
    assert result["grounded"][0]["path"] == DOC
    assert result["grounded"][0]["heading"] == "端侧模型比赛计划"


def test_fabricated_citation_is_flagged_unsupported():
    """举了真出处、说的是笔记里没有的事 —— 这才是幻觉信号，旧判据看不见。"""
    answer = "比赛报名费是三千八百元，需要在十个工作日内汇给组委会[C1]。"
    result = audit(answer, [_round()])
    assert result["cited_count"] == 1
    assert result["unsupported_count"] == 1
    assert result["grounded_count"] == 0
    assert result["citation_grounded_rate"] == 0.0


def test_mention_without_marker_is_not_counted_as_citation():
    """旧实现把"文件名出现在回答里"当引用；新判据必须不算它。

    这条就是 citation_count 以前虚高的原因：模型抄一句文件名即被记为引用。
    """
    result = audit("看过 notes/计划.md 了，里面写了端侧方案。", [_round()])
    assert result["cited_count"] == 0
    assert result["citation_grounded_rate"] == 0.0
    assert result["mentioned_only_count"] == 1     # 只作为"被提及"记录


def test_unknown_marker_is_ambiguous_not_grounded():
    result = audit("这句话引了一个不存在的出处[C9]。", [_round()])
    assert result["cited_count"] == 1
    assert result["ambiguous_count"] == 1
    assert result["grounded_count"] == 0 and result["unsupported_count"] == 0


def test_multi_round_same_number_is_ambiguous():
    """编号是每次检索各自从 1 开始的，多轮时 [C1] 无法归属 —— 必须暴露而不是硬猜。"""
    rounds = [_round(query="问题甲"), _round(query="问题乙", document="notes/其他.md")]
    result = audit("综合两个笔记的结论看要盯显存水位线[C1]。", rounds)
    assert result["ambiguous_count"] == 1
    assert result["grounded_count"] == 0
    assert result["retrieval_rounds"] == 2


def test_empty_answer_and_empty_log_are_safe():
    result = audit("", [])
    assert result["cited_count"] == 0 and result["citation_grounded_rate"] == 0.0
