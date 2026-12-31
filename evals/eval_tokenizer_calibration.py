"""用真实 Spark usage 校准本地 prompt token 启发式估算。

实验只收集 prompt_tokens 与本地估算的误差，不自动修改任何 ContextPolicy 阈值。
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import model_client
from context_policy import ContextPolicy
from prompt_context import (
    PromptContextBuilder,
    estimate_tokens,
    tokenizer_error_stats,
    tokenizer_info,
)


ROOT = Path(__file__).resolve().parent.parent
OUTPUT = ROOT / "data" / "eval_reports" / "tokenizer_calibration_spark.json"


def _messages(label: str, content: str) -> list[dict[str, str]]:
    return [
        {"role": "system", "content": "只回答 OK，不要解释。"},
        {"role": "user", "content": f"校准样本 {label}：{content}"},
    ]


def _context_pack_messages() -> list[dict[str, object]]:
    builder = PromptContextBuilder(policy=ContextPolicy.from_profile("6k"))
    pack = builder.build(
        system="只回答 OK，不要解释。系统规则：保留当前目标、失败证据、文件路径和完成标准。",
        goal="校准真实 ContextPack 的消息序列，不要执行任何工具。",
        history=[
            {"role": "user", "content": "用户确认项目代号是纸鸢-27。"},
            {"role": "assistant", "content": "已记录项目代号。"},
            {"role": "user", "content": "讨论了预算、摘要、路径和错误处理。" * 80},
        ],
        summary={
            "text": "稳定摘要：项目代号是纸鸢-27；最近一次失败需要保留路径证据。",
            "version": 3,
            "covered_message_id": 18,
        },
        observations=[
            {"tool": "read_file", "ok": False, "content": "[工具执行失败] 文件被系统锁住了",
             "error_kind": "file_locked", "retryable": True},
            {"tool": "read_file", "ok": True, "content": "config.py:42 evidence=timeout_seconds=45"},
        ],
        memory=[
            {"key": "response_style", "content": "简洁中文", "importance": 0.9, "confidence": 0.98},
        ],
        step_state="当前步骤：保留失败和成功证据；验收标准：evidence=timeout_seconds=45",
        stage="react",
    )
    return builder.to_messages(pack)


def _tool_chain_messages() -> list[dict[str, object]]:
    return [
        {"role": "system", "content": "只回答 OK，不要解释。"},
        {"role": "user", "content": "请读取配置并校验超时值。"},
        {"role": "assistant", "content": "", "tool_calls": [{
            "id": "call_calibration_1", "type": "function", "function": {
                "name": "read_file",
                "arguments": json.dumps({"path": "config.py", "line_start": 1, "line_end": 80}, ensure_ascii=False),
            },
        }]},
        {"role": "tool", "tool_call_id": "call_calibration_1",
         "content": "config.py:42 timeout_seconds=45 fallback=true\n" + "日志字段已校验。" * 60},
        {"role": "assistant", "content": "已拿到配置证据。"},
        {"role": "user", "content": "只回复 OK。"},
    ]


def _plan_messages() -> list[dict[str, object]]:
    steps = [
        {"goal": "读取目录索引", "acceptance_criteria": ["index loaded"]},
        {"goal": "检查失败证据", "acceptance_criteria": ["error classified"]},
        {"goal": "汇总完成状态", "acceptance_criteria": ["all files checked"]},
    ]
    return [
        {"role": "system", "content": "只回答 OK，不要解释。"},
        {"role": "user", "content": "规划一个多步任务，不要执行工具。"},
        {"role": "assistant", "content": json.dumps({"steps": steps}, ensure_ascii=False)},
        {"role": "user", "content": "只回复 OK。"},
    ]


def build_samples() -> list[tuple[str, str, list[dict[str, object]]]]:
    return [
        ("short_zh", "plain", _messages("short_zh", "请确认。")),
        ("english", "plain", _messages("english", "Please answer with OK.")),
        ("json", "plain", _messages("json", json.dumps({"path": "notes/计划.md", "ok": True}, ensure_ascii=False))),
        ("code", "plain", _messages("code", "def greet(name):\n    return f'你好, {name}'\n")),
        ("long_zh", "plain", _messages("long_zh", "上下文工程记录：" + "保留当前目标、错误和证据。" * 160)),
        ("long_code", "plain", _messages("long_code", "class BudgetLedger:\n" + "    events.append({'kind': 'history'})\n" * 180)),
        ("context_pack", "context_pack", _context_pack_messages()),
        ("tool_chain", "tool_chain", _tool_chain_messages()),
        ("plan_steps", "plan", _plan_messages()),
    ]


def summarize_samples(rows: list[dict[str, object]]) -> dict[str, object]:
    pairs = [
        (int(row["estimated_prompt_tokens"]), int(row["prompt_tokens"]))
        for row in rows
        if row.get("prompt_tokens") is not None
    ]
    categories: dict[str, list[dict[str, object]]] = {}
    for row in rows:
        categories.setdefault(str(row.get("category") or "unknown"), []).append(row)
    category_stats = {}
    for category, items in categories.items():
        category_pairs = [
            (int(item["estimated_prompt_tokens"]), int(item["prompt_tokens"]))
            for item in items if item.get("prompt_tokens") is not None
        ]
        category_stats[category] = {
            "samples": len(category_pairs),
            "stats": tokenizer_error_stats(category_pairs),
            "missing_usage": sum(item.get("prompt_tokens") is None for item in items),
        }
    return {
        "samples": len(pairs),
        "stats": tokenizer_error_stats(pairs),
        "missing_usage": sum(row.get("prompt_tokens") is None for row in rows),
        "categories": category_stats,
    }


def run() -> dict[str, object]:
    rows: list[dict[str, object]] = []
    started_at = datetime.now(timezone.utc).isoformat()
    for label, category, messages in build_samples():
        estimated = estimate_tokens(messages)
        result = model_client.chat(messages)
        rows.append({
            "label": label,
            "category": category,
            "estimated_prompt_tokens": estimated,
            "prompt_tokens": result.get("prompt_tokens"),
            "completion_tokens": result.get("completion_tokens"),
            "total_tokens": result.get("total_tokens"),
            "answer_preview": str(result.get("text") or "")[:80],
        })
    report = {
        "started_at": started_at,
        "model": tokenizer_info().get("model"),
        "tokenizer": tokenizer_info(),
        "rows": rows,
        "summary": summarize_samples(rows),
    }
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report


def main() -> int:
    report = run()
    print(json.dumps(report["summary"], ensure_ascii=False))
    print(f"wrote calibration report to {OUTPUT}")
    return 0 if report["summary"]["samples"] else 1


if __name__ == "__main__":
    sys.exit(main())
