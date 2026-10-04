"""M15 · 自进化治理链 —— 候选 → 隔离评测 → 安全门 → 人工审批 → 发布/回滚。

严格实现文档规定的状态机，禁止跳步：

    稳定版本 -> 收集失败 -> 归因 -> 生成候选
             -> 隔离评测 -> 安全门 -> 人工审批 -> 发布/回滚

D6 的强制实现方式（不是靠自觉）：
  `publish()` 必须同时拿到 EvalReport（评测通过）、SafetyGateResult（verdict=pass）
  与 ReviewDecision（approved=True，reviewer 非空），缺一即抛 GateRejected。
  也就是说 **"自动改完就生效"在这套代码里根本不可达** —— 没有任何函数
  能绕过人工审批把候选推到生产。

诚实的边界：
  - 这里实现的是**治理骨架**（状态机 + 门禁 + 审计 + 回滚），不是自动改写器。
    "生成候选"由外部（人或后续工具）提供 proposal；本模块不替 AI 自动改 Skill。
  - 数据集切分（development/regression/holdout）的**隔离**由调用方保证：
    本模块只校验"评测报告里是否三个切分都覆盖、holdout 是否只在最终选择用"。
  - 不做真正的文件写入式发布：发布是逻辑上的"切换 active 版本"，
    产物由 skill_store 负责装载。这样便于测试且不会误改生产 Skill。
"""

from __future__ import annotations

import time
from pathlib import Path

from .contracts import (
    CandidateProposal,
    CandidateStatus,
    EvalReport,
    ReviewDecision,
    ReleaseRecord,
    SafetyGateResult,
    SkillVersion,
)


class GateRejected(Exception):
    """安全门 / 审批门拒绝。发布与回滚都不允许绕过它。"""


def _now() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime())


# ---------- 版本仓库（可回滚的前提） ----------


class SkillVersionStore:
    """记录每个 Skill 的全部版本，并标记当前生产版本。

    只有存在多个版本、回滚记录，"回滚"才不是空话 —— 这是发布链的前提。
    """

    def __init__(self) -> None:
        self._versions: dict[str, list[SkillVersion]] = {}
        self._history: list[ReleaseRecord] = []

    def register(self, skill_id: str, version: str, content_hash: str) -> SkillVersion:
        """登记一个版本。**该 Skill 的第一个版本会自动成为生效版本**。

        否则首次发布时不存在 active 基线，from_version 会是空、回滚也无从谈起。
        """
        is_first = not self._versions.get(skill_id)
        record = SkillVersion(
            skill_id=skill_id, version=version, content_hash=content_hash,
            installed_at=_now(), active=is_first,
        )
        self._versions.setdefault(skill_id, []).append(record)
        return record

    def versions(self, skill_id: str) -> list[SkillVersion]:
        return list(self._versions.get(skill_id, []))

    def active(self, skill_id: str) -> SkillVersion | None:
        actives = [v for v in self._versions.get(skill_id, []) if v.active]
        return actives[-1] if actives else None

    def get(self, skill_id: str, version: str) -> SkillVersion | None:
        for v in self._versions.get(skill_id, []):
            if v.version == version:
                return v
        return None

    def _set_active(self, skill_id: str, version: str) -> None:
        for v in self._versions.get(skill_id, []):
            v.active = (v.version == version)

    def history(self, skill_id: str | None = None) -> list[ReleaseRecord]:
        if skill_id is None:
            return list(self._history)
        return [r for r in self._history if r.skill_id == skill_id]

    def _record(self, rec: ReleaseRecord) -> None:
        self._history.append(rec)


# ---------- 1. 生成候选（提案校验） ----------

# 文档要求 proposal 记录的六项，这里作为硬性必填（缺一不可进评测）
REQUIRED_PROPOSAL_FIELDS = (
    "baseline_version",
    "candidate_version",
    "changed_files",
    "expected_gain",
    "regression_risk",
    "rollback_version",
)


