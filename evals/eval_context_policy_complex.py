"""Phase 61：复杂 ContextPolicy 合成评测与可选 Spark 复核。

合成部分验证上下文压缩本身：固定长代码/JSON、失败重试、Plan/Replan、
Checkpoint 暂停恢复和跨轮摘要五类场景，在不同策略下比较预算与关键证据保留。
它不把“证据还在上下文”冒充成模型推理质量。

``--spark`` 只运行两个上下文召回样本，结果单独落盘；不修改生产配置或阈值。
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import agent_loop
import config
from context_policy import ContextPolicy
from prompt_context import PromptContextBuilder, estimate_tokens, tokenizer_info


ROOT = Path(__file__).resolve().parent.parent
SCENARIOS = ROOT / "data" / "eval_scenarios" / "context_policy_complex_v1.json"
SYNTHETIC_OUTPUT = ROOT / "data" / "eval_reports" / "context_policy_complex_synthetic.jsonl"
SPARK_OUTPUT = ROOT / "data" / "eval_reports" / "context_policy_complex_spark.jsonl"

STRATEGIES = ("legacy", "char_trim", "prompt_pack", "3k", "4k", "6k")


def load_scenarios() -> list[dict[str, object]]:
    return json.loads(SCENARIOS.read_text(encoding="utf-8"))


def _noise(spec: dict[str, object]) -> str:
    seed = str(spec["history_noise"])
    repetitions = int(spec["history_repetitions"])
    code = "\n".join(
        f"def check_{index}(payload): return payload.get('field_{index}', {{}})"
        for index in range(8)
    )
    json_blob = json.dumps(
        {"index": repetitions, "payload": {"ok": True, "fields": [seed] * 4}},
        ensure_ascii=False,
    )
    return (seed + " " + code + " " + json_blob + "\n") * repetitions


def build_case(spec: dict[str, object]) -> dict[str, object]:
    fact = str(spec["history_fact"])
    noise = _noise(spec)
    history = [
        {"role": "user", "content": "请记录：" + fact},
        {"role": "assistant", "content": "已确认并记录。"},
        {"role": "user", "content": noise},
        {"role": "assistant", "content": "已处理这批代码、JSON 和执行日志。" + noise},
    ]
    observations = [
        {
            "tool": "scenario_tool",
            "ok": bool(item["ok"]),
            "content": str(item["text"]),
            "summary": str(item["text"])[:180],
            "error_kind": "tool_error" if not item["ok"] else None,
            "retryable": bool(not item["ok"]),
        }
        for item in spec.get("tool_results", [])
    ]
    return {
        "id": spec["id"],
        "question": spec["question"],
        "expected": list(spec["expected"]),
        "history": history,
        "observations": observations,
        "summary": spec.get("summary", ""),
        "step_state": (
            "计划/状态字段：" + fact + "\n"
            + "；".join(str(item) for item in spec.get("control_events", []))
        ),
        "control_events": list(spec.get("control_events", [])),
    }


def _pack_messages(case: dict[str, object], profile: str) -> tuple[list[dict[str, str]], dict[str, object]]:
    if profile == "legacy":
        policy = ContextPolicy(total_budget=6000, output_reserve=1024)
    elif profile in {"3k", "4k", "6k"}:
        policy = ContextPolicy.from_profile(profile)
    else:
        policy = ContextPolicy(total_budget=6000, output_reserve=1024)
    builder = PromptContextBuilder(policy=policy)
    pack = builder.build(
        system="只根据上下文回答；保留失败、证据、状态和当前目标。",
        goal=str(case["question"]),
        history=case["history"],
        summary=case["summary"],
        observations=case["observations"],
        step_state=str(case["step_state"]),
        stage="react",
    )
    messages = builder.to_messages(pack)
    return messages, {
        "total_estimated_tokens": pack.total_estimated_tokens,
        "effective_limit": policy.effective_limit,
        "compression_actions": list(pack.compression_actions),
        "sections": [
            {"name": section.name, "tokens": section.estimated_tokens,
             "original_tokens": section.original_tokens, "truncated": section.truncated}
            for section in pack.sections
        ],
        "validation": builder.validate(pack, messages=messages).to_dict(),
        "tokenizer": tokenizer_info(),
    }


def _legacy_messages(case: dict[str, object]) -> tuple[list[dict[str, str]], dict[str, object]]:
    """旧实现基线：完整历史和工具正文，不做统一预算，也不带摘要。"""
    tool_lines = [str(item.get("content") or "") for item in case["observations"]]
    messages = [
        {"role": "system", "content": "只根据上下文回答；保留失败、证据、状态和当前目标。"},
        *case["history"],
        {"role": "user", "content": "工具观察：\n" + "\n".join(tool_lines)},
        {"role": "user", "content": str(case["question"])},
    ]
    estimated = estimate_tokens(messages)
    return messages, {
        "total_estimated_tokens": estimated,
        "effective_limit": 6000,
        "compression_actions": [],
        "sections": [],
        "validation": {"valid": estimated <= 6000, "errors": [], "warnings": []},
        "tokenizer": tokenizer_info(),
    }


def _char_trim_messages(case: dict[str, object]) -> tuple[list[dict[str, str]], dict[str, object]]:
    """重现 M02 之前的字符策略：固定段 + 最近历史字符预算 + 工具正文裁剪。"""
    history = list(case["history"])
    budget = 1600
    selected: list[dict[str, str]] = []
    used = 0
    for message in reversed(history):
        content = str(message.get("content") or "")
        if used + len(content) <= budget:
            selected.append({"role": message["role"], "content": content})
            used += len(content)
        elif not selected and budget:
            selected.append({"role": message["role"], "content": content[:budget]})
        else:
            break
    selected.reverse()
    tool_lines = []
    for item in case["observations"]:
        text = str(item.get("content") or "")
        if len(text) > 2000:
            text = text[:2000] + "\n…（结果过长已截断）"
        tool_lines.append(text)
    messages = [
        {"role": "system", "content": "只根据上下文回答；保留失败、证据、状态和当前目标。"},
        *selected,
        {"role": "user", "content": "工具观察：\n" + "\n".join(tool_lines)},
        {"role": "user", "content": str(case["question"])},
    ]
    return messages, {
        "total_estimated_tokens": estimate_tokens(messages),
        "effective_limit": 6000,
        "compression_actions": ["history:char_budget", "tool_result:char_limit"],
        "sections": [],
        "validation": {"valid": estimate_tokens(messages) <= 6000, "errors": [], "warnings": []},
        "tokenizer": tokenizer_info(),
    }


def evaluate_case(case: dict[str, object], strategy: str) -> dict[str, object]:
    messages, context = (
        _legacy_messages(case)
        if strategy == "legacy"
        else _char_trim_messages(case)
        if strategy == "char_trim"
        else _pack_messages(case, strategy)
    )
    text = "\n".join(str(message.get("content") or "") for message in messages)
    expected = list(case["expected"])
    retained = [marker for marker in expected if marker in text]
    context["scenario_id"] = case["id"]
    context["strategy"] = strategy
    context["expected_evidence"] = expected
    context["retained_evidence"] = retained
    context["evidence_retention_rate"] = round(len(retained) / len(expected), 3) if expected else 1.0
    context["task_correct"] = len(retained) == len(expected)
    context["control_events"] = case["control_events"]
    context["control_evidence_retained"] = all(event in text for event in case["control_events"])
    context["message_count"] = len(messages)
    context["overflow"] = context["total_estimated_tokens"] > context["effective_limit"]
    return context


def summarize(rows: list[dict[str, object]]) -> dict[str, object]:
    by_strategy: dict[str, list[dict[str, object]]] = {}
    for row in rows:
        by_strategy.setdefault(str(row["strategy"]), []).append(row)
    result = {}
    for strategy, items in by_strategy.items():
        result[strategy] = {
            "cases": len(items),
            "task_accuracy": round(sum(bool(item["task_correct"]) for item in items) / len(items), 3),
            "evidence_retention": round(sum(float(item["evidence_retention_rate"]) for item in items) / len(items), 3),
            "control_evidence_retention": round(sum(bool(item["control_evidence_retained"]) for item in items) / len(items), 3),
            "overflow_rate": round(sum(bool(item["overflow"]) for item in items) / len(items), 3),
            "avg_estimated_tokens": round(sum(int(item["total_estimated_tokens"]) for item in items) / len(items), 1),
            "actions": sorted({action for item in items for action in item["compression_actions"]}),
        }
    return result


def run_synthetic() -> dict[str, object]:
    rows = []
    started_at = datetime.now(timezone.utc).isoformat()
    for raw in load_scenarios():
        case = build_case(raw)
        for strategy in STRATEGIES:
            row = evaluate_case(case, strategy)
            row["started_at"] = started_at
            rows.append(row)
    SYNTHETIC_OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    SYNTHETIC_OUTPUT.write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows),
        encoding="utf-8",
    )
    return {"rows": rows, "summary": summarize(rows), "output": str(SYNTHETIC_OUTPUT)}


def run_spark() -> list[dict[str, object]]:
    """对两个上下文召回场景跑真实 Spark；不模拟工具控制质量。"""
    selected = [item for item in load_scenarios() if item["id"] in {"long_code_json", "cross_turn_summary"}]
    rows = []
    for profile in ("legacy", "3k", "4k", "6k"):
        overrides = {"CONTEXT_POLICY_PROFILE": profile, "REFLEXION_ON": False, "LOOP_MODE": "react"}
        for raw in selected:
            case = build_case(raw)
            with patch.multiple(agent_loop.config, **overrides):
                outcome = agent_loop.run(
                    str(case["question"]), history=case["history"],
                    history_summary={"text": case["summary"], "version": 1,
                                     "covered_message_id": 2},
                    verbose=False, owner_id="", session_id="",
                )
            answer = str(outcome.get("answer") or "")
            rows.append({
                "strategy": profile,
                "scenario_id": case["id"],
                "answer": answer,
                "task_correct": all(marker in answer for marker in case["expected"]),
                "expected_evidence": case["expected"],
                "tokens": outcome.get("tokens"),
                "stopped_by": outcome.get("stopped_by"),
                "context_packs": [
                    {"total_estimated_tokens": pack.get("total_estimated_tokens"),
                     "compression_actions": pack.get("compression_actions", []),
                     "validation": pack.get("validation")}
                    for pack in outcome.get("context_packs", [])
                ],
            })
    SPARK_OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    SPARK_OUTPUT.write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows),
        encoding="utf-8",
    )
    return rows


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--spark", action="store_true", help="追加运行真实 Spark 的两个上下文召回样本")
    args = parser.parse_args(argv)
    synthetic = run_synthetic()
    print(json.dumps(synthetic["summary"], ensure_ascii=False, indent=2))
    if args.spark:
        spark_rows = run_spark()
        print(json.dumps({"spark_rows": len(spark_rows), "output": str(SPARK_OUTPUT)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
