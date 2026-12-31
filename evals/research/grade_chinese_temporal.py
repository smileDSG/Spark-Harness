"""Validate single-agent labels against frozen raw Chinese temporal runs."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import statistics
from collections import Counter
from pathlib import Path

from eval_chinese_temporal import CONDITIONS, planned_runs, validate_dataset


RAW_SHA256 = "a9ee177c88cbb9ac7bfaaf13a56b3641ffe2e5e87c85fd81fe824182ff89a07a"
VALID_GRADES = {"correct", "partial", "wrong"}


def grade(dataset: Path, raw: Path, labels: Path) -> tuple[list[dict], dict]:
    if hashlib.sha256(raw.read_bytes()).hexdigest() != RAW_SHA256:
        raise ValueError("raw results differ from the frozen model run")
    samples = validate_dataset(dataset)
    plan = planned_runs(samples)
    raw_rows = [json.loads(line) for line in raw.read_text(encoding="utf-8").splitlines()]
    if len(raw_rows) != 40:
        raise ValueError("expected 40 model runs")
    by_id = {sample["sample_id"]: sample for sample in samples}
    annotations = json.loads(labels.read_text(encoding="utf-8"))
    keyed = {(item["sample_id"], item["question_index"]): item for item in annotations}
    if len(annotations) != 20 or len(keyed) != 20:
        raise ValueError("expected 20 unique graded questions")
    graded = []
    for expected, row in zip(plan, raw_rows, strict=True):
        if any(row.get(key) != value for key, value in expected.items()):
            raise ValueError("model row differs from frozen run plan")
        qa = by_id[row["sample_id"]]["qa"][row["question_index"]]
        annotation = keyed.get((row["sample_id"], row["question_index"]))
        if annotation is None or set(annotation["arms"]) != set(CONDITIONS):
            raise ValueError("missing paired annotation")
        label = annotation["arms"][row["condition"]]
        if (label["grade"] not in VALID_GRADES or not label["quote"] or
                label["quote"] not in row["answer"] or not label["reason"]):
            raise ValueError("invalid grade or answer quote")
        if qa["category"] == 5 and label["grade"] == "partial":
            raise ValueError("unknown-start question cannot be partially correct")
        final_messages = row["request_bodies"][-1]["messages"]
        memory_messages = [message for message in final_messages if
                           str(message.get("content", "")).startswith("已审核长期记忆")]
        memory_ids = {evidence_id for message in memory_messages for evidence_id in
                      re.findall(r"\[(D\d+:\d+)\]", str(message["content"]))}
        graded.append({"sample_id": row["sample_id"],
                       "question_index": row["question_index"],
                       "time_kind": row["time_kind"], "condition": row["condition"],
                       "question": row["question"], "gold_answer": row["gold_answer"],
                       "answer": row["answer"], "quote": label["quote"],
                       "grade": label["grade"], "reason": label["reason"],
                       "model_tokens": row["model_tokens"],
                       "estimated_total_tokens": row["estimated_total_tokens"],
                       "request_count": row["request_count"],
                       "within_budget": row["within_budget"],
                       "evidence_complete": set(row["gold_ids_in_final_request"]) ==
                       set(qa["evidence"]), "gold_field_in_request": row["gold_field_in_request"],
                       "isolated_memory": len(memory_messages) == 1 and
                       memory_ids == set(qa["evidence"]),
                       "error": row.get("error")})
    if set(keyed) != {(row["sample_id"], row["question_index"]) for row in graded}:
        raise ValueError("unused or missing annotation")
    groups = {}
    for condition in CONDITIONS:
        arm = [row for row in graded if row["condition"] == condition]
        answerable = [row for row in arm if row["gold_answer"]]
        unknown = [row for row in arm if not row["gold_answer"]]
        groups[condition] = {
            "answerable_n": len(answerable),
            "answerable_grades": dict(Counter(row["grade"] for row in answerable)),
            "unknown_n": len(unknown),
            "unknown_correct": sum(row["grade"] == "correct" for row in unknown),
            "mean_model_tokens": round(statistics.mean(row["model_tokens"] for row in arm), 2),
            "max_estimated_total_tokens": max(row["estimated_total_tokens"] for row in arm),
        }
    old, new = (groups[condition] for condition in CONDITIONS)
    hard = {"run_errors": sum(bool(row["error"]) for row in graded),
            "over_budget": sum(not row["within_budget"] for row in graded),
            "missing_evidence": sum(not row["evidence_complete"] for row in graded),
            "foreign_or_missing_memory": sum(not row["isolated_memory"] for row in graded),
            "gold_field_leakage": sum(row["gold_field_in_request"] for row in graded)}
    strict_delta = (new["answerable_grades"].get("correct", 0) -
                    old["answerable_grades"].get("correct", 0))
    token_increase = round(new["mean_model_tokens"] / old["mean_model_tokens"] - 1, 4)
    summary = {"groups": groups, "hard_checks": hard,
               "answerable_correct_delta": strict_delta,
               "token_increase": token_increase,
               "candidate_gate": (all(value == 0 for value in hard.values()) and
                                  new["unknown_correct"] >= old["unknown_correct"] and
                                  strict_delta >= 3 and token_increase <= 0.2),
               "scope": "authored Chinese scenarios; single-agent source grading; one run per arm"}
    return graded, summary


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--raw", type=Path, required=True)
    parser.add_argument("--labels", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--summary", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists() or args.summary.exists():
        parser.error("grading output already exists")
    rows, summary = grade(args.dataset, args.raw, args.labels)
    args.output.write_text("\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n",
                           encoding="utf-8")
    args.summary.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
                            encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
