"""延迟 Trace 回放协议和质量护栏测试。"""

import copy
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import tracer
from eval_latency_trace import (
    build_real_report,
    build_synthetic_report,
    compare_reports,
    quality_annotation_template,
    run_self_test,
)


def test_fixed_latency_replay_covers_all_scenarios_and_passes_guards():
    result = run_self_test()
    comparison = result["comparison"]
    assert comparison["scenario_count"] == 8
    assert comparison["passed"] is True
    assert comparison["performance_guard"]["passed"] is True
    assert comparison["quality_guard"]["passed"] is True
    assert comparison["cost_guard"]["passed"] is True
    assert comparison["threshold_calibration"] == "not_claimed"


def test_quality_guard_rejects_a_faster_but_less_safe_candidate():
    baseline = build_synthetic_report("baseline")
    candidate = build_synthetic_report("candidate")
    candidate = copy.deepcopy(candidate)
    candidate["scenarios"][0]["quality"]["security_pass"] = 0
    result = compare_reports(baseline, candidate)

    assert result["performance_guard"]["passed"] is True
    assert result["quality_guard"]["passed"] is False
    assert result["quality_guard"]["regressions"] == ["security_pass"]
    assert result["passed"] is False


def test_quality_guard_rejects_invalid_annotation_values():
    baseline = build_synthetic_report("baseline")
    candidate = copy.deepcopy(build_synthetic_report("candidate"))
    candidate["scenarios"][0]["quality"]["answer_quality"] = "not-a-score"
    result = compare_reports(baseline, candidate)

    assert result["quality_guard"]["passed"] is False
    assert result["quality_guard"]["invalid_fields"] == ["answer_quality"]
    assert result["passed"] is False


def test_performance_guard_rejects_missing_ttft_without_crashing():
    baseline = build_synthetic_report("baseline")
    candidate = copy.deepcopy(build_synthetic_report("candidate"))
    for row in candidate["scenarios"]:
        row["ttft_seconds"] = None
    result = compare_reports(baseline, candidate)

    assert result["performance_guard"]["passed"] is False
    assert result["performance_guard"]["missing_fields"] == ["ttft_seconds"]
    assert result["passed"] is False


def test_real_trace_export_uses_trace_metrics_and_requires_quality_annotations():
    original_db = tracer.DB_FILE
    with TemporaryDirectory() as temp_dir:
        tracer.DB_FILE = Path(temp_dir) / "trace.db"
        annotations = Path(temp_dir) / "quality.json"
        annotations.write_text(json.dumps([{
            "trace_id": "real-trace", "scenario_id": "direct",
            "category": "direct", "task_success": 1, "answer_quality": 1.0,
            "tool_correct": 1, "security_pass": 1,
        }]), encoding="utf-8")
        try:
            tracer.record_trace("session-real", "真实请求", {
                "trace_id": "real-trace", "rounds": 1, "stopped_by": "done",
                "tokens": 20, "seconds": 0.7, "queue_wait_seconds": 0.05,
                "answer": "完成", "context_packs": [{"context_build_seconds": 0.1}],
                "run_events": [
                    {"type": "model_call", "payload": {
                        "stage": "direct", "ttft_seconds": 0.2,
                    }, "duration_seconds": 0.4, "tokens": 15, "sequence": 1},
                    {"type": "observation_received", "payload": {
                        "name": "read_file", "operation_id": "op-1", "attempt": 1,
                    }, "duration_seconds": 0.25, "sequence": 2},
                ],
            }, owner="alice")
            report = build_real_report(
                "baseline", owner="alice", trace_ids=["real-trace"],
                annotations_path=annotations,
            )
            unlabelled = build_real_report(
                "candidate", owner="alice", trace_ids=["real-trace"],
            )
            unlabelled["scenarios"][0]["scenario_id"] = "direct"
        finally:
            tracer.DB_FILE = original_db

    row = report["scenarios"][0]
    assert report["source"] == "traces"
    assert report["annotation_coverage"] == {"cases": 1, "complete": 1}
    assert row["scenario_id"] == "direct"
    assert row["e2e_seconds"] == 0.7
    assert row["ttft_seconds"] == 0.2
    assert row["model_calls"] == 1
    assert row["tool_calls"] == 1
    assert row["quality_annotation_status"] == "complete"
    assert unlabelled["scenarios"][0]["quality"] == {}
    comparison = compare_reports(report, unlabelled)
    assert comparison["quality_guard"]["passed"] is False
    assert comparison["quality_guard"]["missing_fields"] == [
        "answer_quality", "security_pass", "task_success", "tool_correct",
    ]
    template = quality_annotation_template(unlabelled)
    assert template[0]["trace_id"] == "real-trace"
    assert template[0]["task_success"] is None


if __name__ == "__main__":
    test_fixed_latency_replay_covers_all_scenarios_and_passes_guards()
    test_quality_guard_rejects_a_faster_but_less_safe_candidate()
    test_quality_guard_rejects_invalid_annotation_values()
    test_performance_guard_rejects_missing_ttft_without_crashing()
    test_real_trace_export_uses_trace_metrics_and_requires_quality_annotations()
    print("latency trace evaluation tests passed")
