"""Development-only sequential evaluation of review-gated memory writing."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import tempfile
from pathlib import Path

import agent_loop
import checkpoint_store
import config
import memory_store


DATA_SHA256 = "00a8476e50748dfd7f2c3ebde774fb997a809a4adcd6e54a9fb90e6d7b34d445"
DATA_FILE = Path(__file__).parent / "data/eval_scenarios/memory_writer_chinese_v1.json"
OUTPUT_FILE = Path(__file__).parent / "data/eval_reports/memory_writer_chinese_v1.jsonl"


def load_samples(path: Path = DATA_FILE) -> list[dict]:
    if hashlib.sha256(path.read_bytes()).hexdigest() != DATA_SHA256:
        raise ValueError("memory writer dataset differs from the frozen version")
    samples = json.loads(path.read_text(encoding="utf-8"))["samples"]
    if len(samples) != 6 or len({sample["id"] for sample in samples}) != 6:
        raise ValueError("expected six unique memory writer scenarios")
    return samples


def _memory_audit(outcome: dict) -> dict:
    sections = [section for pack in outcome.get("context_packs", [])
                for section in pack.get("sections", []) if section["name"] == "memory"]
    contents = [str(message.get("content") or "") for section in sections
                for message in section["messages"]]
    return {
        "injected_memory": contents,
        "max_context_tokens": max((pack["total_estimated_tokens"]
                                   for pack in outcome.get("context_packs", [])), default=0),
        "tokens": outcome.get("tokens"),
        "seconds": outcome.get("seconds"),
        "stopped_by": outcome.get("stopped_by"),
        "answer": outcome.get("answer"),
    }


def run(path: Path = DATA_FILE, output: Path = OUTPUT_FILE) -> list[dict]:
    samples = load_samples(path)
    if output.exists():
        raise ValueError("evaluation output already exists")
    original_db = memory_store.DB_FILE
    original_checkpoints = checkpoint_store.DB_FILE
    original_reflexion = config.REFLEXION_ON
    original_temperature = config.TEMPERATURE
    results = []
    try:
        config.REFLEXION_ON = False
        config.TEMPERATURE = 0.0
        with tempfile.TemporaryDirectory(prefix="spark-memory-writer-") as temporary:
            temp = Path(temporary)
            for sample in samples:
                memory_store.DB_FILE = temp / f"{sample['id']}-memory.db"
                checkpoint_store.DB_FILE = temp / f"{sample['id']}-runs.db"
                owner = "eval-" + sample["id"]
                row = {"id": sample["id"], "answerable": sample["answerable"],
                       "expected": sample["expected"], "error": None,
                       "model": config.MODEL_NAME, "temperature": config.TEMPERATURE,
                       "context_budget": config.PROMPT_CONTEXT_TOKENS}
                try:
                    seed = agent_loop.run(sample["statement"], verbose=False,
                                          owner_id=owner, session_id="seed")
                    row["seed"] = _memory_audit(seed)
                    ids = seed["memory_candidate_ids"]
                    row["candidate_count"] = len(ids)
                    pending = memory_store.list_candidates(owner)
                    row["candidate_sources"] = [item["item"]["metadata"]["source_text"]
                                                for item in pending]
                    baseline = agent_loop.run(sample["question"], verbose=False,
                                              owner_id=owner, session_id="baseline")
                    row["baseline"] = _memory_audit(baseline)
                    if len(ids) != 1 or len(pending) != 1:
                        raise ValueError("expected one pending candidate from the statement")
                    approved = memory_store.review(owner, ids[0], approve=True)
                    row["approved_id"] = approved.id
                    treatment = agent_loop.run(sample["question"], verbose=False,
                                               owner_id=owner, session_id="treatment")
                    row["treatment"] = _memory_audit(treatment)
                    row["other_owner_visible"] = bool(memory_store.search(
                        "eval-other", sample["question"], scope="user"))
                    for name in ("baseline", "treatment"):
                        answer = row[name]["answer"] or ""
                        row[name]["entity_hit"] = (
                            sample["expected"].lower() in answer.lower()
                            if sample["answerable"] else None
                        )
                        row[name]["abstained"] = bool(re.search(
                            r"不知道|不清楚|没有.{0,12}(?:信息|提到|记录)|未提供|无法确定|不能确定",
                            answer,
                        )) if not sample["answerable"] else None
                except Exception as exc:
                    row["error"] = f"{type(exc).__name__}: {exc}"
                results.append(row)
    finally:
        memory_store.DB_FILE = original_db
        checkpoint_store.DB_FILE = original_checkpoints
        config.REFLEXION_ON = original_reflexion
        config.TEMPERATURE = original_temperature
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x", encoding="utf-8") as stream:
        for row in results:
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=OUTPUT_FILE)
    args = parser.parse_args()
    completed = run(output=args.output)
    print(json.dumps({"completed": len(completed),
                      "errors": sum(bool(row["error"]) for row in completed)}, ensure_ascii=False))
