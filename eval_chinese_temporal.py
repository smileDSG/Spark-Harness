"""Run frozen Chinese temporal scenarios through the real Agent Loop."""

from __future__ import annotations

import argparse
import json
import re
import tempfile
from pathlib import Path

import config
import memory_store
from eval_locomo import conversation_turns, load_samples, run_case
from eval_locomo_formal import audit_final_request, capture_requests, file_sha256


DATA_SHA256 = "79d0984aad7751eaf2fe6d1939f976e27225d80476e71548bfcceb5d8cd711fb"
SAMPLE_IDS = ("cn-team-01", "cn-family-02", "cn-travel-03", "cn-project-04")
CONDITIONS = ("oracle_evidence", "oracle_temporal_prompt")
CODE_FILES = ("eval_chinese_temporal.py", "eval_locomo.py", "eval_locomo_formal.py",
              "agent_loop.py", "prompt_context.py", "model_client.py", "memory_store.py")


def validate_dataset(path: Path) -> list[dict]:
    if file_sha256(path) != DATA_SHA256:
        raise ValueError("dataset differs from the frozen Chinese scenario file")
    samples = load_samples(path)
    if len(samples) != 4 or {sample["sample_id"] for sample in samples} != set(SAMPLE_IDS):
        raise ValueError("expected four unique frozen conversations")
    by_id = {sample["sample_id"]: sample for sample in samples}
    for sample_id in SAMPLE_IDS:
        sample = by_id[sample_id]
        turns = {turn["dia_id"] for turn in conversation_turns(sample)}
        if len(sample["qa"]) != 5:
            raise ValueError(f"expected five questions for {sample_id}")
        for qa in sample["qa"]:
            if (not qa["evidence"] or not set(qa["evidence"]) <= turns or
                    (qa["category"] == 5) != (qa["answer"] == "")):
                raise ValueError(f"invalid question or evidence in {sample_id}")
    return [by_id[sample_id] for sample_id in SAMPLE_IDS]


def planned_runs(samples: list[dict]) -> list[dict]:
    return [{"sample_id": sample["sample_id"], "question_index": index,
             "condition": condition, "time_kind": qa["time_kind"]}
            for sample in samples for index, qa in enumerate(sample["qa"])
            for condition in CONDITIONS]


def frozen_config(dataset: Path, model_sha256: str) -> dict:
    root = Path(__file__).parent
    return {
        "dataset_sha256": file_sha256(dataset), "model_sha256": model_sha256.lower(),
        "code_sha256": {name: file_sha256(root / name) for name in CODE_FILES},
        "model_name": config.MODEL_NAME, "temperature": 0.0,
        "top_p": config.TOP_P, "max_tokens": config.MAX_TOKENS,
        "context_tokens": config.PROMPT_CONTEXT_TOKENS,
        "output_reserve": config.OUTPUT_TOKEN_RESERVE,
        "history_rounds": config.HISTORY_REPLAY_ROUNDS, "reflexion_on": False,
        "conditions": CONDITIONS,
    }


def completed_prefix(path: Path, runs: list[dict]) -> int:
    completed = 0
    for line in path.read_text(encoding="utf-8").splitlines():
        if completed >= len(runs):
            raise ValueError("existing output has too many rows")
        row = json.loads(line)
        if any(row.get(key) != value for key, value in runs[completed].items()):
            raise ValueError(f"existing output diverges at row {completed + 1}")
        completed += 1
    return completed


def run(dataset: Path, output: Path, config_output: Path,
        model_sha256: str, *, resume: bool = False) -> None:
    samples = validate_dataset(dataset)
    if not re.fullmatch(r"[0-9a-fA-F]{64}", model_sha256):
        raise ValueError("model SHA-256 must be a 64-digit hex string")
    snapshot = frozen_config(dataset, model_sha256)
    runs = planned_runs(samples)
    if resume:
        if not output.exists() or not config_output.exists():
            raise ValueError("resume requires both output and config snapshot")
        if json.loads(config_output.read_text(encoding="utf-8")) != snapshot:
            raise ValueError("resume config differs from frozen run")
        completed = completed_prefix(output, runs)
    else:
        if output.exists() or config_output.exists():
            raise ValueError("run output already exists")
        config_output.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2) + "\n",
                                 encoding="utf-8")
        completed = 0
    if completed == len(runs):
        return
    original_db = memory_store.DB_FILE
    original_temperature, original_reflexion = config.TEMPERATURE, config.REFLEXION_ON
    config.TEMPERATURE, config.REFLEXION_ON = 0.0, False
    by_id = {sample["sample_id"]: sample for sample in samples}
    try:
        with tempfile.TemporaryDirectory(prefix="spark-cn-temporal-") as temporary:
            root = Path(temporary)
            with output.open("a" if resume else "x", encoding="utf-8") as stream:
                for index, item in enumerate(runs[completed:], start=completed):
                    sample = by_id[item["sample_id"]]
                    qa = sample["qa"][item["question_index"]]
                    with capture_requests() as requests:
                        try:
                            result = run_case(sample, item["question_index"], qa,
                                              item["condition"], root)
                            audit = audit_final_request(requests, result)
                            result.update(audit)
                            if not audit["within_budget"]:
                                result["error"] = "ContextBudgetError: estimated request exceeds budget"
                            if set(result["injected_evidence_ids"]) != set(qa["evidence"]):
                                result["error"] = "EvidenceInjectionError: expected turn missing"
                            if set(audit["gold_ids_in_final_request"]) != set(qa["evidence"]):
                                result["error"] = "EvidenceRequestError: expected turn missing"
                        except Exception as exc:
                            result = {"error": f"{type(exc).__name__}: {exc}",
                                      "request_count": len(requests),
                                      "request_bodies": requests}
                            if requests:
                                result.update(audit_final_request(requests, {
                                    "evidence_ids": qa["evidence"],
                                    "retrieved_evidence_ids": [],
                                }))
                    result["gold_field_in_request"] = any(
                        "gold_answer" in json.dumps(body, ensure_ascii=False) or
                        "adversarial_answer" in json.dumps(body, ensure_ascii=False)
                        for body in requests
                    )
                    if result["gold_field_in_request"]:
                        result["error"] = "GoldLeakageError: answer field in model request"
                    stream.write(json.dumps({**item, **result}, ensure_ascii=False) + "\n")
                    stream.flush()
                    print(f"{index + 1}/{len(runs)} {item['sample_id']} "
                          f"Q{item['question_index']} {item['condition']} "
                          f"error={result.get('error', 'none')}", flush=True)
    finally:
        memory_store.DB_FILE = original_db
        config.TEMPERATURE, config.REFLEXION_ON = original_temperature, original_reflexion


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--config-output", type=Path, required=True)
    parser.add_argument("--model-sha256", required=True)
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    run(args.dataset, args.output, args.config_output,
        args.model_sha256, resume=args.resume)


if __name__ == "__main__":
    main()
