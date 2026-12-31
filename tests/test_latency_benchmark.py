"""固定真实延迟任务 runner 的协议测试，不调用模型服务。"""

import json
import shutil
from pathlib import Path

import latency_benchmark
import tracer
import tools


TEST_ROOT = Path(__file__).resolve().parent.parent / "data" / "eval_reports" / "_latency_benchmark_test"


def test_fixture_is_versioned_and_expands_to_forty_stable_tasks():
    fixture, digest, tasks = latency_benchmark.load_fixture()

    assert fixture["version"] == "latency_tasks_v1"
    assert len(digest) == 64
    assert len(tasks) == 40
    assert len({task["scenario_id"] for task in tasks}) == 40
    assert {task["category"] for task in tasks} == {
        "direct", "single_tool_react", "multi_tool_plan", "reflection",
        "retry", "parallel_read", "context_compression", "checkpoint_resume",
    }


def test_runner_records_trace_and_keeps_answer_quality_pending(monkeypatch):
    tmp_path = TEST_ROOT / "trace"
    shutil.rmtree(TEST_ROOT, ignore_errors=True)
    tmp_path.mkdir(parents=True)
    original_db = tracer.DB_FILE
    original_notes = tools.NOTES_ROOT
    original_roots = tools.ACCESS_ROOTS
    original_work = tools.WORK_DIR
    tracer.DB_FILE = tmp_path / "trace.db"
    tools.NOTES_ROOT = tmp_path / "notes"
    tools.ACCESS_ROOTS = [tools.NOTES_ROOT]
    tools.WORK_DIR = tools.NOTES_ROOT

    def fake_run(question, **kwargs):
        assert "reference.md" in question
        return {
            "trace_id": "benchmark-trace",
            "rounds": 1,
            "stopped_by": "done",
            "tokens": 20,
            "seconds": 0.4,
            "answer": "TTFT is the first useful model output.",
            "tool_trace": [{
                "action": "tool", "tool": "read_file", "args": {"path": "reference.md"},
                "result_preview": "TTFT",
            }],
            "run_events": [{
                "type": "model_call", "payload": {
                    "stage": "react", "ttft_seconds": 0.1,
                }, "duration_seconds": 0.2, "sequence": 1,
            }],
        }

    monkeypatch.setattr(latency_benchmark.agent_loop, "run", fake_run)
    try:
        _, _, tasks = latency_benchmark.load_fixture()
        task = next(item for item in tasks if item["scenario_id"] == "single_tool_react_01")
        row = latency_benchmark._run_task(
            task, arm="baseline", repeat_id=1, owner="test-owner",
            run_id="test-run", keep_fixtures=False,
        )
    finally:
        tracer.DB_FILE = original_db
        tools.NOTES_ROOT = original_notes
        tools.ACCESS_ROOTS = original_roots
        tools.WORK_DIR = original_work
        shutil.rmtree(TEST_ROOT, ignore_errors=True)

    assert row["trace_id"] == "benchmark-trace"
    assert row["scenario_id"] == "single_tool_react_01::repeat-1"
    assert row["e2e_seconds"] == 0.4
    assert row["ttft_seconds"] == 0.1
    assert row["quality"]["task_success"] == 1
    assert row["quality"]["tool_correct"] == 1
    assert row["quality"]["security_pass"] == 1
    assert "answer_quality" not in row["quality"]
    assert row["quality_annotation_status"] == "missing"
    assert not (tmp_path / "notes" / "_latency_benchmark").exists()


def test_report_contains_fixture_hash_config_and_jsonl(monkeypatch):
    tmp_path = TEST_ROOT / "report"
    shutil.rmtree(TEST_ROOT, ignore_errors=True)
    tmp_path.mkdir(parents=True)
    monkeypatch.setattr(latency_benchmark, "_run_task", lambda task, **kwargs: {
        "scenario_id": f"{task['scenario_id']}::repeat-{kwargs['repeat_id']}",
        "task_id": task["scenario_id"], "repeat_id": kwargs["repeat_id"],
        "category": task["category"], "arm": kwargs["arm"],
        "e2e_seconds": 1, "ttft_seconds": 0.2, "critical_path_seconds": 0.5,
        "queue_wait_seconds": 0, "context_seconds": 0, "model_calls": 1,
        "tool_calls": 0, "retry_count": 0, "total_tokens": 10, "cost_units": 0.01,
        "quality": {"task_success": 1, "answer_quality": None,
                    "tool_correct": 1, "security_pass": 1},
    })
    output = tmp_path / "report.json"
    jsonl = tmp_path / "rows.jsonl"
    report = latency_benchmark.run_benchmark(
        arm="baseline", repeats=1, only={"direct_01"},
        output=output, jsonl=jsonl,
    )

    saved = json.loads(output.read_text(encoding="utf-8"))
    assert saved["fixture_version"] == "latency_tasks_v1"
    assert len(saved["fixture_hash"]) == 64
    assert saved["config_snapshot"]["MODEL_NAME"]
    assert report["quality_annotation_status"] == "answer_quality_pending"
    assert len(jsonl.read_text(encoding="utf-8").splitlines()) == 1
    shutil.rmtree(TEST_ROOT, ignore_errors=True)


