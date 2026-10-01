"""Development comparison keeps fixed question strata and paired arms."""

import json

from grade_locomo_temporal import repair_from_prior, summarize


def test_summary_uses_fixed_temporal_other_and_category5_strata(tmp_path):
    rows = []
    for arm in ("baseline", "candidate"):
        for index in range(60):
            category = 5 if index >= 50 else 2
            question = (f"When did event {index} happen?" if index < 28 else
                        f"What event {index} happened?")
            rows.append({
                "sample_id": "conv-test", "question_index": index, "arm": arm,
                "category": category, "question": question,
                "grade": "correct" if arm == "candidate" and index < 28 else "wrong",
                "source": "test", "model_tokens": 120 if arm == "candidate" else 100,
            })
    path = tmp_path / "grades.jsonl"
    path.write_text("\n".join(map(json.dumps, rows)), encoding="utf-8")
    report = summarize(path)
    assert report["groups"]["baseline"]["temporal"]["n"] == 28
    assert report["groups"]["candidate"]["other_answerable"]["n"] == 22
    assert report["groups"]["candidate"]["category5"]["n"] == 10
    assert report["temporal_correct_delta"] == 28
    assert report["token_increase"] == 0.2


def test_repair_marks_category5_substantive_answer_wrong(tmp_path):
    source = tmp_path / "initial.jsonl"
    prior = tmp_path / "prior.json"
    output = tmp_path / "repaired.jsonl"
    rows = [
        {"sample_id": "conv-test", "question_index": 1, "arm": "baseline",
         "category": 2, "grade": None, "reason": "JSON failed"},
        {"sample_id": "conv-test", "question_index": 2, "arm": "candidate",
         "category": 5, "grade": "partial", "reason": "unsupported claim"},
    ]
    source.write_text("\n".join(map(json.dumps, rows)), encoding="utf-8")
    prior.write_text(json.dumps({"cases": [{
        "sample_id": "conv-test", "question_index": 1,
        "condition": "oracle_evidence", "grade": "wrong", "error_type": "temporal",
    }]}), encoding="utf-8")
    repair_from_prior(source, prior, output)
    repaired = [json.loads(line) for line in output.read_text(encoding="utf-8").splitlines()]
    assert repaired[0]["grade"] == "wrong"
    assert repaired[0]["source"] == "prior_development_single_ai_fallback"
    assert repaired[1]["original_grade"] == "partial"
    assert repaired[1]["grade"] == "wrong"
