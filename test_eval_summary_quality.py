from eval_summary_quality import evaluate_case, load_cases, summarize


def test_summary_quality_evaluation_has_no_false_accepts():
    rows = [evaluate_case(case) for case in load_cases()]
    result = summarize(rows)
    assert result["cases"] == 6
    assert result["gate_accuracy"] == 1.0
    assert result["rollback_recall"] == 1.0
    assert result["false_accept_rate"] == 0.0
    assert result["reason_coverage"] == 1.0

