"""Check deterministic grading boundaries and invalid judge responses."""

import json

import pytest

import grade_locomo_formal as grading


def test_abstention_and_runtime_errors_do_not_call_judge(monkeypatch):
    monkeypatch.setattr(grading.model_client, "chat", lambda *args: pytest.fail("unexpected judge call"))
    row = {"category": 1, "answer": "I don't know.", "evidence_ids": []}
    assert grading.judge(row, {})["grade"] == "wrong"
    row["category"] = 5
    assert grading.judge(row, {})["grade"] == "correct"
    row["error"] = "ModelError: failed"
    assert grading.judge(row, {})["error_type"] == "runtime_error"


def test_semantic_judge_receives_blinded_question_and_evidence(monkeypatch):
    seen = []
    monkeypatch.setattr(grading.model_client, "chat", lambda messages: (
        seen.append(messages) or {"text": '{"grade":"partial","error_type":"missing_fact","reason":"one fact"}',
                                  "tokens": 42}))
    row = {"category": 1, "question": "What?", "gold_answer": "A and B",
           "answer": "A", "evidence_ids": ["D1:1"], "condition": "oracle_evidence"}
    turns = {"D1:1": {"speaker": "Alex", "session_date": "2023-01-01", "text": "A and B"}}
    result = grading.judge(row, turns)
    assert result["grade"] == "partial"
    assert result["judge_tokens"] == 42
    assert "oracle_evidence" not in seen[0][1]["content"]
    with pytest.raises(ValueError, match="invalid grade"):
        grading._parse_grade('{"grade":"maybe"}')


def test_grading_resume_keeps_completed_prefix(tmp_path, monkeypatch):
    rows = [{"manifest_id": f"m{i}", "sample_id": "conv-41", "question_index": i,
             "repeat": 0, "condition": "baseline", "category": 1,
             "question": f"Q{i}", "gold_answer": "Known", "answer": "I don't know.",
             "evidence_ids": []} for i in range(3)]
    raw = tmp_path / "raw.jsonl"
    raw.write_text("\n".join(json.dumps(row) for row in rows), encoding="utf-8")
    manifest = tmp_path / "manifest.json"
    manifest.write_text("{}", encoding="utf-8")
    output = tmp_path / "grades.jsonl"
    monkeypatch.setattr(grading, "planned_runs", lambda _: [{
        key: row[key] for key in ("manifest_id", "sample_id", "question_index",
                              "repeat", "condition", "category")
    } for row in rows])
    monkeypatch.setattr(grading, "load_samples", lambda _: [])
    first = {"grade_id": grading.grade_id(rows[0]), "manifest_id": "m0",
             "sample_id": "conv-41", "question_index": 0, "repeat": 0,
             "condition": "baseline", "grade": "wrong", "source": "exact_abstention_rule"}
    output.write_text(json.dumps(first) + "\n", encoding="utf-8")
    grading.run_grading(raw, manifest, tmp_path / "dataset.json", output, resume=True)
    grades = [json.loads(line) for line in output.read_text(encoding="utf-8").splitlines()]
    assert len(grades) == 3
    assert grades[0] == first
    grades[0]["grade_id"] = "wrong"
    output.write_text("\n".join(json.dumps(row) for row in grades), encoding="utf-8")
    with pytest.raises(ValueError, match="diverges"):
        grading.run_grading(raw, manifest, tmp_path / "dataset.json", output, resume=True)
