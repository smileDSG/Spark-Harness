"""Guard the non-day temporal labels against unsupported or drifting quotes."""

import json

import pytest

import grade_locomo_temporal_granularity as granularity
from grade_locomo_temporal_granularity import review


def _fixture(tmp_path, status="grounded", answer="It happened in June 2023.",
             quote="June 2023", support="range_or_month"):
    audit = tmp_path / "audit.jsonl"
    annotations = tmp_path / "annotations.json"
    rows = []
    labels = []
    for index in range(20):
        rows.append({"sample_id": "conv-test", "question_index": index,
                     "support": support, "question": "When?", "evidence_id": "D1:1",
                     "source_session_date": "1 May 2023", "source_text": "next month",
                     "relative_expression": "next month", "source_supported_time": "2023-06",
                     "gold_status": "matches_source", "arms": {
                         arm: {"answer": answer, "auto_grade": "correct"}
                         for arm in ("baseline", "candidate")}})
        labels.append({"sample_id": "conv-test", "question_index": index,
                       "arms": {arm: {"claimed_time": "2023-06", "quote": quote,
                                      "status": status, "reason": "source supports June"}
                                for arm in ("baseline", "candidate")}})
    audit.write_text("\n".join(map(json.dumps, rows)), encoding="utf-8")
    annotations.write_text(json.dumps(labels), encoding="utf-8")
    return audit, annotations


def test_review_covers_both_arms_and_counts_statuses(tmp_path, monkeypatch):
    audit, labels = _fixture(tmp_path)
    monkeypatch.setattr(granularity, "SOURCE_AUDIT_SHA256", granularity.hashlib.sha256(
        audit.read_bytes()).hexdigest())
    rows, summary = review(audit, labels)
    assert len(rows) == 20
    assert summary["status_counts"]["baseline"] == {"grounded": 20}


def test_review_rejects_quote_not_in_answer(tmp_path, monkeypatch):
    audit, labels = _fixture(tmp_path, quote="July 2023")
    monkeypatch.setattr(granularity, "SOURCE_AUDIT_SHA256", granularity.hashlib.sha256(
        audit.read_bytes()).hexdigest())
    with pytest.raises(ValueError, match="unverified quote"):
        review(audit, labels)


def test_review_rejects_grounded_abstention(tmp_path, monkeypatch):
    audit, labels = _fixture(tmp_path, answer="I don't know.", quote="I don't know.")
    monkeypatch.setattr(granularity, "SOURCE_AUDIT_SHA256", granularity.hashlib.sha256(
        audit.read_bytes()).hexdigest())
    with pytest.raises(ValueError, match="abstention label"):
        review(audit, labels)


def test_review_rejects_changed_source_audit(tmp_path):
    audit, labels = _fixture(tmp_path)
    with pytest.raises(ValueError, match="source audit differs"):
        review(audit, labels)
