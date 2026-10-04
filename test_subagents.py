"""M11 Subagent 的确定性测试。

锁住 docs/obsidian/03-Skill工程手册.md「Skill 与 Subagent」的硬约束：
  1. 并行任务不能无协调地写同一目标  -> 冲突必须**开跑前**被拦下
  2. 部分失败必须可见              -> partial_failure / failed_subtask_ids
  3. 不要把原始全量上下文回灌主 Agent -> summary 只放 brief，不放全量 result
以及契约要素：输入 / 输出 schema / 可用工具 / 超时 / evidence 齐备。
"""

import time

import subagents
from subagents import (
    SubagentConflict,
    SubtaskResult,
    SubtaskSpec,
    merge_results,
    plan_write_conflicts,
    run_one,
    run_subagents,
)


def _ok_runner(spec):
    return {
        "result": {"brief": f"done:{spec.subtask_id}", "payload": "x" * 500},
        "evidence": [f"ev:{spec.subtask_id}"],
    }


# ---------- 契约要素 ----------


def test_spec_carries_all_required_elements():
    """文档要求契约至少含：输入、输出 schema、可用工具、超时、evidence 要求。"""
    spec = SubtaskSpec(
        subtask_id="s1", goal="统计字数", input={"dir": "notes"},
        output_schema={"type": "object"}, allowed_tools=["read_file"],
        timeout_seconds=30.0, require_evidence=True,
    )
    assert spec.input == {"dir": "notes"}
    assert spec.output_schema == {"type": "object"}
    assert spec.allowed_tools == ["read_file"]
    assert spec.timeout_seconds == 30.0
    assert spec.require_evidence is True
    # write_targets 默认空（纯读任务不写）
    assert spec.write_targets == []


def test_spec_rejects_extra_fields():
    """契约是"必需的不能猜"：多传字段应立刻报错。"""
    import pydantic
    try:
        SubtaskSpec(subtask_id="s1", goal="g", 不认识的字段=1)
    except pydantic.ValidationError:
        return
    raise AssertionError("多传字段应当被拒绝")


def test_spec_defaults_are_safe():
    spec = SubtaskSpec(subtask_id="s1", goal="g")
    assert spec.timeout_seconds > 0
    assert spec.output_schema == {"type": "object"}
    assert spec.require_evidence is True


# ---------- 隔离与成功路径 ----------


def test_all_ok_merges_cleanly():
    specs = [SubtaskSpec(subtask_id="a", goal="g1"), SubtaskSpec(subtask_id="b", goal="g2")]
    merged = run_subagents(specs, _ok_runner)
    assert merged.status == "ok"
    assert merged.partial_failure is False
    assert merged.failed_subtask_ids == []
    assert [r.subtask_id for r in merged.results] == ["a", "b"]
    assert all(r.status == "ok" for r in merged.results)


def test_subtask_only_sees_its_own_input():
    """隔离：runner 只能看到 spec 本身，拿不到主 Agent 的全量上下文。"""
    seen = {}

    def runner(spec):
        seen[spec.subtask_id] = set(spec.input.keys())
        return _ok_runner(spec)

    specs = [
        SubtaskSpec(subtask_id="a", goal="g", input={"x": 1}),
        SubtaskSpec(subtask_id="b", goal="g", input={"y": 2}),
    ]
    run_subagents(specs, runner)
    assert seen == {"a": {"x"}, "b": {"y"}}


def test_summary_does_not_dump_full_result():
    """不能把子任务的全量上下文回灌主 Agent —— summary 只放 brief。"""
    specs = [SubtaskSpec(subtask_id="a", goal="g")]
    merged = run_subagents(specs, _ok_runner)  # runner 返回 payload 有 500 字符
    brief = merged.summary["a"]["brief"]
    assert len(brief) <= 200
    assert "payload" not in merged.summary["a"], "summary 不该塞全量 result"


# ---------- 硬约束 1：并行写冲突必须开跑前拦下 ----------


def test_write_conflict_detected_before_running():
    specs = [
        SubtaskSpec(subtask_id="a", goal="g", write_targets=["notes/x.md"]),
        SubtaskSpec(subtask_id="b", goal="g", write_targets=["notes/x.md"]),
    ]
    conflicts = plan_write_conflicts(specs)
    assert len(conflicts) == 1
    assert conflicts[0].target == "notes/x.md"
    assert conflicts[0].subtask_ids == ["a", "b"]


def test_conflicting_subtasks_are_refused_before_execution():
    """不能无协调地并行写同一目标 —— 应在开跑前拒绝，而不是跑完再吵。"""
    executed = []

    def runner(spec):
        executed.append(spec.subtask_id)
        return _ok_runner(spec)

    specs = [
        SubtaskSpec(subtask_id="a", goal="g", write_targets=["same.md"]),
        SubtaskSpec(subtask_id="b", goal="g", write_targets=["same.md"]),
    ]
    merged = run_subagents(specs, runner)
    assert merged.status == "conflict"
    assert executed == [], "冲突时不应真的开跑"
    assert merged.conflicts[0].target == "same.md"


def test_conflict_can_be_allowed_explicitly():
    """协调者可以在知情的前提下放开冲突（但冲突仍要可见）。"""
    def runner(spec):
        out = _ok_runner(spec)
        out["wrote_targets"] = ["same.md"]
        return out

    specs = [
        SubtaskSpec(subtask_id="a", goal="g", write_targets=["same.md"]),
        SubtaskSpec(subtask_id="b", goal="g", write_targets=["same.md"]),
    ]
    merged = run_subagents(specs, runner, allow_write_conflicts=True)
    # 运行期也会检测到实际写入冲突
    assert merged.status == "conflict"
    assert merged.conflicts


