"""Frozen real-run grading remains stable without a model service."""

from pathlib import Path

from grade_chinese_temporal import grade


ROOT = Path(__file__).resolve().parent.parent


def test_frozen_chinese_run_grades_and_gate():
    rows, summary = grade(
        ROOT / "data/eval_scenarios/chinese_temporal_v1.json",
        ROOT / "data/eval_reports/chinese_temporal_raw.jsonl",
        ROOT / "data/eval_reports/chinese_temporal_grades_single_agent.json",
    )
    assert len(rows) == 40
    assert summary["groups"]["oracle_evidence"]["answerable_n"] == 16
    assert summary["groups"]["oracle_temporal_prompt"]["unknown_n"] == 4
    assert summary["hard_checks"] == {"run_errors": 0, "over_budget": 0,
                                      "missing_evidence": 0,
                                      "foreign_or_missing_memory": 0,
                                      "gold_field_leakage": 0}
    assert not summary["candidate_gate"]
