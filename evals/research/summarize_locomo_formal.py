"""Summarize frozen LoCoMo runs with provisional automatic grades."""

from __future__ import annotations

import argparse
import json
import random
import statistics
from collections import Counter, defaultdict
from pathlib import Path

from eval_locomo_formal import CONDITIONS, planned_runs
from grade_locomo_formal import grade_id


def _read_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def _ratio(numerator: int, denominator: int) -> float:
    return round(numerator / denominator, 4) if denominator else 0.0


def summarize(raw_path: Path, grade_path: Path, manifest_path: Path) -> dict:
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    plan = planned_runs(manifest)
    raw, grades = _read_jsonl(raw_path), _read_jsonl(grade_path)
    if len(raw) != len(plan) or len(grades) != len(plan):
        raise ValueError("formal runs or grades are incomplete")
    for index, (row, label, expected) in enumerate(zip(raw, grades, plan)):
        if (any(row.get(key) != value for key, value in expected.items())
                or label.get("grade_id") != grade_id(row)):
            raise ValueError(f"formal row/grade mismatch at line {index + 1}")

    grouped = defaultdict(list)
    per_question = defaultdict(lambda: defaultdict(list))
    for row, label in zip(raw, grades):
        item = {**row, "grade": label.get("grade"),
                "grade_error_type": label.get("error_type"),
                "grade_source": label.get("source")}
        grouped[row["condition"]].append(item)
        if row["category"] != 5:
            per_question[row["sample_id"]][(row["manifest_id"], row["condition"])].append(
                int(label.get("grade") == "correct"))

    groups = {}
    for condition in CONDITIONS:
        rows = grouped[condition]
        answerable = [row for row in rows if row["category"] != 5]
        unknown = [row for row in rows if row["category"] == 5]
        gold_count = sum(len(row.get("evidence_ids", [])) for row in answerable)
        retrieved_count = sum(len(set(row.get("retrieved_evidence_ids", [])) &
                                  set(row.get("evidence_ids", []))) for row in answerable)
        injected_count = sum(len(set(row.get("gold_ids_in_final_request", [])))
                             for row in answerable)
        groups[condition] = {
            "runs": len(rows), "runtime_errors": sum("error" in row for row in rows),
            "judge_errors": sum(row["grade"] not in {"correct", "partial", "wrong"}
                                for row in rows),
            "answerable_runs": len(answerable),
            "strict_correct": sum(row["grade"] == "correct" for row in answerable),
            "strict_rate": _ratio(sum(row["grade"] == "correct" for row in answerable),
                                  len(answerable)),
            "partial": sum(row["grade"] == "partial" for row in answerable),
            "weighted_rate": _ratio(sum(2 if row["grade"] == "correct" else
                                        1 if row["grade"] == "partial" else 0
                                        for row in answerable), 2 * len(answerable)),
            "category5_runs": len(unknown),
            "category5_correct": sum(row["grade"] == "correct" for row in unknown),
            "category5_rate": _ratio(sum(row["grade"] == "correct" for row in unknown),
                                     len(unknown)),
            "gold_evidence_count": gold_count,
            "retrieved_gold_count": retrieved_count,
            "retrieval_recall": _ratio(retrieved_count, gold_count),
            "injected_gold_count": injected_count,
            "final_request_evidence_recall": _ratio(injected_count, gold_count),
            "all_gold_in_final_request": sum(
                set(row.get("evidence_ids", [])).issubset(
                    set(row.get("gold_ids_in_final_request", [])))
                for row in answerable),
            "correct_given_all_gold": sum(
                row["grade"] == "correct" and
                set(row.get("evidence_ids", [])).issubset(
                    set(row.get("gold_ids_in_final_request", [])))
                for row in answerable),
            "mean_model_tokens": round(statistics.mean(
                row.get("model_tokens") or 0 for row in rows), 2),
            "mean_seconds": round(statistics.mean(row.get("seconds") or 0
                                                   for row in rows), 2),
            "context_over_budget": sum(row.get("within_budget") is False for row in rows),
            "model_requests": sum(row.get("request_count") or 0 for row in rows),
            "error_types": dict(Counter(row["grade_error_type"] for row in rows
                                        if row["grade_error_type"])),
        }

    question_scores = defaultdict(dict)
    for sample_id, items in per_question.items():
        for (manifest_id, condition), scores in items.items():
            if len(scores) != 3:
                raise ValueError("question/condition does not have three repeats")
            question_scores[sample_id][(manifest_id, condition)] = sum(scores) / 3
    rng = random.Random(20260927)
    conversations = sorted(question_scores)
    paired = {}
    for condition in CONDITIONS[1:]:
        differences = []
        for sample_id in conversations:
            items = question_scores[sample_id]
            for manifest_id, group in {(key[0], key[1]) for key in items
                                       if key[1] == condition}:
                differences.append(items[(manifest_id, group)] -
                                   items[(manifest_id, "baseline")])
        bootstrap = []
        for _ in range(3000):
            sampled = [rng.choice(conversations) for _ in conversations]
            values = []
            for sample_id in sampled:
                items = question_scores[sample_id]
                values.extend(items[(manifest_id, condition)] -
                              items[(manifest_id, "baseline")]
                              for manifest_id, group in items if group == condition)
            bootstrap.append(statistics.mean(values))
        bootstrap.sort()
        paired[condition] = {
            "strict_difference_vs_baseline": round(statistics.mean(differences), 4),
            "cluster_bootstrap_95pct": [round(bootstrap[75], 4),
                                         round(bootstrap[2924], 4)],
        }
    return {"grader": "Spark single-model automatic preliminary grading",
            "independent_human_review": False, "groups": groups,
            "paired_answerable": paired}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw", type=Path, required=True)
    parser.add_argument("--grades", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("summary output already exists")
    args.output.write_text(json.dumps(summarize(args.raw, args.grades, args.manifest),
                                      ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
