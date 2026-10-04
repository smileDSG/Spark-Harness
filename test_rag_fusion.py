"""RRF 融合与短语路的单元测试（不依赖真实索引，用构造的 SearchHit）。"""

from rag.fusion import DEFAULT_RRF_K, explain_rrf, hybrid_search, rrf_fuse
from rag.models import SearchHit


def _hit(doc, line, score=0.5, text="内容"):
    return SearchHit(
        document=doc, text=text, start_line=line, end_line=line + 1,
        score=score, section="标题",
    )


def test_rrf_fuses_single_list_preserving_order():
    """只有一路时，RRF 不应打乱原有顺序。"""
    a = [_hit("a.md", 1), _hit("b.md", 2), _hit("c.md", 3)]
    out = rrf_fuse([a], top_k=3)
    assert [h.document for h in out] == ["a.md", "b.md", "c.md"]


def test_rrf_rewards_agreement_between_retrievers():
    """两路都把某文档排前面 → 融合后应显著靠前（这是 RRF 的核心价值）。"""
    a = [_hit("both.md", 1), _hit("a.md", 2)]
    b = [_hit("both.md", 1), _hit("b.md", 2)]
    out = rrf_fuse([a, b], top_k=3)
    assert out[0].document == "both.md"


def test_rrf_single_rank_beats_one_high_rank():
    """两个文档：一方排第 1，另一方排第 2 —— 融合后名次取决于两路名次之和。"""
    a = [_hit("x.md", 1), _hit("y.md", 2)]
    b = [_hit("y.md", 1), _hit("x.md", 2)]
    # 名次相同则同分，按插入顺序稳定
    out = rrf_fuse([a, b], top_k=2)
    assert len(out) == 2
    assert abs(out[0].score - out[1].score) < 1e-9


def test_rrf_merges_same_chunk_from_both_lists():
    """同一 (文档, 行) 在两路都出现时只出现一次（融合而非拼接）。"""
    a = [_hit("a.md", 1)]
    b = [_hit("a.md", 1), _hit("b.md", 2)]
    out = rrf_fuse([a, b], top_k=5)
    keys = [(h.document, h.start_line) for h in out]
    assert len(keys) == len(set(keys)), "同一 chunk 不应重复"
    assert ("a.md", 1) in keys and ("b.md", 2) in keys


def test_rrf_respects_same_file_max():
    """单文件最多贡献若干块，防止单文件垄断。"""
    a = [_hit("big.md", i) for i in range(1, 6)]
    out = rrf_fuse([a], top_k=10, same_file_max=2)
    assert len([h for h in out if h.document == "big.md"]) == 2


def test_rrf_weights_affect_contribution():
    """权重应真正影响融合分。

    算术依据（k=60）：
      a.md 两路都出现（名次 1、2）→ 1/61 + 1/62 ≈ 0.03252
      b.md 只在第二路（名次 1）    → 1/61          ≈ 0.01639
    所以等权时 a.md 已在前面；给 a 更大权重只会让优势更大，
    反过来给 b 更大权重才可能翻转 —— 这里断言后者，验证权重真的生效。
    """
    a = [_hit("a.md", 1)]
    b = [_hit("b.md", 1), _hit("a.md", 2)]
    out_equal = rrf_fuse([a, b], top_k=2)
    out_heavy_b = rrf_fuse([a, b], top_k=2, weights=[0.2, 1.0])

    # 等权：两路都出现的 a.md 融合分更高
    assert out_equal[0].document == "a.md"
    # 压低 a 的权重后，只出现在一路的 b.md 反超 —— 证明权重确实参与打分
    assert out_heavy_b[0].document == "b.md"


def test_rrf_empty_inputs_return_empty():
    assert rrf_fuse([]) == []
    assert rrf_fuse([[]]) == []


def test_explain_rrf_is_readable():
    lines = explain_rrf([[_hit("a.md", 1)]], k=60)
    assert any("RRF" in line for line in lines)


def test_hybrid_search_handles_retriever_without_top_k():
    """兼容不接受 top_k 参数的检索器签名。"""

    def no_topk(store, query):
        return [_hit("a.md", 1)]

    def with_topk(store, query, *, top_k=8):
        return [_hit("b.md", 1)]

    out = hybrid_search(None, "q", retrievers=[no_topk, with_topk], top_k=2)
    assert len(out) == 2


def test_hybrid_survives_failing_retriever():
    """某一路检索器抛异常时，不应让整次检索崩掉（返回其余路结果）。"""

    def boom(store, query, *, top_k=8):
        raise RuntimeError("retriever down")

    def good(store, query, *, top_k=8):
        return [_hit("a.md", 1)]

    out = hybrid_search(None, "q", retrievers=[boom, good], top_k=2)
    assert [h.document for h in out] == ["a.md"]


def test_default_rrf_k_is_standard_value():
    assert DEFAULT_RRF_K == 60
