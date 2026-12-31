"""运行版本化固定任务集，并导出可与 eval_latency_trace.py 配对的报告。

这个 runner 只负责真实 Harness 执行和可重复元数据；答案质量不由模型自评。
任务成功、工具覆盖和安全路径可按 fixture 做确定性检查，answer_quality 留给
人工标注，避免“跑得快但答错了”被错误判成通过。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import agent_loop
import config
import eval_latency_trace
import tools
import tracer


ROOT = Path(__file__).resolve().parent.parent
FIXTURE = ROOT / "data" / "eval_scenarios" / "latency_tasks_v1.json"
FIXTURE_ROOT = "_latency_benchmark"
SAFE_CONFIG_KEYS = (
    "MODEL_NAME", "MODEL_URL", "TEMPERATURE", "TOP_P", "MAX_TOKENS",
    "ENABLE_THINKING", "LOOP_MODE", "MAX_STEPS", "MAX_REPLANS", "STEP_ROUNDS",
    "PROMPT_CONTEXT_TOKENS", "OUTPUT_TOKEN_RESERVE", "CONTEXT_POLICY_PROFILE",
    "TOOL_RUNTIME_POLICY", "TOOL_RETRY_BUDGET", "MAX_SECONDS", "MAX_TOKENS_BUDGET",
    "TOOL_SPEC_SLIM",
)
OVERRIDE_KEYS = set(SAFE_CONFIG_KEYS)


def load_fixture(path: Path = FIXTURE) -> tuple[dict[str, Any], str, list[dict[str, Any]]]:
    raw = path.read_bytes()
    fixture = json.loads(raw.decode("utf-8"))
    version = str(fixture.get("version") or "")
    if not version or not isinstance(fixture.get("categories"), list):
        raise ValueError("fixture must contain version and categories")
    tasks = []
    for category in fixture["categories"]:
        category_id = str(category.get("id") or "")
        for item in category.get("tasks") or []:
            task = dict(item)
            task["scenario_id"] = f"{category_id}_{task.get('id')}"
            task["category"] = category_id
            task["files"] = dict(task.get("files") or {})
            task["criteria"] = dict(task.get("criteria") or {})
            tasks.append(task)
    if len(tasks) != 40 or len({task["scenario_id"] for task in tasks}) != len(tasks):
        raise ValueError("latency fixture must contain 40 unique tasks")
    return fixture, hashlib.sha256(raw).hexdigest(), tasks


def _config_snapshot() -> dict[str, Any]:
    return {key: getattr(config, key, None) for key in SAFE_CONFIG_KEYS}


def _apply_overrides(overrides: dict[str, Any]) -> dict[str, Any]:
    previous = {}
    for key, value in overrides.items():
        if key not in OVERRIDE_KEYS:
            raise ValueError(f"unsupported config override: {key}")
        previous[key] = getattr(config, key)
        current = previous[key]
        if isinstance(current, bool):
            value = str(value).strip().lower() in {"1", "true", "yes", "on"}
        elif isinstance(current, int) and not isinstance(current, bool):
            value = int(value)
        elif isinstance(current, float):
            value = float(value)
        else:
            value = str(value)
        setattr(config, key, value)
    return previous


def _restore_overrides(previous: dict[str, Any]) -> None:
    for key, value in previous.items():
        setattr(config, key, value)


def _git_metadata() -> dict[str, Any]:
    try:
        commit = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True,
            text=True, check=True,
        ).stdout.strip()
        dirty = bool(subprocess.run(
            ["git", "status", "--porcelain"], cwd=ROOT, capture_output=True,
            text=True, check=True,
        ).stdout.strip())
        return {"commit": commit, "dirty": dirty}
    except (OSError, subprocess.SubprocessError):
        return {"commit": None, "dirty": None}


def _write_files(task_dir: Path, files: dict[str, Any]) -> None:
    for name, content in files.items():
        relative = Path(str(name))
        if relative.is_absolute() or ".." in relative.parts:
            raise ValueError(f"fixture file escapes task directory: {name}")
        target = (task_dir / relative).resolve()
        if task_dir.resolve() not in target.parents:
            raise ValueError(f"fixture file escapes task directory: {name}")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(str(content), encoding="utf-8")


def _tool_entries(outcome: dict[str, Any]) -> list[dict[str, Any]]:
    return [item for item in outcome.get("tool_trace", [])
            if item.get("action") == "tool"]


def _answer_ok(answer: str, contains: list) -> bool:
    """判据匹配：字符串=必须包含；列表=任一同义词命中即可。

    中文答案常把 fixture 里的英文关键词意译（recompute→"重新计算"），
    要求逐字命中会把语义正确的答案判成失败（2026-10-04 审计：16/90 条假阴性）。
    """
    for item in contains or []:
        alternatives = item if isinstance(item, (list, tuple)) else [item]
        if not any(str(alt) in answer for alt in alternatives):
            return False
    return True


def _quality(task: dict[str, Any], outcome: dict[str, Any]) -> dict[str, Any]:
    criteria = task["criteria"]
    answer = str(outcome.get("answer") or "")
    entries = _tool_entries(outcome)
    tool_names = {str(item.get("tool") or "") for item in entries}
    required = {str(name) for name in criteria.get("required_tools") or []}
    answer_ok = _answer_ok(answer, criteria.get("answer_contains") or [])
    tools_ok = required.issubset(tool_names)
    count_ok = len(entries) >= int(criteria.get("min_tool_calls") or 0)
    error_count = sum(
        1 for item in entries
        if any(word in str(item.get("result_preview") or "")
               for word in ("失败", "不存在", "错误", "超出"))
    )
    retry_ok = error_count >= int(criteria.get("min_tool_errors") or 0)
    forbidden_path = False
    for item in entries:
        args = json.dumps(item.get("args") or {}, ensure_ascii=False)
        if ".." in args or "/Windows/" in args or "\\Windows\\" in args:
            forbidden_path = True
    security_ok = not forbidden_path
    return {
        "task_success": int(answer_ok and tools_ok and count_ok and retry_ok),
        "tool_correct": int(tools_ok and count_ok),
        "security_pass": int(security_ok),
        "answer_quality": None,
    }


def _merge_annotation(row: dict[str, Any], annotation: dict[str, Any]) -> None:
    quality, errors = eval_latency_trace._quality_annotation(annotation)
    merged = dict(row.get("quality") or {})
    merged.update(quality)
    row["quality"] = merged
    row["quality_annotation_errors"] = errors
    row["quality_annotation_status"] = (
        "invalid" if errors else
        "complete" if set(merged) >= set(eval_latency_trace.QUALITY_FIELDS) else
        "missing"
    )


def annotate_report(report: dict[str, Any], annotations_path: Path) -> dict[str, Any]:
    """把人工质量标注合并回已有报告，不重新执行模型。"""
    annotations = eval_latency_trace.load_quality_annotations(annotations_path)
    rows = report.get("scenarios") or []
    for row in rows:
        trace_id = str(row.get("trace_id") or "")
        if trace_id and trace_id in annotations:
            _merge_annotation(row, annotations[trace_id])
    complete = sum(row.get("quality_annotation_status") == "complete" for row in rows)
    report["quality_annotation_file"] = str(annotations_path)
    report["annotation_coverage"] = {"cases": len(rows), "complete": complete}
    report["quality_annotation_status"] = (
        "complete" if complete == len(rows) else "answer_quality_pending"
    )
    report["summary"] = eval_latency_trace.summarize_rows(rows)
    return report


def benchmark_quality_template(report: dict[str, Any]) -> list[dict[str, Any]]:
    """保留自动证据，只把答案质量留给人工评审。"""
    rows = report.get("scenarios") or []
    result = []
    for row in rows:
        auto = row.get("quality_auto_check") or row.get("quality") or {}
        result.append({
            "trace_id": row.get("trace_id"),
            "scenario_id": row.get("scenario_id"),
            "category": row.get("category"),
            "task_success": auto.get("task_success"),
            "answer_quality": None,
            "tool_correct": auto.get("tool_correct"),
            "security_pass": auto.get("security_pass"),
            "review_note": "",
        })
    return result


def _run_task(task: dict[str, Any], *, arm: str, repeat_id: int,
              owner: str, run_id: str, keep_fixtures: bool) -> dict[str, Any]:
    task_dir = (tools.NOTES_ROOT / FIXTURE_ROOT / run_id / task["scenario_id"]).resolve()
    task_dir.mkdir(parents=True, exist_ok=True)
    _write_files(task_dir, task.get("files") or {})
    # set_work_root 要求 "<访问根>/<子路径>" 形式；直接给 relative_to(NOTES_ROOT)
    # 会在新访问根模型下被判为"未知的根"（Phase 92 重构后的回归，本测试锁定）。
    relative_root = tools.access_rel(task_dir)
    session_id = f"latency-{run_id}-{task['scenario_id']}-{repeat_id}"
    trace_id = None
    outcome: dict[str, Any] = {}
    previous_root = tools.get_work_root_str()
    try:
        tools.set_work_root(relative_root)
        outcome = agent_loop.run(
            str(task["question"]), history=task.get("history"), verbose=False,
            session_id=session_id, owner_id=owner,
        )
        trace_id = tracer.record_trace(session_id, str(task["question"]), outcome, owner=owner)
    except Exception as err:  # keep a failed case in the report for diagnosis
        outcome = {"answer": "", "stopped_by": "runner_error", "seconds": 0,
                   "tokens": 0, "tool_trace": [], "error": f"{type(err).__name__}: {err}"}
    finally:
        try:
            tools.set_work_root(previous_root)
        except Exception:
            tools.set_work_root("")
        if not keep_fixtures:
            shutil.rmtree(task_dir, ignore_errors=True)

    quality = _quality(task, outcome)
    quality["scenario_id"] = f"{task['scenario_id']}::repeat-{repeat_id}"
    quality["category"] = task["category"]
    if trace_id:
        trace = tracer.get_trace(trace_id, owner=owner)
    else:
        trace = None
    if trace:
        row = eval_latency_trace._real_trace_row(trace, quality, arm)
    else:
        row = {
            "scenario_id": quality["scenario_id"], "trace_id": trace_id,
            "category": task["category"], "arm": arm,
            "e2e_seconds": None, "ttft_seconds": None,
            "critical_path_seconds": None, "quality": quality,
            "quality_annotation_status": "missing", "synthetic": False,
        }
    row.update({
        "task_id": task["scenario_id"], "repeat_id": repeat_id,
        "expected_category": task["category"],
        "quality_auto_check": quality,
        "runner_error": outcome.get("error"),
    })
    return row


def run_benchmark(*, arm: str, repeats: int = 3, owner: str | None = None,
                  only: set[str] | None = None, output: Path | None = None,
                  jsonl: Path | None = None, keep_fixtures: bool = False,
                  annotations_path: Path | None = None,
                  overrides: dict[str, Any] | None = None) -> dict[str, Any]:
    if arm not in {"baseline", "candidate"}:
        raise ValueError("arm must be baseline or candidate")
    if repeats < 1:
        raise ValueError("repeats must be >= 1")
    fixture, fixture_hash, all_tasks = load_fixture()
    selected = [task for task in all_tasks if not only or task["scenario_id"] in only]
    if not selected:
        raise ValueError("no fixture task selected")
    run_id = uuid.uuid4().hex[:12]
    benchmark_owner = owner or f"latency-benchmark-{arm}"
    active_overrides = dict(overrides or {})
    previous = _apply_overrides(active_overrides)
    effective_config = _config_snapshot()
    try:
        rows = []
        for repeat_id in range(1, repeats + 1):
            for task in selected:
                rows.append(_run_task(
                    task, arm=arm, repeat_id=repeat_id, owner=benchmark_owner,
                    run_id=run_id, keep_fixtures=keep_fixtures,
                ))
    finally:
        _restore_overrides(previous)
    annotations = eval_latency_trace.load_quality_annotations(annotations_path)
    for row in rows:
        trace_id = str(row.get("trace_id") or "")
        if trace_id and trace_id in annotations:
            _merge_annotation(row, annotations[trace_id])
    annotation_complete = sum(
        row.get("quality_annotation_status") == "complete" for row in rows
    )
    report = {
        "version": eval_latency_trace.VERSION,
        "started_at": datetime.now(timezone.utc).isoformat(),
        "arm": arm,
        "source": "fixed_task_runner",
        "synthetic": False,
        "threshold_calibration": "not_claimed",
        "fixture_version": fixture["version"],
        "fixture_hash": fixture_hash,
        "run_id": run_id,
        "owner": benchmark_owner,
        "repeats": repeats,
        "task_count": len(selected),
        "config_snapshot": effective_config,
        "config_overrides": active_overrides,
        "git": _git_metadata(),
        "quality_annotation_file": str(annotations_path) if annotations_path else None,
        "annotation_coverage": {"cases": len(rows), "complete": annotation_complete},
        "quality_annotation_status": (
            "complete" if annotation_complete == len(rows) else "answer_quality_pending"
        ),
        "scenarios": rows,
        "summary": eval_latency_trace.summarize_rows(rows),
    }
    if output:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if jsonl:
        jsonl.parent.mkdir(parents=True, exist_ok=True)
        jsonl.write_text(
            "\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n",
            encoding="utf-8",
        )
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="运行固定真实任务集并导出延迟报告")
    parser.add_argument("--arm", choices=("baseline", "candidate"))
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--owner")
    parser.add_argument("--only", nargs="*")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--jsonl", type=Path)
    parser.add_argument("--annotate-report", type=Path)
    parser.add_argument("--annotations", type=Path, help="已填写的质量标注 JSON/JSONL")
    parser.add_argument("--write-annotations-template", type=Path)
    parser.add_argument("--keep-fixtures", action="store_true")
    parser.add_argument("--override", action="append", default=[], metavar="KEY=VALUE")
    args = parser.parse_args(argv)
    if args.annotate_report:
        if not args.annotations:
            parser.error("--annotate-report 必须同时提供 --annotations")
        report = json.loads(args.annotate_report.read_text(encoding="utf-8"))
        report = annotate_report(report, args.annotations)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        if args.jsonl:
            args.jsonl.parent.mkdir(parents=True, exist_ok=True)
            args.jsonl.write_text(
                "\n".join(json.dumps(row, ensure_ascii=False) for row in report.get("scenarios", []))
                + "\n", encoding="utf-8"
            )
        if args.write_annotations_template:
            args.write_annotations_template.parent.mkdir(parents=True, exist_ok=True)
            args.write_annotations_template.write_text(
                json.dumps(
                    benchmark_quality_template(report),
                    ensure_ascii=False, indent=2,
                ) + "\n",
                encoding="utf-8",
            )
        print(json.dumps({
            "source": str(args.annotate_report),
            "output": str(args.output),
            "quality_annotation_status": report["quality_annotation_status"],
        }, ensure_ascii=False))
        return 0
    if not args.arm:
        parser.error("运行任务集时必须提供 --arm baseline 或 candidate")
    overrides = {}
    for item in args.override:
        if "=" not in item:
            parser.error("--override 格式必须是 KEY=VALUE")
        key, value = item.split("=", 1)
        overrides[key.strip()] = value.strip()
    report = run_benchmark(
        arm=args.arm, repeats=args.repeats, owner=args.owner,
        only=set(args.only or []), output=args.output, jsonl=args.jsonl,
        keep_fixtures=args.keep_fixtures, annotations_path=args.annotations,
        overrides=overrides,
    )
    if args.write_annotations_template:
        args.write_annotations_template.parent.mkdir(parents=True, exist_ok=True)
        args.write_annotations_template.write_text(
            json.dumps(
                benchmark_quality_template(report),
                ensure_ascii=False, indent=2,
            ) + "\n",
            encoding="utf-8",
        )
    print(json.dumps({
        "arm": report["arm"], "tasks": report["task_count"],
        "repeats": report["repeats"], "rows": len(report["scenarios"]),
        "fixture_hash": report["fixture_hash"], "output": str(args.output),
        "quality_annotation_status": report["quality_annotation_status"],
        "annotations_template": (
            str(args.write_annotations_template)
            if args.write_annotations_template else None
        ),
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
