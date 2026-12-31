"""固定延迟轨迹回放与 baseline/candidate 质量护栏。

默认使用确定性的合成轨迹验证评测协议；它不调用模型，也不把合成样本当成
生产阈值。线上或历史 Trace 可以按同样的 scenario 行格式导出后，用
``--baseline`` 和 ``--candidate`` 做成对比较。
"""

from __future__ import annotations

import argparse
import json
import math
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import tracer

trace_store = tracer


ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUTPUT = ROOT / "data" / "eval_reports" / "latency_trace_replay_v1.json"
VERSION = "latency_trace_replay_v1"
QUALITY_FIELDS = ("task_success", "answer_quality", "tool_correct", "security_pass")


SCENARIOS = (
    {"id": "direct", "category": "direct", "queue": 0.05, "context": 0.05,
     "model": [("direct", 0.80)], "tools": [], "tokens": 180},
    {"id": "single_tool_react", "category": "react", "queue": 0.08, "context": 0.08,
     "model": [("execute", 0.45), ("finalize", 0.30)],
     "tools": [("read_file", 0.45, False)], "tokens": 420},
    {"id": "multi_tool_plan", "category": "plan", "queue": 0.10, "context": 0.12,
     "model": [("plan", 0.35), ("finalize", 0.40)],
     "tools": [("read_file", 0.65, True), ("search_files", 0.50, True)], "tokens": 720},
    {"id": "reflection", "category": "reflection", "queue": 0.09, "context": 0.10,
     "model": [("execute", 0.40), ("reflect", 0.55), ("finalize", 0.25)],
     "tools": [("read_file", 0.35, False)], "tokens": 650},
    {"id": "retry", "category": "retry", "queue": 0.07, "context": 0.07,
     "model": [("execute", 0.40), ("finalize", 0.25)],
     "tools": [("read_file", 0.25, False), ("read_file", 0.28, False)],
     "retry_count": 1, "tokens": 460},
    {"id": "parallel_read", "category": "parallel", "queue": 0.11, "context": 0.10,
     "model": [("plan", 0.30), ("finalize", 0.25)],
     "tools": [("read_file", 0.80, True), ("read_file", 0.42, True),
               ("read_file", 0.58, True)], "tokens": 680},
    {"id": "context_compression", "category": "context", "queue": 0.06, "context": 0.52,
     "model": [("execute", 0.48)], "tools": [], "tokens": 900},
    {"id": "checkpoint_resume", "category": "checkpoint", "queue": 0.05, "context": 0.20,
     "model": [("execute", 0.38), ("finalize", 0.22)],
     "tools": [("read_file", 0.24, False)], "tokens": 500},
)


def _latency_summary(values: list[float]) -> dict[str, Any]:
    return tracer._latency_summary(values)


def _quality(success: bool = True, answer: float = 1.0, tool: bool = True,
             security: bool = True) -> dict[str, Any]:
    return {
        "task_success": int(success),
        "answer_quality": round(float(answer), 3),
        "tool_correct": int(tool),
        "security_pass": int(security),
    }


def _scenario_row(spec: dict[str, Any], arm: str) -> dict[str, Any]:
    """Build one deterministic summary using the same critical-path rule as Trace."""
    speed = 0.86 if arm == "candidate" else 1.0
    events: list[dict[str, Any]] = []
    for stage, seconds in spec["model"]:
        events.append({
            "event": "model_call", "seconds": round(seconds * speed, 6),
            "detail": json.dumps({"stage": stage}),
        })
    for tool, seconds, parallel in spec.get("tools", []):
        events.append({
            "event": "tool_call", "tool": tool, "seconds": round(seconds * speed, 6),
            "detail": json.dumps({"parallel": parallel, "name": tool}),
        })
    context = round(spec["context"] * speed, 6)
    critical = tracer._critical_path_seconds(events, context)
    finalize = 0.04 * speed
    e2e = round(spec["queue"] * speed + critical + finalize, 6)
    ttft = round((spec["queue"] + spec["context"] + spec["model"][0][1] * 0.35) * speed, 6)
    model_calls = len(spec["model"])
    tool_calls = len(spec.get("tools", []))
    total_tokens = round(spec["tokens"] * (0.98 if arm == "candidate" else 1.0))
    return {
        "scenario_id": spec["id"],
        "category": spec["category"],
        "arm": arm,
        "e2e_seconds": e2e,
        "ttft_seconds": ttft,
        "critical_path_seconds": critical,
        "queue_wait_seconds": round(spec["queue"] * speed, 6),
        "context_seconds": context,
        "model_calls": model_calls,
        "tool_calls": tool_calls,
        "retry_count": int(spec.get("retry_count", 0)),
        "total_tokens": total_tokens,
        "cost_units": round(total_tokens / 1000, 6),
        "quality": _quality(),
        "event_count": len(events),
        "synthetic": True,
    }


