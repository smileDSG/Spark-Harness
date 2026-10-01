"""Oracle audit validates frozen pairings and structured diagnoses."""

import json

import pytest

import audit_locomo_oracle as oracle
from grade_locomo_formal import grade_id


def test_parse_requires_three_valid_repeat_diagnoses():
    diagnosis = {"evidence_support": "supported", "support_reason": "quote",
                 "repeats": [{"repeat": i, "primary_error": "wrong_abstention",
                              "grade_review": "agree", "reason": "refused"}
                             for i in range(3)]}
    assert oracle._parse(json.dumps(diagnosis))["evidence_support"] == "supported"
    diagnosis["repeats"].pop()
    with pytest.raises(ValueError, match="three repeats"):
        oracle._parse(json.dumps(diagnosis))
    diagnosis["repeats"].append({"repeat": 2, "primary_error": "novel_label",
                                 "grade_review": "maybe", "reason": "ambiguous"})
    normalized = oracle._parse(json.dumps(diagnosis))["repeats"][2]
    assert normalized["primary_error"] == "other"
    assert normalized["raw_primary_error"] == "novel_label"
    assert normalized["grade_review"] == "uncertain"


def test_load_questions_checks_all_oracle_evidence(monkeypatch, tmp_path):
    rows, grades = [], []
    for question_index in range(80):
        for repeat in range(3):
            row = {"manifest_id": str(question_index), "sample_id": "conv-41",
                   "question_index": question_index, "category": 1,
                   "condition": "oracle_evidence", "repeat": repeat,
                   "question": "Question?", "gold_answer": "Gold",
                   "evidence_ids": ["D1:1"], "gold_ids_in_final_request": ["D1:1"],
                   "answer": "I don't know."}
            rows.append(row)
            grades.append({"grade_id": grade_id(row), "grade": "wrong"})
    for condition in ("baseline", "lexical_retrieval", "retrieval_v2"):
        for question_index in range(80):
            for repeat in range(3):
                row = {"manifest_id": str(question_index), "sample_id": "conv-41",
                       "question_index": question_index, "category": 1,
                       "condition": condition, "repeat": repeat}
                rows.append(row)
                grades.append({"grade_id": grade_id(row), "grade": "wrong"})
    for condition in ("baseline", "oracle_evidence", "lexical_retrieval", "retrieval_v2"):
        for question_index in range(20):
            for repeat in range(3):
                row = {"manifest_id": f"category5-{question_index}",
                       "sample_id": "conv-41", "question_index": question_index,
                       "category": 5, "condition": condition, "repeat": repeat}
                rows.append(row)
                grades.append({"grade_id": grade_id(row), "grade": "correct"})
    raw_path, grade_path = tmp_path / "raw.jsonl", tmp_path / "grades.jsonl"
    raw_path.write_text("\n".join(map(json.dumps, rows)), encoding="utf-8")
    grade_path.write_text("\n".join(map(json.dumps, grades)), encoding="utf-8")
    monkeypatch.setattr(oracle, "load_samples", lambda _: [{"sample_id": "conv-41"}])
    monkeypatch.setattr(oracle, "conversation_turns", lambda _: [{
        "dia_id": "D1:1", "speaker": "Alex", "session_date": "2023-01-01", "text": "Gold"}])
    questions = oracle._load_questions(raw_path, grade_path, tmp_path / "dataset.json")
    assert len(questions) == 80
    assert len(questions[0]["repeats"]) == 3
    rows[0]["gold_ids_in_final_request"] = []
    raw_path.write_text("\n".join(map(json.dumps, rows)), encoding="utf-8")
    with pytest.raises(ValueError, match="not in final request"):
        oracle._load_questions(raw_path, grade_path, tmp_path / "dataset.json")