def test_actual_write_conflict_is_detected_even_if_undeclared():
    """即使 spec 没声明，实际写到同一目标也要报冲突。"""
    def runner(spec):
        out = _ok_runner(spec)
        out["wrote_targets"] = ["surprise.md"]
        return out

    specs = [SubtaskSpec(subtask_id="a", goal="g"), SubtaskSpec(subtask_id="b", goal="g")]
    merged = run_subagents(specs, runner)
    assert merged.status == "conflict"
    assert merged.conflicts[0].target == "surprise.md"


def test_writing_undeclared_target_is_rejected():
    """越权写：写了没在 write_targets 声明的目标 -> rejected。"""
    def runner(spec):
        return {"result": {"brief": "b"}, "evidence": ["e"], "wrote_targets": ["未声明.md"]}

    merged = run_subagents([SubtaskSpec(subtask_id="a", goal="g")], runner)
    assert merged.status == "partial"
    assert merged.results[0].status == "rejected"
    assert "越权" in (merged.results[0].error or "")


# ---------- 硬约束 2：部分失败必须可见 ----------


def test_partial_failure_is_visible():
    def runner(spec):
        if spec.subtask_id == "bad":
            return {"error": "炸了"}
        return _ok_runner(spec)

    specs = [SubtaskSpec(subtask_id="ok", goal="g"), SubtaskSpec(subtask_id="bad", goal="g")]
    merged = run_subagents(specs, runner)
    assert merged.status == "partial"
    assert merged.partial_failure is True
    assert merged.failed_subtask_ids == ["bad"]
    # 成功的部分不能被丢掉
    assert any(r.subtask_id == "ok" and r.status == "ok" for r in merged.results)


def test_exception_in_subtask_does_not_crash_others():
    def runner(spec):
        if spec.subtask_id == "boom":
            raise RuntimeError("子任务内部异常")
        return _ok_runner(spec)

    specs = [SubtaskSpec(subtask_id="a", goal="g"), SubtaskSpec(subtask_id="boom", goal="g")]
    merged = run_subagents(specs, runner)
    assert merged.status == "partial"
    failed = [r for r in merged.results if r.subtask_id == "boom"][0]
    assert failed.status == "failed"
    assert "RuntimeError" in (failed.error or "")


def test_non_dict_return_is_rejected():
    def runner(spec):
        return "我不是 dict"

    merged = run_subagents([SubtaskSpec(subtask_id="a", goal="g")], runner)
    assert merged.status == "partial"
    assert merged.results[0].status == "failed"
    assert "dict" in (merged.results[0].error or "")


# ---------- evidence 必须可验收 ----------


def test_missing_evidence_fails_the_subtask():
    """要求 evidence 却没给 -> 判失败（防止"嘴上说完成"）。"""
    def runner(spec):
        return {"result": {"brief": "做完了"}}   # 没 evidence

    merged = run_subagents([SubtaskSpec(subtask_id="a", goal="g", require_evidence=True)], runner)
    assert merged.results[0].status == "failed"
    assert "evidence" in (merged.results[0].error or "")


def test_evidence_can_be_waived():
    def runner(spec):
        return {"result": {"brief": "纯查询完成"}}

    merged = run_subagents([SubtaskSpec(subtask_id="a", goal="g", require_evidence=False)], runner)
    assert merged.results[0].status == "ok"


# ---------- 超时 ----------


def test_timeout_marks_that_subtask_only():
    def runner(spec):
        if spec.subtask_id == "slow":
            time.sleep(1.2)
        return _ok_runner(spec)

    specs = [
        SubtaskSpec(subtask_id="slow", goal="g", timeout_seconds=0.1),
        SubtaskSpec(subtask_id="fast", goal="g", timeout_seconds=5.0),
    ]
    merged = run_subagents(specs, runner)
    by_id = {r.subtask_id: r for r in merged.results}
    assert by_id["slow"].status in ("timeout", "failed")
    assert by_id["fast"].status == "ok"
    assert merged.partial_failure is True


# ---------- 合并 ----------


def test_merge_empty_is_ok():
    merged = merge_results([])
    assert merged.status == "ok"
    assert merged.partial_failure is False


def test_merge_preserves_status_and_lists_failures():
    results = [
        SubtaskResult(subtask_id="a", status="ok", result={"brief": "A"}),
        SubtaskResult(subtask_id="b", status="failed", error="x"),
    ]
    merged = merge_results(results)
    assert merged.status == "partial"
    assert merged.failed_subtask_ids == ["b"]
    assert merged.summary["a"]["status"] == "ok"


def test_conflict_takes_precedence_over_failure():
    """有冲突时状态是 conflict（主 Agent 必须先处理冲突）。"""
    results = [
        SubtaskResult(subtask_id="a", status="failed", error="x"),
    ]
    conflicts = [SubagentConflict(target="t", subtask_ids=["a"])]
    merged = merge_results(results, conflicts=conflicts)
    assert merged.status == "conflict"


# ---------- 执行前校验 ----------


def test_invalid_spec_is_rejected_not_executed():
    executed = []

    def runner(spec):
        executed.append(spec.subtask_id)
        return _ok_runner(spec)

    bad = SubtaskSpec(subtask_id="a", goal="   ")   # goal 空白
    result = run_one(bad, runner)
    assert result.status == "rejected"
    assert executed == []


def test_run_subagents_with_no_specs():
    merged = run_subagents([], _ok_runner)
    assert merged.status == "ok"
    assert merged.results == []


def test_module_exports_are_complete():
    for name in ("SubtaskSpec", "SubtaskResult", "SubagentMergeResult",
                 "SubagentConflict", "run_subagents", "run_one",
                 "merge_results", "plan_write_conflicts"):
        assert hasattr(subagents, name), name