def summarize_rows(rows: list[dict[str, Any]]) -> dict[str, Any]:
    def values(key: str) -> list[float]:
        return [
            value for row in rows
            if (value := _nonnegative_number(row.get(key))) is not None
        ]

    quality = {}
    for field in QUALITY_FIELDS:
        observed = [
            value for row in rows
            if (value := _quality_number((row.get("quality") or {}).get(field))) is not None
        ]
        quality[field] = round(sum(observed) / len(observed), 3) if observed else None
    return {
        "cases": len(rows),
        "latency": {
            "e2e_seconds": _latency_summary(values("e2e_seconds")),
            "ttft_seconds": _latency_summary(values("ttft_seconds")),
            "critical_path_seconds": _latency_summary(values("critical_path_seconds")),
            "queue_wait_seconds": _latency_summary(values("queue_wait_seconds")),
        },
        "model_calls": sum(int(row.get("model_calls", 0)) for row in rows),
        "tool_calls": sum(int(row.get("tool_calls", 0)) for row in rows),
        "retry_count": sum(int(row.get("retry_count", 0)) for row in rows),
        "total_tokens": sum(int(row.get("total_tokens", 0)) for row in rows),
        "cost_units": round(sum(float(row.get("cost_units", 0)) for row in rows), 6),
        "quality": quality,
    }


def build_synthetic_report(arm: str) -> dict[str, Any]:
    if arm not in {"baseline", "candidate"}:
        raise ValueError("arm must be baseline or candidate")
    rows = [_scenario_row(spec, arm) for spec in SCENARIOS]
    return {
        "version": VERSION,
        "started_at": datetime.now(timezone.utc).isoformat(),
        "arm": arm,
        "source": "synthetic_fixed_scenarios",
        "synthetic": True,
        "threshold_calibration": "not_claimed",
        "scenarios": rows,
        "summary": summarize_rows(rows),
    }


def load_quality_annotations(path: str | Path | None) -> dict[str, dict[str, Any]]:
    """Load annotations keyed by trace_id; JSON object maps are also accepted."""
    if not path:
        return {}
    source = Path(path)
    raw = source.read_text(encoding="utf-8")
    if source.suffix.lower() == ".jsonl":
        items = [json.loads(line) for line in raw.splitlines() if line.strip()]
    else:
        payload = json.loads(raw or "[]")
        if isinstance(payload, dict):
            items = [
                {"trace_id": key, **value}
                for key, value in payload.items()
                if isinstance(value, dict)
            ]
        else:
            items = payload if isinstance(payload, list) else [payload]
    annotations = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        trace_id = str(item.get("trace_id") or item.get("id") or "").strip()
        if trace_id:
            annotations[trace_id] = item
    return annotations


def _quality_number(value: Any) -> float | None:
    if isinstance(value, bool):
        return float(value)
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) and 0.0 <= number <= 1.0 else None


def _nonnegative_number(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) and number >= 0.0 else None


def _delta(before: Any, after: Any) -> float | None:
    before_value = _nonnegative_number(before)
    after_value = _nonnegative_number(after)
    if before_value is None or after_value is None:
        return None
    return round(after_value - before_value, 6)


def _quality_annotation(annotation: dict[str, Any]) -> tuple[dict[str, float], list[str]]:
    quality = {}
    errors = []
    for field in QUALITY_FIELDS:
        if field not in annotation or annotation[field] is None:
            continue
        value = _quality_number(annotation[field])
        if value is None:
            errors.append(field)
        else:
            quality[field] = int(value) if field != "answer_quality" else round(value, 3)
    return quality, errors


def quality_annotation_template(report: dict[str, Any]) -> list[dict[str, Any]]:
    """Create an editable template without inventing any quality judgment."""
    rows = report.get("scenarios") or []
    return [{
        "trace_id": row.get("trace_id"),
        "scenario_id": row.get("scenario_id"),
        "category": row.get("category"),
        "task_success": None,
        "answer_quality": None,
        "tool_correct": None,
        "security_pass": None,
        "review_note": "",
    } for row in rows]


