"""Phase 65：固定循环轨迹回放。

这份评测只验证当前 ProgressTracker 的分类和调度提示，不自动修改生产阈值。
每条轨迹都是结构化动作/观察，结果可保存为 JSONL 供后续真实 trace 对照。
"""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

from contracts import ToolAction, ToolObservation
from schemas.progress import ProgressTracker
import tracer as trace_store


ROOT = Path(__file__).resolve().parent.parent
OUTPUT = ROOT / "data" / "eval_reports" / "loop_stability_trajectory_v1.jsonl"
REAL_OUTPUT = ROOT / "data" / "eval_reports" / "loop_stability_real_trace_review_v1.jsonl"
ANNOTATION_FIELDS = (
    "expected_outcome",
    "false_positive",
    "false_negative",
    "review_status",
    "review_note",
)
TRACE_SIGNAL_EVENTS = {"progress_evaluated", "loop_decision"}
TRACE_ACTION_EVENTS = {"action_requested", "observation_received"}


TRAJECTORIES = [
    {
        "id": "pagination_progress",
        "description": "同一工具翻页且证据摘要持续变化",
        "expected": ["progress", "repeat_with_progress"],
        "actions": [
            {"id": "page-1", "query": "notes", "page": 1, "summary": "命中 A，下一页 cursor-2"},
            {"id": "page-2", "query": "notes", "page": 2, "summary": "命中 B，已到末页"},
        ],
    },
    {
        "id": "transient_retry",
        "description": "临时错误后同一逻辑动作成功",
        "expected": ["retryable_failure", "repeat_with_progress"],
        "actions": [
            {"id": "retry-1", "path": "notes.md", "ok": False, "retryable": True, "summary": "文件暂时被锁定"},
            {"id": "retry-2", "path": "notes.md", "ok": True, "summary": "文件已读取"},
        ],
    },
    {
        "id": "permanent_failure",
        "description": "不可重试错误重复出现后进入重规划提示",
        "expected": ["no_progress", "no_progress"],
        "actions": [
            {"id": "missing-1", "path": "missing.md", "ok": False, "summary": "文件不存在"},
            {"id": "missing-2", "path": "missing.md", "ok": False, "summary": "文件不存在"},
        ],
    },
    {
        "id": "pseudo_change",
        "description": "参数变化但结果和任务状态没有变化",
        "expected": ["progress", "no_progress", "no_progress"],
        "actions": [
            {"id": "query-a", "query": "a", "summary": "没有新增证据"},
            {"id": "query-b", "query": "b", "summary": "没有新增证据"},
            {"id": "query-c", "query": "c", "summary": "没有新增证据"},
        ],
    },
    {
        "id": "oscillation_no_state_change",
        "description": "A-B-A 回到旧动作且没有新状态",
        "expected": ["progress", "no_progress", "oscillation"],
        "actions": [
            {"id": "osc-a-1", "query": "a", "summary": "同一结果"},
            {"id": "osc-b-1", "query": "b", "summary": "同一结果"},
            {"id": "osc-a-2", "query": "a", "summary": "同一结果"},
        ],
    },
]


def _action(item: dict[str, object]) -> ToolAction:
    args = {
        key: value for key, value in item.items()
        if key not in {"id", "summary", "ok", "retryable", "error_kind"}
    }
    return ToolAction(id=str(item["id"]), name="search_files", args=args)


def _observation(action: ToolAction, item: dict[str, object]) -> ToolObservation:
    ok = bool(item.get("ok", True))
    retryable = bool(item.get("retryable", False))
    summary = str(item.get("summary") or "")
    return ToolObservation(
        action_id=action.id,
        operation_id="op-" + action.id,
        tool=action.name,
        ok=ok,
        content=summary,
        summary=summary,
        error_kind=("rate_limited" if retryable else "not_found") if not ok else None,
        retryable=retryable,
    )


