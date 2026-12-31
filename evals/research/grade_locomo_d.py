"""Provisional single-model grading and metrics for the QA-blind D diagnostic."""

from __future__ import annotations

import argparse
import hashlib
import json
import statistics
from pathlib import Path

import config
from eval_locomo import conversation_turns, load_samples
from eval_locomo_d import DATA_SHA256
from grade_locomo_formal import judge


def _rows(path: Path) -> list[dict]:
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]
    keys = [(row["sample_id"], row["question_index"], row["condition"]) for row in rows]
    if len(rows) != 120 or len(keys) != len(set(keys)):
        raise ValueError("Expected 120 unique paired development rows")
    if any(row.get("error") for row in rows):
        raise ValueError("Runtime errors require separate treatment before grading")
    return rows


def grade(raw: Path, dataset: Path, output: Path) -> list[dict]:
    if output.exists():
        raise ValueError(f"Grading output already exists: {output}")
    if hashlib.sha256(dataset.read_bytes()).hexdigest() != DATA_SHA256:
        raise ValueError("LoCoMo dataset differs from frozen version")
    rows = _rows(raw)
    by_sample = {sample["sample_id"]: {turn["dia_id"]: turn
                  for turn in conversation_turns(sample)} for sample in load_samples(dataset)}
    old_temperature = config.TEMPERATURE
    results = []
    try:
        config.TEMPERATURE = 0.0
        with output.open("x", encoding="utf-8") as stream:
            for row in rows:
                try:
                    verdict = judge(row, by_sample[row["sample_id"]])
                except Exception as exc:
                    verdict = {"grade": None, "source": "judge_failure",
                               "error_type": "judge_error", "reason": f"{type(exc).__name__}: {exc}"}
                result = {"sample_id": row["sample_id"],
                          "question_index": row["question_index"],
                          "condition": row["condition"], **verdict}
                results.append(result)
                stream.write(json.dumps(result, ensure_ascii=False) + "\n")
                stream.flush()
                print(f"{row['sample_id']} Q{row['question_index']} "
                      f"{row['condition']}: {verdict['grade']}", flush=True)
    finally:
        config.TEMPERATURE = old_temperature
    return results


def summarize(raw: Path, grades: Path, adjudications: Path | None = None) -> dict:
    rows = _rows(raw)
    verdicts = [json.loads(line) for line in grades.read_text(encoding="utf-8").splitlines() if line]
    if len(verdicts) != len(rows) or any(
        (row["sample_id"], row["question_index"], row["condition"]) !=
        (verdict["sample_id"], verdict["question_index"], verdict["condition"])
        for row, verdict in zip(rows, verdicts)
    ):
        raise ValueError("Grades do not align with raw output")
    if adjudications:
        corrections = json.loads(adjudications.read_text(encoding="utf-8"))
        by_key = {(item["sample_id"], item["question_index"], item["condition"]): item
                  for item in corrections}
        if len(by_key) != len(corrections):
            raise ValueError("Duplicate adjudication")
        for verdict in verdicts:
            key = (verdict["sample_id"], verdict["question_index"], verdict["condition"])
            if key in by_key:
                correction = by_key.pop(key)
                if correction["grade"] not in {"correct", "partial", "wrong"}:
                    raise ValueError(f"Invalid adjudicated grade: {key}")
                verdict["grade"] = correction["grade"]
        if by_key:
            raise ValueError(f"Unknown adjudications: {list(by_key)}")
    result = {"rows": len(rows), "grade_failures": sum(v["grade"] is None for v in verdicts),
              "groups": {}}
    for condition in ("baseline", "chronological_memory"):
        pairs = [(row, verdict) for row, verdict in zip(rows, verdicts)
                 if row["condition"] == condition]
        answerable = [(r, v) for r, v in pairs if r["category"] != 5]
        unknown = [(r, v) for r, v in pairs if r["category"] == 5]
        result["groups"][condition] = {
            "answerable": len(answerable),
            "answerable_correct": sum(v["grade"] == "correct" for _, v in answerable),
            "answerable_partial": sum(v["grade"] == "partial" for _, v in answerable),
            "category5": len(unknown),
            "category5_correct": sum(v["grade"] == "correct" for _, v in unknown),
            "mean_model_tokens": round(statistics.mean(r["model_tokens"] for r, _ in pairs), 1),
            "mean_seconds": round(statistics.mean(r["seconds"] for r, _ in pairs), 2),
            "max_context_tokens": max(r["context_max_tokens"] for r, _ in pairs),
            "context_over_budget": sum(r["context_max_tokens"] > config.PROMPT_CONTEXT_TOKENS
                                       for r, _ in pairs),
        }
    d = [row for row in rows if row["condition"] == "chronological_memory"]
    answerable = [row for row in d if row["category"] != 5]
    evidence_total = sum(len(row["evidence_ids"]) for row in answerable)
    result["formation"] = {
        "approved_per_conversation": {
            sample_id: next(row["formation"]["approved_count"] for row in d
                            if row["sample_id"] == sample_id)
            for sample_id in sorted({row["sample_id"] for row in d})
        },
        "gold_evidence_count": evidence_total,
        "source_turn_selected": sum(len(set(row["evidence_ids"]) &
                                        set(row["formation"]["approved_source_ids"]))
                                    for row in answerable),
        "retrieved_evidence": sum(len(set(row["evidence_ids"]) &
                                      set(row["retrieved_evidence_ids"]))
                                  for row in answerable),
        "injected_evidence": sum(len(row["injected_evidence_ids"]) for row in answerable),
        "questions_any_injected": sum(bool(row["injected_evidence_ids"]) for row in answerable),
        "questions_all_injected": sum(set(row["evidence_ids"]) <=
                                      set(row["injected_evidence_ids"]) for row in answerable),
        "mean_memory_tokens": round(statistics.mean(row["memory_tokens"] for row in d), 1),
        "memory_compression_events": sum(any("memory:" in action for action in row["context_actions"])
                                         for row in d),
    }
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw", type=Path, required=True)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--grades", type=Path, required=True)
    parser.add_argument("--summary", type=Path, required=True)
    parser.add_argument("--adjudications", type=Path)
    parser.add_argument("--summary-only", action="store_true")
    args = parser.parse_args()
    if not args.summary_only:
        grade(args.raw, args.dataset, args.grades)
    if args.summary.exists():
        raise ValueError(f"Summary already exists: {args.summary}")
    result = summarize(args.raw, args.grades, args.adjudications)
    args.summary.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))
