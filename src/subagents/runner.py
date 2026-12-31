"""M11 · Subagent 运行器 —— 隔离执行子任务、并行调度、结构化合并。

对应 docs/obsidian/04-Spark-Harness模块架构.md M11「隔离并行、结构化合并」。

设计要点（都来自方案文档，不是自选）：
1. **隔离**：每个子任务只拿到自己的 spec.input，**不回灌主 Agent 的全量上下文**
   （03-Skill工程手册：「不要把原始全量上下文回灌给主 Agent」）。隔离靠
   `SubtaskRunner` 实例边界 + 只传 spec 本身实现，不引入进程级沙箱。
2. **并行**：用线程池跑独立子任务。同一个目标的写入会被协调器拦住。
3. **可验收**：require_evidence 的子任务缺 evidence 判 failed（不能"假装做完"）。
4. **超时**：每个子任务独立超时，超时判 timeout（不是静默卡住）。
5. **部分失败可见**：任何子任务失败都会进 failed_subtask_ids + partial_failure=True。
6. **冲突检测**：两个子任务声明写同一目标 -> 产生 SubagentConflict，
   默认 resolution=needs_review，**不自动帮用户做决定**。

诚实边界（必须说清，否则会被当成"已经支持多 Agent"）：
  - 这是**线程级隔离，不是进程级沙箱**。子任务仍在同一进程内，
    Python 层无法真正阻断它去改别的文件 —— 隔离靠契约约束（allowed_tools /
    write_targets）+ 事后检测（wrote_targets 核对），不是强制。
  - 子任务的实际执行函数由调用方注入（`runner=callable`），本模块只管
    调度、校验、合并，不内置任何"子 Agent 智能体"实现。
  - 因此它解决的是"编排与验收"问题，不是"多智能体推理"问题。
"""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from typing import Any, Callable

from .contracts import (
    MergeStatus,
    SubagentConflict,
    SubagentMergeResult,
    SubtaskResult,
    SubtaskSpec,
    SubtaskStatus,
)

# 子任务执行函数签名：(spec) -> dict（含 result / evidence / wrote_targets / tool_calls）
SubtaskFn = Callable[[SubtaskSpec], dict[str, Any]]


class SubtaskTimeout(Exception):
    """子任务超时。"""


class SubtaskRejected(Exception):
    """子任务被协调器拒绝（如并行写同一目标）。"""


def _validate_spec(spec: SubtaskSpec) -> None:
    """执行前校验。契约错误要早失败，别等到子任务跑一半才发现。"""
    if not spec.subtask_id.strip():
        raise ValueError("subtask_id 不能为空")
    if not spec.goal.strip():
        raise ValueError(f"{spec.subtask_id}: goal 不能为空")
    if not isinstance(spec.output_schema, dict) or not spec.output_schema:
        raise ValueError(f"{spec.subtask_id}: 必须声明 output_schema")
    if spec.timeout_seconds <= 0:
        raise ValueError(f"{spec.subtask_id}: timeout_seconds 必须 > 0")


def plan_write_conflicts(specs: list[SubtaskSpec]) -> list[SubagentConflict]:
    """调度前检测：多个子任务声明写同一目标 -> 冲突。

    必须在**开跑之前**就报出来，而不是跑完才发现两个都写了同一个文件。
    """
    owners: dict[str, list[str]] = {}
    for spec in specs:
        for target in spec.write_targets:
            owners.setdefault(target, []).append(spec.subtask_id)
    conflicts = [
        SubagentConflict(target=target, subtask_ids=sorted(ids))
        for target, ids in owners.items()
        if len(ids) > 1
    ]
    return conflicts