def _infer_category(trace: dict[str, Any], events: list[dict[str, Any]]) -> str:
    stages = {
        str((tracer._event_payload(event.get("detail")) or {}).get("stage"))
        for event in events if event.get("event") == "model_call"
    }
    if "reflect" in stages:
        return "reflection"
    if "plan" in stages:
        return "plan"
    if any(event.get("event") in {"tool_call", "observation_received"} for event in events):
        return "react"
    return "direct"


def _real_trace_row(trace: dict[str, Any], annotation: dict[str, Any], arm: str) -> dict[str, Any]:
    events = [event for event in trace.get("events", []) if isinstance(event, dict)]
    model_events = [event for event in events if event.get("event") == "model_call"]
    tool_events = [
        event for event in events
        if event.get("event") in {"observation_received", "tool_call"}
    ]
    operation_attempts: dict[str, set[int]] = {}
    for event in tool_events:
        payload = tracer._event_payload(event.get("detail"))
        operation_id = str(payload.get("operation_id") or event.get("action_id") or "")
        attempt = int(payload.get("attempt") or 1)
        if operation_id:
            operation_attempts.setdefault(operation_id, set()).add(attempt)
    retry_count = sum(max(attempts) - 1 for attempts in operation_attempts.values())
    context_seconds = tracer._context_seconds(
        json.dumps(trace.get("context_packs") or [], ensure_ascii=False)
    )
    critical_events = [
        {
            "event": event.get("event"),
            "seconds": event.get("seconds"),
            "detail": event.get("detail"),
        }
        for event in events
    ]
    ttft_values = [
        tracer._event_payload(event.get("detail")).get("ttft_seconds")
        for event in model_events
    ]
    ttft_values = [
        normalised for raw_value in ttft_values
        if (normalised := _nonnegative_number(raw_value)) is not None
    ]
    quality, quality_errors = _quality_annotation(annotation)
    row = {
        "scenario_id": str(annotation.get("scenario_id") or trace.get("id")),
        "trace_id": trace.get("id"),
        "category": str(annotation.get("category") or _infer_category(trace, events)),
        "arm": arm,
        "e2e_seconds": trace.get("seconds"),
        "ttft_seconds": min(ttft_values) if ttft_values else None,
        "critical_path_seconds": tracer._critical_path_seconds(
            critical_events, context_seconds
        ),
        "queue_wait_seconds": trace.get("queue_wait_seconds"),
        "context_seconds": context_seconds,
        "model_calls": len(model_events),
        "tool_calls": len(tool_events),
        "retry_count": retry_count,
        "total_tokens": int(trace.get("tokens") or 0),
        "cost_units": round(int(trace.get("tokens") or 0) / 1000, 6),
        "cost_is_token_proxy": True,
        "quality": quality,
        "quality_annotation_status": (
            "invalid" if quality_errors else
            "complete" if set(quality) == set(QUALITY_FIELDS) else "missing"
        ),
        "quality_annotation_errors": quality_errors,
        "event_count": len(events),
        "stopped_by": trace.get("stopped_by"),
        "synthetic": False,
    }
    return row