def evaluate_trajectory(spec: dict[str, object]) -> dict[str, object]:
    tracker = ProgressTracker()
    signals = []
    for item in spec["actions"]:
        action = _action(item)
        signal = tracker.evaluate(
            action,
            _observation(action, item),
            retry_budget_remaining=1 if item.get("retryable") else 0,
        )
        signals.append(signal.to_dict())
    classifications = [signal["classification"] for signal in signals]
    return {
        "trajectory_id": spec["id"],
        "description": spec["description"],
        "expected_classifications": spec["expected"],
        "classifications": classifications,
        "decisions": [signal["decision"] for signal in signals],
        "streaks": [signal["streak"] for signal in signals],
        "classification_match": classifications == spec["expected"],
        "signals": signals,
    }


def run_evaluation(*, write_output: bool = False) -> dict[str, object]:
    started_at = datetime.now(timezone.utc).isoformat()
    rows = []
    for spec in TRAJECTORIES:
        row = evaluate_trajectory(spec)
        row["started_at"] = started_at
        rows.append(row)
    result = {
        "version": "loop_stability_trajectory_v1",
        "cases": len(rows),
        "matched": sum(bool(row["classification_match"]) for row in rows),
        "rows": rows,
        "threshold_calibration": "not_claimed",
    }
    if write_output:
        OUTPUT.parent.mkdir(parents=True, exist_ok=True)
        OUTPUT.write_text(
            "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows),
            encoding="utf-8",
        )
    return result


def _default_annotations() -> dict[str, object]:
    return {
        "expected_outcome": None,
        "false_positive": None,
        "false_negative": None,
        "review_status": "unreviewed",
        "review_note": "",
    }


def load_trace_annotations(path: str | Path | None) -> dict[str, dict[str, object]]:
    """读取人工复核标注；没有文件时返回空表，不修改生产策略。"""
    if not path:
        return {}
    source = Path(path)
    if not source.exists():
        raise FileNotFoundError(f"找不到 Trace 标注文件：{source}")
    raw = source.read_text(encoding="utf-8")
    if source.suffix.lower() == ".json":
        payload = json.loads(raw or "[]")
        items = payload if isinstance(payload, list) else [payload]
    else:
        items = [json.loads(line) for line in raw.splitlines() if line.strip()]
    annotations: dict[str, dict[str, object]] = {}
    for item in items:
        if not isinstance(item, dict):
            raise ValueError("Trace 标注必须是 JSON 对象")
        trace_id = str(item.get("trace_id") or item.get("id") or "").strip()
        if not trace_id:
            raise ValueError("Trace 标注缺少 trace_id")
        row = {key: item[key] for key in ANNOTATION_FIELDS if key in item}
        status = row.get("review_status", "unreviewed")
        if status not in {"unreviewed", "queued", "reviewed"}:
            raise ValueError(f"Trace {trace_id} 的 review_status 不合法：{status}")
        annotations[trace_id] = row
    return annotations