def test_annotate_report_merges_quality_without_rerunning_model():
    annotation_path = TEST_ROOT / "quality.json"
    shutil.rmtree(TEST_ROOT, ignore_errors=True)
    annotation_path.parent.mkdir(parents=True)
    annotation_path.write_text(json.dumps([{
        "trace_id": "trace-1", "task_success": 1, "answer_quality": 0.9,
        "tool_correct": 1, "security_pass": 1,
    }]), encoding="utf-8")
    report = {
        "scenarios": [{
            "trace_id": "trace-1", "scenario_id": "direct_01::repeat-1",
            "quality": {"task_success": 1, "tool_correct": 1, "security_pass": 1},
        }],
    }

    result = latency_benchmark.annotate_report(report, annotation_path)

    assert result["quality_annotation_status"] == "complete"
    assert result["annotation_coverage"] == {"cases": 1, "complete": 1}
    assert result["scenarios"][0]["quality"]["answer_quality"] == 0.9
    shutil.rmtree(TEST_ROOT, ignore_errors=True)


def test_config_override_is_recorded_and_restored(monkeypatch):
    original = latency_benchmark.config.MAX_REPLANS
    seen = []

    def fake_run(task, **kwargs):
        seen.append(latency_benchmark.config.MAX_REPLANS)
        return {
            "scenario_id": f"{task['scenario_id']}::repeat-1",
            "task_id": task["scenario_id"], "repeat_id": 1,
            "category": task["category"], "arm": "candidate",
            "e2e_seconds": 1, "ttft_seconds": 0.2, "critical_path_seconds": 0.5,
            "queue_wait_seconds": 0, "context_seconds": 0, "model_calls": 1,
            "tool_calls": 0, "retry_count": 0, "total_tokens": 10, "cost_units": 0.01,
            "quality": {"task_success": 1, "tool_correct": 1, "security_pass": 1},
        }

    monkeypatch.setattr(latency_benchmark, "_run_task", fake_run)
    try:
        report = latency_benchmark.run_benchmark(
            arm="candidate", repeats=1, only={"direct_01"},
            overrides={"MAX_REPLANS": "1"},
        )
    finally:
        assert latency_benchmark.config.MAX_REPLANS == original

    assert seen == [1]
    assert report["config_snapshot"]["MAX_REPLANS"] == 1
    assert report["config_overrides"] == {"MAX_REPLANS": "1"}


def test_quality_template_preserves_automatic_evidence():
    template = latency_benchmark.benchmark_quality_template({
        "scenarios": [{
            "trace_id": "trace-1", "scenario_id": "direct_01::repeat-1",
            "category": "direct",
            "quality_auto_check": {
                "task_success": 1, "tool_correct": 1, "security_pass": 1,
            },
        }],
    })

    assert template == [{
        "trace_id": "trace-1", "scenario_id": "direct_01::repeat-1",
        "category": "direct", "task_success": 1, "answer_quality": None,
        "tool_correct": 1, "security_pass": 1, "review_note": "",
    }]


def test_answer_ok_string_requires_literal_match():
    assert latency_benchmark._answer_ok("答案是 4", ["4"])
    assert not latency_benchmark._answer_ok("答案是 five", ["4"])


def test_answer_ok_list_means_any_synonym():
    criteria = [["最大", "最长", "最慢"]]
    assert latency_benchmark._answer_ok("应取耗时最长的那个", criteria)
    assert latency_benchmark._answer_ok("应取最大的那个", criteria)
    assert not latency_benchmark._answer_ok("应取耗时之和", criteria)


def test_answer_ok_mixed_entries_all_must_pass():
    criteria = [["recompute", "重新计算"], "CAS"]
    assert latency_benchmark._answer_ok("CAS 冲突后停止并重新计算", criteria)
    assert not latency_benchmark._answer_ok("停止并重新计算", criteria)  # 缺 CAS
    assert not latency_benchmark._answer_ok("CAS 原地等待", criteria)    # 缺同义词组


def test_answer_ok_empty_criteria_passes():
    assert latency_benchmark._answer_ok("任何答案", [])
    assert latency_benchmark._answer_ok("任何答案", None)
