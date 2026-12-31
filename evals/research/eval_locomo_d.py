"""QA-blind chronological memory formation for a LoCoMo development diagnostic."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import tempfile
from pathlib import Path

import checkpoint_store
import config
import memory_store
from contracts import MemoryItem
from eval_locomo import (conversation_turns, load_samples, run_case,
                         selected_questions, selected_unanswerable)


DATA_SHA256 = "553cd5a15e25f2ceccc6ed185221eba645080c93e5b91087560a91aa5961f365"
DEVELOPMENT_IDS = ("conv-26", "conv-30")
FIRST_PERSON = re.compile(r"\b(?:I|I'm|I've|I'd|my|we|our)\b", re.I)
SENSITIVE = re.compile(r"\b(?:password|passcode|secret|api key|token)\b|[\w.+-]+@[\w.-]+\.[a-z]{2,}", re.I)
FACT_VERBS = re.compile(r"\b(?:am|was|have|had|work|worked|live|lived|love|like|liked|went|started|joined|got|plan|planned|want|wanted|study|studied|born)\b", re.I)


def _sentences(text: str) -> list[str]:
    return [part.strip() for part in re.split(r"(?<=[.!?])\s+", text) if part.strip()]


def _eligible(text: str) -> bool:
    return (20 <= len(text) <= 240 and "?" not in text
            and bool(FIRST_PERSON.search(text)) and not SENSITIVE.search(text))


def chronological_candidates(conversation: dict) -> list[dict]:
    """Read only dialogue; select at most three sourced facts per session."""
    turns = conversation_turns({"conversation": conversation})
    by_session: dict[str, list[dict]] = {}
    for order, turn in enumerate(turns):
        choices = [sentence for sentence in _sentences(turn["text"]) if _eligible(sentence)]
        if not choices:
            continue
        sentence = max(choices, key=lambda value: (
            int(bool(FACT_VERBS.search(value))) * 10 + min(len(value), 120) / 120,
            -choices.index(value),
        ))
        by_session.setdefault(turn["session"], []).append({
            **turn, "fact": sentence, "order": order,
            "score": int(bool(FACT_VERBS.search(sentence))) * 10 + min(len(sentence), 120) / 120,
        })
    selected = []
    for session in sorted(by_session, key=lambda value: int(value.split("_")[1])):
        selected.extend(sorted(
            sorted(by_session[session], key=lambda value: (-value["score"], value["order"]))[:3],
            key=lambda value: value["order"],
        ))
    return selected


def seed_reviewed_memory(conversation: dict, owner: str, database: Path) -> dict:
    """Evaluation-only review checks exact source provenance, never QA fields."""
    memory_store.DB_FILE = database
    turns = {turn["dia_id"]: turn for turn in conversation_turns({"conversation": conversation})}
    candidates = chronological_candidates(conversation)
    approved_ids = []
    for candidate in candidates:
        source = turns[candidate["dia_id"]]
        fact = candidate["fact"]
        if (source["speaker"] != candidate["speaker"] or
                fact not in _sentences(source["text"]) or not _eligible(fact)):
            continue
        item = MemoryItem(
            owner_id=owner, scope="user", kind="episodic",
            key=f"{source['speaker']} [{source['dia_id']}]",
            content=f"Session timestamp: {source['session_date']}. {source['speaker']}: {fact}",
            source_type="agent_derived", source_ref=source["dia_id"],
            importance=0.5,
            metadata={"dataset": "LoCoMo", "condition": "chronological_memory",
                      "dia_id": source["dia_id"], "session": source["session"]},
        )
        approved = memory_store.review(owner, memory_store.propose(item), approve=True)
        if approved is None:
            raise RuntimeError(f"Review failed for {source['dia_id']}")
        approved_ids.append(source["dia_id"])
    return {"candidate_count": len(candidates), "approved_count": len(approved_ids),
            "approved_source_ids": approved_ids, "source_turns": len(turns)}


def run(dataset: Path, output: Path, *, answerable_per_sample: int = 25,
        unanswerable_per_sample: int = 5) -> list[dict]:
    if output.exists():
        raise ValueError(f"Report already exists: {output}")
    if hashlib.sha256(dataset.read_bytes()).hexdigest() != DATA_SHA256:
        raise ValueError("LoCoMo dataset differs from frozen version")
    samples = {sample["sample_id"]: sample for sample in load_samples(dataset)}
    original_db = memory_store.DB_FILE
    original_checkpoints = checkpoint_store.DB_FILE
    original_temperature = config.TEMPERATURE
    original_reflexion = config.REFLEXION_ON
    rows = []
    output.parent.mkdir(parents=True, exist_ok=True)
    try:
        config.TEMPERATURE = 0.0
        config.REFLEXION_ON = False
        with tempfile.TemporaryDirectory(prefix="spark-locomo-d-") as folder:
            temporary = Path(folder)
            with output.open("x", encoding="utf-8") as stream:
                for sample_id in DEVELOPMENT_IDS:
                    sample = samples[sample_id]
                    owner = f"locomo-eval-{sample_id}"
                    corpus = temporary / f"{sample_id}-chronological.db"
                    formation = seed_reviewed_memory(sample["conversation"], owner, corpus)
                    if memory_store.search("other-owner", "", scope="user"):
                        raise RuntimeError("Owner isolation failed")
                    questions = [*selected_questions(sample, answerable_per_sample),
                                 *selected_unanswerable(sample, unanswerable_per_sample)]
                    for index, qa in questions:
                        for condition in ("baseline", "chronological_memory"):
                            checkpoint_store.DB_FILE = temporary / f"{sample_id}-{index}-{condition}-runs.db"
                            try:
                                row = run_case(sample, index, qa, condition, temporary, corpus)
                                row["formation"] = formation if condition == "chronological_memory" else None
                            except Exception as exc:
                                row = {"sample_id": sample_id, "question_index": index,
                                       "condition": condition, "error": f"{type(exc).__name__}: {exc}"}
                            rows.append(row)
                            stream.write(json.dumps(row, ensure_ascii=False) + "\n")
                            stream.flush()
                            print(f"{sample_id} Q{index} {condition}: "
                                  f"{'error' if 'error' in row else 'ok'}", flush=True)
    finally:
        memory_store.DB_FILE = original_db
        checkpoint_store.DB_FILE = original_checkpoints
        config.TEMPERATURE = original_temperature
        config.REFLEXION_ON = original_reflexion
    return rows


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--answerable-per-sample", type=int, default=25)
    parser.add_argument("--unanswerable-per-sample", type=int, default=5)
    args = parser.parse_args()
    run(args.dataset, args.output, answerable_per_sample=args.answerable_per_sample,
        unanswerable_per_sample=args.unanswerable_per_sample)
