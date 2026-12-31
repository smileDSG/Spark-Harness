"""Prepare blinded LoCoMo development grading and summarize completed labels."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import random
from collections import Counter, defaultdict
from pathlib import Path

from eval_locomo import conversation_turns, load_samples


REPORT_NAMES = (
    "locomo_spark_2x25.jsonl",
    "locomo_lexical_2x25.jsonl",
    "locomo_unanswerable_2x5.jsonl",
)
EXACT_ABSTENTIONS = {"i don't know.", "i don't know", "不知道。", "不知道"}
GRADE_FIELDS = ("blind_id", "grade", "error_type", "reason")


def blind_id(row: dict) -> str:
    identity = f"{row['sample_id']}|{row['question_index']}|{row['condition']}"
    return hashlib.sha256(identity.encode("utf-8")).hexdigest()[:12]


def read_rows(report_dir: Path) -> list[dict]:
    rows = []
    for name in REPORT_NAMES:
        with (report_dir / name).open(encoding="utf-8") as stream:
            rows.extend(json.loads(line) for line in stream if line.strip())
    keys = [(r["sample_id"], r["question_index"], r["condition"]) for r in rows]
    if len(keys) != len(set(keys)) or len(rows) != 180:
        raise ValueError("expected 180 unique development results")
    if any("error" in row for row in rows):
        raise ValueError("cannot grade rows with runtime errors")
    return rows


def read_single_report(path: Path) -> list[dict]:
    with path.open(encoding="utf-8") as stream:
        rows = [json.loads(line) for line in stream if line.strip()]
    keys = [(r["sample_id"], r["question_index"], r["condition"]) for r in rows]
    if len(keys) != len(set(keys)) or any("error" in row for row in rows):
        raise ValueError("report has duplicate or failed results")
    return rows


def evidence_by_sample(dataset: Path) -> dict[str, dict[str, dict]]:
    return {
        sample["sample_id"]: {
            turn["dia_id"]: turn for turn in conversation_turns(sample)
        }
        for sample in load_samples(dataset)
    }


def prepare(report_dir: Path, dataset: Path, output: Path,
            single_report: Path | None = None) -> tuple[int, int]:
    turns = evidence_by_sample(dataset)
    queue = []
    auto_count = 0
    for row in (read_single_report(single_report) if single_report else read_rows(report_dir)):
        answer = row["answer"].strip().lower()
        if answer in EXACT_ABSTENTIONS:
            auto_count += 1
            continue
        source = turns[row["sample_id"]]
        queue.append({
            "blind_id": blind_id(row),
            "category": row["category"],
            "question": row["question"],
            "gold_answer": row["gold_answer"],
            "evidence": [
                {"dia_id": evidence_id, "speaker": source[evidence_id]["speaker"],
                 "session_date": source[evidence_id]["session_date"],
                 "text": source[evidence_id]["text"]}
                for evidence_id in row["evidence_ids"]
            ],
            "answer": row["answer"],
        })
    random.Random(20260927).shuffle(queue)
    with output.open("w", encoding="utf-8") as stream:
        for item in queue:
            stream.write(json.dumps(item, ensure_ascii=False) + "\n")
    return auto_count, len(queue)


def summarize(report_dir: Path, labels_path: Path,
              single_report: Path | None = None) -> dict:
    with labels_path.open(encoding="utf-8", newline="") as stream:
        labels = list(csv.DictReader(stream))
    if any(set(item) != set(GRADE_FIELDS) for item in labels):
        raise ValueError(f"labels must have columns {GRADE_FIELDS}")
    by_id = {item["blind_id"]: item for item in labels}
    if len(by_id) != len(labels):
        raise ValueError("duplicate blind_id in labels")
    groups = defaultdict(Counter)
    cases = []
    manual_ids = set()
    for row in (read_single_report(single_report) if single_report else read_rows(report_dir)):
        item_id = blind_id(row)
        if row["answer"].strip().lower() in EXACT_ABSTENTIONS:
            grade = "correct" if row["category"] == 5 else "wrong"
            error_type = "" if grade == "correct" else "unsupported_abstention"
            source = "exact_abstention_rule"
        else:
            label = by_id.get(item_id)
            if label is None or label["grade"] not in {"correct", "partial", "wrong"}:
                raise ValueError(f"missing or invalid manual label: {item_id}")
            grade = label["grade"]
            error_type = label["error_type"]
            source = "manual"
            manual_ids.add(item_id)
        group = groups[row["condition"]]
        group["n"] += 1
        group[grade] += 1
        if row["category"] == 5:
            group["category5"] += 1
            group["category5_correct"] += int(grade == "correct")
        else:
            group["answerable"] += 1
            group["answerable_correct"] += int(grade == "correct")
            group["answerable_partial"] += int(grade == "partial")
        cases.append({
            "blind_id": item_id, "sample_id": row["sample_id"],
            "question_index": row["question_index"], "condition": row["condition"],
            "category": row["category"], "grade": grade,
            "error_type": error_type, "source": source,
        })
    if manual_ids != set(by_id):
        raise ValueError("unused manual labels")
    return {"groups": {name: dict(group) for name, group in groups.items()},
            "cases": cases}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("prepare", "summarize"))
    parser.add_argument("--reports", type=Path, default=Path("data/eval_reports"))
    parser.add_argument("--single-report", type=Path)
    parser.add_argument("--dataset", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--labels", type=Path)
    args = parser.parse_args()
    if args.output.exists():
        parser.error(f"output already exists: {args.output}")
    if args.command == "prepare":
        if args.dataset is None:
            parser.error("prepare requires --dataset")
        auto, manual = prepare(args.reports, args.dataset, args.output,
                               args.single_report)
        print(f"{auto} exact abstentions; {manual} answers need manual grading")
    else:
        if args.labels is None:
            parser.error("summarize requires --labels")
        result = summarize(args.reports, args.labels, args.single_report)
        args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(result["groups"], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
