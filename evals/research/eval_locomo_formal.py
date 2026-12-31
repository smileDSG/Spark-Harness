"""Create a frozen LoCoMo holdout manifest and run audited repeated trials."""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import random
import re
import statistics
import subprocess
import tempfile
from collections import Counter, defaultdict
from contextlib import contextmanager
from pathlib import Path

import config
import memory_store
import model_client
from eval_locomo import (
    conversation_turns, load_samples, run_case, seed_lexical_corpus,
    selected_questions, selected_unanswerable,
)
from prompt_context import estimate_tokens


DATA_SHA256 = "553cd5a15e25f2ceccc6ed185221eba645080c93e5b91087560a91aa5961f365"
HOLDOUT_IDS = ("conv-41", "conv-42", "conv-43", "conv-44",
               "conv-47", "conv-48", "conv-49", "conv-50")
CONDITIONS = ("baseline", "oracle_evidence", "lexical_retrieval", "retrieval_v2")
CODE_FILES = ("eval_locomo.py", "eval_locomo_formal.py", "locomo_ranker.py",
              "memory_store.py", "agent_loop.py", "prompt_context.py", "model_client.py")


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _seed(*parts: object) -> int:
    content = "|".join(map(str, parts)).encode("utf-8")
    return int.from_bytes(hashlib.sha256(content).digest()[:8], "big")


def _eligible(sample: dict) -> list[dict]:
    turns = conversation_turns(sample)
    last_session = max(int(turn["session"].split("_")[1]) for turn in turns)
    questions = [
        *selected_questions(sample, len(sample["qa"])),
        *selected_unanswerable(sample, len(sample["qa"])),
    ]
    candidates = []
    for question_index, qa in questions:
        category = int(qa["category"])
        if category not in range(1, 6):
            continue
        if category == 5 and qa.get("answer"):
            continue
        evidence = set(qa["evidence"])
        distances = []
        for evidence_id in evidence:
            match = re.fullmatch(r"D(\d+):\d+", evidence_id)
            if match is None:
                raise ValueError(f"invalid evidence ID: {evidence_id}")
            distances.append(last_session - int(match.group(1)))
        candidates.append({
            "sample_id": sample["sample_id"], "question_index": question_index,
            "category": category, "multi_evidence": len(evidence) >= 2,
            "distance": max(distances),
        })
    cutoff = statistics.median(item["distance"] for item in candidates)
    for item in candidates:
        item["recency"] = "near" if item["distance"] <= cutoff else "far"
    return candidates


def _choose(pool: list[dict], count: int, seed: int) -> list[dict]:
    rng = random.Random(seed)
    strata = defaultdict(list)
    for item in pool:
        strata[(item["multi_evidence"], item["recency"])].append(item)
    order = sorted(strata)
    rng.shuffle(order)
    for entries in strata.values():
        entries.sort(key=lambda item: item["question_index"])
        rng.shuffle(entries)
    selected = []
    while len(selected) < count:
        progressed = False
        for key in order:
            if strata[key] and len(selected) < count:
                selected.append(strata[key].pop())
                progressed = True
        if not progressed:
            raise ValueError("insufficient eligible questions for manifest quota")
    return selected


def build_manifest(samples: list[dict], dataset_sha256: str,
                   seed: int = 20260926) -> dict:
    by_id = {sample["sample_id"]: sample for sample in samples}
    if set(by_id) != set(HOLDOUT_IDS) or len(samples) != len(HOLDOUT_IDS):
        raise ValueError("manifest requires exactly the eight holdout conversations")
    pools = {sample_id: _eligible(by_id[sample_id]) for sample_id in HOLDOUT_IDS}
    selected = []
    for category in range(1, 6):
        extra = set(random.Random(_seed(seed, "extra", category)).sample(HOLDOUT_IDS, 4))
        for sample_id in HOLDOUT_IDS:
            quota = 2 + (sample_id in extra)
            pool = [item for item in pools[sample_id] if item["category"] == category]
            selected.extend(_choose(pool, quota, _seed(seed, category, sample_id)))
    for item in selected:
        item["manifest_id"] = hashlib.sha256(
            f"{dataset_sha256}|{item['sample_id']}|{item['question_index']}".encode()
        ).hexdigest()[:16]
    selected.sort(key=lambda item: (item["category"], item["sample_id"],
                                    item["question_index"]))
    counts = Counter(item["category"] for item in selected)
    if counts != Counter({category: 20 for category in range(1, 6)}):
        raise ValueError("manifest must contain 20 questions per category")
    return {
        "schema_version": 1, "dataset_sha256": dataset_sha256,
        "seed": seed, "items": selected,
    }