def _event_payload(event: dict[str, object]) -> dict[str, object]:
    detail = event.get("detail")
    if not isinstance(detail, str) or not detail.lstrip().startswith("{"):
        return {}
    try:
        payload = json.loads(detail)
    except (TypeError, json.JSONDecodeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _compact_trace_event(event: dict[str, object]) -> dict[str, object]:
    payload = _event_payload(event)
    streak = event.get("streak")
    if streak is None:
        streak = payload.get("streak")
    return {
        "sequence": event.get("sequence"),
        "event": event.get("event"),
        "round": event.get("round"),
        "action_id": event.get("action_id"),
        "action": payload.get("action") or event.get("action"),
        "tool": event.get("tool") or payload.get("tool") or payload.get("name"),
        "classification": event.get("classification") or payload.get("classification"),
        "decision": event.get("decision") or payload.get("decision"),
        "streak": streak,
    }


def evaluate_trace(trace: dict[str, object], annotation: dict[str, object] | None = None) -> dict[str, object]:
    """把一条生产 Trace 压缩成可人工复核的循环稳定性样本。"""
    events = [event for event in (trace.get("events") or []) if isinstance(event, dict)]
    signal_events = [
        _compact_trace_event(event)
        for event in events
        if event.get("event") in TRACE_SIGNAL_EVENTS
    ]
    action_events = [
        _compact_trace_event(event)
        for event in events
        if event.get("event") in TRACE_ACTION_EVENTS
    ]
    classifications = [
        event["classification"] for event in signal_events
        if event.get("classification")
    ]
    decisions = [
        event["decision"] for event in signal_events
        if event.get("decision")
    ]
    streaks = [event["streak"] for event in signal_events if event.get("streak") is not None]
    if signal_events:
        signal_status = "observed"
    elif action_events:
        signal_status = "missing_signal"
    else:
        signal_status = "no_action"
    labels = _default_annotations()
    labels.update(annotation or {})
    return {
        "trace_id": trace.get("id"),
        "session_id": trace.get("session_id"),
        "question_preview": str(trace.get("question") or "")[:120],
        "stopped_by": trace.get("stopped_by"),
        "rounds": trace.get("rounds"),
        "event_count": len(events),
        "action_events": action_events,
        "signal_events": signal_events,
        "classifications": classifications,
        "decisions": decisions,
        "streaks": streaks,
        "signal_status": signal_status,
        "annotations": labels,
    }


def run_real_trace_evaluation(
    *,
    limit: int = 50,
    trace_ids: list[str] | None = None,
    annotations_path: str | Path | None = None,
    write_output: bool = False,
) -> dict[str, object]:
    """从 Trace 存储读取真实运行，生成只含摘要和标注槽位的复核报告。"""
    annotations = load_trace_annotations(annotations_path)
    selected_ids = [str(value) for value in (trace_ids or []) if str(value).strip()]
    if selected_ids:
        summaries = []
        for trace_id in selected_ids:
            trace = trace_store.get_trace(trace_id)
            if trace is not None:
                summaries.append(trace)
    else:
        summaries = [
            trace
            for item in trace_store.list_traces(max(0, limit))
            for trace in [trace_store.get_trace(item["id"])]
            if trace is not None
        ]
    rows = [evaluate_trace(trace, annotations.get(str(trace.get("id")))) for trace in summaries]
    result = {
        "version": "loop_stability_real_trace_review_v1",
        "source": "traces",
        "cases": len(rows),
        "signal_observed": sum(row["signal_status"] == "observed" for row in rows),
        "needs_review": sum(row["signal_status"] != "observed" for row in rows),
        "reviewed": sum(row["annotations"]["review_status"] == "reviewed" for row in rows),
        "rows": rows,
        "threshold_calibration": "not_claimed",
    }
    if write_output:
        REAL_OUTPUT.parent.mkdir(parents=True, exist_ok=True)
        REAL_OUTPUT.write_text(
            "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows),
            encoding="utf-8",
        )
    return result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--write", action="store_true", help="写入固定轨迹回放 JSONL")
    parser.add_argument("--real", action="store_true", help="读取真实 Trace 并生成复核摘要")
    parser.add_argument("--write-real", action="store_true", help="写入真实 Trace 复核 JSONL")
    parser.add_argument("--limit", type=int, default=50, help="真实 Trace 最多读取条数")
    parser.add_argument("--trace-id", action="append", help="只评测指定 Trace，可重复传入")
    parser.add_argument("--annotations", help="人工标注 JSON/JSONL 文件")
    args = parser.parse_args()
    if args.real:
        result = run_real_trace_evaluation(
            limit=args.limit,
            trace_ids=args.trace_id,
            annotations_path=args.annotations,
            write_output=args.write_real,
        )
        print(json.dumps({key: value for key, value in result.items() if key != "rows"}, ensure_ascii=False, indent=2))
        return 0
    result = run_evaluation(write_output=args.write)
    print(json.dumps({key: value for key, value in result.items() if key != "rows"}, ensure_ascii=False, indent=2))
    return 0 if result["matched"] == result["cases"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
