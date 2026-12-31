"""循环稳定性固定轨迹与真实 Trace 摘要回归。"""

from eval_loop_stability import evaluate_trace, run_evaluation, run_real_trace_evaluation


def test_fixed_loop_stability_trajectories_match_expected_classifications():
    result = run_evaluation()

    assert result["cases"] == 5
    assert result["matched"] == 5
    assert result["threshold_calibration"] == "not_claimed"
    assert all(row["classification_match"] for row in result["rows"])


def test_real_trace_summary_keeps_signals_and_review_slots_without_raw_content():
    row = evaluate_trace({
        "id": "trace-real-1",
        "session_id": "session-1",
        "question": "读取内部资料并判断是否完成",
        "rounds": 3,
        "stopped_by": "loop_replan",
        "events": [
            {
                "sequence": 3, "event": "action_requested", "action_id": "a-1",
                "tool": "read_file", "round": 1,
            },
            {
                "sequence": 6, "event": "progress_evaluated", "action_id": "a-1",
                "tool": "read_file", "classification": "no_progress", "decision": "replan",
                "streak": 2, "round": 1,
            },
            {
                "sequence": 7, "event": "loop_decision", "action_id": "a-1",
                "tool": "read_file", "classification": "no_progress", "decision": "replan",
                "streak": 2, "round": 1,
            },
        ],
    }, {
        "expected_outcome": "replan",
        "false_positive": False,
        "false_negative": False,
        "review_status": "reviewed",
        "review_note": "达到无进展窗口后停止",
    })

    assert row["signal_status"] == "observed"
    assert row["classifications"] == ["no_progress", "no_progress"]
    assert row["decisions"] == ["replan", "replan"]
    assert row["streaks"] == [2, 2]
    assert row["annotations"]["review_status"] == "reviewed"
    assert "内部资料" in row["question_preview"]
    assert "raw" not in row


def test_real_trace_without_progress_signal_is_reviewable(monkeypatch):
    monkeypatch.setattr("eval_loop_stability.trace_store.list_traces", lambda limit: [
        {"id": "trace-old"},
    ])
    monkeypatch.setattr("eval_loop_stability.trace_store.get_trace", lambda trace_id: {
        "id": trace_id,
        "session_id": "session-old",
        "question": "旧运行",
        "rounds": 1,
        "stopped_by": "done",
        "events": [{
            "sequence": 2, "event": "action_requested", "action_id": "a-old",
            "tool": "read_file", "round": 1,
        }],
    })

    result = run_real_trace_evaluation(limit=1)

    assert result["cases"] == 1
    assert result["signal_observed"] == 0
    assert result["needs_review"] == 1
    assert result["threshold_calibration"] == "not_claimed"
    assert result["rows"][0]["signal_status"] == "missing_signal"
    assert result["rows"][0]["annotations"]["review_status"] == "unreviewed"


if __name__ == "__main__":
    test_fixed_loop_stability_trajectories_match_expected_classifications()
    print("loop stability evaluation tests passed")