def planned_runs(manifest: dict, repeats: int = 3,
                 conditions: tuple[str, ...] = CONDITIONS) -> list[dict]:
    if repeats < 1 or not conditions or len(conditions) != len(set(conditions)):
        raise ValueError("invalid repeats or conditions")
    if any(condition not in CONDITIONS for condition in conditions):
        raise ValueError("unsupported condition")
    runs = []
    for item in manifest["items"]:
        for repeat in range(repeats):
            order = list(conditions)
            random.Random(_seed(manifest["seed"], item["manifest_id"], repeat)).shuffle(order)
            for condition in order:
                runs.append({
                    "manifest_id": item["manifest_id"],
                    "sample_id": item["sample_id"],
                    "question_index": item["question_index"],
                    "category": item["category"],
                    "repeat": repeat,
                    "condition": condition,
                })
    return runs


@contextmanager
def capture_requests():
    requests = []
    original_post = model_client._post
    original_stream = model_client._post_stream

    def post(body, *args, **kwargs):
        requests.append(copy.deepcopy(body))
        return original_post(body, *args, **kwargs)

    def stream(body, *args, **kwargs):
        requests.append(copy.deepcopy(body))
        return original_stream(body, *args, **kwargs)

    model_client._post = post
    model_client._post_stream = stream
    try:
        yield requests
    finally:
        model_client._post = original_post
        model_client._post_stream = original_stream


def audit_final_request(requests: list[dict], row: dict) -> dict:
    if not requests:
        raise ValueError("Agent made no model request")
    request_audit = []
    for body in requests:
        serialized = json.dumps(body, ensure_ascii=False, sort_keys=True)
        estimated = sum(estimate_tokens(message) for message in body.get("messages", []))
        estimated += estimate_tokens(body.get("tools", [])) + config.OUTPUT_TOKEN_RESERVE
        request_audit.append({
            "sha256": hashlib.sha256(serialized.encode("utf-8")).hexdigest(),
            "estimated_total_tokens": estimated,
            "within_budget": estimated <= config.PROMPT_CONTEXT_TOKENS,
        })
    final_body = json.dumps(requests[-1], ensure_ascii=False, sort_keys=True)
    evidence_in_prompt = set(re.findall(r"\[(D\d+:\d+)\]", final_body))
    return {
        "request_count": len(requests),
        "request_sha256": request_audit[-1]["sha256"],
        "request_audit": request_audit,
        "request_bodies": requests,
        "estimated_total_tokens": request_audit[-1]["estimated_total_tokens"],
        "within_budget": all(item["within_budget"] for item in request_audit),
        "gold_ids_in_final_request": sorted(evidence_in_prompt & set(row["evidence_ids"])),
        "retrieved_ids_in_final_request": sorted(
            evidence_in_prompt & set(row["retrieved_evidence_ids"])),
    }


def _run_config(dataset: Path, manifest: Path, model_sha256: str) -> dict:
    project = Path(__file__).resolve().parent.parent.parent
    git = subprocess.run(["git", "rev-parse", "HEAD"], cwd=project,
                         capture_output=True, text=True, check=False)
    def _resolve_code_file(name: str) -> Path:
        for base in (project, project / "src", project / "evals", project / "evals" / "research"):
            cand = base / name
            if cand.is_file():
                return cand
        return project / name

    return {
        "dataset_sha256": file_sha256(dataset),
        "manifest_sha256": file_sha256(manifest),
        "model_sha256": model_sha256.lower(),
        "git_head": git.stdout.strip() if git.returncode == 0 else None,
        "code_sha256": {name: file_sha256(_resolve_code_file(name)) for name in CODE_FILES},
        "model_name": config.MODEL_NAME, "temperature": 0.0,
        "top_p": config.TOP_P, "max_tokens": config.MAX_TOKENS,
        "context_tokens": config.PROMPT_CONTEXT_TOKENS,
        "output_reserve": config.OUTPUT_TOKEN_RESERVE,
        "history_rounds": config.HISTORY_REPLAY_ROUNDS,
        "reflexion_on": False,
    }


def _completed_runs(output: Path, runs: list[dict]) -> int:
    completed = 0
    with output.open(encoding="utf-8") as stream:
        for index, line in enumerate(stream):
            if index >= len(runs):
                raise ValueError("existing output has more rows than planned")
            try:
                row = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"invalid JSONL at line {index + 1}") from exc
            if any(row.get(key) != value for key, value in runs[index].items()):
                raise ValueError(f"existing output diverges from plan at line {index + 1}")
            completed += 1
    return completed