def run_one(
    spec: SubtaskSpec,
    runner: SubtaskFn,
    *,
    allowed_writes: set[str] | None = None,
) -> SubtaskResult:
    """跑一个子任务并把各种异常收敛成结构化结果。

    **任何失败都返回 SubtaskResult(status=...)**，绝不向上抛 —— 否则
    主流程会因为一个子任务崩掉而丢掉其他已完成的部分，违反"部分失败必须可见"。
    """
    started = time.perf_counter()
    try:
        _validate_spec(spec)
    except ValueError as err:
        return SubtaskResult(
            subtask_id=spec.subtask_id, status="rejected", error=str(err),
            duration_seconds=round(time.perf_counter() - started, 6),
        )

    # 越权写检测：子任务实际写的东西必须落在声明的 write_targets 内。
    allowed = allowed_writes if allowed_writes is not None else set(spec.write_targets)

    try:
        raw = runner(spec)
    except FutureTimeout:
        return SubtaskResult(
            subtask_id=spec.subtask_id, status="timeout",
            error=f"子任务超时（>{spec.timeout_seconds}s）",
            duration_seconds=round(time.perf_counter() - started, 6),
        )
    except Exception as err:  # 子任务内部异常也要可见
        return SubtaskResult(
            subtask_id=spec.subtask_id, status="failed",
            error=f"{type(err).__name__}: {err}",
            duration_seconds=round(time.perf_counter() - started, 6),
        )

    if not isinstance(raw, dict):
        return SubtaskResult(
            subtask_id=spec.subtask_id, status="failed",
            error=f"子任务返回值必须是 dict，实际 {type(raw).__name__}",
            duration_seconds=round(time.perf_counter() - started, 6),
        )

    evidence = [str(x) for x in (raw.get("evidence") or [])]
    wrote = [str(x) for x in (raw.get("wrote_targets") or [])]
    # 越权写：写了没声明的目标
    illegal = [t for t in wrote if t not in allowed]
    if illegal:
        return SubtaskResult(
            subtask_id=spec.subtask_id, status="rejected",
            error=f"越权写入未声明的目标：{illegal}",
            evidence=evidence, wrote_targets=wrote,
            duration_seconds=round(time.perf_counter() - started, 6),
        )

    status: SubtaskStatus = "ok"
    error = None
    if spec.require_evidence and not evidence:
        # 没有自证就当没做完 —— 防止"嘴上说完成"
        status = "failed"
        error = "该子任务要求提供 evidence，但没有产出"
    elif raw.get("error"):
        status = "failed"
        error = str(raw["error"])

    return SubtaskResult(
        subtask_id=spec.subtask_id,
        status=status,
        result=raw.get("result") or {},
        evidence=evidence,
        error=error,
        duration_seconds=round(time.perf_counter() - started, 6),
        tool_calls=int(raw.get("tool_calls") or 0),
        wrote_targets=wrote,
    )


def merge_results(
    results: list[SubtaskResult], *, conflicts: list[SubagentConflict] | None = None,
) -> SubagentMergeResult:
    """结构化合并：给主 Agent 一个干净的结论，而不是一堆子任务日志。"""
    conflicts = conflicts or []
    failed = [r.subtask_id for r in results if r.status != "ok"]

    # 运行后再查一次冲突：两个子任务实际写了同一个目标（即使没在 spec 里声明）
    writers: dict[str, list[str]] = {}
    for r in results:
        for target in r.wrote_targets:
            writers.setdefault(target, []).append(r.subtask_id)
    for target, ids in writers.items():
        if len(ids) > 1 and not any(c.target == target for c in conflicts):
            conflicts.append(SubagentConflict(target=target, subtask_ids=sorted(ids)))

    if conflicts:
        status: MergeStatus = "conflict"
    elif failed:
        status = "partial"
    else:
        status = "ok"

    # summary 只放结论性信息，**不放子任务的全量 result**（避免回灌全量上下文）
    summary = {
        r.subtask_id: {
            "status": r.status,
            "brief": str((r.result or {}).get("brief", ""))[:200],
        }
        for r in results
    }
    return SubagentMergeResult(
        status=status,
        results=results,
        conflicts=conflicts,
        partial_failure=bool(failed),
        failed_subtask_ids=failed,
        summary=summary,
        total_duration_seconds=round(sum(r.duration_seconds for r in results), 6),
    )


def run_subagents(
    specs: list[SubtaskSpec],
    runner: SubtaskFn,
    *,
    max_workers: int = 4,
    allow_write_conflicts: bool = False,
) -> SubagentMergeResult:
    """并行执行子任务并合并。

    allow_write_conflicts=False（默认）时，若存在同目标并行写，
    **直接拒绝开跑**（返回 conflict）—— 文档要求"并行任务不能无协调地写同一目标"。
    """
    for spec in specs:
        _validate_spec(spec)

    conflicts = plan_write_conflicts(specs)
    if conflicts and not allow_write_conflicts:
        # 拒绝执行：不能无协调地并行写同一目标
        return SubagentMergeResult(
            status="conflict",
            results=[],
            conflicts=conflicts,
            partial_failure=False,
            failed_subtask_ids=[sid for c in conflicts for sid in c.subtask_ids],
            summary={},
            total_duration_seconds=0.0,
        )

    workers = max(1, min(max_workers, len(specs))) if specs else 1
    results: list[SubtaskResult] = []
    if not specs:
        return SubagentMergeResult(status="ok", results=[], conflicts=[])

    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="subagent") as pool:
        futures = {
            pool.submit(run_one, spec, runner): spec for spec in specs
        }
        for future, spec in futures.items():
            try:
                # 每个子任务独立超时：这里给足调度余量
                budget = spec.timeout_seconds + 1.0
                results.append(future.result(timeout=budget))
            except FutureTimeout:
                future.cancel()
                results.append(SubtaskResult(
                    subtask_id=spec.subtask_id, status="timeout",
                    error=f"子任务超时（>{spec.timeout_seconds}s）",
                ))
            except Exception as err:   # 兜底：run_one 本身不该抛
                results.append(SubtaskResult(
                    subtask_id=spec.subtask_id, status="failed",
                    error=f"{type(err).__name__}: {err}",
                ))

    # 保持与 specs 顺序一致，便于主 Agent 稳定读取
    order = {s.subtask_id: i for i, s in enumerate(specs)}
    results.sort(key=lambda r: order.get(r.subtask_id, 999))
    return merge_results(results, conflicts=conflicts)