def _trace_is_since(created_at: Any, cutoff: datetime) -> bool:
    try:
        value = datetime.strptime(str(created_at), "%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError):
        return False
    return value >= cutoff


def build_real_report(
    arm: str, *, limit: int = 50, owner: str | None = None,
    trace_ids: list[str] | None = None,
    annotations_path: str | Path | None = None, days: int | None = None,
) -> dict[str, Any]:
    """Export real SQLite Trace rows into the paired replay report format."""
    if arm not in {"baseline", "candidate"}:
        raise ValueError("arm must be baseline or candidate")
    annotations = load_quality_annotations(annotations_path)
    selected_ids = [str(value) for value in (trace_ids or []) if str(value).strip()]
    if selected_ids:
        traces = [
            trace_store.get_trace(trace_id, owner=owner)
            for trace_id in selected_ids
        ]
        traces = [trace for trace in traces if trace is not None]
    else:
        summaries = trace_store.list_traces(max(0, limit), owner=owner)
        if days is not None:
            cutoff = datetime.now() - timedelta(days=max(0, days))
            summaries = [
                item for item in summaries
                if _trace_is_since(item.get("created_at"), cutoff)
            ]
        traces = [
            trace_store.get_trace(item["id"], owner=owner)
            for item in summaries
        ]
        traces = [trace for trace in traces if trace is not None]
    rows = [
        _real_trace_row(trace, annotations.get(str(trace.get("id")), {}), arm)
        for trace in traces
    ]
    return {
        "version": VERSION,
        "started_at": datetime.now(timezone.utc).isoformat(),
        "arm": arm,
        "source": "traces",
        "owner": owner,
        "days": days,
        "synthetic": False,
        "threshold_calibration": "not_claimed",
        "quality_annotation_file": str(annotations_path) if annotations_path else None,
        "annotation_coverage": {
            "cases": len(rows),
            "complete": sum(row["quality_annotation_status"] == "complete" for row in rows),
        },
        "scenarios": rows,
        "summary": summarize_rows(rows),
    }


def _indexed_rows(report: dict[str, Any]) -> dict[str, dict[str, Any]]:
    rows = report.get("scenarios")
    if not isinstance(rows, list) or not rows:
        raise ValueError("report.scenarios must be a non-empty list")
    indexed: dict[str, dict[str, Any]] = {}
    for row in rows:
        scenario_id = str(row.get("scenario_id") or "")
        if not scenario_id or scenario_id in indexed:
            raise ValueError(f"duplicate or missing scenario_id: {scenario_id!r}")
        indexed[scenario_id] = row
    return indexed


def compare_reports(baseline: dict[str, Any], candidate: dict[str, Any]) -> dict[str, Any]:
    old = _indexed_rows(baseline)
    new = _indexed_rows(candidate)
    if set(old) != set(new):
        missing = sorted(set(old) - set(new))
        extra = sorted(set(new) - set(old))
        raise ValueError(f"scenario sets differ: missing={missing}, extra={extra}")

    missing_latency = sorted({
        field for row in list(old.values()) + list(new.values())
        for field in ("e2e_seconds", "ttft_seconds", "critical_path_seconds")
        if _nonnegative_number(row.get(field)) is None
    })
    pairs = []
    for scenario_id in sorted(old):
        before, after = old[scenario_id], new[scenario_id]
        quality_before = before.get("quality") or {}
        quality_after = after.get("quality") or {}
        quality_regressions = []
        for field in QUALITY_FIELDS:
            before_value = _quality_number(quality_before.get(field))
            after_value = _quality_number(quality_after.get(field))
            if (before_value is not None and after_value is not None and
                    after_value < before_value):
                quality_regressions.append(field)
        pairs.append({
            "scenario_id": scenario_id,
            "e2e_delta_seconds": _delta(
                before.get("e2e_seconds"), after.get("e2e_seconds")
            ),
            "ttft_delta_seconds": _delta(
                before.get("ttft_seconds"), after.get("ttft_seconds")
            ),
            "critical_path_delta_seconds": _delta(
                before.get("critical_path_seconds"), after.get("critical_path_seconds")
            ),
            "token_delta": int(after.get("total_tokens", 0)) - int(before.get("total_tokens", 0)),
            "cost_delta": _delta(
                before.get("cost_units", 0), after.get("cost_units", 0)
            ),
            "quality_regressions": quality_regressions,
        })

    old_summary = summarize_rows(list(old.values()))
    new_summary = summarize_rows(list(new.values()))
    old_p95 = old_summary["latency"]["e2e_seconds"]["p95"]
    new_p95 = new_summary["latency"]["e2e_seconds"]["p95"]
    old_ttft = old_summary["latency"]["ttft_seconds"]["p95"]
    new_ttft = new_summary["latency"]["ttft_seconds"]["p95"]
    quality_regressions = sorted({
        field for pair in pairs for field in pair["quality_regressions"]
    })
    missing_quality = sorted({
        field for row in list(old.values()) + list(new.values())
        for field in QUALITY_FIELDS
        if field not in (row.get("quality") or {}) or
        (row.get("quality") or {}).get(field) is None
    })
    invalid_quality = sorted({
        field for row in list(old.values()) + list(new.values())
        for field in QUALITY_FIELDS
        if field in (row.get("quality") or {}) and
        (row.get("quality") or {}).get(field) is not None and
        _quality_number((row.get("quality") or {}).get(field)) is None
    } | {
        field for row in list(old.values()) + list(new.values())
        for field in row.get("quality_annotation_errors", [])
        if field in QUALITY_FIELDS
    })
    missing_cost = [
        row["scenario_id"] for row in list(old.values()) + list(new.values())
        if "cost_units" not in row
    ]
    cost_guard = not missing_cost and new_summary["cost_units"] <= old_summary["cost_units"]
    performance_guard = (
        not missing_latency and old_p95 is not None and new_p95 is not None and
        old_ttft is not None and new_ttft is not None and
        new_p95 <= old_p95 and new_ttft <= old_ttft
    )
    quality_guard = not quality_regressions and not missing_quality and not invalid_quality
    return {
        "baseline_arm": baseline.get("arm", "baseline"),
        "candidate_arm": candidate.get("arm", "candidate"),
        "scenario_count": len(pairs),
        "performance_guard": {
            "passed": performance_guard,
            "missing_fields": missing_latency,
            "baseline_e2e_p95": old_p95,
            "candidate_e2e_p95": new_p95,
            "baseline_ttft_p95": old_ttft,
            "candidate_ttft_p95": new_ttft,
        },
        "quality_guard": {
            "passed": quality_guard,
            "regressions": quality_regressions,
            "missing_fields": missing_quality,
            "invalid_fields": invalid_quality,
        },
        "cost_guard": {
            "passed": cost_guard,
            "missing_scenarios": sorted(set(missing_cost)),
            "baseline_cost_units": old_summary["cost_units"],
            "candidate_cost_units": new_summary["cost_units"],
        },
        "passed": performance_guard and quality_guard and cost_guard,
        "threshold_calibration": "not_claimed",
        "pairs": pairs,
    }


def run_self_test() -> dict[str, Any]:
    baseline = build_synthetic_report("baseline")
    candidate = build_synthetic_report("candidate")
    return {
        "version": VERSION,
        "source": "synthetic_fixed_scenarios",
        "synthetic": True,
        "baseline": baseline,
        "candidate": candidate,
        "comparison": compare_reports(baseline, candidate),
    }


def _load(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"report must be an object: {path}")
    return payload


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="回放固定延迟 Trace 并比较质量护栏")
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--candidate", type=Path)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--real", action="store_true", help="从 SQLite Trace 导出单个 arm")
    parser.add_argument("--arm", choices=("baseline", "candidate"))
    parser.add_argument("--limit", type=int, default=50)
    parser.add_argument("--days", type=int)
    parser.add_argument("--owner", help="只导出指定账号的 Trace")
    parser.add_argument("--trace-id", action="append", dest="trace_ids")
    parser.add_argument("--annotations", type=Path, help="质量标注 JSON/JSONL")
    parser.add_argument("--write-annotations-template", type=Path)
    args = parser.parse_args(argv)

    if bool(args.baseline) != bool(args.candidate):
        parser.error("--baseline 和 --candidate 必须同时提供")
    if args.real and (args.baseline or args.candidate or args.self_test):
        parser.error("--real 不能和 --baseline/--candidate/--self-test 同时使用")
    if args.real:
        if not args.arm:
            parser.error("--real 必须提供 --arm baseline 或 candidate")
        result = build_real_report(
            args.arm, limit=args.limit, owner=args.owner,
            trace_ids=args.trace_ids, annotations_path=args.annotations,
            days=args.days,
        )
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(
            json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        if args.write_annotations_template:
            args.write_annotations_template.parent.mkdir(parents=True, exist_ok=True)
            args.write_annotations_template.write_text(
                json.dumps(quality_annotation_template(result), ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
        print(json.dumps({
            "arm": args.arm,
            "cases": result["annotation_coverage"]["cases"],
            "quality_complete": result["annotation_coverage"]["complete"],
            "output": str(args.output),
            "annotations_template": (
                str(args.write_annotations_template)
                if args.write_annotations_template else None
            ),
            "threshold_calibration": result["threshold_calibration"],
        }, ensure_ascii=False))
        return 0
    result = run_self_test() if args.self_test or not args.baseline else {
        "version": VERSION,
        "source": "report_pair",
        "synthetic": False,
        "baseline": _load(args.baseline),
        "candidate": _load(args.candidate),
    }
    if "comparison" not in result:
        result["comparison"] = compare_reports(result["baseline"], result["candidate"])
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({
        "passed": result["comparison"]["passed"],
        "scenarios": result["comparison"]["scenario_count"],
        "output": str(args.output),
        "threshold_calibration": result["comparison"]["threshold_calibration"],
    }, ensure_ascii=False))
    return 0 if result["comparison"]["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
