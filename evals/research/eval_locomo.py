"""Run a small LoCoMo baseline/oracle-evidence evaluation with the local Agent.

The oracle condition uses question-linked evidence IDs. It measures answer quality
when retrieval succeeds, not the quality of the current Memory retriever.
"""

from __future__ import annotations

import argparse
import json
import re
import string
import tempfile
import time
from collections import Counter
from datetime import datetime
from pathlib import Path

import agent_loop
import config
import memory_store
from contracts import MemoryItem
from locomo_ranker import bm25_index, rank


TEMPORAL_PROMPT = (
    "A source's session timestamp is when they spoke, not necessarily when an event "
    "happened. Resolve relative expressions such as yesterday, last week, and last "
    "year against that source timestamp. If the source supports only a month or week, "
    "do not invent an exact day."
)


def load_samples(path: Path) -> list[dict]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise ValueError("LoCoMo dataset must be a JSON list")
    return data


def conversation_turns(sample: dict) -> list[dict]:
    conversation = sample["conversation"]
    sessions = sorted(
        (key for key in conversation if re.fullmatch(r"session_\d+", key)),
        key=lambda key: int(key.split("_")[1]),
    )
    turns = []
    for session in sessions:
        session_date = conversation.get(f"{session}_date_time", "")
        for turn in conversation[session]:
            text = turn.get("text") or turn.get("blip_caption") or ""
            if text:
                turns.append({
                    "dia_id": turn["dia_id"],
                    "speaker": turn["speaker"],
                    "text": text,
                    "session": session,
                    "session_date": session_date,
                })
    return turns


def selected_questions(sample: dict, limit: int) -> list[tuple[int, dict]]:
    known_ids = {turn["dia_id"] for turn in conversation_turns(sample)}
    eligible = [
        (index, qa) for index, qa in enumerate(sample["qa"])
        if qa.get("answer") and qa.get("evidence")
        and all(evidence_id in known_ids for evidence_id in qa["evidence"])
    ]
    return eligible[:limit]


def selected_unanswerable(sample: dict, limit: int) -> list[tuple[int, dict]]:
    known_ids = {turn["dia_id"] for turn in conversation_turns(sample)}
    eligible = [
        (index, qa) for index, qa in enumerate(sample["qa"])
        if qa.get("category") == 5 and not qa.get("answer")
        and qa.get("evidence")
        and all(evidence_id in known_ids for evidence_id in qa["evidence"])
    ]
    return eligible[:limit]


def _normalized_tokens(text: str) -> list[str]:
    text = str(text or "").lower().translate(str.maketrans("", "", string.punctuation))
    return [token for token in text.split() if token not in {"a", "an", "the"}]


def score_answer(prediction: str, gold: str) -> dict:
    predicted = _normalized_tokens(prediction)
    expected = _normalized_tokens(gold)
    exact = int(predicted == expected)
    common = sum((Counter(predicted) & Counter(expected)).values())
    precision = common / len(predicted) if predicted else 0.0
    recall = common / len(expected) if expected else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return {"exact_match": exact, "token_f1": round(f1, 4)}


def _question_text(sample: dict, question: str) -> str:
    conversation = sample["conversation"]
    return (
        f"In the earlier conversation between {conversation['speaker_a']} and "
        f"{conversation['speaker_b']}, answer briefly using only known facts. "
        f"If there is not enough evidence, say 'I don't know'. Question: {question}"
    )


def _recent_history(turns: list[dict]) -> list[dict]:
    count = max(0, config.HISTORY_REPLAY_ROUNDS * 2)
    return [
        {"role": "user", "content": (
            f"[{turn['session_date']}] {turn['speaker']}: {turn['text']}"
        )}
        for turn in turns[-count:]
    ]


def _seed_oracle_evidence(owner: str, question: str, qa: dict,
                          turns_by_id: dict[str, dict]) -> list[str]:
    memory_ids = []
    for evidence_id in qa["evidence"]:
        turn = turns_by_id[evidence_id]
        candidate = MemoryItem(
            owner_id=owner,
            scope="user",
            kind="episodic",
            key=f"{question} [{evidence_id}]",
            content=f"Session timestamp: {turn['session_date']}. "
                    f"{turn['speaker']}: {turn['text']}",
            source_type="agent_derived",
            source_ref=evidence_id,
            importance=1.0,
            metadata={"dataset": "LoCoMo", "condition": "oracle_evidence"},
        )
        candidate_id = memory_store.propose(candidate)
        approved = memory_store.review(owner, candidate_id, approve=True)
        if approved is None:
            raise RuntimeError(f"Could not approve benchmark evidence {evidence_id}")
        memory_ids.append(approved.id)
    return memory_ids


