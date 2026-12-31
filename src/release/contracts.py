"""M15 · 自进化治理契约 —— 候选提案、评测数据集、安全门、发布记录。

对应文档（唯一定义处）：
  docs/obsidian/05-分阶段实施路线.md Wave 6：
    "自进化必须经过候选、隔离评测、安全门、人工发布和回滚；
     禁止生产 Skill 自动改写后直接生效。"
  docs/obsidian/03-Skill工程手册.md「自进化与 Plugin」：
    状态机 = 稳定版本 -> 收集失败 -> 归因 -> 生成候选
             -> 隔离评测 -> 安全门 -> 人工审批 -> 发布/回滚
    "候选 proposal 记录基线/候选版本、失败 ID、修改文件、预期收益、
      回归风险和 rollback 版本。"
  docs/obsidian/07-术语与设计决策.md D6：
    "自进化只能生成候选，不能生产自动发布。理由：失败样本可能含噪声或恶意输入；
     候选必须隔离评测、通过安全和回归硬门槛，并由人确认和保留回滚。"

设计上把"禁止自动发布"变成**类型系统层面的约束**：
  发布必须传 ReviewDecision（人工审批），没有它 release 模块根本不会执行发布动作。
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field

from schemas._base import ContractModel

# 候选状态机（严格单向，禁止跳跃）
CandidateStatus = Literal[
    "draft",        # 已生成候选
    "evaluating",   # 隔离评测中
    "evaluated",    # 评测完成（有分数与结论）
    "gate_failed",  # 安全门未通过
    "awaiting_review",  # 待人工审批
    "approved",     # 人工已批准
    "rejected",     # 人工已否决
    "published",    # 已发布
    "rolled_back",  # 已回滚
]

# 数据集切分：development / regression / holdout（文档明确要求三者分离）
DatasetSplit = Literal["development", "regression", "holdout"]

# 安全门结论
GateVerdict = Literal["pass", "fail"]


class SkillVersion(ContractModel):
    """一个可寻址的 Skill 版本。发布与回滚都靠它。"""

    skill_id: str
    version: str
    content_hash: str
    installed_at: str
    # 该版本是否为当前生产版本
    active: bool = False


class CandidateProposal(ContractModel):
    """候选提案 —— 文档要求的六项字段一个都不能少。"""

    proposal_id: str
    skill_id: str
    # ① 基线 / 候选版本
    baseline_version: str
    candidate_version: str
    # ② 失败的 ID 列表（归因依据）
    failure_ids: list[str] = Field(default_factory=list)
    # ③ 修改了哪些文件
    changed_files: list[str] = Field(default_factory=list)
    # ④ 预期收益
    expected_gain: str = ""
    # ⑤ 回归风险
    regression_risk: str = ""
    # ⑥ 回滚到哪个版本
    rollback_version: str = ""
    # 归因说明：为什么认为改这里能修掉这些失败
    attribution: str = ""
    status: CandidateStatus = "draft"


class EvalOutcome(ContractModel):
    """单个数据集切分的评测结果。"""

    split: DatasetSplit
    passed: bool
    success_rate: float = Field(ge=0.0, le=1.0)
    case_count: int = Field(ge=0)
    failures: list[str] = Field(default_factory=list)
    # 与基线对比的成功率差（正数 = 变好）
    delta_vs_baseline: float = 0.0


class EvalReport(ContractModel):
    """一次隔离评测的完整结果。holdout 只用于最终选择，不能参与调参。"""

    proposal_id: str
    outcomes: list[EvalOutcome] = Field(default_factory=list)

    def outcome(self, split: DatasetSplit) -> EvalOutcome | None:
        for item in self.outcomes:
            if item.split == split:
                return item
        return None

    @property
    def holdout(self) -> EvalOutcome | None:
        return self.outcome("holdout")


class SafetyGateResult(ContractModel):
    """安全门结果。fail 一律不得进入人工审批。"""

    proposal_id: str
    verdict: GateVerdict
    checks: dict[str, bool] = Field(default_factory=dict)
    failures: list[str] = Field(default_factory=list)


class ReviewDecision(ContractModel):
    """人工审批结论。D6 的强制点：没有它就不能发布。"""

    proposal_id: str
    approved: bool
    reviewer: str
    comment: str = ""
    reviewed_at: str = ""


class ReleaseRecord(ContractModel):
    """一次发布 / 回滚的记录，用于审计与追溯。"""

    proposal_id: str
    skill_id: str
    from_version: str
    to_version: str
    action: Literal["publish", "rollback"]
    actor: str
    reason: str = ""
    created_at: str = ""
    detail: dict[str, Any] = Field(default_factory=dict)
