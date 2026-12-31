"""Compare predeclared LoCoMo retrieval candidates on development conversations."""

from __future__ import annotations

import argparse
import json
import tempfile
import time
from collections import Counter
from pathlib import Path

import memory_store
from locomo_ranker import bm25_index, rank
from eval_locomo import (
    _question_text, conversation_turns, load_samples, seed_lexical_corpus,
    selected_questions,
)


def evaluate(dataset: Path) -> dict:
    samples = [sample for sample in load_samples(dataset)
               if sample["sample_id"] in {"conv-26", "conv-30"}]
    if len(samples) != 2:
        raise ValueError("development conversations conv-26 and conv-30 are required")
    totals = {name: Counter() for name in ("c0", "v1", "v2")}
    details = []
    original_db = memory_store.DB_FILE
    original_now = memory_store._now
    try:
        with tempfile.TemporaryDirectory(prefix="locomo-retrieval-") as folder:
            for sample in samples:
                turns = conversation_turns(sample)
                index = bm25_index(turns)
                owner = f"locomo-eval-{sample['sample_id']}"
                memory_store._now = lambda: "2026-09-27T00:00:00"
                try:
                    seed_lexical_corpus(sample, Path(folder) / f"{sample['sample_id']}.db")
                finally:
                    memory_store._now = original_now
                for question_index, qa in selected_questions(sample, len(sample["qa"])):
                    gold = set(qa["evidence"])
                    candidates = {}
                    started = time.perf_counter()
                    candidates["c0"] = [item.metadata["dia_id"] for item in
                                        memory_store.search(
                                            owner, _question_text(sample, qa["question"]),
                                            scope="user", limit=8)]
                    elapsed = {"c0": time.perf_counter() - started}
                    for variant in ("v1", "v2"):
                        started = time.perf_counter()
                        candidates[variant] = rank(qa["question"], turns, index,
                                                   variant=variant)
                        elapsed[variant] = time.perf_counter() - started
                    for variant, found in candidates.items():
                        hit = gold.intersection(found)
                        totals[variant]["gold"] += len(gold)
                        totals[variant]["hit"] += len(hit)
                        totals[variant]["questions"] += 1
                        totals[variant]["any_hit"] += bool(hit)
                        totals[variant]["all_hit"] += hit == gold
                        totals[variant]["retrieved"] += len(found)
                        totals[variant]["search_ms"] += elapsed[variant] * 1000
                    details.append({
                        "sample_id": sample["sample_id"], "question_index": question_index,
                        "category": qa["category"], "gold_ids": sorted(gold),
                        "retrieved": candidates,
                    })
    finally:
        memory_store.DB_FILE = original_db
        memory_store._now = original_now
    summary = {}
    for variant, counts in totals.items():
        summary[variant] = {
            **counts,
            "recall_at_8": counts["hit"] / counts["gold"],
            "any_hit_rate": counts["any_hit"] / counts["questions"],
            "all_hit_rate": counts["all_hit"] / counts["questions"],
            "mean_search_ms": counts["search_ms"] / counts["questions"],
        }
    return {"summary": summary, "details": details}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        parser.error(f"output already exists: {args.output}")
    result = evaluate(args.dataset)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2),
                           encoding="utf-8")
    print(json.dumps(result["summary"], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
