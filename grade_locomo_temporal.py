"""Pair and provisionally grade the development temporal-prompt comparison."""

from __future__ import annotations

import argparse
import json
import re
import statistics
from collections import Counter
from pathlib import Path

import config
from grade_locomo import evidence_by_sample
from grade_locomo_formal import judge


TEMPORAL_QUESTION = re.compile(r"^(When|How long|Which year|What year)\b", re.I)


def _rows(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def paired_rows(report_dir: Path, candidate_path: Path) -> list[dict]:
    baseline = [row for name in ("locomo_spark_2x25.jsonl",
                                  "locomo_unanswerable_2x5.jsonl")
                for row in _rows(report_dir / name)
                if row["condition"] == "oracle_evidence"]
    candidate = _rows(candidate_path)
    def key(row):
        return row["sample_id"], row["question_index"]
    by_baseline = {key(row): row for row in baseline}
    by_candidate = {key(row): row for row in candidate}
    if (len(baseline) != 60 or len(candidate) != 60 or
            len(by_baseline) != 60 or set(by_baseline) != set(by_candidate)):
        raise ValueError("expected the same 60 unique development questions")
    pairs = []
    for item_key in sorted(by_baseline):
        old, new = by_baseline[item_key], by_candidate[item_key]
        if (old["question"], old["gold_answer"], old["evidence_ids"], old["category"]) != (
                new["question"], new["gold_answer"], new["evidence_ids"], new["category"]):
            raise ValueError(f"question or evidence differs: {item_key}")
        if new["condition"] != "oracle_temporal_prompt" or "error" in new:
            raise ValueError(f"candidate failed or has wrong condition: {item_key}")
        if set(new["injected_evidence_ids"]) != set(new["evidence_ids"]):
            raise ValueError(f"candidate evidence incomplete: {item_key}")
        pairs.append({"key": item_key, "baseline": old, "candidate": new})
    return pairs


def grade_pairs(pairs: list[dict], dataset: Path, output: Path) -> None:
    if output.exists():
        raise ValueError("grading output already exists")
    turns = evidence_by_sample(dataset)
    old_temperature = config.TEMPERATURE
    config.TEMPERATURE = 0.0
    try:
        with output.open("x", encoding="utf-8") as stream:
            for pair in pairs:
                for arm in ("baseline", "candidate"):
                    row = pair[arm]
                    try:
                        result = judge(row, turns[row["sample_id"]])
                    except Exception as exc:
                        result = {"grade": None, "source": "judge_failure",
                                  "reason": f"{type(exc).__name__}: {exc}"}
                    stream.write(json.dumps({"sample_id": row["sample_id"],
                        "question_index": row["question_index"], "arm": arm,
                        "category": row["category"], "question": row["question"],
                        "answer": row["answer"], "model_tokens": row.get("model_tokens"),
                        **result}, ensure_ascii=False) + "\n")
                    stream.flush()
    finally:
        config.TEMPERATURE = old_temperature


def repair_from_prior(source: Path, prior_path: Path, output: Path) -> None:
    if output.exists():
        raise ValueError("repaired grading output already exists")
    rows = _rows(source)
    prior = json.loads(prior_path.read_text(encoding="utf-8"))
    labels = {(row["sample_id"], row["question_index"]): row
              for row in prior["cases"] if row["condition"] == "oracle_evidence"}
    repaired = 0
    for row in rows:
        if row.get("grade") in {"correct", "partial", "wrong"}:
            continue
        if row["arm"] != "baseline":
            raise ValueError("candidate grade cannot use a prior baseline label")
        label = labels.get((row["sample_id"], row["question_index"]))
        if label is None or label["grade"] not in {"correct", "partial", "wrong"}:
            raise ValueError("missing prior development label")
        row.update({"grade": label["grade"], "error_type": label["error_type"],
                    "source": "prior_development_single_ai_fallback",
                    "reason": "Judge JSON failed; reused the saved development label after source check.",
                    "original_judge_error": row.get("reason")})
        repaired += 1
    if repaired != 1:
        raise ValueError(f"expected one grading repair, got {repaired}")
    for row in rows:
        if row["category"] == 5 and row["grade"] == "partial":
            row["original_grade"] = "partial"
            row["grade"] = "wrong"
            row["category5_rule"] = "substantive answer cannot be partially correct"
    output.write_text("\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n",
                      encoding="utf-8")


def summarize(grades_path: Path) -> dict:
    rows = _rows(grades_path)
    if len(rows) != 120 or any(row.get("grade") not in {"correct", "partial", "wrong"}
                               for row in rows):
        raise ValueError("paired grades are incomplete")
    groups = {}
    for arm in ("baseline", "candidate"):
        arm_rows = [row for row in rows if row["arm"] == arm]
        if len(arm_rows) != 60:
            raise ValueError(f"expected 60 rows for {arm}")
        subsets = {
            "temporal": [row for row in arm_rows if row["category"] != 5 and
                         TEMPORAL_QUESTION.search(row["question"])],
            "other_answerable": [row for row in arm_rows if row["category"] != 5 and
                                 not TEMPORAL_QUESTION.search(row["question"])],
            "category5": [row for row in arm_rows if row["category"] == 5],
        }
        if [len(subsets[name]) for name in subsets] != [28, 22, 10]:
            raise ValueError("development strata differ from preregistration")
        groups[arm] = {
            name: {"n": len(items), "correct": sum(r["grade"] == "correct" for r in items),
                   "partial": sum(r["grade"] == "partial" for r in items),
                   "wrong": sum(r["grade"] == "wrong" for r in items)}
            for name, items in subsets.items()
        }
        groups[arm]["mean_model_tokens"] = round(statistics.mean(
            row.get("model_tokens") or 0 for row in arm_rows), 2)
        groups[arm]["grade_sources"] = dict(Counter(row["source"] for row in arm_rows))
    return {"groups": groups,
            "temporal_correct_delta": (groups["candidate"]["temporal"]["correct"] -
                                       groups["baseline"]["temporal"]["correct"]),
            "other_correct_delta": (groups["candidate"]["other_answerable"]["correct"] -
                                    groups["baseline"]["other_answerable"]["correct"]),
            "token_increase": round(groups["candidate"]["mean_model_tokens"] /
                                    groups["baseline"]["mean_model_tokens"] - 1, 4)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reports", type=Path, default=Path("data/eval_reports"))
    parser.add_argument("--candidate", type=Path, required=True)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--summary", type=Path, required=True)
    parser.add_argument("--repair-from", type=Path)
    parser.add_argument("--prior-grades", type=Path,
                        default=Path("data/eval_reports/locomo_development_grades.json"))
    args = parser.parse_args()
    if args.summary.exists():
        parser.error("summary output already exists")
    if args.repair_from:
        repair_from_prior(args.repair_from, args.prior_grades, args.output)
    else:
        pairs = paired_rows(args.reports, args.candidate)
        grade_pairs(pairs, args.dataset, args.output)
    report = summarize(args.output)
    args.summary.write_text(json.dumps(report, ensure_ascii=False, indent=2),
                            encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
