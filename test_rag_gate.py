"""拒答门与负例集（P0b）的验收测试。

三件事必须锁住：
  1. 门控真的在生效，且只看 top1、可一键关掉（gate=0 / config.RAG_GATE=0）；
  2. 负例集的 `absent_terms` 在当前语料里确实搜不到 —— 有人日后补了笔记，
     这条负例就该被自检判为失效并显式报错，而不是继续用来标定阈值；
  3. 标定器能跑通并给出可用的分布与阈值建议。
"""

import tempfile
from pathlib import Path

import config
from eval_rag_retrieval import evaluate_gating
from rag.service import RetrievalService
from rag_eval_negatives import NEG_SET, validate_negatives

DOC = "# 显存水位线\n\n端侧部署要盯的是显存水位线，超过阈值就得把上下文裁短。\n"


def _service(folder: str) -> RetrievalService:
    root = Path(folder) / "notes"
    root.mkdir(parents=True, exist_ok=True)
    (root / "稀有笔记.md").write_text(DOC, encoding="utf-8")
    return RetrievalService(root=str(root), db_path=Path(folder) / "s.db")


# ---------- 1. 门控行为 ----------


def test_gate_blocks_weak_hit_but_strong_passes():
    with tempfile.TemporaryDirectory() as folder:
        svc = _service(folder)
        try:
            hits = svc.search("显存水位线", top_k=3)
            assert hits, "语料里有答案，检索必须有命中"
            conf = hits[0].confidence
            assert 0.0 < conf <= 1.0, conf
            # 阈值高于 top1 置信度 → 判为"库里没有"；低于它 → 正常组装上下文
            # （小库里"完全覆盖 query"是可能的，conf=1.0，此时只能拿更大的阈值去挡）
            assert svc.build_context("显存水位线", gate=conf + 0.01) is None
            packed = svc.build_context("显存水位线", gate=max(0.0, conf - 0.01))
            assert packed and "显存水位线" in packed["packed"]
        finally:
            svc.close()


def test_gate_zero_disables_refusal():
    """gate=0 = 回到旧行为：只要有命中就往 prompt 里塞。"""
    with tempfile.TemporaryDirectory() as folder:
        svc = _service(folder)
        try:
            assert svc.build_context("显存水位线", gate=0.0) is not None
            assert svc.build_context("显存水位线", gate=1.0001) is None
        finally:
            svc.close()


def test_gate_constant_is_a_ratio_not_a_raw_score():
    """阈值必须是 0~1 的置信度。BM25 原始分数随语料规模漂移，不能当阈值用。"""
    assert isinstance(config.RAG_GATE, float)
    assert 0.0 < config.RAG_GATE < 1.0, config.RAG_GATE


def test_gate_survives_a_two_chunk_corpus():
    """守住这个坑：绝对分数门会在小库上误杀正确答案。

    实测过：2 个 chunk 的库里正确命中 top1 分数只有 4.08（小库 IDF 塌向 0），
    而按 279 块语料标定的分数阈值是 11.0 —— 等于新建库的人问什么都是"没找到"。
    换成与规模无关的置信度后，同一个命中必须照样通过默认门。
    """
    with tempfile.TemporaryDirectory() as folder:
        svc = _service(folder)
        try:
            hits = svc.search("显存水位线", top_k=3)
            assert hits and hits[0].score < 11.0, (
                "这条测试的前提是分数低于旧阈值；若前提变了请改判据")
            assert svc.build_context("显存水位线") is not None, "小库的正确命中不该被默认门拒掉"
        finally:
            svc.close()


# ---------- 2. 负例集自守护 ----------


def test_negative_set_is_valid_and_two_kinds_present():
    assert len(NEG_SET) >= 15
    assert {i["kind"] for i in NEG_SET} == {"off_domain", "near_miss"}
    assert validate_negatives() == []


def test_negative_set_detects_a_now_answerable_query():
    """负例集必须能被语料变化判废 —— 否则阈值是在对着"其实有答案"的题标定拒答。"""
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder) / "notes"
        root.mkdir()
        (root / "红烧肉.md").write_text(
            "# 红烧肉\n\n红烧肉怎么做才不腻：焯水去油，最后收汁。\n", encoding="utf-8"
        )
        problems = validate_negatives(root=root)
        assert any("红烧肉" in p for p in problems), problems


# ---------- 3. 标定器 ----------


def test_evaluate_gating_returns_actionable_output():
    result = evaluate_gating(top_k=8, k=5)
    assert result["正例数"] == 50 and result["负例数"] == len(NEG_SET)
    assert 0 < result["可答正例数"] <= 50
    assert "min" in result["正例top1分布"] and "max" in result["正例top1分布"]
    assert set(result["负例top1分布"]) == {"off_domain", "near_miss"}
    assert result["该阈值误拒率(可答)"] <= result["误拒预算"] + 1e-9, result
    assert 0.0 <= result["建议阈值"] <= 1.0, result["建议阈值"]
    # 阈值网格单调：阈值升高时误拒率不会下降
    grid = result["网格"]
    fr = [row["误拒率(可答)"] for row in grid]
    assert all(b >= a - 1e-9 for a, b in zip(fr, fr[1:])), grid


def test_calibrated_gate_matches_config_default():
    """标定结果与线上默认值不许悄悄分家：默认值变了，这里就会提醒重新标定。"""
    result = evaluate_gating(top_k=8, k=5)
    assert abs(result["建议阈值"] - config.RAG_GATE) < 0.01, (
        f"标定值 {result['建议阈值']} vs 生效值 {config.RAG_GATE} —— "
        "语料变过就重跑 --gate 并同步 config.RAG_GATE")