def run_holdout(dataset: Path, manifest_path: Path, output: Path,
                config_output: Path, model_sha256: str, *, resume: bool = False) -> None:
    if file_sha256(dataset) != DATA_SHA256:
        raise ValueError("dataset SHA-256 does not match the frozen LoCoMo file")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    samples = {sample["sample_id"]: sample for sample in load_samples(dataset)}
    expected = build_manifest([samples[sample_id] for sample_id in HOLDOUT_IDS],
                              DATA_SHA256, manifest["seed"])
    if manifest != expected:
        raise ValueError("manifest differs from the frozen sampling algorithm")
    if not re.fullmatch(r"[0-9a-fA-F]{64}", model_sha256):
        raise ValueError("model SHA-256 must have 64 hexadecimal characters")
    run_config = _run_config(dataset, manifest_path, model_sha256)
    runs = planned_runs(manifest)
    if resume:
        if not output.exists() or not config_output.exists():
            raise ValueError("resume requires both output and config files")
        if json.loads(config_output.read_text(encoding="utf-8")) != run_config:
            raise ValueError("resume config differs from the frozen run")
        completed = _completed_runs(output, runs)
    else:
        if output.exists() or config_output.exists():
            raise ValueError("output already exists")
        config_output.write_text(json.dumps(
            run_config, ensure_ascii=False, indent=2,
        ), encoding="utf-8")
        completed = 0
    if completed == len(runs):
        return
    old_db, old_now = memory_store.DB_FILE, memory_store._now
    old_temperature, old_reflexion = config.TEMPERATURE, config.REFLEXION_ON
    config.TEMPERATURE, config.REFLEXION_ON = 0.0, False
    try:
        with tempfile.TemporaryDirectory(prefix="spark-locomo-formal-") as folder:
            root = Path(folder)
            corpora = {}
            for sample_id in HOLDOUT_IDS:
                corpus = root / f"{sample_id}-corpus.db"
                memory_store._now = lambda: "2026-09-27T00:00:00"
                try:
                    seed_lexical_corpus(samples[sample_id], corpus)
                finally:
                    memory_store._now = old_now
                corpora[sample_id] = corpus
            with output.open("a" if resume else "x", encoding="utf-8") as stream:
                for run in runs[completed:]:
                    sample = samples[run["sample_id"]]
                    qa = sample["qa"][run["question_index"]]
                    run_dir = root / f"{run['manifest_id']}-{run['repeat']}-{run['condition']}"
                    run_dir.mkdir()
                    corpus = corpora[run["sample_id"]] if run["condition"] in {
                        "lexical_retrieval", "retrieval_v2",
                    } else None
                    with capture_requests() as requests:
                        try:
                            result = run_case(sample, run["question_index"], qa,
                                              run["condition"], run_dir, corpus)
                            audit = audit_final_request(requests, result)
                            result.update(audit)
                            if not audit["within_budget"]:
                                result["error"] = "ContextBudgetError: model request exceeds context budget"
                        except Exception as exc:
                            result = {"error": f"{type(exc).__name__}: {exc}",
                                      "request_bodies": requests,
                                      "request_count": len(requests)}
                            if requests:
                                result.update(audit_final_request(requests, {
                                    "evidence_ids": qa["evidence"],
                                    "retrieved_evidence_ids": [],
                                }))
                    stream.write(json.dumps({**run, **result}, ensure_ascii=False) + "\n")
                    stream.flush()
    finally:
        memory_store.DB_FILE, memory_store._now = old_db, old_now
        config.TEMPERATURE, config.REFLEXION_ON = old_temperature, old_reflexion


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("manifest", "run"))
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("--config-output", type=Path)
    parser.add_argument("--model-sha256")
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    if args.command == "manifest":
        if args.output.exists():
            parser.error(f"output already exists: {args.output}")
        sha = file_sha256(args.dataset)
        if sha != DATA_SHA256:
            parser.error("dataset SHA-256 does not match the frozen LoCoMo file")
        samples = [sample for sample in load_samples(args.dataset)
                   if sample["sample_id"] in HOLDOUT_IDS]
        manifest = build_manifest(samples, sha)
        args.output.write_text(json.dumps(manifest, ensure_ascii=False, indent=2),
                               encoding="utf-8")
        print(f"manifest: {len(manifest['items'])} questions, sha256={file_sha256(args.output)}")
    else:
        if args.manifest is None or args.config_output is None or args.model_sha256 is None:
            parser.error("run requires --manifest, --config-output and --model-sha256")
        run_holdout(args.dataset, args.manifest, args.output,
                    args.config_output, args.model_sha256, resume=args.resume)


if __name__ == "__main__":
    main()
