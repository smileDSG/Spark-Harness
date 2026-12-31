"""用真实本地 Spark 对比 ContextPolicy 档位。

这是开发集压力实验，不修改生产配置；每个条件使用相同历史和问题，结果写入
data/eval_reports/context_policy_real_spark.jsonl，便于后续复跑和复核。
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import agent_loop


ROOT = Path(__file__).resolve().parent.parent
OUTPUT = ROOT / "data" / "eval_reports" / "context_policy_real_spark.jsonl"

CASES = [
    {
        "id": "old_fact_project",
        "fact": "项目代号是纸鸢-27",
        "expected": "纸鸢-27",
        "question": "根据之前的对话，项目代号是什么？只回答代号。",
    },
    {
        "id": "old_fact_policy",
        "fact": "已经确认上下文压缩必须保留最新失败证据",
        "expected": "最新失败证据",
        "question": "之前确认的上下文压缩原则是什么？简短回答。",
    },
    {
        "id": "old_fact_directory",
        "fact": "项目笔记目录是 notes/interview",
        "expected": "notes/interview",
        "question": "历史里记录的项目笔记目录是什么？只回答路径。",
    },
    {
        "id": "old_fact_owner",
        "fact": "当前负责人是林舟",
        "expected": "林舟",
        "question": "之前记录的负责人是谁？只回答姓名。",
    },
]

CONDITIONS = (
    ("legacy", "legacy"),
    ("3k", "3k"),
    ("4k", "4k"),
    ("6k", "6k"),
)


def make_history(fact: str) -> list[dict[str, object]]:
    messages: list[dict[str, object]] = [
        {"message_id": 1, "role": "user", "content": f"请记录：{fact}。"},
        {"message_id": 2, "role": "assistant", "content": "已记录这条项目事实。"},
    ]
    noise = " 工程记录包含接口兼容、测试结果、失败重试、文件路径和预算字段。" * 90
    distractors = [
        "讨论了测试命名、接口兼容、日志字段和失败重试策略。",
        "确认代码修改需要保留旧调用方式，并补充确定性回归。",
        "讨论了上下文预算、工具结果裁剪、摘要和 Trace 观测。",
        "复盘了浏览器刷新、会话恢复、审批和副作用确认。",
        "比较了开发集和留出集，强调不能把自动评分当成人工复核。",
        "记录了模型服务启动顺序、Windows 进程和本地端口问题。",
        "确认面试回答要包含问题、方案、实现、测试和边界。",
    ]
    next_id = 3
    for round_index in range(4):
        for text in distractors:
            messages.append({"message_id": next_id, "role": "user", "content": text + noise})
            next_id += 1
            messages.append({
                "message_id": next_id,
                "role": "assistant",
                "content": "已记录并继续推进这项工作，当前先保持上下文边界稳定。" + noise,
            })
            next_id += 1
    return messages


def run_case(condition: str, profile: str, case: dict[str, str]) -> dict[str, object]:
    overrides = {"CONTEXT_POLICY_PROFILE": profile}
    if profile == "legacy":
        overrides.update({"PROMPT_CONTEXT_TOKENS": 6000, "OUTPUT_TOKEN_RESERVE": 1024})
    history = make_history(case["fact"])
    with patch.multiple(agent_loop.config, **overrides):
        try:
            outcome = agent_loop.run(
                case["question"], history=history, verbose=False,
                owner_id="", session_id="",
            )
            answer = str(outcome.get("answer") or "")
            packs = outcome.get("context_packs") or []
            last_pack = packs[-1] if packs else {}
            return {
                "condition": condition,
                "case_id": case["id"],
                "expected": case["expected"],
                "answer": answer,
                "hit": case["expected"] in answer,
                "stopped_by": outcome.get("stopped_by"),
                "model_tokens": outcome.get("tokens", 0),
                "summary": outcome.get("history_summary"),
                "context_total": last_pack.get("total_estimated_tokens", 0),
                "context_validation": (last_pack.get("validation") or {}).get("valid"),
                "compression_actions": last_pack.get("compression_actions", []),
                "sections": [
                    {"name": section.get("name"), "tokens": section.get("estimated_tokens"),
                     "truncated": section.get("truncated")}
                    for section in last_pack.get("sections", [])
                ],
                "tokenizer": last_pack.get("tokenizer"),
            }
        except Exception as err:
            return {
                "condition": condition,
                "case_id": case["id"],
                "expected": case["expected"],
                "answer": "",
                "hit": False,
                "error": f"{type(err).__name__}: {err}",
            }


def main() -> int:
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    rows = []
    started = datetime.now(timezone.utc).isoformat()
    for condition, profile in CONDITIONS:
        for case in CASES:
            row = run_case(condition, profile, case)
            row["started_at"] = started
            rows.append(row)
            print(json.dumps(row, ensure_ascii=False))
    with OUTPUT.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    print(f"wrote {len(rows)} rows to {OUTPUT}")
    return 0 if rows and not any("error" in row for row in rows) else 1


if __name__ == "__main__":
    sys.exit(main())
