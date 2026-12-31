"""Frozen Chinese scenarios and result-prefix checks require no model server."""

import json
from pathlib import Path

import pytest

from eval_chinese_temporal import completed_prefix, planned_runs, validate_dataset


DATASET = Path(__file__).resolve().parent.parent / "data/eval_scenarios/chinese_temporal_v1.json"


def test_dataset_and_plan_are_complete():
    samples = validate_dataset(DATASET)
    runs = planned_runs(samples)
    assert len(samples) == 4
    assert len(runs) == 40
    assert sum(qa["category"] == 5 for sample in samples for qa in sample["qa"]) == 4
    assert {item["condition"] for item in runs} == {
        "oracle_evidence", "oracle_temporal_prompt"}


def test_result_prefix_rejects_wrong_condition(tmp_path):
    runs = planned_runs(validate_dataset(DATASET))
    output = tmp_path / "result.jsonl"
    output.write_text(json.dumps({**runs[0], "answer": "x"}) + "\n", encoding="utf-8")
    assert completed_prefix(output, runs) == 1
    output.write_text(json.dumps({**runs[0], "condition": "baseline"}) + "\n",
                      encoding="utf-8")
    with pytest.raises(ValueError, match="diverges"):
        completed_prefix(output, runs)
