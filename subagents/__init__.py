"""M11 · Subagent —— 隔离并行、结构化合并。

对应 docs/obsidian/04-Spark-Harness模块架构.md M11（标注"后置"）与
docs/obsidian/03-Skill工程手册.md「Skill 与 Subagent」。

定位（引文档原话）：
  "Subagent 适合在隔离上下文中完成可独立验收、可并行的工作。
   主 Agent 负责分派、合并、冲突处理和最终确认。"

对外只暴露两件事：
  - 契约：SubtaskSpec / SubtaskResult / SubagentMergeResult ...
  - 运行器：run_subagents(specs, runner) -> SubagentMergeResult

诚实边界见 runner.py 模块 docstring：
  线程级隔离（非进程沙箱）、执行函数由调用方注入、解决"编排与验收"而非"多智能体推理"。
"""

from .contracts import (
    MergeStatus,
    SubagentConflict,
    SubagentMergeResult,
    SubtaskResult,
    SubtaskSpec,
    SubtaskStatus,
)
from .runner import (
    SubtaskFn,
    SubtaskRejected,
    SubtaskTimeout,
    merge_results,
    plan_write_conflicts,
    run_one,
    run_subagents,
)

__all__ = [
    "MergeStatus",
    "SubagentConflict",
    "SubagentMergeResult",
    "SubtaskResult",
    "SubtaskSpec",
    "SubtaskStatus",
    "SubtaskFn",
    "SubtaskRejected",
    "SubtaskTimeout",
    "merge_results",
    "plan_write_conflicts",
    "run_one",
    "run_subagents",
]
