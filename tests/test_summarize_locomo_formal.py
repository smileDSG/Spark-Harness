"""The formal summary keeps repeats paired by question and category 5 separate."""

import json

from eval_locomo_formal import build_manifest, planned_runs
from grade_locomo_formal import grade_id
from summarize_locomo_formal import summarize
from test_eval_locomo_formal import _samples


def test_summary_pairs_repeats_and_separates_abstention(tmp_path):
    manifest = build_manifest(_samples(), "a" * 64)
    plan = planned_runs(manifest)
    manifest_path = tmp_path / "manifest.json"
    raw_path = tmp_path / "raw.jsonl"
    grade_path = tmp_path / "grades.jsonl"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    rows, labels = [], []
    for run in plan:
        row = {**run, "evidence_ids": ["D1:1"],
               "retrieved_evidence_ids": ["D1:1"],
               "gold_ids_in_final_request": ["D1:1"],
               "model_tokens": 100, "seconds": 1.0,
               "request_count": 1, "within_budget": True}
        rows.append(row)
        grade = "correct" if run["condition"] == "oracle_evidence" else "wrong"
        labels.append({"grade_id": grade_id(row), "grade": grade,
                       "error_type": "", "source": "test"})
    raw_path.write_text("\n".join(map(json.dumps, rows)), encoding="utf-8")
    grade_path.write_text("\n".join(map(json.dumps, labels)), encoding="utf-8")
    report = summarize(raw_path, grade_path, manifest_path)
    assert report["groups"]["oracle_evidence"]["strict_rate"] == 1.0
    assert report["groups"]["baseline"]["category5_runs"] == 60
    assert report["paired_answerable"]["oracle_evidence"]["strict_difference_vs_baseline"] == 1.0
