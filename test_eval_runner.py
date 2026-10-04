"""eval_runner 的 Wave 5 报告字段测试（不起模型服务）。

覆盖：
  - `_wave5_signals` 从 run_events 正确抽出引用/Skill/拒答/检索/失败工具信号；
  - `_failure_evidence` 只摘失败的工具观察且限条数；
  - `summarize` 把子项3 要求的字段都放进成绩单；
  - 判卷自检本身仍然通过（防回归）。
"""

import eval_runner


def _event(type_, **payload):
    return {"type": type_, "sequence": 1, "trace_id": "t", "run_id": "r",
            "payload": payload}


def test_wave5_signals_reads_citations_and_skills():
    result = {
        "run_events": [
            _event("skill_invoked", skill_id="files", version="1"),
            _event("rag_retrieved", query="读书", hit_count=2,
                   hits=[{"path": "读书笔记.md", "line": 3, "score": 0.9}]),
            _event("citation_emitted", path="读书笔记.md", line=3),
            _event("citation_emitted", path="计划.md", line=1),
        ]
    }
    sig = eval_runner._wave5_signals(result)
    assert sig["citation_count"] == 2
    assert sig["citation_sources"] == ["计划.md", "读书笔记.md"]
    assert sig["rag_query_count"] == 1
    assert sig["rag_top_hit"] == "读书笔记.md"
    assert sig["skill_count"] == 1
    assert sig["skills_used"] == ["files"]


def test_wave5_signals_counts_refusal_and_failed_tools():
    result = {
        "run_events": [
            _event("user_input_requested", question="哪一份？"),
            _event("observation_received", name="read_file", ok=False,
                   error_kind="permission", retryable=False, preview="路径超出允许范围"),
        ]
    }
    sig = eval_runner._wave5_signals(result)
    assert sig["refused_count"] == 1
    assert sig["failed_tool_count"] == 1


def test_wave5_signals_handles_empty_events():
    """没有 run_events 时（老路径/异常）不能崩，各计数为 0。"""
    sig = eval_runner._wave5_signals({})
    assert sig["citation_count"] == 0
    assert sig["skill_count"] == 0
    assert sig["rag_query_count"] == 0
    assert sig["citation_sources"] == []


def test_failure_evidence_captures_only_failures_and_respects_limit():
    result = {
        "run_events": [
            _event("observation_received", name="read_file", ok=True, preview="正常"),
            _event("observation_received", name="read_file", ok=False,
                   error_kind="path", preview="越权"),
            _event("observation_received", name="run_python", ok=False,
                   error_kind="timeout", preview="超时"),
        ]
    }
    ev = eval_runner._failure_evidence(result, limit=1)
    assert len(ev) == 1
    assert ev[0]["tool"] == "read_file"
    assert ev[0]["error_kind"] == "path"


def test_summarize_contains_wave5_fields():
    report = {
        "tasks": [
            {
                "id": "T2", "title": "读笔记", "skipped": None,
                "runs": [
                    {"ok": True, "mode_ok": True, "model_calls": 2, "wall_seconds": 3,
                     "tokens": 100, "citation_count": 2, "skill_count": 1,
                     "refused_count": 0, "rag_query_count": 1, "failed_tool_count": 0},
                    {"ok": False, "mode_ok": True, "model_calls": 3, "wall_seconds": 5,
                     "tokens": 120, "citation_count": 0, "skill_count": 1,
                     "refused_count": 1, "rag_query_count": 0, "failed_tool_count": 1,
                     "failure_evidence": [{"tool": "read_file", "error_kind": "path"}]},
                ],
            }
        ]
    }
    summary = eval_runner.summarize(report)
    # 子项3 要求的字段必须都在
    for key in ("任务成功率", "带引用的回答", "Skill触发", "拒答/反问",
                "走过检索的题", "失败工具调用", "平均token"):
        assert key in summary, f"成绩单缺字段：{key}"
    assert summary["带引用的回答"] == "1/2"
    assert summary["Skill触发"] == "2/2"
    assert summary["拒答/反问"] == "1/2"
    assert summary["走过检索的题"] == "1/2"
    assert summary["失败工具调用"] == 1
    assert summary["平均token"] == 110.0


def test_rag_metrics_returns_recall_mrr_and_baseline():
    metrics = eval_runner.rag_metrics(k=5)
    # 检索评测不该拖垮成绩单：要么给出指标，要么明确跳过
    if "RAG评测" in metrics:
        assert "跳过" in metrics["RAG评测"]
    else:
        assert metrics["RAG Recall@5"] >= 0.9
        assert metrics["RAG MRR"] >= 0.7
        assert metrics["no-RAG对照 Recall@5"] <= 0.1
        assert metrics["RAG增益(绝对)"] >= 0.8


def test_grade_self_test_still_passes():
    """判卷逻辑自检必须仍然全过（防本轮改动引入回归）。"""
    assert eval_runner.self_test() == 0
