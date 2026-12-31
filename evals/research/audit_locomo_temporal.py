"""Source-check development temporal questions without calling a model."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path

from grade_locomo import evidence_by_sample
from grade_locomo_temporal import TEMPORAL_QUESTION, _rows, paired_rows


DATASET_SHA256 = "553cd5a15e25f2ceccc6ed185221eba645080c93e5b91087560a91aa5961f365"
GOLD_DAY = re.compile(r"\b(\d{1,2})\s+([A-Za-z]+),?\s+(\d{4})\b")


def event_day(session_date: str, expression: str) -> str:
    anchor = datetime.strptime(session_date.split(" on ", 1)[1], "%d %B, %Y").date()
    expression = expression.lower()
    if expression == "yesterday":
        return (anchor - timedelta(days=1)).isoformat()
    if expression == "last saturday":
        days_back = (anchor.weekday() - 5) % 7 or 7
        return (anchor - timedelta(days=days_back)).isoformat()
    raise ValueError(f"unsupported exact-day expression: {expression}")


def stated_gold_day(gold_answer: str) -> str:
    match = GOLD_DAY.search(gold_answer)
    if not match:
        raise ValueError(f"gold has no stated day: {gold_answer}")
    return datetime.strptime(" ".join(match.groups()), "%d %B %Y").date().isoformat()


def audit(report_dir: Path, candidate: Path, grades_path: Path,
          dataset: Path, annotations_path: Path) -> tuple[list[dict], dict]:
    dataset_hash = hashlib.sha256(dataset.read_bytes()).hexdigest()
    if dataset_hash != DATASET_SHA256:
        raise ValueError("LoCoMo dataset differs from the frozen development version")
    pairs = [pair for pair in paired_rows(report_dir, candidate)
             if pair["baseline"]["category"] != 5 and
             TEMPORAL_QUESTION.search(pair["baseline"]["question"])]
    if len(pairs) != 28:
        raise ValueError("expected 28 preregistered temporal questions")
    annotations = json.loads(annotations_path.read_text(encoding="utf-8"))
    by_key = {(item["sample_id"], item["question_index"]): item
              for item in annotations}
    if len(annotations) != 28 or len(by_key) != 28 or set(by_key) != {
            pair["key"] for pair in pairs}:
        raise ValueError("annotations must cover each temporal question once")
    grades = {(row["sample_id"], row["question_index"], row["arm"]): row
              for row in _rows(grades_path)}
    if len(grades) != 120:
        raise ValueError("expected 120 unique paired grades")
    turns = evidence_by_sample(dataset)
    rows = []
    for pair in pairs:
        key = pair["key"]
        item = by_key[key]
        old = pair["baseline"]
        evidence_id = item["evidence_id"]
        if evidence_id not in old["evidence_ids"]:
            raise ValueError(f"annotated source is not question evidence: {key}")
        source = turns[key[0]][evidence_id]
        expression = item["relative_expression"]
        if expression and expression.lower() not in source["text"].lower():
            raise ValueError(f"relative expression absent from source: {key}")
        if item["support"] not in {"exact_day", "range_or_month", "duration",
                                   "bounded_only", "insufficient"}:
            raise ValueError(f"unknown support type: {key}")
        expected = None
        source_checked = {}
        if item["support"] == "exact_day":
            expected = event_day(source["session_date"], expression)
            if item["source_supported_time"] != expected:
                raise ValueError(f"derived source day mismatch: {key}")
            gold_day = item["gold_day"]
            date.fromisoformat(gold_day)
            if item["gold_status"] == "matches_source" and stated_gold_day(
                    old["gold_answer"]) != gold_day:
                raise ValueError(f"annotated gold day differs from raw gold: {key}")
            if (gold_day == expected) != (item["gold_status"] == "matches_source"):
                raise ValueError(f"gold/source status mismatch: {key}")
            for arm in ("baseline", "candidate"):
                claim = item["answer_claims"][arm]
                answer = pair[arm]["answer"]
                if claim["event_day"] is None:
                    if answer.strip().lower() not in {"i don't know.", "i don't know",
                                                     "不知道。", "不知道"}:
                        raise ValueError(f"unquoted non-abstention: {key} {arm}")
                elif not claim["quote"] or claim["quote"] not in answer:
                    raise ValueError(f"answer claim quote not found: {key} {arm}")
                if claim["event_day"] is not None:
                    date.fromisoformat(claim["event_day"])
                source_checked[arm] = "correct" if claim["event_day"] == expected else "wrong"
        elif item["gold_status"] == "matches_source" and item["support"] == "insufficient":
            raise ValueError(f"unsupported source cannot confirm gold: {key}")
        rows.append({
            "sample_id": key[0], "question_index": key[1],
            "question": old["question"], "gold_answer": old["gold_answer"],
            "evidence_id": evidence_id, "source_session_date": source["session_date"],
            "source_speaker": source["speaker"], "source_text": source["text"],
            "relative_expression": expression, "support": item["support"],
            "source_supported_time": item["source_supported_time"],
            "gold_status": item["gold_status"], "note": item["note"],
            "derived_event_day": expected,
            "arms": {arm: {"answer": pair[arm]["answer"],
                           "auto_grade": grades[key + (arm,)]["grade"],
                           "answer_event_time": item.get("answer_claims", {}).get(arm, {}).get("event_day"),
                           "answer_event_quote": item.get("answer_claims", {}).get(arm, {}).get("quote"),
                           "source_checked_day_grade": source_checked.get(arm)}
                     for arm in ("baseline", "candidate")},
        })
    scored = [row for row in rows if row["support"] == "exact_day" and
              row["gold_status"] == "matches_source"]
    summary = {
        "dataset_sha256": dataset_hash,
        "temporal_questions": len(rows),
        "support_types": dict(Counter(row["support"] for row in rows)),
        "gold_statuses": dict(Counter(row["gold_status"] for row in rows)),
        "exact_day_gold_consistent_n": len(scored),
        "exact_day_source_checked": {
            arm: sum(row["arms"][arm]["source_checked_day_grade"] == "correct"
                     for row in scored) for arm in ("baseline", "candidate")},
        "scope": "single-agent source check of exact-day subset; not independent grading",
    }
    return rows, summary


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--annotations", type=Path, required=True)
    parser.add_argument("--reports", type=Path, default=Path("data/eval_reports"))
    parser.add_argument("--candidate", type=Path, required=True)
    parser.add_argument("--grades", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--summary", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists() or args.summary.exists():
        parser.error("audit output already exists")
    rows, summary = audit(args.reports, args.candidate, args.grades,
                          args.dataset, args.annotations)
    args.output.write_text("\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n",
                           encoding="utf-8")
    args.summary.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
                            encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