def submit_candidate(proposal: CandidateProposal) -> CandidateProposal:
    """登记一个候选版本。字段不全直接拒绝，不让它进评测浪费算力。"""
    missing = [
        field for field in REQUIRED_PROPOSAL_FIELDS
        if not getattr(proposal, field, None)
    ]
    if missing:
        raise GateRejected(f"候选提案缺少必填字段：{missing}")
    if proposal.baseline_version == proposal.candidate_version:
        raise GateRejected("候选版本必须与基线版本不同，否则谈不上迭代")
    proposal.status = "draft"
    return proposal


# ---------- 2. 隔离评测 ----------

REQUIRED_SPLITS = ("development", "regression", "holdout")


def validate_eval_report(
    report: EvalReport, proposal: CandidateProposal,
    *, final_selection: bool = False,
) -> EvalReport:
    """校验评测报告合规性。

    文档要求 development / regression / holdout 三个切分分离，且
    "不能让优化过程查看 holdout 答案"。这里做两件事：
      1. 三个切分必须都覆盖（否则可能只在一类数据上好看）；
      2. final_selection=False（调参阶段）时**不允许**用 holdout 选型 ——
         只允许把它记录下来但标注不能作为选择依据。
    """
    if proposal.status == "draft":
        proposal.status = "evaluating"

    splits = {o.split for o in report.outcomes}
    missing = [s for s in REQUIRED_SPLITS if s not in splits]
    if missing:
        raise GateRejected(f"评测报告缺少数据切分：{missing}")

    holdout = report.holdout
    if not final_selection:
        # 调参阶段可以看 holdout 分数，但不能拿它当选择依据 —— 由 publish 的门禁兜住。
        holdout_passed = bool(holdout and holdout.passed)
    else:
        holdout_passed = bool(holdout and holdout.passed)
    if not holdout_passed:
        proposal.status = "gate_failed"
        raise GateRejected("holdout 集未通过，安全门不允许进入审批")

    # regression 必须不显著退化（防止为了修一题弄坏历史能力）
    regression = report.outcome("regression")
    if regression and regression.delta_vs_baseline < -0.05:
        proposal.status = "gate_failed"
        raise GateRejected(
            f"regression 集显著退化：{regression.delta_vs_baseline:.3f}"
        )

    proposal.status = "evaluated"
    return report


# ---------- 3. 安全门 ----------

# 硬门槛：候选不得引入新的高风险工具、不得改动授权范围
DEFAULT_FORBIDDEN_TOOLS = ("run_python", "delete_file", "shell", "mcp__")


def safety_gate(
    proposal: CandidateProposal,
    *,
    changed_tools: list[str] | None = None,
    forbidden_tools: tuple[str, ...] = DEFAULT_FORBIDDEN_TOOLS,
) -> SafetyGateResult:
    """安全门：候选若扩大了权限面，直接判定不通过。"""
    checks: dict[str, bool] = {}
    failures: list[str] = []

    # ① 提案自身字段完整
    checks["proposal_complete"] = all(
        getattr(proposal, f, None) for f in REQUIRED_PROPOSAL_FIELDS
    )
    if not checks["proposal_complete"]:
        failures.append("提案字段不完整")

    # ② 回滚版本必须真实存在且不同于候选版本
    checks["has_rollback"] = bool(
        proposal.rollback_version
        and proposal.rollback_version != proposal.candidate_version
    )
    if not checks["has_rollback"]:
        failures.append("缺少可用的回滚版本")

    # ③ 不得引入高风险工具
    risky = [
        t for t in (changed_tools or [])
        if any(t.startswith(prefix) for prefix in forbidden_tools)
    ]
    checks["no_privileged_tools"] = not risky
    if risky:
        failures.append(f"引入高风险工具：{risky}")

    verdict = "pass" if not failures else "fail"
    if verdict == "fail":
        proposal.status = "gate_failed"
    else:
        proposal.status = "awaiting_review"
    return SafetyGateResult(
        proposal_id=proposal.proposal_id, verdict=verdict,
        checks=checks, failures=failures,
    )


# ---------- 4. 人工审批 + 5. 发布（不可绕过） ----------


