"""Focused checks for the development grading workflow."""

import csv
import json

import grade_locomo


def _row(index, category, condition, answer):
    return {
        "sample_id": "conv-test", "question_index": index,
        "category": category, "condition": condition,
        "question": "When?", "gold_answer": None if category == 5 else "May 2023",
        "evidence_ids": ["D1:1"], "answer": answer,
    }


def test_prepare_hides_condition_and_keeps_evidence(tmp_path, monkeypatch):
    rows = [
        _row(0, 2, "baseline", "I don't know."),
        _row(0, 2, "oracle_evidence", "2023 年 5 月"),
    ]
    monkeypatch.setattr(grade_locomo, "read_rows", lambda _: rows)
    monkeypatch.setattr(grade_locomo, "evidence_by_sample", lambda _: {
        "conv-test": {"D1:1": {
            "dia_id": "D1:1", "speaker": "A", "session_date": "1 May 2023",
            "text": "The event happened in May.",
        }}
    })
    output = tmp_path / "blind.jsonl"
    assert grade_locomo.prepare(tmp_path, tmp_path / "dataset.json", output) == (1, 1)
    item = json.loads(output.read_text(encoding="utf-8"))
    assert "condition" not in item
    assert item["evidence"][0]["speaker"] == "A"


def test_summary_separates_answerable_and_unanswerable(tmp_path, monkeypatch):
    rows = [
        _row(0, 2, "baseline", "I don't know."),
        _row(1, 5, "baseline", "I don't know."),
        _row(0, 2, "oracle_evidence", "2023 年 5 月"),
    ]
    monkeypatch.setattr(grade_locomo, "read_rows", lambda _: rows)
    labels_path = tmp_path / "labels.csv"
    with labels_path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=grade_locomo.GRADE_FIELDS)
        writer.writeheader()
        writer.writerow({
            "blind_id": grade_locomo.blind_id(rows[2]), "grade": "correct",
            "error_type": "", "reason": "matches gold",
        })
    summary = grade_locomo.summarize(tmp_path, labels_path)
    assert summary["groups"]["baseline"]["answerable_correct"] == 0
    assert summary["groups"]["baseline"]["category5_correct"] == 1
    assert summary["groups"]["oracle_evidence"]["answerable_correct"] == 1
