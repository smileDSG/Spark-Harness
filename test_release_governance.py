"""M15 自进化治理链的确定性测试。

最重要的一组是「D6 硬约束」：**禁止生产 Skill 自动改写后直接生效**。
这条约束必须是代码层不可绕过的 —— 测试要证明"任何门禁缺失都发布不了"。

对应文档：
  docs/obsidian/05 Wave 6 + docs/obsidian/07 D6 + 03-Skill工程手册 108-120。
"""

import pytest

import release
from release import (
    CandidateProposal,
    EvalOutcome,
    EvalReport,
    GateRejected,
    ReviewDecision,
    SkillVersionStore,
    approve,
    publish,
    rollback,
    safety_gate,
    submit_candidate,
    validate_eval_report,
)


def _proposal(**over):
    data = dict(
        proposal_id="c1", skill_id="note-research",
        baseline_version="1", candidate_version="2",
        failure_ids=["f1", "f2"], changed_files=["note-research/SKILL.md"],
        expected_gain="触发召回提升", regression_risk="触发词过宽可能误触发",
        rollback_version="1", attribution="失败集中在未引用来源",
    )
    data.update(over)
    return CandidateProposal(**data)


def _report(*, holdout_passed=True, regression_delta=0.0):
    return EvalReport(
        proposal_id="c1",
        outcomes=[
            EvalOutcome(split="development", passed=True, success_rate=0.9, case_count=20),
            EvalOutcome(split="regression", passed=True, success_rate=0.8,
                        case_count=20, delta_vs_baseline=regression_delta),
            EvalOutcome(split="holdout", passed=holdout_passed, success_rate=0.85, case_count=10),
        ],
    )


def _store_with_baseline():
    store = SkillVersionStore()
    store.register("note-research", "1", "hash-v1")
    return store


# ---------- 契约：提案必须记全六项 ----------

def test_proposal_records_all_six_required_fields():
    p = _proposal()
    for field in release.REQUIRED_PROPOSAL_FIELDS:
        assert getattr(p, field), f"提案必须记录 {field}"
    assert p.failure_ids and p.changed_files


def test_incomplete_proposal_is_rejected():
    p = _proposal(rollback_version="")
    with pytest.raises(GateRejected):
        submit_candidate(p)


def test_candidate_must_differ_from_baseline():
    p = _proposal(candidate_version="1")   # 与基线同版本
    with pytest.raises(GateRejected):
        submit_candidate(p)


# ---------- 隔离评测 ----------

def test_eval_requires_all_three_splits():
    p = _proposal()
    submit_candidate(p)
    partial = EvalReport(
        proposal_id="c1",
        outcomes=[EvalOutcome(split="development", passed=True, success_rate=1.0, case_count=5)],
    )
    with pytest.raises(GateRejected):
        validate_eval_report(partial, p)


def test_holdout_failure_blocks_progression():
    p = _proposal()
    submit_candidate(p)
    with pytest.raises(GateRejected):
        validate_eval_report(_report(holdout_passed=False), p)
    assert p.status == "gate_failed"


def test_regression_regression_blocks_progression():
    """修一题不能弄坏历史能力：regression 显著退化要拦住。"""
    p = _proposal()
    submit_candidate(p)
    with pytest.raises(GateRejected):
        validate_eval_report(_report(regression_delta=-0.2), p)


def test_eval_pass_moves_to_evaluated():
    p = _proposal()
    submit_candidate(p)
    validate_eval_report(_report(), p)
    assert p.status == "evaluated"


# ---------- 安全门 ----------

def test_safety_gate_blocks_privileged_tools():
    p = _proposal()
    submit_candidate(p)
    result = safety_gate(p, changed_tools=["run_python"])
    assert result.verdict == "fail"
    assert p.status == "gate_failed"
    assert any("高风险" in f for f in result.failures)


def test_safety_gate_requires_rollback_version():
    p = _proposal(rollback_version="")   # 提交阶段就会拒，这里直接测门禁
    p.status = "awaiting_review"
    result = safety_gate(p)
    assert result.verdict == "fail"


def test_safety_gate_pass_moves_to_awaiting_review():
    p = _proposal()
    submit_candidate(p)
    result = safety_gate(p, changed_tools=["rag_search"])
    assert result.verdict == "pass"
    assert p.status == "awaiting_review"


# ---------- D6 硬约束：人工审批 ----------

def test_publish_without_review_is_impossible():
    """D6：自进化只能生成候选，不能生产自动发布。"""
    p = _proposal()
    submit_candidate(p)
    validate_eval_report(_report(), p)
    gate = safety_gate(p)
    store = _store_with_baseline()
    with pytest.raises(GateRejected):
        publish(p, store, report=_report(), gate=gate,
                review=None)
    # 版本没有被动过
    assert store.active("note-research").version == "1"
    assert p.status != "published"