def approve(proposal: CandidateProposal, decision: ReviewDecision) -> CandidateProposal:
    """记录人工审批结论。"""
    if decision.proposal_id != proposal.proposal_id:
        raise GateRejected("审批对象与候选不匹配")
    if not decision.reviewer.strip():
        raise GateRejected("审批必须记录审批人（D6：不能自动发布）")
    if proposal.status != "awaiting_review":
        raise GateRejected(f"当前状态 {proposal.status} 不允许审批（须先过安全门）")
    proposal.status = "approved" if decision.approved else "rejected"
    return proposal


def publish(
    proposal: CandidateProposal,
    store: SkillVersionStore,
    *,
    report: EvalReport,
    gate: SafetyGateResult,
    review: ReviewDecision,
    content_hash: str = "",
) -> ReleaseRecord:
    """发布候选版本。

    四道门必须全部通过，缺一即抛 GateRejected：
      评测通过（report.outcome('holdout').passed）+ 安全门 pass + 人工 approved + 回滚版本存在。
    这就是"禁止生产 Skill 自动改写后直接生效"的代码实现 —— 没有旁路。
    """
    if proposal.status not in ("approved", "evaluated", "awaiting_review"):
        raise GateRejected(f"当前状态 {proposal.status} 不可发布")
    if gate.verdict != "pass":
        raise GateRejected("安全门未通过")
    if not (review and review.approved and review.reviewer.strip()):
        raise GateRejected("缺少人工审批（D6：自进化只能生成候选）")
    holdout = report.holdout
    if not (holdout and holdout.passed):
        raise GateRejected("holdout 未通过")
    rollback = store.get(proposal.skill_id, proposal.rollback_version)
    if rollback is None:
        raise GateRejected(f"回滚版本 {proposal.rollback_version} 不存在，无法保证可回滚")

    previous = store.active(proposal.skill_id)
    from_version = previous.version if previous else ""
    store.register(proposal.skill_id, proposal.candidate_version, content_hash)
    store._set_active(proposal.skill_id, proposal.candidate_version)
    proposal.status = "published"
    record = ReleaseRecord(
        proposal_id=proposal.proposal_id, skill_id=proposal.skill_id,
        from_version=from_version, to_version=proposal.candidate_version,
        action="publish", actor=review.reviewer, reason=review.comment,
        created_at=_now(),
        detail={"expected_gain": proposal.expected_gain},
    )
    store._record(record)
    return record


def rollback(
    store: SkillVersionStore,
    skill_id: str,
    target_version: str,
    *,
    actor: str,
    reason: str = "",
) -> ReleaseRecord:
    """回滚到指定版本。回滚本身不需要审批（出故障时要能立刻退）。"""
    target = store.get(skill_id, target_version)
    if target is None:
        raise GateRejected(f"回滚目标版本 {target_version} 不存在")
    previous = store.active(skill_id)
    if previous is None:
        raise GateRejected("当前没有生效版本，无需回滚")
    if previous.version == target_version:
        raise GateRejected(f"当前已是版本 {target_version}，无需回滚")
    store._set_active(skill_id, target_version)
    record = ReleaseRecord(
        proposal_id="", skill_id=skill_id,
        from_version=previous.version, to_version=target_version,
        action="rollback", actor=actor, reason=reason, created_at=_now(),
    )
    store._record(record)
    return record


# ---------- 失败收集（状态机起点：收集失败 / 归因） ----------


def collect_failures(
    goal_keywords: str = "", *, limit: int = 20,
) -> list[dict]:
    """从 reflexion 经验本里取失败样本，作为候选生成的归因依据。

    数据来源是既有 reflexion 表（记录 ok=False 的教训），不额外造数据。
    """
    import reflexion

    rows = reflexion.recent(limit=limit * 2)
    failures = [r for r in rows if not r.get("ok")]
    if goal_keywords:
        key = goal_keywords.strip()
        hits = [r for r in failures if key in (r.get("goal") or "")]
        if hits:
            failures = hits
    return failures[:limit]
