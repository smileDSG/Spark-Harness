"""Validate and summarize source-grounded labels for non-day temporal answers."""

from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path


STATUSES = {
    "grounded", "justified_abstention", "relative_only", "overprecise",
    "contradicted", "missed_evidence",
}
ABSTENTIONS = {"i don't know.", "i don't know", "不知道。", "不知道"}
SOURCE_AUDIT_SHA256 = "4e75a7ba571c24dfbd6965ca887f3e7edcdf0a2ae745c92339a0c0c7b943f6b1"


def _read_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip()]


def review(audit_path: Path, annotations_path: Path) -> tuple[list[dict], dict]:
    if hashlib.sha256(audit_path.read_bytes()).hexdigest() != SOURCE_AUDIT_SHA256:
        raise ValueError("source audit differs from the reviewed Phase 40 artifact")
    audit_rows = [row for row in _read_jsonl(audit_path)
                  if row["support"] != "exact_day"]
    if len(audit_rows) != 20:
        raise ValueError("expected 20 non-day temporal questions")
    annotations = json.loads(annotations_path.read_text(encoding="utf-8"))
    keyed = {(row["sample_id"], row["question_index"]): row for row in annotations}
    expected = {(row["sample_id"], row["question_index"]) for row in audit_rows}
    if len(annotations) != 20 or len(keyed) != 20 or set(keyed) != expected:
        raise ValueError("annotations must cover 20 unique non-day questions")
    result = []
    for row in audit_rows:
        key = row["sample_id"], row["question_index"]
        annotation = keyed[key]
        if set(annotation["arms"]) != {"baseline", "candidate"}:
            raise ValueError(f"both arms required: {key}")
        arms = {}
        for arm in ("baseline", "candidate"):
            label = annotation["arms"][arm]
            status = label["status"]
            answer = row["arms"][arm]["answer"]
            quote = label["quote"]
            if status not in STATUSES or not quote or quote not in answer:
                raise ValueError(f"invalid status or unverified quote: {key} {arm}")
            abstained = answer.strip().lower() in ABSTENTIONS
            if (status in {"justified_abstention", "missed_evidence"}) != abstained:
                raise ValueError(f"abstention label disagrees with answer: {key} {arm}")
            if status == "justified_abstention" and row["support"] not in {
                    "insufficient", "bounded_only"}:
                raise ValueError(f"source supports a time answer: {key} {arm}")
            if not label["claimed_time"] or not label["reason"]:
                raise ValueError(f"missing claim or rationale: {key} {arm}")
            arms[arm] = {
                "answer": answer, "auto_grade": row["arms"][arm]["auto_grade"],
                "claimed_time": label["claimed_time"], "quote": quote,
                "status": status, "reason": label["reason"],
            }
        result.append({
            "sample_id": key[0], "question_index": key[1],
            "question": row["question"], "evidence_id": row["evidence_id"],
            "source_session_date": row["source_session_date"],
            "source_text": row["source_text"], "relative_expression": row["relative_expression"],
            "support": row["support"], "source_supported_time": row["source_supported_time"],
            "gold_status": row["gold_status"], "arms": arms,
        })
    summary = {
        "questions": len(result),
        "status_counts": {arm: dict(Counter(row["arms"][arm]["status"] for row in result))
                          for arm in ("baseline", "candidate")},
        "scope": "post hoc single-agent source-consistency labels; not accuracy or independent review",
    }
    return result, summary


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--audit", type=Path, required=True)
    parser.add_argument("--annotations", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--summary", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists() or args.summary.exists():
        parser.error("review output already exists")
    rows, summary = review(args.audit, args.annotations)
    args.output.write_text("\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n",
                           encoding="utf-8")
    args.summary.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
                            encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