def test_publish_with_rejection_is_blocked():
    p = _proposal()
    submit_candidate(p)
    validate_eval_report(_report(), p)
    gate = safety_gate(p)
    approve(p, ReviewDecision(proposal_id="c1", approved=False, reviewer="alice"))
    assert p.status == "rejected"
    store = _store_with_baseline()
    with pytest.raises(GateRejected):
        publish(p, store, report=_report(), gate=gate,
                review=ReviewDecision(proposal_id="c1", approved=False, reviewer="alice"))
    assert store.active("note-research").version == "1"


def test_review_must_name_a_reviewer():
    """审批必须有人 —— 不允许"匿名自动通过"。"""
    p = _proposal()
    submit_candidate(p)
    validate_eval_report(_report(), p)
    safety_gate(p)
    with pytest.raises(GateRejected):
        approve(p, ReviewDecision(proposal_id="c1", approved=True, reviewer="  "))


def test_review_must_match_proposal():
    p = _proposal()
    submit_candidate(p)
    validate_eval_report(_report(), p)
    safety_gate(p)
    with pytest.raises(GateRejected):
        approve(p, ReviewDecision(proposal_id="other", approved=True, reviewer="alice"))


def test_cannot_review_before_safety_gate():
    """状态机不可跳步：没过安全门不能审批。"""
    p = _proposal()
    submit_candidate(p)
    with pytest.raises(GateRejected):
        approve(p, ReviewDecision(proposal_id="c1", approved=True, reviewer="alice"))


# ---------- 发布 ----------

def _approved_path(**proposal_over):
    p = _proposal(**proposal_over)
    submit_candidate(p)
    report = _report()
    validate_eval_report(report, p)
    gate = safety_gate(p)
    approve(p, ReviewDecision(proposal_id="c1", approved=True, reviewer="alice"))
    return p, report, gate, ReviewDecision(proposal_id="c1", approved=True, reviewer="alice")


def test_publish_switches_active_version():
    p, report, gate, review = _approved_path()
    store = _store_with_baseline()
    rec = publish(p, store, report=report, gate=gate, review=review, content_hash="hash-v2")
    assert rec.action == "publish"
    assert rec.from_version == "1" and rec.to_version == "2"
    assert store.active("note-research").version == "2"
    assert p.status == "published"
    # 历史可追溯
    assert len(store.history("note-research")) == 1


def test_publish_requires_existing_rollback_version():
    """可回滚是发布的前提：回滚目标必须在版本仓库里真实存在。

    注意安全门只校验 rollback_version **非空**（格式层面），
    "该版本是否真的存在"要到发布时才能确定 —— 那里才是阻断点。
    """
    p, report, gate, review = _approved_path(rollback_version="99")
    store = _store_with_baseline()          # 仓库里只有版本 1，没有 99
    with pytest.raises(GateRejected):
        publish(p, store, report=report, gate=gate, review=review)
    assert store.active("note-research").version == "1"


def test_publish_blocked_when_gate_failed():
    p = _proposal()
    submit_candidate(p)
    report = _report()
    validate_eval_report(report, p)
    gate = safety_gate(p, changed_tools=["shell"])   # 高风险 -> fail
    review = ReviewDecision(proposal_id="c1", approved=True, reviewer="alice")
    store = _store_with_baseline()
    with pytest.raises(GateRejected):
        publish(p, store, report=report, gate=gate, review=review)
    assert store.active("note-research").version == "1"


# ---------- 回滚 ----------

def test_rollback_restores_previous_version():
    p, report, gate, review = _approved_path()
    store = _store_with_baseline()
    publish(p, store, report=report, gate=gate, review=review, content_hash="h2")
    assert store.active("note-research").version == "2"

    rec = rollback(store, "note-research", "1", actor="alice", reason="线上退化")
    assert rec.action == "rollback"
    assert store.active("note-research").version == "1"
    assert store.history("note-research")[-1].reason == "线上退化"


def test_rollback_to_unknown_version_fails():
    p, report, gate, review = _approved_path()
    store = _store_with_baseline()
    publish(p, store, report=report, gate=gate, review=review, content_hash="h2")
    with pytest.raises(GateRejected):
        rollback(store, "note-research", "42", actor="alice")


def test_rollback_to_current_is_noop_rejected():
    store = _store_with_baseline()
    with pytest.raises(GateRejected):
        rollback(store, "note-research", "1", actor="alice")


# ---------- 版本仓库 ----------

def test_first_registered_version_becomes_active():
    store = SkillVersionStore()
    v = store.register("s", "1", "h1")
    assert v.active is True
    assert store.active("s").version == "1"


def test_store_lists_all_versions_for_audit():
    store = _store_with_baseline()
    store.register("note-research", "2", "h2")
    assert [v.version for v in store.versions("note-research")] == ["1", "2"]


def test_unknown_skill_has_no_active():
    store = SkillVersionStore()
    assert store.active("nope") is None