def seed_lexical_corpus(sample: dict, database_path: Path) -> int:
    """Index dialogue turns without inspecting QA or its answer/evidence fields."""
    memory_store.DB_FILE = database_path
    owner = f"locomo-eval-{sample['sample_id']}"
    count = 0
    for turn in conversation_turns(sample):
        candidate = MemoryItem(
            owner_id=owner,
            scope="user",
            kind="episodic",
            key=f"{turn['speaker']} [{turn['dia_id']}]",
            content=f"Session timestamp: {turn['session_date']}. "
                    f"{turn['speaker']}: {turn['text']}",
            source_type="agent_derived",
            source_ref=turn["dia_id"],
            importance=0.5,
            metadata={
                "dataset": "LoCoMo", "condition": "lexical_retrieval",
                "dia_id": turn["dia_id"],
            },
        )
        approved = memory_store.review(
            owner, memory_store.propose(candidate), approve=True,
        )
        if approved is None:
            raise RuntimeError(f"Could not index dialogue turn {turn['dia_id']}")
        count += 1
    return count


def run_case(sample: dict, question_index: int, qa: dict, condition: str,
             temporary_dir: Path, corpus_path: Path | None = None) -> dict:
    sample_id = sample["sample_id"]
    turns = conversation_turns(sample)
    by_id = {turn["dia_id"]: turn for turn in turns}
    owner = f"locomo-eval-{sample_id}"
    retrieval_condition = condition in {"lexical_retrieval", "retrieval_v2", "chronological_memory"}
    if retrieval_condition and corpus_path is None:
        raise ValueError(f"{condition} requires a prepared corpus database")
    memory_store.DB_FILE = (corpus_path if retrieval_condition else
                            temporary_dir / f"{sample_id}-{question_index}-{condition}.db")
    evidence_ids = list(qa["evidence"])
    seeded_ids = (
        _seed_oracle_evidence(owner, qa["question"], qa, by_id)
        if condition in {"oracle_evidence", "oracle_temporal_prompt"} else []
    )
    retrieved = []
    if condition in {"lexical_retrieval", "chronological_memory"}:
        retrieved = memory_store.search(
            owner, _question_text(sample, qa["question"]), scope="user", limit=8,
        )
    elif condition == "retrieval_v2":
        ranked_ids = rank(qa["question"], turns, bm25_index(turns),
                          variant="v2", limit=8)
        items = memory_store.search(owner, "", scope="user", limit=len(turns))
        by_source = {item.metadata["dia_id"]: item for item in items}
        retrieved = [by_source[evidence_id] for evidence_id in ranked_ids]
    started = time.time()
    original_search = memory_store.search
    if condition == "retrieval_v2":
        def selected_search(search_owner, query, **kwargs):
            if search_owner == owner and kwargs.get("scope") == "user":
                return retrieved[:kwargs.get("limit", 8)]
            return original_search(search_owner, query, **kwargs)
        memory_store.search = selected_search
    try:
        question_text = _question_text(sample, qa["question"])
        if condition == "oracle_temporal_prompt":
            question_text += " " + TEMPORAL_PROMPT
        outcome = agent_loop.run(
            question_text,
            history=_recent_history(turns),
            owner_id=owner,
            verbose=False,
        )
    finally:
        memory_store.search = original_search
    memory_sections = [
        section for pack in outcome["context_packs"]
        for section in pack["sections"] if section["name"] == "memory"
    ]
    memory_text = "\n".join(
        message.get("content", "") for section in memory_sections
        for message in section["messages"]
    )
    injected_evidence = [eid for eid in evidence_ids if f"[{eid}]" in memory_text]
    retrieved_evidence = [str(item.metadata["dia_id"]) for item in retrieved]
    injected_retrieved = [
        str(item.metadata["dia_id"]) for item in retrieved
        if f"[{item.metadata['dia_id']}]" in memory_text
    ]
    answer = outcome.get("answer") or ""
    return {
        "sample_id": sample_id,
        "question_index": question_index,
        "category": qa.get("category"),
        "condition": condition,
        "question": qa["question"],
        "gold_answer": qa.get("answer"),
        "evidence_ids": evidence_ids,
        "seeded_memory_ids": seeded_ids,
        "retrieved_evidence_ids": retrieved_evidence,
        "injected_retrieved_ids": injected_retrieved,
        "injected_evidence_ids": injected_evidence,
        "answer": answer,
        "surface_score": (
            score_answer(answer, qa["answer"]) if qa.get("answer") else None
        ),
        "manual_grade": None,
        "memory_tokens": max((s["estimated_tokens"] for s in memory_sections), default=0),
        "context_max_tokens": max((pack.get("total_estimated_tokens", 0)
                                   for pack in outcome["context_packs"]), default=0),
        "context_sections": [
            {section["name"]: section["estimated_tokens"] for section in pack["sections"]}
            for pack in outcome["context_packs"]
        ],
        "context_actions": [action for pack in outcome["context_packs"]
                            for action in pack["compression_actions"]],
        "model_tokens": outcome.get("tokens"),
        "seconds": round(time.time() - started, 2),
        "stopped_by": outcome.get("stopped_by"),
        "mode": outcome.get("mode"),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--samples", type=int, default=2)
    parser.add_argument("--per-sample", type=int, default=25)
    parser.add_argument("--unanswerable-per-sample", type=int, default=0)
    parser.add_argument("--condition", choices=(
        "baseline", "oracle_evidence", "oracle_temporal_prompt",
        "lexical_retrieval", "retrieval_v2",
        "both", "all",
    ),
                        default="both")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.samples < 1 or args.per_sample < 0 or args.unanswerable_per_sample < 0:
        parser.error("--samples must be positive and question counts nonnegative")
    if args.per_sample + args.unanswerable_per_sample == 0:
        parser.error("select at least one answerable or unanswerable question")
    samples = load_samples(args.dataset)[:args.samples]
    output = args.output or Path("data/eval_reports") / (
        "locomo_" + datetime.now().strftime("%Y%m%d_%H%M%S") + ".jsonl"
    )
    if output.exists():
        parser.error(f"report already exists: {output}")
    output.parent.mkdir(parents=True, exist_ok=True)
    conditions = ({
        "both": ("baseline", "oracle_evidence"),
        "all": ("baseline", "oracle_evidence", "lexical_retrieval"),
    }.get(args.condition) or (args.condition,))
    original_db = memory_store.DB_FILE
    original_reflexion = config.REFLEXION_ON
    original_temperature = config.TEMPERATURE
    config.REFLEXION_ON = False
    config.TEMPERATURE = 0.0
    totals = Counter()
    try:
        with tempfile.TemporaryDirectory(prefix="spark-locomo-") as folder:
            with output.open("w", encoding="utf-8") as report:
                for sample in samples:
                    corpus_path = None
                    if any(item in conditions for item in ("lexical_retrieval", "retrieval_v2")):
                        corpus_path = Path(folder) / f"{sample['sample_id']}-lexical.db"
                        indexed = seed_lexical_corpus(sample, corpus_path)
                        print(f"{sample['sample_id']}: indexed {indexed} turns", flush=True)
                    questions = [
                        *selected_questions(sample, args.per_sample),
                        *selected_unanswerable(sample, args.unanswerable_per_sample),
                    ]
                    for index, qa in questions:
                        for condition in conditions:
                            try:
                                row = run_case(
                                    sample, index, qa, condition, Path(folder), corpus_path,
                                )
                            except Exception as exc:
                                row = {
                                    "sample_id": sample["sample_id"],
                                    "question_index": index,
                                    "condition": condition,
                                    "error": f"{type(exc).__name__}: {exc}",
                                }
                            report.write(json.dumps(row, ensure_ascii=False) + "\n")
                            report.flush()
                            totals[(condition, "runs")] += 1
                            totals[(condition, "errors")] += int("error" in row)
                            print(f"{sample['sample_id']} Q{index} {condition}: "
                                  f"status={'ERR' if 'error' in row else 'ok'} "
                                  f"memory={len(row.get('injected_evidence_ids', []))}/"
                                  f"{len(row.get('evidence_ids', []))}", flush=True)
    finally:
        memory_store.DB_FILE = original_db
        config.REFLEXION_ON = original_reflexion
        config.TEMPERATURE = original_temperature
    print(f"Report: {output.resolve()}")
    for condition in conditions:
        runs = totals[(condition, "runs")]
        print(f"{condition}: {runs} runs, {totals[(condition, 'errors')]} errors")
    print("Manual grading is required; surface_score is not semantic accuracy.")


if __name__ == "__main__":
    main()
