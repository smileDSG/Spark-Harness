"""M15 · Plugin/Release —— 打包、版本、发布、回滚。

对应 docs/obsidian/04-Spark-Harness模块架构.md M15（标注"最后实施"），
以及 docs/obsidian/05 Wave 6 的治理要求：
  "自进化必须经过候选、隔离评测、安全门、人工发布和回滚；
   禁止生产 Skill 自动改写后直接生效。"

对外只暴露治理骨架：版本仓库 + 提案 + 评测 + 安全门 + 审批 + 发布/回滚。
**刻意不提供**"自动改写 Skill 并直接生效"的入口 —— 那是文档明令禁止的。
"""

from .contracts import (
    CandidateProposal,
    CandidateStatus,
    DatasetSplit,
    EvalOutcome,
    EvalReport,
    GateVerdict,
    ReleaseRecord,
    ReviewDecision,
    SafetyGateResult,
    SkillVersion,
)
from .governance import (
    DEFAULT_FORBIDDEN_TOOLS,
    REQUIRED_PROPOSAL_FIELDS,
    REQUIRED_SPLITS,
    GateRejected,
    SkillVersionStore,
    approve,
    collect_failures,
    publish,
    rollback,
    safety_gate,
    submit_candidate,
    validate_eval_report,
)

__all__ = [
    "CandidateProposal",
    "CandidateStatus",
    "DatasetSplit",
    "EvalOutcome",
    "EvalReport",
    "GateVerdict",
    "ReleaseRecord",
    "ReviewDecision",
    "SafetyGateResult",
    "SkillVersion",
    "DEFAULT_FORBIDDEN_TOOLS",
    "REQUIRED_PROPOSAL_FIELDS",
    "REQUIRED_SPLITS",
    "GateRejected",
    "SkillVersionStore",
    "approve",
    "collect_failures",
    "publish",
    "rollback",
    "safety_gate",
    "submit_candidate",
    "validate_eval_report",
]
